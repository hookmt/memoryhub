# Architecture and limitations / Architektura i ograniczenia

## Data flow

An MCP client launches `mcp_server.py` as a subprocess. The native stdio implementation reads and writes JSON-RPC messages. In single-database mode it opens `MemoryEngine`; with `--memory-dir` and `--agent` it uses `MemoryHub`, which routes to `shared_memory.db` and `<agent>_memory.db`. The `--agent` identifier accepts ASCII letters, numbers, underscore and hyphen; the server normalizes it to lower case.

The database uses SQLite and FTS5 with a simple Polish stemming heuristic. Search returns compact metadata; selected IDs can be fetched in detail. Search is approximate and can omit relevant items. `mem_list` provides a paginated metadata list with explicit consistency limitations under concurrent changes.

Writes use scope `shared` or `private` in multi-database mode. A colliding ID without an explicit scope is rejected by mutating deprecate and purge; detail retrieval with scope `all` can return both records. In single-database mode the read scope is `all`, and nonempty write scopes are rejected. Validate these behaviours through the included tests and your actual client.

## Security model

One OS account can access the database files it owns. MCP routing does not isolate processes or users at the operating-system level. The local viewer intentionally reads all `.db` files in the selected directory and renders a temporary HTML snapshot. Treat the snapshot as sensitive and remove it through your normal process when no longer needed. Do not expose it on a web server without a separate security review.

The P04 filter and reference formatting are best-effort aids, not a secret vault, authentication layer or guaranteed prompt-injection defense. Never intentionally put credentials in memory; verify facts and action permissions independently.

## Durability

SQLite uses WAL. A consistent backup is made with `VACUUM INTO`, followed by `integrity_check` in the helper. It scans all `.db` files in the specified directory; review the directory before using it. It is not scheduled automatically and a successful backup has not established recovery on every platform. SQLite backups of separate database files are taken individually, not as one cross-database transactional snapshot.

## Client and platform support

The tests use Python's standard library, temporary databases and native stdio. Optional FastMCP and clients other than those explicitly tested remain unverified. Configuration locations and schema may differ between client versions. No implicit synchronization, hosted service, semantic embeddings or turnkey multi-machine replication is provided.
