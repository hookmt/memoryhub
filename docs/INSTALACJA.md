# Instalacja ręczna

To instrukcja robocza. Nie sprawdziliśmy jeszcze całej instalacji na nowym, niezależnym komputerze. Jeśli któryś krok jest niejasny, możesz skorzystać z [wywiadu dla agenta AI](../AGENT_SETUP.md). Nie udostępniaj mu haseł ani prywatnych danych w treści czatu.

## 1. Przygotuj miejsce i Pythona

1. Pobierz projekt lub sklonuj repozytorium do wybranego katalogu. Pliki kodu i testów znajdują się w jego katalogu głównym.
2. Zainstaluj Python 3.10 lub nowszy i sprawdź w terminalu `python --version`. Na niektórych systemach polecenie nazywa się `python3` lub `py`.
3. Sprawdź FTS5: `python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); print('FTS5 OK')"`. Jeśli polecenie zgłosi błąd, użyj wersji Pythona/SQLite z FTS5.
4. Wybierz lokalny katalog na bazy, np. `C:\MemoryHub\data` w Windows lub `~/memoryhub-data` w systemie uniksowym. W przykładach poniżej zastąp `<BAZY>` własną pełną ścieżką, a `<KOD>` pełną ścieżką do katalogu projektu. Nawiasy są tylko oznaczeniem miejsca do uzupełnienia. Nie zakładaj, że udziały sieciowe SMB zapewnią właściwe blokady SQLite WAL.

## 2. Sprawdź kod bez użycia swoich danych

Otwórz terminal w katalogu projektu i uruchom:

```text
python -m py_compile engine_poc.py mcp_server.py backup_memory.py view_memory.py
python test_memory_hub.py
python test_mcp_server.py
```

Testy korzystają z baz tymczasowych. Jeśli któryś zakończy się błędem, przerwij instalację i zachowaj komunikat do diagnozy. Te testy nie dowodzą jeszcze, że Twój klient MCP jest poprawnie skonfigurowany.

## 3. Wybierz sposób pamięci

**Jedna baza:** klient uruchamia `python <KOD>/mcp_server.py --db-path <BAZY>/memory.db`. Ścieżkę katalogu baz trzeba wcześniej utworzyć. W tym trybie nie używaj zakresów `shared` ani `private` w operacjach zapisu; odczyt ma zakres `all`.

**Baza wspólna i prywatne:** każdy klient uruchamia serwer z tym samym `--memory-dir <BAZY>`, ale innym `--agent`, np. `alpha` i `beta`. Serwer użyje `shared_memory.db` i odpowiedniej `<agent>_memory.db`. Nie używaj tej samej nazwy agenta dla osób lub procesów, których prywatne dane mają być rozdzielone logicznie. Podział nie chroni plików przed innym procesem na tym samym koncie systemowym.

Nie nadpisuj istniejących baz. Jeśli wskazany katalog ma już bazy MemoryHub, najpierw ustal, czy chcesz ich użyć, i wykonaj spójną kopię. Baza bez `--memory-dir` i `--db-path` istnieje tylko do zakończenia procesu.

## 4. Podłącz klienta MCP

Znajdź w swoim kliencie aktualne ustawienia serwerów MCP. Zachowaj pozostałą konfigurację i unikaj ujawniania ewentualnych tokenów. Klient musi uruchomić pełną ścieżkę do Pythona oraz `mcp_server.py` z wybranymi argumentami. Przykładowy wpis w konfiguracji TOML klienta obsługującego taką składnię:

```toml
[mcp_servers.memoryhub]
command = '<PELNA_SCIEZKA_DO_PYTHONA>'
args = ['<KOD>/mcp_server.py', '--memory-dir', '<BAZY>', '--agent', 'alpha']
```

Składnia i lokalizacja ustawień różnią się między klientami i ich wersjami. Nie wklejaj przykładu bez dostosowania ścieżek. Zrestartuj lub przeładuj klienta zgodnie z jego instrukcją i sprawdź, czy widzi `mem_list`, `mem_search_index`, `mem_get_details`, `mem_save`, `mem_deprecate` i `mem_purge`. Poproś agenta o odczyt `mem_list`; pusta lista nowej bazy jest prawidłowym wynikiem.

Jeśli chcesz przetestować zapis, wyraźnie oznacz fikcyjny wpis testowy, zapisz go i odczytaj. Nie wprowadzaj haseł, tokenów ani kluczy. Instrukcje globalne agenta o tym, kiedy używać pamięci, dopisuj tylko wtedy, gdy chcesz tego w swoim środowisku.

## 5. Podgląd i kopia

Podgląd: `python <KOD>/view_memory.py --memory-dir <BAZY>`. Powstaje tymczasowy plik HTML zawierający treść wszystkich wykrytych baz `.db` w katalogu, także prywatnych. Otwieraj go tylko w odpowiednim środowisku i po zakończeniu usuń według swoich zasad. To migawka, nie automatycznie odświeżana strona.

Kopia: `python <KOD>/backup_memory.py --memory-dir <BAZY> --backup-dir <KOPIE>`. Skrypt wykonuje spójne kopie wszystkich plików `.db` w wybranym katalogu, osobno dla każdego, i sprawdza ich integralność. Sprawdź wynik każdego pliku. Kopie różnych baz nie tworzą jednej atomowej migawki całego zestawu. Wybierz inne urządzenie jako miejsce kopii. Skrypt nie tworzy harmonogramu.

## 6. Odtworzenie i problemy

Przed odtwarzaniem zakończ wszystkie procesy korzystające z danej bazy. Zabezpiecz aktualny katalog i sprawdź wybraną kopię na osobnym pliku. Dopiero wtedy przywróć ją pod właściwą nazwą, zachowując możliwość powrotu do poprzedniego stanu. Stare pliki WAL/SHM mogą zawierać niezapisane dane: nie kasuj ich w ciemno ani nie mieszaj z odtwarzaną kopią. Procedurę odtworzenia należy dopasować do środowiska i sprawdzić przed awarią.

Jeśli klient nie widzi narzędzi, sprawdź pełną ścieżkę do Pythona i kodu, argumenty, FTS5 oraz log klienta bez ujawniania sekretów. Jeśli wyszukiwanie nie zwraca wpisu, użyj `mem_list` i zweryfikuj projekt, status oraz zakres. Narzędzie działa na metadanych, a paginacja przy równoczesnych zmianach nie jest zamrożoną migawką.


## Pamięć wątków

Pamięć wątków wymaga opcji `--memory-dir`. Po ponownym uruchomieniu klienta sprawdź narzędzia `mem_thread_init`, `mem_thread_save`, `mem_thread_read`, `mem_thread_list` i `mem_thread_update_meta`. Agent musi jawnie ich używać. W `mem_thread_init` podaj projekt, tytuł i trwały identyfikator rozmowy, a gdy go brak, jawny unikalny `idempotency_key` i zachowaj zwrócony identyfikator. Przekaż właściwy identyfikator przy zapisie i odczycie przykładowego checkpointu. Nie zastępuj identyfikatora rozmowy identyfikatorem innej sesji.

Skrypt kopii zapisuje także bazy wątków wszystkich rozpoznanych agentów w wybranym katalogu. Uruchamiaj go tylko, gdy masz prawo wykonać kopie tych danych. Ćwicz odtwarzanie w oddzielnym katalogu i zachowaj bieżące pliki. Lokalny podgląd obejmuje treść checkpointów, a automatyczny eksport sieciowy jest wyłączony.
