# -*- coding: utf-8 -*-
"""
Testy jednostkowe i integracyjne dla dyspozytora wielobazowego (MemoryHub)
oraz architektury 3 baz (shared + ag + codex).
"""
import os
import sys
import tempfile
import json
import subprocess
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from engine_poc import MemoryHub, SecurityException, AmbiguousMemoryIdError

def test_memory_hub():
    print("=====================================================================")
    print("   TEST DYSPOZYTORA WIELOBAZOWEGO (MEMORYHUB) - ARCHITEKTURA 3 BAZ")
    print("=====================================================================\n")

    with tempfile.TemporaryDirectory(prefix="mem_hub_test_") as temp_dir:
        hub_dir = Path(temp_dir).resolve()
        
        # 1. Inicjalizacja instancji dla AG i Codexa
        print("1. Inicjalizacja instancji MemoryHub dla AG i Codexa:")
        hub_ag = MemoryHub(memory_dir=str(hub_dir), agent_id="ag")
        hub_codex = MemoryHub(memory_dir=str(hub_dir), agent_id="codex")
        
        try:
            shared_file = hub_dir / "shared_memory.db"
            ag_file = hub_dir / "ag_memory.db"
            codex_file = hub_dir / "codex_memory.db"
            
            assert shared_file.exists(), "shared_memory.db powinien istnieć!"
            assert ag_file.exists(), "ag_memory.db powinien istnieć!"
            assert codex_file.exists(), "codex_memory.db powinien istnieć!"
            print("   -> [OK] Trzy bazy SQLite poprawnie zainicjalizowane w folderze roboczym.")

            # 2. Zapis do bazy wspólnej (scope='shared')
            print("\n2. Test zapisu do bazy wspólnej (scope='shared'):")
            shared_id = hub_ag.save_memory(
                project="PROJECT_ALPHA",
                title="Procedura P05 Zmiana pliku kanonicznego",
                content="Opis procedury P05 obowiązującej obu agentów w projekcie PROJECT_ALPHA.",
                source_ref="procedury.md#p05",
                tags=["procedura", "p05", "kanon"],
                scope="shared"
            )
            assert shared_id.startswith("mem-")
            
            # Obaj agenci muszą widzieć wpis ze wspólnej bazy
            res_ag = hub_ag.search_index("procedura P05", project="PROJECT_ALPHA", scope="all")
            assert len(res_ag) == 1
            assert res_ag[0]["scope"] == "shared"
            assert res_ag[0]["scope_label"] == "[WSPÓLNA]"
            
            res_codex = hub_codex.search_index("procedura P05", project="PROJECT_ALPHA", scope="all")
            assert len(res_codex) == 1
            assert res_codex[0]["scope"] == "shared"
            print("   -> [OK] Wpis ze wspólnej bazy widoczny dla obu agentów (AG i Codex).")

            # 3. Zapis do bazy prywatnej AG (scope='private')
            print("\n3. Test zapisu do bazy prywatnej AG (scope='private') i izolacji:")
            ag_priv_id = hub_ag.save_memory(
                project="PROJECT_ALPHA",
                title="Notatka warsztatowa AG",
                content="Tymczasowy plan kompilacji skryptu send_to_h1 na stacji H2.",
                source_ref="NOTATNIK.md#h1",
                tags=["warsztat", "h1", "ag"],
                scope="private"
            )
            assert ag_priv_id.startswith("mem-")
            
            # AG widzi swój prywatny wpis
            search_ag = hub_ag.search_index("send_to_h1", scope="all")
            assert len(search_ag) == 1
            assert search_ag[0]["scope"] == "private"
            assert search_ag[0]["scope_label"] == "[PRYWATNA: AG]"
            
            # Codex BEZWZGLĘDNIE NIE MOŻE widzieć prywatnego wpisu AG!
            search_codex = hub_codex.search_index("send_to_h1", scope="all")
            assert len(search_codex) == 0, "Błąd: Codex nie powinien widzieć prywatnego wpisu AG!"
            print("   -> [OK] Prywatny wpis AG widoczny dla AG, całkowicie niewidoczny dla Codexa.")

            # 4. Zapis do bazy prywatnej Codexa (scope='private') i izolacji:
            print("\n4. Test zapisu do bazy prywatnej Codexa i izolacji w drugą stronę:")
            codex_priv_id = hub_codex.save_memory(
                project="PROJECT_ALPHA",
                title="Notatka analityczna Codexa",
                content="Wyniki analizy wydajności parsowania YAML w środowisku Codex CLI.",
                source_ref="codex_notes.md#perf",
                tags=["analiza", "codex", "yaml"],
                scope="private"
            )
            
            # Codex widzi swój prywatny wpis
            c_search = hub_codex.search_index("analizy wydajności", scope="all")
            assert len(c_search) == 1
            assert c_search[0]["scope"] == "private"
            assert c_search[0]["scope_label"] == "[PRYWATNA: CODEX]"
            
            # AG BEZWZGLĘDNIE NIE MOŻE widzieć prywatnego wpisu Codexa!
            ag_check = hub_ag.search_index("analizy wydajności", scope="all")
            assert len(ag_check) == 0, "Błąd: AG nie powinien widzieć prywatnego wpisu Codexa!"
            print("   -> [OK] Prywatny wpis Codexa widoczny dla Codexa, całkowicie niewidoczny dla AG.")

            # 5. Test filtrowania po scope w search_index
            print("\n5. Test filtrowania po parametrze scope (shared vs private):")
            # AG przeszukuje tylko 'shared'
            only_shared = hub_ag.search_index("procedura", scope="shared")
            assert len(only_shared) == 1
            assert only_shared[0]["id"] == shared_id
            
            # AG przeszukuje tylko 'private'
            only_priv = hub_ag.search_index("warsztatowa", scope="private")
            assert len(only_priv) == 1
            assert only_priv[0]["id"] == ag_priv_id
            
            # AG pyta o 'warsztatowa' w scope='shared' -> brak wyników
            miss_shared = hub_ag.search_index("warsztatowa", scope="shared")
            assert len(miss_shared) == 0
            print("   -> [OK] Parametr scope poprawnie zawęża wyszukiwanie do żądanej bazy.")

            # 6. Test pobierania szczegółów i formatowania bloku referencyjnego
            print("\n6. Test get_details i bloku referencyjnego ze znacznikami zasięgu:")
            details = hub_ag.get_details([shared_id, ag_priv_id])
            assert len(details) == 2
            
            ev_block = hub_ag.format_as_evidence_block(details)
            assert "[WSPÓLNA]" in ev_block
            assert "[PRYWATNA: AG]" in ev_block
            assert "Procedura P05" in ev_block
            assert "Notatka warsztatowa AG" in ev_block
            print("   -> [OK] Blok referencyjny poprawnie oznacza źródła [WSPÓLNA] oraz [PRYWATNA: AG].")

            # 7. Test wycofania (deprecate) i fizycznego usunięcia (purge)
            print("\n7. Test operacji deprecate i purge w MemoryHub:")
            dep_ok = hub_ag.deprecate(ag_priv_id, superseded_by="nowa-notatka")
            assert dep_ok is True
            
            det_dep = hub_ag.get_details([ag_priv_id])[0]
            assert det_dep["status"] == "zastapiony"
            
            purge_ok = hub_ag.purge(ag_priv_id)
            assert purge_ok is True
            assert len(hub_ag.get_details([ag_priv_id])) == 0
            print("   -> [OK] Deprecate i purge działają poprawnie w odpowiedniej bazie.")

            # 8. Test gorącego backupu obu baz
            print("\n8. Test atomowego backupu obu baz na magazyn NAS/kopii:")
            backup_dir = hub_dir / "backups"
            bak_res = hub_ag.backup(str(backup_dir))
            assert os.path.exists(bak_res["shared"])
            assert os.path.exists(bak_res["private"])
            print(f"   -> [OK] Utworzono kopie obu baz w: {backup_dir.name}")

            # 9. Testy list_memories: izolacja, filtry, porządek deterministyczny, paginacja, brak content
            print("\n9. Test list_memories (izolacja, filtry, sortowanie, paginacja, brak content):")
            hub_ag.save_memory(
                project="MEDIA",
                title="Wpis prywatny AG 1",
                content="Tajna tresc robocza AG nie powinna pojawic sie w mem_list.",
                source_ref="notes.md#1",
                tags=["media"],
                item_id="mem-list-02",
                created_at="2026-11-22",
                scope="private",
            )
            hub_ag.save_memory(
                project="MEDIA",
                title="Wpis prywatny AG 2",
                content="Druga notatka robocza AG.",
                source_ref="notes.md#2",
                tags=["media"],
                item_id="mem-list-01",
                created_at="2026-11-24T08:14:25+00:00",
                scope="private",
            )
            hub_ag.deprecate("mem-list-02", superseded_by="mem-list-01", scope="private")

            # Izolacja: AG nie może widzieć wpisu prywatnego Codexa (codex_priv_id)
            list_ag_all = hub_ag.list_memories(scope="all", limit=50, offset=0)
            ag_ids = {(r["scope"], r["id"]) for r in list_ag_all["results"]}
            assert ("private", codex_priv_id) not in ag_ids, "Wyciek prywatnej bazy Codexa do AG!"
            assert ("shared", shared_id) in ag_ids
            assert ("private", "mem-list-01") in ag_ids
            assert ("private", "mem-list-02") in ag_ids
            assert list_ag_all["order"] == "scope_asc_id_asc"
            assert "migawki" in list_ag_all["consistency_note"]
            # Brak pola content w żadnym elemencie
            for item in list_ag_all["results"]:
                assert "content" not in item, "mem_list nie może zwracać pola content!"

            # Deterministyczny porządek (scope ASC, id ASC) niezależny od mieszanych dat
            pairs = [(r["scope"], r["id"]) for r in list_ag_all["results"]]
            assert pairs == sorted(pairs), f"Niedeterministyczna kolejność: {pairs}"

            # Filtry project + status + liczniki
            list_media_act = hub_ag.list_memories(project="media", status="aktywny", scope="private")
            assert list_media_act["total_count"] == 1
            assert list_media_act["results"][0]["id"] == "mem-list-01"
            assert list_media_act["counts_by_status"] == {"aktywny": 1}
            assert list_media_act["counts_by_scope"] == {"shared": 0, "private": 1}

            # Paginacja limit=2
            page1 = hub_ag.list_memories(scope="all", limit=2, offset=0)
            assert page1["returned_count"] == 2
            assert page1["has_more"] is True
            assert page1["next_offset"] == 2
            page2 = hub_ag.list_memories(scope="all", limit=2, offset=page1["next_offset"])
            assert page2["returned_count"] == 1
            assert page2["has_more"] is False
            assert page2["next_offset"] is None
            assert [r["id"] for r in page1["results"]] + [r["id"] for r in page2["results"]] == [
                r["id"] for r in list_ag_all["results"]
            ]

            # Offset poza zakresem
            empty_page = hub_ag.list_memories(scope="all", limit=10, offset=99)
            assert empty_page["returned_count"] == 0
            assert empty_page["has_more"] is False
            assert empty_page["total_count"] == 3

            # Odrzucanie nieprawidłowych parametrów (w tym próby podania obcego agenta jako scope)
            for bad_kwargs in [
                {"scope": "codex"},
                {"scope": "../codex"},
                {"status": "nieznany"},
                {"limit": 0},
                {"limit": 201},
                {"offset": -1},
            ]:
                raised = False
                try:
                    hub_ag.list_memories(**bad_kwargs)
                except ValueError:
                    raised = True
                assert raised, f"Oczekiwano ValueError dla {bad_kwargs}"
            print("   -> [OK] list_memories: izolacja, filtry, sortowanie, paginacja i walidacje przeszły.")

            # 10. Testy kolizji tego samego ID w bazie shared i private (fail-closed)
            print("\n10. Test kolizji identycznego ID między shared i private (fail-closed):")
            dup_id = "mem-dup-collision"
            hub_ag.save_memory(
                project="PROJECT_ALPHA",
                title="Wersja wspólna kolizyjna",
                content="Treść rekordu w bazie shared.",
                source_ref="shared.md#1",
                tags=["kolizja"],
                item_id=dup_id,
                scope="shared",
            )
            hub_ag.save_memory(
                project="PROJECT_ALPHA",
                title="Wersja prywatna kolizyjna",
                content="Treść rekordu w bazie private AG.",
                source_ref="priv.md#1",
                tags=["kolizja"],
                item_id=dup_id,
                scope="private",
            )

            # list_memories(scope='all') zwraca oba rekordy i wykrywa kolizję
            list_dup = hub_ag.list_memories(scope="all", limit=50, offset=0)
            dup_rows = [r for r in list_dup["results"] if r["id"] == dup_id]
            assert len(dup_rows) == 2
            assert {r["scope"] for r in dup_rows} == {"shared", "private"}
            assert dup_id in list_dup["duplicate_ids"]

            # get_details(scope='all') zwraca oba rekordy (brak cichego zasłaniania)
            det_both = hub_ag.get_details([dup_id])
            assert len(det_both) == 2
            assert {d["scope"] for d in det_both} == {"shared", "private"}
            assert len(hub_ag.get_details([dup_id], scope="shared")) == 1
            assert hub_ag.get_details([dup_id], scope="shared")[0]["scope"] == "shared"
            assert len(hub_ag.get_details([dup_id], scope="private")) == 1
            assert hub_ag.get_details([dup_id], scope="private")[0]["scope"] == "private"

            # Mutacje bez jawnego scope MUSZĄ rzucić AmbiguousMemoryIdError i nic nie zmieniać
            for fn in (lambda: hub_ag.deprecate(dup_id), lambda: hub_ag.purge(dup_id)):
                amb_raised = False
                try:
                    fn()
                except AmbiguousMemoryIdError:
                    amb_raised = True
                assert amb_raised, "Oczekiwano AmbiguousMemoryIdError przy kolizji ID bez scope!"

            # Oba rekordy nadal aktywne i nietknięte
            assert all(d["status"] == "aktywny" for d in hub_ag.get_details([dup_id]))

            # Mutacja z jawnym scope='private' modyfikuje wyłącznie prywatny
            assert hub_ag.deprecate(dup_id, superseded_by="mem-new", scope="private") is True
            assert hub_ag.get_details([dup_id], scope="private")[0]["status"] == "zastapiony"
            assert hub_ag.get_details([dup_id], scope="shared")[0]["status"] == "aktywny"

            # Purge z jawnym scope='private' usuwa wyłącznie prywatny
            assert hub_ag.purge(dup_id, scope="private") is True
            assert len(hub_ag.get_details([dup_id], scope="private")) == 0
            assert len(hub_ag.get_details([dup_id], scope="shared")) == 1

            # Po usunięciu kolizji deprecate bez scope działa wstecznie kompatybilnie na pozostałym shared
            assert hub_ag.deprecate(dup_id, superseded_by="mem-final") is True
            assert hub_ag.get_details([dup_id], scope="shared")[0]["status"] == "zastapiony"

            # Ochrona P04 w deprecate/purge na nieistniejącym ID nadal blokuje sekret
            sec_raised = False
            try:
                hub_ag.deprecate("nieistniejacy-id", superseded_by="password='TajneHaslo123!'")
            except SecurityException:
                sec_raised = True
            assert sec_raised, "Walidacja P04 powinna działać przed wyszukiwaniem w bazach!"

            # Kolizja ID między różnymi projektami (filtr project/status nie może ukryć kolizji!)
            cross_dup = "mem-cross-proj-dup"
            hub_ag.save_memory(
                project="PROJECT_ALPHA",
                title="Kolizja cross-project shared",
                content="Wpis w shared dla PROJECT_ALPHA.",
                source_ref="s.md#1",
                tags=["cross"],
                item_id=cross_dup,
                scope="shared",
            )
            hub_ag.save_memory(
                project="MEDIA",
                title="Kolizja cross-project private",
                content="Wpis w private dla MEDIA.",
                source_ref="m.md#1",
                tags=["cross"],
                item_id=cross_dup,
                scope="private",
            )
            list_media_only = hub_ag.list_memories(project="MEDIA", scope="all", limit=50)
            assert cross_dup in list_media_only["duplicate_ids"], (
                "Filtr project='MEDIA' nie może ukrywać kolizji ID występującej w drugim projekcie!"
            )
            list_priv_only = hub_ag.list_memories(project="MEDIA", status="aktywny", scope="private", limit=50)
            assert cross_dup in list_priv_only["duplicate_ids"], (
                "Filtr scope='private' nie może ukrywać kolizji ID występującej w bazie shared!"
            )
            print("   -> [OK] Kolizje ID obsłużone fail-closed (deprecate/purge), bez zasłaniania i z wykrywaniem cross-project.")
        finally:
            hub_ag.close()
            hub_codex.close()

    print("\n=====================================================================")
    print("   WSZYSTKIE TESTY MEMORYHUB ZAKOŃCZONE SUKCESEM (100% PASS)")
    print("=====================================================================")

if __name__ == "__main__":
    test_memory_hub()
