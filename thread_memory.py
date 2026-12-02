"""Thread Memory: per-conversation storage; index is a rebuildable cache."""
import hashlib
from contextlib import closing
import os
import re
import socket
import sqlite3
from sqlite_paths import sqlite_readonly_uri
import uuid
from datetime import datetime, timezone
from pathlib import Path
from engine_poc import MemoryEngine, SecurityException, validate_p04_security, is_protected_path

class AmbiguousThreadIdError(ValueError):
    pass

def now():
    return datetime.now(timezone.utc).isoformat()

def check(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Wymagana niepusta wartość tekstowa')
    safe, reason = validate_p04_security(value)
    if not safe:
        raise SecurityException(reason)
    return value.strip()

def host_name():
    name = (socket.gethostname() or os.environ.get('COMPUTERNAME', '')).strip().upper()
    return name or 'UNKNOWN'

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()

class ThreadMemoryManager:
    def __init__(self, memory_dir, agent_id, host=None, read_only=False):
        if not isinstance(agent_id, str) or not re.fullmatch(r'[a-z0-9_-]+', agent_id):
            raise ValueError('Nieznany agent')
        self.base = Path(memory_dir) / 'threads'
        self.read_only = read_only
        self.agent = agent_id
        self.host = check(host or host_name())
        self.index = self.base / 'threads_index.db'
        if self.read_only:
            return
        self.base.mkdir(parents=True, exist_ok=True)
        (self.base / self.agent).mkdir(exist_ok=True)
        with self.connect() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS threads_registry (
              host TEXT NOT NULL, owner_agent TEXT NOT NULL, source_conversation_id TEXT NOT NULL,
              thread_slug TEXT NOT NULL, db_filename TEXT NOT NULL, rel_path TEXT NOT NULL,
              primary_project TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, distilled_at TEXT,
              entry_count INTEGER NOT NULL, generation INTEGER NOT NULL, index_state TEXT NOT NULL,
              PRIMARY KEY(host, owner_agent, source_conversation_id),
              UNIQUE(host, owner_agent, thread_slug), UNIQUE(host, owner_agent, db_filename));
            CREATE TABLE IF NOT EXISTS thread_projects (
              host TEXT NOT NULL, owner_agent TEXT NOT NULL, source_conversation_id TEXT NOT NULL,
              project TEXT NOT NULL, PRIMARY KEY(host, owner_agent, source_conversation_id, project));
            ''')

    def connect(self):
        if self.read_only:
            c = sqlite3.connect(sqlite_readonly_uri(self.index), uri=True, timeout=5, factory=ClosingConnection)
        else:
            c = sqlite3.connect(str(self.index), timeout=5, factory=ClosingConnection)
            c.execute('PRAGMA journal_mode=WAL')
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA busy_timeout=5000')
        return c

    def _index_file(self, path, conn=None):
        path = Path(path)
        if path.parent.name != self.agent or path.parent.parent != self.base:
            raise PermissionError('Niedozwolony katalog wątku')
        owned = conn is None
        c = conn or self.connect()
        try:
            # Hold the index write reservation before taking the source snapshot;
            # an older snapshot cannot overtake a newer one in the index.
            if owned: c.execute('BEGIN IMMEDIATE')
            with closing(sqlite3.connect(sqlite_readonly_uri(path), uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute('BEGIN')
                meta_row=db.execute('SELECT * FROM thread_meta').fetchone()
                if meta_row is None: raise ValueError('Brak metadanych wątku')
                meta = dict(meta_row)
                if meta['owner_agent'] != self.agent or meta['host'] != self.host or meta['db_filename'] != path.name:
                    raise ValueError('Niezgodna tożsamość bazy')
                count = db.execute("SELECT count(*) FROM memory_items WHERE status='aktywny'").fetchone()[0]
                projects = {r[0] for r in db.execute('SELECT DISTINCT project FROM memory_items')}
                projects.add(meta['primary_project'])
            c.execute("""INSERT INTO threads_registry VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(host, owner_agent, source_conversation_id) DO UPDATE SET
              thread_slug=excluded.thread_slug, db_filename=excluded.db_filename, rel_path=excluded.rel_path,
              primary_project=excluded.primary_project,title=excluded.title,status=excluded.status,
              created_at=excluded.created_at,updated_at=excluded.updated_at,distilled_at=excluded.distilled_at,
              entry_count=excluded.entry_count,generation=excluded.generation,index_state='ok' """,
              (meta['host'],meta['owner_agent'],meta['source_conversation_id'],meta['thread_slug'],path.name,
               f'{self.agent}/{path.name}',meta['primary_project'],meta['title'],meta['status'],meta['created_at'],
               meta['updated_at'],meta['distilled_at'],count,meta['generation'],'ok'))
            key = (self.host, self.agent, meta['source_conversation_id'])
            c.execute('DELETE FROM thread_projects WHERE host=? AND owner_agent=? AND source_conversation_id=?', key)
            c.executemany('INSERT INTO thread_projects VALUES (?,?,?,?)', [key+(p,) for p in projects])
            if owned: c.commit()
            return meta
        finally:
            if owned: c.close()

    def reconcile(self):
        # Never inspect another agent's private databases implicitly.
        found = set()
        errors = []
        for path in (self.base / self.agent).glob('*.db'):
            try:
                meta = self._index_file(path)
                found.add(meta['source_conversation_id'])
            except (sqlite3.Error, ValueError, TypeError) as e:
                errors.append({'file': path.name, 'error': str(e)})
        with self.connect() as c:
            for row in c.execute('SELECT source_conversation_id, rel_path FROM threads_registry WHERE host=? AND owner_agent=?', (self.host,self.agent)).fetchall():
                # Another process may have registered a new file after the scan.
                if row[0] not in found and not (self.base / row[1]).is_file():
                    c.execute("UPDATE threads_registry SET index_state='missing_db_file' WHERE host=? AND owner_agent=? AND source_conversation_id=?", (self.host,self.agent,row[0]))
        return errors

    def _resolve(self, source_conversation_id=None, thread_slug=None, owner_agent=None, allow_other_agent=False):
        owner = owner_agent or self.agent
        if allow_other_agent and not owner_agent:
            raise ValueError('Odczyt cudzego wątku wymaga jawnego owner_agent')
        if owner != self.agent and (not allow_other_agent or not owner_agent):
            raise PermissionError('Odczyt cudzego wątku wymaga jawnego zezwolenia i właściciela')
        if thread_slug and not re.fullmatch(r"[0-9a-f]{1,64}",thread_slug):
            raise ValueError("Nieprawidłowy skrót wątku")
        if not source_conversation_id and not thread_slug:
            raise ValueError('Podaj source_conversation_id lub thread_slug')
        if not self.index.is_file(): raise LookupError('Nie znaleziono wątku')
        sql = 'SELECT * FROM threads_registry WHERE host=? AND owner_agent=?'
        params = [self.host, owner]
        if source_conversation_id:
            sql += ' AND source_conversation_id=?'; params.append(source_conversation_id)
        if thread_slug:
            sql += ' AND thread_slug LIKE ?'; params.append(thread_slug + '%')
        with self.connect() as c:
            rows = c.execute(sql, params).fetchall()
        if len(rows) > 1: raise AmbiguousThreadIdError('Niejednoznaczny identyfikator wątku')
        if not rows: raise LookupError('Nie znaleziono wątku')
        row = dict(rows[0])
        path = self.base / row['rel_path']
        if path.parent != self.base / owner or path.name != row['db_filename'] or not path.is_file():
            raise FileNotFoundError('Brak pliku bazy wątku')
        return row, path

    def init(self, project, title, source_conversation_id=None, idempotency_key=None, initial_note=None, request_id=None):
        project = check(project).upper(); title = check(title)
        if idempotency_key: check(idempotency_key)
        if request_id: check(request_id)
        reconcile_errors = self.reconcile()
        if source_conversation_id:
            source = check(source_conversation_id)
        elif idempotency_key:
            source = 'synthetic-' + str(uuid.UUID(hashlib.sha256((self.host+':'+self.agent+':'+check(idempotency_key)).encode()).hexdigest()[:32]))
        else:
            raise ValueError('Wymagany source_conversation_id lub idempotency_key')
        if initial_note is not None: check(initial_note)
        c = self.connect()
        tmp_path = None
        try:
            c.execute('BEGIN IMMEDIATE')
            existing = c.execute('SELECT * FROM threads_registry WHERE host=? AND owner_agent=? AND source_conversation_id=?', (self.host,self.agent,source)).fetchone()
            if existing:
                c.commit()
                return {'created': False, **dict(existing), 'entries': self.read(source_conversation_id=source)['entries']}
            digest = hashlib.sha256(f'{self.host}:{self.agent}:{source}'.encode()).hexdigest()
            for error in reconcile_errors:
                if any(error['file'].endswith('_'+digest[:n]+'.db') for n in (12,16,24)):
                    raise ValueError('Niekompletna lub uszkodzona baza o tym skrócie; odmowa utworzenia')
            safe_project = re.sub(r'[^A-Z0-9_-]', '_', project)[:32] or 'PROJECT'
            date = datetime.now().strftime('%y%m%d')
            path = None
            for n in (12,16,24):
                slug = digest[:n]
                filename = f'{self.host}_{safe_project}_{date}_{slug}.db'
                collision = c.execute('SELECT 1 FROM threads_registry WHERE host=? AND owner_agent=? AND thread_slug=?', (self.host,self.agent,slug)).fetchone()
                candidate = self.base / self.agent / filename
                if collision or candidate.exists(): continue
                path = candidate; break
            if path is None: raise ValueError('Kolizja identyfikatora bazy; odmowa utworzenia')
            tmp_path = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
            eng = MemoryEngine(str(tmp_path))
            try:
                eng.conn.execute('ALTER TABLE memory_items ADD COLUMN request_id TEXT')
                eng.conn.execute('ALTER TABLE memory_items ADD COLUMN promoted_to TEXT')
                eng.conn.execute('CREATE UNIQUE INDEX thread_request_id ON memory_items(request_id) WHERE request_id IS NOT NULL')
                eng.conn.execute('CREATE TABLE thread_meta_requests (request_id TEXT PRIMARY KEY)')
                eng.conn.execute('''CREATE TABLE thread_meta (host TEXT NOT NULL, owner_agent TEXT NOT NULL,
                 source_conversation_id TEXT NOT NULL, thread_slug TEXT NOT NULL, db_filename TEXT NOT NULL,
                 primary_project TEXT NOT NULL,title TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL,generation INTEGER NOT NULL,init_idempotency_key TEXT,distilled_at TEXT)''')
                t=now()
                with eng.transaction():
                    eng.conn.execute('INSERT INTO thread_meta VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (self.host,self.agent,source,slug,path.name,project,title,'aktywny',t,t,1,idempotency_key,None))
                    if initial_note:
                        item=eng.save_memory(project,title,initial_note,'watek',[],author=self.agent,entry_type='cel_i_zakres',auto_commit=False)
                        if request_id: eng.conn.execute('UPDATE memory_items SET request_id=? WHERE id=?',(request_id,item))
            finally: eng.close()
            os.link(tmp_path, path)  # atomowo, bez nadpisywania istniejącego pliku
            tmp_path.unlink()
            tmp_path = None
            meta = self._index_file(path, c)
            c.commit()
            return {'created': True, 'source_conversation_id':source,'db_filename':path.name,'thread_slug':slug,'generation':meta['generation']}
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()
            if tmp_path is not None:
                for suffix in ('', '-wal', '-shm'):
                    p = Path(str(tmp_path)+suffix)
                    if p.exists(): p.unlink()

    def read(self, source_conversation_id=None, thread_slug=None, query=None, item_ids=None, include_deprecated=False, owner_agent=None, allow_other_agent=False):
        row,path=self._resolve(source_conversation_id,thread_slug,owner_agent,allow_other_agent)
        eng=MemoryEngine(str(path), read_only=True)
        try:
            if item_ids:
                entries=eng.get_details(item_ids)
            elif query:
                hits=eng.search_index(query,limit=100)
                entries=eng.get_details([x['id'] for x in hits])
            else:
                entries=[dict(x) for x in eng.conn.execute('SELECT * FROM memory_items ORDER BY created_at')]
            if not include_deprecated: entries=[x for x in entries if x['status']=='aktywny']
            return {'thread':row, 'entries':entries}
        finally: eng.close()

    def save(self, source_conversation_id, title, content, project=None, entry_type='checkpoint', tags=None, source_ref='watek', supersede_id=None, request_id=None, promoted_to=None):
        if entry_type not in ('cel_i_zakres','checkpoint','decyzja_robocza','hipoteza','otwarte_ograniczenie'):
            raise ValueError('Nieprawidłowy rodzaj wpisu')
        row,path=self._resolve(source_conversation_id=check(source_conversation_id))
        if promoted_to: check(promoted_to)
        protected, reason = is_protected_path(source_ref)
        if protected: raise SecurityException(reason)
        eng=MemoryEngine(str(path))
        try:
            with eng.transaction():
                eng.conn.execute('BEGIN IMMEDIATE')
                if request_id:
                    prior=eng.conn.execute('SELECT id FROM memory_items WHERE request_id=?',(check(request_id),)).fetchone()
                    if prior:
                        self._index_file(path)
                        return {'item_id':prior[0], 'created':False}
                item=eng.save_memory(project or row['primary_project'],check(title),check(content),source_ref,tags or [],author=self.agent,entry_type=entry_type,auto_commit=False)
                eng.conn.execute('UPDATE memory_items SET request_id=?, promoted_to=? WHERE id=?',(request_id,promoted_to,item))
                if supersede_id and not eng.deprecate(supersede_id,item,auto_commit=False):
                    raise ValueError('Nie znaleziono wpisu do zastąpienia')
                eng.conn.execute('UPDATE thread_meta SET generation=generation+1, updated_at=?',(now(),))
        finally: eng.close()
        self._index_file(path)
        return {'item_id':item,'created':True}

    def update_meta(self, source_conversation_id, title=None, status=None, distilled_at=None, request_id=None):
        row,path=self._resolve(source_conversation_id=check(source_conversation_id))
        if title is None and status is None and distilled_at is None: raise ValueError('Brak zmian')
        if title is not None: title=check(title)
        if status is not None and status not in ('aktywny','zarchiwizowany'): raise ValueError('Nieprawidłowy status')
        if distilled_at is not None: distilled_at=check(distilled_at)
        with sqlite3.connect(str(path),timeout=5, factory=ClosingConnection) as c:
            c.execute('BEGIN IMMEDIATE')
            if request_id:
                check(request_id)
                if c.execute('SELECT 1 FROM thread_meta_requests WHERE request_id=?', (request_id,)).fetchone():
                    return self._index_file(path)
                c.execute('INSERT INTO thread_meta_requests VALUES (?)', (request_id,))
            c.execute('UPDATE thread_meta SET title=COALESCE(?,title), status=COALESCE(?,status), distilled_at=COALESCE(?,distilled_at), updated_at=?, generation=generation+1', (title,status,distilled_at,now()))
        return self._index_file(path)

    def list(self, project=None, status='all', query=None, limit=15, offset=0, include_other_agent=False):
        if type(limit) is not int or type(offset) is not int or status not in ('all','aktywny','zarchiwizowany') or not 1<=limit<=100 or offset<0: raise ValueError('Nieprawidłowe filtry')
        if not self.index.is_file(): return {'total_count':0,'threads':[]}
        where=['r.host=?']; params=[self.host]
        if not include_other_agent: where.append('r.owner_agent=?'); params.append(self.agent)
        if status!='all': where.append('r.status=?'); params.append(status)
        if project:
            where.append('EXISTS (SELECT 1 FROM thread_projects p WHERE p.host=r.host AND p.owner_agent=r.owner_agent AND p.source_conversation_id=r.source_conversation_id AND p.project=?)'); params.append(project.upper())
        if query:
            literal = query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
            where.append("(r.title LIKE ? ESCAPE '\\' OR r.db_filename LIKE ? ESCAPE '\\')")
            params.extend(['%'+literal+'%']*2)
        sql=' FROM threads_registry r WHERE '+' AND '.join(where)
        with self.connect() as c:
            count=c.execute('SELECT count(*)'+sql,params).fetchone()[0]
            rows=c.execute('SELECT r.*'+sql+' ORDER BY r.updated_at DESC LIMIT ? OFFSET ?',params+[limit,offset]).fetchall()
        return {'total_count':count,'threads':[dict(r) for r in rows]}

    def purge(self, source_conversation_id, item_id):
        row,path=self._resolve(source_conversation_id=check(source_conversation_id))
        eng=MemoryEngine(str(path))
        try:
            with eng.transaction():
                eng.conn.execute('BEGIN IMMEDIATE')
                cur=eng.conn.execute('DELETE FROM memory_items WHERE id=?',(check(item_id),))
                if not cur.rowcount: return False
                eng.conn.execute('DELETE FROM memory_items_fts WHERE item_id=?',(item_id,))
                eng.conn.execute("INSERT INTO memory_items_fts(memory_items_fts) VALUES('rebuild')")
                eng.conn.execute('UPDATE thread_meta SET generation=generation+1,updated_at=?',(now(),))
            eng.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        finally: eng.close()
        self._index_file(path)
        return True
