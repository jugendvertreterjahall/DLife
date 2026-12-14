"""Notizen v2: die Dialog-Abläufe in der LAUFENDEN App – über die echten Knöpfe, mit Wegwerf-Datenordner.

Archivieren, Löschen (verneint/bestätigt), Papierkorb öffnen (inkl. Übernahme des alten Datei-Papierkorbs),
Wiederherstellen, endgültiges Löschen nach Bestätigung, Leeren. Kernfrage: Geht unbeabsichtigt etwas verloren?
Der Treiber (``notizen_ablaeufe_treiber.py``) läuft in einem eigenen Prozess, damit Tk und die globalen Namen
des Hauptskripts die übrigen Tests nicht berühren.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
TREIBER = Path(__file__).resolve().parent / "notizen_ablaeufe_treiber.py"

pytestmark = [pytest.mark.gui, pytest.mark.langsam]


def test_notizen_dialogablaeufe_ohne_unbeabsichtigten_verlust(tmp_path):
    daten = tmp_path / "Daten"
    umgebung = {k: v for k, v in os.environ.items()
                if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER"} and not k.startswith("DLIVE_SMOKE")}
    umgebung.update({
        "DLIVE_BASE_DIR": str(daten), "DLIVE_DATA_DIR": str(daten), "DLIVE_MAIL_ADDRESS": "", "DLIVE_MAIL_PASSWORD": "",
        "OLLAMA_HOST": "http://127.0.0.1:9", "PYTHONIOENCODING": "utf-8",
    })
    ergebnis = subprocess.run([sys.executable, str(TREIBER)], cwd=str(PROJEKT), env=umgebung, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=240)
    zeile = next((z for z in ergebnis.stdout.splitlines() if z.startswith("NOTIZEN_ABLAEUFE ")), None)
    assert zeile, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-4000:]}"
    befund = json.loads(zeile.removeprefix("NOTIZEN_ABLAEUFE "))
    assert befund["fehler"] is None, befund["fehler"]
    # 21 Prüfungen der Dialog-Abläufe + 7 Prüfungen zu F12 (Rückfrage bei ungespeicherten Änderungen).
    # Vorher stand hier die Beobachtung „+ neue Notiz verwirft ungespeicherte Änderungen ohne Rückfrage“ –
    # mit F12 (Nutzerentscheidung 17.11.) bewusst geändert.
    assert len(befund["pruefungen"]) == 28 and all(befund["pruefungen"].values()), befund["pruefungen"]
    assert not [d for d in befund["dialoge"] if d["art"] in {"fehler", "warnung"}], befund["dialoge"]
