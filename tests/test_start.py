"""Start- und Deploymenttests: bauen die KOMPLETTE Oberfläche in eigenen Prozessen auf.

Fangen die Fehlerklasse ab, die statische Prüfungen nicht sehen: ein Tippfehler
irgendwo in den ~4000 Zeilen GUI-Aufbau lässt die App nicht starten. Jeder Lauf
arbeitet in einem Wegwerf-Datenordner (= Zustand einer frischen Installation).
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
HAUPTSKRIPT = PROJEKT / "DLive bis zum Ende.py"
STARTER = PROJEKT / "launcher.py"
PW = "Sommer-Regen-42-Blau"


# Ohne grafische Sitzung überspringt conftest.py alle mit "gui" markierten Tests.
pytestmark = [pytest.mark.gui, pytest.mark.langsam]


def _umgebung(daten: Path, **extra: str) -> dict[str, str]:
    umgebung = {k: v for k, v in os.environ.items() if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER"}}
    umgebung.update({
        "DLIVE_SMOKE_TEST": "1",
        "DLIVE_BASE_DIR": str(daten),
        "DLIVE_DATA_DIR": str(daten),
        "DLIVE_MAIL_ADDRESS": "",             # kein IMAP-Zugriff im Test
        "DLIVE_MAIL_PASSWORD": "",
        "OLLAMA_HOST": "http://127.0.0.1:9",  # garantiert nicht erreichbar
        "PYTHONIOENCODING": "utf-8",
    })
    umgebung.update(extra)
    return umgebung


def _starte(skript: Path, umgebung: dict[str, str], *argumente: str) -> subprocess.CompletedProcess:
    ergebnis = subprocess.run(
        [sys.executable, str(skript), *argumente], cwd=str(PROJEKT), env=umgebung, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=240,
    )
    assert "Traceback" not in ergebnis.stderr, ergebnis.stderr[-4000:]
    return ergebnis


def _geoeffnete_seiten(daten: Path, benutzer_id: str) -> set[str]:
    with sqlite3.connect(daten / "System" / "dlive_system.db") as db:
        return {zeile[0] for zeile in db.execute("SELECT modul FROM nutzung WHERE benutzer_id = ?", (benutzer_id,))}


def test_anwendung_startet_auf_frischer_installation(tmp_path):
    """Einzelnutzerbetrieb: startet ohne Anmeldung und öffnet nacheinander JEDE Seite der Seitenleiste."""
    daten = tmp_path / "Daten"
    ergebnis = _starte(HAUPTSKRIPT, _umgebung(daten, DLIVE_SMOKE_SEITE="alle"))
    assert ergebnis.returncode == 0, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-4000:]}"
    assert (daten / "dlive_main.db").exists()
    assert (daten / "System" / "logs" / "dlive.log").exists()
    assert not (daten / "Benutzer").exists()                       # ohne Konten gibt es keine Nutzerordner
    seiten = _geoeffnete_seiten(daten, "lokal")
    # E41: ohne Konten heißt die Verwaltungsseite „System & Diagnose“ (keine Administrator-Registrierung mehr)
    assert {"Start", "Todo", "Notizen", "Kalender", "Jarvis", "Kommunikation", "Einstellungen",
            "System & Diagnose"} <= seiten
    assert "Administration" not in seiten
    protokoll = (daten / "System" / "logs" / "dlive.log").read_text(encoding="utf-8")
    assert "Einzelnutzerbetrieb" in protokoll and " ERROR " not in protokoll


def test_notizen_klickpfad_speichert_und_laedt_alle_felder(tmp_path):
    """Notizen v2 über die echten Felder und Handler des Hauptskripts (Smoke-Klickpfad ohne Dialoge).
    Vorher gingen „angepinnt“/„favorit“ beim Speichern verloren; Tags und Kategorie gab es in der Oberfläche nicht."""
    daten = tmp_path / "Daten"
    ergebnis = _starte(HAUPTSKRIPT, _umgebung(daten, DLIVE_SMOKE_SEITE="Notizen", DLIVE_SMOKE_NOTIZEN="1"))
    assert ergebnis.returncode == 0, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-4000:]}"
    zeile = next((z for z in ergebnis.stdout.splitlines() if z.startswith("SMOKE_NOTIZEN ")), None)
    assert zeile, ergebnis.stdout[-2000:]
    befund = json.loads(zeile.removeprefix("SMOKE_NOTIZEN "))
    assert befund["db"] == {"titel": "Smoke-Notiz", "tags": "schule, geschichte", "kategorie": "Lernen",
                            "angepinnt": True, "favorit": True, "archiviert": False}
    assert befund["nach_neu"] == ["", "Keine Kategorie"]                  # „+ neue Notiz“ leert auch Tags/Kategorie
    assert befund["geladen"] == {"titel": "Smoke-Notiz", "tags": "schule, geschichte", "kategorie": "Lernen",
                                 "knopf_anpinnen": "Nicht mehr anpinnen", "knopf_favorit": "Kein Favorit mehr"}
    assert len(befund["liste"]) == 1


@pytest.fixture
def konten(tmp_path, monkeypatch):
    """Installation mit drei Konten (Admin, Standard, eingeschränkt)."""
    from src.application.services.benutzer import BenutzerVerwaltung

    daten = tmp_path / "Daten"
    monkeypatch.setenv("DLIVE_BASE_DIR", str(daten))
    monkeypatch.setenv("DLIVE_DATA_DIR", str(daten))
    verwaltung = BenutzerVerwaltung()
    admin = verwaltung.ersteinrichtung("Erika", PW)
    lena = verwaltung.konto_anlegen(admin, "Lena", PW, "standard")
    tim = verwaltung.konto_anlegen(admin, "Tim", PW, "eingeschraenkt")
    yield daten, verwaltung, {"admin": admin, "lena": lena, "tim": tim}
    verwaltung.close()


def test_mit_konten_startet_die_anwendung_nicht_ohne_anmeldung(konten):
    """Direktstart ohne Token: Die Anwendung beendet sich und öffnet stattdessen die Anmeldung."""
    daten, _, _ = konten
    ergebnis = _starte(HAUPTSKRIPT, _umgebung(daten))
    assert ergebnis.returncode == 0
    assert not (daten / "dlive_main.db").exists()                  # keine Daten geladen, kein Fenster aufgebaut
    assert "DLive wurde gestartet" in ergebnis.stdout

    gefaelscht = _starte(HAUPTSKRIPT, _umgebung(daten, DLIVE_SESSION_TOKEN="erfundenes-token"))
    assert gefaelscht.returncode == 0 and not (daten / "dlive_main.db").exists()


def test_eingeschraenktes_konto_bekommt_eigenen_datenordner_und_weniger_bereiche(konten):
    daten, verwaltung, nutzer = konten
    tim = nutzer["tim"]
    (daten / "ToDo_Ordner").mkdir()
    (daten / "ToDo_Ordner" / "admin.json").write_text("gehört dem ersten Konto", encoding="utf-8")
    token = verwaltung.sitzung_ausstellen(tim)

    # Der untergeschobene Datenordner des Admins wird vom Token überstimmt.
    ergebnis = _starte(HAUPTSKRIPT, _umgebung(daten, DLIVE_SMOKE_SEITE="alle", DLIVE_SESSION_TOKEN=token))
    assert ergebnis.returncode == 0, ergebnis.stderr[-3000:]

    eigener = daten / "Benutzer" / tim.id
    assert (eigener / "dlive_main.db").exists()                    # eigener Datenbestand im eigenen Ordner
    assert not (daten / "dlive_main.db").exists()                  # der Datenbestand des ersten Kontos blieb unberührt
    assert (daten / "ToDo_Ordner" / "admin.json").read_text(encoding="utf-8") == "gehört dem ersten Konto"
    seiten = _geoeffnete_seiten(daten, tim.id)
    assert {"Todo", "Notizen", "Jarvis", "Einstellungen"} <= seiten
    assert not {"Kommunikation", "Administration"} & seiten        # für diese Rolle nicht freigegeben
    assert _geoeffnete_seiten(daten, nutzer["admin"].id) == set()
    assert verwaltung.sitzung_einloesen(token) is None             # Token wurde beim Start verbraucht


def test_administrator_sieht_administration_und_kommunikation(konten):
    daten, verwaltung, nutzer = konten
    token = verwaltung.sitzung_ausstellen(nutzer["admin"])
    ergebnis = _starte(HAUPTSKRIPT, _umgebung(daten, DLIVE_SMOKE_SEITE="alle", DLIVE_SESSION_TOKEN=token))
    assert ergebnis.returncode == 0, ergebnis.stderr[-3000:]
    assert (daten / "dlive_main.db").exists()                      # erstes Konto = ursprünglicher Datenbestand
    assert {"Administration", "Kommunikation"} <= _geoeffnete_seiten(daten, nutzer["admin"].id)
    assert (daten / "System" / "aktive_sitzung.json").exists()     # Markierung für die Desktop-Widgets
    protokoll = (daten / "System" / "logs" / "dlive.log").read_text(encoding="utf-8")
    assert "Mehrbenutzerbetrieb" in protokoll and PW not in protokoll and token not in protokoll


def test_starter_prueft_das_system_und_zeigt_die_anmeldung(konten):
    daten, _, _ = konten
    bericht = _starte(STARTER, _umgebung(daten), "--pruefen")
    assert bericht.returncode == 0 and "startbereit" in bericht.stdout
    assert "[ok]" in bericht.stdout and "Python" in bericht.stdout

    # Anmeldefenster wird aufgebaut und im Testmodus ohne Anmeldung geschlossen: kein Token, kein App-Start.
    anmeldung = _starte(STARTER, _umgebung(daten))
    assert anmeldung.returncode == 0
    assert not (daten / "dlive_main.db").exists()
    with sqlite3.connect(daten / "System" / "dlive_system.db") as db:
        assert db.execute("SELECT COUNT(*) FROM sitzungen").fetchone()[0] == 0
