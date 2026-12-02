#!/usr/bin/env python3
"""
Dedykowana przeglądarka pamięci długoterminowej (MEM-PROJECT).
Odczytuje bazy: shared_memory.db, ag_memory.db, codex_memory.db
i generuje nowoczesny, lokalny podgląd HTML otwierany w przeglądarce.
"""
import os
import sys
import sqlite3
from sqlite_paths import sqlite_readonly_uri
import json
import html
import webbrowser
import tempfile
from datetime import datetime

MEMORY_DIR = os.path.join(os.path.expanduser("~"), "Documents", "_memory")


def discover_databases(memory_dir: str):
    """Automatycznie wykrywa wszystkie bazy *.db w katalogu pamięci (shared + prywatne)."""
    if not os.path.isdir(memory_dir):
        return []
    dbs = []
    for fname in sorted(os.listdir(memory_dir)):
        if not fname.lower().endswith(".db"):
            continue
        full = os.path.join(memory_dir, fname)
        if not os.path.isfile(full):
            continue
        stem = os.path.splitext(fname)[0].lower()
        if stem == "shared_memory":
            dbs.append({"name": "Wspólna (Shared)", "file": fname, "scope": "shared", "badge_class": "badge-shared"})
        elif stem.endswith("_memory"):
            agent_name = stem[:-7]
            badge = "badge-codex" if agent_name == "codex" else "badge-ag"
            dbs.append({"name": f"Prywatna {agent_name.upper()}", "file": fname, "scope": agent_name, "badge_class": badge})
        else:
            dbs.append({"name": stem, "file": fname, "scope": stem, "badge_class": "badge-ag"})
    return dbs


def load_items(memory_dir: str = MEMORY_DIR):
    all_items = []
    for db_info in discover_databases(memory_dir):
        db_path = os.path.join(memory_dir, db_info["file"])
        if not os.path.exists(db_path):
            continue
        try:
            conn = sqlite3.connect(sqlite_readonly_uri(db_path), uri=True)
            cur = conn.cursor()
            cur.execute("""
                SELECT id, project, author, created_at, last_verified_at,
                       entry_type, title, content, source_ref, tags, status, superseded_by
                FROM memory_items
                ORDER BY created_at DESC
            """)
            rows = cur.fetchall()
            conn.close()
            for r in rows:
                all_items.append({
                    "id": r[0],
                    "project": r[1] or "",
                    "author": r[2] or "",
                    "created_at": r[3] or "",
                    "last_verified_at": r[4] or "",
                    "entry_type": r[5] or "",
                    "title": r[6] or "",
                    "content": r[7] or "",
                    "source_ref": r[8] or "",
                    "tags": r[9] or "",
                    "status": r[10] or "aktywny",
                    "superseded_by": r[11] or "",
                    "db_name": db_info["name"],
                    "scope": db_info["scope"],
                    "badge_class": db_info["badge_class"]
                })
        except Exception as e:
            print(f"Uwaga przy odczycie {db_info['file']}: {e}", file=sys.stderr)
    return all_items

def load_threads(memory_dir, include_content=False, limit=50):
    """Portal: metadane i tytuły; tryb lokalny może zawierać pełne treści."""
    index=os.path.join(memory_dir, "threads", "threads_index.db")
    if not os.path.isfile(index): return [], 0
    conn=sqlite3.connect(sqlite_readonly_uri(index),uri=True)
    conn.row_factory=sqlite3.Row
    try:
        total=conn.execute("SELECT count(*) FROM threads_registry").fetchone()[0]
        rows=[dict(r) for r in conn.execute("SELECT * FROM threads_registry ORDER BY updated_at DESC LIMIT ?",(limit,))]
    finally: conn.close()
    root=os.path.abspath(os.path.join(memory_dir,"threads"))
    for row in rows:
        path=os.path.abspath(os.path.join(root,row["rel_path"]))
        row["summary"] = []
        if os.path.commonpath([root,path]) != root or not os.path.isfile(path): continue
        try:
            c=sqlite3.connect(sqlite_readonly_uri(path),uri=True)
            c.row_factory=sqlite3.Row
            try:
                columns="title,content" if include_content else "title"
                row["summary"]=[dict(r) for r in c.execute("SELECT "+columns+" FROM memory_items WHERE status='aktywny' ORDER BY created_at DESC LIMIT 3")]
            finally: c.close()
        except sqlite3.Error:
            row["summary_error"] = "Nie można odczytać bazy"
    return rows,total

def threads_html(rows,total,include_content=False):
    chunks=[f'<section><h2>Wątki ({len(rows)} z {total}; ostatnie 50)</h2>']
    for row in rows:
        esc=lambda v: html.escape(str(v or ""),quote=True)
        chunks.append('<article class="card"><strong>'+esc(row['title'])+'</strong> — '+esc(row['owner_agent'])+' / '+esc(row['primary_project'])+' / '+esc(row['status'])+'<br>')
        chunks.append('<small>'+esc(row['db_filename'])+' · wpisów: '+str(row['entry_count'])+'</small><ul>')
        for item in row.get('summary',[]):
            chunks.append('<li>'+esc(item['title'])+(': '+esc(item['content']) if include_content else '')+'</li>')
        chunks.append('</ul></article>')
    return ''.join(chunks)+'</section>'

def generate_html(items, threads=None, thread_total=0, include_thread_content=False):
    total = len(items)
    shared_cnt = sum(1 for x in items if x["scope"] == "shared")
    ag_cnt = sum(1 for x in items if x["scope"] == "ag")
    codex_cnt = sum(1 for x in items if x["scope"] == "codex")
    private_cnt = total - shared_cnt - ag_cnt - codex_cnt
    scopes = sorted({(str(x["scope"]), str(x["db_name"])) for x in items})
    scope_buttons = ''.join(
        f'<button class="filter-btn" data-scope="{html.escape(scope, quote=True)}">{html.escape(label)}</button>'
        for scope, label in scopes if scope != 'all'
    )
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    items_json = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    thread_section = threads_html(threads or [],thread_total,include_thread_content)

    return f"""<!DOCTYPE html>
<html lang="pl">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
  <meta http-equiv="Pragma" content="no-cache">
  <meta http-equiv="Expires" content="0">
  <title>Podgląd Pamięci Długoterminowej (MEM-PROJECT)</title>
  <style>
    :root {{
      --bg: #0f172a;
      --card-bg: #1e293b;
      --card-border: #334155;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --accent: #38bdf8;
      --shared-bg: #0369a1;
      --ag-bg: #4f46e5;
      --codex-bg: #059669;
      --deprecated-bg: #7f1d1d;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 24px;
      line-height: 1.5;
    }}
    .container {{
      max-width: 1200px;
      margin: 0 auto;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 24px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--card-border);
    }}
    h1 {{
      font-size: 24px;
      font-weight: 700;
      color: var(--accent);
      display: flex;
      align-items: center;
      gap: 10px;
    }}
    .stats-bar {{
      display: flex;
      gap: 12px;
      margin-top: 8px;
    }}
    .stat-pill {{
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      padding: 6px 14px;
      border-radius: 9999px;
      font-size: 13px;
      color: var(--text-muted);
    }}
    .stat-pill strong {{
      color: var(--text);
    }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 24px;
      background: var(--card-bg);
      padding: 16px;
      border-radius: 12px;
      border: 1px solid var(--card-border);
    }}
    .search-input {{
      flex: 1;
      min-width: 260px;
      background: #0b1120;
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 10px 16px;
      border-radius: 8px;
      font-size: 14px;
      outline: none;
    }}
    .search-input:focus {{
      border-color: var(--accent);
    }}
    .filter-btn {{
      background: #0b1120;
      border: 1px solid var(--card-border);
      color: var(--text-muted);
      padding: 8px 16px;
      border-radius: 8px;
      cursor: pointer;
      font-size: 13px;
      font-weight: 500;
      transition: all 0.2s;
    }}
    .filter-btn:hover {{
      background: #1e293b;
      color: var(--text);
    }}
    .sort-select {{
      background: #0b1120;
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 13px;
      outline: none;
      cursor: pointer;
      transition: border-color 0.2s;
    }}
    .sort-select:focus, .sort-select:hover {{
      border-color: var(--accent);
    }}
    .meta-clickable {{
      cursor: pointer;
      padding: 2px 6px;
      border-radius: 4px;
      transition: background 0.2s, color 0.2s;
      user-select: none;
    }}
    .meta-clickable:hover {{
      background: #334155;
      color: #fff;
    }}
    .filter-btn.active {{
      background: var(--accent);
      color: #0b1120;
      border-color: var(--accent);
      font-weight: 700;
    }}
    .cards-grid {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 16px;
    }}
    .card {{
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 18px;
      transition: border-color 0.2s;
    }}
    .card:hover {{
      border-color: #475569;
    }}
    .card-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
      margin-bottom: 10px;
    }}
    .badges {{
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }}
    .badge {{
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      padding: 3px 8px;
      border-radius: 6px;
      letter-spacing: 0.5px;
    }}
    .badge-shared {{ background: var(--shared-bg); color: #fff; }}
    .badge-ag {{ background: var(--ag-bg); color: #fff; }}
    .badge-codex {{ background: var(--codex-bg); color: #fff; }}
    .badge-status {{ background: #334155; color: #cbd5e1; }}
    .badge-deprecated {{ background: var(--deprecated-bg); color: #fca5a5; }}
    .card-title {{
      font-size: 17px;
      font-weight: 600;
      color: #fff;
      margin-bottom: 6px;
    }}
    .card-meta {{
      font-size: 12px;
      color: var(--text-muted);
      margin-bottom: 12px;
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
    }}
    .card-meta span {{
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }}
    .card-content {{
      background: #0b1120;
      padding: 12px 16px;
      border-radius: 8px;
      font-size: 14px;
      color: #e2e8f0;
      white-space: pre-wrap;
      word-break: break-word;
      font-family: Consolas, "Courier New", monospace;
      line-height: 1.6;
      border: 1px solid #1e293b;
    }}
    .card-tags {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 12px;
    }}
    .tag-pill {{
      font-size: 11px;
      background: #334155;
      color: #94a3b8;
      padding: 3px 8px;
      border-radius: 4px;
      cursor: pointer;
    }}
    .tag-pill:hover {{
      background: var(--accent);
      color: #0b1120;
    }}
    .empty-state {{
      text-align: center;
      padding: 60px 20px;
      color: var(--text-muted);
      font-size: 16px;
    }}
  </style>
</head>
<body>
<div class="container">
  <header>
    <a href="/start/">&larr; Wróć do Portalu</a>
    <div>
      <h1>🧠 Pamięć Długoterminowa (MEM-PROJECT)</h1>
      <div class="stats-bar">
        <span class="stat-pill">Wszystkich wpisów: <strong id="cnt-total">{total}</strong></span>
        <span class="stat-pill">Wspólne: <strong id="cnt-shared">{shared_cnt}</strong></span>
        <span class="stat-pill">Prywatne AG: <strong>{ag_cnt}</strong></span>
        <span class="stat-pill">Prywatne Codex: <strong>{codex_cnt}</strong></span>
        <span class="stat-pill">Pozostałe: <strong>{private_cnt}</strong></span>
        <span class="stat-pill">Wygenerowano: <strong>{generated_at}</strong></span>
      </div>
    </div>
  </header>

  {thread_section}
  <div class="controls">
    <input type="text" id="searchInput" class="search-input" placeholder="🔍 Szukaj po tytule, tagach, treści, ID lub pliku źródłowym...">
    <div style="display:flex; gap:6px; flex-wrap:wrap;">
      <button class="filter-btn active" data-scope="all">Wszystkie bazy</button>
      {scope_buttons}
    </div>
    <div style="display:flex; align-items:center; gap:8px;">
      <span style="font-size:13px; color:var(--text-muted); font-weight:600;">⚡ Sortuj wg:</span>
      <select id="sortSelect" class="sort-select">
        <option value="date_desc">📅 Data (od najnowszych)</option>
        <option value="date_asc">📅 Data (od najstarszych)</option>
        <option value="author_asc">👤 Autor (A - Z)</option>
        <option value="author_desc">👤 Autor (Z - A)</option>
        <option value="project_asc">📁 Projekt (A - Z)</option>
        <option value="project_desc">📁 Projekt (Z - A)</option>
        <option value="title_asc">🔤 Tytuł (A - Z)</option>
      </select>
    </div>
    <div style="display:flex; gap:6px; flex-wrap:wrap;">
      <button class="filter-btn active" data-status="all">Wszystkie statusy</button>
      <button class="filter-btn" data-status="aktywny">Tylko aktywne</button>
      <button class="filter-btn" data-status="zastapiony">Zastąpione</button>
    </div>
  </div>

  <div id="cardsContainer" class="cards-grid"></div>
</div>

<script>
  const ITEMS = {items_json};
  let currentSort = 'date_desc';
  let currentScope = 'all';
  let currentStatus = 'all';
  let searchQuery = '';

  const searchInput = document.getElementById('searchInput');
  const cardsContainer = document.getElementById('cardsContainer');

  function render() {{
    const query = searchQuery.toLowerCase().trim();
    const filtered = ITEMS.filter(item => {{
      if (currentScope !== 'all' && item.scope !== currentScope) return false;
      if (currentStatus !== 'all' && item.status !== currentStatus) return false;
      if (!query) return true;

      return (
        item.title.toLowerCase().includes(query) ||
        item.tags.toLowerCase().includes(query) ||
        item.content.toLowerCase().includes(query) ||
        item.id.toLowerCase().includes(query) ||
        item.source_ref.toLowerCase().includes(query) ||
        item.author.toLowerCase().includes(query) ||
        item.entry_type.toLowerCase().includes(query)
      );
    }});

    filtered.sort((a, b) => {{
      switch (currentSort) {{
        case 'date_asc':
          return (a.created_at || '').localeCompare(b.created_at || '');
        case 'date_desc':
          return (b.created_at || '').localeCompare(a.created_at || '');
        case 'author_asc':
          return (a.author || '').localeCompare(b.author || '', 'pl', {{ sensitivity: 'base' }}) || (b.created_at || '').localeCompare(a.created_at || '');
        case 'author_desc':
          return (b.author || '').localeCompare(a.author || '', 'pl', {{ sensitivity: 'base' }}) || (b.created_at || '').localeCompare(a.created_at || '');
        case 'project_asc':
          return (a.project || '').localeCompare(b.project || '', 'pl', {{ sensitivity: 'base' }}) || (b.created_at || '').localeCompare(a.created_at || '');
        case 'project_desc':
          return (b.project || '').localeCompare(a.project || '', 'pl', {{ sensitivity: 'base' }}) || (b.created_at || '').localeCompare(a.created_at || '');
        case 'title_asc':
          return (a.title || '').localeCompare(b.title || '', 'pl', {{ sensitivity: 'base' }});
        default:
          return (b.created_at || '').localeCompare(a.created_at || '');
      }}
    }});

    if (filtered.length === 0) {{
      cardsContainer.innerHTML = '<div class="empty-state">Brak wpisów spełniających kryteria wyszukiwania.</div>';
      return;
    }}

    cardsContainer.innerHTML = filtered.map(item => {{
      const tagsHtml = item.tags ? item.tags.split(/\\s+/).filter(Boolean).map(t => `<span class="tag-pill" data-tag="${{escapeHtml(t)}}">#${{escapeHtml(t)}}</span>`).join('') : '';
      const isDeprecated = item.status === 'zastapiony' || item.status === 'zastąpiony';
      const statusBadge = isDeprecated
        ? `<span class="badge badge-deprecated">Zastąpiony (${{escapeHtml(item.superseded_by || 'brak id')}})</span>`
        : `<span class="badge badge-status">${{escapeHtml(item.status)}}</span>`;

      return `
        <div class="card">
          <div class="card-header">
            <div>
              <div class="badges">
                <span class="badge ${{item.badge_class}}">${{escapeHtml(item.db_name)}}</span>
                ${{statusBadge}}
                <span class="badge badge-status">${{escapeHtml(item.entry_type)}}</span>
                <span class="badge badge-status">ID: ${{escapeHtml(item.id)}}</span>
              </div>
              <h2 class="card-title" style="margin-top:8px;">${{escapeHtml(item.title)}}</h2>
            </div>
          </div>
          <div class="card-meta">
            <span class="meta-clickable" onclick="toggleSort('author')" title="Kliknij, aby posortować wg Autora">👤 Autor: <strong>${{escapeHtml(item.author)}}</strong></span>
            <span class="meta-clickable" onclick="toggleSort('project')" title="Kliknij, aby posortować wg Projektu">📁 Projekt: <strong>${{escapeHtml(item.project)}}</strong></span>
            <span class="meta-clickable" onclick="toggleSort('date')" title="Kliknij, aby posortować wg Daty">📅 Data: ${{escapeHtml(item.created_at ? item.created_at.substring(0, 19).replace('T', ' ') : '-')}}</span>
            <span>📌 Źródło: <code style="color:var(--accent);">${{escapeHtml(item.source_ref)}}</code></span>
          </div>
          <div class="card-content">${{escapeHtml(item.content)}}</div>
          ${{tagsHtml ? `<div class="card-tags">${{tagsHtml}}</div>` : ''}}
        </div>
      `;
    }}).join('');
  }}

  function escapeHtml(str) {{
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }}

  document.addEventListener("click", e => {{
    const tag=e.target.closest(".tag-pill[data-tag]");
    if (tag) setTag(tag.dataset.tag);
  }});

  function setTag(tag) {{
    searchInput.value = tag;
    searchQuery = tag;
    render();
  }}

  function toggleSort(type) {{
    const sortSelect = document.getElementById('sortSelect');
    if (type === 'author') {{
      currentSort = (currentSort === 'author_asc') ? 'author_desc' : 'author_asc';
    }} else if (type === 'project') {{
      currentSort = (currentSort === 'project_asc') ? 'project_desc' : 'project_asc';
    }} else if (type === 'date') {{
      currentSort = (currentSort === 'date_desc') ? 'date_asc' : 'date_desc';
    }}
    if (sortSelect) sortSelect.value = currentSort;
    render();
  }}

  const sortSelect = document.getElementById('sortSelect');
  if (sortSelect) {{
    sortSelect.addEventListener('change', e => {{
      currentSort = e.target.value;
      render();
    }});
  }}

  searchInput.addEventListener('input', e => {{
    searchQuery = e.target.value;
    render();
  }});

  document.querySelectorAll('button[data-scope]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('button[data-scope]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentScope = btn.dataset.scope;
      render();
    }});
  }});

  document.querySelectorAll('button[data-status]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('button[data-status]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentStatus = btn.dataset.status;
      render();
    }});
  }});

  render();
</script>
</body>
</html>"""

def export_qnap_web(html_content: str, strict: bool = False) -> bool:
    """Automatic network export is disabled in the public edition."""
    if strict:
        raise RuntimeError("Network export is not configured in the public edition")
    return False


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Podgląd pamięci długoterminowej MemoryHub")
    parser.add_argument("--memory-dir", default=MEMORY_DIR, help="Katalog z plikami .db pamięci")
    parser.add_argument("--qnap-only", action="store_true", help="Aktualizuj tylko portal QNAP")
    parser.add_argument("--no-open", action="store_true", help="Nie otwieraj przeglądarki po wygenerowaniu.")
    args = parser.parse_args()

    items = load_items(memory_dir=args.memory_dir)
    portal_threads, thread_total = load_threads(args.memory_dir, include_content=False)
    portal_html = generate_html(items, portal_threads, thread_total, False)
    exported = export_qnap_web(portal_html, strict=args.qnap_only)
    if args.qnap_only:
        return 0 if exported else 1
    local_threads, thread_total = load_threads(args.memory_dir, include_content=True)
    html_content = generate_html(items, local_threads, thread_total, True)
    out_path = os.path.join(tempfile.gettempdir(), "podglad_pamieci.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Załadowano {len(items)} wpisów z {args.memory_dir}.")
    if not args.no_open:
        print(f"Otwieram podgląd w przeglądarce: {out_path}")
        webbrowser.open(f"file:///{out_path.replace(os.sep, '/')}")

if __name__ == "__main__":
    sys.exit(main() or 0)
