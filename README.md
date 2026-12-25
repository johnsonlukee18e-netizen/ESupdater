# EPWW Sector Updater

Aplikacja desktopowa (Windows), która aktualizuje sektor EPWW do EuroScope z files.aero-nav.com
i zachowuje ustawienia użytkownika. Aktualizuje też pluginy publikujące wydania na GitHubie.

## Uruchomienie

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

Budowanie: `.\build.ps1 -Zip` → `dist\ESUpdater\ESUpdater.exe` (ok. 75 MB) i `dist\ESUpdater-<wersja>.zip`
(ok. 30 MB) do rozsyłania: rozpakować i uruchomić. Stronę logowania pokazuje silnik Microsoft Edge
(WebView2), który jest częścią Windows 11 i zaktualizowanego Windows 10; w `vendor/webview2` są tylko
dwie biblioteki łączące z nim. Program nie jest podpisany cyfrowo, więc SmartScreen może ostrzec
przy pierwszym uruchomieniu. Diagnostyka przeglądarki: `ESUpdater.exe --selftest-web` sprawdza, czy widać AeroNav
i formularz logowania VATSIM (nic nie wysyła), i zapisuje wynik do
`%LOCALAPPDATA%\ESUpdater\selftest.txt`.

## Jak to działa

**Sprawdzanie wersji.** AIRAC i datę wydania aplikacja czyta z publicznej strony
`files.aero-nav.com/EPWW` – do tego nie trzeba logowania. Zainstalowany AIRAC bierze
z `aeronav_copyright.txt`, a numer wersji z nazwy pliku `.sct`.

**Pobieranie i logowanie.** Użytkownik loguje się na oficjalnej stronie VATSIM SSO (i Navigraph,
jeśli strona poprosi) w oknie wbudowanej przeglądarki, a aplikacja sama pobiera
*Full-Install-Package → zip*. Z zaznaczonym „Zapamiętaj login i hasło” kolejne logowania odbywają
się w tle, bez okna:

- Hasło trafia wyłącznie do **Menedżera poświadczeń Windows** (szyfrowane przez system dla tego
  konta Windows, wpis `ESUpdater:auth.vatsim.net`). Nie ma go w plikach aplikacji ani w dzienniku.
  Tak jak przy hasłach zapisanych w przeglądarce, programy uruchomione na tym samym koncie Windows
  mogą je technicznie odczytać.
- Hasło jest odczytywane z formularza i wpisywane tylko na `https://auth.vatsim.net`.
- Zapisuje się dopiero wtedy, gdy VATSIM je przyjmie.
- Odrzucone hasło nie jest wysyłane ponownie samo (żeby nie zablokować konta) – otwiera się okno
  z wypełnionym formularzem do poprawienia.
- Okno otwiera się też wtedy, gdy strona chce czegoś od użytkownika (2FA, zgoda, sprawdzenie
  Cloudflare, którego przeglądarka nie przejdzie sama).
- „Zapomnij” na dole strony „Sektor” usuwa hasło i wylogowuje z AeroNav.

**Pierwsza instalacja.** „Zmień folder…” i pusty folder: aplikacja zainstaluje sektor od zera.

**Aktualizuj i uruchom EuroScope.** Pobiera, instaluje i uruchamia jednym kliknięciem. Zatrzymuje się
tylko wtedy, gdy coś jest w „Do decyzji”.

**Powiadomienia o nowym AIRAC** (domyślnie wyłączone). Zadanie w Harmonogramie Windows uruchamia raz
dziennie `ESUpdater.exe --check`: jeśli jest nowy sektor, pobiera go zapamiętanym logowaniem i pokazuje
powiadomienie. Niczego nie instaluje i nigdy nie otwiera okna logowania.

Można też wczytać ręcznie pobrany ZIP („Wczytaj ZIP…”). Nie ma żadnego backendu.

**Instalacja = plan + przegląd.** Paczka jest rozpakowywana do `%LOCALAPPDATA%\ESUpdater\staging`,
porównywana z folderem, a lista zmian pokazywana przed zapisem czegokolwiek:

| Plik | Co się dzieje |
|---|---|
| `*.prf` | Bazą jest profil użytkownika. Linia `sector` wskazuje nowy `.sct`. Zostają: logowanie (LastSession), skróty ASR, ostatnie pliki i lista pluginów. Pluginy nowo dodane przez vACC są dopisywane, a te z nieistniejącym DLL usuwane. Plugin usunięty przez użytkownika **nie** wraca. |
| `*.asr` (widoki) | Zmienione przez użytkownika zostają – zmieniają się tylko `SECTORFILE`/`SECTORTITLE`. Niezmienione są brane z paczki. Własne widoki i profile spoza paczki też są podpinane do nowego sektora. |
| `.sct/.ese` | Nowe są dodawane, stare usuwane (są w kopii). Aktywne pasy (`.rwy`) przechodzą na nowy sektor. |
| `Settings/*/Screen.txt`, `*general.txt`, `PLUGINS.txt` | Scalanie po kluczach: wartości zmienione przez użytkownika + nowe klucze i domyślne wartości vACC. |
| Listy `Settings/*/DEP.txt`, `ARR.txt`, `SIL.txt` itd. | Scalanie po kolumnach: kolejność, szerokości i usunięcia użytkownika zostają, nowe kolumny vACC są wstawiane tam, gdzie ma je vACC. |
| `*.json` (np. XPGuard) | To samo, jako scalanie głębokie. |
| Kod Hoppie, `*SettingsLocal*`, logi i dane CDM | Użytkownika, jeśli różnią się od tego, co wydał vACC. |
| Inne pliki zmienione i przez użytkownika, i przez vACC | Lista „Do decyzji”. Domyślnie zostaje wersja użytkownika, można przełączyć na wersję vACC. |
| Reszta | Zastępowana wersją z paczki, jeśli zmieniła się treść (same końce linii się nie liczą). |

Jak aplikacja rozpoznaje, co zmienił użytkownik:
- Po pierwszej aktualizacji zapisuje hashe SHA-256 i kopie plików konfiguracyjnych dokładnie
  w takiej postaci, w jakiej wydał je vACC (`%LOCALAPPDATA%\ESUpdater\baseline`). Dzięki temu
  scalanie jest prawdziwie trójstronne: klucz zachowuje wartość użytkownika tylko wtedy, gdy
  użytkownik ją zmienił – w przeciwnym razie wygrywa nowa wartość domyślna vACC.
- Przy pierwszym uruchomieniu nie ma jeszcze historii, więc aplikacja porównuje daty modyfikacji
  z datą pliku `.sct`.

Ta wiedza jest używana tylko dopóty, dopóki w folderze jest ten sam plik sektora. Jeśli ktoś podmieni
sektor ręcznie, aplikacja wraca do porównywania dat.

**Kopie zapasowe.** Są dwa rodzaje:

| | Ustawienia | Cały folder |
|---|---|---|
| Co zawiera | Tylko pliki użytkownika: profile, zmienione widoki i listy, ustawienia pluginów, kod Hoppie | Wszystko oprócz logów i `.pdb` |
| Rozmiar | ok. 30 kB | ok. 45 MB |
| Kiedy powstaje | Przy starcie aplikacji i przed aktualizacją, jeśli coś się zmieniło; ręcznie | Przed każdą zmianą plików; ręcznie |
| Ile zostaje | 30 automatycznych, ręczne bez limitu | 5 ostatnich |
| Przywracanie | Na obecny sektor, także nowszy; można wybrać pliki | Cofa wszystko, razem z sektorem i pluginami |

Kopię ustawień można wyeksportować do pliku i wczytać na innym komputerze. Przy przywracaniu działają
te same reguły scalania co przy aktualizacji, więc nowości od vACC zostają.

- **Hasło VATSIM nigdy nie trafia do kopii ustawień.** EuroScope trzyma je w `.prf` jawnym tekstem;
  po przywróceniu zostaje to, które jest w obecnym profilu. Kopie całego folderu zawierają profil
  razem z hasłem, więc nie należy ich nikomu wysyłać.
- Eksport „Dla kogoś” usuwa też dane logowania z profilu (CID, nazwisko, callsign), kod Hoppie,
  tokeny pluginów i ścieżki z nazwą użytkownika Windows.
- Kopia ustawień nie może zawierać plików wykonywalnych, więc wczytanie cudzej nie podłoży DLL.

Jeśli zapis się nie uda, folder jest automatycznie przywracany. Nic nie jest zmieniane, gdy działa
`EuroScope.exe`.

**Pluginy.** Lista repozytoriów jest w `plugins.json`. Własne pluginy można dopisać w takim samym
pliku w `%LOCALAPPDATA%\ESUpdater\plugins.json`:

| Plugin | Repo |
|---|---|
| CCAMS | kusterjs/CCAMS |
| CDM | rpuig2001/CDM |
| AMAN | EvenAR/euroscope-aman |
| vFPC | hpeter2/VFPC |
| DiscordEuroscope | Kirollos/DiscordEuroscope (wersje testowe, bo taka jest zainstalowana) |
| QuickText | johnsonlukee18e-netizen/ESquicktext (spoza paczki: można doinstalować, trafia do wszystkich profili) |

Podmieniany jest tylko DLL – konfiguracje (`CDMconfig.xml`, `Sid.json`, …) zostają. Wersję
aplikacja czyta z zasobu wersji DLL; jeśli go nie ma, porównuje hash z plikiem z wydania.
DLL zaktualizowany z GitHuba nie zostanie nadpisany starszym z kolejnej paczki sektora, a nowszy
z paczki jest proponowany w „Do decyzji” (decyduje data zbudowania zapisana w pliku DLL).
TopSky, GRplugin, AFV, P21, VCH, vStrips, ESTrails, InitialClimb i XPGuard nie mają publicznych
wydań na GitHubie, więc aktualizuje je tylko paczka sektora.

## Struktura

```
main.py                       punkt wejścia
esupdater/aeronav.py          lista paczek z AeroNav
esupdater/install.py          odczyt instalacji, wykrywanie EuroScope.exe
esupdater/ownership.py        co jest użytkownika, a co wydał vACC
esupdater/merge.py            plan aktualizacji i jego wykonanie
esupdater/formats.py          scalanie .prf / .asr / klucz:wartość / JSON
esupdater/settings_backup.py  kopie samych ustawień, eksport i import
esupdater/backup.py           kopie całego folderu
esupdater/credentials.py      zapamiętane logowanie (Menedżer poświadczeń Windows)
esupdater/plugins.py          wydania z GitHuba
esupdater/schedule.py         codzienne sprawdzanie w Harmonogramie Windows
esupdater/gui/                okno PySide6, logowanie, pobieranie, powiadomienie
esupdater/gui/browser.py      strona w silniku Edge (WebView2)
```
