"""Jarvis-Seite: Chat-Speicherung (F17) in der LAUFENDEN App – über die echten Knöpfe, mit Wegwerf-Datenordner.

Kernfrage: Kann ein Chat versehentlich überschrieben oder gelöscht werden? Dazu F16 „zu Notizen hinzufügen“. Der Treiber
(``jarvis_ablaeufe_treiber.py``) läuft in einem eigenen Prozess (Tk und globale Namen des Hauptskripts).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
TREIBER = Path(__file__).resolve().parent / "jarvis_ablaeufe_treiber.py"

pytestmark = [pytest.mark.gui, pytest.mark.langsam]


def test_jarvis_chats_werden_nie_unbeabsichtigt_ueberschrieben_oder_geloescht(tmp_path):
    daten = tmp_path / "Daten"
    umgebung = {k: v for k, v in os.environ.items()
                if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER"} and not k.startswith("DLIVE_SMOKE")}
    umgebung.update({
        "DLIVE_BASE_DIR": str(daten), "DLIVE_DATA_DIR": str(daten), "DLIVE_MAIL_ADDRESS": "", "DLIVE_MAIL_PASSWORD": "",
        "OLLAMA_HOST": "http://127.0.0.1:9", "PYTHONIOENCODING": "utf-8",
    })
    ergebnis = subprocess.run([sys.executable, str(TREIBER)], cwd=str(PROJEKT), env=umgebung, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=240)
    zeile = next((z for z in ergebnis.stdout.splitlines() if z.startswith("JARVIS_ABLAEUFE ")), None)
    assert zeile, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-4000:]}"
    befund = json.loads(zeile.removeprefix("JARVIS_ABLAEUFE "))
    assert befund["fehler"] is None, befund["fehler"]
    assert len(befund["pruefungen"]) == 48 and all(befund["pruefungen"].values()), befund["pruefungen"]   # +2 F21 (21.11.), +11 F16 2–9, +1 Lernplan öffnen, +2 Postfach, +4 Passwörter, +2 Lernplan-Import (12.12.), +4 Startseite (12.12.), +4 Mail-Aufträge F5 (12.12.), +1 Schulziele F7 (12.12.)
    assert not [d for d in befund["dialoge"] if d["art"] == "fehler"], befund["dialoge"]
