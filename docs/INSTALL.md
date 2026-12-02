# Manual installation

This is a working guide, not a verified clean-machine installation. If any step is unfamiliar, use the [AI-assisted interview](../AGENT_SETUP.md). Do not paste passwords or private database contents into a chat.

## 1. Prepare Python and a local directory

1. Download or clone this repository. The server, engine and tests are in the repository root.
2. Install Python 3.10 or later and run `python --version`. Some systems use `python3` or `py`.
3. Check SQLite FTS5: `python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); print('FTS5 OK')"`. If this fails, use a Python/SQLite build with FTS5.
4. Choose a local directory for databases. Below, `<CODE>` means the full path to this repository and `<DATA>` the full path to the database directory. Replace the placeholders; they are not literal folder names. Do not assume an SMB share provides the locking required by SQLite WAL.

## 2. Run synthetic checks

From a terminal in the repository root:

```text
python -m py_compile engine_poc.py mcp_server.py backup_memory.py view_memory.py
python test_memory_hub.py
python test_mcp_server.py
```

The tests use temporary databases. Stop and investigate if one fails. Passing them does not verify your particular MCP client configuration.

## 3. Select the database arrangement

For a **single database**, configure your client to run `python <CODE>/mcp_server.py --db-path <DATA>/memory.db`. Create the parent directory first. In this mode, use read scope `all` and do not specify `shared` or `private` for writes.

For **shared and private memories**, use the same `--memory-dir <DATA>` for each client and assign a distinct `--agent` such as `alpha` or `beta`. The process uses `shared_memory.db` and its own `<agent>_memory.db`. This is application routing; it does not protect files from other processes running as the same OS user.

Never overwrite an existing database. If the selected directory already contains MemoryHub databases, decide explicitly whether to reuse them and make a consistent backup first. With neither `--db-path` nor `--memory-dir`, the default database is in memory and disappears when the process ends.

## 4. Connect an MCP client

Find the current MCP server configuration for your client. Preserve unrelated settings, and do not print any credentials it contains. Supply the full path to Python and `mcp_server.py` with the desired arguments. Example for a client using this TOML shape:

```toml
[mcp_servers.memoryhub]
command = '<FULL_PATH_TO_PYTHON>'
args = ['<CODE>/mcp_server.py', '--memory-dir', '<DATA>', '--agent', 'alpha']
```

Client settings and locations vary by product and version. Replace the placeholders and use your client's actual documented format. Restart or reload the client and check it exposes `mem_list`, `mem_search_index`, `mem_get_details`, `mem_save`, `mem_deprecate`, and `mem_purge`. A read-only `mem_list` on a new database may correctly return an empty list.

If you want to test writing, use an explicitly identified fictional record, then read it back. Do not store passwords, tokens or keys. Add instructions telling your agent when to use memory only if you want those instructions in your environment.

## 5. View and back up

Viewer: `python <CODE>/view_memory.py --memory-dir <DATA>`. It reads all discovered `.db` files and writes a temporary HTML snapshot containing their contents, including private records. Treat that file appropriately. It is a snapshot, not a live-updating web application.

Backup: `python <CODE>/backup_memory.py --memory-dir <DATA> --backup-dir <BACKUPS>`. The helper makes and checks a consistent copy of each `.db` file in the selected directory. Inspect each result. Copies of multiple databases are individual snapshots, not one atomic snapshot across all files. Store backups on another device. No schedule is installed automatically.

## 6. Restore and troubleshoot

Stop all processes using the database before a restore. Preserve the current directory and validate the selected backup separately before restoring it under the intended name. Old WAL/SHM files can contain uncheckpointed data: do not delete them blindly or mix them with the restored copy. Adapt and rehearse your recovery procedure for your environment.

If the client cannot see the tools, verify Python and code paths, arguments, FTS5, and client logs without disclosing credentials. If search misses an entry, use `mem_list` and check project, status and scope. Pagination is not a frozen snapshot while the database changes.


## 7. Thread memory (optional)

Thread memory requires `--memory-dir`; it is unavailable in single-database mode. After reloading your MCP client, confirm it exposes `mem_thread_init`, `mem_thread_save`, `mem_thread_read`, `mem_thread_list`, and `mem_thread_update_meta`. Your assistant must explicitly call these tools. Initialize with `project`, `title`, and a stable `source_conversation_id`, or an explicit unique `idempotency_key` if the client cannot provide a reliable ID. Retain the returned identifier. Pass the correct `source_conversation_id` to save and read a synthetic checkpoint, then verify the result. Never infer a conversation ID from an unrelated session ID.

The backup command also snapshots databases under the thread directory. It processes all recognized agent directories in the chosen memory directory; run it only where you are authorized to back up all those files. Test restoration in a separate directory and preserve existing files. The local viewer includes checkpoint content, while network export is disabled in this public package.
