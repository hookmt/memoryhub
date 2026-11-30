# Installation interview for an AI agent / Wywiad instalacyjny dla agenta

## Prompt po polsku

> Pomóż mi zainstalować MemoryHuba z tego repozytorium. Najpierw przeczytaj README, instrukcję instalacji i ograniczenia. Zanim zmienisz pliki lub konfigurację, przeprowadź ze mną prosty wywiad: z jakich agentów korzystam, czy mają mieć jedną wspólną pamięć, czy wspólną oraz osobne, gdzie mają leżeć bazy lokalne i kopie, czy chcę podgląd oraz czy mam istniejące notatki do wprowadzenia. Sprawdź, co rzeczywiście obsługuje ta wersja i mój klient. Nie nadpisuj istniejących baz ani ustawień. Import danych wykonaj tylko po obejrzeniu i uzgodnieniu zakresu. Zapytaj, czy dopisać zasady korzystania do istniejących instrukcji agentów. Uruchom właściwe testy na sztucznych danych, pomóż skonfigurować MCP, a na końcu przedstaw: co działa, co sprawdzono, czego nie sprawdzono, gdzie są dane i kopie oraz jak odtworzyć poprzedni stan.

## English prompt

> Help me install MemoryHub from this repository. First read the README, installation guide and limitations. Before changing files or settings, ask in plain language which assistants I use, whether they should share one memory or also have separate private memories, where local databases and backups should be stored, whether I want the viewer, and whether I have notes to import. Check what this version and my client actually support. Do not overwrite existing databases or settings. Import data only after reviewing and agreeing the scope. Ask whether to add memory-use instructions to my agent's existing instructions. Run appropriate tests with synthetic data, help configure MCP, and report what works, what was tested, what remains untested, where data and backups are stored, and how to restore the prior state.

## Guidance for the agent

1. Adapt the questions to the person's answers; explain that private routing is not OS-level access control. Choose a local filesystem for active SQLite databases and a separate destination for consistent backups.
2. Check the selected client's actual MCP configuration and Python/FTS5 support. Paths in documentation are examples, not universal defaults. Inspect existing settings without revealing credentials; preserve unrelated entries and make an appropriate recovery copy.
3. Offer single-database mode or shared plus private databases as implemented. Shared-only, fully separate without a shared DB, multiple computers, auto-sync and a fully automatic import are not provided as turnkey choices. An empty initial database is valid.
4. The backup helper scans all `.db` files in the chosen directory, verifies each snapshot, and does not install a schedule. The viewer exports a local temporary HTML snapshot containing all discovered databases. Ask before enabling shortcuts or scheduling anything.
5. For initial notes, discuss scope, privacy and selection first. There is no general automated importer in this repository: after consent, an agent may create carefully reviewed entries using the supplied MCP tools. Do not assume the heuristic secret filter makes arbitrary bulk import safe.
6. Verify using temporary test databases first. After client reload, check the actual list of MCP tools. Keep smoke tests read-only unless the user agrees to a clearly identified test record. Explain limitations and do not claim unperformed tests.
