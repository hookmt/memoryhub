"""Serialize and coalesce QNAP portal exports across MCP processes."""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from backup_memory import _backup_lock


def _paths(memory_dir):
    root=Path(memory_dir)
    return root/'_portal_refresh_state.json', root/'_portal_refresh_state.lock', root/'_portal_refresh_worker.lock'

def _read(path):
    if not path.exists(): return {'request_seq':0,'exported_seq':0}
    with path.open(encoding='utf-8') as f: return json.load(f)

def _write(path,state):
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('w',encoding='utf-8') as f:
            json.dump(state,f,ensure_ascii=False); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp.exists(): tmp.unlink()

def request_refresh(memory_dir):
    state_path,state_lock,_=_paths(memory_dir)
    with _backup_lock(state_lock):
        state=_read(state_path); state['request_seq']=state.get('request_seq',0)+1
        state['requested_at']=time.time(); _write(state_path,state)
    kwargs={'stdin':subprocess.DEVNULL,'stdout':subprocess.DEVNULL,'stderr':subprocess.DEVNULL}
    if os.name=='nt': kwargs['creationflags']=getattr(subprocess,'CREATE_NO_WINDOW',0x08000000)
    subprocess.Popen([sys.executable,__file__,'--worker',str(memory_dir)],**kwargs)

def _try_worker_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    f=path.open('a+b')
    f.seek(0, os.SEEK_END)
    if f.tell()==0: f.write(b'0'); f.flush()
    f.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        f.close(); return None
    return f

def _release_worker_lock(f):
    f.seek(0)
    if os.name=='nt':
        import msvcrt
        msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(f.fileno(),fcntl.LOCK_UN)
    f.close()

def worker(memory_dir, quiet_seconds=60, run_export=None):
    state_path,state_lock,worker_path=_paths(memory_dir)
    lock=_try_worker_lock(worker_path)
    if lock is None: return
    try:
        while True:
            with _backup_lock(state_lock):
                state=_read(state_path)
                seq=state.get('request_seq',0)
                if seq <= state.get('exported_seq',0):
                    # Release worker while the state lock is held: the next
                    # requester cannot miss a worker that is about to exit.
                    _release_worker_lock(lock); lock=None; return
            delay=quiet_seconds-(time.time()-state.get('requested_at',0))
            if delay>0:
                time.sleep(min(delay,1)); continue
            try:
                if run_export:
                    run_export()
                else:
                    viewer=Path(__file__).with_name('view_memory.py')
                    result=subprocess.run([sys.executable,str(viewer),'--qnap-only','--memory-dir',str(memory_dir)],capture_output=True,text=True,timeout=120)
                    if result.returncode: raise RuntimeError(result.stderr.strip() or 'Eksport QNAP nie powiódł się')
                error=None
            except Exception as e:
                error=f'{type(e).__name__}: {e}'
            with _backup_lock(state_lock):
                state=_read(state_path)
                if error:
                    state['last_error']=error; state['error_at']=time.time(); _write(state_path,state)
                    _release_worker_lock(lock); lock=None; return
                state['exported_seq']=seq; state.pop('last_error',None); state.pop('error_at',None)
                _write(state_path,state)
                if state['request_seq']==seq:
                    _release_worker_lock(lock); lock=None; return
    finally:
        if lock is not None: _release_worker_lock(lock)

if __name__=='__main__' and len(sys.argv)==3 and sys.argv[1]=='--worker':
    worker(sys.argv[2])
