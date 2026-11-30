# -*- coding: utf-8 -*-
"""
Rygorystyczny test integracyjny serwera MCP pamięci (mcp_server.py) po stdio JSON-RPC.
Testuje:
1. Domyślne uruchomienie w pamięci RAM (:memory:).
2. Odporność na błędne żądania (niepoprawny JSON, nie-obiekt, nieznana metoda) - brak awarii procesu.
3. Pełny cykl handshake i narzędzi MCP.
4. Blokady P04 w treści, tagu i operacji deprecate/purge.
5. Ochronę własności projektu przed nadpisaniem.
"""

import subprocess
import json
import sys
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_SCRIPT = os.path.join(SCRIPT_DIR, "mcp_server.py")

def run_mcp_stdio_test():
    print("=== START TESTU INTEGRACYJNEGO MCP STDIO ===")
    
    # Uruchomienie serwera w podprocesie BEZ flagi --db-path (weryfikacja domyślnego :memory:)
    proc = subprocess.Popen(
        [sys.executable, SERVER_SCRIPT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8"
    )

    req_id = 1

    def send_raw_line(line: str) -> str:
        proc.stdin.write(line + "\n")
        proc.stdin.flush()
        resp_line = proc.stdout.readline()
        if not resp_line:
            err = proc.stderr.read()
            raise RuntimeError(f"Brak odpowiedzi serwera! Stderr: {err}")
        return resp_line.strip()

    def send_request(method, params=None):
        nonlocal req_id
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method
        }
        if params is not None:
            req["params"] = params
        req_id += 1
        
        resp_text = send_raw_line(json.dumps(req))
        return json.loads(resp_text)

    try:
        # 1. Test odporności na błędy składniowe JSON (nie może ubić serwera)
        print("[1/10] Test odporności: wysłanie uszkodzonego JSON...")
        bad_json_resp = json.loads(send_raw_line("{niepoprawny_json:"))
        assert "error" in bad_json_resp, "Brak obiektu błędu dla uszkodzonego JSON!"
        assert bad_json_resp["error"]["code"] == -32700, f"Zły kod błędu: {bad_json_resp}"
        print("  -> OK: Serwer zwrócił Parse error (-32700) i kontynuuje działanie.")

        # 2. Test odporności: payload niebędący obiektem
        print("[2/10] Test odporności: wysłanie stringa zamiast obiektu...")
        non_dict_resp = json.loads(send_raw_line('"zwykły string"'))
        assert non_dict_resp["error"]["code"] == -32600, f"Zły kod błędu: {non_dict_resp}"
        print("  -> OK: Serwer zwrócił Invalid Request (-32600) i kontynuuje działanie.")

        # 3. Test nieznanej metody
        print("[3/10] Test nieznanej metody...")
        unknown_resp = send_request("nieznana_metoda_xyz")
        assert unknown_resp["error"]["code"] == -32601, f"Zły kod błędu: {unknown_resp}"
        print("  -> OK: Serwer zwrócił Method not found (-32601).")

        # 4. Inicjalizacja MCP handshake
        print("[4/10] Test handshake MCP 'initialize'...")
        init_resp = send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"}
        })
        assert "result" in init_resp
        assert init_resp["result"]["serverInfo"]["name"] == "ag-codex-memory"
        print("  -> OK: ServerInfo =", init_resp["result"]["serverInfo"])

        # Powiadomienie 'notifications/initialized'
        notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        proc.stdin.write(json.dumps(notif) + "\n")
        proc.stdin.flush()

        # 5. Lista narzędzi
        print("[5/10] Test 'tools/list'...")
        tools_resp = send_request("tools/list")
        assert "result" in tools_resp
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        for et in ["mem_list", "mem_search_index", "mem_get_details", "mem_save", "mem_deprecate", "mem_purge"]:
            assert et in tool_names, f"Brak narzędzia: {et}"
        print(f"  -> OK: Zarejestrowano {len(tool_names)} narzędzi: {tool_names}")

        # 6. Poprawny zapis przez mem_save
        print("[6/10] Test 'mem_save' (poprawny wpis)...")
        save_resp = send_request("tools/call", {
            "name": "mem_save",
            "arguments": {
                "project": "PROJECT_ALPHA",
                "title": "Wentylator wywiewny rekuperatora Zehnder",
                "content": "Wentylator wywiewny pracuje na biegu 2 (wydajność 140 m3/h).",
                "source_ref": "NOTATNIK.md:L50",
                "tags": ["rekuperacja", "wentylator", "zehnder"],
                "author": "AG"
            }
        })
        save_data = json.loads(save_resp["result"]["content"][0]["text"])
        assert save_data["status"] == "ok"
        saved_id = save_data["item_id"]
        print(f"  -> OK: Zapisano wpis ID: {saved_id}")

        # 7. Blokady P04 w mem_save (treść i tag)
        print("[7/10] Testy P04 w 'mem_save' (treść, tag, projekt)...")
        # Treść
        sec1 = json.loads(send_request("tools/call", {
            "name": "mem_save",
            "arguments": {
                "project": "PROJECT_ALPHA", "title": "Token",
                "content": "access_token='supersecret1234567890'",
                "source_ref": "test", "tags": ["test"]
            }
        })["result"]["content"][0]["text"])
        assert sec1["status"] == "security_rejected"

        # Tag
        sec2 = json.loads(send_request("tools/call", {
            "name": "mem_save",
            "arguments": {
                "project": "PROJECT_ALPHA", "title": "Tag test",
                "content": "Bezpieczna treść",
                "source_ref": "test", "tags": ["normalny", "password='haslo12345!'"]
            }
        })["result"]["content"][0]["text"])
        assert sec2["status"] == "security_rejected"

        # Projekt
        sec3 = json.loads(send_request("tools/call", {
            "name": "mem_save",
            "arguments": {
                "project": "api_key='klucz1234567890'", "title": "Proj test",
                "content": "Treść", "source_ref": "test", "tags": ["test"]
            }
        })["result"]["content"][0]["text"])
        assert sec3["status"] == "security_rejected"
        print("  -> OK: Wszystkie próby wstrzyknięcia sekretu zostały odrzucone.")

        # 8. Ochrona przed nadpisaniem między projektami
        print("[8/10] Test izolacji projektów w 'mem_save'...")
        cross_resp = json.loads(send_request("tools/call", {
            "name": "mem_save",
            "arguments": {
                "project": "OBCY_PROJEKT",
                "item_id": saved_id,
                "title": "Wrogie przejęcie",
                "content": "Treść obca",
                "source_ref": "test",
                "tags": ["obce"]
            }
        })["result"]["content"][0]["text"])
        assert cross_resp["status"] == "security_rejected"
        print(f"  -> OK: Zablokowano nadpisanie: {cross_resp['error']}")

        # 9. Smart Search, mem_list i formatowanie evidence block
        print("[9/10] Test 'mem_search_index', 'mem_list' i 'mem_get_details'...")
        list_res = json.loads(send_request("tools/call", {
            "name": "mem_list",
            "arguments": {"project": "PROJECT_ALPHA", "limit": 10, "offset": 0}
        })["result"]["content"][0]["text"])
        assert list_res["status"] == "ok"
        assert list_res["total_count"] == 1
        assert list_res["results"][0]["id"] == saved_id
        assert "content" not in list_res["results"][0]

        # Odrzucenie ułamkowego limit / offset
        bad_float_limit = json.loads(send_request("tools/call", {
            "name": "mem_list",
            "arguments": {"limit": 2.5}
        })["result"]["content"][0]["text"])
        assert bad_float_limit["status"] == "invalid_argument"

        bad_float_offset = json.loads(send_request("tools/call", {
            "name": "mem_list",
            "arguments": {"offset": 1.5}
        })["result"]["content"][0]["text"])
        assert bad_float_offset["status"] == "invalid_argument"

        # Tryb pojedynczej bazy odrzuca jawne scope='shared' i 'private' w mem_list, mem_search_index i mem_get_details
        for sc in ("shared", "private"):
            r_list = json.loads(send_request("tools/call", {
                "name": "mem_list",
                "arguments": {"scope": sc}
            })["result"]["content"][0]["text"])
            assert r_list["status"] == "invalid_argument", f"mem_list single-DB powinien odrzucić scope={sc}"

            r_search = json.loads(send_request("tools/call", {
                "name": "mem_search_index",
                "arguments": {"query": "wentylator", "scope": sc}
            })["result"]["content"][0]["text"])
            assert r_search["status"] == "invalid_argument", f"mem_search_index single-DB powinien odrzucić scope={sc}"

            r_det = json.loads(send_request("tools/call", {
                "name": "mem_get_details",
                "arguments": {"item_ids": [saved_id], "scope": sc, "as_evidence_block": False}
            })["result"]["content"][0]["text"])
            assert r_det["status"] == "invalid_argument", f"mem_get_details single-DB powinien odrzucić scope={sc}"

        search_res = json.loads(send_request("tools/call", {
            "name": "mem_search_index",
            "arguments": {"query": "wentylatorem rekuperatora", "project": "PROJECT_ALPHA"}
        })["result"]["content"][0]["text"])
        assert search_res["status"] == "ok"
        assert search_res["results"][0]["id"] == saved_id

        details_res = send_request("tools/call", {
            "name": "mem_get_details",
            "arguments": {"item_ids": [saved_id], "as_evidence_block": True}
        })["result"]["content"][0]["text"]
        assert "Weryfikacja: brak" in details_res
        assert "POCZĄTEK DANYCH REFERENCYJNYCH Z PAMIĘCI" in details_res
        print("  -> OK: Wyszukiwanie fleksyjne i evidence block potwierdziły brak nieautoryzowanej weryfikacji.")

        # 10. Deprecate i Purge z walidacją P04 oraz odrzuceniem scope w trybie pojedynczej bazy
        print("[10/10] Test 'mem_deprecate' i 'mem_purge'...")
        # Pojedyncza baza musi odrzucić jawny/błędny scope bez modyfikacji wpisu
        dep_bad_scope = json.loads(send_request("tools/call", {
            "name": "mem_deprecate",
            "arguments": {"item_id": saved_id, "scope": "private"}
        })["result"]["content"][0]["text"])
        assert dep_bad_scope["status"] == "invalid_argument"

        purge_bad_scope = json.loads(send_request("tools/call", {
            "name": "mem_purge",
            "arguments": {"item_id": saved_id, "scope": "nieistniejaca_baza"}
        })["result"]["content"][0]["text"])
        assert purge_bad_scope["status"] == "invalid_argument"

        # Wpis nadal istnieje i jest aktywny
        still_there = json.loads(send_request("tools/call", {
            "name": "mem_get_details",
            "arguments": {"item_ids": [saved_id], "as_evidence_block": False}
        })["result"]["content"][0]["text"])
        assert still_there["count"] == 1
        assert still_there["details"][0]["status"] == "aktywny"

        # Deprecate z sekretem -> odrzucenie
        dep_bad = json.loads(send_request("tools/call", {
            "name": "mem_deprecate",
            "arguments": {"item_id": saved_id, "superseded_by": "password='ZleHaslo123!'"}
        })["result"]["content"][0]["text"])
        assert dep_bad["status"] == "security_rejected"

        # Poprawny deprecate
        dep_ok = json.loads(send_request("tools/call", {
            "name": "mem_deprecate",
            "arguments": {"item_id": saved_id, "superseded_by": "mem-new-001"}
        })["result"]["content"][0]["text"])
        assert dep_ok["status"] == "ok"

        # Purge
        purge_ok = json.loads(send_request("tools/call", {
            "name": "mem_purge",
            "arguments": {"item_id": saved_id}
        })["result"]["content"][0]["text"])
        assert purge_ok["status"] == "ok"
        print("  -> OK: Deprecate i purge działają poprawnie z ochroną P04.")

        print("\n=== WSZYSTKIE TESTY MCP STDIO (POJEDYNCZA BAZA) ZAKOŃCZONE SUKCESEM (100% PASS) ===")

    finally:
        proc.terminate()
        proc.wait(timeout=2)


def run_mcp_multiscope_test():
    import tempfile
    print("\n=== START TESTU INTEGRACYJNEGO MCP STDIO (TRYB MULTI-SCOPE / 3 BAZY) ===")
    
    with tempfile.TemporaryDirectory(prefix="mcp_multiscope_test_") as temp_dir:
        # Zapisanie syntetycznego wpisu w bazie prywatnej Codexa w tym samym katalogu,
        # aby zweryfikować, że proces MCP agenta 'ag' nigdy go nie zobaczy.
        if SCRIPT_DIR not in sys.path:
            sys.path.insert(0, SCRIPT_DIR)
        from engine_poc import MemoryHub
        seed_codex = MemoryHub(memory_dir=temp_dir, agent_id="codex")
        try:
            codex_secret_id = seed_codex.save_memory(
                project="MEDIA",
                title="Prywatna notatka Codexa",
                content="Tylko dla bazy prywatnej Codexa.",
                source_ref="codex.md#1",
                tags=["codex"],
                item_id="mem-codex-only",
                scope="private",
            )
        finally:
            seed_codex.close()

        proc = subprocess.Popen(
            [sys.executable, SERVER_SCRIPT, "--memory-dir", temp_dir, "--agent", "ag"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8"
        )
        req_id = 1
        
        def send_request(method, params=None):
            nonlocal req_id
            req = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params:
                req["params"] = params
            req_id += 1
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            return json.loads(line)

        try:
            # 1. Handshake
            init_res = send_request("initialize")
            assert "serverInfo" in init_res["result"]
            print("[1/7] Handshake initialize w trybie multi-scope... OK")

            # 2. Zapis do bazy wspólnej i prywatnej
            save_shared = json.loads(send_request("tools/call", {
                "name": "mem_save",
                "arguments": {
                    "project": "PROJECT_ALPHA",
                    "title": "Decyzja falownika solar",
                    "content": "Protokół RS485 Modbus RTU.",
                    "source_ref": "arch.md#solar",
                    "tags": ["solar", "falownik"],
                    "scope": "shared"
                }
            })["result"]["content"][0]["text"])
            assert save_shared["status"] == "ok"
            shared_id = save_shared["item_id"]

            save_priv = json.loads(send_request("tools/call", {
                "name": "mem_save",
                "arguments": {
                    "project": "PROJECT_ALPHA",
                    "title": "Notatka robocza kompilatora",
                    "content": "Prywatny test flag optymalizacyjnych gcc.",
                    "source_ref": "notes.md#gcc",
                    "tags": ["gcc", "ag"],
                    "scope": "private"
                }
            })["result"]["content"][0]["text"])
            assert save_priv["status"] == "ok"
            priv_id = save_priv["item_id"]
            print("[2/7] Zapis do scope='shared' oraz scope='private'... OK")

            # 3. Wyszukiwanie łączone (scope='all')
            search_all = json.loads(send_request("tools/call", {
                "name": "mem_search_index",
                "arguments": {"query": "falownik gcc", "scope": "all"}
            })["result"]["content"][0]["text"])
            assert search_all["count"] == 2
            scopes = {r["id"]: r["scope"] for r in search_all["results"]}
            assert scopes[shared_id] == "shared"
            assert scopes[priv_id] == "private"
            print("[3/7] Wyszukiwanie łączone ze znacznikami scope... OK")

            # 4. Pobranie szczegółów i formatowanie bloków referencyjnych
            det_block = send_request("tools/call", {
                "name": "mem_get_details",
                "arguments": {"item_ids": [shared_id, priv_id], "as_evidence_block": True}
            })["result"]["content"][0]["text"]
            assert "[WSPÓLNA]" in det_block
            assert "[PRYWATNA: AG]" in det_block
            print("[4/7] Blok referencyjny z rozgraniczeniem [WSPÓLNA] i [PRYWATNA: AG]... OK")

            # 5. mem_list w trybie multi-scope + weryfikacja izolacji od bazy Codexa
            list_all = json.loads(send_request("tools/call", {
                "name": "mem_list",
                "arguments": {"scope": "all", "limit": 10, "offset": 0}
            })["result"]["content"][0]["text"])
            assert list_all["status"] == "ok"
            assert list_all["total_count"] == 2
            assert list_all["counts_by_scope"] == {"shared": 1, "private": 1}
            listed_ids = [r["id"] for r in list_all["results"]]
            assert codex_secret_id not in listed_ids, "Wyciek wpisu prywatnego Codexa w mem_list!"
            assert all("content" not in r for r in list_all["results"])

            bad_scope = json.loads(send_request("tools/call", {
                "name": "mem_list",
                "arguments": {"scope": "codex"}
            })["result"]["content"][0]["text"])
            assert bad_scope["status"] == "invalid_argument"
            print("[5/7] mem_list multi-scope, liczniki i izolacja od bazy Codexa... OK")

            # 6. Kolizja identycznego ID w obu bazach przez MCP JSON-RPC
            dup_id = "mem-mcp-dup-1"
            for sc in ("shared", "private"):
                r = json.loads(send_request("tools/call", {
                    "name": "mem_save",
                    "arguments": {
                        "project": "PROJECT_ALPHA",
                        "item_id": dup_id,
                        "title": f"Kolizja {sc}",
                        "content": f"Treść w {sc}",
                        "source_ref": f"{sc}.md#1",
                        "tags": ["dup"],
                        "scope": sc,
                    }
                })["result"]["content"][0]["text"])
                assert r["status"] == "ok"

            list_dup = json.loads(send_request("tools/call", {
                "name": "mem_list",
                "arguments": {"scope": "all", "limit": 50}
            })["result"]["content"][0]["text"])
            assert dup_id in list_dup["duplicate_ids"]
            assert len([r for r in list_dup["results"] if r["id"] == dup_id]) == 2

            det_dup_json = json.loads(send_request("tools/call", {
                "name": "mem_get_details",
                "arguments": {"item_ids": [dup_id], "as_evidence_block": False}
            })["result"]["content"][0]["text"])
            assert det_dup_json["count"] == 2
            assert {d["scope"] for d in det_dup_json["details"]} == {"shared", "private"}
            print("[6/7] Kolizja ID w mem_list i mem_get_details (oba rekordy widoczne)... OK")

            # 7. Fail-closed przy mutacjach bez scope oraz sukces z jawnym scope
            amb_dep = json.loads(send_request("tools/call", {
                "name": "mem_deprecate",
                "arguments": {"item_id": dup_id, "superseded_by": "mem-x"}
            })["result"]["content"][0]["text"])
            assert amb_dep["status"] == "ambiguous_id"

            amb_purge = json.loads(send_request("tools/call", {
                "name": "mem_purge",
                "arguments": {"item_id": dup_id}
            })["result"]["content"][0]["text"])
            assert amb_purge["status"] == "ambiguous_id"

            ok_dep = json.loads(send_request("tools/call", {
                "name": "mem_deprecate",
                "arguments": {"item_id": dup_id, "superseded_by": "mem-x", "scope": "private"}
            })["result"]["content"][0]["text"])
            assert ok_dep["status"] == "ok"

            ok_purge = json.loads(send_request("tools/call", {
                "name": "mem_purge",
                "arguments": {"item_id": dup_id, "scope": "private"}
            })["result"]["content"][0]["text"])
            assert ok_purge["status"] == "ok"

            # Wpis w shared pozostał nienaruszony i aktywny
            rem_shared = json.loads(send_request("tools/call", {
                "name": "mem_get_details",
                "arguments": {"item_ids": [dup_id], "as_evidence_block": False}
            })["result"]["content"][0]["text"])
            assert rem_shared["count"] == 1
            assert rem_shared["details"][0]["scope"] == "shared"
            assert rem_shared["details"][0]["status"] == "aktywny"
            print("[7/7] Mutacje fail-closed (ambiguous_id) i precyzyjne działanie z jawnym scope... OK")

            print("\n=== WSZYSTKIE TESTY MCP STDIO MULTI-SCOPE ZAKOŃCZONE SUKCESEM (100% PASS) ===")
        finally:
            proc.terminate()
            proc.wait(timeout=2)

    # Regresja: dowolny poprawny identyfikator agenta (np. --agent NOVA na HOST_EXAMPLE)
    with tempfile.TemporaryDirectory(prefix="mcp_custom_agent_test_") as temp_dir:
        proc_custom = subprocess.Popen(
            [sys.executable, SERVER_SCRIPT, "--memory-dir", temp_dir, "--agent", "NOVA"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8"
        )
        try:
            req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "mem_list", "arguments": {"limit": 5}}}
            proc_custom.stdin.write(json.dumps(req) + "\n")
            proc_custom.stdin.flush()
            resp = json.loads(proc_custom.stdout.readline())
            payload = json.loads(resp["result"]["content"][0]["text"])
            assert payload["status"] in ("ok", "empty")
            assert os.path.exists(os.path.join(temp_dir, "nova_memory.db"))
            print("[OK] Regresja --agent NOVA (nova_memory.db) przeszła.")
        finally:
            proc_custom.terminate()
            proc_custom.wait(timeout=2)


if __name__ == "__main__":
    run_mcp_stdio_test()
    run_mcp_multiscope_test()
