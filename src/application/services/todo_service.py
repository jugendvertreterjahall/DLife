from dataclasses import dataclass
import json
from typing import List, Optional
from pathlib import Path
import uuid
from src.infrastructure.database.repository import DatabaseManager

@dataclass
class ToDoDTO:
    """Data Transfer Object for ToDos to decouple GUI from Database."""
    id: Optional[str] = None
    titel: str = ""
    beschreibung: str = ""
    prioritaet: str = ""
    datum: str = ""
    uhrzeit: str = ""
    kategorie: str = ""
    angepinnt: bool = False
    erinnerung: str = ""
    erinnerung_gezeigt: bool = False
    status: str = "aktiv"

class ToDoService:
    _AENDERBARE_SPALTEN = frozenset({
        "titel", "beschreibung", "prioritaet", "datum", "uhrzeit", "kategorie",
        "angepinnt", "erinnerung", "erinnerung_gezeigt", "status",
    })

    def __init__(self):
        self.db = DatabaseManager()

    def get_all_todos(self, status: str = "aktiv") -> List[ToDoDTO]:
        """Fetches all ToDos with a specific status from the database."""
        query = "SELECT * FROM todos WHERE status = ?"
        rows = self.db.fetch_all(query, (status,))

        return [
            ToDoDTO(
                id=row['id'],
                titel=row['titel'],
                beschreibung=row['beschreibung'],
                prioritaet=row['prioritaet'],
                datum=row['datum'],
                uhrzeit=row['uhrzeit'],
                kategorie=row['kategorie'],
                angepinnt=bool(row['angepinnt']),
                erinnerung=row['erinnerung'],
                erinnerung_gezeigt=bool(row['erinnerung_gezeigt']),
                status=row['status']
            ) for row in rows
        ]

    def add_todo(self, todo: ToDoDTO) -> str:
        """Adds a new ToDo to the database. Returns the generated ID."""
        todo_id = todo.id or str(uuid.uuid4())[:8]

        query = '''
            INSERT INTO todos
            (id, titel, beschreibung, prioritaet, datum, uhrzeit, kategorie, angepinnt, erinnerung, erinnerung_gezeigt, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        '''
        params = (
            todo_id, todo.titel, todo.beschreibung, todo.prioritaet,
            todo.datum, todo.uhrzeit, todo.kategorie,
            todo.angepinnt, todo.erinnerung, todo.erinnerung_gezeigt, todo.status
        )
        self.db.execute(query, params)
        return todo_id

    def import_legacy_todos(self, active_folder: Path, completed_folder: Path) -> int:
        """Imports legacy JSON ToDos once without deleting their source files."""
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS legacy_todo_imports (source_path TEXT PRIMARY KEY)"
        )
        imported = 0
        for folder, status in ((active_folder, "aktiv"), (completed_folder, "erledigt")):
            for path in Path(folder).glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                if not isinstance(data, dict) or not data.get("titel"):
                    continue

                source_path = str(path.resolve())
                if self.db.fetch_one(
                    "SELECT source_path FROM legacy_todo_imports WHERE source_path = ?",
                    (source_path,),
                ):
                    continue

                todo_id = uuid.uuid5(uuid.NAMESPACE_URL, source_path).hex
                exists = self.db.fetch_one("SELECT id FROM todos WHERE id = ?", (todo_id,))
                if not exists:
                    self.add_todo(ToDoDTO(
                        id=todo_id,
                        titel=str(data["titel"]),
                        beschreibung=str(data.get("beschreibung", "")),
                        prioritaet=str(data.get("prioritaet", "")),
                        datum=str(data.get("datum", "")),
                        uhrzeit=str(data.get("uhrzeit", "")),
                        kategorie=str(data.get("kategorie", "")),
                        angepinnt=bool(data.get("angepinnt", False)),
                        erinnerung=str(data.get("erinnerung", "")),
                        erinnerung_gezeigt=bool(data.get("erinnerung_gezeigt", False)),
                        status=status,
                    ))
                    imported += 1
                self.db.execute(
                    "INSERT OR IGNORE INTO legacy_todo_imports (source_path) VALUES (?)",
                    (source_path,),
                )
        return imported

    def update_todo(self, todo_id: str, **kwargs):
        """Updates specific fields of a ToDo."""
        if not kwargs:
            return
        unbekannt = set(kwargs) - self._AENDERBARE_SPALTEN
        if unbekannt:
            # Spaltennamen landen im SQL-Text und dürfen deshalb nie frei wählbar sein.
            raise ValueError(f"Unbekannte ToDo-Felder: {', '.join(sorted(unbekannt))}")

        set_clause = ", ".join([f"{k} = ?" for k in kwargs.keys()])
        params = list(kwargs.values()) + [todo_id]

        query = f"UPDATE todos SET {set_clause} WHERE id = ?"
        self.db.execute(query, params)

    def delete_todo(self, todo_id: str):
        """Deletes a ToDo from the database."""
        self.db.execute("DELETE FROM todos WHERE id = ?", (todo_id,))

    def set_status(self, todo_id: str, status: str):
        """Changes the status of a ToDo (e.g., aktiv -> erledigt)."""
        self.update_todo(todo_id, status=status)
