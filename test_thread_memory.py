import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from thread_memory import ThreadMemoryManager
from engine_poc import MemoryHub
from mcp_server import handle_tool_call

@pytest.fixture
def manager(tmp_path):
    return ThreadMemoryManager(tmp_path, 'codex', 'H2')

def test_init_idempotent_and_project_index(manager):
    first=manager.init('A','Początek','uuid1',initial_note='Zakres')
    again=manager.init('B','Inny tytuł','uuid1')
    assert first['db_filename']==again['db_filename'] and not again['created']
    manager.save('uuid1','Drugi projekt','Treść',project='B',request_id='1')
    same=manager.save('uuid1','Drugi projekt','Treść',project='B',request_id='1')
    assert not same['created'] and len(manager.read('uuid1')['entries'])==2
    assert manager.list(project='B')['total_count']==1

def test_transaction_rollback_and_generation(manager):
    manager.init('A','Test','uuid1')
    old=manager.save('uuid1','Poprzedni','Treść')
    before=manager.list()['threads'][0]['generation']
    with pytest.raises(ValueError):
        manager.save('uuid1','Błędny','Treść',supersede_id='does-not-exist')
    assert len(manager.read('uuid1')['entries'])==1
    assert manager.list()['threads'][0]['generation']==before
    new=manager.save('uuid1','Nowy','Treść',supersede_id=old['item_id'])
    assert manager.read('uuid1')['entries'][0]['id']==new['item_id']
    assert manager.purge('uuid1',new['item_id'])
    assert manager.list()['threads'][0]['generation']==before+2

def test_reconcile_and_persistent_names(manager):
    first=manager.init('A','Test','uuid1')
    manager.save('uuid1','Tytuł','Treść',project='B')
    with manager.connect() as c:
        c.execute('DELETE FROM thread_projects'); c.execute('DELETE FROM threads_registry')
    assert manager.reconcile()==[]
    assert manager.list(project='B')['threads'][0]['db_filename']==first['db_filename']

def test_parallel_init(manager):
    def run(_):
        return ThreadMemoryManager(manager.base.parent,'codex','H2').init('A','Test','same')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(run,range(2)))
    assert sum(x['created'] for x in results)==1
    assert results[0]['db_filename']==results[1]['db_filename']

def test_mcp_thread_round_trip(tmp_path,monkeypatch):
    monkeypatch.setattr('mcp_server._trigger_qnap_web_refresh',lambda e: None)
    hub=MemoryHub(str(tmp_path), agent_id='codex')
    try:
        result=json.loads(handle_tool_call(hub,'mem_thread_init',{'project':'A','title':'T','source_conversation_id':'abc'}))
        assert result['status']=='ok'
        result=json.loads(handle_tool_call(hub,'mem_thread_save',{'source_conversation_id':'abc','title':'T','content':'C'}))
        assert result['status']=='ok'
    finally: hub.close()

def test_backup_captured_generation_and_restore(manager,tmp_path):
    import sqlite3
    from backup_memory import backup_threads
    init=manager.init('A','Test','uuid1')
    manager.save('uuid1','Pierwszy','Treść')
    source=manager.base / 'codex' / init['db_filename']
    reader=sqlite3.connect(str(source)); reader.execute('BEGIN'); reader.execute('SELECT * FROM thread_meta').fetchone()
    try:
        manager.save('uuid1','Drugi','Treść')
        results=backup_threads(manager.base.parent,tmp_path/'backup')
        result=results['codex/'+init['db_filename']]
        assert result['status']=='ok' and result['captured_generation']==3
        with sqlite3.connect(result['backup_path']) as c:
            assert c.execute('SELECT count(*) FROM memory_items').fetchone()[0]==2
        assert backup_threads(manager.base.parent,tmp_path/'backup')['codex/'+init['db_filename']]['status']=='unchanged'
    finally: reader.close()

def test_portal_does_not_expose_checkpoint_body(manager,tmp_path):
    from view_memory import load_threads, generate_html
    manager.init('A','<script>','id1')
    manager.save('id1','</script><script>alert(1)</script><!--','PRIVATE-CHECKPOINT-BODY')
    rows,total=load_threads(str(tmp_path),include_content=False)
    html=generate_html([],rows,total,False)
    assert 'PRIVATE-CHECKPOINT-BODY' not in html
    assert '</script><script>alert(1)</script><!--' not in html
    local,_=load_threads(str(tmp_path),include_content=True)
    assert 'PRIVATE-CHECKPOINT-BODY' in generate_html([],local,total,True)

def test_coordinator_trailing_and_error(tmp_path):
    import portal_refresh
    state,lock,_=portal_refresh._paths(tmp_path)
    portal_refresh._write(state,{'request_seq':1,'exported_seq':0,'requested_at':0})
    calls=[]
    def export():
        calls.append(1)
        if len(calls)==1:
            with portal_refresh._backup_lock(lock):
                x=portal_refresh._read(state); x['request_seq']=2; x['requested_at']=0; portal_refresh._write(state,x)
    portal_refresh.worker(tmp_path,quiet_seconds=0,run_export=export)
    assert len(calls)==2 and portal_refresh._read(state)['exported_seq']==2
    portal_refresh._write(state,{'request_seq':3,'exported_seq':2,'requested_at':0})
    def fail(): raise OSError('synthetic unavailable')
    portal_refresh.worker(tmp_path,quiet_seconds=0,run_export=fail)
    result=portal_refresh._read(state)
    assert result['exported_seq']==2 and 'synthetic unavailable' in result['last_error']

def test_isolation_and_cross_agent_read_only(tmp_path):
    a=ThreadMemoryManager(tmp_path,'ag','H2'); c=ThreadMemoryManager(tmp_path,'codex','H2')
    a.init('A','Prywatny','ag-id'); a.save('ag-id','T','C')
    c.init('C','Mój','codex-id')
    assert c.list()['total_count']==1
    with pytest.raises(PermissionError): c.read('ag-id',owner_agent='ag')
    assert c.read('ag-id',owner_agent='ag',allow_other_agent=True)['entries'][0]['content']=='C'
    with pytest.raises(LookupError): c.save('ag-id','Nie','Niedozwolone')

def test_metadata_idempotency(manager):
    manager.init('A','Początek','uuid1')
    manager.update_meta('uuid1',title='Zmieniony',request_id='req')
    current=manager.list()['threads'][0]
    manager.update_meta('uuid1',title='Zmieniony',request_id='req')
    assert manager.list()['threads'][0]['generation']==current['generation']

def test_synthetic_identity(manager):
    a=manager.init('A','T',idempotency_key='same')
    b=manager.init('A','Inna nazwa',idempotency_key='same')
    assert a['source_conversation_id']==b['source_conversation_id'] and not b['created']

def test_failed_index_update_is_reconciled(manager,monkeypatch):
    manager.init('A','Test','id')
    original=manager._index_file
    def fail(*args,**kwargs): raise OSError('synthetic index failure')
    monkeypatch.setattr(manager,'_index_file',fail)
    with pytest.raises(OSError): manager.save('id','Committed','Data',project='B')
    monkeypatch.setattr(manager,'_index_file',original)
    assert manager.reconcile()==[]
    assert manager.list(project='B')['total_count']==1
    assert manager.read('id')['entries'][0]['title']=='Committed'

def test_p04_validation_rolls_back(manager):
    from engine_poc import SecurityException
    manager.init('A','T','id')
    before=manager.list()['threads'][0]['generation']
    with pytest.raises(SecurityException): manager.save('id','T','password=abcdefgh1234')
    assert not manager.read('id')['entries']
    assert manager.list()['threads'][0]['generation']==before

def test_two_processes_same_thread(manager):
    import subprocess,sys
    manager.init('A','T','id')
    code='''import sys\nfrom thread_memory import ThreadMemoryManager\nm=ThreadMemoryManager(sys.argv[1],"codex","H2")\nfor i in range(4): m.save("id","T",sys.argv[2]+str(i))'''
    ps=[subprocess.Popen([sys.executable,'-c',code,str(manager.base.parent),str(n)],stdout=subprocess.PIPE,stderr=subprocess.PIPE) for n in range(2)]
    for p in ps:
        out,err=p.communicate(timeout=30)
        assert p.returncode==0,err.decode(errors='replace')
    manager.reconcile()
    assert len(manager.read('id')['entries'])==8
    assert manager.list()['threads'][0]['generation']==9

def test_backup_validation_failure_preserves_previous(manager,tmp_path,monkeypatch):
    import backup_memory
    manager.init('A','T','id')
    manager.save('id','first','one')
    before=backup_memory.backup_threads(manager.base.parent,tmp_path/'backup')
    entry=next(v for v in before.values() if v.get('status')=='ok')
    prior=__import__('pathlib').Path(entry['backup_path']).read_bytes()
    state_file=tmp_path/'backup'/'threads'/'backup_state.json'
    previous_state=state_file.read_bytes()
    manager.save('id','second','two')
    original=backup_memory.sqlite3.connect
    def broken(path,*args,**kwargs):
        if '.tmp?mode=ro' in str(path):
            from urllib.parse import unquote
            filename=unquote(str(path)[5:].split('?')[0])
            __import__('pathlib').Path(filename).write_bytes(b'corrupted sqlite snapshot')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(backup_memory.sqlite3,'connect',broken)
    after=backup_memory.backup_threads(manager.base.parent,tmp_path/'backup')
    assert any(v.get('status')=='error' for v in after.values())
    assert __import__('pathlib').Path(entry['backup_path']).read_bytes()==prior
    assert state_file.read_bytes()==previous_state

def test_backup_records_generation_from_snapshot_not_later_live_state(manager,tmp_path,monkeypatch):
    import backup_memory
    init=manager.init('A','T','id')
    manager.save('id','one','one')
    source=manager.base/'codex'/init['db_filename']
    original=backup_memory.sqlite3.connect
    class Proxy:
        def __init__(self,db): self.db=db
        def execute(self,sql,*args):
            value=self.db.execute(sql,*args)
            if sql.startswith('VACUUM INTO'):
                manager.save('id','two','two')
            return value
        def close(self): self.db.close()
    def intercept(path,*args,**kwargs):
        conn=original(path,*args,**kwargs)
        import inspect
        if inspect.currentframe().f_back.f_code.co_name == 'backup_threads' and str(source).replace('\\','/') in str(path) and '?mode=ro' in str(path): return Proxy(conn)
        return conn
    monkeypatch.setattr(backup_memory.sqlite3,'connect',intercept)
    results=backup_memory.backup_threads(manager.base.parent,tmp_path/'backup')
    result=results['codex/'+init['db_filename']]
    assert result['status']=='ok' and result['captured_generation']==2
    assert manager.list()['threads'][0]['generation']==3
    monkeypatch.setattr(backup_memory.sqlite3,'connect',original)
    followup=backup_memory.backup_threads(manager.base.parent,tmp_path/'backup')
    assert followup['codex/'+init['db_filename']]['captured_generation']==3

def test_collision_extends_slug(manager,monkeypatch):
    import hashlib
    original=hashlib.sha256
    class Digest:
        def __init__(self,value): self.value=value
        def hexdigest(self): return self.value
    def forced(data=b''):
        if data==b'H2:codex:one': return Digest('a'*12+'1'*52)
        if data==b'H2:codex:two': return Digest('a'*12+'2'*52)
        return original(data)
    monkeypatch.setattr(hashlib,'sha256',forced)
    first=manager.init('A','A','one'); second=manager.init('A','B','two')
    assert len(first['thread_slug'])==12 and len(second['thread_slug'])==16
    assert first['db_filename']!=second['db_filename']
    from thread_memory import AmbiguousThreadIdError
    with pytest.raises(AmbiguousThreadIdError): manager.read(thread_slug='a'*12)

def test_p04_protected_source_ref(manager):
    from engine_poc import SecurityException
    manager.init('A','T','id')
    with pytest.raises(SecurityException): manager.save('id','T','safe',source_ref='secrets.yaml')
    assert manager.read('id')['entries']==[]

def test_parallel_agents_keep_data_separate(tmp_path):
    import subprocess,sys
    code='''import sys\nfrom thread_memory import ThreadMemoryManager\nm=ThreadMemoryManager(sys.argv[1],sys.argv[2],"H2")\nm.init("A","Thread",sys.argv[2])\nfor i in range(3): m.save(sys.argv[2],"Entry",sys.argv[2]+str(i))'''
    ps=[subprocess.Popen([sys.executable,'-c',code,str(tmp_path),agent],stdout=subprocess.PIPE,stderr=subprocess.PIPE) for agent in ('ag','codex')]
    for p in ps:
        out,err=p.communicate(timeout=30)
        assert p.returncode==0,err.decode(errors='replace')
    for agent in ('ag','codex'):
        m=ThreadMemoryManager(tmp_path,agent,'H2')
        rows=m.read(agent)['entries']
        assert len(rows)==3 and all(r['content'].startswith(agent) for r in rows)

def test_native_transport_thread_tools(tmp_path):
    import subprocess,sys,json
    requests=[{'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}},
      {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'mem_thread_init','arguments':{'project':'A','title':'T','source_conversation_id':'id'}}}]
    proc=subprocess.run([sys.executable,'mcp_server.py','--memory-dir',str(tmp_path),'--agent','codex','--host','H2'],input=''.join(json.dumps(x)+'\n' for x in requests),capture_output=True,text=True,timeout=30)
    assert proc.returncode==0,proc.stderr
    responses=[json.loads(line) for line in proc.stdout.splitlines()]
    assert any(t['name']=='mem_thread_init' for t in responses[0]['result']['tools'])
    assert json.loads(responses[1]['result']['content'][0]['text'])['status']=='ok'

def test_cold_start_list_and_read_without_side_effects(tmp_path,monkeypatch):
    monkeypatch.setattr('mcp_server._trigger_qnap_web_refresh',lambda e: None)
    hub=MemoryHub(str(tmp_path),agent_id='codex')
    try:
        response=json.loads(handle_tool_call(hub,'mem_thread_list',{}))
        assert response['status']=='ok' and response['result']['threads']==[]
        assert not (tmp_path/'threads').exists()
        response=json.loads(handle_tool_call(hub,'mem_thread_read',{'source_conversation_id':'missing'}))
        assert response['status']=='error' and 'LookupError' in response['error']
    finally: hub.close()

def test_init_failure_leaves_no_db(manager,monkeypatch):
    import thread_memory
    original=thread_memory.MemoryEngine.save_memory
    def fail(*args,**kwargs): raise RuntimeError('synthetic failure')
    monkeypatch.setattr(thread_memory.MemoryEngine,'save_memory',fail)
    with pytest.raises(RuntimeError): manager.init('A','T','id',initial_note='a note')
    assert list((manager.base/'codex').glob('*.db'))==[]
    monkeypatch.setattr(thread_memory.MemoryEngine,'save_memory',original)
    assert manager.init('A','T','id')['created']

def test_strict_mcp_types_and_missing_purge(tmp_path,monkeypatch):
    monkeypatch.setattr('mcp_server._trigger_qnap_web_refresh',lambda e: None)
    hub=MemoryHub(str(tmp_path),agent_id='codex')
    try:
        for args in ({'limit':True},{'include_other_agent':'false'},{'unexpected':'x'}):
            assert json.loads(handle_tool_call(hub,'mem_thread_list',args))['status']=='error'
        assert json.loads(handle_tool_call(hub,'mem_thread_init',{'project':'A','title':'T','source_conversation_id':'id'}))['status']=='ok'
        result=json.loads(handle_tool_call(hub,'mem_purge',{'scope':'thread','source_conversation_id':'id','item_id':'missing'}))
        assert result['status']=='not_found'
    finally: hub.close()

def test_restore_and_rebuild_from_thread_backup(manager,tmp_path):
    import shutil
    from backup_memory import backup_threads
    init=manager.init('A','T','id')
    manager.save('id','one','body',project='B')
    result=backup_threads(manager.base.parent,tmp_path/'backup')['codex/'+init['db_filename']]
    restored=tmp_path/'restored'
    dst=restored/'threads'/'codex'/init['db_filename']; dst.parent.mkdir(parents=True)
    shutil.copy2(result['backup_path'],dst)
    other=ThreadMemoryManager(restored,'codex','H2'); assert other.reconcile()==[]
    assert other.list(project='B')['total_count']==1 and other.read('id')['entries'][0]['content']=='body'

def test_retry_after_index_failure_repairs_index(manager,monkeypatch):
    manager.init('A','T','id')
    original=manager._index_file
    monkeypatch.setattr(manager,'_index_file',lambda *a,**k: (_ for _ in ()).throw(OSError('index down')))
    with pytest.raises(OSError): manager.save('id','T','C',project='B',request_id='req')
    monkeypatch.setattr(manager,'_index_file',original)
    result=manager.save('id','T','C',project='B',request_id='req')
    assert result['created'] is False and manager.list(project='B')['total_count']==1

def test_busy_refresh_worker_exits_without_waiting(tmp_path):
    import portal_refresh,subprocess,sys,time
    state,_,lock_path=portal_refresh._paths(tmp_path)
    portal_refresh._write(state,{'request_seq':1,'exported_seq':0,'requested_at':0})
    lock=portal_refresh._try_worker_lock(lock_path); assert lock is not None
    try:
        start=time.monotonic()
        p=subprocess.run([sys.executable,'-c','import sys;from portal_refresh import worker;worker(sys.argv[1],quiet_seconds=0)',str(tmp_path)],capture_output=True,timeout=10)
        assert p.returncode==0 and time.monotonic()-start<5
    finally: portal_refresh._release_worker_lock(lock)

def test_collision_extends_to_24_then_fails_closed(manager,monkeypatch):
    import hashlib
    original=hashlib.sha256
    class D:
        def __init__(self,value): self.value=value
        def hexdigest(self): return self.value
    def forced(data=b''):
        if data.startswith(b'H2:codex:'):
            return D('a'*24+original(data).hexdigest()[24:])
        return original(data)
    monkeypatch.setattr(hashlib,'sha256',forced)
    results=[manager.init('A','T',key) for key in ('one','two','three')]
    assert [len(x['thread_slug']) for x in results]==[12,16,24]
    with pytest.raises(ValueError): manager.init('A','T','four')
    assert len(list((manager.base/'codex').glob('*.db')))==3

def test_similar_uuid7s_have_distinct_slugs(manager):
    first=manager.init('A','T','01908abc-1234-7000-8000-000000000001')
    second=manager.init('A','T','01908abc-1234-7000-8000-000000000002')
    assert first['thread_slug']!=second['thread_slug'] and first['db_filename']!=second['db_filename']

def test_all_thread_mcp_tools_round_trip(tmp_path,monkeypatch):
    monkeypatch.setattr('mcp_server._trigger_qnap_web_refresh',lambda e: None)
    hub=MemoryHub(str(tmp_path),agent_id='codex')
    try:
        def call(name,**args): return json.loads(handle_tool_call(hub,name,args))
        assert call('mem_thread_init',project='A',title='T',source_conversation_id='id')['status']=='ok'
        item=call('mem_thread_save',source_conversation_id='id',title='T',content='C')['result']['item_id']
        assert len(call('mem_thread_read',source_conversation_id='id')['result']['entries'])==1
        assert call('mem_thread_update_meta',source_conversation_id='id',status='zarchiwizowany')['status']=='ok'
        assert call('mem_thread_list',status='zarchiwizowany')['result']['total_count']==1
        assert call('mem_purge',scope='thread',source_conversation_id='id',item_id=item)['status']=='ok'
        assert call('mem_thread_read',source_conversation_id='id')['result']['entries']==[]
    finally: hub.close()

def test_backup_sqlite_uri_with_reserved_path_characters(tmp_path):
    import sqlite3
    from backup_memory import sqlite_readonly_uri
    db_path=tmp_path/'backup #1%.db'
    with sqlite3.connect(str(db_path)) as c: c.execute('CREATE TABLE probe (n INTEGER)')
    with sqlite3.connect(sqlite_readonly_uri(db_path),uri=True) as c:
        assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'

def test_reserved_directory_names_work_across_memory_components(tmp_path):
    from view_memory import load_threads, load_items
    from engine_poc import MemoryHub
    base = tmp_path / 'pamięć # %41 & plus+'
    hub = MemoryHub(str(base), agent_id='codex')
    try:
        mgr = ThreadMemoryManager(base, 'codex', 'H2')
        mgr.init('A', 'Test', 'example-thread')
        mgr.save('example-thread', 'Checkpoint', 'Bezpieczna treść')
        readonly = ThreadMemoryManager(base, 'codex', 'H2', read_only=True)
        assert readonly.list()['total_count'] == 1
        assert readonly.read('example-thread')['entries'][0]['title'] == 'Checkpoint'
        rows, total = load_threads(str(base), include_content=True)
        assert total == 1 and 'Bezpieczna treść' in str(rows)
        assert isinstance(load_items(str(base)), list)
        assert mgr.reconcile() == []
        ro_hub = MemoryHub(str(base), agent_id='codex', read_only=True)
        ro_hub.close()
    finally:
        hub.close()


def test_custom_agent_thread_and_backup(tmp_path):
    from backup_memory import backup_threads
    mgr=ThreadMemoryManager(tmp_path, 'alpha', 'HOST')
    created=mgr.init('EXAMPLE','Test','conversation')
    mgr.save('conversation','Decision','Example content')
    assert mgr.read('conversation')['entries'][0]['title']=='Decision'
    result=backup_threads(tmp_path,tmp_path/'backup')
    assert result['alpha/'+created['db_filename']]['status']=='ok'
