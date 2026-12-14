import json
import sqlite3
import shutil
import zipfile
from pathlib import Path
from datetime import datetime
from config.settings import DATA_PFAD, AKTIVE_TODOS, ERLEDIGTE_TODOS, GELOESCHTE_TODOS, HOBBY_ORDNER, LERNPLAN_ORDNER, JARVIS_ORDNER, NOTIZEN_ORDNER
from src.infrastructure.database.repository import DatabaseManager

def migrate_data():
    print("🚀 Starte DLive Daten-Migration...")

    # 1. Backup erstellen
    backup_dir = DATA_PFAD / "Backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_file = backup_dir / f"Daten_Backup_VorMigration_{timestamp}.zip"

    print(f"📦 Erstelle Backup unter {backup_file}...")
    with zipfile.ZipFile(backup_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for path in DATA_PFAD.rglob('*'):
            if path.is_file() and "Backups" not in str(path):
                zipf.write(path, path.relative_to(DATA_PFAD))

    # 2. DB Initialisieren
    db = DatabaseManager()

    # 3. Migration: ToDos
    print("📝 Migriere ToDos...")
    todo_count = 0
    for folder in [AKTIVE_TODOS, ERLEDIGTE_TODOS, GELOESCHTE_TODOS]:
        status = "aktiv" if folder == AKTIVE_TODOS else ("erledigt" if folder == ERLEDIGTE_TODOS else "geloescht")
        for file in folder.glob("*.json"):
            try:
                with open(file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    todo_id = f"{file.stem}_{datetime.now().timestamp()}" # Einfache ID Generierung
                    db.execute(
                        "INSERT INTO todos (id, titel, beschreibung, prioritaet, datum, uhrzeit, kategorie, angepinnt, erinnerung, erinnerung_gezeigt, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (todo_id, data.get('titel'), data.get('beschreibung'), data.get('prioritaet'), data.get('datum'), data.get('uhrzeit'), data.get('kategorie'), data.get('angepinnt', 0), data.get('erinnerung'), data.get('erinnerung_gezeigt', 0), status)
                    )
                    todo_count += 1
            except Exception as e:
                print(f"Fehler bei ToDo {file.name}: {e}")
    print(f"✅ {todo_count} ToDos migriert.")

    # 4. Migration: Notizen
    print("📓 Migriere Notizen...")
    note_count = 0
    for file in NOTIZEN_ORDNER.rglob("*.text"): # Original nutzt .text für JSON-Inhalt
        try:
            with open(file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                note_id = f"{file.stem}_{datetime.now().timestamp()}"
                db.execute(
                    "INSERT INTO notes (id, titel, inhalt, ordner, angepinnt, favorit) VALUES (?,?,?,?,?,?)",
                    (note_id, data.get('titel'), data.get('inhalt'), data.get('ordner'), data.get('angepinnt', 0), data.get('favorit', 0))
                )
                note_count += 1
        except Exception as e:
            print(f"Fehler bei Notiz {file.name}: {e}")
    print(f"✅ {note_count} Notizen migriert.")

    # 5. Migration: Hobbys
    print("🎨 Migriere Hobbys...")
    hobby_count = 0
    for file in HOBBY_ORDNER.glob("*.json"):
        try:
            with open(file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                hobby_id = data.get('id', file.stem)
                db.execute(
                    "INSERT INTO hobbies (id, hobbyname, definition, ziele, warum_begonnen, data_json) VALUES (?,?,?,?,?,?)",
                    (hobby_id, data.get('hobbyname'), data.get('definition'), data.get('ziele'), data.get('warum_begonnen'), json.dumps(data))
                )
                hobby_count += 1
        except Exception as e:
            print(f"Fehler bei Hobby {file.name}: {e}")
    print(f"✅ {hobby_count} Hobbys migriert.")

    # 6. Migration: Lernpläne
    print("📚 Migriere Lernpläne...")
    plan_count = 0
    for file in LERNPLAN_ORDNER.glob("*.json"):
        try:
            with open(file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                plan_id = data.get('id', file.stem)
                db.execute(
                    "INSERT INTO learning_plans (id, lernplanname, aktuelles_fach, aktuelles_thema, fortschritt_prozent, content_json) VALUES (?,?,?,?,?,?)",
                    (plan_id, data.get('lernplanname'), data.get('aktuelles_fach'), data.get('aktuelles_thema'), data.get('fortschritt_prozent', 0), json.dumps(data))
                )
                plan_count += 1
        except Exception as e:
            print(f"Fehler bei Lernplan {file.name}: {e}")
    print(f"✅ {plan_count} Lernpläne migriert.")

    # 7. Migration: Jarvis Chats
    print("🤖 Migriere Jarvis-Chats...")
    chat_count = 0
    for file in JARVIS_ORDNER.glob("*.json"):
        try:
            with open(file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                chat_id = data.get('id', file.stem)
                db.execute(
                    "INSERT INTO jarvis_chats (id, titel, ordner, modell, favorit, angepinnt, chat_history) VALUES (?,?,?,?,?,?,?)",
                    (chat_id, data.get('titel'), data.get('ordner'), data.get('modell'), data.get('favorit', 0), data.get('angepinnt', 0), json.dumps(data.get('direkter_chat', [])))
                )
                chat_count += 1
        except Exception as e:
            print(f"Fehler bei Chat {file.name}: {e}")
    print(f"✅ {chat_count} Jarvis-Chats migriert.")

    print("\n✨ Migration abgeschlossen! Alle Daten befinden sich nun in dlive_main.db")

if __name__ == "__main__":
    migrate_data()
