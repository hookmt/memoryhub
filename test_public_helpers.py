"""Synthetic tests for the portable viewer and backup helper."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from engine_poc import MemoryEngine
from view_memory import generate_html, load_items

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    data = root / 'data'
    backups = root / 'backups'
    data.mkdir()
    engine = MemoryEngine(str(data / 'alpha_memory.db'))
    try:
        engine.save_memory(project='TEST', title='</script><script>bad()</script>',
                           content='synthetic content', source_ref='example',
                           tags=['synthetic'], author='Example')
    finally:
        engine.conn.close()
    records = load_items(str(data))
    assert len(records) == 1
    page = generate_html(records)
    assert '</script><script>bad()</script>' not in page
    assert r'\u003c/script\u003e' in page
    assert 'data-scope="alpha"' in page
    helper = Path(__file__).with_name('backup_memory.py')
    result = subprocess.run([sys.executable, str(helper), '--memory-dir', str(data), '--backup-dir', str(backups)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    copies = list(backups.glob('*.db'))
    assert len(copies) == 1
    copy = MemoryEngine(str(copies[0]), read_only=True)
    try:
        assert len(copy.get_details([records[0]['id']])) == 1
    finally:
        copy.conn.close()
    failed = subprocess.run([sys.executable, str(helper), '--memory-dir', str(root / 'missing'), '--backup-dir', str(backups)], capture_output=True, text=True)
    assert failed.returncode != 0
print('PASS: viewer escaping and scope, backup and read-only restore, failure status')
