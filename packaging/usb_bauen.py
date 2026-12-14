"""DLife als tragbares Windows-Paket bauen – z. B. direkt auf einen USB-Stick (E39, 12.12.2026).

Ohne Installation und ohne Downloads: Alles stammt aus dieser Entwicklungsumgebung.

  <Ziel>/DLife/
    python/            Kopie der Python-Laufzeit, auf der die Projekt-.venv beruht (Interpreter, DLLs, Standard-
                       bibliothek ohne Tests, Tcl/Tk) – also dieselbe Version, mit der getestet wurde
    python/Lib/site-packages/   GENAU die Pakete aus requirements-lock.txt (Dateien laut RECORD aus der .venv)
    programm/          Programmdateien (von Git verfolgt oder neu und nicht ignoriert) – nie Daten/, .env, Caches,
                       Tests, Entwicklerdoku
    Daten/             hier legt DLife alle Daten ab (Markierung .dlife_paket, siehe src/core/paths.py) – beim
                       Neubau NIE angefasst
    DLife.exe (E41: Starter mit Symbol, ohne Konsolenfenster), DLife starten.bat,
    DLife starten (mit Fehlerausgabe).bat, LIESMICH.txt, LIZENZEN/, .dlife_paket

Neubau über ein vorhandenes Paket ersetzt nur python/ und programm/. Ein fremder, nicht leerer Ordner wird nicht
überschrieben. Aufruf:  .venv\\Scripts\\python.exe packaging\\usb_bauen.py <Zielordner>
Nur Windows (x64). Optionale Pakete (requirements-optional.txt, u. a. GPL-lizenzierte Teile) kommen nicht mit.
"""
from __future__ import annotations

import importlib.metadata as metadaten
import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath

PROJEKT = Path(__file__).resolve().parents[1]
HAUPTSKRIPT = "DLive bis zum Ende.py"
MARKE = ".dlife_paket"
# Nicht ins Paket: Entwicklung und Tests (Daten/, .env und Caches sind ohnehin nicht in Git)
AUSSCHLUSS = ("tests/", "packaging/", "docs/entwicklung/", "AI_HANDOFF.md", "requirements-dev.txt", ".gitignore", ".vscode/",
              "docs/lizenzliste_erzeugen.py", "docs/STARTSEITE_VORSCHLAG.md", "docs/USB_PAKETIERUNG.md",
              "docs/AI_HANDOFF_ARCHIV.md", "Design_Update_Bericht.md", "Dashboards/Startdashboard vision",
              "docs/PROJEKTSTAND.md", "docs/screenshots/")      # Entwicklerstand und README-Bilder gehören nicht ins Paket
# … und in jedem Unterordner: Testordner, Testdateien, pytest-Konfiguration, Integrationsanleitungen für Entwickler
ENTWICKLER_NAMEN = {"conftest.py", "INTEGRATION_GUIDE.md"}
EINFUEHRUNG = "Assets/Einfuehrung"
EINFUEHRUNG_ENDUNGEN = {".mp4", ".srt", ".png", ".json"}
VERBOTEN_TEILE = {"Daten", "__pycache__", ".git", ".venv", ".env"}
VERBOTEN_ENDUNGEN = {".db", ".sqlite", ".sqlite3", ".pyc", ".log", ".zip"}
LAUFZEIT_DATEIEN = ("python.exe", "pythonw.exe", "LICENSE.txt")
LAUFZEIT_ORDNER = ("DLLs", "Lib", "tcl")
LAUFZEIT_OHNE = {"site-packages", "test", "tests", "idlelib", "turtledemo", "ensurepip", "__pycache__"}

STARTER = r"""@echo off
rem DLife vom Stick starten. Programm und Daten bleiben im Ordner DLife (Daten in "Daten").
setlocal
set "DLIFE=%~dp0"
set "DLIVE_BASE_DIR=%DLIFE%Daten"
set "PYTHONNOUSERSITE=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
cd /d "%DLIFE%programm"
start "" "%DLIFE%python\pythonw.exe" "launcher.py"
"""
STARTER_KONSOLE = STARTER.replace('start "" "%DLIFE%python\\pythonw.exe" "launcher.py"',
                                  'set "DLIVE_KONSOLE=1"\n"%DLIFE%python\\python.exe" "launcher.py"\npause')
LIESMICH = """DLife – tragbare Fassung für Windows (Stand {datum}, Programm {stand})
========================================================================

Starten:   Doppelklick auf „DLife.exe“ (oder „DLife starten.bat“). Es wird nichts installiert.
           Fest installieren mit Startmenü- und Desktop-Symbol: „DLife-Setup.exe“ (eigene Datei).
Erster Start: DLife zeigt die Nutzungsbedingungen und führt durch die Einrichtung (alles Optionale überspringbar).
Daten:     Alles, was du in DLife anlegst, liegt im Ordner „Daten“ neben dem Programm – also auf diesem Stick.
           Beim Aktualisieren des Programms bleibt „Daten“ unverändert.
Sicherung: In DLife unter Einstellungen → Backup. Bewahre Backups zusätzlich an einem zweiten Ort auf
           (ein Stick kann verloren gehen oder kaputtgehen).
Stick:     Bitte exFAT oder NTFS verwenden. FAT32 erlaubt keine Dateien über 4 GiB – große Videos und Backups
           passen dann nicht.
Offline:   Aufgaben, Notizen, Kalender, Lernpläne, Noten, Ziele, Passwort-Tresor, Backups und feste Jarvis-
           Aufträge („Lege ein ToDo … an“) gehen ohne Internet und ohne KI. Freie Fragen an Jarvis brauchen einen
           laufenden KI-Dienst (Ollama); beste.schule, Postfach, Outlook/Teams brauchen Internet.
Probleme:  „DLife starten (mit Fehlerausgabe).bat“ zeigt Fehlermeldungen in einem Fenster.
Lizenzen:  Ordner „LIZENZEN“ (Python, Tcl/Tk, alle mitgelieferten Pakete).
Voraussetzung: Windows 10 oder 11, 64 Bit.
Support:   {support}
"""


class PaketFehler(RuntimeError):
    pass


def _lock_pakete() -> dict[str, str]:
    pakete = {}
    for zeile in (PROJEKT / "requirements-lock.txt").read_text(encoding="utf-8").splitlines():
        zeile = zeile.split("#", 1)[0].strip()
        if "==" in zeile:
            name, version = zeile.split("==", 1)
            pakete[name.strip()] = version.strip()
    if not pakete:
        raise PaketFehler("requirements-lock.txt enthält keine Pakete.")
    return pakete


def _entwicklerdatei(pfad: str) -> bool:
    *ordner, name = PurePosixPath(pfad).parts
    return "tests" in ordner or name in ENTWICKLER_NAMEN or (name.startswith("test_") and name.endswith(".py"))


def _programmdateien() -> list[str]:
    # E41: auch neue, noch nicht committete (aber nicht ignorierte) Dateien – das Paket entspricht dem Arbeitsstand;
    # LIESMICH und .dlife_paket vermerken „+ nicht committete Änderungen“. Gelöschte Dateien kommen nicht mit.
    roh = subprocess.run(["git", "-C", str(PROJEKT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, check=True).stdout
    dateien = []
    for pfad in sorted({p for p in roh.decode("utf-8").split("\0") if p}):
        if pfad.startswith(AUSSCHLUSS) or pfad in AUSSCHLUSS or _entwicklerdatei(pfad):
            continue
        if not (PROJEKT / Path(pfad)).is_file():
            continue
        teile = PurePosixPath(pfad).parts
        if VERBOTEN_TEILE & set(teile) or PurePosixPath(pfad).suffix.lower() in VERBOTEN_ENDUNGEN:
            raise PaketFehler(f"Unerwartete Datei in Git, nicht ins Paket: {pfad}")
        dateien.append(pfad)
    # E41: Das Einführungsvideo ist (groß) von Git ausgenommen, gehört aber ins Paket.
    for datei in sorted((PROJEKT / EINFUEHRUNG).glob("*")):
        relativ = datei.relative_to(PROJEKT).as_posix()
        if datei.is_file() and datei.suffix.lower() in EINFUEHRUNG_ENDUNGEN and relativ not in dateien:
            dateien.append(relativ)
    if HAUPTSKRIPT not in dateien:
        raise PaketFehler("Das Hauptskript fehlt in der Dateiliste.")
    return dateien


def _kopieren(quelle: Path, ziel: Path) -> int:
    ziel.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(quelle, ziel)
    return ziel.stat().st_size


def _laufzeit(ziel: Path) -> int:
    basis = Path(sys.base_prefix)
    groesse = 0
    for name in LAUFZEIT_DATEIEN:
        groesse += _kopieren(basis / name, ziel / name)
    for dll in sorted(basis.glob("*.dll")):                      # python3*.dll, vcruntime*.dll
        groesse += _kopieren(dll, ziel / dll.name)
    for ordner in LAUFZEIT_ORDNER:
        for datei in sorted((basis / ordner).rglob("*")):
            relativ = datei.relative_to(basis)
            if datei.is_dir() or LAUFZEIT_OHNE & set(relativ.parts[1:]) or datei.suffix == ".pyc":
                continue
            groesse += _kopieren(datei, ziel / relativ)
    return groesse


def _pakete(ziel_site: Path) -> tuple[int, list[str]]:
    groesse, liste = 0, []
    for name, version in _lock_pakete().items():
        try:
            verteilung = metadaten.distribution(name)
        except metadaten.PackageNotFoundError as exc:
            raise PaketFehler(f"Paket „{name}“ ist in der .venv nicht installiert.") from exc
        if verteilung.version != version:
            raise PaketFehler(f"„{name}“: installiert {verteilung.version}, festgeschrieben {version}.")
        basis = Path(verteilung.locate_file(""))
        for eintrag in verteilung.files or []:
            relativ = PurePosixPath(str(eintrag))
            if ".." in relativ.parts or "__pycache__" in relativ.parts or relativ.suffix == ".pyc":
                continue                                          # Skripte außerhalb von site-packages, Caches
            quelle = basis / Path(relativ)
            if quelle.is_file():
                groesse += _kopieren(quelle, ziel_site / Path(relativ))
        liste.append(f"{name}=={version}")
    return groesse, liste


def _ziel_vorbereiten(ziel: Path) -> bool:
    """True = Neubau über ein vorhandenes Paket (Daten bleiben)."""
    if ziel.resolve().is_relative_to(PROJEKT) or PROJEKT.is_relative_to(ziel.resolve()):
        raise PaketFehler("Das Ziel darf nicht im Projektordner liegen (und ihn nicht enthalten).")
    if ziel.exists() and any(ziel.iterdir()):
        if not (ziel / MARKE).is_file():
            raise PaketFehler(f"„{ziel}“ ist nicht leer und kein DLife-Paket – es wird nichts überschrieben.")
        for teil in ("python", "programm"):
            shutil.rmtree(ziel / teil, ignore_errors=False) if (ziel / teil).exists() else None
        return True
    ziel.mkdir(parents=True, exist_ok=True)
    return False


def bauen(zielordner: Path) -> dict:
    if platform.system() != "Windows" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise PaketFehler("Dieses Paket wird für Windows x64 gebaut – bitte unter Windows (64 Bit) ausführen.")
    if sys.prefix == sys.base_prefix:
        raise PaketFehler("Bitte mit der Projekt-.venv ausführen (.venv\\Scripts\\python.exe), damit genau die "
                          "getesteten Pakete mitkommen.")
    ziel = Path(zielordner).resolve() / "DLife"
    neubau = _ziel_vorbereiten(ziel)
    dateien = _programmdateien()
    bericht: dict = {"ziel": str(ziel), "neubau_ueber_paket": neubau}
    bericht["laufzeit_mib"] = round(_laufzeit(ziel / "python") / 1024 ** 2, 1)
    paket_bytes, pakete = _pakete(ziel / "python" / "Lib" / "site-packages")
    bericht["pakete_mib"], bericht["pakete"] = round(paket_bytes / 1024 ** 2, 1), pakete
    programm_bytes = sum(_kopieren(PROJEKT / Path(p), ziel / "programm" / Path(p)) for p in dateien)
    bericht["programm_mib"], bericht["programmdateien"] = round(programm_bytes / 1024 ** 2, 1), len(dateien)
    (ziel / "Daten").mkdir(exist_ok=True)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import windows_bauen  # E41: DLife.exe mit Symbol (C#-Compiler von Windows)
    try:
        windows_bauen.starter_bauen(ziel / "DLife.exe")
    except windows_bauen.BauFehler as fehler:
        raise PaketFehler(str(fehler)) from fehler
    (ziel / "DLife starten.bat").write_text(STARTER.replace("\n", "\r\n"), encoding="ascii")
    (ziel / "DLife starten (mit Fehlerausgabe).bat").write_text(STARTER_KONSOLE.replace("\n", "\r\n"), encoding="ascii")
    stand = subprocess.run(["git", "-C", str(PROJEKT), "rev-parse", "--short", "HEAD"], capture_output=True,
                           text=True, check=False).stdout.strip() or "?"
    aenderungen = bool(subprocess.run(["git", "-C", str(PROJEKT), "status", "--porcelain"], capture_output=True,
                                      text=True, check=False).stdout.strip())
    stand_text = stand + (" + nicht committete Änderungen" if aenderungen else "")
    sys.path.insert(0, str(PROJEKT))
    from src.application.services.produkt import produkt
    (ziel / "LIESMICH.txt").write_text(LIESMICH.format(datum=f"{datetime.now():%d.%m.%Y}", stand=stand_text,
                                                       support=produkt().support_text()), encoding="utf-8-sig")
    lizenzen = ziel / "LIZENZEN"
    lizenzen.mkdir(exist_ok=True)
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", lizenzen / "Python-LICENSE.txt")
    # E41: Tcl und Tk bringen ihre Lizenz je nach Python-Version in unterschiedlichen Unterordnern mit
    for lizenz in sorted((Path(sys.base_prefix) / "tcl").glob("*/license.terms")):
        shutil.copy2(lizenz, lizenzen / f"{lizenz.parent.name}-license.terms")
    shutil.copy2(PROJEKT / "docs" / "DRITTANBIETER_LIZENZEN.md", lizenzen / "DRITTANBIETER_LIZENZEN.md")
    (ziel / MARKE).write_text(json.dumps({"gebaut": datetime.now().replace(microsecond=0).isoformat(),
                                          "programmstand": stand_text, "python": platform.python_version(),
                                          "pakete": pakete}, ensure_ascii=False, indent=1), encoding="utf-8")
    verboten = [p for p in ziel.rglob("*") if p.is_file() and (p.name == ".env" or (ziel / "programm" / "Daten") in p.parents)]
    if verboten:
        raise PaketFehler(f"Verbotene Dateien im Paket: {verboten[:3]}")
    bericht["gesamt_mib"] = round(sum(p.stat().st_size for p in ziel.rglob("*") if p.is_file()) / 1024 ** 2, 1)
    return bericht


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(bauen(Path(sys.argv[1])), ensure_ascii=False, indent=1))
    except PaketFehler as fehler:
        sys.exit(f"Abgebrochen: {fehler}")
