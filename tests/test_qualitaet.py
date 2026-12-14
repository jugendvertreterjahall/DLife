"""Statische Qualitätsprüfungen über den Quelltext.

Jede Prüfung hier ist aus einem tatsächlich gefundenen Fehler entstanden und soll
verhindern, dass dieselbe Fehlerklasse unbemerkt zurückkommt.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
_AUSGESCHLOSSEN = {".venv", ".git", "__pycache__", "Daten", ".pytest_cache", ".ruff_cache", "runtime", "build", "dist"}


def quelldateien() -> list[Path]:
    return [p for p in PROJEKT.rglob("*.py") if not (_AUSGESCHLOSSEN & set(p.relative_to(PROJEKT).parts))]


def test_oberflaechenklassen_ueberschreiben_keine_tk_interna():
    """Ein Attribut ``self._register`` in einer Widget-Klasse überschrieb eine interne Tk-Methode:
    ``after()`` schlug dadurch fehl und „Verbindung prüfen“ zeigte nie ein Ergebnis."""
    tkinter = pytest.importorskip("tkinter")
    ctk = pytest.importorskip("customtkinter")

    intern: set[str] = {"_name", "_w", "tk", "master", "children", "widgetName", "_tclCommands", "_last_child_ids"}
    for klasse in (tkinter.Misc, tkinter.BaseWidget, tkinter.Wm, tkinter.Tk, tkinter.Toplevel, tkinter.Frame,
                   tkinter.Canvas, ctk.CTkFrame, ctk.CTk, ctk.CTkLabel, ctk.CTkScrollableFrame, ctk.CTkToplevel,
                   ctk.CTkCanvas):
        intern |= set(dir(klasse))
    erlaubt = {"__init__", "destroy"}            # bewusstes Überschreiben mit super()-Aufruf

    verstoesse = []
    dateien = list((PROJEKT / "ui").glob("*.py")) + [PROJEKT / "mail" / "ui.py"]
    for datei in dateien:
        baum = ast.parse(datei.read_text(encoding="utf-8"))
        for klasse in (k for k in ast.walk(baum) if isinstance(k, ast.ClassDef)):
            basen = [ast.unparse(basis) for basis in klasse.bases]
            if not any("ctk." in basis or "tk." in basis for basis in basen):
                continue
            namen = {f.name for f in klasse.body if isinstance(f, ast.FunctionDef)}
            for knoten in ast.walk(klasse):
                ziele = knoten.targets if isinstance(knoten, ast.Assign) else \
                    [knoten.target] if isinstance(knoten, (ast.AnnAssign, ast.AugAssign)) else []
                for ziel in ziele:
                    for teil in ast.walk(ziel):
                        if isinstance(teil, ast.Attribute) and isinstance(teil.value, ast.Name) and teil.value.id == "self":
                            namen.add(teil.attr)
            treffer = sorted((namen & intern) - erlaubt)
            if treffer:
                verstoesse.append(f"{datei.name}:{klasse.name}: {treffer}")
    assert verstoesse == [], "Attribute/Methoden überschreiben Tk-Interna:\n" + "\n".join(verstoesse)


# Muster echter Zugangsdaten. Testdaten sind bewusst als solche erkennbar („test“, „nicht-echt“, „beispiel“).
_GEHEIMNIS = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9]{32,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}"
)


def test_kein_quelltext_enthaelt_zugangsdaten():
    funde = []
    for datei in quelldateien():
        for nummer, zeile in enumerate(datei.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            treffer = _GEHEIMNIS.search(zeile)
            if treffer and not re.search(r"test|nicht-echt|beispiel|example", treffer.group(0), re.I):
                funde.append(f"{datei.relative_to(PROJEKT)}:{nummer}")
    assert funde == [], "Mögliche Zugangsdaten im Quelltext:\n" + "\n".join(funde)


def test_geheimnisse_und_nutzerdaten_sind_von_git_ausgeschlossen():
    regeln = {zeile.strip().lstrip("﻿") for zeile in (PROJEKT / ".gitignore").read_text(encoding="utf-8-sig").splitlines()}
    for pflicht in (".env", "Daten/", "*.db", ".venv/"):
        assert pflicht in regeln, f"{pflicht} fehlt in .gitignore"


def test_diagnoseskript_gibt_keine_werte_aus_der_env_aus(tmp_path, monkeypatch, capsys):
    """Das frühere mail_env_check.py druckte die .env zeilenweise – samt Passwort."""
    quelle = (PROJEKT / "mail_env_check.py").read_text(encoding="utf-8")
    skript = tmp_path / "mail_env_check.py"
    skript.write_text(quelle, encoding="utf-8")
    (tmp_path / ".env").write_text(
        "DLIVE_MAIL_ADDRESS=jemand@example.org\nDLIVE_MAIL_PASSWORD=TopGeheimesPasswort99\n# Kommentar\n", encoding="utf-8")
    monkeypatch.delenv("DLIVE_MAIL_ADDRESS", raising=False)
    monkeypatch.delenv("DLIVE_MAIL_PASSWORD", raising=False)
    monkeypatch.syspath_prepend(str(PROJEKT))

    import runpy
    runpy.run_path(str(skript), run_name="__main__")
    ausgabe = capsys.readouterr().out
    assert "TopGeheimesPasswort99" not in ausgabe and "jemand@example.org" not in ausgabe
    assert "DLIVE_MAIL_PASSWORD = <21 Zeichen>" in ausgabe and "Passwort vorhanden: ja (21 Zeichen)" in ausgabe
    # Das Skript setzt Umgebungsvariablen über den .env-Lader; für die übrigen Tests wieder entfernen.
    monkeypatch.setenv("DLIVE_MAIL_ADDRESS", "")
    monkeypatch.setenv("DLIVE_MAIL_PASSWORD", "")
