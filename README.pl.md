# MemoryHub

MemoryHub to eksperymentalna lokalna pamięć długoterminowa dla asystentów AI. Wykorzystuje SQLite i FTS5 oraz udostępnia narzędzia pamięci przez lekki serwer MCP działający przez standardowe wejście i wyjście. Agent może wyszukać wcześniejsze ustalenia, nie umieszczając całej bazy w każdej rozmowie.

**[Instalacja ręczna](docs/INSTALACJA.md) | [Instalacja z pomocą agenta AI](AGENT_SETUP.md) | [Architektura i ograniczenia](docs/ARCHITECTURE.md) | [English](README.md)**

To eksperymentalna wersja przygotowana na podstawie systemu używanego w codziennej pracy. Nie przeszła niezależnego przeglądu ani pełnej instalacji na osobnym, czystym komputerze. Opisy narzędzi są obecnie po polsku, a działanie z innymi językami i klientami wymaga sprawdzenia.

## Co potrafi

- Jedna baza dla jednego asystenta albo baza wspólna i osobna baza prywatna dla każdej nazwy agenta.
- Wyszukiwanie lekkiego indeksu, a następnie pobieranie szczegółów wybranych wpisów. Osobne narzędzie `mem_list` przegląda metadane całej bazy stronami; podczas zmian w bazie strony nie stanowią zamrożonej migawki.
- Zapis, oznaczanie wpisów jako zastąpionych i trwałe usuwanie. Przy kolizji identyfikatorów między bazami niejednoznaczne usunięcie lub zastąpienie zostaje odrzucone.
- Wyszukiwanie FTS5 z prostymi heurystykami odmiany polskich słów. Brak wyniku nie jest dowodem braku wpisu.
- Podstawowy serwer MCP stdio korzysta z biblioteki standardowej Pythona. Opcjonalny FastMCP nie został sprawdzony w tym pakiecie.

## Ważne ograniczenia

Podział na bazę prywatną i wspólną to **rozdzielenie w aplikacji**, a nie zabezpieczenie plików na poziomie systemu operacyjnego. Inny proces na tym samym koncie może mieć do nich dostęp. Podgląd czyta wszystkie bazy w wybranym katalogu i zapisuje ich treść w tymczasowym pliku HTML. Pamięć nie jest automatycznie synchronizowana między komputerami, a kopie nie są tworzone według harmonogramu bez osobnej konfiguracji.

Filtry wrażliwych treści są heurystyką, nie gwarantują wykrycia sekretów ani ochrony przed złośliwymi instrukcjami. Wpisy są danymi pomocniczymi, a ważne informacje wymagają weryfikacji u źródła. Bazę SQLite w trybie WAL przechowuj na odpowiednim dysku lokalnym. Kopię twórz spójnym mechanizmem SQLite, a nie przez przypadkowe skopiowanie pliku podczas pracy.

## Uruchomienie

Potrzebujesz Pythona 3.10 lub nowszego z obsługą SQLite FTS5. Pobierz repozytorium i skorzystaj z [instrukcji krok po kroku](docs/INSTALACJA.md). Jeśli wolisz, poproś własnego agenta o pomoc, używając [wywiadu instalacyjnego](AGENT_SETUP.md).

Serwer dla dwóch agentów na jednym komputerze może być uruchamiany przez ich klientów MCP z parametrami:

```text
python mcp_server.py --memory-dir <katalog-lokalny> --agent alpha
python mcp_server.py --memory-dir <katalog-lokalny> --agent beta
```

Obie konfiguracje korzystają z `shared_memory.db` oraz odpowiednio `alpha_memory.db` i `beta_memory.db`. Z `--db-path <ścieżka>` używana jest pojedyncza baza. Bez żadnego z tych parametrów baza istnieje tylko w pamięci procesu.

## Pochodzenie i licencja

Projekt powstawał z wykorzystaniem analizy [claude-mem](https://github.com/thedotmack/claude-mem). Zakres przeglądu pochodzenia i zachowane informacje o licencji upstream opisuje [NOTICE](NOTICE.md). Nasz kod udostępniamy na licencji MIT, zachowując dołączone informacje o projekcie referencyjnym.


## Pamięć wątków w wersji 0.3.0

W trybie wielu baz każdy agent może zapisywać checkpointy rozmowy w osobnej bazie SQLite. `mem_thread_init` przyjmuje stabilny identyfikator rozmowy albo jawny `idempotency_key`, gdy nie ma wiarygodnego identyfikatora. Do zapisu, odczytu i zmiany metadanych przekazuj jawnie identyfikator właściwego wątku. `mem_thread_list` pokazuje metadane. Zapisy tworzy agent świadomie, rozmowy nie są zapisywane automatycznie. Indeks jest odtwarzalny, a kopia wątków wykorzystuje migawki SQLite.

Izolacja agentów działa na poziomie aplikacji, nie uprawnień systemu. Klient musi udostępniać narzędzia i przekazywać agentowi instrukcję zapisu checkpointów. W instalacji autora sprawdzono zapis i odczyt przez Codexa po restarcie; integracja Antigravity nie została jeszcze potwierdzona. Wersja publiczna nie publikuje automatycznie danych w sieciowym portalu. Nie wykonano pełnych testów wszystkich modułów z bazami na udziałach UNC.
