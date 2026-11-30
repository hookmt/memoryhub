# -*- coding: utf-8 -*-
"""
backup_memory.py - Uniwersalny skrypt gorącej kopii zapasowej baz MemoryHub.
Wykonuje atomowy VACUUM INTO oraz sprawdzenie integralności (PRAGMA integrity_check)
dla wszystkich baz *.db z katalogu pamięci do wskazanego katalogu kopii.
"""

import argparse
import hashlib
import os
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Dict, Any


def default_memory_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "_memory")


def default_backup_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "_memory_backups")


def backup_all_databases(memory_dir: str, backup_dir: str) -> Dict[str, Any]:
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
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            schema_ver = conn.execute("PRAGMA schema_version").fetchone()[0]
            hash_suffix = hashlib.sha256(f"{db_name}_{schema_ver}_{timestamp}".encode()).hexdigest()[:6]
            target_filename = f"{base_prefix}_{timestamp}_{hash_suffix}.db"
            target_path = os.path.join(backup_dir, target_filename)

            escaped_target = target_path.replace("'", "''")
            conn.execute(f"VACUUM INTO '{escaped_target}'")

            chk_conn = sqlite3.connect(f"file:{target_path}?mode=ro", uri=True)
            try:
                chk = chk_conn.execute("PRAGMA integrity_check;").fetchone()[0]
            finally:
                chk_conn.close()

            if chk != "ok":
                results[db_name] = {"status": "error", "error": f"integrity_check={chk}"}
            else:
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

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Gorący backup wszystkich baz MemoryHub (*.db)")
    parser.add_argument("--memory-dir", default=default_memory_dir(), help="Katalog z plikami .db pamięci")
    parser.add_argument("--backup-dir", default=default_backup_dir(), help="Katalog docelowy kopii zapasowych")
    args = parser.parse_args()

    res = backup_all_databases(memory_dir=args.memory_dir, backup_dir=args.backup_dir)
    print(f"Kopia zapasowa baz z: {args.memory_dir}")
    print(f"Katalog docelowy:     {args.backup_dir}")
    for db, info in res.items():
        print(f" - {db}: {info}")
    if "_error" in res or any(isinstance(info, dict) and info.get("status") == "error" for info in res.values()):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
