"""Klassische Notizen (SQLite-Tabelle ``notes``).

Die Tabelle bleibt die einzige Quelle der Wahrheit für klassische Notizen. Neu
sind Tags, Kategorie, Archiv, ein echter Papierkorb (statt endgültigem Löschen)
und eine Änderungszeit. Die bisherigen Methoden behalten Namen und Signatur –
Jarvis-Werkzeuge und die Mail-Befehle funktionieren unverändert weiter.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from src.application.services.suche import Treffer, wortweise_suchen
from src.infrastructure.database.repository import DatabaseManager

#: Vorgeschlagene Kategorien (= Art des Eintrags; bestimmt Farbe/Symbol im Wissensgraphen).
#: Eigene Kategorien sind möglich – die Spalte ist frei.
KATEGORIEN = ("Notiz", "Idee", "Projekt", "Lernen", "Referenz", "Tagebuch", "Person")
STANDARD_ORDNER = "Allgemein"
EINGANG_ORDNER = "Eingang"          # Ziel der Schnellerfassung
_TAG_TRENNER = re.compile(r"[,;\s]+")
_TAG_ZEICHEN = re.compile(r"[^\w\-/]", re.UNICODE)


def jetzt_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def tags_normalisieren(roh: str | list[str] | tuple[str, ...] | None) -> str:
    """``"#Schule, mathe  Mathe"`` → ``"schule, mathe"`` (klein, ohne '#', ohne Duplikate, Reihenfolge bleibt)."""
    teile = roh if isinstance(roh, (list, tuple)) else _TAG_TRENNER.split(roh or "")
    sauber: list[str] = []
    for teil in teile:
        # lower() statt casefold(): „größe“ soll nicht zu „grösse“ umgeschrieben werden.
        tag = _TAG_ZEICHEN.sub("", str(teil).strip().lstrip("#")).strip("/-").lower()
        if tag and not tag.isdigit() and tag not in sauber:
            sauber.append(tag)
    return ", ".join(sauber)


def ordner_normalisieren(roh: str | None) -> str:
    """Ordnerpfade verwenden '/' als Trenner (``Schule/Mathe``); leere Teile entfallen."""
    teile = [teil.strip() for teil in re.split(r"[\\/]+", roh or "") if teil.strip() and teil.strip() not in {".", ".."}]
    return "/".join(teile) or STANDARD_ORDNER


@dataclass
class NoteDTO:
    """Data Transfer Object for Notes to decouple GUI from Database."""
    id: Optional[str] = None
    titel: str = ""
    inhalt: str = ""
    ordner: str = STANDARD_ORDNER
    angepinnt: bool = False
    favorit: bool = False
    created_at: Optional[str] = None
    tags: str = ""
    kategorie: str = ""
    archiviert: bool = False
    geaendert: Optional[str] = None
    geloescht_am: str = ""

    @property
    def tag_liste(self) -> list[str]:
        return [tag for tag in (teil.strip() for teil in self.tags.split(",")) if tag]

    @property
    def im_papierkorb(self) -> bool:
        return bool(self.geloescht_am)


def _dto(row) -> NoteDTO:
    spalten = set(row.keys())

    def wert(name, standard):
        return row[name] if name in spalten and row[name] is not None else standard

    return NoteDTO(
        id=row["id"], titel=row["titel"] or "", inhalt=row["inhalt"] or "",
        ordner=wert("ordner", STANDARD_ORDNER) or STANDARD_ORDNER,
        angepinnt=bool(row["angepinnt"]), favorit=bool(row["favorit"]),
        created_at=wert("created_at", None),
        tags=wert("tags", ""), kategorie=wert("kategorie", ""),
        archiviert=bool(wert("archiviert", 0)),
        geaendert=wert("geaendert", "") or wert("created_at", None),
        geloescht_am=wert("geloescht_am", ""),
    )


class NoteService:
    _AENDERBARE_SPALTEN = frozenset({"titel", "inhalt", "ordner", "angepinnt", "favorit", "tags", "kategorie", "archiviert"})

    def __init__(self):
        self.db = DatabaseManager()

    # ------------------------------------------------------------------ Lesen
    def get_all_notes(self, folder: Optional[str] = None, *, papierkorb: bool = False, archiv: bool = True) -> List[NoteDTO]:
        """Notizen, optional eines Ordners. Standard: alles außer dem Papierkorb.

        ``papierkorb=True`` liefert NUR gelöschte Notizen; ``archiv=False`` blendet Archiviertes aus.
        """
        bedingungen = ["COALESCE(geloescht_am, '') != ''" if papierkorb else "COALESCE(geloescht_am, '') = ''"]
        params: list = []
        if folder:
            bedingungen.append("ordner = ?")
            params.append(folder)
        if not archiv:
            bedingungen.append("COALESCE(archiviert, 0) = 0")
        rows = self.db.fetch_all(f"SELECT * FROM notes WHERE {' AND '.join(bedingungen)}", params)
        return [_dto(row) for row in rows]

    def get_note(self, note_id: str) -> Optional[NoteDTO]:
        row = self.db.fetch_one("SELECT * FROM notes WHERE id = ?", (note_id,))
        return _dto(row) if row else None

    def notizen_suchen(self, begriff: str) -> tuple[list[Treffer[NoteDTO]], bool]:
        """Wortweise Suche in Titel, Inhalt und Tags (ohne Papierkorb, mit Archiv); bei gleicher Güte die zuletzt
        geänderte zuerst. Rückgabe ``(treffer, teilweise)`` – Regeln in ``suche.wortweise_suchen`` (E20 P1)."""
        notizen = sorted(self.get_all_notes(), key=lambda n: n.geaendert or "", reverse=True)
        return wortweise_suchen(notizen, begriff, titel=lambda n: n.titel, text=lambda n: f"{n.inhalt}\n{n.tags}")

    def search_notes(self, term: str) -> List[NoteDTO]:
        """Notizen, die alle Suchwörter enthalten (Titel, Inhalt oder Tags; ohne Papierkorb).

        Seit E20 wortweise statt als Teilstring des ganzen Begriffs (``notizen_suchen``); nur teilweise passende
        Notizen gehören nicht dazu."""
        treffer, teilweise = self.notizen_suchen(term)
        return [] if teilweise else [t.objekt for t in treffer]

    def ordner(self) -> list[str]:
        """Alle verwendeten Ordner (ohne Papierkorb), alphabetisch; 'Allgemein' ist immer dabei."""
        rows = self.db.fetch_all("SELECT DISTINCT ordner FROM notes WHERE COALESCE(geloescht_am, '') = ''")
        namen = {row["ordner"] or STANDARD_ORDNER for row in rows} | {STANDARD_ORDNER}
        return sorted(namen, key=str.casefold)

    # ------------------------------------------------------------------ Schreiben
    def add_note(self, note: NoteDTO) -> str:
        """Adds a new note to the database."""
        note_id = note.id or str(uuid.uuid4())[:8]
        self.db.execute(
            '''INSERT INTO notes (id, titel, inhalt, ordner, angepinnt, favorit, tags, kategorie, archiviert, geaendert)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (note_id, note.titel, note.inhalt, note.ordner, note.angepinnt, note.favorit,
             tags_normalisieren(note.tags), note.kategorie, int(note.archiviert), jetzt_iso()),
        )
        return note_id

    def update_note(self, note_id: str, **kwargs):
        """Updates specific fields of a note."""
        if not kwargs:
            return
        unbekannt = set(kwargs) - self._AENDERBARE_SPALTEN
        if unbekannt:
            raise ValueError(f"Unbekannte Notiz-Felder: {', '.join(sorted(unbekannt))}")
        if "tags" in kwargs:
            kwargs["tags"] = tags_normalisieren(kwargs["tags"])
        kwargs["geaendert"] = jetzt_iso()          # eigene Spalte, nicht von außen setzbar

        set_clause = ", ".join([f"{k} = ?" for k in kwargs.keys()])
        params = list(kwargs.values()) + [note_id]

        query = f"UPDATE notes SET {set_clause} WHERE id = ?"
        self.db.execute(query, params)

    def delete_note(self, note_id: str):
        """Löscht eine Notiz ENDGÜLTIG. Die Oberfläche verwendet ``in_papierkorb``."""
        self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    # ------------------------------------------------------------------ Papierkorb
    def in_papierkorb(self, note_id: str) -> None:
        self.db.execute("UPDATE notes SET geloescht_am = ? WHERE id = ?", (jetzt_iso(), note_id))

    def wiederherstellen(self, note_id: str) -> None:
        self.db.execute("UPDATE notes SET geloescht_am = '' WHERE id = ?", (note_id,))

    def papierkorb_leeren(self) -> int:
        cursor = self.db.execute("DELETE FROM notes WHERE COALESCE(geloescht_am, '') != ''")
        return cursor.rowcount if cursor is not None else 0

    def import_legacy_papierkorb(self, papierkorb_ordner: Path) -> int:
        """Übernimmt Notizen aus dem früheren Datei-Papierkorb (``*.text``, JSON) einmalig
        als gelöschte Notizen – damit sie in der neuen Oberfläche wiederherstellbar sind.
        Die Quelldateien bleiben unangetastet."""
        self.db.execute("CREATE TABLE IF NOT EXISTS legacy_note_imports (source_path TEXT PRIMARY KEY)")
        uebernommen = 0
        for pfad in sorted(Path(papierkorb_ordner).glob("*.text")):
            quelle = str(pfad.resolve())
            if self.db.fetch_one("SELECT 1 FROM legacy_note_imports WHERE source_path = ?", (quelle,)):
                continue
            try:
                daten = json.loads(pfad.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue                      # unlesbare Datei: liegen lassen, später erneut versuchen
            if not isinstance(daten, dict):
                continue
            note_id = uuid.uuid5(uuid.NAMESPACE_URL, quelle).hex[:12]
            if not self.db.fetch_one("SELECT 1 FROM notes WHERE id = ?", (note_id,)):
                geloescht = datetime.fromtimestamp(pfad.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
                self.db.execute(
                    '''INSERT INTO notes (id, titel, inhalt, ordner, angepinnt, favorit, geloescht_am, geaendert)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                    (note_id, str(daten.get("titel") or pfad.stem), str(daten.get("inhalt") or ""),
                     ordner_normalisieren(str(daten.get("ordner") or "")), bool(daten.get("angepinnt")),
                     bool(daten.get("favorit")), geloescht, geloescht),
                )
                uebernommen += 1
            self.db.execute("INSERT OR IGNORE INTO legacy_note_imports (source_path) VALUES (?)", (quelle,))
        return uebernommen
