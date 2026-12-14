"""Zentrale Pfadauflösung für DLive.

Drei Wurzeln, bewusst getrennt:

* ``app_root()``   – Programmverzeichnis (Code, Assets). Schreibgeschützt denkbar.
* ``base_data_dir()`` – gemeinsamer Datenstamm der Installation (``Daten/``).
  Liegt standardmäßig NEBEN dem Programm, damit ein USB-Stick alles mitnimmt.
* ``user_data_dir()`` – Datenordner des angemeldeten Nutzers. Für den ersten
  (bisherigen) Account ist das der Datenstamm selbst, damit vorhandene Daten
  unverändert weiter funktionieren. Weitere Nutzer erhalten
  ``Daten/Benutzer/<id>/``.

Überschreibbar per Umgebungsvariable (vom Launcher gesetzt, nie vom Nutzerinhalt):

* ``DLIVE_BASE_DIR``  – anderer Datenstamm (z. B. Tests, getrennte Datenpartition)
* ``DLIVE_DATA_DIR``  – Datenordner des angemeldeten Nutzers

E41 – drei Fassungen, erkannt an einer Markierung neben dem Ordner ``programm``:

* **installiert** (``dlife_installation.json``): Programm unter ``%LOCALAPPDATA%/Programs/DLife``, Daten
  getrennt davon unter ``%LOCALAPPDATA%/DLife/Daten``, Sicherungen unter ``%LOCALAPPDATA%/DLife/Sicherungen``.
  Ein Update ersetzt nur das Programm – Daten und Sicherungen bleiben unberührt.
* **tragbar** (``.dlife_paket``, z. B. USB-Stick): Daten im Ordner ``Daten`` neben ``programm``.
* **Entwicklung** (keine Markierung): ``<Programm>/Daten`` wie bisher.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

#: Ordner unterhalb des Datenstamms, die NICHT zu den Daten eines einzelnen
#: Nutzers gehören. Backup, Wiederherstellung und "Alles löschen" eines Nutzers
#: dürfen sie nie anfassen (Mandantentrennung).
GESCHUETZTE_STAMMORDNER = ("System", "Benutzer", "Backups")

_ENV_BASE = "DLIVE_BASE_DIR"
_ENV_USER = "DLIVE_DATA_DIR"
INSTALLATIONS_MARKE = "dlife_installation.json"
PAKET_MARKE = ".dlife_paket"


def app_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _lokale_appdaten() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def installationsart() -> str:
    """„installiert“, „tragbar“ oder „entwicklung“ – nach der Markierung neben dem Programmordner."""
    huelle = app_root().parent
    if (huelle / INSTALLATIONS_MARKE).is_file():
        return "installiert"
    if (huelle / PAKET_MARKE).is_file():
        return "tragbar"
    return "entwicklung"


def _installations_angaben() -> dict:
    try:
        daten = json.loads((app_root().parent / INSTALLATIONS_MARKE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return daten if isinstance(daten, dict) else {}


def standard_datenordner_installiert() -> Path:
    return _lokale_appdaten() / "DLife" / "Daten"


def standard_sicherungen_installiert() -> Path:
    return _lokale_appdaten() / "DLife" / "Sicherungen"


def base_data_dir() -> Path:
    override = os.environ.get(_ENV_BASE, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    art = installationsart()
    if art == "installiert":
        eigener = str(_installations_angaben().get("daten") or "").strip()
        return Path(eigener).expanduser() if eigener else standard_datenordner_installiert()
    if art == "tragbar":
        return app_root().parent / "Daten"
    return app_root() / "Daten"


def sicherungs_ordner(datenordner: Path) -> Path:
    """Wohin Backups eines Datenordners gehen. Installiert: eigener Bereich außerhalb der Daten (bleibt beim
    Deinstallieren und bei „Alles löschen“ erhalten); sonst wie bisher ``<Daten>/Backups``."""
    if installationsart() != "installiert" or os.environ.get(_ENV_BASE, "").strip():
        return Path(datenordner) / "Backups"
    eigener = str(_installations_angaben().get("sicherungen") or "").strip()
    wurzel = Path(eigener).expanduser() if eigener else standard_sicherungen_installiert()
    try:
        relativ = Path(datenordner).resolve().relative_to(base_data_dir().resolve())
    except ValueError:
        relativ = Path()
    return wurzel / relativ


def user_data_dir() -> Path:
    override = os.environ.get(_ENV_USER, "").strip()
    return Path(override).expanduser().resolve() if override else base_data_dir()


def system_dir() -> Path:
    """Installationsweite Verwaltungsdaten: Konten, Audit, Nutzungszähler, Logs."""
    path = base_data_dir() / "System"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = system_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir_for_user(user_id: str, *, is_primary: bool) -> Path:
    """Datenordner eines Kontos. Der Primärnutzer behält den Altbestand."""
    if is_primary:
        return base_data_dir()
    if not user_id or any(zeichen in user_id for zeichen in "/\\.:"):
        raise ValueError("Ungültige Nutzer-ID für einen Datenpfad")
    return base_data_dir() / "Benutzer" / user_id


def ist_geschuetzter_stammeintrag(eintrag: Path, datenordner: Path) -> bool:
    """True, wenn ``eintrag`` ein installationsweiter Ordner im Datenstamm ist.

    Nur relevant, wenn der Nutzerordner gleich dem Datenstamm ist (Primärnutzer).
    """
    try:
        gleich_stamm = datenordner.resolve() == base_data_dir().resolve()
    except OSError:
        gleich_stamm = False
    return gleich_stamm and eintrag.name in GESCHUETZTE_STAMMORDNER
