from pathlib import Path
import os

from src.core.paths import app_root, user_data_dir

# ==============================================================================
# BASIS PFADE
# ==============================================================================
# Pfad zu config/settings.py -> .parent ist config/ -> .parent ist Projekt-Root
BASIS_PFAD = app_root()
# Datenordner des angemeldeten Nutzers (siehe src/core/paths.py). Ohne Anmeldung
# bzw. für den ersten Account ist das unverändert <Projekt>/Daten.
DATA_PFAD = user_data_dir()
ASSETS_PFAD = BASIS_PFAD / "Assets" # Behalte alten Ordnernamen für Kompatibilität bei

# Spezifische Datenordner
TODO_PFAD = DATA_PFAD / "ToDo_Ordner"
AKTIVE_TODOS = TODO_PFAD / "aktive_ToDos"
ERLEDIGTE_TODOS = TODO_PFAD / "erledigte_ToDos"
GELOESCHTE_TODOS = TODO_PFAD / "geloeschte_ToDos"

HOBBY_ORDNER = DATA_PFAD / "Hobby_Ordner"
LERNPLAN_ORDNER = DATA_PFAD / "Lernplan_Ordner"
SCHULE_PROJEKTE_ORDNER = DATA_PFAD / "Schule_Projekte_Ordner"
KALENDER_ORDNER = DATA_PFAD / "Kalender_Ordner"
SQL_PFAD = DATA_PFAD / "Sql"
AI_CONTENT_STUDIO_ORDNER = DATA_PFAD / "AI_Content_Studio_Ordner"
JARVIS_ORDNER = DATA_PFAD / "Jarvis_Ordner"
NOTIZEN_ORDNER = DATA_PFAD / "Notizen_Ordner"

# Assets
LOGO_PFAD = ASSETS_PFAD / "Logo.png"
ICON_PFAD = ASSETS_PFAD / "Icon.png"

# ==============================================================================
# DESIGN & FARBEN (Standardwerte)
# ==============================================================================
STANDARD_THEME = "green"
STANDARD_APPEARANCE_MODE = "dark"

AKZENTFARBEN = {
    "Grün":   {"hintergrund": "#56c15f", "sidebar": "#326237"},
    "Blau":   {"hintergrund": "#568bc1", "sidebar": "#324a62"},
    "Lila":   {"hintergrund": "#9456c1", "sidebar": "#4e3262"},
    "Orange": {"hintergrund": "#c18856", "sidebar": "#624832"},
    "Rot":    {"hintergrund": "#c1565a", "sidebar": "#623234"},
    "Türkis": {"hintergrund": "#56c1bd", "sidebar": "#326260"},
}

ERSCHEINUNG_ZUORDNUNG = {"Hell": "light", "Dunkel": "dark", "System": "system"}
STANDARD_ERSCHEINUNG = "Dunkel"
STANDARD_AKZENTFARBE = "Grün"
STANDARD_HINTERGRUND = "#E0E0E0"
STANDARD_SIDEBAR = "#BDBDBD"
STANDARD_TEXT = "#000000"

# ==============================================================================
# SYSTEM PFADE (Externe Tools)
# ==============================================================================
FFMPEG_PATH = r"C:\ffmpeg-9.0.1-essentials_build\ffmpeg-9.0.1-essentials_build\bin"

# Hilfsfunktion zur Initialisierung der notwendigen Ordner
def initialize_folders():
    folders = [
        AKTIVE_TODOS, ERLEDIGTE_TODOS, GELOESCHTE_TODOS,
        HOBBY_ORDNER, LERNPLAN_ORDNER, SCHULE_PROJEKTE_ORDNER,
        KALENDER_ORDNER, SQL_PFAD, AI_CONTENT_STUDIO_ORDNER,
        JARVIS_ORDNER, NOTIZEN_ORDNER, DATA_PFAD / "Backups"
    ]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
