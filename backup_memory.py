# -*- coding: utf-8 -*-
"""
backup_memory.py - Uniwersalny skrypt gorącej kopii zapasowej baz MemoryHub.
Wykonuje atomowy VACUUM INTO oraz sprawdzenie integralności (PRAGMA integrity_check)
dla wszystkich baz *.db z katalogu pamięci do wskazanego katalogu kopii.
"""

import argparse
import hashlib
import json
import uuid
from contextlib import contextmanager, closing
from pathlib import Path
import os
import sqlite3
from sqlite_paths import sqlite_readonly_uri
import sys
from datetime import datetime, timezone
from typing import Dict, Any


def default_memory_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "_memory")


def default_backup_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "memoryhub_backups")


def backup_all_databases(memory_dir: str = default_memory_dir(), backup_dir: str = default_backup_dir()) -> Dict[str, Any]:
    if not os.path.isdir(memory_dir):
        return {"_error": f"Katalog baz nie istnieje: {memory_dir}"}

    os.makedirs(backup_dir, exist_ok=True)
    results: Dict[str, Any] = {}

    db_files = sorted(
        f for f in os.listdir(memory_dir)
        if f.lower().endswith(".db") and os.path.isfile(os.path.join(memory_dir, f))
    )
    if not db_files:
        return {"_info": f"Brak plików .db w katalogu: {memory_dir}"}

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    for db_name in db_files:
        db_path = os.path.join(memory_dir, db_name)
        base_prefix = os.path.splitext(db_name)[0]
        conn = None
        tmp_path = None
        try:
            conn = sqlite3.connect(sqlite_readonly_uri(db_path), uri=True)
            schema_ver = conn.execute("PRAGMA schema_version").fetchone()[0]
            hash_suffix = hashlib.sha256(f"{db_name}_{schema_ver}_{timestamp}".encode()).hexdigest()[:6]
            target_filename = f"{base_prefix}_{timestamp}_{hash_suffix}.db"
            target_path = os.path.join(backup_dir, target_filename)

            tmp_path = target_path + "." + uuid.uuid4().hex + ".tmp"
            escaped_target = tmp_path.replace("'", "''")
            conn.execute(f"VACUUM INTO '{escaped_target}'")

            chk_conn = sqlite3.connect(sqlite_readonly_uri(tmp_path), uri=True)
            try:
                chk = chk_conn.execute("PRAGMA integrity_check;").fetchone()[0]
            finally:
                chk_conn.close()

            if chk != "ok":
                results[db_name] = {"status": "error", "error": f"integrity_check={chk}"}
            else:
                os.replace(tmp_path, target_path)
                results[db_name] = {
                    "status": "ok",
                    "backup_file": target_filename,
                    "backup_path": target_path,
                    "size_bytes": os.path.getsize(target_path),
                }
        except Exception as err:
            results[db_name] = {"status": "error", "error": str(err)}
        finally:
            if conn is not None:
                conn.close()
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

    return results


@contextmanager
def _backup_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0: f.write(b"0"); f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try: yield
        finally:
            f.seek(0)
            if os.name == "nt": msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(f.fileno(), fcntl.LOCK_UN)

def backup_threads(memory_dir, backup_dir):
    """Kopie inkrementalne z generacją pobraną z finalnie sprawdzonej migawki."""
    from thread_memory import ThreadMemoryManager
    root=Path(memory_dir)/"threads"
    target=Path(backup_dir)/"threads"
    if not root.exists(): return {}
    target.mkdir(parents=True, exist_ok=True)
    results={}
    for owner in sorted(p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink() and __import__("re").fullmatch(r"[a-z0-9_-]+", p.name)):
        if (root/owner).is_dir():
            errors = ThreadMemoryManager(memory_dir, owner).reconcile()
            if errors: results["_reconcile_"+owner] = {"status":"error", "error":str(errors)}
    with _backup_lock(target/".backup.lock"):
        state_file=target/"backup_state.json"
        if state_file.exists():
            with state_file.open(encoding="utf-8") as f: state=json.load(f)
        else: state={}
        # Do not silently inspect another agent's private source metadata here;
        # backups are explicitly configured for each existing owner directory.
        for owner in sorted(p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink() and __import__("re").fullmatch(r"[a-z0-9_-]+", p.name)):
            source_dir=root/owner
            if not source_dir.is_dir(): continue
            for source in sorted(source_dir.glob("*.db")):
                key=owner+"/"+source.name
                dest_dir=target/owner
                dest_dir.mkdir(parents=True,exist_ok=True)
                current=dest_dir/source.name
                tmp=dest_dir/(source.name+"."+uuid.uuid4().hex+".tmp")
                try:
                    with closing(sqlite3.connect(sqlite_readonly_uri(source),uri=True,timeout=5)) as db:
                        live_gen=db.execute("SELECT generation FROM thread_meta").fetchone()[0]
                        if live_gen <= state.get(key,{}).get("last_backed_up_generation",0) and current.is_file():
                            results[key]={"status":"unchanged","generation":live_gen}; continue
                        escaped=str(tmp.resolve()).replace("'","''")
                        db.execute("VACUUM INTO '"+escaped+"'")
                    with closing(sqlite3.connect(sqlite_readonly_uri(tmp),uri=True)) as copy:
                        chk=copy.execute("PRAGMA integrity_check").fetchone()[0]
                        if chk != "ok": raise ValueError("integrity_check="+str(chk))
                        captured=copy.execute("SELECT generation FROM thread_meta").fetchone()[0]
                    if current.exists():
                        import shutil
                        history=dest_dir/"history"/source.stem
                        history.mkdir(parents=True,exist_ok=True)
                        shutil.copy2(current,history/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")+".db"))
                    os.replace(tmp,current)
                    state[key]={"last_backed_up_generation":captured}
                    state_tmp=target/("backup_state."+uuid.uuid4().hex+".tmp")
                    with state_tmp.open("w",encoding="utf-8") as f:
                        json.dump(state,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
                    os.replace(state_tmp,state_file)
                    results[key]={"status":"ok","captured_generation":captured,"backup_path":str(current)}
                except Exception as err:
                    results[key]={"status":"error","error":str(err)}
                finally:
                    if tmp.exists(): tmp.unlink()
    return results

def main() -> int:
    parser = argparse.ArgumentParser(description="Gorący backup wszystkich baz MemoryHub (*.db)")
    parser.add_argument("--memory-dir", default=default_memory_dir(), help="Katalog z plikami .db pamięci")
    parser.add_argument("--backup-dir", default=default_backup_dir(), help="Katalog docelowy kopii zapasowych")
    args = parser.parse_args()

    res = backup_all_databases(memory_dir=args.memory_dir, backup_dir=args.backup_dir)
    res.update(backup_threads(memory_dir=args.memory_dir, backup_dir=args.backup_dir))
    print(f"Kopia zapasowa baz z: {args.memory_dir}")
    print(f"Katalog docelowy:     {args.backup_dir}")
    for db, info in res.items():
        print(f" - {db}: {info}")
    if "_error" in res or any(isinstance(info, dict) and info.get("status") == "error" for info in res.values()):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
