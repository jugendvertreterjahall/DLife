"""E39 (12.12.2026): DLive ohne Internet und ohne KI-Dienst – Start, Kernfunktionen, verständliches Scheitern.

* Annahmetest: ``offline_treiber.py`` startet die ECHTE App (Wegwerf-Datenordner, eigene Tk-Hauptschleife), sperrt im
  Prozess jede Verbindung außer zu localhost und spielt Kernfunktionen sowie netzabhängige Funktionen durch. Erlaubt
  sind nur Verbindungsversuche zu den erwarteten Diensten – DLive darf offline nichts anderes kontaktieren.
* Einzeltests der Meldungen, die vorher rohe Netzwerkfehler zeigten.
Keine echten Konten: das Mailkonto im Annahmetest ist erfunden (example.invalid), ein Token für beste.schule ebenso.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
TREIBER = Path(__file__).resolve().parent / "offline_treiber.py"
ERWARTETE_ZIELE = {"imap.example.invalid", "beste.schule", "www.youtube.com"}


def test_jarvis_ohne_ki_meldet_sich_verstaendlich():
    from src.infrastructure.ai.agentensteuerung import verstaendlicher_chatfehler
    roh = ("OllamaError: Ollama API request failed for /api/tags: HTTPConnectionPool(host='127.0.0.1', port=11434): "
           "Max retries exceeded with url: /api/tags")
    text = verstaendlicher_chatfehler(roh)
    assert "keine KI" in text and "HTTPConnectionPool" not in text and "Lege ein ToDo" in text
    assert verstaendlicher_chatfehler("Werkzeug fehlgeschlagen") == "Jarvis-Chat-Fehler: Werkzeug fehlgeschlagen"


def test_beste_schule_ohne_netz_meldet_sich_verstaendlich(monkeypatch):
    import requests

    from Dashboards.BesteSchule.api_client import BesteSchuleAPI, BesteSchuleAPIError
    api = BesteSchuleAPI("erfundener-token")

    def kein_netz(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("HTTPSConnectionPool(host='beste.schule', port=443): Max retries")
    monkeypatch.setattr(api._session, "get", kein_netz)
    with pytest.raises(BesteSchuleAPIError, match="Keine Verbindung zu beste.schule") as fehler:
        api.verbindung_testen()
    assert "HTTPSConnectionPool" not in str(fehler.value)


@pytest.mark.gui
@pytest.mark.langsam
def test_dlive_offline_und_ohne_ki(tmp_path):
    daten = tmp_path / "Daten"
    umgebung = {k: v for k, v in os.environ.items()
                if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER"} and not k.startswith("DLIVE_SMOKE")
                and k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}}
    umgebung.update({
        "DLIVE_BASE_DIR": str(daten), "DLIVE_DATA_DIR": str(daten), "DLIVE_MAIL_ADDRESS": "", "DLIVE_MAIL_PASSWORD": "",
        "OLLAMA_HOST": "http://127.0.0.1:9", "PYTHONIOENCODING": "utf-8",
    })
    ergebnis = subprocess.run([sys.executable, str(TREIBER)], cwd=str(PROJEKT), env=umgebung, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900, check=False)
    zeile = next((z for z in ergebnis.stdout.splitlines() if z.startswith("OFFLINE ")), None)
    assert zeile, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-4000:]}"
    befund = json.loads(zeile.removeprefix("OFFLINE "))
    assert befund["fehler"] is None, befund["fehler"]
    assert len(befund["pruefungen"]) == 20 and all(befund["pruefungen"].values()), (befund["pruefungen"],
                                                                                    befund["befunde"])
    ziele = {v["ziel"].rsplit(":", 1)[0] for v in befund["netzversuche"]}
    assert ziele <= ERWARTETE_ZIELE, befund["netzversuche"]                      # nichts Unerwartetes kontaktiert
    assert not befund["fehler_rueckruf"] and not befund["fehler_thread"], (befund["fehler_rueckruf"],
                                                                          befund["fehler_thread"])
    assert "keine KI" in befund["befunde"]["jarvis_ohne_ki"]
    assert befund["befunde"]["beste_schule"].endswith("Keine Verbindung zu beste.schule – bitte die "
                                                      "Internetverbindung prüfen.")
