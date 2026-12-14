"""Klassische Notizen: Schema-Migration mit geprüfter Sicherung, Service, Papierkorb, Altbestand."""
from __future__ import annotations

import json
import sqlite3
import time

import pytest

from src.application.services import note_service as ns
from src.application.services.note_service import NoteDTO, NoteService
from src.infrastructure.database import repository
from src.infrastructure.database.repository import DatabaseManager, MigrationAbgebrochen

ALTES_SCHEMA = """
    CREATE TABLE notes (id TEXT PRIMARY KEY, titel TEXT NOT NULL, inhalt TEXT, ordner TEXT DEFAULT 'Allgemein',
                        angepinnt BOOLEAN DEFAULT 0, favorit BOOLEAN DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE todos (id TEXT PRIMARY KEY, titel TEXT NOT NULL, beschreibung TEXT, prioritaet TEXT, datum TEXT, uhrzeit TEXT,
                        kategorie TEXT, angepinnt BOOLEAN DEFAULT 0, erinnerung TEXT, erinnerung_gezeigt BOOLEAN DEFAULT 0,
                        status TEXT DEFAULT 'aktiv', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
"""


@pytest.fixture
def datenordner(tmp_path, monkeypatch):
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


@pytest.fixture
def notizen(datenordner):
    return NoteService()


def _altbestand(datenordner, version=1):
    alt = sqlite3.connect(datenordner / "dlive_main.db")
    alt.executescript(ALTES_SCHEMA)
    alt.execute("INSERT INTO notes (id, titel, inhalt, ordner, favorit, created_at) VALUES "
                "('n1', 'Alte Notiz', 'Inhalt bleibt', 'Schule', 1, '2026-10-01 08:00:00')")
    alt.execute("INSERT INTO todos (id, titel) VALUES ('t1', 'Bestand')")
    alt.execute(f"PRAGMA user_version = {version}")
    alt.commit()
    alt.close()


# --------------------------------------------------------------------------- Migration
def test_frische_datenbank_hat_aktuelles_schema_ohne_sicherung(datenordner):
    db = DatabaseManager()
    assert db.schema_version == len(repository._MIGRATIONEN) == 2
    spalten = {zeile["name"] for zeile in db.fetch_all("PRAGMA table_info(notes)")}
    assert {"tags", "kategorie", "archiviert", "geloescht_am", "geaendert"} <= spalten
    assert not (datenordner / "Backups").exists()              # nichts zu sichern


def test_altbestand_wird_mit_gepruefter_sicherung_migriert(datenordner):
    _altbestand(datenordner)
    db = DatabaseManager()

    assert db.schema_version == 2
    zeile = db.fetch_one("SELECT * FROM notes WHERE id = 'n1'")
    assert (zeile["titel"], zeile["inhalt"], zeile["ordner"], zeile["favorit"]) == ("Alte Notiz", "Inhalt bleibt", "Schule", 1)
    assert (zeile["tags"], zeile["kategorie"], zeile["archiviert"], zeile["geloescht_am"]) == ("", "", 0, "")
    assert zeile["geaendert"] == "2026-10-01 08:00:00"         # aus dem Anlagedatum übernommen
    assert db.fetch_one("SELECT titel FROM todos WHERE id = 't1'")["titel"] == "Bestand"

    sicherungen = list((datenordner / "Backups").glob("Datenbank_vor_Schema_2_*.db"))
    assert len(sicherungen) == 1
    kopie = sqlite3.connect(sicherungen[0])
    assert kopie.execute("SELECT titel FROM notes").fetchall() == [("Alte Notiz",)]
    assert kopie.execute("PRAGMA user_version").fetchone()[0] == 1      # Stand VOR der Änderung
    assert "tags" not in {z[1] for z in kopie.execute("PRAGMA table_info(notes)")}
    kopie.close()

    DatabaseManager.reset()
    DatabaseManager()                                          # zweiter Start: nichts mehr zu tun
    assert len(list((datenordner / "Backups").glob("*.db"))) == 1


def test_ohne_verifizierte_sicherung_wird_nicht_migriert(datenordner):
    _altbestand(datenordner)
    (datenordner / "Backups").write_text("blockiert den Ordner", encoding="utf-8")   # Sicherung kann nicht entstehen
    with pytest.raises(MigrationAbgebrochen) as fehler:
        DatabaseManager()
    assert "nichts verändert" in str(fehler.value)
    DatabaseManager.reset()

    unveraendert = sqlite3.connect(datenordner / "dlive_main.db")
    assert unveraendert.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "tags" not in {z[1] for z in unveraendert.execute("PRAGMA table_info(notes)")}
    assert unveraendert.execute("SELECT inhalt FROM notes").fetchone()[0] == "Inhalt bleibt"
    unveraendert.close()


def test_abweichende_kopie_bricht_die_migration_ab(datenordner, monkeypatch):
    _altbestand(datenordner)
    echte = DatabaseManager._zeilenzahlen
    aufrufe = []

    def verfaelscht(self, conn):
        aufrufe.append(1)
        zahlen = echte(self, conn)
        return {**zahlen, "notes": 99} if len(aufrufe) == 2 else zahlen   # 2. Aufruf = Zählung der Kopie

    monkeypatch.setattr(DatabaseManager, "_zeilenzahlen", verfaelscht)
    with pytest.raises(MigrationAbgebrochen):
        DatabaseManager()
    DatabaseManager.reset()
    pruefung = sqlite3.connect(datenordner / "dlive_main.db")
    assert pruefung.execute("PRAGMA user_version").fetchone()[0] == 1
    pruefung.close()


# --------------------------------------------------------------------------- Hilfsfunktionen
@pytest.mark.parametrize("roh, erwartet", [
    ("#Schule, mathe  Mathe", "schule, mathe"), (["A", "#b", "a"], "a, b"), ("projekt/dlive;ki", "projekt/dlive, ki"),
    ("2026 #123 ok", "ok"), ("  ", ""), (None, ""), ("über-größe ÄÖ", "über-größe, äö"), ("a,b;c d", "a, b, c, d"),
    ("<script>", "script"), ("-/-", ""),
])
def test_tags_werden_normalisiert(roh, erwartet):
    assert ns.tags_normalisieren(roh) == erwartet


@pytest.mark.parametrize("roh, erwartet", [
    ("Schule/Mathe", "Schule/Mathe"), (" Schule \\ Mathe / ", "Schule/Mathe"), ("", "Allgemein"), (None, "Allgemein"),
    ("../../etc", "etc"), ("./a//b", "a/b"), ("//", "Allgemein"),
])
def test_ordnerpfade_werden_normalisiert(roh, erwartet):
    assert ns.ordner_normalisieren(roh) == erwartet


# --------------------------------------------------------------------------- Service
def test_notiz_mit_tags_kategorie_und_aenderungszeit(notizen):
    note_id = notizen.add_note(NoteDTO(titel="Idee", inhalt="Text", ordner="Projekte/DLive", tags="#KI, Ideen ki", kategorie="Idee"))
    notiz = notizen.get_note(note_id)
    assert (notiz.titel, notiz.ordner, notiz.tags, notiz.kategorie) == ("Idee", "Projekte/DLive", "ki, ideen", "Idee")
    assert notiz.tag_liste == ["ki", "ideen"] and notiz.geaendert and not notiz.im_papierkorb and not notiz.archiviert
    erste_zeit = notiz.geaendert

    time.sleep(1.1)
    notizen.update_note(note_id, inhalt="Neuer Text", tags=["Neu", "#neu", "KI"], angepinnt=True, favorit=True)
    notiz = notizen.get_note(note_id)
    assert (notiz.inhalt, notiz.tags, notiz.angepinnt, notiz.favorit) == ("Neuer Text", "neu, ki", True, True)
    assert notiz.geaendert > erste_zeit                        # Änderungszeit läuft mit

    with pytest.raises(ValueError):
        notizen.update_note(note_id, geaendert="1999-01-01")   # nicht von außen setzbar
    with pytest.raises(ValueError):
        notizen.update_note(note_id, **{"titel = 'x' --": 1})
    assert notizen.get_note("gibt-es-nicht") is None


def test_papierkorb_archiv_und_suche(notizen):
    a = notizen.add_note(NoteDTO(titel="Einkauf", inhalt="Milch und Brot", ordner="Privat", tags="haushalt"))
    b = notizen.add_note(NoteDTO(titel="Mathe", inhalt="Integrale üben", ordner="Schule"))
    c = notizen.add_note(NoteDTO(titel="Alt", inhalt="erledigt", ordner="Schule", archiviert=True))

    notizen.in_papierkorb(a)
    assert {n.id for n in notizen.get_all_notes()} == {b, c}                     # Papierkorb ist ausgeblendet
    assert {n.id for n in notizen.get_all_notes(archiv=False)} == {b}
    assert [n.id for n in notizen.get_all_notes(papierkorb=True)] == [a]
    assert notizen.get_note(a).im_papierkorb
    assert notizen.search_notes("Milch") == []                                   # Gelöschtes wird nicht gefunden
    assert [n.id for n in notizen.search_notes("integrale")] == [b]
    assert notizen.ordner() == ["Allgemein", "Schule"]                           # Ordner nur aus sichtbaren Notizen
    assert [n.id for n in notizen.get_all_notes(folder="Schule", archiv=False)] == [b]

    notizen.wiederherstellen(a)
    assert [n.id for n in notizen.search_notes("haushalt")] == [a]               # Tags sind durchsuchbar
    assert "Privat" in notizen.ordner()

    notizen.in_papierkorb(a)
    notizen.in_papierkorb(b)
    assert notizen.papierkorb_leeren() == 2
    assert [n.id for n in notizen.get_all_notes()] == [c] and notizen.get_all_notes(papierkorb=True) == []
    notizen.delete_note(c)                                                       # alte Methode: endgültig
    assert notizen.get_all_notes() == []


def test_jarvis_findet_keine_geloeschten_notizen(notizen):
    from src.infrastructure.ai.dlive_tools import DLiveInternalTools

    werkzeuge = object.__new__(DLiveInternalTools)
    werkzeuge.note_service = notizen
    ergebnis = werkzeuge.execute_result("create_note", {"titel": "Geheimplan", "inhalt": "streng vertraulich"})
    assert ergebnis["success"] is True
    note_id = notizen.search_notes("Geheimplan")[0].id
    assert "Geheimplan" in werkzeuge.tool_search_notes("Geheim")

    notizen.in_papierkorb(note_id)
    assert werkzeuge.tool_search_notes("Geheim") == "No matching notes found."
    assert werkzeuge.execute_result("read_note", {"note_id": note_id})["success"] is False


# --------------------------------------------------------------------------- früherer Datei-Papierkorb
def test_alter_datei_papierkorb_wird_einmalig_uebernommen(notizen, tmp_path):
    papierkorb = tmp_path / "Notizen_Papierkorb"
    papierkorb.mkdir()
    (papierkorb / "idee.text").write_text(json.dumps(
        {"titel": "Alte Idee", "inhalt": "war gelöscht", "ordner": "Projekte", "favorit": True}), encoding="utf-8")
    (papierkorb / "ohne_titel.text").write_text(json.dumps({"inhalt": "nur Inhalt"}), encoding="utf-8")
    (papierkorb / "kaputt.text").write_text("{kein json", encoding="utf-8")
    (papierkorb / "liste.text").write_text("[1, 2]", encoding="utf-8")

    assert notizen.import_legacy_papierkorb(papierkorb) == 2
    geloescht = {n.titel: n for n in notizen.get_all_notes(papierkorb=True)}
    assert set(geloescht) == {"Alte Idee", "ohne_titel"}
    assert (geloescht["Alte Idee"].inhalt, geloescht["Alte Idee"].ordner, geloescht["Alte Idee"].favorit) == ("war gelöscht", "Projekte", True)
    assert notizen.get_all_notes() == []                                         # erscheinen nur im Papierkorb
    assert len(list(papierkorb.iterdir())) == 4                                  # Quelldateien bleiben liegen

    assert notizen.import_legacy_papierkorb(papierkorb) == 0                     # kein zweites Mal
    notizen.wiederherstellen(geloescht["Alte Idee"].id)
    assert [n.titel for n in notizen.get_all_notes()] == ["Alte Idee"]
    assert notizen.import_legacy_papierkorb(papierkorb) == 0                     # auch nach Wiederherstellen nicht

    (papierkorb / "kaputt.text").write_text(json.dumps({"titel": "Repariert"}), encoding="utf-8")
    assert notizen.import_legacy_papierkorb(papierkorb) == 1                     # vorher unlesbar → jetzt übernommen
    assert notizen.import_legacy_papierkorb(tmp_path / "gibt-es-nicht") == 0
