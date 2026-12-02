# -*- coding: utf-8 -*-
"""
Serwer MCP dla projektu pamięci długoterminowej ag-mem / codex-mem (v0.2).
Udostępnia narzędzia pamięci przez protokół Model Context Protocol (stdio).

Architektura hybrydowa:
1. Tryb natywny (Pure Python stdio JSON-RPC 2.0): zero zewnętrznych zależności,
   działa na każdym standardowym interpreterze Python 3.10+.
   Odporny na błędne żądania JSON i wyjątki (nie kończy procesu przy pojedynczym błędzie).
2. Tryb FastMCP: opcjonalny, uruchamiany przy obecności biblioteki fastmcp
   lub z flagą --fastmcp.

Domyślna baza danych: :memory: (izolacja procesu w pamięci RAM; na etapie PoC nie tworzy
wspólnych plików na udziale sieciowym SMB/S:).

Dostepne narzedzia MCP:
- mem_list: Stronicowany spis lekkich metadanych wpisow (bez content) z filtrami, licznikami i detekcja kolizji ID
- mem_search_index: Etap 1 Smart Search (lekki indeks pasujacych wpisow)
- mem_get_details: Etap 2 Smart Search (szczegoly wybranych wpisow jako blok referencyjny, z opcjonalnym scope)
- mem_save: Zapis nowego faktu/decyzji z heurystyczna walidacja P04 (druga linia obrony)
- mem_deprecate: Oznaczenie wpisu jako zastapiony (fail-closed przy kolizji ID bez jawnego scope)
- mem_purge: Usuniecie wpisu z tabeli bazy (secure_delete) i indeksu FTS5 (fail-closed przy kolizji ID bez jawnego scope)
"""

import sys
import os
import json
import argparse
import socket
import subprocess
from typing import List, Dict, Any, Optional, Union

# Wymuszenie kodowania UTF-8 na stdio (kluczowe na Windowsie, gdzie domyślnie jest cp1250)
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Dołączenie ścieżki bieżącego katalogu dla importu silnika
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from engine_poc import (
    MemoryEngine,
    MemoryHub,
    SecurityException,
    AmbiguousMemoryIdError,
    VALID_READ_SCOPES,
    MAX_LIST_LIMIT,
)

DEFAULT_DB_PATH = ":memory:"
def _trigger_qnap_web_refresh(engine: Union[MemoryEngine, MemoryHub]) -> None:
    """Public edition does not export private data automatically."""
    return

# Schematy narzędzi dla natywnego trybu MCP
TOOLS_DEFINITIONS = [
    {
        "name": "mem_list",
        "description": (
            "Zwraca stronicowany spis lekkich metadanych wpisów (bez pola content) z filtrami projektu, "
            "statusu i zasięgu (tylko baza wspólna oraz własna prywatna bieżącego agenta), w stabilnym "
            "porządku (scope ASC, id ASC), wraz z licznikami i raportem duplicate_ids przy kolizji ID. "
            "OGRANICZENIE: paginacja offset/limit przedstawia bieżący stan i nie gwarantuje zamrożonej "
            "migawki, jeśli baza zmienia się między wywołaniami stron."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Opcjonalny filtr organizacyjny projektu (np. 'HOME', 'PROJECT', 'GLOBAL')."
                },
                "status": {
                    "type": "string",
                    "description": "Filtr statusu wpisu: 'all' (domyślnie), 'aktywny', 'zastapiony', 'wycofany'.",
                    "default": "all"
                },
                "scope": {
                    "type": "string",
                    "description": "Zasięg spisu: 'all' (domyślnie: wspólna + własna prywatna), 'shared' (tylko wspólna), 'private' (tylko własna prywatna).",
                    "default": "all"
                },
                "limit": {
                    "type": "integer",
                    "description": f"Maksymalna liczba wpisów na stronie (1..{MAX_LIST_LIMIT}, domyślnie 50).",
                    "default": 50
                },
                "offset": {
                    "type": "integer",
                    "description": "Przesunięcie początku strony (liczba całkowita >= 0, domyślnie 0).",
                    "default": 0
                }
            },
            "required": []
        }
    },
    {
        "name": "mem_search_index",
        "description": "Etap 1 Smart Search (Progressive Disclosure): przeszukuje bazę pamięci i zwraca lekki indeks pasujących wpisów z filtrem fleksyjnym dla języka polskiego.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Słowa kluczowe lub zapytanie w języku naturalnym (np. 'wentylator rekuperatora', 'bateria studio')"
                },
                "project": {
                    "type": "string",
                    "description": "Opcjonalny filtr organizacyjny projektu (np. 'HOME', 'PROJECT', 'GLOBAL'). Jeśli brak, przeszukuje wszystkie wpisy."
                },
                "limit": {
                    "type": "integer",
                    "description": "Maksymalna liczba zwracanych wpisów w indeksie (domyślnie 5).",
                    "default": 5
                },
                "scope": {
                    "type": "string",
                    "description": "Zasięg przeszukiwania: 'all' (domyślnie: wspólna + prywatna), 'shared' (tylko wspólna), 'private' (tylko własna prywatna).",
                    "default": "all"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "mem_get_details",
        "description": (
            "Etap 2 Smart Search: pobiera pełną treść dla wskazanych identyfikatorów. "
            "W trybie scope='all' (domyślnym) zwraca wszystkie dopasowane rekordy z obu baz "
            "(w tym oba rekordy przy kolizji ID między shared i private, oznaczone zakresem)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lista identyfikatorów wpisów (np. ['mem-001', 'mem-003']) uzyskanych z mem_search_index lub mem_list."
                },
                "as_evidence_block": {
                    "type": "boolean",
                    "description": "Czy formatować jako pasywny blok referencyjny (True, domyślnie) czy surowy JSON (False).",
                    "default": True
                },
                "scope": {
                    "type": "string",
                    "description": "Opcjonalny filtr zasięgu: 'all' (domyślnie: wspólna + własna prywatna), 'shared', 'private'.",
                    "default": "all"
                }
            },
            "required": ["item_ids"]
        }
    },
    {
        "name": "mem_save",
        "description": "Zapisuje nowy wpis do pamięci długoterminowej z heurystyczną walidacją P04 pól i tagów (druga linia obrony; nie zastępuje wykluczenia źródeł).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Identyfikator projektu (np. 'HOME', 'PROJECT', 'GLOBAL')."
                },
                "title": {
                    "type": "string",
                    "description": "Zwięzły tytuł wpisu podsumowujący fakt lub decyzję."
                },
                "content": {
                    "type": "string",
                    "description": "Pełna treść merytoryczna faktu, ustalenia lub decyzji architektonicznej."
                },
                "source_ref": {
                    "type": "string",
                    "description": "Odnośnik do kanonicznego źródła (np. 'NOTATNIK.md:L120', 'docs/procedure.md#section')."
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lista tagów ułatwiających wyszukiwanie (np. ['sprzet', 'rekuperacja', 'wentylator'])."
                },
                "author": {
                    "type": "string",
                    "description": "Autor wpisu ('agent', 'user'). Domyślnie 'AG'.",
                    "default": "AG"
                },
                "entry_type": {
                    "type": "string",
                    "description": "Typ wpisu ('decyzja_projektowa', 'fakt_sprzetowy', 'regula_operacyjna', 'stan_infrastruktury'). Domyślnie 'decyzja_projektowa'.",
                    "default": "decyzja_projektowa"
                },
                "item_id": {
                    "type": "string",
                    "description": "Opcjonalny własny identyfikator wpisu. Jeśli istnieje, sprawdzana jest zgodność projektu."
                },
                "created_at": {
                    "type": "string",
                    "description": "Opcjonalny znacznik czasu utworzenia ISO (np. przy imporcie danych archiwalnych)."
                },
                "last_verified_at": {
                    "type": "string",
                    "description": "Opcjonalny znacznik czasu faktycznej weryfikacji. Jeśli brak przy nowym wpisie, status weryfikacji pozostaje pusty."
                },
                "scope": {
                    "type": "string",
                    "description": "Zasięg zapisu: 'shared' (domyślnie: baza wspólna dla obu agentów) lub 'private' (własna baza prywatna agenta).",
                    "default": "shared"
                }
            },
            "required": ["project", "title", "content", "source_ref", "tags"]
        }
    },
    {
        "name": "mem_deprecate",
        "description": (
            "Oznacza wpis jako zastąpiony/historyczny bez fizycznego usuwania i bez fałszowania daty weryfikacji. "
            "Jeśli ten sam item_id istnieje w bazie shared i private, bez jawnego parametru scope operacja kończy się błędem niejednoznaczności."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {
                    "type": "string",
                    "description": "Identyfikator wpisu do unieważnienia (np. 'mem-002')."
                },
                "superseded_by": {
                    "type": "string",
                    "description": "Opcjonalny identyfikator nowego wpisu, który zastąpił bieżący."
                },
                "scope": {
                    "type": "string",
                    "description": "Opcjonalny zasięg bazy docelowej ('shared' lub 'private'). Wymagany przy kolizji ID w obu bazach."
                }
            },
            "required": ["item_id"]
        }
    },
    {
        "name": "mem_purge",
        "description": (
            "Usuwa wpis z tabeli SQLite (secure_delete włączone) oraz indeksu FTS5. "
            "Nie gwarantuje wyczyszczenia struktur cieni FTS, nieskonsolidowanego WAL ani zewnętrznych kopii/migawek. "
            "Jeśli ten sam item_id istnieje w bazie shared i private, bez jawnego parametru scope operacja kończy się błędem niejednoznaczności."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {
                    "type": "string",
                    "description": "Identyfikator wpisu do fizycznego skasowania."
                },
                "scope": {
                    "type": "string",
                    "description": "Opcjonalny zasięg bazy docelowej ('shared' lub 'private'). Wymagany przy kolizji ID w obu bazach."
                }
            },
            "required": ["item_id"]
        }
    }
]

# Wątki wymagają jawnej tożsamości rozmowy w każdym wywołaniu.
_THREAD_FIELDS = {
    "project": {"type":"string"}, "title": {"type":"string"}, "content": {"type":"string"},
    "source_conversation_id": {"type":"string"}, "idempotency_key": {"type":"string"},
    "request_id": {"type":"string"}, "initial_note": {"type":"string"}, "entry_type": {"type":"string"},
    "source_ref": {"type":"string"}, "supersede_id": {"type":"string"}, "promoted_to": {"type":"string"},
    "thread_slug": {"type":"string"}, "query": {"type":"string"}, "status": {"type":"string"},
    "owner_agent": {"type":"string"}, "distilled_at": {"type":"string"},
    "item_ids": {"type":"array","items":{"type":"string"}}, "tags": {"type":"array","items":{"type":"string"}},
    "include_deprecated": {"type":"boolean"}, "allow_other_agent": {"type":"boolean"},
    "include_other_agent": {"type":"boolean"}, "limit": {"type":"integer"}, "offset": {"type":"integer"}
}
for _name, _fields, _required in (
    ("mem_thread_init", "project title source_conversation_id idempotency_key initial_note request_id", "project title"),
    ("mem_thread_save", "source_conversation_id title content project entry_type tags source_ref supersede_id request_id promoted_to", "source_conversation_id title content"),
    ("mem_thread_update_meta", "source_conversation_id title status request_id distilled_at", "source_conversation_id"),
    ("mem_thread_list", "project status query limit offset include_other_agent", ""),
    ("mem_thread_read", "source_conversation_id thread_slug query item_ids include_deprecated allow_other_agent owner_agent", ""),
):
    TOOLS_DEFINITIONS.append({"name":_name, "description":"Pamięć wątku; cudzy odczyt wyłącznie za zgodą właściciela.",
      "inputSchema":{"type":"object", "properties":{f:_THREAD_FIELDS[f] for f in _fields.split()}, "required":_required.split()}})
for _tool in TOOLS_DEFINITIONS:
    if _tool["name"] == "mem_purge":
        _tool["inputSchema"]["properties"]["source_conversation_id"] = {"type":"string"}
        _tool["description"] += " Dla scope=thread wymagany source_conversation_id. Usunięcie nie usuwa historycznych kopii ani HTML."

def _parse_strict_int(val: Any, name: str) -> int:
    """Wymusza ścisły typ int (odrzuca bool, float, str)."""
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Parametr {name} musi być liczbą całkowitą (int).")
    return val


def _validate_single_db_read_scope(scope: Any) -> None:
    """W trybie pojedynczej bazy akceptuje wyłącznie domyślny zakres 'all' (brak podziału na shared/private)."""
    scope_norm = str(scope).strip().lower() if scope is not None else "all"
    if scope_norm != "all":
        raise ValueError(
            f"Parametr scope='{scope}' nie jest obsługiwany w trybie pojedynczej bazy danych (dozwolony wyłącznie 'all')."
        )


def handle_tool_call(engine: Union[MemoryEngine, MemoryHub], name: str, args: Dict[str, Any]) -> str:
    """Wspólny handler wywołań narzędzi dla obu trybów transportu."""
    if name.startswith("mem_thread_") or (name == "mem_purge" and args.get("scope") == "thread"):
        try:
            if not isinstance(engine, MemoryHub):
                raise ValueError("Pamięć wątków wymaga --memory-dir")
            schema = next((t["inputSchema"] for t in TOOLS_DEFINITIONS if t["name"] == name), None)
            if schema is None: raise ValueError("Nieznane narzędzie")
            unknown = set(args) - set(schema["properties"])
            if unknown: raise ValueError("Nieznane argumenty: " + ", ".join(sorted(unknown)))
            for field, value in args.items():
                if value is None: continue
                typ = schema["properties"][field].get("type")
                valid = ((typ == "boolean" and type(value) is bool) or
                         (typ == "integer" and type(value) is int) or
                         (typ == "string" and isinstance(value, str)) or
                         (typ == "array" and isinstance(value, list) and all(isinstance(v,str) for v in value)))
                if not valid: raise ValueError("Nieprawidłowy typ argumentu: " + field)
            from thread_memory import ThreadMemoryManager
            manager = ThreadMemoryManager(engine.memory_dir, engine.agent_id, host=getattr(engine, "thread_host", None), read_only=name in ("mem_thread_list", "mem_thread_read"))
            dispatch = {"mem_thread_init": manager.init, "mem_thread_save": manager.save,
                        "mem_thread_update_meta": manager.update_meta, "mem_thread_list": manager.list,
                        "mem_thread_read": manager.read}
            if name == "mem_purge":
                result = manager.purge(args.get("source_conversation_id", ""), args.get("item_id", ""))
            else:
                result = dispatch[name](**args)
            if name == "mem_purge" and not result:
                return json.dumps({"status":"not_found", "result":False}, ensure_ascii=False)
            if name in ("mem_thread_init", "mem_thread_save", "mem_thread_update_meta", "mem_purge"):
                _trigger_qnap_web_refresh(engine)
            return json.dumps({"status":"ok", "result":result}, ensure_ascii=False, indent=2)
        except SecurityException as err:
            return json.dumps({"status":"security_rejected", "error":str(err)}, ensure_ascii=False)
        except Exception as err:
            return json.dumps({"status":"error", "error":f"{type(err).__name__}: {err}"}, ensure_ascii=False)

    elif name == "mem_list":
        project = args.get("project") or None
        status = args.get("status", "all")
        scope = args.get("scope", "all")
        raw_limit = args.get("limit", 50)
        raw_offset = args.get("offset", 0)
        try:
            limit = _parse_strict_int(raw_limit, "limit")
            offset = _parse_strict_int(raw_offset, "offset")
            if isinstance(engine, MemoryHub):
                payload = engine.list_memories(
                    project=project, status=status, scope=scope, limit=limit, offset=offset
                )
            else:
                _validate_single_db_read_scope(scope)
                payload = engine.list_memories(
                    project=project, status=status, limit=limit, offset=offset
                )
            response = {"status": "ok" if payload["total_count"] > 0 else "empty"}
            response.update(payload)
            return json.dumps(response, ensure_ascii=False, indent=2)
        except ValueError as val_err:
            return json.dumps({"status": "invalid_argument", "error": str(val_err)}, ensure_ascii=False, indent=2)
        except Exception as err:
            return json.dumps({"status": "error", "error": f"{type(err).__name__}: {str(err)}"}, ensure_ascii=False, indent=2)

    elif name == "mem_search_index":
        query = args.get("query", "")
        project = args.get("project") or None
        raw_limit = args.get("limit", 5)
        scope = args.get("scope", "all")
        try:
            limit = _parse_strict_int(raw_limit, "limit")
            if isinstance(engine, MemoryHub):
                results = engine.search_index(query=query, project=project, scope=scope, limit=limit)
            else:
                _validate_single_db_read_scope(scope)
                results = engine.search_index(query=query, project=project, limit=limit)
            if not results:
                return json.dumps({"status": "empty", "message": f"Brak wyników dla zapytania '{query}'", "results": []}, ensure_ascii=False, indent=2)
            return json.dumps({"status": "ok", "count": len(results), "results": results}, ensure_ascii=False, indent=2)
        except ValueError as val_err:
            return json.dumps({"status": "invalid_argument", "error": str(val_err)}, ensure_ascii=False, indent=2)

    elif name == "mem_get_details":
        item_ids = args.get("item_ids", [])
        as_evidence = args.get("as_evidence_block", True)
        scope = args.get("scope", "all")
        try:
            if isinstance(engine, MemoryHub):
                details = engine.get_details(item_ids, scope=scope)
            else:
                _validate_single_db_read_scope(scope)
                details = engine.get_details(item_ids)
            if as_evidence:
                return engine.format_as_evidence_block(details)
            return json.dumps({"status": "ok", "count": len(details), "details": details}, ensure_ascii=False, indent=2)
        except ValueError as val_err:
            return json.dumps({"status": "invalid_argument", "error": str(val_err)}, ensure_ascii=False, indent=2)

    elif name == "mem_save":
        scope = args.get("scope", "shared")
        try:
            if isinstance(engine, MemoryHub):
                item_id = engine.save_memory(
                    project=args.get("project", "GLOBAL"),
                    title=args.get("title", ""),
                    content=args.get("content", ""),
                    source_ref=args.get("source_ref", ""),
                    tags=args.get("tags", []),
                    author=args.get("author"),
                    entry_type=args.get("entry_type", "decyzja_projektowa"),
                    item_id=args.get("item_id"),
                    created_at=args.get("created_at"),
                    last_verified_at=args.get("last_verified_at"),
                    scope=scope
                )
            else:
                item_id = engine.save_memory(
                    project=args.get("project", "GLOBAL"),
                    title=args.get("title", ""),
                    content=args.get("content", ""),
                    source_ref=args.get("source_ref", ""),
                    tags=args.get("tags", []),
                    author=args.get("author", "AG"),
                    entry_type=args.get("entry_type", "decyzja_projektowa"),
                    item_id=args.get("item_id"),
                    created_at=args.get("created_at"),
                    last_verified_at=args.get("last_verified_at")
                )
            _trigger_qnap_web_refresh(engine)
            return json.dumps({"status": "ok", "message": f"Wpis zapisany pomyślnie pod ID: {item_id}", "item_id": item_id, "scope": scope}, ensure_ascii=False, indent=2)
        except SecurityException as sec_err:
            return json.dumps({"status": "security_rejected", "error": str(sec_err)}, ensure_ascii=False, indent=2)
        except Exception as err:
            return json.dumps({"status": "error", "error": f"{type(err).__name__}: {str(err)}"}, ensure_ascii=False, indent=2)

    elif name == "mem_deprecate":
        item_id = args.get("item_id", "")
        superseded_by = args.get("superseded_by")
        raw_scope = args.get("scope")
        scope = raw_scope if (raw_scope is not None and str(raw_scope).strip() != "") else None
        try:
            if isinstance(engine, MemoryHub):
                success = engine.deprecate(item_id, superseded_by, scope=scope)
            else:
                if scope is not None:
                    raise ValueError(
                        f"Parametr scope='{raw_scope}' nie jest obsługiwany w trybie pojedynczej bazy danych."
                    )
                success = engine.deprecate(item_id, superseded_by)
            if success:
                _trigger_qnap_web_refresh(engine)
                return json.dumps({"status": "ok", "message": f"Wpis {item_id} oznaczony jako zastąpiony."}, ensure_ascii=False, indent=2)
            return json.dumps({"status": "not_found", "message": f"Nie odnaleziono wpisu {item_id}."}, ensure_ascii=False, indent=2)
        except SecurityException as sec_err:
            return json.dumps({"status": "security_rejected", "error": str(sec_err)}, ensure_ascii=False, indent=2)
        except AmbiguousMemoryIdError as amb_err:
            return json.dumps({"status": "ambiguous_id", "error": str(amb_err)}, ensure_ascii=False, indent=2)
        except ValueError as val_err:
            return json.dumps({"status": "invalid_argument", "error": str(val_err)}, ensure_ascii=False, indent=2)
        except Exception as err:
            return json.dumps({"status": "error", "error": f"{type(err).__name__}: {str(err)}"}, ensure_ascii=False, indent=2)

    elif name == "mem_purge":
        item_id = args.get("item_id", "")
        raw_scope = args.get("scope")
        scope = raw_scope if (raw_scope is not None and str(raw_scope).strip() != "") else None
        try:
            if isinstance(engine, MemoryHub):
                success = engine.purge(item_id, scope=scope)
            else:
                if scope is not None:
                    raise ValueError(
                        f"Parametr scope='{raw_scope}' nie jest obsługiwany w trybie pojedynczej bazy danych."
                    )
                success = engine.purge(item_id)
            if success:
                _trigger_qnap_web_refresh(engine)
                return json.dumps({"status": "ok", "message": f"Wpis {item_id} usunięty z tabeli SQLite i indeksu FTS5 (secure_delete włączone; z zastrzeżeniem ograniczeń WAL/migawek)."}, ensure_ascii=False, indent=2)
            return json.dumps({"status": "not_found", "message": f"Nie odnaleziono wpisu {item_id}."}, ensure_ascii=False, indent=2)
        except SecurityException as sec_err:
            return json.dumps({"status": "security_rejected", "error": str(sec_err)}, ensure_ascii=False, indent=2)
        except AmbiguousMemoryIdError as amb_err:
            return json.dumps({"status": "ambiguous_id", "error": str(amb_err)}, ensure_ascii=False, indent=2)
        except ValueError as val_err:
            return json.dumps({"status": "invalid_argument", "error": str(val_err)}, ensure_ascii=False, indent=2)
        except Exception as err:
            return json.dumps({"status": "error", "error": f"{type(err).__name__}: {str(err)}"}, ensure_ascii=False, indent=2)

    else:
        return json.dumps({"status": "unknown_tool", "error": f"Nieznane narzędzie: {name}"}, ensure_ascii=False, indent=2)


def run_native_stdio_server(db_path: Optional[str] = None, memory_dir: Optional[str] = None, agent: str = "ag", host: Optional[str] = None):
    """
    Natywny serwer MCP działający w pętli JSON-RPC 2.0 przez stdio.
    Zero zależności zewnętrznych.
    Obsługuje błędy formatu JSON i parametrów bez przerywania pętli nasłuchującej.
    Obsługuje tryb pojedynczej bazy (db_path) lub tryb wielobazowy (memory_dir + agent).
    """
    if memory_dir:
        engine = MemoryHub(memory_dir=memory_dir, agent_id=agent)
        engine.thread_host = host
        if agent:
            from thread_memory import ThreadMemoryManager
            ThreadMemoryManager(memory_dir, engine.agent_id, host=host).reconcile()
    else:
        engine = MemoryEngine(db_path=db_path or DEFAULT_DB_PATH)
    stdin = sys.stdin
    stdout = sys.stdout

    while True:
        try:
            line = stdin.readline()
            if not line:
                break
                
            line = line.strip()
            if not line:
                continue

            # Bezpieczny parsing JSON
            try:
                req = json.loads(line)
            except Exception:
                res = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32700,
                        "message": "Parse error: Niepoprawny format JSON."
                    }
                }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()
                continue

            if not isinstance(req, dict):
                res = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32600,
                        "message": "Invalid Request: Żądanie musi być obiektem JSON."
                    }
                }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()
                continue

            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", {})
            if not isinstance(params, dict):
                params = {}

            # Obsługa metod protokołu MCP
            if method == "initialize":
                res = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {
                            "tools": {}
                        },
                        "serverInfo": {
                            "name": "ag-codex-memory",
                            "version": "0.3.0"
                        }
                    }
                }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()

            elif method == "notifications/initialized":
                # Powiadomienie klienta - brak odpowiedzi wymagany przez JSON-RPC
                pass

            elif method == "ping":
                res = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {}
                }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()

            elif method == "tools/list":
                res = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": TOOLS_DEFINITIONS
                    }
                }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()

            elif method == "tools/call":
                try:
                    tool_name = params.get("name", "")
                    tool_args = params.get("arguments", {})
                    if not isinstance(tool_args, dict):
                        tool_args = {}
                    output_text = handle_tool_call(engine, tool_name, tool_args)
                    
                    res = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": output_text
                                }
                            ]
                        }
                    }
                except Exception as ex:
                    res = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32603,
                            "message": f"Błąd wewnętrzny wykonania narzędzia: {type(ex).__name__}"
                        }
                    }
                stdout.write(json.dumps(res) + "\n")
                stdout.flush()

            else:
                if req_id is not None:
                    res = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32601,
                            "message": f"Method not found: {method}"
                        }
                    }
                    stdout.write(json.dumps(res) + "\n")
                    stdout.flush()

        except Exception as loop_err:
            # Globalne zabezpieczenie pętli przed zakończeniem procesu
            try:
                err_res = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32603,
                        "message": f"Nieoczekiwany błąd serwera: {type(loop_err).__name__}"
                    }
                }
                stdout.write(json.dumps(err_res) + "\n")
                stdout.flush()
            except Exception:
                pass


def run_fastmcp_server(db_path: Optional[str] = None, memory_dir: Optional[str] = None, agent: str = "ag", host: Optional[str] = None):
    """Opcjonalny tryb serwera z użyciem biblioteki fastmcp."""
    try:
        from fastmcp import FastMCP
    except ImportError:
        sys.stderr.write("Brak zainstalowanej biblioteki fastmcp. Uruchamianie w trybie natywnym stdio.\n")
        run_native_stdio_server(db_path=db_path, memory_dir=memory_dir, agent=agent, host=host)
        return

    if memory_dir:
        engine = MemoryHub(memory_dir=memory_dir, agent_id=agent)
        engine.thread_host = host
        if agent:
            from thread_memory import ThreadMemoryManager
            ThreadMemoryManager(memory_dir, engine.agent_id, host=host).reconcile()
    else:
        engine = MemoryEngine(db_path=db_path or DEFAULT_DB_PATH)
    server = FastMCP("ag-codex-memory")

    @server.tool(
        name="mem_list",
        description=(
            "Stronicowany spis lekkich metadanych wpisów (bez content) z filtrami projektu, statusu i zasięgu "
            "(wspólna + własna prywatna) w porządku (scope ASC, id ASC). Uwaga: offset/limit nie gwarantuje zamrożonej migawki."
        ),
    )
    def mem_list(project: str = "", status: str = "all", scope: str = "all", limit: int = 50, offset: int = 0) -> str:
        return handle_tool_call(
            engine,
            "mem_list",
            {"project": project or None, "status": status, "scope": scope, "limit": limit, "offset": offset},
        )

    @server.tool(name="mem_search_index", description="Etap 1 Smart Search (Progressive Disclosure): zwraca lekki indeks pasujących wpisów.")
    def mem_search_index(query: str, project: str = "", limit: int = 5, scope: str = "all") -> str:
        return handle_tool_call(engine, "mem_search_index", {"query": query, "project": project, "limit": limit, "scope": scope})

    @server.tool(name="mem_get_details", description="Etap 2 Smart Search: pobiera pełne szczegóły wyselekcjonowanych wpisów jako pasywny blok referencyjny (z opcjonalnym scope).")
    def mem_get_details(item_ids: List[str], as_evidence_block: bool = True, scope: str = "all") -> str:
        return handle_tool_call(engine, "mem_get_details", {"item_ids": item_ids, "as_evidence_block": as_evidence_block, "scope": scope})

    @server.tool(name="mem_save", description="Zapisuje nowy wpis do pamięci z heurystyczną walidacją P04 pól i tagów (druga linia obrony; nie zastępuje wykluczenia źródeł).")
    def mem_save(project: str, title: str, content: str, source_ref: str, tags: List[str], author: str = "AG", entry_type: str = "decyzja_projektowa", item_id: str = "", created_at: str = "", last_verified_at: str = "", scope: str = "shared") -> str:
        return handle_tool_call(engine, "mem_save", {
            "project": project, "title": title, "content": content,
            "source_ref": source_ref, "tags": tags, "author": author, "entry_type": entry_type,
            "item_id": item_id or None, "created_at": created_at or None, "last_verified_at": last_verified_at or None,
            "scope": scope
        })

    @server.tool(name="mem_deprecate", description="Oznacza wpis jako zastąpiony bez fizycznego usuwania i bez podbijania daty weryfikacji (fail-closed przy kolizji ID bez scope).")
    def mem_deprecate(item_id: str, superseded_by: str = "", scope: str = "") -> str:
        return handle_tool_call(engine, "mem_deprecate", {"item_id": item_id, "superseded_by": superseded_by, "scope": scope or None})

    @server.tool(name="mem_purge", description="Usuwa wpis z tabeli SQLite (secure_delete) oraz indeksu FTS5 (fail-closed przy kolizji ID bez scope).")
    def mem_purge(item_id: str, scope: str = "", source_conversation_id: str = "") -> str:
        return handle_tool_call(engine, "mem_purge", {"item_id": item_id, "scope": scope or None, "source_conversation_id": source_conversation_id or None})

    @server.tool(name="mem_thread_init")
    def mem_thread_init(project: str, title: str, source_conversation_id: str = "", idempotency_key: str = "", initial_note: str = "", request_id: str = "") -> str:
        return handle_tool_call(engine, "mem_thread_init", {"project":project,"title":title,"source_conversation_id":source_conversation_id or None,"idempotency_key":idempotency_key or None,"initial_note":initial_note or None,"request_id":request_id or None})

    @server.tool(name="mem_thread_save")
    def mem_thread_save(source_conversation_id: str, title: str, content: str, project: str = "", entry_type: str = "checkpoint", tags: Optional[List[str]] = None, source_ref: str = "watek", supersede_id: str = "", request_id: str = "", promoted_to: str = "") -> str:
        return handle_tool_call(engine, "mem_thread_save", {"source_conversation_id":source_conversation_id,"title":title,"content":content,"project":project or None,"entry_type":entry_type,"tags":tags or [],"source_ref":source_ref,"supersede_id":supersede_id or None,"request_id":request_id or None,"promoted_to":promoted_to or None})

    @server.tool(name="mem_thread_update_meta")
    def mem_thread_update_meta(source_conversation_id: str, title: str = "", status: str = "", request_id: str = "", distilled_at: str = "") -> str:
        return handle_tool_call(engine, "mem_thread_update_meta", {"source_conversation_id":source_conversation_id,"title":title or None,"status":status or None,"request_id":request_id or None,"distilled_at":distilled_at or None})

    @server.tool(name="mem_thread_list")
    def mem_thread_list(project: str = "", status: str = "all", query: str = "", limit: int = 15, offset: int = 0, include_other_agent: bool = False) -> str:
        return handle_tool_call(engine, "mem_thread_list", {"project":project or None,"status":status,"query":query or None,"limit":limit,"offset":offset,"include_other_agent":include_other_agent})

    @server.tool(name="mem_thread_read")
    def mem_thread_read(source_conversation_id: str = "", thread_slug: str = "", query: str = "", item_ids: Optional[List[str]] = None, include_deprecated: bool = False, allow_other_agent: bool = False, owner_agent: str = "") -> str:
        return handle_tool_call(engine, "mem_thread_read", {"source_conversation_id":source_conversation_id or None,"thread_slug":thread_slug or None,"query":query or None,"item_ids":item_ids,"include_deprecated":include_deprecated,"allow_other_agent":allow_other_agent,"owner_agent":owner_agent or None})

    server.run(transport="stdio")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serwer MCP Pamięci Długoterminowej ag-mem / codex-mem")
    parser.add_argument("--db-path", default=None, help="Ścieżka do pojedynczej bazy SQLite (domyślnie :memory:)")
    parser.add_argument("--memory-dir", default=None, help="Katalog baz dla architektury 3 baz (np. /path/to/memory)")
    parser.add_argument("--agent", default="ag", help="Tożsamość agenta dla bazy prywatnej (np. alpha, beta; walidowana przez MemoryHub)")
    parser.add_argument("--host", default=None, help="Identyfikator stacji (opcjonalnie, np. w testach)")
    parser.add_argument("--fastmcp", action="store_true", help="Wymuś użycie biblioteki FastMCP zamiast natywnego stdio")
    args = parser.parse_args()

    if args.fastmcp:
        run_fastmcp_server(db_path=args.db_path, memory_dir=args.memory_dir, agent=args.agent, host=args.host)
    else:
        run_native_stdio_server(db_path=args.db_path, memory_dir=args.memory_dir, agent=args.agent, host=args.host)
