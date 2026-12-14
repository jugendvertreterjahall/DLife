"""Produktreife (E34, 12.12.2026): Abhängigkeiten vollständig erklärt, Lizenzliste aktuell, Optionales bleibt optional.

* Jedes Drittanbieter-Modul, das irgendwo im Projekt importiert wird, gehört zu einem Paket in einer der
  ``requirements*.txt`` – ein neuer Import ohne Eintrag fällt hier auf.
* Pflicht-Pakete sind installiert und mindestens in der angegebenen Fassung vorhanden.
* ``requirements-lock.txt`` und ``docs/DRITTANBIETER_LIZENZEN.md`` passen zur Umgebung (sonst neu erzeugen mit
  ``docs/lizenzliste_erzeugen.py``); kein Copyleft-Paket unter den Pflicht-Paketen.
* Fehlt das optionale ``pyautogui``, meldet Jarvis das verständlich statt „No module named …“.
"""
from __future__ import annotations

import ast
import re
import sys
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

WURZEL = Path(__file__).resolve().parent.parent
AUSGESCHLOSSEN = {".venv", ".git", "__pycache__", "Daten", ".claude"}
# Modulname → Paketname auf PyPI (nur wo sie sich unterscheiden oder das Paket nicht installiert ist)
MODUL_ZU_PAKET = {"PIL": "pillow", "docx": "python-docx", "pyautogui": "pyautogui", "pypdf": "pypdf",
                  "keyring": "keyring", "anthropic": "anthropic"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _anforderungen(datei: str) -> dict[str, Requirement]:
    ergebnis = {}
    for zeile in (WURZEL / datei).read_text(encoding="utf-8").splitlines():
        zeile = zeile.split("#", 1)[0].strip()
        if zeile and not zeile.startswith("-"):
            anforderung = Requirement(zeile)
            ergebnis[_norm(anforderung.name)] = anforderung
    return ergebnis


def _drittanbieter_module() -> dict[str, str]:
    """Oberstes Modul → eine Datei, die es importiert (lokale Pakete und Standardbibliothek ausgenommen)."""
    lokal = {p.stem for p in WURZEL.glob("*.py")} | {p.name for p in WURZEL.iterdir() if p.is_dir()}
    lokal |= {p.stem for p in (WURZEL / "tests").glob("*.py")}       # gemeinsame Testhilfen (z. B. Attrappen)
    gefunden: dict[str, str] = {}
    for datei in WURZEL.rglob("*.py"):
        teile = datei.relative_to(WURZEL).parts
        if any(t in AUSGESCHLOSSEN for t in teile):
            continue
        baum = ast.parse(datei.read_text(encoding="utf-8-sig"))
        for knoten in ast.walk(baum):
            if isinstance(knoten, ast.Import):
                namen = [a.name for a in knoten.names]
            elif isinstance(knoten, ast.ImportFrom) and not knoten.level and knoten.module:
                namen = [knoten.module]
            else:
                continue
            for name in namen:
                oben = name.split(".")[0]
                neben_dem_skript = (datei.parent / f"{oben}.py").is_file()   # z. B. packaging/: Skript + Hilfsmodul
                if (oben not in sys.stdlib_module_names and oben not in lokal and oben != "__future__"
                        and not neben_dem_skript):
                    gefunden.setdefault(oben, str(Path(*teile)))
    return gefunden


def test_jeder_import_ist_als_abhaengigkeit_erklaert():
    erklaert = {**_anforderungen("requirements.txt"), **_anforderungen("requirements-optional.txt"),
                **_anforderungen("requirements-dev.txt")}
    paket_zu_dist = metadata.packages_distributions()
    fehlend = {}
    for modul, datei in _drittanbieter_module().items():
        pakete = [MODUL_ZU_PAKET[modul]] if modul in MODUL_ZU_PAKET else paket_zu_dist.get(modul, [modul])
        if not any(_norm(p) in erklaert for p in pakete):
            fehlend[modul] = datei
    assert fehlend == {}, f"Importe ohne Eintrag in requirements*.txt: {fehlend}"


def test_pflicht_pakete_installiert_und_aktuell_genug():
    for name, anforderung in _anforderungen("requirements.txt").items():
        version = Version(metadata.version(name))
        assert anforderung.specifier.contains(version, prereleases=True), f"{name} {version} passt nicht zu {anforderung}"
    assert not set(_anforderungen("requirements.txt")) & set(_anforderungen("requirements-optional.txt"))


def test_lock_und_lizenzliste_passen_zur_umgebung():
    lock = [z for z in (WURZEL / "requirements-lock.txt").read_text(encoding="utf-8").splitlines() if z and not z.startswith("#")]
    gepinnt = {_norm(z.split("==")[0]): z.split("==")[1] for z in lock}
    for name in _anforderungen("requirements.txt"):
        assert name in gepinnt, f"{name} fehlt in requirements-lock.txt"
    abweichend = {n: (v, metadata.version(n)) for n, v in gepinnt.items() if metadata.version(n) != v}
    assert abweichend == {}, f"Umgebung weicht vom Lock ab – docs/lizenzliste_erzeugen.py ausführen: {abweichend}"
    lizenzen = (WURZEL / "docs" / "DRITTANBIETER_LIZENZEN.md").read_text(encoding="utf-8")
    abschnitt = lizenzen.split("## Laufzeit", 1)[1].split("## Optional", 1)[0]
    for name, version in gepinnt.items():
        assert re.search(rf"\| {re.escape(name)} \| {re.escape(version)} \|", _norm_tabelle(abschnitt)), name
    assert "**Copyleft" not in abschnitt                                  # keine GPL/LGPL unter den Pflicht-Paketen


def _norm_tabelle(text: str) -> str:
    return re.sub(r"\| ([^|]+?) \|", lambda m: f"| {_norm(m.group(1))} |", text)


def test_fehlende_desktop_steuerung_wird_verstaendlich_gemeldet(monkeypatch):
    from src.infrastructure.ai.dlive_tools import DLiveInternalTools
    monkeypatch.setitem(sys.modules, "pyautogui", None)                     # Import schlägt fehl wie ohne Paket
    monkeypatch.delitem(sys.modules, "src.infrastructure.desktop.controller", raising=False)
    with pytest.raises(NotImplementedError, match="optionales Paket „pyautogui“"):
        DLiveInternalTools.desktop.fget(SimpleNamespace(_desktop=None))
