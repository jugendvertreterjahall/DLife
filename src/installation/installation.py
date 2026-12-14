"""Installieren, Aktualisieren, Deinstallieren und Umzug aus der tragbaren Fassung (E41) – ohne Oberfläche, prüfbar.

Ordner (nur für den angemeldeten Windows-Nutzer, keine Administratorrechte nötig):

* Programm:     ``%LOCALAPPDATA%\\Programs\\DLife``   (python, programm, DLife.exe – wird bei Updates ersetzt)
* Daten:        ``%LOCALAPPDATA%\\DLife\\Daten``       (wird bei Updates und beim Deinstallieren NIE angefasst,
                                                        außer der Nutzer wählt ausdrücklich „Daten löschen“)
* Sicherungen:  ``%LOCALAPPDATA%\\DLife\\Sicherungen`` (bleiben immer erhalten)

Verknüpfungen: Startmenü (DLife, DLife mit Fehlerausgabe, DLife deinstallieren) und – wenn gewählt – Desktop, alle mit
dem DLife-Symbol. Eintrag unter „Apps & Features“ (HKCU, nur dieser Nutzer). Kein Autostart, keine Downloads.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PRODUKT = "DLife"
MARKE = "dlife_installation.json"
PAKET_MARKE = ".dlife_paket"
UNINSTALL_SCHLUESSEL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DLife"
PAKET_TEILE = ("python", "programm", "LIZENZEN", "DLife.exe", "LIESMICH.txt")
DIAGNOSE_DATEI = "DLife (mit Fehlerausgabe).bat"
_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DIAGNOSE_STARTER = r"""@echo off
rem DLife mit sichtbarer Fehlerausgabe starten (zur Fehlersuche). Normal: DLife.exe bzw. Verknuepfung "DLife".
setlocal
set "DLIFE=%~dp0"
set "PYTHONNOUSERSITE=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "DLIVE_KONSOLE=1"
cd /d "%DLIFE%programm"
"%DLIFE%python\python.exe" launcher.py
pause
"""


class InstallationsFehler(RuntimeError):
    """Für den Nutzer bestimmte Meldung (verständlich, mit Lösung)."""


@dataclass(frozen=True)
class Zielorte:
    programm: Path
    daten: Path
    sicherungen: Path
    startmenue: Path
    desktop: Path


@dataclass
class Optionen:
    desktop_verknuepfung: bool = True
    startmenue: bool = True


@dataclass
class Bericht:
    dateien: int = 0
    mib: float = 0.0
    aktualisiert_von: str = ""
    verknuepfungen: list[str] = field(default_factory=list)
    registriert: bool = False


# --------------------------------------------------------------------------- Ordner
def desktop_ordner() -> Path:
    """Desktop des Nutzers (auch wenn er z. B. nach OneDrive umgeleitet ist)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            from uuid import UUID

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", wintypes.BYTE * 8)]

            roh = UUID("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}").bytes_le       # FOLDERID_Desktop
            guid = GUID.from_buffer_copy(roh)
            zeiger = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(zeiger)) == 0:
                pfad = Path(zeiger.value)
                ctypes.windll.ole32.CoTaskMemFree(zeiger)
                return pfad
        except Exception:  # noqa: BLE001, S110 – Ersatz unten (Desktop im Benutzerordner)
            pass
    return Path.home() / "Desktop"


def standard_zielorte() -> Zielorte:
    lokal = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return Zielorte(programm=lokal / "Programs" / PRODUKT, daten=lokal / PRODUKT / "Daten",
                    sicherungen=lokal / PRODUKT / "Sicherungen",
                    startmenue=roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs" / PRODUKT,
                    desktop=desktop_ordner())


def test_zielorte(wurzel: Path) -> Zielorte:
    """Für Prüfläufe: alles unter einem Wegwerf-Ordner – nichts im echten Nutzerprofil."""
    wurzel = Path(wurzel)
    return Zielorte(programm=wurzel / "Programs" / PRODUKT, daten=wurzel / PRODUKT / "Daten",
                    sicherungen=wurzel / PRODUKT / "Sicherungen", startmenue=wurzel / "Startmenue" / PRODUKT,
                    desktop=wurzel / "Desktop")


# --------------------------------------------------------------------------- Paket und bestehende Installation
def paket_pruefen(quelle: Path) -> None:
    quelle = Path(quelle)
    fehlt = [teil for teil in ("python/pythonw.exe", "programm/launcher.py", "DLife.exe")
             if not (quelle / teil).is_file()]
    if fehlt:
        raise InstallationsFehler("Das Installationspaket ist unvollständig (" + ", ".join(fehlt) + "). Bitte "
                                  "DLife-Setup erneut herunterladen bzw. kopieren.")


def paket_version(quelle: Path) -> str:
    try:
        text = (Path(quelle) / "programm" / "src" / "core" / "version.py").read_text(encoding="utf-8")
    except OSError:
        return "?"
    for zeile in text.splitlines():
        if zeile.startswith("__version__"):
            return zeile.split("=", 1)[1].strip().strip("\"'")
    return "?"


def bestehende_installation(programm: Path) -> dict | None:
    try:
        daten = json.loads((Path(programm) / MARKE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return daten if isinstance(daten, dict) else None


def nur_dlife_reste(programm: Path) -> bool:
    """Ordner ohne Installationsmarke, in dem nur Teile eines DLife-Pakets liegen – Reste einer Deinstallation, z. B.
    Dateien, die Windows beim Entfernen noch festhielt (Abnahmetest B3). Solche Reste darf die Installation ersetzen."""
    try:
        eintraege = list(Path(programm).iterdir())
    except OSError:
        return False
    return bool(eintraege) and all(e.name in PAKET_TEILE or e.name == DIAGNOSE_DATEI for e in eintraege)


def _ziele_pruefen(ziel: Zielorte) -> None:
    programm, daten = ziel.programm.resolve(), ziel.daten.resolve()
    if programm == daten or daten.is_relative_to(programm) or programm.is_relative_to(daten):
        raise InstallationsFehler("Programm- und Datenordner müssen getrennt sein.")
    if programm.exists() and any(programm.iterdir()) and bestehende_installation(programm) is None \
            and not nur_dlife_reste(programm):
        raise InstallationsFehler(f"„{programm}“ ist nicht leer und keine DLife-Installation – es wird nichts "
                                  "überschrieben. Bitte einen leeren Ordner wählen.")


def _dateien(quelle: Path) -> list[Path]:
    ergebnis = []
    for teil in PAKET_TEILE:
        pfad = quelle / teil
        if pfad.is_file():
            ergebnis.append(pfad)
        elif pfad.is_dir():
            ergebnis.extend(p for p in sorted(pfad.rglob("*")) if p.is_file() and "__pycache__" not in p.parts)
    return ergebnis


# --------------------------------------------------------------------------- Verknüpfungen und Registrierung
def verknuepfung_powershell(lnk: Path, ziel: Path, argumente: str, arbeitsordner: Path, symbol: Path,
                            beschreibung: str) -> None:
    """Windows-Verknüpfung über die eingebaute Shell-Schnittstelle (PowerShell, kein Zusatzprogramm)."""
    def q(text: str) -> str:
        return "'" + str(text).replace("'", "''") + "'"
    skript = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)});$s.TargetPath={q(ziel)};"
              f"$s.Arguments={q(argumente)};$s.WorkingDirectory={q(arbeitsordner)};$s.IconLocation={q(f'{symbol},0')};"
              f"$s.Description={q(beschreibung)};$s.Save()")
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ergebnis = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                               skript], capture_output=True, text=True, creationflags=_KEIN_FENSTER, timeout=60, check=False)
    if ergebnis.returncode != 0 or not lnk.is_file():
        raise InstallationsFehler(f"Verknüpfung „{lnk.name}“ konnte nicht angelegt werden "
                                  f"({(ergebnis.stderr or '').strip()[:160]}).")


class Registrierung:
    """Eintrag unter „Apps & Features“ (nur aktueller Nutzer, HKCU)."""

    def schreiben(self, werte: dict[str, object]) -> None:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_SCHLUESSEL) as schluessel:
            for name, wert in werte.items():
                art = winreg.REG_DWORD if isinstance(wert, int) else winreg.REG_SZ
                winreg.SetValueEx(schluessel, name, 0, art, wert)

    def entfernen(self) -> None:
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_SCHLUESSEL)
        except FileNotFoundError:
            pass


class ProtokollRegistrierung:
    """Für Prüfläufe: schreibt nichts in die Registry, sondern in eine Datei – nachprüfbar, ohne das System zu ändern."""

    def __init__(self, datei: Path):
        self.datei = Path(datei)

    def schreiben(self, werte: dict[str, object]) -> None:
        self.datei.parent.mkdir(parents=True, exist_ok=True)
        self.datei.write_text(json.dumps(werte, ensure_ascii=False, indent=1), encoding="utf-8")

    def entfernen(self) -> None:
        self.datei.unlink(missing_ok=True)


def _gleicher_inhalt(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return hashlib.sha256(a.read_bytes()).digest() == hashlib.sha256(b.read_bytes()).digest()
    except OSError:
        return False


def _kopieren(quelle: Path, ziel: Path) -> None:
    """Kopiert eine Paketdatei. Hält Windows eine gleichlautende alte Datei noch fest (z. B. eine geladene Schrift
    aus einer früheren Installation), bleibt sie stehen, wenn ihr Inhalt identisch ist (Abnahmetest B3)."""
    try:
        shutil.copy2(quelle, ziel)
    except PermissionError:
        if ziel.is_file() and _gleicher_inhalt(quelle, ziel):
            return
        raise InstallationsFehler(f"„{ziel}“ wird noch von einem anderen Programm benutzt. Bitte DLife schließen bzw. "
                                  "Windows neu starten und die Installation wiederholen.") from None


def _teil_ersetzen(ordner: Path) -> None:
    """Alte Programmteile entfernen – gesperrte Reste bleiben stehen und werden beim Kopieren geprüft."""
    if ordner.is_dir():
        shutil.rmtree(ordner, ignore_errors=True)


# --------------------------------------------------------------------------- Installieren
def installieren(quelle: Path, ziel: Zielorte, optionen: Optionen, *,
                 verknuepfung: Callable[..., None] = verknuepfung_powershell, registrierung=None,
                 fortschritt: Callable[[int, int, str], None] | None = None) -> Bericht:
    """Kopiert das Paket nach ``ziel.programm``. Bei einer vorhandenen DLife-Installation werden nur ``python`` und
    ``programm`` ersetzt (Update); Daten und Sicherungen bleiben unberührt."""
    quelle = Path(quelle)
    paket_pruefen(quelle)
    _ziele_pruefen(ziel)
    registrierung = registrierung if registrierung is not None else Registrierung()
    bericht = Bericht()
    alt = bestehende_installation(ziel.programm)
    if alt:
        bericht.aktualisiert_von = str(alt.get("version") or "?")
        for teil in ("python", "programm"):                    # nur Programmteile – nie Daten
            _teil_ersetzen(ziel.programm / teil)
    elif ziel.programm.exists() and nur_dlife_reste(ziel.programm):
        for teil in PAKET_TEILE:                               # Reste einer früheren Installation (B3)
            if (ziel.programm / teil).is_dir():
                _teil_ersetzen(ziel.programm / teil)
    dateien = _dateien(quelle)
    groesse = 0
    for nummer, datei in enumerate(dateien, start=1):
        ziel_datei = ziel.programm / datei.relative_to(quelle)
        ziel_datei.parent.mkdir(parents=True, exist_ok=True)
        _kopieren(datei, ziel_datei)
        groesse += ziel_datei.stat().st_size
        if fortschritt is not None and (nummer % 50 == 0 or nummer == len(dateien)):
            fortschritt(nummer, len(dateien), str(datei.relative_to(quelle)))
    (ziel.programm / DIAGNOSE_DATEI).write_text(DIAGNOSE_STARTER.replace("\n", "\r\n"), encoding="ascii")
    version = paket_version(quelle)
    ziel.daten.mkdir(parents=True, exist_ok=True)
    ziel.sicherungen.mkdir(parents=True, exist_ok=True)
    (ziel.programm / MARKE).write_text(json.dumps({
        "produkt": PRODUKT, "version": version, "installiert_am": datetime.now().replace(microsecond=0).isoformat(),
        "daten": str(ziel.daten), "sicherungen": str(ziel.sicherungen),
        "desktop_verknuepfung": optionen.desktop_verknuepfung, "startmenue": optionen.startmenue,
        "startmenue_ordner": str(ziel.startmenue), "desktop_ordner": str(ziel.desktop),
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    exe, symbol = ziel.programm / "DLife.exe", ziel.programm / "DLife.exe"
    pythonw = ziel.programm / "python" / "pythonw.exe"
    deinstallieren_skript = ziel.programm / "programm" / "src" / "installation" / "deinstallieren.py"
    if optionen.startmenue:
        for name, ziel_datei, argumente, beschreibung in (
                ("DLife.lnk", exe, "", "DLife starten"),
                ("DLife (mit Fehlerausgabe).lnk", ziel.programm / DIAGNOSE_DATEI, "", "DLife mit Fehlerausgabe starten"),
                ("DLife deinstallieren.lnk", pythonw, f'"{deinstallieren_skript}"', "DLife entfernen")):
            lnk = ziel.startmenue / name
            verknuepfung(lnk, ziel_datei, argumente, ziel.programm, symbol, beschreibung)
            bericht.verknuepfungen.append(str(lnk))
    if optionen.desktop_verknuepfung:
        lnk = ziel.desktop / "DLife.lnk"
        verknuepfung(lnk, exe, "", ziel.programm, symbol, "DLife starten")
        bericht.verknuepfungen.append(str(lnk))
    registrierung.schreiben({
        "DisplayName": PRODUKT, "DisplayVersion": version, "Publisher": PRODUKT, "DisplayIcon": f"{symbol},0",
        "InstallLocation": str(ziel.programm),
        "UninstallString": f'"{pythonw}" "{deinstallieren_skript}"',
        "NoModify": 1, "NoRepair": 1, "EstimatedSize": int(groesse / 1024),
    })
    bericht.registriert = True
    bericht.dateien, bericht.mib = len(dateien), round(groesse / 1024 ** 2, 1)
    return bericht


# --------------------------------------------------------------------------- Deinstallieren
def _spaeter_loeschen(*pfade: Path, warten_auf: int | None = None) -> None:
    """Löscht Ordner und Dateien erst, wenn der laufende Deinstallierer beendet ist – er liegt selbst im Programmordner
    und hält seine Dateien (Python, Schriften) bis zum Schluss fest (Abnahmetest B3). Danach bis zu zehn Versuche, damit
    auch kurz gesperrte Dateien verschwinden."""
    pid = os.getpid() if warten_auf is None else int(warten_auf)
    ziele = ",".join("'" + str(p).replace("'", "''") + "'" for p in pfade)
    skript = (f"Wait-Process -Id {pid} -Timeout 900 -ErrorAction SilentlyContinue; "
              f"foreach ($versuch in 1..10) {{ $rest = @({ziele}) | Where-Object {{ Test-Path -LiteralPath $_ }}; "
              "if (-not $rest) { break }; foreach ($p in $rest) { Remove-Item -LiteralPath $p -Recurse -Force "
              "-ErrorAction SilentlyContinue }; Start-Sleep -Seconds 2 }")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", skript],
                     creationflags=_KEIN_FENSTER | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _entfernen(pfad: Path, versuche: int = 8, pause: float = 0.25) -> bool:
    """Datei oder Ordner entfernen; kurz gesperrte Einträge (z. B. die Startmenü-Verknüpfung, über die der Deinstaller
    gerade gestartet wurde) werden mehrmals versucht (Abnahmetest B2). Gibt zurück, ob der Pfad weg ist."""
    for versuch in range(versuche):
        try:
            if pfad.is_dir():
                shutil.rmtree(pfad)
            elif pfad.exists():
                pfad.unlink()
            return True
        except OSError:
            if versuch + 1 < versuche:
                time.sleep(pause)
    return not pfad.exists()


def deinstallieren(programm: Path, *, daten_loeschen: bool = False, registrierung=None,
                   ordner_loeschen: Callable[[Path], None] = _spaeter_loeschen,
                   reste_spaeter_loeschen: Callable[..., None] = _spaeter_loeschen) -> dict[str, object]:
    """Entfernt Verknüpfungen, Registrierung und Programmordner. Daten nur auf ausdrücklichen Wunsch; Sicherungen
    bleiben immer erhalten. Was Windows gerade noch festhält, wird nach dem Beenden des Deinstallierers entfernt –
    die Deinstallation scheitert daran nie (Abnahmetest B2)."""
    programm = Path(programm)
    angaben = bestehende_installation(programm)
    if angaben is None:
        raise InstallationsFehler(f"In „{programm}“ ist keine DLife-Installation.")
    registrierung = registrierung if registrierung is not None else Registrierung()
    entfernt: list[str] = []
    spaeter: list[Path] = []
    startmenue = Path(str(angaben.get("startmenue_ordner") or ""))
    desktop_lnk = Path(str(angaben.get("desktop_ordner") or "")) / "DLife.lnk"
    for pfad, passt in ((startmenue, startmenue.name == PRODUKT and startmenue.is_dir()),
                        (desktop_lnk, desktop_lnk.is_file())):
        if not passt:
            continue
        if _entfernen(pfad):
            entfernt.append(str(pfad))
        else:
            spaeter.append(pfad)
    registrierung.entfernen()
    daten = Path(str(angaben.get("daten") or ""))
    daten_entfernt = False
    if daten_loeschen and daten.name == "Daten" and daten.parent.name == PRODUKT and daten.is_dir():
        daten_entfernt = _entfernen(daten)                     # nur der DLife-Datenordner, nie Sicherungen
        if not daten_entfernt:
            spaeter.append(daten)
    demo = daten.parent / "Demo"                                # erfundene Beispieldaten (B16) – nur mit Markierung
    if daten.parent.name == PRODUKT and (demo / ".dlife_demo").is_file() and _entfernen(demo):
        entfernt.append(str(demo))
    ordner_loeschen(programm)
    if spaeter:
        reste_spaeter_loeschen(*spaeter)
    return {"entfernt": entfernt, "daten_entfernt": daten_entfernt, "daten": str(daten),
            "sicherungen": str(angaben.get("sicherungen") or ""), "spaeter": [str(p) for p in spaeter]}


# --------------------------------------------------------------------------- Umzug aus der tragbaren Fassung
def tragbare_daten_finden(ordner: Path) -> Path:
    """Akzeptiert den Paketordner (mit ``.dlife_paket``) oder dessen ``Daten``-Ordner."""
    ordner = Path(ordner)
    if (ordner / PAKET_MARKE).is_file() and (ordner / "Daten").is_dir():
        return ordner / "Daten"
    if ordner.name == "Daten" and (ordner.parent / PAKET_MARKE).is_file():
        return ordner
    raise InstallationsFehler("Das ist kein tragbares DLife-Paket (es fehlt die Datei „.dlife_paket“ bzw. der "
                              "Ordner „Daten“). Bitte den Ordner „DLife“ auf dem Stick wählen.")


def _liste(ordner: Path) -> dict[str, int]:
    return {str(p.relative_to(ordner)).replace("\\", "/"): p.stat().st_size
            for p in sorted(ordner.rglob("*")) if p.is_file()}


def tragbare_daten_uebernehmen(quelle_daten: Path, ziel_daten: Path, sicherungen: Path) -> dict[str, object]:
    """Kopiert die Daten der tragbaren Fassung in den Datenordner der Installation – nur in einen leeren Ziel-
    ordner, mit vorheriger, geprüfter Sicherung der Quelle. Die Quelle wird nie verändert oder gelöscht."""
    quelle_daten, ziel_daten, sicherungen = Path(quelle_daten), Path(ziel_daten), Path(sicherungen)
    if ziel_daten.exists() and any(ziel_daten.iterdir()):
        raise InstallationsFehler("Im Datenordner der Installation liegen schon Daten – es wird nichts überschrieben. "
                                  "Ein Umzug ist nur in einen leeren Datenordner möglich.")
    vorher = _liste(quelle_daten)
    if not vorher:
        raise InstallationsFehler("Der Datenordner der tragbaren Fassung ist leer – es gibt nichts zu übernehmen.")
    sicherungen.mkdir(parents=True, exist_ok=True)
    zip_pfad = sicherungen / f"Umzug_tragbar_{datetime.now():%Y-%m-%d_%H-%M-%S}.zip"
    with zipfile.ZipFile(zip_pfad, "w", compression=zipfile.ZIP_DEFLATED) as archiv:
        for relativ in vorher:
            archiv.write(quelle_daten / relativ, relativ)
    with zipfile.ZipFile(zip_pfad) as archiv:                 # Sicherung prüfen, bevor kopiert wird
        if archiv.testzip() is not None or sorted(archiv.namelist()) != sorted(vorher):
            raise InstallationsFehler("Die Sicherung vor dem Umzug ist fehlerhaft – es wurde nichts übernommen.")
    shutil.copytree(quelle_daten, ziel_daten, dirs_exist_ok=True)
    nachher = _liste(ziel_daten)
    if nachher != vorher:
        raise InstallationsFehler("Die übernommenen Daten stimmen nicht mit der Quelle überein. Die Quelle und die "
                                  f"Sicherung ({zip_pfad}) sind unverändert vorhanden.")
    protokoll = {"zeit": datetime.now().replace(microsecond=0).isoformat(), "quelle": str(quelle_daten),
                 "ziel": str(ziel_daten), "dateien": len(vorher), "sicherung": str(zip_pfad)}
    (sicherungen / "Umzug_tragbar_protokoll.json").write_text(json.dumps(protokoll, ensure_ascii=False, indent=1),
                                                              encoding="utf-8")
    return protokoll
