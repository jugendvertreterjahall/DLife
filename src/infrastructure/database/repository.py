"""SQLite-Zugriff für die Nutzerdaten (ToDos, Notizen, ...).

Gegenüber dem ersten Stand geändert:

* Alle Zugriffe laufen über EIN Lock. Die Verbindung wird von Tk-Hauptthread
  und Jarvis-Worker-Thread geteilt (``check_same_thread=False``); ohne Lock
  konnten sich Schreibvorgänge überlagern.
* Fehler werden protokolliert statt nur per ``print`` ausgegeben. ``execute``
  liefert für Altaufrufer weiterhin ``None``; neue Aufrufer nutzen
  ``execute_strict`` und bekommen die Ausnahme.
* Schema-Versionen (``PRAGMA user_version``) mit nachvollziehbaren Migrationen.
* ``close``/``reset`` für Backup-Wiederherstellung und Nutzerwechsel – unter
  Windows lässt sich eine geöffnete Datenbankdatei sonst nicht ersetzen.
* Vor jeder Schemaänderung an einer Datenbank mit Inhalt entsteht eine GEPRÜFTE
  Kopie unter ``Backups/``. Schlägt die Prüfung fehl, wird nicht migriert.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

#: Spalten, die Migration 2 der Notiztabelle hinzufügt (Name → Definition).
_NOTIZ_SPALTEN_V2 = (
    ("tags", "tags TEXT NOT NULL DEFAULT ''"),                   # kommagetrennt, ohne '#'
    ("kategorie", "kategorie TEXT NOT NULL DEFAULT ''"),         # Art der Notiz (Idee, Projekt, …)
    ("archiviert", "archiviert INTEGER NOT NULL DEFAULT 0"),
    ("geloescht_am", "geloescht_am TEXT NOT NULL DEFAULT ''"),   # '' = nicht im Papierkorb
    ("geaendert", "geaendert TEXT NOT NULL DEFAULT ''"),         # ISO-Zeitstempel der letzten Änderung
)


def _migration_1(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_todos_status ON todos(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_ordner ON notes(ordner)")


def _migration_2(conn: sqlite3.Connection) -> None:
    """Notizen: Tags, Kategorie, Archiv, Papierkorb, Änderungszeit. Bestehende Zeilen bleiben unverändert."""
    vorhanden = {zeile[1] for zeile in conn.execute("PRAGMA table_info(notes)")}
    for name, definition in _NOTIZ_SPALTEN_V2:
        if name not in vorhanden:                       # frische Datenbanken haben die Spalten schon
            conn.execute(f"ALTER TABLE notes ADD COLUMN {definition}")
    conn.execute("UPDATE notes SET geaendert = COALESCE(created_at, '') WHERE geaendert = ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_geloescht ON notes(geloescht_am)")
    conn.execute("CREATE TABLE IF NOT EXISTS legacy_note_imports (source_path TEXT PRIMARY KEY)")


# Jede Migration hebt user_version um genau 1. Nur anhängen, nie ändern.
_MIGRATIONEN: tuple[Callable[[sqlite3.Connection], None], ...] = (_migration_1, _migration_2)
_INHALTSTABELLEN = ("todos", "notes", "hobbies", "learning_plans", "jarvis_chats")


class MigrationAbgebrochen(RuntimeError):
    """Die Sicherung vor einer Schemaänderung ließ sich nicht verifizieren – es wurde nichts verändert."""


class DatabaseManager:
    _instance = None
    _lock = threading.RLock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                instance = super().__new__(cls)
                instance._initialize_db()
                cls._instance = instance
            return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Schließt die Verbindung; der nächste Zugriff öffnet sie neu."""
        with cls._lock:
            if cls._instance is not None:
                cls._instance.close()
            cls._instance = None

    def _initialize_db(self) -> None:
        from config.settings import DATA_PFAD

        self.db_path = Path(DATA_PFAD) / "dlive_main.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.create_tables()
        self._migrieren()

    def close(self) -> None:
        with self._lock:
            conn = getattr(self, "conn", None)
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    log.exception("Datenbank konnte nicht sauber geschlossen werden")
                self.conn = None

    def create_tables(self) -> None:
        cursor = self.conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS todos (
                id TEXT PRIMARY KEY,
                titel TEXT NOT NULL,
                beschreibung TEXT,
                prioritaet TEXT,
                datum TEXT,
                uhrzeit TEXT,
                kategorie TEXT,
                angepinnt BOOLEAN DEFAULT 0,
                erinnerung TEXT,
                erinnerung_gezeigt BOOLEAN DEFAULT 0,
                status TEXT DEFAULT 'aktiv',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                titel TEXT NOT NULL,
                inhalt TEXT,
                ordner TEXT DEFAULT 'Allgemein',
                angepinnt BOOLEAN DEFAULT 0,
                favorit BOOLEAN DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                tags TEXT NOT NULL DEFAULT '',
                kategorie TEXT NOT NULL DEFAULT '',
                archiviert INTEGER NOT NULL DEFAULT 0,
                geloescht_am TEXT NOT NULL DEFAULT '',
                geaendert TEXT NOT NULL DEFAULT ''
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS hobbies (
                id TEXT PRIMARY KEY,
                hobbyname TEXT NOT NULL,
                definition TEXT,
                ziele TEXT,
                warum_begonnen TEXT,
                data_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS learning_plans (
                id TEXT PRIMARY KEY,
                lernplanname TEXT NOT NULL,
                aktuelles_fach TEXT,
                aktuelles_thema TEXT,
                fortschritt_prozent INTEGER DEFAULT 0,
                content_json TEXT,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS jarvis_chats (
                id TEXT PRIMARY KEY,
                titel TEXT NOT NULL,
                ordner TEXT DEFAULT 'Allgemein',
                modell TEXT,
                favorit BOOLEAN DEFAULT 0,
                angepinnt BOOLEAN DEFAULT 0,
                chat_history TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self.conn.commit()

    def _migrieren(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= len(_MIGRATIONEN):
            return
        if self._hat_inhalt():
            self._sicherung_vor_migration(version)
        for nummer in range(version, len(_MIGRATIONEN)):
            with self.conn:  # eine Transaktion je Migration: ganz oder gar nicht
                _MIGRATIONEN[nummer](self.conn)
                self.conn.execute(f"PRAGMA user_version = {nummer + 1}")
            log.info("Datenbankschema auf Version %s migriert", nummer + 1)

    def _zeilenzahlen(self, conn: sqlite3.Connection) -> dict[str, int]:
        vorhandene = {z[0] for z in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return {tabelle: conn.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]
                for tabelle in _INHALTSTABELLEN if tabelle in vorhandene}

    def _hat_inhalt(self) -> bool:
        return any(self._zeilenzahlen(self.conn).values())

    def _sicherung_vor_migration(self, version: int) -> Path:
        """Kopiert die Datenbank und prüft die Kopie, bevor das Schema angefasst wird."""
        ordner = self.db_path.parent / "Backups"
        ziel = ordner / f"Datenbank_vor_Schema_{len(_MIGRATIONEN)}_{datetime.now():%Y-%m-%d_%H-%M-%S}.db"
        try:
            ordner.mkdir(parents=True, exist_ok=True)
            kopie = sqlite3.connect(ziel)
            try:
                self.conn.backup(kopie)
                pruefung = kopie.execute("PRAGMA integrity_check").fetchone()[0]
                gleich = self._zeilenzahlen(kopie) == self._zeilenzahlen(self.conn)
            finally:
                kopie.close()
        except (OSError, sqlite3.Error) as exc:
            raise MigrationAbgebrochen(
                f"Vor der Aktualisierung der Datenbank (Schema {version} → {len(_MIGRATIONEN)}) konnte keine "
                f"Sicherung angelegt werden: {exc}. Es wurde nichts verändert."
            ) from exc
        if pruefung != "ok" or not gleich:
            raise MigrationAbgebrochen(
                "Die Sicherung der Datenbank ließ sich nicht verifizieren "
                f"(Integrität: {pruefung}, Zeilenzahlen gleich: {gleich}). Es wurde nichts verändert."
            )
        log.info("Geprüfte Datenbanksicherung vor Schemaänderung: %s", ziel.name)
        return ziel

    @property
    def schema_version(self) -> int:
        with self._lock:
            return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def execute_strict(self, query, params=()):
        """Führt eine Anweisung aus und reicht Fehler an den Aufrufer weiter."""
        with self._lock:
            if getattr(self, "conn", None) is None:
                raise sqlite3.ProgrammingError("Datenbankverbindung ist geschlossen")
            try:
                cursor = self.conn.cursor()
                cursor.execute(query, params)
                self.conn.commit()
                return cursor
            except sqlite3.Error:
                self.conn.rollback()
                raise

    def execute(self, query, params=()):
        """Kompatible Variante: protokolliert Fehler und gibt dann ``None`` zurück."""
        try:
            return self.execute_strict(query, params)
        except sqlite3.Error:
            log.exception("Datenbankfehler bei: %s", str(query).strip().split("\n")[0][:120])
            return None

    def fetch_all(self, query, params=()):
        with self._lock:
            cursor = self.execute(query, params)
            return cursor.fetchall() if cursor else []

    def fetch_one(self, query, params=()):
        with self._lock:
            cursor = self.execute(query, params)
            return cursor.fetchone() if cursor else None
