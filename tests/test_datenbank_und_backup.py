"""Datenbank- und Backup-Tests (arbeiten ausschließlich in tmp_path)."""
from __future__ import annotations

import sqlite3
import threading
import zipfile
from pathlib import Path

import pytest

from src.application.services import backup_service
from src.application.services.note_service import NoteService
from src.application.services.todo_service import ToDoDTO, ToDoService
from src.infrastructure.database.repository import DatabaseManager


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Frische Datenbank in tmp_path, danach Singleton wieder freigeben."""
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    manager = DatabaseManager()
    yield manager
    DatabaseManager.reset()


# --------------------------------------------------------------------------- Datenbank
def test_schema_wird_migriert_und_ist_idempotent(db, tmp_path):
    assert db.db_path == tmp_path / "dlive_main.db"
    assert db.schema_version >= 1
    indizes = {zeile["name"] for zeile in db.fetch_all("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_todos_status", "idx_notes_ordner"} <= indizes
    version = db.schema_version
    DatabaseManager.reset()
    assert DatabaseManager().schema_version == version  # zweiter Start ändert nichts


def test_altbestand_ohne_schemaversion_wird_ohne_datenverlust_migriert(tmp_path, monkeypatch):
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    alt = sqlite3.connect(tmp_path / "dlive_main.db")
    alt.execute("CREATE TABLE todos (id TEXT PRIMARY KEY, titel TEXT NOT NULL, beschreibung TEXT, prioritaet TEXT,"
                " datum TEXT, uhrzeit TEXT, kategorie TEXT, angepinnt BOOLEAN DEFAULT 0, erinnerung TEXT,"
                " erinnerung_gezeigt BOOLEAN DEFAULT 0, status TEXT DEFAULT 'aktiv',"
                " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    alt.execute("INSERT INTO todos (id, titel) VALUES ('1', 'Bestand')")
    alt.commit()
    alt.close()
    try:
        manager = DatabaseManager()
        assert manager.fetch_one("SELECT titel FROM todos WHERE id='1'")["titel"] == "Bestand"
        assert manager.schema_version >= 1
    finally:
        DatabaseManager.reset()


def test_fehler_werden_protokolliert_strict_wirft(db, caplog):
    assert db.execute("SELECT * FROM gibt_es_nicht") is None
    assert "Datenbankfehler" in caplog.text
    with pytest.raises(sqlite3.Error):
        db.execute_strict("SELECT * FROM gibt_es_nicht")


def test_spaltennamen_koennen_kein_sql_einschleusen(db):
    service = ToDoService()
    todo_id = service.add_todo(ToDoDTO(titel="Sicher"))
    with pytest.raises(ValueError):
        service.update_todo(todo_id, **{"status = 'erledigt' WHERE 1=1 --": "x"})
    assert [todo.status for todo in service.get_all_todos("aktiv")] == ["aktiv"]
    service.update_todo(todo_id, status="erledigt")
    assert [todo.titel for todo in service.get_all_todos("erledigt")] == ["Sicher"]

    with pytest.raises(ValueError):
        NoteService().update_note("x", **{"titel = 'x' --": 1})


def test_parallele_schreibzugriffe_gehen_nicht_verloren(db):
    service = ToDoService()
    fehler: list[Exception] = []

    def schreiben(nummer: int) -> None:
        try:
            for index in range(25):
                service.add_todo(ToDoDTO(titel=f"t{nummer}-{index}"))
        except Exception as exc:  # pragma: no cover - soll nicht passieren
            fehler.append(exc)

    threads = [threading.Thread(target=schreiben, args=(nummer,)) for nummer in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert fehler == []
    assert len(service.get_all_todos("aktiv")) == 200


def test_reset_gibt_die_datei_frei(db, tmp_path):
    pfad = db.db_path
    DatabaseManager.reset()
    pfad.unlink()  # unter Windows nur möglich, wenn die Verbindung wirklich zu ist
    assert not pfad.exists()


# --------------------------------------------------------------------------- Backup
def _datenordner(tmp_path: Path) -> tuple[Path, Path]:
    daten = tmp_path / "Daten"
    (daten / "ToDo_Ordner").mkdir(parents=True)
    (daten / "ToDo_Ordner" / "a.json").write_text("alt", encoding="utf-8")
    (daten / "einstellungen.json").write_text("{}", encoding="utf-8")
    return daten, daten / "Backups"


def test_backup_und_wiederherstellung_rundlauf(tmp_path):
    daten, backups = _datenordner(tmp_path)
    archiv = backup_service.backup_erstellen(daten, backups)
    assert backup_service.backup_pruefen(archiv) == 2

    (daten / "ToDo_Ordner" / "a.json").write_text("neu", encoding="utf-8")
    (daten / "spaeter.txt").write_text("x", encoding="utf-8")

    sicherung = backup_service.backup_wiederherstellen(archiv, daten, backups)
    assert (daten / "ToDo_Ordner" / "a.json").read_text(encoding="utf-8") == "alt"
    assert not (daten / "spaeter.txt").exists()
    with zipfile.ZipFile(sicherung) as zf:  # Sicherheitskopie enthält den Stand davor
        assert zf.read("ToDo_Ordner/a.json") == b"neu"
    assert not (daten / ".wiederherstellung_tmp").exists()


def test_defektes_archiv_veraendert_nichts(tmp_path):
    daten, backups = _datenordner(tmp_path)
    kaputt = tmp_path / "kaputt.zip"
    kaputt.write_bytes(b"das ist kein zip")
    with pytest.raises(backup_service.BackupFehler):
        backup_service.backup_wiederherstellen(kaputt, daten, backups)
    assert (daten / "ToDo_Ordner" / "a.json").read_text(encoding="utf-8") == "alt"
    assert not backups.exists() or list(backups.iterdir()) == []


@pytest.mark.parametrize("name", ["../ausbruch.txt", "/absolut.txt", "C:/windows/x.txt", "System/dlive_system.db"])
def test_archive_mit_gefaehrlichen_pfaden_werden_abgelehnt(tmp_path, name):
    daten, backups = _datenordner(tmp_path)
    boese = tmp_path / "boese.zip"
    with zipfile.ZipFile(boese, "w") as zf:
        zf.writestr(name, "x")
    with pytest.raises(backup_service.BackupFehler):
        backup_service.backup_wiederherstellen(boese, daten, backups)
    assert (daten / "ToDo_Ordner" / "a.json").read_text(encoding="utf-8") == "alt"
    assert not (tmp_path / "ausbruch.txt").exists()


def test_primaernutzer_backup_enthaelt_keine_konten_und_keine_fremden_daten(tmp_path, monkeypatch):
    daten, backups = _datenordner(tmp_path)
    monkeypatch.setenv("DLIVE_BASE_DIR", str(daten))  # Nutzerordner == Datenstamm
    (daten / "System").mkdir()
    (daten / "System" / "dlive_system.db").write_text("konten", encoding="utf-8")
    (daten / "Benutzer" / "u2").mkdir(parents=True)
    (daten / "Benutzer" / "u2" / "privat.txt").write_text("fremd", encoding="utf-8")

    archiv = backup_service.backup_erstellen(daten, backups)
    with zipfile.ZipFile(archiv) as zf:
        namen = zf.namelist()
    assert not any(name.startswith(("System/", "Benutzer/", "Backups/")) for name in namen)

    assert backup_service.daten_loeschen(daten, backups) == []
    assert (daten / "System" / "dlive_system.db").exists()
    assert (daten / "Benutzer" / "u2" / "privat.txt").exists()
    assert archiv.exists()
    assert not (daten / "ToDo_Ordner").exists()


def test_vorher_callback_wird_vor_dem_loeschen_aufgerufen(tmp_path):
    daten, backups = _datenordner(tmp_path)
    reihenfolge: list[str] = []

    def vorher():
        reihenfolge.append("vorher" if (daten / "einstellungen.json").exists() else "zu spaet")

    backup_service.daten_loeschen(daten, backups, vorher=vorher)
    assert reihenfolge == ["vorher"]
