# Drittanbieter-Lizenzen

Erzeugt von `docs/lizenzliste_erzeugen.py` am 12.12.2026 aus der geprüften Umgebung (Python 3.14.5). Die Angaben stammen aus den Metadaten der Pakete und sind die Grundlage für die Lizenzentscheidung (F5) – **keine Rechtsberatung**.

## Laufzeit (immer nötig)

Alle Pflicht-Pakete stehen unter freizügigen Lizenzen (keine GPL/LGPL).

DLive selbst: Python (PSF-2.0) mit Tcl/Tk (BSD-artige Tcl/Tk-Lizenz). Wird ein Python-Laufzeitpaket mitgeliefert (z. B. auf dem USB-Stick), gehören deren Lizenztexte dazu.

| Paket | Version | Lizenz (laut Paket-Metadaten) | Hinweis |
|---|---|---|---|
| tzdata | 2026.4 | Apache-2.0 |  |
| customtkinter | 6.0.0 | Creative Commons Zero v1.0 Universal |  |
| pillow | 12.3.0 | MIT-CMU |  |
| requests | 2.34.2 | Apache-2.0 |  |
| urllib3 | 2.7.0 | MIT |  |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |  |
| darkdetect | 0.8.0 | BSD-3-Clause |  |
| typing_extensions | 4.16.0 | PSF-2.0 |  |
| packaging | 26.2 | Apache-2.0 OR BSD-2-Clause |  |
| charset-normalizer | 3.5.1 | MIT |  |
| idna | 3.19 | BSD-3-Clause |  |
| certifi | 2026.7.22 | MPL-2.0 | Datei-Copyleft: unverändert weitergeben, Lizenz beilegen |
| cffi | 2.1.1 | MIT-0 |  |
| pycparser | 3.12 | BSD-3-Clause |  |

## Optional (nur für einzelne Funktionen)

Ohne diese Pakete startet DLive; der jeweilige Bereich meldet, was fehlt. Laut Metadaten unter Copyleft-Lizenz: **PyMsgBox, MouseInfo** – alle nachgezogen von `pyautogui` (Jarvis steuert Maus und Tastatur). Für eine Weitergabe oder einen Verkauf ist das zu klären oder `pyautogui` wegzulassen. `anthropic` (Cloud-KI) ist bis zur Freigabe externer Datenübertragung gesperrt (F28b).

| Paket | Version | Lizenz (laut Paket-Metadaten) | Hinweis |
|---|---|---|---|
| PyAutoGUI | 0.9.54 | BSD |  |
| anthropic | 2.8.0 | Apache-2.0 |  |
| PyMsgBox | 2.0.1 | GNU General Public License v3 or later (GPLv3+) | **Copyleft – vor Weitergabe klären** |
| pytweening | 1.2.0 | MIT |  |
| PyScreeze | 1.0.1 | MIT |  |
| PyGetWindow | 0.0.9 | BSD |  |
| MouseInfo | 0.1.3 | GPLv3+ | **Copyleft – vor Weitergabe klären** |
| anyio | 4.16.0 | MIT |  |
| docstring_parser | 0.18.0 | MIT |  |
| httpx2 | 2.16.0 | BSD-3-Clause |  |
| jiter | 0.19.0 | MIT |  |
| opentelemetry-api | 1.45.2 | Apache-2.0 |  |
| pydantic | 2.14.3 | MIT |  |
| sniffio | 1.3.1 | MIT OR Apache-2.0 |  |
| PyRect | 0.2.0 | BSD |  |
| pyperclip | 1.11.0 | BSD |  |
| httpcore2 | 2.16.0 | BSD-3-Clause |  |
| truststore | 0.10.5 | MIT |  |
| annotated-types | 0.8.0 | MIT |  |
| pydantic_core | 2.50.4 | MIT |  |
| typing-inspection | 0.4.5 | MIT |  |
| h11 | 0.16.0 | MIT |  |
| pypdf | – | nicht installiert (ungetestet) | |
| python-docx | – | nicht installiert (ungetestet) | |
| keyring | – | nicht installiert (ungetestet) | |

## Nur Entwicklung und Tests (wird nicht ausgeliefert)

| Paket | Version | Lizenz (laut Paket-Metadaten) | Hinweis |
|---|---|---|---|
| pytest | 9.1.1 | MIT |  |
| ruff | 0.17.5 | MIT |  |
| colorama | 0.4.6 | BSD License |  |
| iniconfig | 2.3.0 | MIT |  |
| pluggy | 1.6.0 | MIT |  |
| Pygments | 2.21.0 | BSD-2-Clause |  |

## Dienste (keine Bibliotheken)

beste.schule (API, mit Konto), Microsoft Graph (Outlook/Teams, mit eigener App-Registrierung), YouTube-oEmbed (nur Titel beim Import von Links), eigenes IMAP-/SMTP-Konto, lokale KI über Ollama (eigene Installation; Modelle haben eigene Lizenzen). Schrift Candara ist eine Windows-Systemschrift und wird nicht mitgeliefert.
