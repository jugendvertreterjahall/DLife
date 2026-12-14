"""Windows-Programme von DLife bauen (E41): ``DLife.exe`` (Starter) und ``DLife-Setup.exe`` (Installation).

Werkzeug: der C#-Compiler von .NET Framework 4 (``csc.exe``), der in Windows 10/11 enthalten ist – kein Download,
keine neue Abhängigkeit. Die erzeugten Programme brauchen zur Laufzeit nur .NET Framework 4.x (ebenfalls Teil von
Windows 10/11). Sie sind nicht digital signiert: Windows SmartScreen kann beim ersten Start warnen (siehe
docs/entwicklung/INSTALLATION.md).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

PROJEKT = Path(__file__).resolve().parents[1]
QUELLEN = Path(__file__).resolve().parent / "windows"
SYMBOL = PROJEKT / "Assets" / "DLife.ico"


class BauFehler(RuntimeError):
    pass


def csc_finden() -> Path:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for unterordner in ("Framework64", "Framework"):
        kandidat = windir / "Microsoft.NET" / unterordner / "v4.0.30319" / "csc.exe"
        if kandidat.is_file():
            return kandidat
    raise BauFehler("Der C#-Compiler von .NET Framework 4 (csc.exe) wurde nicht gefunden – er ist Teil von "
                    "Windows 10/11 (Ordner Windows\\Microsoft.NET\\Framework64\\v4.0.30319).")


def version() -> str:
    text = (PROJEKT / "src" / "core" / "version.py").read_text(encoding="utf-8")
    treffer = re.search(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', text)
    if not treffer:
        raise BauFehler("Version in src/core/version.py nicht lesbar.")
    return ".".join(treffer.groups())


def _versionsdatei(ordner: Path) -> Path:
    datei = ordner / "Version.cs"
    datei.write_text(f"static partial class DLifeVersion {{ public const string Nummer = \"{version()}.0\"; }}\n",
                     encoding="utf-8")
    return datei


def _kompilieren(ziel: Path, quellen: list[Path], *, referenzen: list[str], ressourcen: list[str] = ()) -> Path:
    if not SYMBOL.is_file():
        raise BauFehler("Assets/DLife.ico fehlt – erst packaging/symbol_erzeugen.py ausführen.")
    ziel.parent.mkdir(parents=True, exist_ok=True)
    befehl = [str(csc_finden()), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
              f"/win32icon:{SYMBOL}", f"/out:{ziel}", *[f"/r:{r}" for r in referenzen],
              *[f"/resource:{r}" for r in ressourcen], *[str(q) for q in quellen]]
    ergebnis = subprocess.run(befehl, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if ergebnis.returncode != 0 or not ziel.is_file():
        raise BauFehler(f"Kompilieren von {ziel.name} fehlgeschlagen:\n{ergebnis.stdout[-3000:]}{ergebnis.stderr[-2000:]}")
    return ziel


def starter_bauen(ziel: Path) -> Path:
    """``DLife.exe`` – startet die mitgelieferte Python-Laufzeit ohne Konsolenfenster, mit DLife-Symbol."""
    with tempfile.TemporaryDirectory() as tmp:
        return _kompilieren(Path(ziel), [QUELLEN / "DLife.cs", _versionsdatei(Path(tmp))],
                            referenzen=["System.Windows.Forms.dll"])


def setup_bauen(paket_zip: Path, ziel: Path) -> Path:
    """``DLife-Setup.exe`` – enthält ``paket_zip`` als Ressource und startet den Installationsassistenten."""
    with tempfile.TemporaryDirectory() as tmp:
        return _kompilieren(Path(ziel), [QUELLEN / "Setup.cs", _versionsdatei(Path(tmp))],
                            referenzen=["System.Windows.Forms.dll", "System.Drawing.dll", "System.IO.Compression.dll",
                                        "System.IO.Compression.FileSystem.dll"],
                            ressourcen=[f"{paket_zip},dlife_paket.zip"])
