#Dlive mit struktur code :
print("DLive wurde gestartet")

import logging
import os
import re
import shutil
import random
import copy
import json
import sqlite3
import math
import zipfile
import calendar
import queue
from datetime import datetime, date, timedelta
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, colorchooser, filedialog
import customtkinter as ctk
from PIL import Image
import subprocess
import sys

# --- Sitzung ----------------------------------------------------------------
# MUSS vor allen DLive-Modulen stehen, die den Datenordner lesen (config.settings
# wertet ihn beim Import aus): Erst hier steht fest, welches Konto angemeldet ist
# und damit, welcher Datenordner gilt.
from src.core.logging_setup import logging_einrichten
from src.core.version import __version__ as DLIVE_VERSION

logging_einrichten()   # Fehler landen ab hier in Daten/System/logs/dlive.log (Zugangsdaten werden gefiltert)
log = logging.getLogger("dlive.app")

from src.application.sitzung import AnmeldungNoetig, sitzung_aufbauen, starter_aufrufen

try:
    SITZUNG = sitzung_aufbauen()
except AnmeldungNoetig:
    # Es gibt Konten, aber dieser Start kam nicht vom Starter: Anmeldung öffnen, hier beenden.
    starter_aufrufen()
    sys.exit(0)
BENUTZER = SITZUNG.benutzer
# E41-Korrektur (Praxistest 13.12.): Wird dieses Konto schon benutzt? Jetzt prüfen – bevor DLife selbst Ordner anlegt.
# Ein schon benutztes Konto bekommt nie eine Einführung oder Einrichtung.
from src.application.services.ersteinrichtung import bestehende_nutzung_ermitteln as _bestehende_nutzung_ermitteln
from src.core.paths import user_data_dir as _nutzerordner
_BESTEHENDE_NUTZUNG = _bestehende_nutzung_ermitteln(_nutzerordner())    # Abnahmetest B1: neues Profil sofort vermerken
log.info("DLive %s gestartet (%s, Rolle %s)", DLIVE_VERSION,
         "Mehrbenutzerbetrieb" if SITZUNG.mehrbenutzer else "Einzelnutzerbetrieb", BENUTZER.rolle)

# Imports from internal modules
from KI_Module.Modul_Qwen import frage_qwen
from KI_Module.Modul_Gemma import frage_gemma
from KI_Module.Modul_Llama import frage_llama
from KI_Module.ki_manager import KIManager, frage_ki, get_local_ai_manager
from Dashboards import HobbyDashboard
from Dashboards.HobbyDashboard import HobbyDashboard
from Cards.WidgetCard import WidgetCard
from mail.config import lade_mail_config
from mail.dlive_integration import DLiveBruecke
from mail.router import CommandRouter
from mail.storage import MailStorage
from mail.processor import MailProcessor
from mail.ui import MailAuftragsSteuerung, MailDashboard
from Cards import HobbyCard, GymCard, LernplanCard, SchulProjektCard
from Dashboards.LernplanDashboard import LernplanDashboard
from Dashboards.BesteSchule import BesteSchuleDashboard
from Dashboards.HumanDevelopmentDashboard import HumanDevelopmentDashboard
from Dashboards.FitnessDashboard import FitnessDashboard
from Dashboards.SchuleProjectDashboard import SchuleProjectDashboard
from Kalender.kalender_manager import KalenderManager
from Kalender.KalenderDashboard import KalenderDashboard
# NEU: Services für das Refactoring
from src.application.services.todo_service import ToDoService, ToDoDTO
from src.application.services.note_service import NoteService
from src.infrastructure.database.repository import DatabaseManager
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.application.services.coding_agent_session import CodingAgentSession
from src.infrastructure.ai.model_router import AgentRole, EffortLevel
from src.application.services import backup_service
from src.application.services import chat_speicher
from src.application.services import chat_organisation   # F16 Elemente 2–9 (Arbeitsauftrag 11.12.2026)
from ui import chat_organisation as chat_ui
from Kalender.kalender_utils import berlin_heute as _berlin_heute, datum_aus_natuerlicher_angabe as _datum_natuerlich
from src.application.services.benutzer import (
    BenutzerVerwaltung, RECHT_DATEN_VERWALTEN, RECHT_KI_CLOUD, RECHT_SYSTEM_EINSEHEN, SEITEN_RECHTE,
)
from src.application.services.telemetrie import Nutzungszaehler
from src.application import widget_sitzung
from src.infrastructure.security.secret_store import secret_store

from config.settings import DATA_PFAD as _ZENTRALER_DATEN_PFAD

# Initialisierung der Services
todo_service = ToDoService()
note_service = NoteService()
db_manager = DatabaseManager()
dlive_tools = DLiveInternalTools()

# Werkzeug-Register: setzt Berechtigungen/Bestätigung durch und führt das Aktionsprotokoll.
from src.infrastructure.ai.tool_registry import (
    AktionsProtokoll, ToolBerechtigungen, ToolRegistry, dlive_werkzeuge_registrieren, GESPERRT as _WERKZEUG_GESPERRT,
)
jarvis_tool_registry = ToolRegistry(
    ToolBerechtigungen(_ZENTRALER_DATEN_PFAD / "Jarvis_Ordner" / "werkzeug_berechtigungen.json"),
    AktionsProtokoll(_ZENTRALER_DATEN_PFAD / "Jarvis_Ordner" / "aktionsprotokoll.jsonl"),
)
dlive_werkzeuge_registrieren(jarvis_tool_registry, dlive_tools)

# Phase 0 (10.12.2026): Folgeaufträge mit Bezug („Verschiebe es auf Montag“, „Ergänze das noch in meiner Notiz“) –
# je Chat; gemerkt wird nur aus geprüften Werkzeugergebnissen, nie aus Modelltext.
from src.infrastructure.ai.gespraechsbezug import Gespraechskontext
jarvis_gespraechskontext = Gespraechskontext()

# Konten, Nutzungszähler und Bindung der Desktop-Widgets an dieses Konto
benutzer_verwaltung = BenutzerVerwaltung()
nutzungszaehler = Nutzungszaehler()
nutzungszaehler.start_erfassen(BENUTZER.id)
if SITZUNG.mehrbenutzer:
    widget_sitzung.sitzung_markieren(BENUTZER.id)          # Widgets eines anderen Kontos schließen sich daraufhin
    os.environ[widget_sitzung.ENV_BENUTZER] = BENUTZER.id   # wird an die Widget-Prozesse vererbt
# Konten ohne Cloud-Recht bleiben bei lokalen Modellen - durchgesetzt in der KI-Laufzeit, nicht nur in der Oberfläche.
get_local_ai_manager().cloud_erlaubt = SITZUNG.darf(RECHT_KI_CLOUD)



# Versuche FFmpeg im System-Pfad zu finden, ansonsten nutze den Standard-Pfad
if shutil.which("ffmpeg") is None:
    ffmpeg_path = r"C:\ffmpeg-9.0.1-essentials_build\ffmpeg-9.0.1-essentials_build\bin"
    if os.path.exists(ffmpeg_path):
        os.environ["PATH"] = ffmpeg_path + os.pathsep + os.environ.get("PATH", "")



#==========================================================================
#==========================================================================
#Konstanten/ EINstellungen:zb.Farben, Schriftarten, etc.:
ctk.set_default_color_theme("green")  # Themes: blue (default), dark-blue, green
ctk.set_appearance_mode("dark")  # Modes: system (default), light, dark
FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"
    #==========================================================================

    #==========================================================================
    #Dateipfade:
BASIS_PFAD = Path(__file__).parent

Assets_PFAD = BASIS_PFAD / "Assets"
# Datenordner des angemeldeten Nutzers - zentral aufgelöst (src/core/paths.py),
# damit Portable-Betrieb und getrennte Nutzerordner ohne weitere Änderungen greifen.
Data_Pfad = _ZENTRALER_DATEN_PFAD

Logo_Pfad = Assets_PFAD / "Logo.png"
icon_Pfad = Assets_PFAD / "Icon.png"


TODO_PFAD = Data_Pfad / "ToDo_Ordner"
AKTIVE_TODOS = TODO_PFAD / "aktive_ToDos"
ERLEDIGTE_TODOS = TODO_PFAD / "erledigte_ToDos"
GELOESCHTE_TODOS = TODO_PFAD / "geloeschte_ToDos"
AKTIVE_TODOS.mkdir(parents=True, exist_ok=True)
ERLEDIGTE_TODOS.mkdir(parents=True, exist_ok=True)
GELOESCHTE_TODOS.mkdir(parents=True, exist_ok=True)
todo_service.import_legacy_todos(AKTIVE_TODOS, ERLEDIGTE_TODOS)

HOBBY_ORDNER = Data_Pfad / "Hobby_Ordner"
HOBBY_ORDNER.mkdir(parents=True, exist_ok=True)
LERNPLAN_ORDNER = Data_Pfad / "Lernplan_Ordner"
LERNPLAN_ORDNER.mkdir(parents=True, exist_ok=True)

SCHULE_PROJEKTE_ORDNER = Data_Pfad / "Schule_Projekte_Ordner"
SCHULE_PROJEKTE_ORDNER.mkdir(parents=True, exist_ok=True)

KALENDER_ORDNER = Data_Pfad / "Kalender_Ordner"
KALENDER_ORDNER.mkdir(parents=True, exist_ok=True)

Sql_Pfad= Data_Pfad / "Sql"
Sql_Pfad.mkdir(parents=True, exist_ok=True)  # fehlte im Original
AI_CONTENT_STUDIO_ORDNER = Data_Pfad / "AI_Content_Studio_Ordner"
AI_CONTENT_STUDIO_ORDNER.mkdir(parents=True, exist_ok=True)

    #==========================================================================
    #==========================================================================
    #App-Einstellungen (NEU): Erscheinungsbild, Akzentfarbe, Erinnerungen.
    #Werden in einer JSON-Datei gespeichert, damit DLive beim nächsten Start
    #wieder im zuletzt gewählten Design öffnet. Muss vor der Fensteroberfläche
    #(ab "GUI-Elemente" weiter unten) geladen werden, damit alle Frames gleich
    #in der richtigen Farbe entstehen.
EINSTELLUNGEN_DATEI = Data_Pfad / "app_einstellungen.json"
# E41: installiert eigener Sicherungsbereich (%LOCALAPPDATA%\DLife\Sicherungen), sonst wie bisher <Daten>/Backups
from src.core.paths import sicherungs_ordner as _sicherungs_ordner
BACKUP_ORDNER = _sicherungs_ordner(Data_Pfad)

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
# F32 – Entscheidung des Nutzers 14.12.2026 („Blau als Standard“): Neue Profile und die Demo starten im blauen Schema
# der README-Bilder. Bestehende Profile behalten ihr Aussehen – auch ohne gespeicherte Einstellungsdatei (dann gelten
# für sie weiter die grauen Standardwerte oben).
NEUE_NUTZER_FARBEN = {"akzentfarbe": "Blau", "background_color": AKZENTFARBEN["Blau"]["hintergrund"],
                      "sidebar_color": AKZENTFARBEN["Blau"]["sidebar"], "text_color": "white"}
from src.application.services.demo import ist_demo as _ist_demo_frueh

hex_farbe = AKZENTFARBEN[STANDARD_AKZENTFARBE]["hintergrund"]
verdunkelungsfaktor = 0.75  # Faktor, um die Sidebar-Farbe aus der Akzentfarbe zu berechnen
def rgb_to_hex(rgb):
    """Konvertiert eine RGB-Liste/Tupel (z.B. [203, 27, 31]) in einen Hex-String ('#cb1b1f')."""
    if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
        return "#{:02x}{:02x}{:02x}".format(int(rgb[0]), int(rgb[1]), int(rgb[2]))
    return rgb

def _verdunkeln(hex_farbe):
    """Nimmt eine Hex-Farbe (z. B. '#56c15f') und gibt eine dunklere Version
    zurück, die um den Verdunkelungsfaktor reduziert ist."""
    if not hex_farbe:
        return "#326237"

    if isinstance(hex_farbe, (list, tuple)):
        hex_farbe = hex_farbe[0]

    hex_farbe = str(hex_farbe).strip("#")
    if len(hex_farbe) != 6:
        return "#326237"

    try:
        rgb = tuple(int(hex_farbe[i:i + 2], 16) for i in (0, 2, 4))
        dunkler_rgb = tuple(int(c * verdunkelungsfaktor) for c in rgb)
        return "#{:02x}{:02x}{:02x}".format(*dunkler_rgb)
    except (ValueError, IndexError):
        return "#326237"
def _einstellungen_laden():
    """Lädt gespeicherte App-Einstellungen von der Festplatte. Liefert
    Standardwerte, falls noch nichts gespeichert wurde oder die Datei
    beschädigt/nicht lesbar ist."""
    werte = {
        "erscheinung": STANDARD_ERSCHEINUNG,
        "akzentfarbe": STANDARD_AKZENTFARBE,
        "erinnerungen_aktiv": True,
        "custom_primary_color": None,
        "background_color": STANDARD_HINTERGRUND,
        "sidebar_color": STANDARD_SIDEBAR,
        "text_color": STANDARD_TEXT,
    }
    if EINSTELLUNGEN_DATEI.exists():
        try:
            with EINSTELLUNGEN_DATEI.open("r", encoding="utf-8") as f:
                werte.update(json.load(f))
        except (json.JSONDecodeError, OSError):
            pass
    elif not _BESTEHENDE_NUTZUNG or _ist_demo_frueh():
        werte.update(NEUE_NUTZER_FARBEN)                 # F32: neues Profil → Blau statt Grau

    # Custom Color Logic
    custom_color = werte.get("custom_primary_color")
    if custom_color:
        AKTUELLE_AKZENTFARBE = "Custom"
        if isinstance(custom_color, (list, tuple)):
            CUSTOM_PRIMARY_COLOR = custom_color[0]
        else:
            CUSTOM_PRIMARY_COLOR = custom_color
        FARBE_HINTERGRUND = CUSTOM_PRIMARY_COLOR
        FARBE_SIDEBAR = _verdunkeln(CUSTOM_PRIMARY_COLOR)
    else:
        # Fallback auf die Standard-Akzentfarben-Liste
        if werte.get("akzentfarbe") not in AKZENTFARBEN and werte.get("akzentfarbe") != "Custom":
            werte["akzentfarbe"] = STANDARD_AKZENTFARBE
        AKTUELLE_AKZENTFARBE = werte["akzentfarbe"]
        CUSTOM_PRIMARY_COLOR = None
        if AKTUELLE_AKZENTFARBE == "Custom":
            FARBE_HINTERGRUND = werte.get("background_color", STANDARD_HINTERGRUND)
            FARBE_SIDEBAR = werte.get("sidebar_color", STANDARD_SIDEBAR)
        else:
            FARBE_HINTERGRUND = AKZENTFARBEN[AKTUELLE_AKZENTFARBE]["hintergrund"]
            FARBE_SIDEBAR = AKZENTFARBEN[AKTUELLE_AKZENTFARBE]["sidebar"]

    # Use specific custom colors if they exist in the JSON
    if "background_color" in werte and not custom_color:
        FARBE_HINTERGRUND = werte["background_color"]
    if "sidebar_color" in werte and not custom_color:
        FARBE_SIDEBAR = werte["sidebar_color"]

    FARBE_TEXT = werte.get("text_color", STANDARD_TEXT)

    if werte.get("erscheinung") not in ERSCHEINUNG_ZUORDNUNG:
        werte["erscheinung"] = STANDARD_ERSCHEINUNG
    return werte

def _einstellungen_speichern():
    """Schreibt die aktuellen App-Einstellungen auf die Festplatte."""
    daten = {
        "erscheinung": AKTUELLE_ERSCHEINUNG,
        "akzentfarbe": AKTUELLE_AKZENTFARBE,
        "erinnerungen_aktiv": ERINNERUNGEN_AKTIV,
        "custom_primary_color": CUSTOM_PRIMARY_COLOR,
        "background_color": FARBE_HINTERGRUND,
        "sidebar_color": FARBE_SIDEBAR,
        "text_color": FARBE_TEXT,
    }
    try:
        Data_Pfad.mkdir(parents=True, exist_ok=True)
        with EINSTELLUNGEN_DATEI.open("w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False, indent=2)
    except OSError:
        pass

_gespeicherte_einstellungen = _einstellungen_laden()
AKTUELLE_AKZENTFARBE = _gespeicherte_einstellungen.get("akzentfarbe", STANDARD_AKZENTFARBE)
AKTUELLE_ERSCHEINUNG = _gespeicherte_einstellungen.get("erscheinung", STANDARD_ERSCHEINUNG)
ERINNERUNGEN_AKTIV = _gespeicherte_einstellungen.get("erinnerungen_aktiv", True)
CUSTOM_PRIMARY_COLOR = _gespeicherte_einstellungen.get("custom_primary_color", None)
FARBE_TEXT = _gespeicherte_einstellungen.get("text_color", STANDARD_TEXT)

if CUSTOM_PRIMARY_COLOR:
    if isinstance(CUSTOM_PRIMARY_COLOR, (list, tuple)):
        if len(CUSTOM_PRIMARY_COLOR) == 3:
            CUSTOM_PRIMARY_COLOR = rgb_to_hex(CUSTOM_PRIMARY_COLOR)
        elif len(CUSTOM_PRIMARY_COLOR) > 0:
            # Falls es ein askcolor-Resultat ist: (hex, rgb)
            val = CUSTOM_PRIMARY_COLOR[0]
            if isinstance(val, (list, tuple)):
                CUSTOM_PRIMARY_COLOR = rgb_to_hex(val)
            else:
                CUSTOM_PRIMARY_COLOR = val

_standardfarben = AKZENTFARBEN.get(AKTUELLE_AKZENTFARBE, AKZENTFARBEN[STANDARD_AKZENTFARBE])
FARBE_HINTERGRUND = _gespeicherte_einstellungen.get(
    "background_color", CUSTOM_PRIMARY_COLOR or _standardfarben["hintergrund"]
)
FARBE_SIDEBAR = _gespeicherte_einstellungen.get(
    "sidebar_color",
    _verdunkeln(CUSTOM_PRIMARY_COLOR) if CUSTOM_PRIMARY_COLOR else _standardfarben["sidebar"],
)

ctk.set_appearance_mode(ERSCHEINUNG_ZUORDNUNG[AKTUELLE_ERSCHEINUNG])
# E41: Die Farbwelt gilt ab hier – noch bevor das erste Widget entsteht. Alles, was beim Start gebaut wird
# (auch Fitness-Karten, Statuskarten, Listen), bekommt sofort die gespeicherten Farben statt erst Grün und später
# eine Umfärbung („grünes Aufblitzen“). Am Ende des Aufbaus färbt _theme_anwenden wie bisher alles nach.
from ui import theme as _ui_theme_frueh
_ui_theme_frueh.palette_uebernehmen(_ui_theme_frueh.farbwelt(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT))
_ui_theme_frueh.standards_setzen(_ui_theme_frueh.palette)
    #==========================================================================
    #==========================================================================
    #==========================================================================
    #Interne Datenbank:
    #kommt noch irgendwann irgendwie
    #=========================================================================
    #=========================================================================
    #Hilfsfunktionen:
#=====================================================================
#==========================================================================
    #Klasse:OOP BEREICH
class DLiveApp():
    aktueller_main_frame = None
    def __init__(self, master):
        self.master = master
            
    def show_frame(self, frame):
        if self.aktueller_main_frame is not None:
                self.aktueller_main_frame.grid_forget() 
        frame.grid(row=2, column=1, sticky="nsew", padx=10)
        self.aktueller_main_frame = frame
#==========================================================================
# Kartenbereich               
def karte_speichern(karte, ordner=Data_Pfad / "Karten"):
    ordner.mkdir(parents=True, exist_ok=True)
    pfad = ordner / f"{karte.id}.json"
    with pfad.open("w", encoding="utf-8") as f:
        json.dump(karte.to_dict(), f, ensure_ascii=False, indent=2)
KARTEN_TYPEN = {"hobby": HobbyCard, "gym": GymCard, "lernplan": LernplanCard}

def karte_laden(master, pfad, **kwargs):
    with open(pfad, encoding="utf-8") as f:
        daten = json.load(f)
    return KARTEN_TYPEN[daten["typ"]].from_dict(master, daten, **kwargs)
"""HobbyCard – zeigt Hobbyname, Definition, Ziele und Beginn-Motivation."""





#==========================================================================

    #GUI-Elemente:
window=ctk.CTk()
app = DLiveApp(window)
    #window
window.title("DLife")
# E41: eigenes Programmsymbol in Fenster und Taskleiste (nicht das Python-Symbol)
if sys.platform == "win32":
    try:
        import ctypes as _ctypes
        _ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DLife.App")
    except Exception:
        pass
# Wunschgröße 1400x930 – aber nie größer als der Bildschirm (kleine oder stark skalierte
# Displays schnitten das Fenster sonst unten ab). Breite/Höhe sind logische Pixel,
# die Position erwartet Tk in physischen.
_skalierung = ctk.ScalingTracker.get_window_scaling(window) or 1.0
_bildschirm_b, _bildschirm_h = window.winfo_screenwidth(), window.winfo_screenheight()
_fenster_b = int(min(1400, _bildschirm_b / _skalierung * 0.97))
_fenster_h = int(min(930, _bildschirm_h / _skalierung * 0.88))
window.geometry(
    f"{_fenster_b}x{_fenster_h}"
    f"+{max(0, int((_bildschirm_b - _fenster_b * _skalierung) // 2))}"
    f"+{max(0, int((_bildschirm_h - _fenster_h * _skalierung) // 3))}"
)
window.minsize(min(1000, _fenster_b), min(640, _fenster_h))

try:
    window.iconbitmap(str(Assets_PFAD / "DLife.ico") if (Assets_PFAD / "DLife.ico").exists() else icon_Pfad)
except tk.TclError:
    # Linux/macOS akzeptieren hier keine .png/.ico - dort das Bild als Fenstersymbol setzen.
    try:
        _fenster_symbol = tk.PhotoImage(file=str(icon_Pfad))
        window.iconphoto(True, _fenster_symbol)
    except tk.TclError:
        log.warning("Fenstersymbol konnte nicht gesetzt werden")

    #row/column configuration
window.grid_columnconfigure(0, weight=0)
window.rowconfigure(2, weight=1)
window.grid_columnconfigure(1, weight=1)


    #header frame
header_frame = ctk.CTkFrame(window, height=60, fg_color=FARBE_HINTERGRUND, corner_radius=0)
header_frame.grid(row=0, column=0, sticky="ew",columnspan=2)
# E41: Begrüßung mit dem Namen aus der Ersteinrichtung (bzw. dem Konto); im Demo-Modus deutlich als DEMO gekennzeichnet
from src.application.services import demo as _demo
from src.application.services.ersteinrichtung import Ersteinrichtung as _Ersteinrichtung


from ui.theme import nach_vorne as _nach_vorne, programmsymbol_setzen as _programmsymbol_setzen
from ui.theme import ueber_fenster as _ueber_fenster
_programmsymbol_setzen(Assets_PFAD / "DLife.ico")          # Abnahmetest B11: DLife-Symbol auch in allen Zusatzfenstern


def _begruessung(name=""):
    # Abnahmetest B15: der selbst gewählte Vorname hat Vorrang vor dem Kontonamen
    name = name or _Ersteinrichtung(Data_Pfad).profilname or (BENUTZER.name if SITZUNG.mehrbenutzer else "")
    return f"Willkommen bei DLife, {name}" if name else "Willkommen bei DLife"


willkommen_label = ctk.CTkLabel(header_frame, text=_begruessung(), text_color="black", font=ctk.CTkFont("Candara",size=28, weight="bold"))
willkommen_label.pack()
_demo_banner = None
if _demo.ist_demo():
    window.title("DLife – DEMO (erfundene Beispieldaten)")

    def _demo_nach_vorne():
        # Abnahmetest B6: das Demo-Fenster läge sonst exakt hinter dem Hauptfenster – leicht versetzt nach vorne holen
        try:
            window.update_idletasks()
            window.geometry(f"+{window.winfo_x() + 60}+{window.winfo_y() + 40}")
        except tk.TclError:
            pass
        _nach_vorne(window, 0)

    window.after(700, _demo_nach_vorne)
    _demo_banner = ctk.CTkLabel(
        header_frame, text="DEMO-MODUS · erfundene Beispieldaten · deine echten Daten sind davon nicht betroffen",
        fg_color="#f9a825", text_color="#1a1a1a", corner_radius=8, font=ctk.CTkFont("Candara", size=15, weight="bold"))
    _demo_banner.pack(pady=(0, 6), ipadx=12, ipady=3)
    #acc/einstellungen frame
acc_eins_frame = ctk.CTkFrame(window, height=40, fg_color=FARBE_SIDEBAR, corner_radius=0)
acc_eins_frame.grid(row=1, column=0, sticky="ew",pady=10,columnspan=2)
acc_eins_frame.grid_columnconfigure(0, weight=1)
acc_eins_frame.grid_columnconfigure(1, weight=1)

einstellungen_box = ctk.CTkComboBox(
    acc_eins_frame,
    values=[
        "Einstellungen",
        "Einrichtung",                          # E41: KI, Schule, Mail – Status und Einrichtung
        "Hilfe & Support",                      # E41: Kontakt, Einführungsvideo, Rechtliches, Diagnose
        "Dark Mode",
        "Light Mode",
        "Backup",
        "Abmelden" if SITZUNG.mehrbenutzer else "Beenden"
    ],
    width=180
    )
einstellungen_box.grid(row=0, column=1, padx=10, pady=10, sticky="e")
einstellungen_box.set("Einstellungen")
# Konto-Menü: zeigt, wer angemeldet ist, und bietet nur Einträge an, die es wirklich gibt.
_KONTO_TITEL = f"Konto: {BENUTZER.name}" if SITZUNG.mehrbenutzer else "Konto: lokal (ohne Anmeldung)"
_konto_eintraege = [_KONTO_TITEL]
# E41: Ohne Konten gibt es keinen „Administrator“ – die Seite heißt dann „System & Diagnose“, und statt
# „Konten einrichten“ steht dort, was es tut: DLife mit einem Passwort schützen (Besitzerkonto).
_ADMIN_SEITE = "Administration" if SITZUNG.mehrbenutzer else "System & Diagnose"
_SCHUETZEN = "Mit Passwort schützen …"
if SITZUNG.mehrbenutzer:
    _konto_eintraege.append("Passwort ändern")
if SITZUNG.darf(RECHT_SYSTEM_EINSEHEN):
    _konto_eintraege.append(_ADMIN_SEITE)
_konto_eintraege.append("Abmelden" if SITZUNG.mehrbenutzer else _SCHUETZEN)
acc_box = ctk.CTkComboBox(acc_eins_frame, values=_konto_eintraege, width=260)
acc_box.grid(row=0, column=0, padx=10, pady=10, sticky="w")
acc_box.set(_KONTO_TITEL)
# Abnahmetest B5: Konto- und Einstellungsmenü öffnen sich auch beim Klick auf den Text (kein Eingabefeld mit Cursor)
for _menue_box in (einstellungen_box, acc_box):
    _menue_box.configure(state="readonly")
    _menue_box._entry.bind("<Button-1>", lambda _e, b=_menue_box: b._clicked(), add="+")
    #sidebar frame
sidebar_frame = ctk.CTkScrollableFrame(window, width=200, fg_color=FARBE_SIDEBAR, corner_radius=0,height=820)
sidebar_frame.grid(row=2, column=0, sticky="nsew")

    #start_main frame
start_main_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
start_main_frame.grid(row=2, column=1, sticky="nsew",padx=10,)

# ==============================
# NEU: Human Development Dashboard (erscheint nach Klick auf Start)
# ==============================
human_development_frame = HumanDevelopmentDashboard(
    window,
    data_pfad=Data_Pfad,
    farbe_hintergrund=FARBE_HINTERGRUND,
    farbe_sidebar=FARBE_SIDEBAR,
    corner_radius=0, height=800, width=1200,
)
human_development_frame.grid(row=2, column=1, sticky="nsew", padx=10)
human_development_frame.grid_forget()


def _human_development_starten():
    """Seitenleisten-Eintrag „Entwicklung“ (seit E37 F2, 12.12.2026; START und „Start“
    führen zur Startseite „Heute“) – einzige Quelle der Wahrheit dafür, wie man zum
    Human-Development-Dashboard kommt."""
    app.show_frame(human_development_frame)
    human_development_frame.refresh()


start_button_main = ctk.CTkButton(
    start_main_frame,
    text="START",
    width=220,
    height=48,
    corner_radius=24,
    font=ctk.CTkFont("Candara", size=18, weight="bold"),
    fg_color=FARBE_SIDEBAR,
    hover_color="#1f4023",
    command=lambda: _startseite_oeffnen(),      # E37 F2: START führt zur Startseite „Heute“ (Intro bleibt)
)


# ==============================
# Start Logo Animation
# ==============================

def _lade_ctk_bild(pfad, size=None):
    with Image.open(pfad) as bild:
        bild = bild.copy()
    return ctk.CTkImage(light_image=bild, dark_image=bild, size=size or bild.size)


logo_start = _lade_ctk_bild(Logo_Pfad)


logo_label = ctk.CTkLabel(
    start_main_frame,
    image=logo_start,
    text=""
)

logo_label.image = logo_start


def logo_animation():

    mittelpunkt_x = 600
    mittelpunkt_y = 400

    radius = 500
    winkel = 0


    def kreisen(winkel):

        x = mittelpunkt_x + radius * math.cos(math.radians(winkel))
        y = mittelpunkt_y + radius * math.sin(math.radians(winkel))


        logo_label.place(
            x=x,
            y=y,
            anchor="center"
        )


        neuer_winkel = winkel + 8


        if neuer_winkel <= 360:

            start_main_frame.after(
                10,
                lambda: kreisen(neuer_winkel)
            )

        else:

            zur_mitte(x,y)



    def zur_mitte(x,y):

        ziel_x = mittelpunkt_x
        ziel_y = mittelpunkt_y


        neue_x = x + (ziel_x-x)*0.08
        neue_y = y + (ziel_y-y)*0.08


        logo_label.place(
            x=neue_x,
            y=neue_y,
            anchor="center"
        )


        if abs(ziel_x-neue_x)<1 and abs(ziel_y-neue_y)<1:

            logo_label.place(
                x=ziel_x,
                y=ziel_y,
                anchor="center"
            )

            # NEU: Start-Button erscheint erst, wenn das Logo seine
            # Endposition erreicht hat (siehe Masterprompt Abschnitt 1).
            start_button_main.pack(pady=10)

        else:

            start_main_frame.after(
                100,
                lambda: zur_mitte(neue_x,neue_y)
            )



    kreisen(winkel)



# Animation starten
start_main_frame.after(
    500,
    logo_animation
)
    #Todo frame
#Todo frame
todo_liste = []

todo_meta={
    "titel": "",
    "ordner": "",
    "deadline": "",
    "angepinnt": False,
}


def _ist_gueltiges_datum(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _ist_gueltige_uhrzeit(text: str) -> bool:
    try:
        datetime.strptime(text, "%H:%M")
        return True
    except ValueError:
        return False


def _freier_todo_dateipfad(titel: str, ordner: Path, ausnahme: Path = None) -> Path:
    """
    Ermittelt einen freien Dateipfad für ein ToDo unter seinem Titel.
    'ausnahme' ist der Pfad des ToDos, das gerade bearbeitet wird - das darf
    sich selbst überschreiben, auch wenn der Titel unverändert bleibt.
    Gehört ein gleichnamiger Pfad einem ANDEREN ToDo, wird ein Zähler
    angehängt, bis ein freier Name gefunden ist (gleiche Idee wie beim
    Hobbytracker, siehe _freier_hobby_dateipfad).
    """
    basis_name = titel.strip() or "Ohne Titel"
    for zeichen in r'\/:*?"<>|':
        basis_name = basis_name.replace(zeichen, "_")
    pfad = ordner / f"{basis_name}.json"
    zaehler = 2
    while pfad.exists() and pfad != ausnahme:
        pfad = ordner / f"{basis_name} ({zaehler}).json"
        zaehler += 1
    return pfad


def _todo_anzeigetext(todo: dict) -> str:
    """Baut die Listbox-Zeile für ein ToDo: Pin-Markierung + Titel + Datum/Uhrzeit/Kategorie."""
    teile = []
    if todo.get("angepinnt"):
        teile.append("📌")
    teile.append(todo.get("titel", "Ohne Titel"))

    zusatz = []
    if todo.get("datum"):
        zusatz.append(todo["datum"])
    if todo.get("uhrzeit"):
        zusatz.append(todo["uhrzeit"])
    if todo.get("kategorie"):
        zusatz.append(f"[{todo['kategorie']}]")
    if zusatz:
        teile.append("– " + " ".join(zusatz))

    return " ".join(teile) + "\n"


def todoseite_laden():
    """Laden der ToDo-Liste aus der Datenbank via ToDoService."""
    todo_liste.clear()
    todoliste_listbox.delete(0, "end")

    # Lade aktive ToDos aus der DB
    eintraege = todo_service.get_all_todos(status="aktiv")

    # Sortierung: Angepinnte zuerst
    eintraege.sort(key=lambda t: not t.angepinnt)

    for todo in eintraege:
        # Wir wandeln das DTO in ein dict um, damit der Rest des Codes (noch) funktioniert
        todo_dict = {
            "id": todo.id,
            "titel": todo.titel,
            "beschreibung": todo.beschreibung,
            "prioritaet": todo.prioritaet,
            "datum": todo.datum,
            "uhrzeit": todo.uhrzeit,
            "kategorie": todo.kategorie,
            "angepinnt": todo.angepinnt,
            "erinnerung": todo.erinnerung,
            "erinnerung_gezeigt": todo.erinnerung_gezeigt,
            "status": todo.status
        }
        todo_liste.append(todo_dict)
        todoliste_listbox.insert("end", _todo_anzeigetext(todo_dict))



def uptade_progressbar():
    aktive_anzahl = len(todo_service.get_all_todos(status="aktiv"))
    erledigte_anzahl = len(todo_service.get_all_todos(status="erledigt"))
    total_todos = aktive_anzahl + erledigte_anzahl
    progress = 0 if total_todos == 0 else erledigte_anzahl / total_todos
    todo_progressbar.set(progress)
    todo_isg_erle_label.configure(text=f"Insgesamt erledigt: {erledigte_anzahl} ToDos")


def _todo_auswahl_index():
    """Gibt den aktuell in der Listbox ausgewählten Index zurück, oder None
    (mit Hinweis-Dialog), falls nichts ausgewählt ist. Zentrale Stelle für
    diese Prüfung, damit sie nicht in jeder Funktion einzeln steht."""
    auswahl = todoliste_listbox.curselection()
    if not auswahl:
        messagebox.showinfo("Info", "Bitte zuerst ein ToDo auswählen.")
        return None
    return auswahl[0]


def toto_hinzufuegen():
    title = todo_eingabe_Eingabe.get().strip()
    if not title:
        messagebox.showwarning("Eingabe", "Bitte gib einen Titel für das ToDo ein.")
        return

    # Nutze den ToDoService statt JSON-Dateien
    neues_todo = ToDoDTO(
        titel=title,
        beschreibung="",
        prioritaet="",
        datum="",
        uhrzeit="",
        kategorie="",
        angepinnt=False,
        erinnerung="",
        erinnerung_gezeigt=False,
        status="aktiv"
    )
    todo_service.add_todo(neues_todo)

    todo_eingabe_Eingabe.delete(0, "end")
    todoseite_laden()
    uptade_progressbar()



def todo_loeschen():
    index = _todo_auswahl_index()
    if index is None:
        return

    # Hole die ID des ausgewählten ToDos aus der Liste
    todo_id = todo_liste[index].get("id")
    if todo_id:
        todo_service.delete_todo(todo_id)

    todoseite_laden()
    uptade_progressbar()



def todo_erledigt():
    index = _todo_auswahl_index()
    if index is None:
        return

    # Hole die ID des ausgewählten ToDos aus der Liste
    todo_id = todo_liste[index].get("id")
    if todo_id:
        todo_service.set_status(todo_id, "erledigt")

    todoseite_laden()
    uptade_progressbar()



def todo_bearbeiten():
    """Öffnet ein Formular mit Titel/Beschreibung/Priorität des ausgewählten
    ToDos. Nutzt den ToDoService für die Aktualisierung in der Datenbank."""
    index = _todo_auswahl_index()
    if index is None:
        return

    todo = todo_liste[index]
    todo_id = todo.get("id")
    if not todo_id:
        return

    popup = ctk.CTkToplevel(window)
    popup.title("ToDo bearbeiten")
    popup.geometry("400x420")

    ctk.CTkLabel(popup, text="Titel").pack(pady=(15, 0))
    titel_entry = ctk.CTkEntry(popup)
    titel_entry.pack(pady=5, padx=20, fill="x")
    titel_entry.insert(0, todo.get("titel", ""))

    ctk.CTkLabel(popup, text="Beschreibung").pack(pady=(10, 0))
    beschreibung_entry = ctk.CTkEntry(popup)
    beschreibung_entry.pack(pady=5, padx=20, fill="x")
    beschreibung_entry.insert(0, todo.get("beschreibung", ""))

    ctk.CTkLabel(popup, text="Priorität").pack(pady=(10, 0))
    prioritaet_box = ctk.CTkComboBox(popup, values=["", "Niedrig", "Mittel", "Hoch"])
    prioritaet_box.pack(pady=5, padx=20, fill="x")
    prioritaet_box.set(todo.get("prioritaet", "") or "")

    def speichern():
        neuer_titel = titel_entry.get().strip()
        if not neuer_titel:
            messagebox.showwarning("Eingabe", "Der Titel darf nicht leer sein.")
            return

        todo_service.update_todo(
            todo_id,
            titel=neuer_titel,
            beschreibung=beschreibung_entry.get().strip(),
            prioritaet=prioritaet_box.get()
        )

        todoseite_laden()
        uptade_progressbar()
        popup.destroy()

    ctk.CTkButton(popup, text="Speichern", fg_color=FARBE_SIDEBAR, command=speichern).pack(pady=20)



def _todo_einzelfeld_popup(feld_name: str, ueberschrift: str, platzhalter: str, validierung=None):
    """
    Wiederverwendbarer Popup für GENAU EIN Textfeld eines ToDos (Datum,
    Uhrzeit, Kategorie/Ordner, ...). Holt sich die aktuelle Auswahl selbst
    und speichert direkt in der Datenbank via ToDoService."""
    index = _todo_auswahl_index()
    if index is None:
        return

    todo = todo_liste[index]
    todo_id = todo.get("id")
    if not todo_id:
        return

    popup = ctk.CTkToplevel(window)
    popup.title(ueberschrift)
    popup.geometry("320x160")

    ctk.CTkLabel(popup, text=ueberschrift).pack(pady=10)
    entry = ctk.CTkEntry(popup, placeholder_text=platzhalter)
    entry.pack(pady=5, padx=15, fill="x")
    if todo.get(feld_name):
        entry.insert(0, todo[feld_name])

    def speichern():
        wert = entry.get().strip()
        if wert and validierung and not validierung(wert):
            messagebox.showwarning("Ungültige Eingabe", "Bitte prüfe das Format.")
            return

        # Update spezifisches Feld in der DB
        todo_service.update_todo(todo_id, **{feld_name: wert})

        todoseite_laden()
        popup.destroy()

    ctk.CTkButton(popup, text="Speichern", fg_color=FARBE_SIDEBAR, command=speichern).pack(pady=15)



def todo_kategorie_setzen():
    _todo_einzelfeld_popup("kategorie", "Kategorie / Ordner", "z. B. Schule, Arbeit, Privat")


def todo_datum_setzen():
    _todo_einzelfeld_popup("datum", "Datum ändern", "JJJJ-MM-TT", validierung=_ist_gueltiges_datum)


def todo_uhrzeit_setzen():
    _todo_einzelfeld_popup("uhrzeit", "Uhrzeit hinzufügen", "HH:MM", validierung=_ist_gueltige_uhrzeit)


def todo_anpinnen():
    index = _todo_auswahl_index()
    if index is None:
        return

    todo = todo_liste[index]
    todo_id = todo.get("id")
    if not todo_id:
        return

    # Pin-Status umschalten in der DB
    neuer_status = not todo.get("angepinnt", False)
    todo_service.update_todo(todo_id, angepinnt=neuer_status)

    todoseite_laden()



def todo_erinnerung_setzen():
    """Setzt Datum+Uhrzeit, zu der DLive an dieses ToDo erinnern soll.
    Funktioniert nur, solange DLive läuft - siehe _erinnerungen_pruefen()."""
    index = _todo_auswahl_index()
    if index is None:
        return

    todo = todo_liste[index]
    todo_id = todo.get("id")
    if not todo_id:
        return

    popup = ctk.CTkToplevel(window)
    popup.title("Erinnerung setzen")
    popup.geometry("320x240")

    ctk.CTkLabel(popup, text="Wann soll DLive dich erinnern?").pack(pady=10)

    datum_entry = ctk.CTkEntry(popup, placeholder_text="Datum (JJJJ-MM-TT)")
    datum_entry.pack(pady=5, padx=15, fill="x")
    uhrzeit_entry = ctk.CTkEntry(popup, placeholder_text="Uhrzeit (HH:MM)")
    uhrzeit_entry.pack(pady=5, padx=15, fill="x")

    ctk.CTkLabel(
        popup, text="Hinweis: Erinnerungen funktionieren nur,\nsolange DLive geöffnet ist.",
        font=ctk.CTkFont(size=11), justify="center",
    ).pack(pady=(10, 0))

    def speichern():
        datum = datum_entry.get().strip()
        uhrzeit = uhrzeit_entry.get().strip()
        if not (_ist_gueltiges_datum(datum) and _ist_gueltige_uhrzeit(uhrzeit)):
            messagebox.showwarning("Ungültige Eingabe", "Bitte Datum als JJJJ-MM-TT und Uhrzeit als HH:MM angeben.")
            return

        # Speichere Erinnerung in der DB
        todo_service.update_todo(
            todo_id,
            erinnerung=f"{datum} {uhrzeit}",
            erinnerung_gezeigt=False
        )

        messagebox.showinfo("Gespeichert", f"Erinnerung gesetzt für {datum} {uhrzeit}.")
        popup.destroy()

    ctk.CTkButton(popup, text="Speichern", fg_color=FARBE_SIDEBAR, command=speichern).pack(pady=15)



def _erinnerungen_pruefen():
    """
    Prüft alle 30 Sekunden, ob eine gesetzte Erinnerung fällig ist, und
    zeigt sie GENAU EINMAL an (erinnerung_gezeigt verhindert Wiederholung).
    Läuft unabhängig davon, welche Seite gerade sichtbar ist.
    """
    if not ERINNERUNGEN_AKTIV:
        window.after(30000, _erinnerungen_pruefen)
        return

    jetzt = datetime.now()
    for todo in todo_service.get_all_todos(status="aktiv"):
        if todo.erinnerung and not todo.erinnerung_gezeigt:
            try:
                zeitpunkt = datetime.strptime(todo.erinnerung, "%Y-%m-%d %H:%M")
            except ValueError:
                continue

            if jetzt >= zeitpunkt:
                messagebox.showinfo("Erinnerung", f"Erinnerung an: {todo.titel}")
                todo_service.update_todo(todo.id, erinnerung_gezeigt=True)

    window.after(30000, _erinnerungen_pruefen)


def todo_jarvis_fragen():
    """Schickt Titel + Beschreibung des ausgewählten ToDos an Jarvis und
    zeigt die Antwort an - nutzt die bereits vorhandene frage_ki()-Funktion,
    keine neue KI-Anbindung nötig."""
    index = _todo_auswahl_index()
    if index is None:
        return

    todo = todo_liste[index]
    todo_id = todo.get("id")
    if not todo_id:
        return

    frage = f"Ich habe folgendes ToDo: '{todo['titel']}'"
    if todo.get("beschreibung"):
        frage += f" ({todo['beschreibung']})"
    frage += ". Hast du einen Tipp, wie ich das am besten angehe?"

    antwort = frage_ki(frage)

    antwort_popup = ctk.CTkToplevel(window)
    antwort_popup.title("Jarvis meint...")
    antwort_popup.geometry("450x320")
    antwort_popup.grid_rowconfigure(0, weight=1)
    antwort_popup.grid_columnconfigure(0, weight=1)

    antwort_box = ctk.CTkTextbox(antwort_popup)
    antwort_box.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
    antwort_box.insert("1.0", antwort)
    antwort_box.configure(state="disabled")

    def als_beschreibung_uebernehmen():
        todo_service.update_todo(todo_id, beschreibung=antwort)
        todoseite_laden()
        antwort_popup.destroy()

    ctk.CTkButton(
        antwort_popup, text="Als Beschreibung übernehmen", command=als_beschreibung_uebernehmen
    ).grid(row=1, column=0, pady=(0, 10))


def todo_erledigt_anzeigen():
    """Zeigt alle erledigten ToDos in einem eigenen Fenster, mit der
    Möglichkeit, einzelne wieder zu aktivieren."""
    popup = ctk.CTkToplevel(window)
    popup.title("Erledigte ToDos")
    popup.geometry("360x460")
    popup.grid_rowconfigure(0, weight=1)
    popup.grid_columnconfigure(0, weight=1)

    liste_frame = ctk.CTkScrollableFrame(popup)
    liste_frame.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
    liste_frame.grid_columnconfigure(0, weight=1)

    def wiederherstellen(todo_id, zeilen_frame):
        todo_service.set_status(todo_id, "aktiv")
        zeilen_frame.destroy()
        todoseite_laden()
        uptade_progressbar()

    erledigte_todos = todo_service.get_all_todos(status="erledigt")
    if not erledigte_todos:
        ctk.CTkLabel(liste_frame, text="Noch keine erledigten ToDos.").grid(row=0, column=0, padx=10, pady=10)

    for zeile, todo in enumerate(erledigte_todos):
        zeilen_frame = ctk.CTkFrame(liste_frame, fg_color=FARBE_SIDEBAR, corner_radius=8)
        zeilen_frame.grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)
        zeilen_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(zeilen_frame, text=todo.titel or "?", text_color="white", anchor="w").grid(
            row=0, column=0, sticky="w", padx=10, pady=8)
        ctk.CTkButton(
            zeilen_frame, text="Wiederherstellen", width=140,
            command=lambda todo_id=todo.id, zf=zeilen_frame: wiederherstellen(todo_id, zf)
        ).grid(row=0, column=1, padx=10, pady=8)

todo_frame = ctk.CTkFrame(
    window,
    fg_color=FARBE_HINTERGRUND,
    corner_radius=0,
    height=800,
    width=1200
)

todo_frame.grid(row=2, column=1, sticky="nsew", padx=10)
todo_frame.grid_forget()

todo_frame.grid_rowconfigure(1, weight=1)
todo_frame.grid_columnconfigure(0, weight=1)

todo_headframe = ctk.CTkFrame(todo_frame, fg_color=FARBE_HINTERGRUND, corner_radius=0)
todo_headframe.grid(row=0, column=0, sticky="ew", padx=20, pady=10)
todo_headframe.grid_columnconfigure(0, weight=1)

todo_label = ctk.CTkLabel(
    todo_headframe,
    text="ToDo Bereich",
    text_color="black",
    font=ctk.CTkFont("Candara",28,"bold")
)
todo_label.grid(row=0,column=0,pady=20)

eingabe_frame = ctk.CTkFrame(todo_headframe, fg_color=FARBE_HINTERGRUND, corner_radius=0)
eingabe_frame.grid(row=1,column=0,pady=10)

todo_eingabe_Eingabe = ctk.CTkEntry(
    eingabe_frame,
    width=400,
    placeholder_text="Neues ToDo..."
)

todo_eingabe_Eingabe.grid(row=0,column=0,padx=10)

todo_hinzufuegen_button = ctk.CTkButton(
    eingabe_frame,
    text="+ neues ToDo",
    command=toto_hinzufuegen
)
todo_hinzufuegen_button.grid(row=0,column=1,padx=10)

todo_mitte_frame = ctk.CTkFrame(todo_frame, fg_color=FARBE_HINTERGRUND, corner_radius=0)
todo_mitte_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
todo_mitte_frame.grid_rowconfigure(0, weight=1)
todo_mitte_frame.grid_columnconfigure(0, weight=1)



todoliste_listbox = tk.Listbox(
    todo_mitte_frame,
    width=42,
    height=12,
    font=("Calibri", 15),
    selectbackground=FARBE_SIDEBAR,
    selectforeground=FARBE_TEXT,
    background=FARBE_HINTERGRUND,
    foreground=FARBE_TEXT,
    highlightthickness=1,
    highlightbackground=FARBE_SIDEBAR,
    relief="flat",
    borderwidth=0,
)
todoliste_listbox.grid(row=0, column=0, padx=(10, 6), pady=8, sticky="nsew")
# Wunsch des Nutzers 14.12.2026: ToDo-Schrift größer und immer proportional zur Fenstergröße (Bezug: Standardgröße
# 1400x930 logische Pixel; 0,8- bis 2,2-fach der Grundgröße, damit nichts abgeschnitten oder winzig wird).
TODO_SCHRIFT_BASIS = 20
_todo_schrift = tkfont.Font(family="Calibri", size=TODO_SCHRIFT_BASIS)
todoliste_listbox.configure(font=_todo_schrift)


def _todo_schrift_anpassen(_ereignis=None):
    skalierung = ctk.ScalingTracker.get_window_scaling(window) or 1.0
    breite, hoehe = window.winfo_width() / skalierung, window.winfo_height() / skalierung
    if breite < 200 or hoehe < 200:                # Fenster noch nicht gezeichnet
        return
    faktor = max(0.8, min(2.2, ((breite / 1400) * (hoehe / 930)) ** 0.5))   # wächst mit der Fensterfläche
    groesse = round(TODO_SCHRIFT_BASIS * faktor)
    if _todo_schrift.cget("size") != groesse:
        _todo_schrift.configure(size=groesse)


window.bind("<Configure>", lambda e: _todo_schrift_anpassen() if e.widget is window else None, add="+")

todo_progressbar = ctk.CTkProgressBar(todo_headframe, width=400, height=20, progress_color=FARBE_SIDEBAR)

todo_progressbar.grid(row=1,column=3,sticky="ew",padx=20,pady=10)
todo_progressbar.set(0)

todo_isg_erle_label = ctk.CTkLabel(
    todo_headframe,
    text="Insgesamt erledigt: 0 ToDos",
    text_color="black",
    font=ctk.CTkFont("Candara",20,"bold")
)
todo_isg_erle_label.grid(row=0,column=3,pady=5)


todo_buttons_frame =ctk.CTkFrame(todo_mitte_frame, fg_color=FARBE_HINTERGRUND, corner_radius=0)
todo_buttons_frame.grid(row=0, column=1, padx=8, pady=8, sticky="ns")

todo_foto = _lade_ctk_bild(Assets_PFAD / "ToDoFoto.png", size=(96, 114))
todo_foto_label=ctk.CTkLabel(todo_mitte_frame,text="", image=todo_foto, height=114)
todo_foto_label.grid(row=0, column=2, padx=(4, 12), pady=8)


def todo_desktop_widget_erstellen():
    """Startet das ToDo-Widget als eigenen Prozess (todo_widget.py im DLive-Ordner).
    Läuft das Widget schon, holt der zweite Aufruf es nur nach vorne."""
    skript = BASIS_PFAD / "todo_widget.py"
    if not skript.exists():
        messagebox.showerror("ToDo-Widget", f"Die Datei todo_widget.py fehlt im DLive-Ordner:\n{skript}")
        return

    interpreter = Path(sys.executable)
    flags = 0
    if sys.platform == "win32":
        pythonw = interpreter.with_name("pythonw.exe")  # ohne Konsolenfenster
        if pythonw.exists():
            interpreter = pythonw
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # überlebt DLive

    try:
        subprocess.Popen([str(interpreter), str(skript)], cwd=str(BASIS_PFAD), creationflags=flags, close_fds=True)
    except OSError as fehler:
        messagebox.showerror("ToDo-Widget", f"Das Widget konnte nicht gestartet werden:\n{fehler}")

def kalender_desktop_widget_erstellen():
    """Startet das Kalender-Widget als eigenen Prozess (kalender_widget.py im DLive-Ordner).
    Läuft das Widget schon, holt der zweite Aufruf es nur nach vorne."""
    skript = BASIS_PFAD / "kalender_widget.py"
    if not skript.exists():
        messagebox.showerror("Kalender-Widget", f"Die Datei kalender_widget.py fehlt im DLive-Ordner:\n{skript}")
        return

    interpreter = Path(sys.executable)
    flags = 0
    if sys.platform == "win32":
        pythonw = interpreter.with_name("pythonw.exe")
        if pythonw.exists():
            interpreter = pythonw
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP

    try:
        subprocess.Popen([str(interpreter), str(skript)], cwd=str(BASIS_PFAD), creationflags=flags, close_fds=True)
    except OSError as fehler:
        messagebox.showerror("Kalender-Widget", f"Das Widget konnte nicht gestartet werden:\n{fehler}")


_todo_sync_signatur = None


def _todo_sync_pruefen():
    """Alle 3 Sekunden: hat das Desktop-Widget (eigener Prozess) ToDos geändert?
    Nur dann wird die Liste neu geladen - die Auswahl bleibt dabei erhalten."""
    global _todo_sync_signatur
    try:
        signatur = tuple(
            (t.id, t.titel, t.status, t.prioritaet, t.datum, t.uhrzeit, t.kategorie, t.angepinnt)
            for status in ("aktiv", "erledigt")
            for t in todo_service.get_all_todos(status=status)
        )
        if _todo_sync_signatur is not None and signatur != _todo_sync_signatur:
            auswahl = todoliste_listbox.curselection()
            gemerkte_id = todo_liste[auswahl[0]].get("id") if auswahl else None
            todoseite_laden()
            uptade_progressbar()
            if gemerkte_id is not None:
                for index, eintrag in enumerate(todo_liste):
                    if eintrag.get("id") == gemerkte_id:
                        todoliste_listbox.selection_set(index)
                        break
        _todo_sync_signatur = signatur
    except Exception as fehler:
        print(f"ToDo-Sync übersprungen: {fehler}")
    window.after(3000, _todo_sync_pruefen)
    #Notizen frame
# Notizen v2 (Tags, Kategorie, Archiv, Papierkorb): Logik und Papierkorb-Fenster in ui/notizen.py (getestet).
from ui import notizen as notizen_v2  # noqa: E402


def ordner_erstellen_notizen():
    notizen_root = Data_Pfad / "Notizen_Ordner"
    notizen_root.mkdir(exist_ok=True)

    # Popup-Fenster
    popup = ctk.CTkToplevel(window)
    popup.title("Neuen Ordner erstellen")
    popup.geometry("300x150")

    label = ctk.CTkLabel(
        popup,
        text="Name für den neuen Ordner:",
        font=ctk.CTkFont("Candara", 14)
    )
    label.pack(pady=10)

    entry = ctk.CTkEntry(popup, placeholder_text="z.B. Schule, Arbeit, Privat")
    entry.pack(pady=5, padx=10, fill="x")

    def erstellen():
        name = entry.get().strip()
        if not name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Ordnernamen ein.")
            return

        # Keine Schrägstriche / ungültigen Zeichen im Ordnernamen
        if any(c in name for c in r"\/:*?\"<>|"):
            messagebox.showerror(
                "Ungültiger Name",
                "Der Ordnername darf keine der folgenden Zeichen enthalten:\n"
                r"\ / : * ? \" < > |"
            )
            return

        ordner_pfad = notizen_root / name

        if ordner_pfad.exists():
            messagebox.showinfo("Info", "Dieser Ordner existiert bereits.")
            return

        try:
            ordner_pfad.mkdir(parents=True, exist_ok=True)
            messagebox.showinfo("Erstellt", f"Ordner wurde erstellt:\n{ordner_pfad}")
            popup.destroy()
        except Exception as e:
            messagebox.showerror("Fehler beim Erstellen", str(e))

    button = ctk.CTkButton(popup, text="Erstellen", command=erstellen)
    button.pack(pady=10)

def neue_notiz():
    global notiz_meta, current_notiz_file
    notiz_meta = notizen_v2.leere_meta()
    current_notiz_file = None

    notizen_schreib_ueberschrift.delete(0, tk.END)
    notizen_schreib_notizen.delete("1.0", tk.END)
    _notiz_zusatzfelder_anzeigen()

def popup_speichern_neu_notiz():
    Speichern_Neu_Fenster = ctk.CTkToplevel(window)
    begrueßung = ctk.CTkLabel(Speichern_Neu_Fenster, text="In welchen Ordner soll die Notiz verschoben werden?")
    begrueßung.grid(row=0, column=0, pady=10, padx=10)

    ordnername_entry = ctk.CTkEntry(Speichern_Neu_Fenster, placeholder_text="Wie soll der Ordner heißen?")
    ordnername_entry.grid(row=1, column=0, sticky="we", padx=10)

    def fertsch_ordner_erstellen():
        ordner_name = ordnername_entry.get().strip()
        if not ordner_name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Ordnernamen ein.")
            return
        if any(zeichen in ordner_name for zeichen in r'\\/:*?"<>|'):
            messagebox.showwarning("Ungültiger Name", "Der Ordnername enthält ungültige Zeichen.")
            return

        neuer_ordner = Data_Pfad / "Notizen_Ordner" / ordner_name
        neuer_ordner.mkdir(parents=True, exist_ok=True)

        notiz_meta["ordner"] = ordner_name
        notiz_speichern()

        Speichern_Neu_Fenster.destroy()

    fertig_button = ctk.CTkButton(Speichern_Neu_Fenster, text="Fertsch", command=fertsch_ordner_erstellen)
    fertig_button.grid(row=2, column=0, pady=10)

notizen_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
notizen_frame.grid(row=2, column=1, sticky="nsew",padx=10)
notizen_frame.grid_forget()
    #notizen foto
notizen_foto = _lade_ctk_bild(Assets_PFAD / "NotizenFoto.png")
notizen_foto_label=ctk.CTkLabel(notizen_frame,text="", image=notizen_foto, height=50)
notizen_foto_label.grid(row=0, column=0,)

notizen_frame.grid_rowconfigure(2,weight=1)
notizen_frame.grid_columnconfigure(0, weight=1)

notizen_begruesung_label=ctk.CTkLabel(notizen_frame, text="Hier ist dein Notizen Bereich",text_color="Black", font=ctk.CTkFont("Candara",size=28, weight="bold"))
notizen_begruesung_label.grid(row=0, column=0, pady=20, padx=20, sticky="W")

notizen_suche=ctk.CTkEntry(notizen_frame,fg_color="grey", placeholder_text="Hier Deine Notizen suchen", width=400, height=30, border_width=2, corner_radius=10)
notizen_suche.grid(row=1, column=0, pady=10, padx=4,sticky="w" )

def notiz_neu_anlegen():
    """Knopf „+ neue Notiz“: vorher ungespeicherte Änderungen klären (F12)."""
    if _ungespeicherte_aenderungen_klaeren():
        neue_notiz()


notizen_hinzufügen=ctk.CTkButton(notizen_frame,text="+ neue Notiz", fg_color=FARBE_SIDEBAR ,text_color=FARBE_TEXT, command=notiz_neu_anlegen)
notizen_hinzufügen.grid(row=1,column=0)

notiz_unterer_bereich_frame=ctk.CTkFrame(notizen_frame,fg_color=FARBE_HINTERGRUND)
notiz_unterer_bereich_frame.grid(row=2,column=0,columnspan=2,sticky="w")

notizen_sidebar_frame=ctk.CTkFrame(notiz_unterer_bereich_frame,fg_color=FARBE_SIDEBAR, height=600, width=100)
notizen_sidebar_frame.grid(row=2,column=0,sticky="nsw",padx=5,)

notizen_schreibbereich_frame=ctk.CTkFrame(notiz_unterer_bereich_frame,  )
notizen_schreibbereich_frame.grid(row=2,column=1, sticky="nswe",)

notizen_schreib_ueberschrift=ctk.CTkEntry(notizen_schreibbereich_frame,placeholder_text="Überschrift" )
notizen_schreib_ueberschrift.grid(row=0,column=0, sticky="ew")

# Höhe 470 statt 605: Bei der Standard-Fenstergröße (1400x930) lagen „Speichern“/„Löschen“ sonst unterhalb
# des sichtbaren Bereichs – und mit ihnen die neue Zeile für Tags/Kategorie (Smoke-Screenshot 17.11.).
notizen_schreib_notizen=ctk.CTkTextbox(notizen_schreibbereich_frame,width=770, height=470)
notizen_schreib_notizen.grid(row=1,column=0,)

# Notizen v2: Tags und Kategorie direkt unter dem Text (vorher nur in der Datenbank vorhanden).
notiz_zusatz_frame = ctk.CTkFrame(notizen_schreibbereich_frame, fg_color="transparent")
notiz_zusatz_frame.grid(row=2, column=0, sticky="ew", pady=(4, 0))
notiz_zusatz_frame.grid_columnconfigure(0, weight=1)
notizen_tags_eingabe = ctk.CTkEntry(notiz_zusatz_frame, placeholder_text="Tags, mit Komma getrennt (z. B. schule, geschichte)")
notizen_tags_eingabe.grid(row=0, column=0, sticky="ew", padx=(0, 6))
notizen_kategorie_auswahl = ctk.CTkOptionMenu(notiz_zusatz_frame, values=notizen_v2.kategorie_auswahlwerte(), width=170)
notizen_kategorie_auswahl.grid(row=0, column=1, sticky="e")
notizen_kategorie_auswahl.set(notizen_v2.KEINE_KATEGORIE)

notiz_löschen_speichern_frame=ctk.CTkFrame(notizen_schreibbereich_frame)
notiz_löschen_speichern_frame.grid(row=3,column=0)
notiz_meta = notizen_v2.leere_meta()
current_notiz_file = None


def _notiz_zusatzfelder_anzeigen():
    """Tags, Kategorie und die Umschalt-Knöpfe zeigen den Zustand von ``notiz_meta``."""
    if notizen_tags_eingabe.get():            # nur echten Text löschen – sonst verschwindet der Platzhalter
        notizen_tags_eingabe.delete(0, tk.END)
    if notiz_meta.get("tags"):
        notizen_tags_eingabe.insert(0, notiz_meta["tags"])
    notizen_kategorie_auswahl.set(notizen_v2.kategorie_fuer_auswahl(notiz_meta.get("kategorie", "")))
    # Die Knöpfe entstehen weiter unten im Skript; beim ersten Aufruf gibt es sie evtl. noch nicht.
    for knopf_name, schluessel, aus_text, an_text in (
        ("notiz_arbeiten_anpinnen_button", "angepinnt", "Anpinnen", "Nicht mehr anpinnen"),
        ("notiz_arbeiten_favorit_button", "favorit", "Favoritisieren", "Kein Favorit mehr"),
        ("notiz_arbeiten_archiv_button", "archiviert", "Archivieren", "Aus dem Archiv holen"),
    ):
        knopf = globals().get(knopf_name)
        if knopf is not None:
            knopf.configure(text=an_text if notiz_meta.get(schluessel) else aus_text)


def notiz_speichern(meldung=True):
    """Speichert ALLE Felder (Titel, Inhalt, Ordner, Tags, Kategorie, Anheften, Favorit, Archiv).
    Vorher gingen Anheften und Favorit verloren: geschrieben wurden nur Titel, Inhalt und Ordner."""
    global current_notiz_file
    titel = notizen_schreib_ueberschrift.get().strip() or "Ohne Titel"
    inhalt = notizen_schreib_notizen.get("1.0", tk.END).strip()
    try:
        current_notiz_file = notizen_v2.notiz_speichern(
            note_service, notiz_meta, titel, inhalt,
            tags=notizen_tags_eingabe.get(),
            kategorie=notizen_v2.kategorie_aus_auswahl(notizen_kategorie_auswahl.get()),
        )
    except Exception as e:
        logging.getLogger(__name__).exception("Notiz konnte nicht gespeichert werden")
        messagebox.showerror("Fehler", f"Die Notiz konnte nicht gespeichert werden: {e}")
        return
    _notiz_zusatzfelder_anzeigen()            # zeigt z. B. die bereinigten Tags
    if meldung:
        messagebox.showinfo("Gespeichert", "Notiz wurde in der Datenbank gespeichert.")


def _ungespeicherte_aenderungen_klaeren():
    """F12: Vor dem Verwerfen ungespeicherter Eingaben fragen – Speichern, Verwerfen oder Abbrechen.
    Rückgabe True = fortfahren (gespeichert, verworfen oder nichts Ungespeichertes), False = abgebrochen."""
    def offen():
        return notizen_v2.ungespeicherte_aenderungen(
            notiz_meta, notizen_schreib_ueberschrift.get(), notizen_schreib_notizen.get("1.0", tk.END),
            notizen_tags_eingabe.get(), notizen_v2.kategorie_aus_auswahl(notizen_kategorie_auswahl.get()),
        )

    if not offen():
        return True
    titel = notizen_schreib_ueberschrift.get().strip() or notiz_meta.get("titel") or "Ohne Titel"
    entscheidung = notizen_v2.frage_ungespeichert(window, titel)
    if entscheidung == notizen_v2.SPEICHERN:
        notiz_speichern(meldung=False)
        return not offen()               # nur fortfahren, wenn das Speichern wirklich geklappt hat
    return entscheidung == notizen_v2.VERWERFEN


def _jarvis_notiz_ergaenzt(note_id, zusatz):
    """E26 Paket 1: Jarvis hat Text an eine Notiz angehängt (append_to_note). Ist genau diese Notiz im Editor offen,
    wird der Editor nachgezogen – sonst überschriebe ein späteres Speichern den angehängten Text. Ungespeicherte
    eigene Änderungen bleiben erhalten; der Zusatz kommt dann im Editor dahinter."""
    global notiz_meta
    if not note_id or current_notiz_file != note_id:
        return
    notiz = note_service.get_note(note_id)
    if notiz is None:
        return
    ungespeichert = notizen_v2.ungespeicherte_aenderungen(
        notiz_meta, notizen_schreib_ueberschrift.get(), notizen_schreib_notizen.get("1.0", tk.END),
        notizen_tags_eingabe.get(), notizen_v2.kategorie_aus_auswahl(notizen_kategorie_auswahl.get()),
    )
    notiz_meta = notizen_v2.meta_aus_notiz(notiz)
    if ungespeichert:
        if zusatz:
            notizen_schreib_notizen.insert(tk.END, "\n\n" + zusatz)
    else:
        notizen_schreib_notizen.delete("1.0", tk.END)
        notizen_schreib_notizen.insert("1.0", notiz_meta.get("inhalt", ""))


def _jarvis_notiz_geloescht(note_id):
    """E26 Paket 2: Jarvis hat eine Notiz in den Papierkorb verschoben (delete_note, nach Bestätigung). Ist genau diese
    Notiz im Editor offen: ohne ungespeicherte Änderungen wird der Editor geleert (wie beim Papierkorb-Knopf); mit
    ungespeicherten Änderungen bleibt der Text stehen, wird aber von der Notiz im Papierkorb gelöst – Speichern legt
    dann eine neue Notiz an, statt unsichtbar in den Papierkorb zu schreiben."""
    global current_notiz_file
    if not note_id or current_notiz_file != note_id:
        return
    ungespeichert = notizen_v2.ungespeicherte_aenderungen(
        notiz_meta, notizen_schreib_ueberschrift.get(), notizen_schreib_notizen.get("1.0", tk.END),
        notizen_tags_eingabe.get(), notizen_v2.kategorie_aus_auswahl(notizen_kategorie_auswahl.get()),
    )
    if not ungespeichert:
        neue_notiz()
        return
    notiz_meta.pop("id", None)
    current_notiz_file = None
    messagebox.showinfo("Notiz im Papierkorb", "Jarvis hat diese Notiz in den Papierkorb verschoben. Dein ungespeicherter "
                                               "Text bleibt im Editor; „Speichern“ legt ihn als neue Notiz an.")


def notiz_laden(note_id):
    """Öffnet eine Notiz im Editor. Rückgabe True, wenn sie geöffnet wurde (False: nicht gefunden oder abgebrochen)."""
    global notiz_meta, current_notiz_file
    notiz = note_service.get_note(note_id)
    if notiz is None or notiz.im_papierkorb:
        messagebox.showerror("Fehler", "Notiz konnte nicht gefunden werden (oder liegt im Papierkorb).")
        return False
    if not _ungespeicherte_aenderungen_klaeren():
        return False

    notiz_meta = notizen_v2.meta_aus_notiz(notiz)
    current_notiz_file = notiz.id

    notizen_schreib_ueberschrift.delete(0, tk.END)
    notizen_schreib_ueberschrift.insert(0, notiz_meta.get("titel", ""))

    notizen_schreib_notizen.delete("1.0", tk.END)
    notizen_schreib_notizen.insert("1.0", notiz_meta.get("inhalt", ""))
    _notiz_zusatzfelder_anzeigen()
    return True


def notiz_loeschen():
    """Verschiebt die aktuelle Notiz in den Papierkorb (wiederherstellbar). Endgültig gelöscht wird
    nur im Papierkorb-Fenster – bewusst und nach Rückfrage. Vorher löschte dieser Knopf endgültig."""
    if current_notiz_file is None:
        messagebox.showinfo("Info", "Keine gespeicherte Notiz ausgewählt.")
        return
    # F12: ungespeicherte Änderungen zuerst klären (Speichern → die neueste Fassung landet im Papierkorb).
    if not _ungespeicherte_aenderungen_klaeren():
        return

    if not messagebox.askyesno("In den Papierkorb", "Diese Notiz in den Papierkorb verschieben?\n\n"
                                                   "Du kannst sie dort jederzeit wiederherstellen."):
        return

    try:
        note_service.in_papierkorb(current_notiz_file)
        neue_notiz()
        messagebox.showinfo("Papierkorb", "Die Notiz liegt jetzt im Papierkorb und kann dort wiederhergestellt werden.")
    except Exception as e:
        messagebox.showerror("Fehler", f"Fehler beim Verschieben in den Papierkorb: {e}")


def notiz_archivieren():
    """Archiviert die aktuelle Notiz bzw. holt sie zurück. Archivierte Notizen erscheinen nur in „Archiv anzeigen“."""
    if current_notiz_file is None:
        messagebox.showinfo("Info", "Bitte zuerst eine Notiz speichern.")
        return
    try:
        archiviert = notizen_v2.archiv_umschalten(note_service, notiz_meta)
    except Exception as e:
        messagebox.showerror("Fehler", f"Archivieren nicht möglich: {e}")
        return
    _notiz_zusatzfelder_anzeigen()
    messagebox.showinfo("Archiv", "Die Notiz ist archiviert und erscheint nur noch unter „Archiv anzeigen“."
                        if archiviert else "Die Notiz ist wieder in den normalen Listen.")



def notiz_zusammenfassen():
    """Schickt den aktuellen Notizinhalt an Jarvis und zeigt eine Zusammenfassung."""
    inhalt = notizen_schreib_notizen.get("1.0", tk.END).strip()
    if not inhalt:
        messagebox.showinfo("Info", "Die Notiz ist leer.")
        return

    zusammenfassung = frage_ki(f"Fasse folgenden Text in wenigen Sätzen zusammen:\n\n{inhalt}")

    popup = ctk.CTkToplevel(window)
    popup.title("Zusammenfassung")
    popup.geometry("450x320")
    popup.grid_rowconfigure(0, weight=1)
    popup.grid_columnconfigure(0, weight=1)

    box = ctk.CTkTextbox(popup)
    box.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
    box.insert("1.0", zusammenfassung)
    box.configure(state="disabled")

    def uebernehmen():
        notizen_schreib_notizen.insert("1.0", zusammenfassung + "\n\n---\n\n")
        popup.destroy()

    ctk.CTkButton(popup, text="An den Anfang der Notiz einfügen", command=uebernehmen).grid(
        row=1, column=0, pady=(0, 10))


def notiz_jarvis_fragen():
    """Öffnet ein Fenster, um Jarvis mit Notizinhalt als Kontext eine Frage zu stellen."""
    inhalt = notizen_schreib_notizen.get("1.0", tk.END).strip()

    popup = ctk.CTkToplevel(window)
    popup.title("Jarvis zu dieser Notiz fragen")
    popup.geometry("420x320")
    popup.grid_rowconfigure(2, weight=1)
    popup.grid_columnconfigure(0, weight=1)

    ctk.CTkLabel(popup, text="Deine Frage:").grid(row=0, column=0, sticky="w", padx=15, pady=(10, 0))
    frage_entry = ctk.CTkEntry(popup, width=380)
    frage_entry.grid(row=1, column=0, padx=15, pady=5)

    antwort_box = ctk.CTkTextbox(popup)
    antwort_box.grid(row=2, column=0, sticky="nsew", padx=15, pady=10)

    def fragen():
        frage = frage_entry.get().strip()
        if not frage:
            return
        kontext = f"Hier ist meine Notiz:\n{inhalt}\n\nMeine Frage: {frage}" if inhalt else frage
        antwort = frage_ki(kontext)
        antwort_box.delete("1.0", tk.END)
        antwort_box.insert("1.0", antwort)

    ctk.CTkButton(popup, text="Fragen", command=fragen).grid(row=3, column=0, pady=(0, 10))


def notiz_als_lernplan_umsetzen():
    """Erstellt aus der aktuellen Notiz einen neuen Lernplan (Titel -> Name, Inhalt -> Thema)."""
    if current_notiz_file is None:
        messagebox.showinfo("Info", "Bitte zuerst eine Notiz speichern.")
        return

    titel = notiz_meta.get("titel", "Ohne Titel")
    inhalt = notizen_schreib_notizen.get("1.0", tk.END).strip()

    if not messagebox.askyesno("Als Lernplan umsetzen", f"Aus der Notiz '{titel}' einen neuen Lernplan erstellen?"):
        return

    _lernplan_anlegen(titel, inhalt[:120], inhalt)
    messagebox.showinfo("Erstellt", f"Lernplan '{titel}' wurde erstellt. Du findest ihn im Lernplaner.")


def _lernplan_anlegen(name, thema, notizen):
    """Neuen Lernplan anlegen und speichern – gemeinsam für „Notiz → Lernplan“ und „Chat → Lernplan“ (gespeichert
    über die ID, ein gleichnamiger Plan wird nie überschrieben)."""
    neuer_plan = LernplanCard(
        master=lernplankarten_frame_dasboard,
        lernplanname=name,
        aktuelles_fach="",
        aktuelles_thema=thema,
        fortschritt_prozent=0,
        on_delete=lernplan_loeschen,
        on_open=lernplan_oeffnen,
    )
    neuer_plan.notizen = notizen
    lernplan_karten.append(neuer_plan)
    lernplan_grid_layout.neu_anordnen(lernplan_karten)
    lernplan_speichern(neuer_plan)
    return neuer_plan


def notiz_anpinnen():
    if current_notiz_file is None:
        messagebox.showinfo("Info", "Bitte zuerst eine Notiz speichern.")
        return
    notiz_meta["angepinnt"] = not notiz_meta.get("angepinnt", False)
    notiz_speichern(meldung=False)            # speichert jetzt wirklich auch „angepinnt“
    messagebox.showinfo("Anpinnen", "Notiz angepinnt." if notiz_meta.get("angepinnt") else "Notiz nicht mehr angepinnt.")


def notiz_favoritisieren():
    if current_notiz_file is None:
        messagebox.showinfo("Info", "Bitte zuerst eine Notiz speichern.")
        return
    notiz_meta["favorit"] = not notiz_meta.get("favorit", False)
    notiz_speichern(meldung=False)            # speichert jetzt wirklich auch „favorit“
    messagebox.showinfo("Favorit", "Notiz ist jetzt ein Favorit." if notiz_meta.get("favorit") else "Notiz ist kein Favorit mehr.")


def _alle_notizen_finden(nur_archiv=False):
    """(ID, Daten)-Paare für die Listenansichten: normal ohne Archiv und Papierkorb, sonst nur das Archiv."""
    return notizen_v2.notizen_fuer_liste(note_service, nur_archiv=nur_archiv)


def _notizen_filter_popup(titel_text, filter_fn, nur_archiv=False):
    """Wiederverwendbares Popup für eine gefilterte Notizliste (Favoriten,
    Angepinnte, Suche, Archiv) – eine Funktion, mehrere Verwendungen unten."""
    popup = ctk.CTkToplevel(window)
    popup.title(titel_text)
    _ueber_fenster(popup, window, 350, 450)                 # Abnahmetest B6: mittig über DLife statt in der Ecke
    popup.grid_rowconfigure(0, weight=1)
    popup.grid_columnconfigure(0, weight=1)

    liste_frame = ctk.CTkScrollableFrame(popup)
    liste_frame.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
    liste_frame.grid_columnconfigure(0, weight=1)

    treffer = [(p, d) for p, d in _alle_notizen_finden(nur_archiv) if filter_fn(d)]

    if not treffer:
        ctk.CTkLabel(liste_frame, text="Nichts gefunden.").grid(row=0, column=0, padx=10, pady=10)

    def oeffnen(note_id):
        if notiz_laden(note_id):            # bei „Abbrechen“ (F12) bleibt die Liste offen
            popup.destroy()

    for zeile, (note_id, daten) in enumerate(treffer):
        ctk.CTkButton(
            liste_frame, text=daten.get("titel", "Ohne Titel"),
            command=lambda selected_id=note_id: oeffnen(selected_id)
        ).grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)


def notizen_alle_anzeigen():
    """Alle Notizen auf einen Klick (Abnahmetest B7: nach dem Neustart war keine Liste zu sehen)."""
    _notizen_filter_popup("Alle Notizen", lambda _d: True)


def notizen_favoriten_anzeigen():
    _notizen_filter_popup("Favoriten", lambda d: d.get("favorit", False))


def notizen_suchen(_event=None):
    suchtext = notizen_suche.get().strip()
    if not suchtext:
        return

    # Titel, Inhalt und Tags („#tag“ findet den Tag); archivierte Notizen nur in der Archiv-Ansicht.
    _notizen_filter_popup(f"Suchergebnisse: {suchtext}", lambda note: notizen_v2.passt_zur_suche(note, suchtext))


notizen_suche.bind("<Return>", notizen_suchen)


def notizen_angepinnte_anzeigen():
    _notizen_filter_popup("Angepinnte Notizen", lambda d: d.get("angepinnt", False))


def notizen_archiv_anzeigen():
    _notizen_filter_popup("Archiv", lambda d: True, nur_archiv=True)


def notizen_papierkorb_anzeigen():
    """EIN Papierkorb: die gelöschten Notizen aus der Datenbank. Der frühere Datei-Papierkorb
    (``Notizen_Papierkorb/*.text``) wird beim Öffnen einmalig übernommen; seine Dateien bleiben unangetastet."""
    notizen_v2.NotizenPapierkorb(
        window, note_service, alter_papierkorb=Data_Pfad / "Notizen_Papierkorb",
        zeilenfarbe=FARBE_SIDEBAR, textfarbe="white",
    )
notizen_speichern_button=ctk.CTkButton(notiz_löschen_speichern_frame,text="Speichern",fg_color=FARBE_SIDEBAR,text_color=FARBE_TEXT, command=notiz_speichern)
notizen_speichern_button.grid(row=0,column=0, sticky="W")

notizen_löschen_button=ctk.CTkButton(notiz_löschen_speichern_frame,text="Löschen",fg_color="red",text_color="black", command=notiz_loeschen)
notizen_löschen_button.grid(row=0,column=1, sticky="E")
    #=======================================================================================================================================
notiz_aktuell_arbeiten_button_frame=ctk.CTkFrame(notiz_unterer_bereich_frame,)
notiz_aktuell_arbeiten_button_frame.grid(row=2, column=2, sticky="e")

notiz_arbeiten_ueberchrift=ctk.CTkLabel(notiz_aktuell_arbeiten_button_frame,text="Deine aktuelle Notiz:", font=("Calibri",20),)
notiz_arbeiten_ueberchrift.grid(row=0, column=0)

notiz_arbeiten_zsm_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Zusammenfassen lassen", fg_color="grey", command=notiz_zusammenfassen)
notiz_arbeiten_zsm_button.grid(row=1, column=0,pady=5)

notiz_arbeiten_jarvis_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Jarvis fragen", fg_color="grey", command=notiz_jarvis_fragen)     #        buttons für notizen, rechte seite
notiz_arbeiten_jarvis_button.grid(row=2, column=0,pady=5)
                                            
notiz_arbeiten_lernplan_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Als Lernplan umsetzen", fg_color="grey", command=notiz_als_lernplan_umsetzen)
notiz_arbeiten_lernplan_button.grid(row=3, column=0,pady=5)

notiz_arbeiten_anpinnen_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Anpinnen", fg_color="grey", command=notiz_anpinnen)
notiz_arbeiten_anpinnen_button.grid(row=4, column=0,pady=5)

notiz_arbeiten_favorit_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Favoritisieren", fg_color="grey", command=notiz_favoritisieren)
notiz_arbeiten_favorit_button.grid(row=5, column=0,pady=5)

notiz_ordner_jarvis_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="In Ordner verschieben", fg_color="grey", command=popup_speichern_neu_notiz)
notiz_ordner_jarvis_button.grid(row=6, column=0,pady=5)

notiz_arbeiten_archiv_button=ctk.CTkButton(notiz_aktuell_arbeiten_button_frame,text="Archivieren", fg_color="grey", command=notiz_archivieren)
notiz_arbeiten_archiv_button.grid(row=7, column=0,pady=5)
_notiz_zusatzfelder_anzeigen()                # Knopftexte passend zum Anfangszustand
def popup_auswahl_ordner_notiz():
    notizen_root = Data_Pfad / "Notizen_Ordner"
    notizen_root.mkdir(exist_ok=True)

    auswahl_fenster = ctk.CTkToplevel(window)
    auswahl_fenster.title("Ordner auswählen")
    _ueber_fenster(auswahl_fenster, window, 300, 400)       # Abnahmetest B6
    auswahl_fenster.grid_rowconfigure(0, weight=1)
    auswahl_fenster.grid_columnconfigure(0, weight=1)

    ordner_seite = ctk.CTkFrame(auswahl_fenster, fg_color="transparent")
    ordner_seite.grid(row=0, column=0, sticky="nsew")

    ordner_label = ctk.CTkLabel(
        ordner_seite,
        text="Wähle einen Ordner:",
        font=ctk.CTkFont("Candara", 16, "bold")
    )
    ordner_label.pack(pady=10)

    chat_seite = ctk.CTkFrame(auswahl_fenster, fg_color="transparent")
    chat_seite.grid(row=0, column=0, sticky="nsew")
    chat_seite.grid_forget()

    chat_seite_kopf = ctk.CTkFrame(chat_seite, fg_color="transparent")
    chat_seite_kopf.pack(fill="x", padx=5, pady=(5, 10))

    def zurueck_zur_ordnerauswahl():
        chat_seite.grid_forget()
        ordner_seite.grid(row=0, column=0, sticky="nsew")

    zurueck_button = ctk.CTkButton(chat_seite_kopf, text="Zurück", width=90, command=zurueck_zur_ordnerauswahl)
    zurueck_button.pack(side="right")

    chat_seite_titel = ctk.CTkLabel(chat_seite_kopf, text="", font=ctk.CTkFont("Candara", 16, "bold"))
    chat_seite_titel.pack(side="left")

    notiz_liste_frame = ctk.CTkFrame(chat_seite, fg_color="transparent")
    notiz_liste_frame.pack(fill="both", expand=True, padx=5)

    def notiz_oeffnen(note_id):
        if notiz_laden(note_id):            # bei „Abbrechen“ (F12) bleibt die Auswahl offen
            auswahl_fenster.destroy()

    def zeige_notizen(ordner_name):
        for widget in notiz_liste_frame.winfo_children():
            widget.destroy()

        chat_seite_titel.configure(text=ordner_name)

        for note in sorted(note_service.get_all_notes(folder=ordner_name, archiv=False), key=lambda item: item.titel.lower()):
            btn = ctk.CTkButton(
                notiz_liste_frame,
                text=note.titel,
                command=lambda selected_id=note.id: notiz_oeffnen(selected_id)
            )
            btn.pack(pady=5, padx=5, fill="x")

        ordner_seite.grid_forget()
        chat_seite.grid(row=0, column=0, sticky="nsew")

    def ordner_öffnen(ordner_name):
        notizen = note_service.get_all_notes(folder=ordner_name, archiv=False)
        if not notizen:
            messagebox.showinfo("Info", "In diesem Ordner gibt es noch keine Notizen.")
            return

        if len(notizen) == 1:
            notiz_oeffnen(notizen[0].id)
            return

        zeige_notizen(ordner_name)

    ordner_namen = {ordner.name for ordner in notizen_root.iterdir() if ordner.is_dir()}
    ordner_namen.update(note.ordner for note in note_service.get_all_notes(archiv=False) if note.ordner)
    ordner_namen.add("Allgemein")
    for ordner_name in sorted(ordner_namen, key=str.lower):
        btn = ctk.CTkButton(
            ordner_seite,
            text=ordner_name,
            command=lambda name=ordner_name: ordner_öffnen(name)
        )
        btn.pack(pady=5, padx=10, fill="x")

    #========================================================================================================================================

    #kalender frame
kalender_frame=ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
kalender_frame.grid(row=2, column=1, sticky="nsew",padx=10)
kalender_frame.grid_forget()

kalender_manager = KalenderManager(
    kalender_ordner=KALENDER_ORDNER,
    todo_ordner=AKTIVE_TODOS,
    hobby_ordner=HOBBY_ORDNER,
    lernplan_ordner=LERNPLAN_ORDNER,
    todo_service=todo_service,
)
kalender_dashboard = KalenderDashboard(
    kalender_frame,
    manager=kalender_manager,
    frage_ki_funktion=frage_ki,
    fg_color=FARBE_HINTERGRUND,
    corner_radius=0,
)
kalender_dashboard.grid(row=0, column=0, sticky="nsew")
kalender_widget_btn = ctk.CTkButton(
    kalender_frame,
    text="Kalender-Widget erstellen",
    command=kalender_desktop_widget_erstellen,
    fg_color=FARBE_SIDEBAR,
    text_color=FARBE_TEXT,
    font=ctk.CTkFont("Candara", 13, "bold"),
    height=34
)
kalender_widget_btn.grid(row=1, column=0, pady=10, padx=20, sticky="e")
kalender_frame.grid_rowconfigure(0, weight=1)
kalender_frame.grid_columnconfigure(0, weight=1)

    #mail frame
mail_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
mail_frame.grid(row=2, column=1, sticky="nsew", padx=10)
mail_frame.grid_forget()

def _mail_config_laden():
    """IMAP-Zugang des angemeldeten Kontos: geschützter Speicher zuerst; die
    installationsweite .env gilt nur für das erste Konto bzw. den Einzelnutzerbetrieb."""
    return lade_mail_config(
        basis_pfad=BASIS_PFAD if BENUTZER.primaer else None,
        store=secret_store(Data_Pfad), umgebung_erlaubt=BENUTZER.primaer,
    )


_mail_config = _mail_config_laden()
_mail_bruecke = DLiveBruecke(
    aktive_todos_ordner=AKTIVE_TODOS,
    freier_todo_dateipfad=_freier_todo_dateipfad,
    todoseite_laden=todoseite_laden,
    todo_progressbar_aktualisieren=uptade_progressbar,
    todo_service=todo_service,
    note_service=note_service,
    notizen_ordner=Data_Pfad / "Notizen_Ordner",
    kalender_manager=kalender_manager,
)
_mail_router = CommandRouter(_mail_bruecke)
_mail_storage = MailStorage(Data_Pfad / "Mail_Ordner")
mail_processor = MailProcessor(_mail_config, _mail_router, _mail_storage)

# E37 F5: Aufträge per Mail an Jarvis, solange DLive läuft. Die Regeln (wer, was automatisch, was nur nach Bestätigung)
# stehen in src/application/services/mail_auftraege.py; hier nur, WIE DLive ausführt.
from src.application.services import mail_auftraege as mail_auftraege_dienst

_MAIL_CODE_SCHLUESSEL = "mail_befehlscode"


def _mail_werkzeug(name, argumente, anfrage):
    """Ein Werkzeug von Jarvis ausführen (der Dienst lässt nur Erlaubtes durch) und die Ansichten nachziehen."""
    ergebnis = dlive_tools.execute_result(name, argumente, user_request=anfrage)
    if ergebnis.get("success") is True:
        for nachziehen in (todoseite_laden, uptade_progressbar, kalender_dashboard.aktualisieren):
            try:
                nachziehen()
            except Exception:
                logging.getLogger(__name__).exception("Ansicht nach Mail-Auftrag nicht aktualisiert")
    return ergebnis


def _mail_uebersicht(text):
    """„Was steht heute an?“ – nur lesend: offene ToDos und/oder Termine der nächsten 7 Tage."""
    from src.infrastructure.ai import dlive_absicht
    todos, termine = dlive_absicht.uebersicht(dlive_absicht.normalisieren(text))
    teile = []
    if todos:
        ergebnis = dlive_tools.execute_result("list_todos", {"status": "aktiv"}, user_request=text)
        teile.append((ergebnis.get("result") or {}).get("text", "") if ergebnis.get("success") else "")
    if termine:
        heute = date.today()
        ergebnis = dlive_tools.execute_result(
            "list_appointments", {"von": heute.isoformat(), "bis": (heute + timedelta(days=7)).isoformat()},
            user_request=text)
        teile.append((ergebnis.get("result") or {}).get("text", "") if ergebnis.get("success") else "")
    return "\n\n".join(t for t in teile if t and t.strip()) or None


def _mail_strukturiert(betreff, text):
    """Bisherige feste Befehle („[DLive] Todo“, „Termin“, „Notiz“, „Habit“) – Parser und Router wie bisher."""
    from mail.models import RawEmail
    from mail.parser import parse_mail
    try:
        befehl = parse_mail(RawEmail(message_id="", absender="", betreff=betreff, body=text),
                            _mail_config_laden().betreff_praefix)
    except Exception as exc:
        return False, f"Fehlgeschlagen: {exc}"
    ergebnis = _mail_router.ausfuehren(befehl)
    if ergebnis.erfolgreich:
        return True, f"{(ergebnis.typ or 'Eintrag').capitalize()} angelegt: „{ergebnis.titel}“."
    return False, f"Fehlgeschlagen: {ergebnis.fehler}"


def _mail_postfach(config):
    from mail.postfach import Postfach
    return Postfach(config)


def _mail_an_jarvis(text):
    """Auftrag in den Jarvis-Chat übernehmen – ob und wie er läuft, entscheidest du dort (mit allen Rückfragen)."""
    _seite("Jarvis")
    jarvis_eingabe_entry.delete(0, "end")
    jarvis_eingabe_entry.insert(0, text)
    jarvis_eingabe_entry.focus_set()


mail_auftrags_steuerung = MailAuftragsSteuerung(
    window,
    mail_auftraege_dienst.MailAuftraege(Data_Pfad / "Mail_Ordner", verarbeitet=_mail_storage.ist_verarbeitet,
                                        vermerken=_mail_storage.als_verarbeitet_markieren),
    config_laden=_mail_config_laden, postfach_fabrik=_mail_postfach,
    ausfuehrer=mail_auftraege_dienst.Ausfuehrer(
        werkzeug=_mail_werkzeug, erkennen=dlive_tools.direct_action_for_request, uebersicht=_mail_uebersicht,
        strukturiert=_mail_strukturiert),
    code_laden=lambda: secret_store(Data_Pfad).get(_MAIL_CODE_SCHLUESSEL),
    code_speichern=lambda code: secret_store(Data_Pfad).set(_MAIL_CODE_SCHLUESSEL, code),
    erlaubt=lambda: _seite_erlaubt("Kommunikation"),
)
mail_auftrags_steuerung.starten()          # nur wenn eingeschaltet: erste Prüfung 20 s nach dem Start

# Kommunikationszentrum: Postfach (eigenes IMAP-/SMTP-Konto, E34 Paket D), Outlook und Teams
# (Microsoft Graph) plus das bisherige IMAP-Modul mit den "[DLive]"-Befehlsmails.
from src.application.services.microsoft_dienst import MicrosoftDienst
from ui.kommunikation import KommunikationsZentrum

microsoft_dienst = MicrosoftDienst(Data_Pfad)


def _mail_zu_todo(vorschlag):
    """Legt ein ToDo aus einem Mail-Vorschlag an (der Nutzer hat im Dialog bestätigt)."""
    ergebnis = dlive_tools.tool_create_todo(
        titel=vorschlag["titel"], beschreibung=vorschlag.get("beschreibung", ""),
        prioritaet=vorschlag.get("prioritaet", "Mittel"), datum=vorschlag.get("datum", ""),
    )
    todoseite_laden()
    uptade_progressbar()
    return f"ToDo angelegt: {vorschlag['titel']}" if ergebnis else "ToDo angelegt."


def _mail_zu_termin(vorschlag):
    """Legt einen Termin im DLive-Kalender an (der Nutzer hat im Dialog bestätigt)."""
    termin = dlive_tools.tool_create_calendar_event(
        titel=vorschlag["titel"], datum=vorschlag["datum"], startzeit=vorschlag.get("uhrzeit", ""),
        beschreibung="Aus einer E-Mail übernommen.",
    )
    return f"Termin angelegt: {termin['titel']} am {termin['wochentag']}, {termin['datum']}"


# Passwortmanager (E34 Paket E): ein verschlüsselter Tresor je Konto im Datenordner. Andere Bereiche bekommen
# nur, was der Nutzer nach dem Entsperren selbst auswählt; Jarvis hat keinen Zugriff.
from src.infrastructure.security.tresor import Tresor

passwort_tresor = Tresor(Data_Pfad / "Passwortmanager")


def _tresor_auswahl(eltern, uebernehmen):
    from ui.passwortmanager import TresorAuswahl
    return TresorAuswahl(eltern, passwort_tresor, uebernehmen,
                         zweck="Eintrag für dein Mailkonto wählen – Adresse und Passwort werden ins Formular übernommen.")


def _mail_befehle_ansicht(eltern):
    from ui.kommunikation import BefehleAnsicht
    return BefehleAnsicht(
        eltern, processor=mail_processor, store=secret_store(Data_Pfad), farbe_karte=FARBE_SIDEBAR,
        config_laden=_mail_config_laden, tresor_auswahl=_tresor_auswahl,
        dashboard_fabrik=lambda rahmen: MailDashboard(
            rahmen, mail_auftrags_steuerung, jarvis_oeffnen=_mail_an_jarvis,
            farbe_hintergrund=FARBE_HINTERGRUND, farbe_sidebar=FARBE_SIDEBAR,
        ),
    )


def _mail_postfach_ansicht(eltern):
    from ui.postfach import PostfachAnsicht
    return PostfachAnsicht(eltern, config_laden=_mail_config_laden, farbe_karte=FARBE_SIDEBAR)


kommunikation = KommunikationsZentrum(
    mail_frame, dienst=microsoft_dienst, ki=get_local_ai_manager(),
    farbe_hintergrund=FARBE_HINTERGRUND, farbe_karte=FARBE_SIDEBAR,
    todo_anlegen=_mail_zu_todo, termin_anlegen=_mail_zu_termin,
    befehle_ansicht=_mail_befehle_ansicht, postfach_ansicht=_mail_postfach_ansicht,
)
kommunikation.grid(row=0, column=0, sticky="nsew")
mail_dashboard = kommunikation.seite("DLive-Befehle").dashboard
mail_frame.grid_rowconfigure(0, weight=1)
mail_frame.grid_columnconfigure(0, weight=1)

    #Passwörter frame (Passwortmanager)
from ui.passwortmanager import PasswortManagerAnsicht

passwort_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
passwort_frame.grid(row=2, column=1, sticky="nsew", padx=10)
passwort_frame.grid_forget()
passwortmanager = PasswortManagerAnsicht(passwort_frame, tresor=passwort_tresor, farbe_karte=FARBE_SIDEBAR,
                                         farbe_hintergrund=FARBE_HINTERGRUND)
passwortmanager.grid(row=0, column=0, sticky="nsew")
passwort_frame.grid_rowconfigure(0, weight=1)
passwort_frame.grid_columnconfigure(0, weight=1)

    #Startseite „Heute“ (E37 F2): die Zentrale – über START im Intro und „Start“ in der Seitenleiste
from Dashboards.BesteSchule.notenverlauf import Notenverlauf
from src.application.services import tagesuebersicht
from ui.startseite import MailStand, StartseiteAnsicht

startseite_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
startseite_frame.grid(row=2, column=1, sticky="nsew", padx=10)
startseite_frame.grid_forget()
startseite_frame.grid_rowconfigure(0, weight=1)
startseite_frame.grid_columnconfigure(0, weight=1)


def _startseite_daten():
    """Nur lokale Daten des angemeldeten Kontos (Aufgaben, Termine, Lernpläne, Hobbys, Noten)."""
    return tagesuebersicht.erstellen(todo_service=todo_service, kalender_manager=kalender_manager,
                                     lernplan_karten=lernplan_karten, hobby_karten=hobby_cards,
                                     notenverlauf=Notenverlauf(Data_Pfad))


def _startseite_aufgabe_erledigen(todo_id):
    todo_service.set_status(todo_id, "erledigt")
    for nachziehen in (todoseite_laden, uptade_progressbar, kalender_dashboard.aktualisieren):
        try:
            nachziehen()
        except Exception:
            logging.getLogger(__name__).exception("Ansicht nach erledigter Aufgabe nicht aktualisiert")


def _startseite_mail_holen():
    """Nur mit eingerichtetem Postfach, im Hintergrund: ungelesene der neuesten 30 Nachrichten (nur lesend, PEEK)."""
    from mail.postfach import Postfach, PostfachFehler
    try:
        koepfe = Postfach(_mail_config_laden()).nachrichten("INBOX", 30)
    except PostfachFehler:
        raise                                       # verständliche Meldung des Postfachs
    except Exception as exc:
        raise RuntimeError("Das Postfach ist gerade nicht erreichbar.") from exc
    ungelesen = [k for k in koepfe if not k.gelesen]
    return MailStand(ungelesen=len(ungelesen), neueste=[(k.absender_kurz, k.betreff) for k in ungelesen[:3]])


def _startseite_outlook_termine():
    """Nur mit verbundenem Microsoft-Konto, im Hintergrund: Outlook-Termine der nächsten 7 Tage (Teams markiert)."""
    from src.infrastructure.microsoft.auth import MicrosoftAuthFehler
    from src.infrastructure.microsoft.graph_client import GraphFehler
    heute = date.today()
    try:
        termine = microsoft_dienst.kalender.termine(heute, heute + timedelta(days=7), anzahl=50)
    except (GraphFehler, MicrosoftAuthFehler):
        raise
    except Exception as exc:
        raise RuntimeError("Outlook ist gerade nicht erreichbar.") from exc
    return [tagesuebersicht.Termin(titel=t.betreff or "Ohne Titel", tag=t.start.date() if t.start else heute,
                                   uhrzeit="" if t.ganztaegig or not t.start else f"{t.start:%H:%M}",
                                   quelle="teams" if t.online else "outlook")
            for t in termine]


def _startseite_passwoerter():
    if not passwort_tresor.vorhanden:
        return "Noch kein Tresor eingerichtet."
    anzahl = passwort_tresor.anzahl
    return "Tresor gesperrt." if anzahl is None else f"Tresor entsperrt · {anzahl} Einträge"


def _seite(name):
    befehl = _seiten_befehle.get(name)
    if befehl is not None:
        befehl()


def _seite_erlaubt(name):
    """Wie die Seitenleiste: Bereiche mit Recht (Kommunikation, Jarvis) nur, wenn die Rolle des Kontos sie darf."""
    return name not in SEITEN_RECHTE or SITZUNG.darf(SEITEN_RECHTE[name])


def _startseite_neue_aufgabe():
    def anlegen(titel, datum, beschreibung):
        try:
            todo_service.add_todo(ToDoDTO(titel=titel, datum=datum, beschreibung=beschreibung))
        except Exception as e:
            logging.getLogger(__name__).exception("Aufgabe von der Startseite nicht angelegt")
            return f"Die Aufgabe konnte nicht angelegt werden: {e}"
        for nachziehen in (todoseite_laden, uptade_progressbar, kalender_dashboard.aktualisieren, startseite.aktualisieren):
            try:
                nachziehen()
            except Exception:
                logging.getLogger(__name__).exception("Ansicht nach neuer Aufgabe nicht aktualisiert")
        return None
    return chat_ui.ToDoAusChat(window, "", "", anlegen, _datum_aus_eingabe, titel="Neue Aufgabe")


def _startseite_termin_neu():
    _seite("Kalender")
    kalender_dashboard._popup_neuer_termin(datum=date.today())


def _startseite_notiz_neu():
    _seite("Notizen")
    neue_notiz()


def _startseite_postfach():
    _seite("Kommunikation")
    if "Postfach" in kommunikation._seiten:
        kommunikation.zeige("Postfach")


_startseite_aktionen = {
    "aufgabe_neu": _startseite_neue_aufgabe, "termin_neu": _startseite_termin_neu, "notiz_neu": _startseite_notiz_neu,
    "passwoerter": lambda: _seite("Passwörter"), "aufgaben": lambda: _seite("Todo"),
    "kalender": lambda: _seite("Kalender"), "lernplaner": lambda: _seite("Lernplaner"),
    "lernplan_oeffnen": lambda plan: lernplan_oeffnen(plan), "schule": lambda: _seite("Schule"),
    "hobbys": lambda: _seite("Hobbytracker"),
}
if _seite_erlaubt("Jarvis"):
    _startseite_aktionen["jarvis"] = lambda: _seite("Jarvis")
if _seite_erlaubt("Kommunikation"):
    _startseite_aktionen.update(postfach=_startseite_postfach, kommunikation=lambda: _seite("Kommunikation"))

startseite = StartseiteAnsicht(
    startseite_frame, name=BENUTZER.name if SITZUNG.mehrbenutzer else "", daten_holen=_startseite_daten,
    aufgabe_erledigen=_startseite_aufgabe_erledigen, aktionen=_startseite_aktionen,
    kommunikation_erlaubt=_seite_erlaubt("Kommunikation"),
    mail_eingerichtet=lambda: _mail_config_laden().ist_konfiguriert, mail_holen=_startseite_mail_holen,
    extern_verbunden=lambda: bool(microsoft_dienst.konfig.eingerichtet and microsoft_dienst.auth.angemeldet),
    termine_extern_holen=_startseite_outlook_termine, passwort_stand=_startseite_passwoerter,
    farbe_karte=FARBE_SIDEBAR, farbe_hintergrund=FARBE_HINTERGRUND,
)
startseite.grid(row=0, column=0, sticky="nsew")


def _startseite_oeffnen():
    app.show_frame(startseite_frame)
    startseite.aktualisieren()
    #Hobbytracker frame
#Hobbytracker frame

# ---- Hilfsfunktionen: sichere Dateinamen + Kollisionsbehandlung ----
UNGUELTIGE_DATEIZEICHEN = r'\/:*?"<>|'


def _hobby_dateiname_sicher(hobbyname: str) -> str:
    """Wandelt einen Hobbynamen in einen dateisystem-sicheren Namen um."""
    name = hobbyname.strip() or "Ohne Namen"
    for zeichen in UNGUELTIGE_DATEIZEICHEN:
        name = name.replace(zeichen, "_")
    return name


def _hobby_datei_nach_id(karten_id: str):
    """Sucht die JSON-Datei eines Hobbys anhand seiner eindeutigen ID."""
    if not karten_id:
        return None
    for datei in HOBBY_ORDNER.glob("*.json"):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if daten.get("id") == karten_id:
            return datei
    return None


def _freier_hobby_dateipfad(hobbyname: str, karten_id: str):
    """
    Ermittelt den Dateipfad für ein Hobby unter seinem Namen. Gehört eine
    bereits vorhandene gleichnamige Datei demselben Hobby (gleiche ID),
    wird sie wiederverwendet. Gehört sie einem anderen Hobby, wird ein
    Zähler angehängt, bis ein freier Name gefunden ist.
    """
    basis_name = _hobby_dateiname_sicher(hobbyname)
    pfad = HOBBY_ORDNER / f"{basis_name}.json"
    zaehler = 2
    while pfad.exists():
        try:
            with pfad.open("r", encoding="utf-8") as f:
                vorhandene_daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            vorhandene_daten = {}
        if vorhandene_daten.get("id") == karten_id:
            return pfad
        pfad = HOBBY_ORDNER / f"{basis_name} ({zaehler}).json"
        zaehler += 1
    return pfad


def hobby_speichern(hobby):
    """
    Speichert ein Hobby als JSON unter seinem Namen. War das Hobby vorher
    unter einem anderen Namen gespeichert (z. B. nach Umbenennung in den
    Einstellungen), wird die alte Datei entfernt - keine Karteileichen.
    """
    alte_datei = _hobby_datei_nach_id(hobby.id)
    neuer_pfad = _freier_hobby_dateipfad(hobby.hobbyname, hobby.id)

    with neuer_pfad.open("w", encoding="utf-8") as f:
        json.dump(hobby.to_dict(), f, indent=4, ensure_ascii=False)

    if alte_datei is not None and alte_datei != neuer_pfad and alte_datei.exists():
        alte_datei.unlink()


def hobby_loeschen(hobby):

    datei = _hobby_datei_nach_id(hobby.id)

    if datei and datei.exists():
        datei.unlink()

    if hobby in hobby_cards:
        hobby_cards.remove(hobby)

    hobby.destroy()
    hobby_grid_layout.neu_anordnen(hobby_cards)


def hobby_speichern_und_aktualisieren(hobby):
    """Speichert ein Hobby und hält die Kachel-Ansicht synchron (für Aufrufe aus dem HobbyDashboard)."""
    hobby_speichern(hobby)
    hobbys_laden()


def hobby_oeffnen(hobby):
    app.show_frame(hobby_dashboard_frame)
    hobby_dashboard_frame.laden(hobby)


def hobby_loeschen_und_zurueck(hobby):
    """Für den Löschen-Button IM Dashboard: löschen und zur Übersicht zurück."""
    hobby_loeschen(hobby)
    app.show_frame(hobbytracker_frame)


class HobbyGridLayout:
    """
    Einzige Aufgabe: die Steam/Spotify-artige Kachel-Anordnung der
    HobbyCards mit automatischem Zeilenumbruch. Kennt keine Hobby-Daten,
    ordnet nur die übergebenen Widgets an - wird von Hinzufügen, Löschen,
    Laden UND der Suche gemeinsam genutzt (keine doppelte Grid-Logik).
    """

    def __init__(self, container: ctk.CTkScrollableFrame, spalten: int = 3):
        self.container = container
        self.spalten = spalten
        for spalte in range(self.spalten):
            self.container.grid_columnconfigure(spalte, weight=1, uniform="hobby_spalte")

    def neu_anordnen(self, karten: list):
        """Positioniert die übergebenen Karten (in dieser Reihenfolge) im Grid."""
        for index, karte in enumerate(karten):
            zeile = index // self.spalten
            spalte = index % self.spalten
            karte.grid(row=zeile, column=spalte, padx=12, pady=12, sticky="nsew")


hobbytracker_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
hobbytracker_frame.grid(row=2, column=1, sticky="nsew", padx=10)
hobbytracker_frame.grid_forget()
hobbytracker_frame.grid_rowconfigure(1, weight=0)
hobbytracker_frame.grid_columnconfigure(0, weight=1)

hobbytracker_dasboard_headframe = ctk.CTkFrame(hobbytracker_frame, fg_color=FARBE_HINTERGRUND)
hobbytracker_dasboard_headframe.grid(row=0, column=0, pady=20, sticky="we")

hobbytracker_dasboard_begrueßung = ctk.CTkLabel(hobbytracker_dasboard_headframe, text="Dein HobbyTracker Bereich", text_color="black", font=ctk.CTkFont("Candara", 28, "bold"))
hobbytracker_dasboard_begrueßung.grid(row=0, column=0, padx=100)

hobbytracker_dasboard_suche = ctk.CTkEntry(hobbytracker_dasboard_headframe, placeholder_text="Dein Hobby Suchen")
hobbytracker_dasboard_suche.grid(row=0, column=1, padx=100)



hobbytracker_dasboard_hobbyframe = ctk.CTkFrame(hobbytracker_frame, fg_color="#94a892", height=600)
hobbytracker_dasboard_hobbyframe.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
hobbytracker_dasboard_hobbyframe.grid_propagate(False)
hobbytracker_dasboard_hobbyframe.grid_columnconfigure(0, weight=1)

hobbytrackerkard_frame_dasboard = ctk.CTkScrollableFrame(hobbytracker_dasboard_hobbyframe, fg_color="grey", height=600)
hobbytrackerkard_frame_dasboard.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
hobby_cards = []
hobby_grid_layout = HobbyGridLayout(hobbytrackerkard_frame_dasboard, spalten=3)


def _hobby_suche_aktualisieren(event=None):
    suchbegriff = hobbytracker_dasboard_suche.get().strip().lower()
    if not suchbegriff:
        anzeige_reihenfolge = list(hobby_cards)
    else:
        treffer = [h for h in hobby_cards if suchbegriff in h.hobbyname.lower()]
        rest = [h for h in hobby_cards if h not in treffer]
        anzeige_reihenfolge = treffer + rest
    hobby_grid_layout.neu_anordnen(anzeige_reihenfolge)


hobbytracker_dasboard_suche.bind("<KeyRelease>", _hobby_suche_aktualisieren)


def popup_neues_hobby():
    popup = ctk.CTkToplevel(window)
    popup.title("Neues Hobby hinzufügen")
    popup.geometry("400x300")

    label = ctk.CTkLabel(popup, text="Gib den Namen deines neuen Hobbys ein:")
    label.pack(pady=10)

    name_entry = ctk.CTkEntry(popup, placeholder_text="Hobbyname")
    name_entry.pack(pady=5, padx=10, fill="x")
    name_definition_entry = ctk.CTkEntry(popup, placeholder_text="Hobbydefinition")
    name_definition_entry.pack(pady=5, padx=10, fill="x")
    ziele_entry = ctk.CTkEntry(popup, placeholder_text="Hobbyziele")
    ziele_entry.pack(pady=5, padx=10, fill="x")
    warum_begonnen_entry = ctk.CTkEntry(popup, placeholder_text="Warum hast du dieses Hobby begonnen?")
    warum_begonnen_entry.pack(pady=5, padx=10, fill="x")

    def hobby_hinzufuegen():
        hobby_name = name_entry.get().strip()
        if not hobby_name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Hobbynamen ein.")
            return

        neues_hobby = HobbyCard(
            master=hobbytrackerkard_frame_dasboard,
            hobbyname=hobby_name,
            definition=name_definition_entry.get().strip(),
            ziele=ziele_entry.get().strip(),
            warum_begonnen=warum_begonnen_entry.get().strip(),
            on_delete=hobby_loeschen,
            on_open=hobby_oeffnen,
        )

        hobby_cards.append(neues_hobby)
        hobby_grid_layout.neu_anordnen(hobby_cards)
        hobby_speichern(neues_hobby)

        messagebox.showinfo("Erfolg", f"Hobby '{hobby_name}' wurde hinzugefügt!")
        popup.destroy()

    button = ctk.CTkButton(popup, text="Hinzufügen", command=hobby_hinzufuegen)
    button.pack(pady=10)
hobbytracker_dasboard_neues_hobby_button = ctk.CTkButton(hobbytracker_dasboard_headframe, text="+ Neues Hobby", command=popup_neues_hobby)
hobbytracker_dasboard_neues_hobby_button.grid(row=0, column=2, padx=100)
hobby_dashboard_unten_frame = ctk.CTkFrame(hobbytracker_frame, fg_color=FARBE_HINTERGRUND)
hobby_dashboard_unten_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))
def _hobby_statistik_neu_berechnen():
    """Füllt den unteren Bereich des Hobbytracker-Dashboards mit vier
    Kennzahlen-Kacheln. Wird am Ende von hobbys_laden() aufgerufen, damit
    die Zahlen nach jedem Hinzufügen/Löschen/Training-Eintrag stimmen."""
    for widget in hobby_dashboard_unten_frame.winfo_children():
        widget.destroy()

    anzahl_hobbys = len(hobby_cards)
    gesamt_einheiten = sum(len(h.training_log) for h in hobby_cards)
    gesamt_minuten = sum(e.get("dauer_minuten", 0) for h in hobby_cards for e in h.training_log)
    aktivstes = max(hobby_cards, key=lambda h: len(h.training_log), default=None)
    aktivstes_text = aktivstes.hobbyname if aktivstes and aktivstes.training_log else "–"

    werte = [
        ("Hobbys insgesamt", str(anzahl_hobbys)),
        ("Trainingseinheiten", str(gesamt_einheiten)),
        ("Trainingszeit gesamt", f"{gesamt_minuten // 60} h {gesamt_minuten % 60} min"),
        ("Aktivstes Hobby", aktivstes_text),
    ]

    hobby_dashboard_unten_frame.grid_columnconfigure(tuple(range(len(werte))), weight=1)

    for spalte, (beschriftung, wert) in enumerate(werte):
        kachel = ctk.CTkFrame(hobby_dashboard_unten_frame, fg_color=FARBE_SIDEBAR, corner_radius=10)
        kachel.grid(row=0, column=spalte, sticky="nsew", padx=8, pady=8)
        ctk.CTkLabel(kachel, text=beschriftung, text_color="white",
                     font=ctk.CTkFont("Candara", size=13)).pack(padx=12, pady=(10, 0))
        ctk.CTkLabel(kachel, text=wert, text_color="white",
                     font=ctk.CTkFont("Candara", size=20, weight="bold")).pack(padx=12, pady=(0, 10))

def hobbys_laden():
    """
    Lädt alle gespeicherten Hobbys neu. Kann beliebig oft aufgerufen werden
    (z. B. nach Änderungen im HobbyDashboard) - bestehende Kacheln werden
    vorher entfernt, damit keine Duplikate entstehen.
    """
    for karte in hobby_cards:
        karte.destroy()
    hobby_cards.clear()

    for datei in sorted(HOBBY_ORDNER.glob("*.json")):
        with open(datei, "r", encoding="utf-8") as f:
            daten = json.load(f)

        karte = HobbyCard.from_dict(
            master=hobbytrackerkard_frame_dasboard,
            daten=daten,
            on_delete=hobby_loeschen,
            on_open=hobby_oeffnen,
        )
        hobby_cards.append(karte)

    hobby_grid_layout.neu_anordnen(hobby_cards)
    _hobby_statistik_neu_berechnen()


hobby_dashboard_frame = HobbyDashboard(
    window,
    hobby_ordner=HOBBY_ORDNER,
    on_speichern=hobby_speichern_und_aktualisieren,
    on_loeschen=hobby_loeschen_und_zurueck,
    zurueck_callback=lambda: app.show_frame(hobbytracker_frame),
    fg_color_bg=FARBE_HINTERGRUND,
    fg_color_sb=FARBE_SIDEBAR,
    corner_radius=0, height=800, width=1200,
)
hobby_dashboard_frame.grid(row=2, column=1, sticky="nsew", padx=10)
hobby_dashboard_frame.grid_forget()
    #Lernplaner frame
#Lernplaner frame

def _freier_lernplan_dateipfad(name: str, karten_id: str):
    """Gleiche Kollisions-Logik wie bei Hobbys (siehe _freier_hobby_dateipfad)."""
    basis_name = name.strip() or "Ohne Namen"
    for zeichen in UNGUELTIGE_DATEIZEICHEN:
        basis_name = basis_name.replace(zeichen, "_")
    pfad = LERNPLAN_ORDNER / f"{basis_name}.json"
    zaehler = 2
    while pfad.exists():
        try:
            with pfad.open("r", encoding="utf-8") as f:
                vorhandene_daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            vorhandene_daten = {}
        if vorhandene_daten.get("id") == karten_id:
            return pfad
        pfad = LERNPLAN_ORDNER / f"{basis_name} ({zaehler}).json"
        zaehler += 1
    return pfad


def _lernplan_datei_nach_id(karten_id: str):
    if not karten_id:
        return None
    for datei in LERNPLAN_ORDNER.glob("*.json"):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if daten.get("id") == karten_id:
            return datei
    return None


def lernplan_speichern(plan):
    alte_datei = _lernplan_datei_nach_id(plan.id)
    neuer_pfad = _freier_lernplan_dateipfad(plan.lernplanname, plan.id)
    with neuer_pfad.open("w", encoding="utf-8") as f:
        json.dump(plan.to_dict(), f, indent=4, ensure_ascii=False)
    if alte_datei is not None and alte_datei != neuer_pfad and alte_datei.exists():
        alte_datei.unlink()


def lernplan_loeschen(plan):
    datei = _lernplan_datei_nach_id(plan.id)
    if datei is not None and datei.exists():
        datei.unlink()
    if plan in lernplan_karten:
        lernplan_karten.remove(plan)
    plan.destroy()
    lernplan_grid_layout.neu_anordnen(lernplan_karten)


def lernplan_speichern_und_aktualisieren(plan):
    lernplan_speichern(plan)
    lernplaene_laden()


def lernplan_oeffnen(plan):
    app.show_frame(lernplan_dashboard_frame)
    lernplan_dashboard_frame.laden(plan)


def lernplan_loeschen_und_zurueck(plan):
    lernplan_loeschen(plan)
    app.show_frame(lernplaner_frame)

def _freier_schuleprojekt_dateipfad(name: str, karten_id: str):
    basis_name = name.strip() or "Ohne Namen"
    for zeichen in UNGUELTIGE_DATEIZEICHEN:
        basis_name = basis_name.replace(zeichen, "_")
    pfad = SCHULE_PROJEKTE_ORDNER / f"{basis_name}.json"
    zaehler = 2
    while pfad.exists():
        try:
            with pfad.open("r", encoding="utf-8") as f:
                vorhandene_daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            vorhandene_daten = {}
        if vorhandene_daten.get("id") == karten_id:
            return pfad
        pfad = SCHULE_PROJEKTE_ORDNER / f"{basis_name} ({zaehler}).json"
        zaehler += 1
    return pfad

def _schuleprojekt_datei_nach_id(karten_id: str):
    if not karten_id: return None
    for datei in SCHULE_PROJEKTE_ORDNER.glob("*.json"):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if daten.get("id") == karten_id:
            return datei
    return None

def schule_speichern(projekt):
    alte_datei = _schuleprojekt_datei_nach_id(projekt.id)
    neuer_pfad = _freier_schuleprojekt_dateipfad(projekt.projektname, projekt.id)
    with neuer_pfad.open("w", encoding="utf-8") as f:
        json.dump(projekt.to_dict(), f, indent=4, ensure_ascii=False)
    if alte_datei is not None and alte_datei != neuer_pfad and alte_datei.exists():
        alte_datei.unlink()

def schule_loeschen(projekt):
    datei = _schuleprojekt_datei_nach_id(projekt.id)
    if datei is not None and datei.exists():
        datei.unlink()
    if projekt in schule_projekte:
        schule_projekte.remove(projekt)
    projekt.destroy()
    schule_grid_layout.neu_anordnen(schule_projekte)

def schule_speichern_und_aktualisieren(projekt):
    schule_speichern(projekt)
    schule_projekte_laden()

def schule_oeffnen(projekt):
    app.show_frame(schule_dashboard_frame)
    schule_dashboard_frame.laden(projekt)

def schule_loeschen_und_zurueck(projekt):
    schule_loeschen(projekt)
    app.show_frame(schule_frame)


lernplaner_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
lernplaner_frame.grid(row=2, column=1, sticky="nsew", padx=10)
lernplaner_frame.grid_forget()
lernplaner_frame.grid_rowconfigure(1, weight=0)
lernplaner_frame.grid_columnconfigure(0, weight=1)

lernplaner_headframe = ctk.CTkFrame(lernplaner_frame, fg_color=FARBE_HINTERGRUND)
lernplaner_headframe.grid(row=0, column=0, pady=20, sticky="we")

ctk.CTkLabel(
    lernplaner_headframe, text="Dein Lernplaner", text_color="black",
    font=ctk.CTkFont("Candara", 28, "bold")
).grid(row=0, column=0, padx=100)

lernplaner_suche = ctk.CTkEntry(lernplaner_headframe, placeholder_text="Lernplan suchen")
lernplaner_suche.grid(row=0, column=1, padx=100)

lernplaner_hobbyframe = ctk.CTkFrame(lernplaner_frame, fg_color="#94a892", height=260)
lernplaner_hobbyframe.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
lernplaner_hobbyframe.grid_propagate(False)
lernplaner_hobbyframe.grid_columnconfigure(0, weight=1)

lernplankarten_frame_dasboard = ctk.CTkScrollableFrame(lernplaner_hobbyframe, fg_color="grey", height=260)
lernplankarten_frame_dasboard.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)

lernplan_karten = []
lernplan_grid_layout = HobbyGridLayout(lernplankarten_frame_dasboard, spalten=3)


def _lernplaner_suche_aktualisieren(event=None):
    suchbegriff = lernplaner_suche.get().strip().lower()
    if not suchbegriff:
        anzeige_reihenfolge = list(lernplan_karten)
    else:
        treffer = [p for p in lernplan_karten if suchbegriff in p.lernplanname.lower()]
        rest = [p for p in lernplan_karten if p not in treffer]
        anzeige_reihenfolge = treffer + rest
    lernplan_grid_layout.neu_anordnen(anzeige_reihenfolge)


lernplaner_suche.bind("<KeyRelease>", _lernplaner_suche_aktualisieren)


def popup_neuer_lernplan():
    popup = ctk.CTkToplevel(window)
    popup.title("Neuen Lernplan anlegen")
    popup.geometry("400x260")

    ctk.CTkLabel(popup, text="Name des Lernplans:").pack(pady=10)
    name_entry = ctk.CTkEntry(popup, placeholder_text="z. B. Abitur Mathe")
    name_entry.pack(pady=5, padx=10, fill="x")
    fach_entry = ctk.CTkEntry(popup, placeholder_text="Fach (optional)")
    fach_entry.pack(pady=5, padx=10, fill="x")
    thema_entry = ctk.CTkEntry(popup, placeholder_text="Aktuelles Thema (optional)")
    thema_entry.pack(pady=5, padx=10, fill="x")

    def hinzufuegen():
        name = name_entry.get().strip()
        if not name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Namen ein.")
            return

        neuer_plan = LernplanCard(
            master=lernplankarten_frame_dasboard,
            lernplanname=name,
            aktuelles_fach=fach_entry.get().strip(),
            aktuelles_thema=thema_entry.get().strip(),
            fortschritt_prozent=0,
            on_delete=lernplan_loeschen,
            on_open=lernplan_oeffnen,
        )

        lernplan_karten.append(neuer_plan)
        lernplan_grid_layout.neu_anordnen(lernplan_karten)
        lernplan_speichern(neuer_plan)

        messagebox.showinfo("Erstellt", f"Lernplan '{name}' wurde angelegt.")
        popup.destroy()

    ctk.CTkButton(popup, text="Anlegen", command=hinzufuegen).pack(pady=15)


lernplaner_neuer_button = ctk.CTkButton(lernplaner_headframe, text="Neuen Lernplan anlegen", command=popup_neuer_lernplan)
lernplaner_neuer_button.grid(row=0, column=2, sticky="e")


def lernplan_importieren(pfad=None):
    """Strukturierten Lernplan („DLive-Lernplan“-Datei: Module, Ziele, Voraussetzungen, Schritte, Videos) in DIESES
    Konto übernehmen (E37 F3). Es entsteht immer ein neuer Plan im Datenordner des angemeldeten Kontos."""
    from src.application.services import lernplan_import
    pfad = pfad or filedialog.askopenfilename(
        title="Lernplan importieren", filetypes=[("DLive-Lernplan", "*.json"), ("Alle Dateien", "*.*")])
    if not pfad:
        return None
    try:
        daten = lernplan_import.lesen(Path(pfad))
    except lernplan_import.LernplanImportFehler as fehler:
        messagebox.showerror("Lernplan importieren", str(fehler))
        return None
    videos = sum(len(m["videos"]) for m in daten["module"])
    if not messagebox.askyesno(
            "Lernplan importieren",
            f"„{daten['name']}“ mit {len(daten['module'])} Modulen und {videos} Videos/Links in dein Konto übernehmen?"
            "\n\nEs entsteht ein neuer Lernplan; vorhandene Pläne bleiben unverändert."):
        return None
    try:
        karte = lernplan_import.importieren(daten, LERNPLAN_ORDNER)
    except (lernplan_import.LernplanImportFehler, OSError) as fehler:
        messagebox.showerror("Lernplan importieren", f"Import fehlgeschlagen: {fehler}")
        return None
    neuer_plan = LernplanCard.from_dict(master=lernplankarten_frame_dasboard, daten=karte,
                                        on_delete=lernplan_loeschen, on_open=lernplan_oeffnen)
    lernplan_karten.append(neuer_plan)
    lernplan_grid_layout.neu_anordnen(lernplan_karten)
    ui_theme.nachfaerben(lernplankarten_frame_dasboard)
    messagebox.showinfo("Lernplan importiert", f"„{karte['lernplanname']}“ ist angelegt – Module, Schritte und Videos "
                                               "findest du nach dem Öffnen unter „Schritte“ und „Videos“.")
    return neuer_plan


lernplaner_import_button = ctk.CTkButton(lernplaner_headframe, text="Lernplan importieren …", command=lernplan_importieren)
lernplaner_import_button.grid(row=0, column=3, sticky="e", padx=(10, 0))


def lernplaene_laden():
    for karte in lernplan_karten:
        karte.destroy()
    lernplan_karten.clear()

    for datei in sorted(LERNPLAN_ORDNER.glob("*.json")):
        with open(datei, "r", encoding="utf-8") as f:
            daten = json.load(f)

        karte = LernplanCard.from_dict(
            master=lernplankarten_frame_dasboard,
            daten=daten,
            on_delete=lernplan_loeschen,
            on_open=lernplan_oeffnen,
        )
        lernplan_karten.append(karte)

    lernplan_grid_layout.neu_anordnen(lernplan_karten)


lernplan_dashboard_frame = LernplanDashboard(
    window,
    on_speichern=lernplan_speichern_und_aktualisieren,
    on_loeschen=lernplan_loeschen_und_zurueck,
    zurueck_callback=lambda: app.show_frame(lernplaner_frame),
    fg_color_bg=FARBE_HINTERGRUND,
    fg_color_sb=FARBE_SIDEBAR,
    corner_radius=0, height=800, width=1200,
)
lernplan_dashboard_frame.grid(row=2, column=1, sticky="nsew", padx=10)
lernplan_dashboard_frame.grid_forget()


    #jarvis frame
def ordner_erstellen():
    jarvis_root = Data_Pfad / "Jarvis_Ordner"
    jarvis_root.mkdir(exist_ok=True)

    # Popup-Fenster
    popup = ctk.CTkToplevel(window)
    popup.title("Neuen Ordner erstellen")
    popup.geometry("300x150")

    label = ctk.CTkLabel(
        popup,
        text="Name für den neuen Ordner:",
        font=ctk.CTkFont("Candara", 14)
    )
    label.pack(pady=10)

    entry = ctk.CTkEntry(popup, placeholder_text="z.B. Schule, Arbeit, Privat")
    entry.pack(pady=5, padx=10, fill="x")

    def erstellen():
        name = entry.get().strip()
        if not name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Ordnernamen ein.")
            return
        if chat_organisation.ist_reserviert(name):
            messagebox.showwarning("Ungültiger Name", f"„{chat_organisation.PAPIERKORB}“ ist für gelöschte Chats reserviert.")
            return

        # Keine Schrägstriche / ungültigen Zeichen im Ordnernamen
        if any(c in name for c in r"\/:*?\"<>|"):
            messagebox.showerror(
                "Ungültiger Name",
                "Der Ordnername darf keine der folgenden Zeichen enthalten:\n"
                r"\ / : * ? \" < > |"
            )
            return

        ordner_pfad = jarvis_root / name

        if ordner_pfad.exists():
            messagebox.showinfo("Info", "Dieser Ordner existiert bereits.")
            return

        try:
            ordner_pfad.mkdir(parents=True, exist_ok=True)
            messagebox.showinfo("Erstellt", f"Ordner wurde erstellt:\n{ordner_pfad}")
            popup.destroy()
        except Exception as e:
            messagebox.showerror("Fehler beim Erstellen", str(e))

    button = ctk.CTkButton(popup, text="Erstellen", command=erstellen)
    button.pack(pady=10)
def neuer_chat():
    global chat_meta, current_chat_file
    chat_meta = {
        "titel": "",
        "ordner": "Allgemein",
        "modell": "gemma4",
        "favorit": False,
        "angepinnt": False,
        "direkter_chat": []
    }
    current_chat_file = None
    jarvis_gespraechskontext.zuruecksetzen()
    _chat_knoepfe_aktualisieren()

    jarvis_chat_ueberschrift.delete(0, tk.END)
    jarvis_chatverlauf.delete("1.0", tk.END)

def chat_loeschen():
    global current_chat_file
    if current_chat_file is None or not current_chat_file.exists():
        messagebox.showinfo("Info", "Kein gespeicherter Chat ausgewählt.")
        return

    # F16 Element 8 (11.12.2026): nicht mehr endgültig – der Chat kommt in den Papierkorb und lässt sich dort
    # wiederherstellen; endgültig gelöscht wird nur dort nach Bestätigung.
    if not messagebox.askyesno("Löschen", f"Diesen Chat in den Papierkorb verschieben?\n„{current_chat_file.stem}“\n\n"
                                          "Über „Papierkorb“ in der Seitenleiste kannst du ihn wiederherstellen."):
        return

    try:
        chat_organisation.in_papierkorb(current_chat_file, Data_Pfad / "Jarvis_Ordner")
        neuer_chat()
        messagebox.showinfo("Gelöscht", "Der Chat liegt jetzt im Papierkorb.")
    except Exception as e:
        messagebox.showerror("Fehler beim Löschen", f"Nichts gelöscht: {e}")


def popup_speichern_neu():
    Speichern_Neu_Fenster = ctk.CTkToplevel(window)
    begrueßung = ctk.CTkLabel(Speichern_Neu_Fenster, text="In welchen Ordner soll der Chat verschoben werden?")
    begrueßung.grid(row=0, column=0, pady=10, padx=10)

    ordnername_entry = ctk.CTkEntry(Speichern_Neu_Fenster, placeholder_text="Wie soll der Ordner heißen?")
    ordnername_entry.grid(row=1, column=0, sticky="we", padx=10)

    def fertsch_ordner_erstellen():
        ordner_name = ordnername_entry.get().strip()
        if not ordner_name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Ordnernamen ein.")
            return
        # F17: wie beim Anlegen eines Ordners – keine Pfadzeichen (vorher hätte „..“ außerhalb des Chat-Ordners gelandet).
        if any(zeichen in ordner_name for zeichen in r'\/:*?"<>|') or ordner_name.strip(" .") == "":
            messagebox.showwarning("Ungültiger Name", 'Der Ordnername darf keine der Zeichen \\ / : * ? " < > | enthalten.')
            return
        if chat_organisation.ist_reserviert(ordner_name):
            messagebox.showwarning("Ungültiger Name", f"„{chat_organisation.PAPIERKORB}“ ist für gelöschte Chats reserviert.")
            return

        neuer_ordner = Data_Pfad / "Jarvis_Ordner" / ordner_name
        neuer_ordner.mkdir(parents=True, exist_ok=True)

        alte_datei = current_chat_file
        chat_meta["ordner"] = ordner_name
        chat_speichern()

        # F17: nur löschen, wenn es physisch eine ANDERE Datei ist (reiner Textvergleich hätte unter Windows
        # bei abweichender Groß-/Kleinschreibung die gerade gespeicherte Datei gelöscht).
        if (alte_datei is not None and alte_datei.exists() and current_chat_file is not None
                and not chat_speicher.gleiche_datei(alte_datei, current_chat_file)):
            try:
                alte_datei.unlink()
            except Exception as e:
                messagebox.showerror("Fehler beim Verschieben", str(e))

        Speichern_Neu_Fenster.destroy()

    fertig_button = ctk.CTkButton(Speichern_Neu_Fenster, text="Fertsch", command=fertsch_ordner_erstellen)
    fertig_button.grid(row=2, column=0, pady=10)


jarvis_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
jarvis_frame.grid(row=2, column=1, sticky="nsew",padx=10)
jarvis_frame.grid_forget()
jarvis_frame.grid_rowconfigure(2,weight=1)
jarvis_frame.grid_columnconfigure(0, weight=1)

jarvis_topframe=ctk.CTkFrame(jarvis_frame,fg_color=FARBE_HINTERGRUND )
jarvis_topframe.grid(row=0, column=0, sticky="we",pady=10 )
jarvis_topframe.grid_columnconfigure(0, weight=1)

jarvis_begruesung=ctk.CTkLabel(jarvis_topframe, text="Hier ist dein eigener Jarvis:", text_color="black",
                                font=ctk.CTkFont("Candara", 28, "bold"), fg_color=FARBE_HINTERGRUND, )
jarvis_begruesung.grid(row=0, column=0, sticky="w", padx=10)



jarvis_suche=ctk.CTkEntry(jarvis_topframe,fg_color="grey", placeholder_text="Hier nach Mitschriften Suchen", width=400, height=30, border_width=2, corner_radius=10)
jarvis_suche.grid(row=1, column=0, pady=10, padx=4,sticky="ew" )

jarvis_chat_hinzufügen=ctk.CTkButton(jarvis_topframe,text="+ neuer Chat", fg_color=FARBE_SIDEBAR ,text_color=FARBE_TEXT, command=neuer_chat)
jarvis_chat_hinzufügen.grid(row=1,column=1, sticky="e", padx=8)

jarvis_dashboard_foto = _lade_ctk_bild(Assets_PFAD / "Jarvis_Dashboard.png", size=(96, 57))
jarvis_dashboard_label=ctk.CTkLabel(jarvis_topframe,text="", image=jarvis_dashboard_foto)
jarvis_dashboard_label.grid(row=0, column=2, rowspan=2, padx=10)

jarvis_unterer_bereich_frame=ctk.CTkFrame(jarvis_frame,fg_color=FARBE_HINTERGRUND)
jarvis_unterer_bereich_frame.grid(row=2,column=0,sticky="nsew")
jarvis_unterer_bereich_frame.grid_rowconfigure(2, weight=1)
jarvis_unterer_bereich_frame.grid_columnconfigure(1, weight=1)

jarvis_sidebar_frame=ctk.CTkFrame(jarvis_unterer_bereich_frame,fg_color=FARBE_SIDEBAR, height=600, width=100)
jarvis_sidebar_frame.grid(row=2,column=0,sticky="nsw",padx=5,)

jarvis_chatbereich_frame=ctk.CTkFrame(jarvis_unterer_bereich_frame,  )
jarvis_chatbereich_frame.grid(row=2,column=1, sticky="nswe",)
jarvis_chatbereich_frame.grid_columnconfigure(0, weight=1)
jarvis_chatbereich_frame.grid_rowconfigure(2, weight=1)

# Jarvis Thinking Panel (Action Log)
thinking_panel = ctk.CTkTextbox(jarvis_chatbereich_frame, width=770, height=120, fg_color="#2d2d2d", text_color="#aaaaaa", font=ctk.CTkFont("Consolas", size=12))
thinking_panel.grid(row=0, column=0, sticky="ew", padx=10, pady=(0, 10))
thinking_panel.insert("1.0", "Jarvis System bereit...\n")
thinking_panel.configure(state="disabled")

# Überschrift des Chats
jarvis_chat_ueberschrift = ctk.CTkEntry(jarvis_chatbereich_frame, placeholder_text="Überschrift des Chats")
jarvis_chat_ueberschrift.grid(row=1, column=0, sticky="ew", padx=10)

# Chatverlauf
jarvis_chatverlauf = ctk.CTkTextbox(jarvis_chatbereich_frame, width=770, height=500)
jarvis_chatverlauf.grid(row=2, column=0, sticky="nsew", padx=10, pady=8)
jarvis_chatverlauf._textbox.tag_configure("user_label", foreground="#98d8a4", font=("Candara", 14, "bold"))
jarvis_chatverlauf._textbox.tag_configure("assistant_label", foreground="#9ecbff", font=("Candara", 14, "bold"))
jarvis_chatverlauf._textbox.tag_configure("message_body", foreground="#f1f4f7", lmargin1=12, lmargin2=12, spacing3=8)
jarvis_chatverlauf._textbox.tag_configure("message_separator", foreground="#72808d", justify="center")

# Eingabefeld
jarvis_eingabe_entry = ctk.CTkEntry(jarvis_chatbereich_frame, width=600, placeholder_text="Hier eine Frage an Jarvis abgeben")
jarvis_eingabe_entry.grid(row=3, column=0, sticky="ew", padx=(10, 5), pady=10)

def popup_auswahl_ordner_jarvis():
    jarvis_root = Data_Pfad / "Jarvis_Ordner"
    jarvis_root.mkdir(exist_ok=True)

    auswahl_fenster = ctk.CTkToplevel(window)
    auswahl_fenster.title("Ordner auswählen")
    _ueber_fenster(auswahl_fenster, window, 300, 400)       # Abnahmetest B6
    auswahl_fenster.grid_rowconfigure(0, weight=1)
    auswahl_fenster.grid_columnconfigure(0, weight=1)

    # ---- Seite 1: Ordnerauswahl ----
    ordner_seite = ctk.CTkFrame(auswahl_fenster, fg_color="transparent")
    ordner_seite.grid(row=0, column=0, sticky="nsew")

    ordner_label = ctk.CTkLabel(
        ordner_seite,
        text="Wähle einen Ordner:",
        font=ctk.CTkFont("Candara", 16, "bold")
    )
    ordner_label.pack(pady=10)

    # ---- Seite 2: Chatauswahl innerhalb eines Ordners ----
    chat_seite = ctk.CTkFrame(auswahl_fenster, fg_color="transparent")
    chat_seite.grid(row=0, column=0, sticky="nsew")
    chat_seite.grid_forget()

    chat_seite_kopf = ctk.CTkFrame(chat_seite, fg_color="transparent")
    chat_seite_kopf.pack(fill="x", padx=5, pady=(5, 10))

    def zurueck_zur_ordnerauswahl():
        chat_seite.grid_forget()
        ordner_seite.grid(row=0, column=0, sticky="nsew")

    zurueck_button = ctk.CTkButton(
        chat_seite_kopf,
        text="Zurück",
        width=90,
        command=zurueck_zur_ordnerauswahl
    )
    zurueck_button.pack(side="right")

    chat_seite_titel = ctk.CTkLabel(chat_seite_kopf, text="", font=ctk.CTkFont("Candara", 16, "bold"))
    chat_seite_titel.pack(side="left")

    chat_liste_frame = ctk.CTkFrame(chat_seite, fg_color="transparent")
    chat_liste_frame.pack(fill="both", expand=True, padx=5)

    def chat_oeffnen(dateipfad):
        chat_laden(dateipfad)
        auswahl_fenster.destroy()

    def zeige_chats(ordner):
        for widget in chat_liste_frame.winfo_children():
            widget.destroy()

        chat_seite_titel.configure(text=ordner.name)

        for dateipfad in sorted(ordner.glob("*.json")):
            btn = ctk.CTkButton(
                chat_liste_frame,
                text=dateipfad.stem,  # Dateiname ohne ".json"
                command=lambda d=dateipfad: chat_oeffnen(d)
            )
            btn.pack(pady=5, padx=5, fill="x")

        ordner_seite.grid_forget()
        chat_seite.grid(row=0, column=0, sticky="nsew")

    def ordner_öffnen(ordner):
        json_dateien = list(ordner.glob("*.json"))
        if not json_dateien:
            messagebox.showinfo("Info", "In diesem Ordner gibt es noch keine Chats.")
            return

        if len(json_dateien) == 1:
            chat_oeffnen(json_dateien[0])
            return

        zeige_chats(ordner)

    for ordner in sorted(jarvis_root.iterdir()):
        if ordner.is_dir() and not chat_organisation.ist_reserviert(ordner.name):
            btn = ctk.CTkButton(
                ordner_seite,
                text=ordner.name,
                command=lambda o=ordner: ordner_öffnen(o)
            )
            btn.pack(pady=5, padx=10, fill="x")
    


#________________________________________________________________________________________________________________________________________
#jarvis absenden und chat funktionen
chat_meta = {
    "titel": "",
    "ordner": "Allgemein",
    "modell": "gemma4",
    "favorit": False,
    "angepinnt": False,
    "direkter_chat": []
}
current_chat_file = None


def _chat_knoepfe_aktualisieren():
    """Anpinnen/Favorit zeigen den Zustand des geöffneten Chats – wie auf der Notizenseite. Die Knöpfe entstehen
    weiter unten im Skript; vorher gibt es sie noch nicht."""
    for knopf_name, schluessel, aus_text, an_text in (
        ("jarvis_arbeiten_anpinnen_button", "angepinnt", "Anpinnen", "Nicht mehr anpinnen"),
        ("jarvis_arbeiten_favorit_button", "favorit", "Favoritisieren", "Kein Favorit mehr"),
    ):
        knopf = globals().get(knopf_name)
        if knopf is not None:
            knopf.configure(text=an_text if chat_meta.get(schluessel) else aus_text)


def log_thinking(text):
    """Schreibt System-Aktionen in das Thinking Panel von Jarvis."""
    thinking_panel.configure(state="normal")
    thinking_panel.insert(tk.END, f"⚙️ {text}\n")
    thinking_panel.see(tk.END)
    thinking_panel.configure(state="disabled")


_coding_active_chat_meta = None
_coding_stream_open = False


def _coding_set_busy(busy):
    state = "disabled" if busy else "normal"
    jarvis_eingabe_entry.configure(state=state)
    jarvis_abgabe_button.configure(state=state)
    jarvis_coding_mode.configure(state=state)
    jarvis_effort_selector.configure(state=state)
    jarvis_model_menu.configure(state=state)
    jarvis_model_refresh_button.configure(state=state)
    jarvis_model_benchmark_button.configure(state=state)
    jarvis_coding_project_button.configure(state=state)
    jarvis_coding_cancel_button.configure(state="normal" if busy else "disabled")
    workspace = coding_agent_session.workspace
    jarvis_coding_undo_button.configure(
        state="disabled" if busy or workspace is None or not workspace.can_undo else "normal"
    )


def _jarvis_start_coding_task():
    global _coding_active_chat_meta, _coding_stream_open
    task = jarvis_eingabe_entry.get().strip()
    if not task:
        return
    conversation_history = list(chat_meta.get("direkter_chat", [])[-6:])
    try:
        effort = EffortLevel(coding_effort_var.get())
        selected_model = coding_model_var.get()
        preferred_model = None if selected_model == "Auto" else selected_model
        if get_local_ai_manager().model_manager.ist_cloud(preferred_model):
            messagebox.showinfo(
                "Coding-Modus",
                "Der Coding-Agent arbeitet ausschließlich mit lokalen Ollama-Modellen, weil er Projektdateien "
                "liest und ändert. Bitte „Auto“ oder ein lokales Modell wählen – Cloud-Modelle stehen im "
                "Chat-Modus zur Verfügung.",
            )
            return
        title = jarvis_chat_ueberschrift.get().strip() or "Coding-Aufgabe"
        chat_meta["titel"] = title
        chat_meta["direkter_chat"].append({"rolle": "user", "text": task})
        _coding_active_chat_meta = chat_meta
        _coding_stream_open = True
        jarvis_chatverlauf.insert(tk.END, f"Du: {task}\n\nJarvis (lokaler Agentenlauf):\n")
        jarvis_chatverlauf.see(tk.END)
        jarvis_eingabe_entry.delete(0, tk.END)
        _coding_set_busy(True)
        agent_status_label.configure(text="Aufgabe wird vorbereitet...")
        log_thinking(f"Coding-Aufgabe gestartet · Aufwand: {effort.value}")
        coding_agent_session.start(
            task,
            coding_project_root,
            effort,
            preferred_model=preferred_model,
            conversation_history=conversation_history,
        )
    except Exception as exc:
        _coding_set_busy(False)
        agent_status_label.configure(text="Start fehlgeschlagen")
        messagebox.showerror("Coding-Agent", str(exc))


def _jarvis_aktion_bestaetigen(spec, argumente, beschreibung):
    """Läuft im Worker-Thread der Chat-Session und blockiert, bis der Nutzer im
    Hauptfenster entschieden hat (Dialog erscheint über _poll_coding_agent_messages)."""
    angaben = "\n".join(f"  {name}: {str(wert)[:200]}" for name, wert in argumente.items()) or "  (keine Angaben)"
    return coding_agent_session._request_approval(
        f"Jarvis möchte „{spec.name}“ ausführen",
        f"{beschreibung}\n\nBereich: {spec.modul} · Risiko: {spec.risiko.value}\n\n{angaben}",
    )


def _make_dlive_chat_tool_executor(original_frage, conversation_history=None):
    """Baut den tool_executor für coding_agent_session.start_chat(). Läuft im
    Hintergrund-Worker-Thread der Session (nicht im Tk-Hauptthread!) - deshalb
    werden alle GUI-Aktualisierungen (todoseite_laden/uptade_progressbar) über
    window.after(0, ...) auf den Hauptthread zurückgeholt statt sie hier direkt
    aufzurufen. Die Desktop-Aktions-Sperre (click/type/screenshot) entspricht
    exakt der bisherigen Prüfung aus dem alten synchronen jarvis_chatten()."""

    offene_rueckfrage = getattr(coding_agent_session, "pending_direct_action", None)
    # Phase 0 (10.12.2026): Folgeauftrag ohne Titel („Verschiebe es auf Montag“) auf den zuletzt bearbeiteten Eintrag
    # auflösen – außer eine andere Rückfrage ist offen (die beantwortet der Direktpfad wie bisher).
    if offene_rueckfrage:
        jarvis_gespraechskontext.neue_runde()
        aufloesung = None
    else:
        aufloesung = jarvis_gespraechskontext.aufloesen(original_frage, verlauf=conversation_history)
        if aufloesung.hinweis:
            log_thinking(aufloesung.hinweis)
    anfrage = aufloesung.anfrage if aufloesung is not None else original_frage
    if aufloesung is not None and aufloesung.direkt is not None:
        direct_intent = aufloesung.direkt
    else:
        direct_intent = dlive_tools.direct_action_for_request(anfrage, pending=offene_rueckfrage)
    action_request = (
        direct_intent.get("source_text")
        or (direct_intent.get("pending") or {}).get("original_request")
        or anfrage
    ) if isinstance(direct_intent, dict) else anfrage

    def executor(tool_name, arguments):
        normierter_name = tool_name.removeprefix("tool_")
        if normierter_name == "create_todo":
            arguments = dlive_tools.filter_tool_arguments_for_request(action_request, tool_name, arguments)
            if not isinstance(arguments.get("titel"), str) or arguments["titel"].strip().casefold() in {
                "", "null", "none", "undefined", "n/a", "keine angabe",
            }:
                return {
                    "success": False,
                    "status": "failed",
                    "tool": tool_name,
                    "arguments": arguments,
                    "result": None,
                    "error": {"type": "INVALID_ARGUMENT", "message": "A non-empty titel is required to create a ToDo.", "recoverable": True},
                }
        if normierter_name == "create_calendar_event":
            arguments = dlive_tools.filter_tool_arguments_for_request(action_request, tool_name, arguments)
            titel = arguments.get("titel")
            if not isinstance(titel, str) or titel.strip().casefold() in {
                "", "null", "none", "undefined", "n/a", "keine angabe",
            }:
                return {
                    "success": False,
                    "status": "failed",
                    "tool": tool_name,
                    "arguments": arguments,
                    "result": None,
                    "error": {"type": "INVALID_ARGUMENT", "message": "A non-empty titel is required for a calendar event.", "recoverable": True},
                }
        if normierter_name in {"click", "type", "screenshot"} and not _jarvis_desktop_aktion_erlaubt(original_frage):
            return {
                "success": False,
                "status": "failed",
                "tool": tool_name,
                "arguments": arguments,
                "result": None,
                "error": {
                    "type": "NOT_PERMITTED",
                    "message": "Not executed: the user did not request a desktop interaction.",
                    "recoverable": False,
                },
            }
        # Berechtigung des Nutzers prüfen und bei "Nachfragen" bestätigen lassen.
        sperre, entscheidung = jarvis_tool_registry.freigabe(tool_name, arguments, bestaetiger=_jarvis_aktion_bestaetigen)
        if sperre is not None:
            return sperre
        try:
            ergebnis = dlive_tools.execute_result(tool_name, arguments, user_request=action_request)
        except Exception as exc:
            ergebnis = {
                "success": False,
                "status": "failed",
                "tool": tool_name,
                "arguments": arguments,
                "result": None,
                "error": {"type": type(exc).__name__, "message": str(exc), "recoverable": False},
            }
        jarvis_tool_registry.protokolliere_extern(tool_name, arguments, ergebnis, entscheidung)
        jarvis_gespraechskontext.merken(tool_name, arguments, ergebnis)     # nur Erfolge zählen (siehe gespraechsbezug)
        if ergebnis.get("success") is not True or ergebnis.get("status") != "success":
            return {
                "success": False,
                "status": "failed",
                "tool": tool_name,
                "arguments": arguments,
                "result": None,
                "error": ergebnis.get("error") or {
                    "type": "EXECUTION_ERROR",
                    "message": "The DLive executor reported failure without details.",
                    "recoverable": False,
                },
            }
        if normierter_name in {"create_todo", "complete_todo", "update_todo", "delete_todo"}:
            try:
                window.after(0, todoseite_laden)
                window.after(0, uptade_progressbar)
            except tk.TclError:
                pass
        if normierter_name in {"create_calendar_event", "update_appointment", "delete_appointment", "complete_appointment",
                               "create_todo", "complete_todo", "update_todo", "delete_todo"}:
            # E26 Paket 2: Kalenderansicht nachziehen (sonst zeigte sie den alten Stand bis zum nächsten Öffnen).
            # Oberflächennachweis 09.12.: auch nach ToDo-Änderungen – fällige ToDos stehen im Kalender, und dort blieb
            # „Bio lernen“ nach dem Verschieben durch Jarvis am alten Tag stehen.
            try:
                window.after(0, kalender_dashboard.aktualisieren)
            except tk.TclError:
                pass
        if normierter_name == "delete_note" and isinstance(ergebnis.get("result"), dict):
            geloeschte_id = ergebnis["result"].get("id")
            try:
                window.after(0, lambda: _jarvis_notiz_geloescht(geloeschte_id))
            except tk.TclError:
                pass
        if normierter_name == "append_to_note" and isinstance(ergebnis.get("result"), dict):
            note_id, zusatz = ergebnis["result"].get("id"), str(arguments.get("text") or "").strip()
            try:
                window.after(0, lambda: _jarvis_notiz_ergaenzt(note_id, zusatz))
            except tk.TclError:
                pass
        return ergebnis

    # Vom Nutzer gesperrte Werkzeuge werden dem Modell gar nicht erst angeboten.
    executor.tool_schemas = [
        schema for schema in dlive_tools.tool_schemas_for_request(action_request)
        if (spec := jarvis_tool_registry.spec(schema["function"]["name"])) is None
        or jarvis_tool_registry.berechtigungen.stufe(spec) != _WERKZEUG_GESPERRT
    ]
    executor.direct_intent = direct_intent
    executor.clarification = (
        direct_intent.get("prompt")
        if isinstance(direct_intent, dict) and direct_intent.get("kind") == "clarification"
        else None
    )
    executor.conversation_history = conversation_history or []
    executor.anfrage = anfrage          # ggf. ausdrücklich gemachter Folgeauftrag – geht so ans Modell
    return executor


def _jarvis_start_chat_task():
    global _coding_active_chat_meta, _coding_stream_open
    frage = jarvis_eingabe_entry.get().strip()
    if not frage:
        return
    conversation_history = list(chat_meta.get("direkter_chat", [])[-8:])
    try:
        effort = EffortLevel(coding_effort_var.get())
        selected_model = coding_model_var.get()
        preferred_model = None if selected_model == "Auto" else selected_model
        title = jarvis_chat_ueberschrift.get().strip() or "Ohne Titel"
        chat_meta["titel"] = title
        chat_meta["direkter_chat"].append({"rolle": "user", "text": frage})
        _coding_active_chat_meta = chat_meta
        _coding_stream_open = False
        jarvis_chatverlauf.insert(tk.END, f"Du: {frage}\n\n")
        jarvis_chatverlauf.see(tk.END)
        jarvis_eingabe_entry.delete(0, tk.END)
        _coding_set_busy(True)
        agent_status_label.configure(text="Frage wird gestellt...")
        log_thinking(f"Chat-Anfrage gestartet · Aufwand: {effort.value}")
        executor = _make_dlive_chat_tool_executor(frage, conversation_history)
        coding_agent_session.start_chat(
            getattr(executor, "anfrage", None) or frage,
            effort,
            preferred_model=preferred_model,
            history=conversation_history,
            tool_executor=executor,
        )
    except Exception as exc:
        _coding_set_busy(False)
        agent_status_label.configure(text="Start fehlgeschlagen")
        messagebox.showerror("Jarvis-Chat", str(exc))


def _poll_coding_agent_messages():
    global _coding_active_chat_meta, _coding_stream_open
    while True:
        try:
            message = coding_agent_session.messages.get_nowait()
        except queue.Empty:
            break

        if message.kind == "progress":
            event = message.payload
            detail = f"{event.phase}: {event.role} · {event.model} · {event.status}"
            agent_status_label.configure(text=detail[-100:])
            log_thinking(f"{detail} · {event.detail}")
        elif message.kind == "benchmark_started":
            agent_status_label.configure(text=f"Benchmark läuft: {message.payload}")
            jarvis_model_benchmark_button.configure(state="disabled")
            jarvis_model_menu.configure(state="disabled")
            jarvis_model_refresh_button.configure(state="disabled")
            jarvis_coding_cancel_button.configure(state="normal")
        elif message.kind == "token":
            if _coding_active_chat_meta is chat_meta:
                jarvis_chatverlauf.insert(tk.END, message.payload)
                jarvis_chatverlauf.see(tk.END)
        elif message.kind == "approval":
            request = message.payload
            if request.action == "apply_text_edit":
                prompt = f"Projekt: {coding_project_root}\n\nVorgeschlagener Diff:\n{request.detail[:6000]}"
                approved = messagebox.askyesno("Dateiänderung freigeben", prompt)
            elif request.action == "run_tests":
                approved = messagebox.askyesno("Tests ausführen", f"Pytest im ausgewählten Projekt ausführen?\n\n{request.detail}")
            else:
                approved = messagebox.askyesno("Aktion freigeben", f"{request.action}\n\n{request.detail[:2000]}")
            coding_agent_session.resolve_approval(request.request_id, approved)
        elif message.kind == "models":
            models = message.payload
            _jarvis_modellmenue_aktualisieren()
            agent_status_label.configure(text=f"{len(models)} Ollama-Modelle erkannt")
            log_thinking(f"Ollama-Modell-Registry aktualisiert: {len(models)} Modell(e)")
        elif message.kind == "benchmark":
            result = message.payload
            case_summary = ", ".join(f"{case.role.value}: {case.score:.0%}" for case in result.cases)
            vram = "unbekannt" if result.vram_bytes is None else f"{result.vram_bytes / (1024 ** 3):.1f} GiB"
            agent_status_label.configure(text=f"Benchmark {result.model} · VRAM {vram}")
            log_thinking(f"Benchmark abgeschlossen · {case_summary}")
            _coding_set_busy(False)
        elif message.kind == "completed":
            result = message.payload
            if _coding_active_chat_meta is not None:
                _coding_active_chat_meta["direkter_chat"].append({"rolle": "assistant", "text": result.answer})
            if _coding_active_chat_meta is chat_meta:
                if _coding_stream_open:
                    jarvis_chatverlauf.insert(tk.END, "\n\n")
                    _coding_stream_open = False
                jarvis_chatverlauf.insert(tk.END, f"{result.answer}\n\n")
                jarvis_chatverlauf.see(tk.END)
            agent_status_label.configure(text=f"Abgeschlossen: {result.status}")
            log_thinking(f"Coding-Lauf beendet · Status: {result.status} · Modelle: {', '.join(result.models_used) or 'keine'}")
            _coding_set_busy(False)
            _coding_active_chat_meta = None
        elif message.kind in {"failed", "error"}:
            if _coding_active_chat_meta is chat_meta and _coding_active_chat_meta is not None:
                if _coding_stream_open:
                    jarvis_chatverlauf.insert(tk.END, "\n\n")
                    _coding_stream_open = False
                jarvis_chatverlauf.insert(tk.END, f"Coding-Agent-Fehler: {message.payload}\n\n")
            agent_status_label.configure(text="Coding-Agent-Fehler")
            log_thinking(f"Coding-Agent-Fehler: {message.payload}")
            _coding_set_busy(False)
            _coding_active_chat_meta = None
        elif message.kind == "chat_started":
            info = message.payload
            agent_status_label.configure(text=f"Chat läuft · Modell: {info.get('model', '?')} · Aufwand: {info.get('effort', '?')}")
            log_thinking(f"Chat gestartet · Modell: {info.get('model', '?')} · Aufwand: {info.get('effort', '?')}")
            for _grund in info.get("routing") or []:
                log_thinking(f"Modellwahl: {_grund}")
            _aufgabe = info.get("aufgabe") or {}
            if _aufgabe:
                log_thinking(
                    f"Aufgabe erkannt: {_aufgabe.get('bezeichnung', '?')} – " + "; ".join(_aufgabe.get("gruende", [])[:2])
                )
        elif message.kind == "chat_tool_started":
            info = message.payload
            agent_status_label.configure(text=f"Werkzeug: {info.get('tool', '?')} (#{info.get('iteration', '?')})")
            log_thinking(f"Werkzeug wird ausgeführt: {info.get('tool', '?')} · {info.get('arguments', '')}")
        elif message.kind == "chat_tool_result":
            info = message.payload
            werkzeug = info.get("tool", "?")
            if info.get("success") is True:
                log_thinking(f"Werkzeug erfolgreich: {werkzeug}")
            else:
                fehler = info.get("error") or {}
                log_thinking(f"Werkzeug fehlgeschlagen: {werkzeug} · {fehler.get('message', 'unbekannter Fehler')}")
        elif message.kind == "chat_completed":
            info = message.payload
            if _coding_active_chat_meta is not None:
                _coding_active_chat_meta["direkter_chat"].append({"rolle": "assistant", "text": info.get("answer", "")})
            if _coding_active_chat_meta is chat_meta:
                jarvis_chatverlauf.insert(tk.END, f"Jarvis: {info.get('answer', '')}\n\n")
                jarvis_chatverlauf.see(tk.END)
            status_text = info.get("status", "completed")
            agent_status_label.configure(text=f"Chat abgeschlossen: {status_text}")
            for _hinweis in info.get("hinweise") or []:
                log_thinking(f"Hinweis: {_hinweis}")
            _kontrolle = info.get("selbstkontrolle") or {}
            if _kontrolle.get("geprueft"):
                # Die Selbstkontrolle prüft Vollständigkeit (Stichworte je Teilaufgabe), NICHT fachliche Richtigkeit
                # (live 17.11.: kleine Modelle lieferten vollständige, aber sachlich falsche Lernunterlagen).
                log_thinking(
                    "Selbstkontrolle (Vollständigkeit, keine Faktenprüfung): alle verlangten Teile behandelt"
                    if not _kontrolle.get("fehlend")
                    else "Selbstkontrolle (Vollständigkeit): nicht erkennbar behandelt – " + "; ".join(_kontrolle["fehlend"])
                )
            _beleg = info.get("beleg") or {}
            if _beleg:
                # F21/F24: Herkunft einer Antwort zu eigenen Notizen – keine Faktenprüfung (Überschrift bewusst nicht „Beleg“).
                log_thinking(f"Herkunft der Antwort: {_beleg.get('text', '?')}")
                for _quelle in _beleg.get("quellen") or []:
                    log_thinking(f"Quelle: {_quelle}")
            log_thinking(f"Chat beendet · Status: {status_text} · Werkzeugaufrufe: {info.get('tool_calls', 0)}")
            _coding_set_busy(False)
            _coding_active_chat_meta = None
        elif message.kind == "chat_failed":
            if _coding_active_chat_meta is chat_meta and _coding_active_chat_meta is not None:
                # E39: verständlich statt roher Fehler (das Technische steht im Denkprotokoll)
                from src.infrastructure.ai.agentensteuerung import verstaendlicher_chatfehler
                jarvis_chatverlauf.insert(tk.END, f"{verstaendlicher_chatfehler(message.payload)}\n\n")
                jarvis_chatverlauf.see(tk.END)
            agent_status_label.configure(text="Jarvis-Chat-Fehler")
            log_thinking(f"Chat-Fehler: {message.payload}")
            _coding_set_busy(False)
            _coding_active_chat_meta = None

    window.after(100, _poll_coding_agent_messages)


def _jarvis_desktop_aktion_erlaubt(frage):
    return re.search(
        r"\b(klick\w*|click\w*|drück\w*|press\w*|tipp\w*|type\w*|"
        r"screenshot|bildschirmfoto|maus|tastatur)\b",
        frage.casefold(),
    ) is not None


def jarvis_chatten():
    """Leitet nur noch weiter: 'Coding' läuft als Agentenlauf, 'Chat' als
    normaler Jarvis-Chat - beide asynchron über coding_agent_session und
    _poll_coding_agent_messages. Die frühere synchrone Tool-Schleife samt
    _jarvis_tool_requests() ist damit ersetzt (Session-Layer übernimmt das
    Werkzeug-Parsing, die Duplicate-Sperre und das Aufruflimit selbst)."""
    if coding_mode_var.get() == "Coding":
        _jarvis_start_coding_task()
    else:
        _jarvis_start_chat_task()


#________________________________________________________________________________________________________________________________________

def _jarvis_enter_absenden(_event):
    jarvis_chatten()
    return "break"


jarvis_eingabe_entry.bind("<Return>", _jarvis_enter_absenden)
jarvis_eingabe_entry.bind("<KP_Enter>", _jarvis_enter_absenden)

jarvis_abgabe_button=ctk.CTkButton(jarvis_chatbereich_frame, text="Absenden", width=170,command=jarvis_chatten)
jarvis_abgabe_button.grid(row=3, column=1,sticky="e", padx=(5, 10), pady=10)
jarvis_löschen_speichern_frame=ctk.CTkFrame(jarvis_chatbereich_frame)
jarvis_löschen_speichern_frame.grid(row=4,column=0,columnspan=2,sticky="ew", padx=10)
jarvis_löschen_speichern_frame.grid_columnconfigure(0, weight=1)

jarvis_chatlöschen_button=ctk.CTkButton(jarvis_löschen_speichern_frame,text="Löschen",fg_color="red",text_color="black", command=chat_loeschen)
jarvis_chatlöschen_button.grid(row=0,column=1, sticky="E")

coding_agent_session = CodingAgentSession()
coding_project_root = BASIS_PFAD
coding_agent_session.select_workspace(coding_project_root)
coding_mode_var = ctk.StringVar(value="Chat")
coding_effort_var = ctk.StringVar(value=EffortLevel.NORMAL.value)
coding_model_var = ctk.StringVar(value="Auto")

jarvis_coding_toolbar = ctk.CTkFrame(jarvis_chatbereich_frame, fg_color="transparent")
jarvis_coding_toolbar.grid(row=5, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 8))
for _toolbar_column in range(6):
    jarvis_coding_toolbar.grid_columnconfigure(_toolbar_column, weight=1 if _toolbar_column in (1, 3) else 0)

jarvis_coding_mode = ctk.CTkSegmentedButton(
    jarvis_coding_toolbar,
    values=["Chat", "Coding"],
    variable=coding_mode_var,
    width=150,
)
jarvis_coding_mode.grid(row=0, column=0, padx=(0, 8), pady=4, sticky="w")

jarvis_effort_selector = ctk.CTkSegmentedButton(
    jarvis_coding_toolbar,
    values=[effort.value for effort in EffortLevel],
    variable=coding_effort_var,
    width=340,
)
jarvis_effort_selector.grid(row=0, column=1, columnspan=2, padx=4, pady=4, sticky="ew")

jarvis_model_menu = ctk.CTkOptionMenu(
    jarvis_coding_toolbar,
    variable=coding_model_var,
    values=["Auto"],
    width=180,
)
jarvis_model_menu.grid(row=0, column=3, padx=4, pady=4, sticky="ew")

def _jarvis_modellmenue_aktualisieren():
    """Füllt das Modellmenü mit lokalen Ollama-Modellen und eingerichteten Cloud-Modellen."""
    lokale = [model.name for model in coding_agent_session.models]
    cloud = sorted(modell.referenz for modell in get_local_ai_manager().model_manager.katalog(nur_cloud=True)) \
        if SITZUNG.darf(RECHT_KI_CLOUD) else []
    names = ["Auto", *lokale, *cloud]
    jarvis_model_menu.configure(values=names)
    if coding_model_var.get() not in names:
        jarvis_model_menu.set("Auto")


def _coding_model_refresh():
    try:
        coding_agent_session.refresh_models()
        agent_status_label.configure(text="Suche installierte Modelle...")
    except Exception as exc:
        messagebox.showerror("Modellerkennung", str(exc))

    def _cloud_katalog_laden():
        # Netzwerkzugriff im Hintergrund; nur eingerichtete Anbieter werden gefragt.
        try:
            get_local_ai_manager().model_manager.katalog_aktualisieren()
        except Exception:
            log.exception("Cloud-Modellkatalog konnte nicht geladen werden")
        try:
            window.after(0, _jarvis_modellmenue_aktualisieren)
        except tk.TclError:
            pass

    import threading as _threading
    _threading.Thread(target=_cloud_katalog_laden, daemon=True, name="ki-katalog").start()


def _coding_run_benchmark():
    selected_model = coding_model_var.get()
    if selected_model == "Auto":
        if not coding_agent_session.models:
            _coding_model_refresh()
            agent_status_label.configure(text="Modelle zuerst laden; danach Benchmark starten")
            return
        selected_model = coding_agent_session.router.route(
            AgentRole.GENERAL,
            EffortLevel.QUICK,
        ).model
    try:
        coding_agent_session.benchmark_model(selected_model)
        agent_status_label.configure(text=f"Benchmark startet: {selected_model}")
        jarvis_model_benchmark_button.configure(state="disabled")
        jarvis_model_menu.configure(state="disabled")
        jarvis_model_refresh_button.configure(state="disabled")
        jarvis_coding_cancel_button.configure(state="normal")
    except Exception as exc:
        messagebox.showerror("Modell-Benchmark", str(exc))


jarvis_model_refresh_button = ctk.CTkButton(
    jarvis_coding_toolbar, text="Modelle laden", width=100, command=_coding_model_refresh
)
jarvis_model_refresh_button.grid(row=0, column=4, padx=4, pady=4)

def _coding_cancel():
    coding_agent_session.cancel()
    agent_status_label.configure(text="Abbruch angefordert...")


jarvis_coding_cancel_button = ctk.CTkButton(
    jarvis_coding_toolbar, text="Abbrechen", width=90, command=_coding_cancel, state="disabled"
)
jarvis_coding_cancel_button.grid(row=0, column=5, padx=(4, 0), pady=4)

coding_project_label = ctk.CTkLabel(
    jarvis_coding_toolbar,
    text=f"Projekt: {coding_project_root}",
    anchor="w",
)
coding_project_label.grid(row=1, column=0, columnspan=4, sticky="ew", padx=(2, 8), pady=(0, 3))

def _coding_choose_project():
    global coding_project_root
    selected = filedialog.askdirectory(
        title="Coding-Projekt auswählen",
        initialdir=str(coding_project_root),
    )
    if selected:
        coding_project_root = Path(selected).resolve()
        workspace = coding_agent_session.select_workspace(coding_project_root)
        coding_project_label.configure(text=f"Projekt: {coding_project_root}")
        jarvis_coding_undo_button.configure(state="normal" if workspace.can_undo else "disabled")


def _coding_undo():
    workspace = coding_agent_session.workspace
    if workspace is None or not workspace.can_undo:
        messagebox.showinfo("Undo", "Für dieses Projekt gibt es keine Agentenänderung zum Zurücknehmen.")
        return
    path = workspace.last_edit_path or "unbekannte Datei"
    if not messagebox.askyesno("Agentenänderung zurücknehmen", f"Letzte Änderung an {path} zurücknehmen?"):
        return
    try:
        restored = coding_agent_session.undo_last_edit()
        agent_status_label.configure(text=f"Zurückgenommen: {restored}")
        log_thinking(f"Undo ausgeführt · {restored}")
        jarvis_coding_undo_button.configure(state="normal" if workspace.can_undo else "disabled")
    except Exception as exc:
        messagebox.showerror("Undo fehlgeschlagen", str(exc))


jarvis_coding_project_button = ctk.CTkButton(
    jarvis_coding_toolbar, text="Projekt wählen", width=125, command=_coding_choose_project
)
jarvis_coding_project_button.grid(row=1, column=4, padx=4, pady=(0, 3))

jarvis_coding_undo_button = ctk.CTkButton(
    jarvis_coding_toolbar,
    text="Undo",
    width=75,
    command=_coding_undo,
    state="normal" if coding_agent_session.workspace.can_undo else "disabled",
)
jarvis_coding_undo_button.grid(row=1, column=5, padx=(4, 0), pady=(0, 3))

agent_status_label = ctk.CTkLabel(jarvis_coding_toolbar, text="Bereit", anchor="w")
agent_status_label.grid(row=2, column=0, columnspan=4, sticky="ew", padx=2, pady=(0, 3))

jarvis_model_benchmark_button = ctk.CTkButton(
    jarvis_coding_toolbar,
    text="Benchmark",
    width=105,
    command=_coding_run_benchmark,
)
jarvis_model_benchmark_button.grid(row=2, column=4, padx=4, pady=(0, 3))
#__________________________________________________________________________________________________________________________________________
jarvis_aktuell_chat_button_frame=ctk.CTkFrame(jarvis_unterer_bereich_frame,)
jarvis_aktuell_chat_button_frame.grid(row=2, column=2, sticky="ne", padx=10)

jarvis_arbeiten_ueberchrift=ctk.CTkLabel(jarvis_aktuell_chat_button_frame,text="Deinen aktuellen Chat:", font=("Calibri",20),)
jarvis_arbeiten_ueberchrift.grid(row=0, column=0)

def chat_zu_notiz():
    """F16 (Freigabe 17.11.): aktuellen Chat als klassische Notiz übernehmen (R3 §6 „Neue Notizen aus Gesprächen
    erstellen“). Ordner „Jarvis“, Tag „jarvis“, Jarvis-Antworten als ungeprüft gekennzeichnet; kein Doppel."""
    # Titel wie beim Speichern aus der Überschrift (auch ungespeichert sichtbar); chat_meta selbst bleibt unverändert.
    vorschlag = notizen_v2.notiz_aus_chat({**chat_meta, "titel": jarvis_chat_ueberschrift.get().strip() or chat_meta.get("titel", "")})
    if vorschlag is None:
        messagebox.showinfo("Zu Notizen hinzufügen", "Der Chat ist leer – es gibt nichts zu übernehmen.")
        return
    if notizen_v2.chat_schon_als_notiz(note_service, vorschlag):
        messagebox.showinfo("Zu Notizen hinzufügen",
                            f"Dieser Chat ist bereits als Notiz „{vorschlag['titel']}“ im Ordner {vorschlag['ordner']} gespeichert.")
        return
    try:
        meta = notizen_v2.leere_meta()
        meta["ordner"] = vorschlag["ordner"]
        notizen_v2.notiz_speichern(note_service, meta, vorschlag["titel"], vorschlag["inhalt"], tags=vorschlag["tags"])
    except Exception as e:
        logging.getLogger(__name__).exception("Chat konnte nicht als Notiz gespeichert werden")
        messagebox.showerror("Zu Notizen hinzufügen", f"Die Notiz konnte nicht angelegt werden: {e}")
        return
    messagebox.showinfo("Zu Notizen hinzufügen",
                        f"Notiz „{vorschlag['titel']}“ angelegt – Notizen-Seite, Ordner {vorschlag['ordner']}, Tag „{vorschlag['tags']}“.")


# ------------------------------------------------------------------ Chat-Organisation (F16 Elemente 2–9, 11.12.2026)
# Logik: src/application/services/chat_organisation.py · Fenster: ui/chat_organisation.py. Bestehendes Format (F18).
def _jarvis_wurzel():
    return Data_Pfad / "Jarvis_Ordner"


def _chat_markierung_umschalten(feld, an_meldung, aus_meldung, titel):
    if current_chat_file is None or not current_chat_file.exists():
        messagebox.showinfo(titel, "Bitte den Chat zuerst speichern.")
        return
    try:
        daten = chat_organisation.markieren(current_chat_file, feld, not chat_meta.get(feld, False))
    except (OSError, ValueError) as e:
        messagebox.showerror(titel, f"Konnte nicht gespeichert werden: {e}")
        return
    chat_meta[feld] = daten[feld]
    _chat_knoepfe_aktualisieren()
    messagebox.showinfo(titel, an_meldung if chat_meta[feld] else aus_meldung)


def chat_anpinnen():
    _chat_markierung_umschalten("angepinnt", "Chat angepinnt.", "Chat nicht mehr angepinnt.", "Anpinnen")


def chat_favoritisieren():
    _chat_markierung_umschalten("favorit", "Chat ist jetzt ein Favorit.", "Chat ist kein Favorit mehr.", "Favorit")


def _chat_aus_liste_oeffnen(pfad):
    chat_laden(pfad)
    return True


def chats_favoriten_anzeigen():
    chat_ui.ChatListe(window, "Favoriten", lambda: chat_organisation.gefiltert(_jarvis_wurzel(), "favorit"),
                      oeffnen=_chat_aus_liste_oeffnen)


def chats_angepinnte_anzeigen():
    chat_ui.ChatListe(window, "Angepinnte Chats", lambda: chat_organisation.gefiltert(_jarvis_wurzel(), "angepinnt"),
                      oeffnen=_chat_aus_liste_oeffnen)


def chats_papierkorb_anzeigen():
    chat_ui.ChatListe(window, "Papierkorb – Chats",
                      lambda: chat_organisation.alle_chats(_jarvis_wurzel(), papierkorb=True),
                      oeffnen=_chat_aus_liste_oeffnen, wurzel=_jarvis_wurzel(), papierkorb=True)


def chats_suchen(_event=None):
    anfrage = jarvis_suche.get().strip()
    if not anfrage:
        return
    treffer, teilweise = chat_organisation.suchen(_jarvis_wurzel(), anfrage)
    hinweis = ("Kein Chat enthält alle Suchwörter – gezeigt werden Chats mit einem Teil davon." if teilweise
               else f"{len(treffer)} Chat(s) gefunden (Titel und Nachrichten, ohne Papierkorb).")
    chat_ui.ChatListe(window, f"Suche: {anfrage}", lambda: treffer, oeffnen=_chat_aus_liste_oeffnen, hinweis=hinweis)


jarvis_suche.bind("<Return>", chats_suchen)


def _datum_aus_eingabe(text):
    for muster in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), muster).date()
        except ValueError:
            pass
    return _datum_natuerlich(text, heute=_berlin_heute(), allow_bare_weekday=True)


def chat_zu_todo():
    """F16 Element 2: ToDo aus markiertem Text bzw. der letzten eigenen Nachricht – Titel bearbeitbar, ohne KI."""
    try:
        markiert = jarvis_chatverlauf._textbox.get("sel.first", "sel.last")
    except tk.TclError:
        markiert = ""
    vorschlag = chat_organisation.todo_vorschlag(chat_meta, markiert)
    chattitel = jarvis_chat_ueberschrift.get().strip() or chat_meta.get("titel") or "ohne Titel"

    def anlegen(titel, datum, beschreibung):
        try:
            todo_service.add_todo(ToDoDTO(titel=titel, datum=datum, beschreibung=beschreibung))
        except Exception as e:
            logging.getLogger(__name__).exception("ToDo aus dem Chat konnte nicht angelegt werden")
            return f"Das ToDo konnte nicht angelegt werden: {e}"
        for nachziehen in (todoseite_laden, uptade_progressbar, kalender_dashboard.aktualisieren):
            try:
                nachziehen()
            except Exception:
                logging.getLogger(__name__).exception("Ansicht nach ToDo aus dem Chat nicht aktualisiert")
        messagebox.showinfo("ToDo angelegt", f"ToDo „{titel}“ angelegt" + (f", fällig {datum}" if datum else "") + ".")
        return None

    chat_ui.ToDoAusChat(window, vorschlag, f"Aus dem Jarvis-Chat „{chattitel}“", anlegen, _datum_aus_eingabe)


def chat_als_lernplan():
    """F16 Element 3: wie „Notiz → Lernplan“ – Name = Chattitel, Thema = erste Frage, Notizen = Verlauf (ungeprüft)."""
    titel = jarvis_chat_ueberschrift.get().strip() or chat_meta.get("titel") or ""
    vorschlag = chat_organisation.lernplan_aus_chat(chat_meta, titel)
    if vorschlag is None:
        messagebox.showinfo("Als Lernplan umsetzen", "Der Chat ist leer – es gibt nichts zu übernehmen.")
        return
    if not messagebox.askyesno("Als Lernplan umsetzen", f"Aus dem Chat „{vorschlag['name']}“ einen neuen Lernplan erstellen?"):
        return
    _lernplan_anlegen(vorschlag["name"], vorschlag["thema"], vorschlag["notizen"])
    messagebox.showinfo("Erstellt", f"Lernplan „{vorschlag['name']}“ wurde erstellt. Du findest ihn im Lernplaner.")


jarvis_arbeiten_zsm_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="zu Notizen hinzufügen", fg_color="grey", command=chat_zu_notiz)
jarvis_arbeiten_zsm_button.grid(row=1, column=0,pady=5)

jarvis_arbeiten_todo_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="zu ToDo hinzufügen", fg_color="grey", command=chat_zu_todo)     #        buttons für jarvis, rechte seite
jarvis_arbeiten_todo_button.grid(row=2, column=0,pady=5)
                                            
jarvis_arbeiten_lernplan_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="Als Lernplan umsetzen", fg_color="grey", command=chat_als_lernplan)
jarvis_arbeiten_lernplan_button.grid(row=3, column=0,pady=5)

jarvis_arbeiten_anpinnen_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="Anpinnen", fg_color="grey", command=chat_anpinnen)
jarvis_arbeiten_anpinnen_button.grid(row=4, column=0,pady=5)

jarvis_arbeiten_favorit_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="Favoritisieren", fg_color="grey", command=chat_favoritisieren)
jarvis_arbeiten_favorit_button.grid(row=5, column=0,pady=5)

jarvis_ordner_jarvis_button=ctk.CTkButton(jarvis_aktuell_chat_button_frame,text="In Ordner verschieben", fg_color="grey", command=popup_speichern_neu)
jarvis_ordner_jarvis_button.grid(row=6, column=0,pady=5)

#speichernbutton funktion


def chat_speichern():
    """Speichert den Chat im bestehenden Format <Jarvis_Ordner>/<Ordner>/<Titel>.json – sicher (F17):
    nur der geöffnete Chat selbst wird aktualisiert; ein ANDERER Chat mit gleichem Titel wird nie überschrieben
    (dann „Titel (2).json“); Titel/Ordner ohne Pfadzeichen; atomar geschrieben."""
    global current_chat_file
    title = jarvis_chat_ueberschrift.get().strip() or "Ohne Titel"
    chat_meta["titel"] = title

    try:
        dateipfad = chat_speicher.zielpfad(
            Data_Pfad / "Jarvis_Ordner", chat_meta.get("ordner", "Allgemein"), title, current_chat_file,
        )
        chat_speicher.schreiben(dateipfad, chat_meta)
        current_chat_file = dateipfad
        hinweis = ""
        if dateipfad.stem != title:
            hinweis = (f"\n\nHinweis: Gespeichert als „{dateipfad.stem}“, weil es in diesem Ordner bereits einen "
                       "anderen Chat mit diesem Titel gibt bzw. der Titel unzulässige Zeichen enthielt. "
                       "Der andere Chat bleibt unverändert.")
        messagebox.showinfo("Gespeichert", f"Chat gespeichert unter:\n{dateipfad}{hinweis}")
    except Exception as e:
        messagebox.showerror("Fehler beim Speichern", str(e))
jarvis_chatspeichern_button=ctk.CTkButton(jarvis_löschen_speichern_frame,text="Speichern",fg_color=FARBE_SIDEBAR,text_color=FARBE_TEXT, command=chat_speichern)
jarvis_chatspeichern_button.grid(row=0,column=0, sticky="W")


def chat_laden(dateipfad: Path):
    global chat_meta, current_chat_file
    with dateipfad.open("r", encoding="utf-8") as f:
        chat_meta = json.load(f)

    current_chat_file = dateipfad
    jarvis_gespraechskontext.zuruecksetzen()     # Bezüge gelten nur im laufenden Gespräch
    _chat_knoepfe_aktualisieren()

    jarvis_chat_ueberschrift.delete(0, tk.END)
    jarvis_chat_ueberschrift.insert(0, chat_meta.get("titel", ""))

    jarvis_chatverlauf.delete("1.0", tk.END)
    for msg in chat_meta.get("direkter_chat", []):
        prefix = "Du" if msg["rolle"] == "user" else "Jarvis"
        jarvis_chatverlauf.insert(tk.END, f"{prefix}: {msg['text']}\n\n")
    jarvis_chatverlauf.see(tk.END)
#gym/Trainings frame
fitness_frame = FitnessDashboard(
    window, data_pfad=Data_Pfad, farbe_hintergrund=FARBE_HINTERGRUND,
    farbe_sidebar=FARBE_SIDEBAR, corner_radius=0, height=800, width=1200,
)
fitness_frame.grid(row=2, column=1, sticky="nsew", padx=10)
fitness_frame.grid_forget()


def _fitness_starten():
    app.show_frame(fitness_frame)
    fitness_frame.refresh()

#sozialmedia frame
sozialmedia_dashboard_frame=ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
sozialmedia_dashboard_frame.grid(row=2, column=1, sticky="nswe", padx=10)
sozialmedia_dashboard_frame.grid_forget()

sozialmedia_dashboard_begrueßung=ctk.CTkLabel(sozialmedia_dashboard_frame, text="Hier ist deine SozialÜbersicht",font=ctk.CTkFont("Candara",28, "bold"), text_color="black")
sozialmedia_dashboard_begrueßung.grid(row=0, column=0)

#Freizeittracker
freizeit_dashboard_frame=ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
freizeit_dashboard_frame.grid(row=2, column=1, sticky="nsew",padx=10)
freizeit_dashboard_frame.grid_forget()

freizeit_dashboard_begrueßung=ctk.CTkLabel(freizeit_dashboard_frame,text="Hier ist deine FreizeitÜbersicht",font=ctk.CTkFont("Candara",28, "bold"), text_color="black")
freizeit_dashboard_begrueßung.grid(row=0, column=0)
#==========================================================
#==========================================================
#Spiel 1
# Du kannst die Texte jederzeit anpassen

spiel1frame=ctk.CTkFrame(freizeit_dashboard_frame,)
spiel1frame.grid(row=1, column=0)
party_karten = [
    "Wähle jemanden: Die Person erzählt eine peinliche Geschichte – oder nimmt 1 Schluck.",
    "Alle zeigen auf die Person, die am ehesten zu spät kommt. Sie nimmt 1 Schluck oder 1 Strafpunkt.",
    "Du bist immun: Beim nächsten Ereignis darfst du aussetzen.",
    "Nenne 3 Filme in 5 Sekunden. Nicht geschafft? 1 Schluck oder Strafpunkt.",
    "Alle mit einer hellen Hose: 1 Schluck oder Strafpunkt.",
    "Verteile 2 Schlucke bzw. 2 Strafpunkte an eine oder zwei Personen.",
    "Tausche für eine Runde deinen Platz mit einer Person deiner Wahl.",
    "Kategorienrunde: Nenne ein Tier. Wer zu lange braucht, nimmt 1 Schluck oder Strafpunkt.",
    "Du bist Quizmaster: Stelle der Gruppe eine Frage. Wer falsch liegt, erhält 1 Strafpunkt.",
    "Alle machen eine Grimasse. Die Gruppe wählt die beste – diese Person darf 1 Schluck verteilen.",
    "Wähle eine Regel für die nächsten drei Karten, z. B. nur mit der linken Hand trinken.",
    "Pause: Alle trinken ein Glas Wasser oder machen eine kurze Verschnaufpause."
]

karte_nummer = 0

runden_label = ctk.CTkLabel(spiel1frame, text="Bereit für Karte 1?", font=ctk.CTkFont("Candara", 18, "bold"))
runden_label.grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 4))
aufgaben_label = ctk.CTkLabel(
    spiel1frame, text="Drücke auf \u201eNeue Karte\u201c, um das Partyspiel zu starten.",
    wraplength=520, justify="left", font=ctk.CTkFont("Candara", 14),
)
aufgaben_label.grid(row=1, column=0, columnspan=2, padx=12, pady=4)


def neue_party_karte():
    global karte_nummer

    karte_nummer += 1
    aufgabe = random.choice(party_karten)

    runden_label.configure(text=f"Karte {karte_nummer}")
    aufgaben_label.configure(text=aufgabe)


def spiel_zuruecksetzen():
    global karte_nummer

    karte_nummer = 0
    runden_label.configure(text="Bereit für Karte 1?")
    aufgaben_label.configure(
        text="Drücke auf „Neue Karte“, um das Partyspiel zu starten."
    )


ctk.CTkButton(spiel1frame, text="Neue Karte", command=neue_party_karte).grid(row=2, column=0, padx=12, pady=12)
ctk.CTkButton(spiel1frame, text="Zurücksetzen", command=spiel_zuruecksetzen).grid(row=2, column=1, padx=12, pady=12)
#=========================================================
#schuleframe
schule_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
schule_frame.grid(row=2, column=1, sticky="nsew", padx=10)
schule_frame.grid_forget()
schule_frame.grid_rowconfigure(1, weight=1)
schule_frame.grid_columnconfigure(0, weight=1)

schule_headframe = ctk.CTkFrame(schule_frame, fg_color=FARBE_HINTERGRUND)
schule_headframe.grid(row=0, column=0, pady=20, sticky="we")

ctk.CTkLabel(
    schule_headframe, text="Dein Schulprojekt-Manager", text_color="black",
    font=ctk.CTkFont("Candara", 28, "bold")
).grid(row=0, column=0, padx=100)

schule_suche = ctk.CTkEntry(schule_headframe, placeholder_text="Projekt suchen")
schule_suche.grid(row=0, column=1, padx=100)

schule_projekt_frame = ctk.CTkFrame(schule_frame, fg_color="#94a892", height=260)
schule_projekt_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
schule_projekt_frame.grid_propagate(False)
schule_projekt_frame.grid_columnconfigure(0, weight=1)

schule_karten_frame_dasboard = ctk.CTkScrollableFrame(schule_projekt_frame, fg_color="grey", height=260)
schule_karten_frame_dasboard.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)

schule_projekte = []
schule_grid_layout = HobbyGridLayout(schule_karten_frame_dasboard, spalten=3)

def _schule_suche_aktualisieren(event=None):
    suchbegriff = schule_suche.get().strip().lower()
    if not suchbegriff:
        anzeige_reihenfolge = list(schule_projekte)
    else:
        treffer = [p for p in schule_projekte if suchbegriff in p.projektname.lower() or suchbegriff in p.fach.lower()]
        rest = [p for p in schule_projekte if p not in treffer]
        anzeige_reihenfolge = treffer + rest
    schule_grid_layout.neu_anordnen(anzeige_reihenfolge)

schule_suche.bind("<KeyRelease>", _schule_suche_aktualisieren)

def popup_neues_schuleprojekt():
    popup = ctk.CTkToplevel(window)
    popup.title("Neues Schulprojekt anlegen")
    popup.geometry("400x300")

    ctk.CTkLabel(popup, text="Projektname:").pack(pady=(10, 0))
    name_entry = ctk.CTkEntry(popup, placeholder_text="z.B. Geschichtsreferat")
    name_entry.pack(pady=5, padx=10, fill="x")

    ctk.CTkLabel(popup, text="Fach:").pack(pady=(10, 0))
    fach_entry = ctk.CTkEntry(popup, placeholder_text="z.B. Geschichte")
    fach_entry.pack(pady=5, padx=10, fill="x")

    ctk.CTkLabel(popup, text="Deadline (JJJJ-MM-TT):").pack(pady=(10, 0))
    deadline_entry = ctk.CTkEntry(popup, placeholder_text="2026-12-31")
    deadline_entry.pack(pady=5, padx=10, fill="x")

    ctk.CTkLabel(popup, text="Projektziele:").pack(pady=(10, 0))
    ziele_entry = ctk.CTkEntry(popup, placeholder_text="Was willst du erreichen?")
    ziele_entry.pack(pady=5, padx=10, fill="x")

    def hinzufuegen():
        name = name_entry.get().strip()
        if not name:
            messagebox.showwarning("Eingabe", "Bitte gib einen Namen ein.")
            return

        neues_projekt = SchulProjektCard(
            master=schule_karten_frame_dasboard,
            projektname=name,
            fach=fach_entry.get().strip(),
            deadline=deadline_entry.get().strip(),
            status="To Do",
            ziele=ziele_entry.get().strip(),
            on_delete=schule_loeschen,
            on_open=schule_oeffnen_updated,
        )

        schule_projekte.append(neues_projekt)
        schule_grid_layout.neu_anordnen(schule_projekte)
        schule_speichern(neues_projekt)

        messagebox.showinfo("Erstellt", f"Projekt '{name}' wurde angelegt.")
        popup.destroy()

    ctk.CTkButton(popup, text="Anlegen", command=hinzufuegen).pack(pady=15)

schule_neues_button = ctk.CTkButton(schule_headframe, text="+ Neues Projekt", command=popup_neues_schuleprojekt)
schule_neues_button.grid(row=0, column=2, sticky="e")

def schule_projekte_laden():
    for karte in schule_projekte:
        karte.destroy()
    schule_projekte.clear()

    for datei in sorted(SCHULE_PROJEKTE_ORDNER.glob("*.json")):
        with open(datei, "r", encoding="utf-8") as f:
            daten = json.load(f)

        karte = SchulProjektCard.from_dict(
            master=schule_karten_frame_dasboard,
            daten=daten,
            on_delete=schule_loeschen,
            on_open=schule_oeffnen_updated,
        )
        schule_projekte.append(karte)

    schule_grid_layout.neu_anordnen(schule_projekte)

schule_dashboard_frame = SchuleProjectDashboard(
    window,
    projekt_card=None,
    on_speichern=schule_speichern_und_aktualisieren,
    on_loeschen=schule_loeschen_und_zurueck,
    zurueck_callback=lambda: app.show_frame(schule_frame),
    fg_color_bg=FARBE_HINTERGRUND,
    fg_color_sb=FARBE_SIDEBAR,
    corner_radius=0, height=800, width=1200,
)
schule_dashboard_frame.grid(row=2, column=1, sticky="nsew", padx=10)
schule_dashboard_frame.grid_forget()

def schule_oeffnen_updated(projekt):
    schule_dashboard_frame.projekt = projekt
    schule_dashboard_frame.titel_label.configure(text=projekt.projektname)
    schule_dashboard_frame.entry_fach.delete(0, "end")
    schule_dashboard_frame.entry_fach.insert(0, projekt.fach)
    schule_dashboard_frame.entry_deadline.delete(0, "end")
    schule_dashboard_frame.entry_deadline.insert(0, projekt.deadline)
    schule_dashboard_frame.entry_ziele.delete("1.0", "end")
    schule_dashboard_frame.entry_ziele.insert("1.0", projekt.ziele)
    schule_dashboard_frame.status_box.set(projekt.status)
    schule_dashboard_frame.refresh_milestones()

    app.show_frame(schule_dashboard_frame)

schule_frame=ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0,height=800,width=1200)
schule_frame.grid(row=2, column=1, sticky="nsew",padx=10)
schule_frame.grid_forget()




#==========================================================================
#Einstellungen-Seite (NEU): Erscheinungsbild, Akzentfarbe, Erinnerungen,
#Datenverwaltung (Backup / Wiederherstellen / Alles löschen), Info.
#==========================================================================

einstellungen_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
einstellungen_frame.grid(row=2, column=1, sticky="nsew", padx=10)
einstellungen_frame.grid_forget()
einstellungen_frame.grid_rowconfigure(0, weight=1)
einstellungen_frame.grid_columnconfigure(0, weight=1)

einstellungen_scroll = ctk.CTkScrollableFrame(einstellungen_frame, fg_color=FARBE_HINTERGRUND, corner_radius=0)
einstellungen_scroll.grid(row=0, column=0, sticky="nsew")
einstellungen_scroll.grid_columnconfigure(0, weight=1)

einstellungen_titel = ctk.CTkLabel(
    einstellungen_scroll, text="Einstellungen", text_color="black",
    font=ctk.CTkFont("Candara", size=28, weight="bold")
)
einstellungen_titel.grid(row=0, column=0, sticky="w", padx=20, pady=(15, 20))

    #--- Sektion: Erscheinungsbild ----------------------------------------
erscheinung_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)
erscheinung_karte.grid(row=1, column=0, sticky="ew", padx=20, pady=10)
erscheinung_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    erscheinung_karte, text="Erscheinungsbild", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

ctk.CTkLabel(
    erscheinung_karte, text="Hell, Dunkel oder der Systemeinstellung folgen - wirkt sofort.",
    text_color="white", font=ctk.CTkFont("Candara", size=12)
).grid(row=1, column=0, sticky="w", padx=15, pady=(0, 10))

def erscheinung_setzen(modus):
    """modus: 'Hell', 'Dunkel' oder 'System'."""
    global AKTUELLE_ERSCHEINUNG
    AKTUELLE_ERSCHEINUNG = modus
    ctk.set_appearance_mode(ERSCHEINUNG_ZUORDNUNG.get(modus, "dark"))
    # Farbschema neu anwenden: Schriftwunsch (hell/dunkel) und alle Zustandsfarben folgen dem Erscheinungsbild (E37 F1).
    if AKTUELLE_AKZENTFARBE in AKZENTFARBEN:
        akzentfarbe_setzen(AKTUELLE_AKZENTFARBE)          # speichert die Einstellungen mit
    else:
        _theme_anwenden(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT)
        _einstellungen_speichern()

erscheinungs_auswahl = ctk.CTkSegmentedButton(
    erscheinung_karte, values=["Hell", "Dunkel", "System"], command=erscheinung_setzen
)
erscheinungs_auswahl.grid(row=2, column=0, sticky="w", padx=15, pady=(0, 15))
erscheinungs_auswahl.set(AKTUELLE_ERSCHEINUNG)

    #--- Sektion: Akzentfarbe ----------------------------------------------
akzentfarbe_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)
akzentfarbe_karte.grid(row=2, column=0, sticky="ew", padx=20, pady=10)
akzentfarbe_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    akzentfarbe_karte, text="Akzentfarbe", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

ctk.CTkLabel(
    akzentfarbe_karte,
    text="Färbt alle Bereiche, offenen Fenster und später geöffnete Dialoge sofort ein –\n"
         "einschließlich Hover-, Auswahl- und Menüfarben. Die Schrift wird automatisch\n"
         "so gewählt, dass sie auf jeder Fläche gut lesbar bleibt.",
    text_color="white", font=ctk.CTkFont("Candara", size=12), justify="left"
).grid(row=1, column=0, sticky="w", padx=15, pady=(0, 10))

akzentfarbe_buttons_frame = ctk.CTkFrame(akzentfarbe_karte, fg_color="transparent")
akzentfarbe_buttons_frame.grid(row=2, column=0, sticky="w", padx=10, pady=(0, 15))

_akzentfarbe_buttons = {}

#--- Theme live anwenden ---------------------------------------------------

def _verdunkeln(hex_farbe, faktor=0.75):
    """Macht eine Hex-Farbe etwas dunkler - für den Hover-Effekt des
    Start-Buttons, der zur jeweiligen Akzentfarbe passen soll."""
    if not hex_farbe: return "#326237"
    hex_farbe = str(hex_farbe).strip("#")
    if len(hex_farbe) != 6: return "#326237"
    try:
        r, g, b = (int(hex_farbe[i:i + 2], 16) for i in (0, 2, 4))
        r, g, b = (max(0, min(255, int(kanal * faktor))) for kanal in (r, g, b))
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return "#326237"

from ui import theme as ui_theme

# Neue Unterfenster färben sich nach ihrem Aufbau selbst ein (auch ältere Dialoge, die das nicht vorsehen).
ui_theme.fenster_automatisch_einfaerben()


def _theme_anwenden(neue_hintergrund, neue_sidebar, neue_text):
    """Farbschema anwenden (E37 F1, 12.12.2026). Die Farbwelt berechnet ``ui.theme.farbwelt``; ``ui.theme.anwenden``
    färbt ALLE vorhandenen Widgets um – auch verborgene Seiten und offene Fenster, mit Hover-, Auswahl-, Rahmen-,
    Aufklapp-, Häkchen- und Bildlaufleisten-Farben, Ecken und lesbarer Schrift (Kontrast ≥ 4,5:1). Danach gelten die
    Farben auch als Standard für später erzeugte Widgets (kein grünes Grundthema mehr)."""
    global FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT
    vorher = (copy.copy(ui_theme.palette) if ui_theme.palette.gesetzt
              else ui_theme.farbwelt(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT))
    neu = ui_theme.farbwelt(neue_hintergrund, neue_sidebar, neue_text)
    FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT = neue_hintergrund, neue_sidebar, neue_text
    text_karte = ui_theme.lesbar_auf(neue_text, neu.karte, neu.sidebar, neu.hintergrund)   # eigene Ansichten nutzen alle drei
    text_gedaempft = ui_theme.gedaempft_auf(text_karte, neu.karte, neu.feld, neu.sidebar, neu.hintergrund)

    # Ansichten mit eigener Färbung bekommen die Farbwelt über ihr ``set_theme`` (mit lesbarer Schrift).
    def mensch(widget, p):
        widget.set_theme(background=p.hintergrund, panel=p.karte, panel_alt=p.sidebar, accent=p.sidebar,
                         text=text_karte, muted_text=text_gedaempft, field=p.feld, outline=p.kontur, hover=p.knopf_hover)

    def fitness(widget, p):
        # E41: Schrift wie in Dashboards/FitnessDashboard/ui_kit.farbe – lesbar auf Karte, zweiter Fläche und
        # Hintergrund (die dunklere Leiste hat eigene Schrift), damit Neuaufbau und Umfärbung dieselben Farben nutzen.
        text_fitness = ui_theme.lesbar_auf(p.text_wunsch, p.karte, p.feld, p.hintergrund)
        widget.set_theme(background=p.hintergrund, sidebar=p.sidebar, panel=p.karte, panel_alt=p.feld,
                         accent=p.knopf, field=p.feld, outline=p.kontur, hover=p.knopf_hover, text=text_fitness,
                         muted_text=ui_theme.gedaempft_auf(text_fitness, p.karte, p.feld, p.hintergrund))

    def kalender(widget, p):
        widget.set_theme(background=p.hintergrund, sidebar=p.sidebar, panel=p.karte, panel_alt=p.feld,
                         accent=p.knopf, field=p.feld, outline=p.kontur, hover=p.knopf_hover, text=text_karte)

    # Die Farbvorschau-Knöpfe zeigen bewusst jede Akzentfarbe bzw. die gewählte Farbe.
    ausnahmen = set(_akzentfarbe_buttons.values())
    if _demo_banner is not None:
        ausnahmen.add(_demo_banner)                       # E41: DEMO-Kennzeichnung bleibt in jedem Schema gelb
    ausnahmen.update(globals()[name] for name in ("bg_color_button", "sb_color_button", "txt_color_button")
                     if name in globals())
    ui_theme.anwenden(
        window, neu, alt=vorher, sidebar_wurzeln=(sidebar_frame, notizen_sidebar_frame, jarvis_sidebar_frame),
        sonderfaelle={HumanDevelopmentDashboard: mensch, FitnessDashboard: fitness, KalenderDashboard: kalender},
        ausnahmen=ausnahmen,
    )
    ui_theme.palette_uebernehmen(neu)
    ui_theme.standards_setzen(neu)
    try:
        start_button_main.configure(fg_color=neu.knopf, hover_color=neu.knopf_hover, border_width=1,
                                    border_color=neu.knopf_kontur)
    except Exception:
        pass


def popup_hintergrund_waehler():
    global FARBE_HINTERGRUND, CUSTOM_PRIMARY_COLOR, AKTUELLE_AKZENTFARBE
    farbe = colorchooser.askcolor(title="Wähle die Hintergrundfarbe")
    if farbe and farbe[1]:
        FARBE_HINTERGRUND = farbe[1]
        CUSTOM_PRIMARY_COLOR = None
        AKTUELLE_AKZENTFARBE = "Custom"
        _theme_anwenden(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT)
        _einstellungen_speichern()
        _akzentfarbe_buttons_aktualisieren()

def popup_sidebar_waehler():
    global FARBE_SIDEBAR, CUSTOM_PRIMARY_COLOR, AKTUELLE_AKZENTFARBE
    farbe = colorchooser.askcolor(title="Wähle die Sidebarfarbe")
    if farbe and farbe[1]:
        FARBE_SIDEBAR = farbe[1]
        CUSTOM_PRIMARY_COLOR = None
        AKTUELLE_AKZENTFARBE = "Custom"
        _theme_anwenden(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT)
        _einstellungen_speichern()
        _akzentfarbe_buttons_aktualisieren()

def popup_text_waehler():
    global FARBE_TEXT
    farbe = colorchooser.askcolor(title="Wähle die Textfarbe")
    if farbe and farbe[1]:
        FARBE_TEXT = farbe[1]
        _theme_anwenden(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT)
        _einstellungen_speichern()
        _akzentfarbe_buttons_aktualisieren()
def akzentfarbe_setzen(name):
    """Wird von den Farb-Buttons in den Einstellungen aufgerufen."""
    global AKTUELLE_AKZENTFARBE, CUSTOM_PRIMARY_COLOR
    if name not in AKZENTFARBEN:
        return
    AKTUELLE_AKZENTFARBE = name
    CUSTOM_PRIMARY_COLOR = None
    farben = AKZENTFARBEN[name]
    # For presets, we use a default text color (black for light, white for dark)
    text_f = "black" if AKTUELLE_ERSCHEINUNG == "Hell" else "white"
    _theme_anwenden(farben["hintergrund"], farben["sidebar"], text_f)
    _einstellungen_speichern()
    _akzentfarbe_buttons_aktualisieren()

def _akzentfarbe_buttons_aktualisieren():

    for _name, _knopf in _akzentfarbe_buttons.items():
        if _name == AKTUELLE_AKZENTFARBE:
            _knopf.configure(border_width=3, border_color="white")
        else:
            _knopf.configure(border_width=0)

    bg_color_button.configure(fg_color=FARBE_HINTERGRUND, hover_color=_verdunkeln(FARBE_HINTERGRUND))
    sb_color_button.configure(fg_color=FARBE_SIDEBAR, hover_color=_verdunkeln(FARBE_SIDEBAR))
    txt_color_button.configure(fg_color=FARBE_HINTERGRUND, text_color=FARBE_TEXT)

for _spalte, (_name, _farben) in enumerate(AKZENTFARBEN.items()):
    _knopf = ctk.CTkButton(
        akzentfarbe_buttons_frame, text=_name, width=100,
        fg_color=_farben["hintergrund"], hover_color=_farben["sidebar"],
        text_color="black", corner_radius=10,
        command=lambda n=_name: akzentfarbe_setzen(n),
    )
    _knopf.grid(row=0, column=_spalte, padx=6, pady=6)
    _akzentfarbe_buttons[_name] = _knopf

# Buttons für benutzerdefinierte Farben
bg_color_button = ctk.CTkButton(
    akzentfarbe_buttons_frame, text="Hintergrund", width=100,
    fg_color="grey", text_color="white", corner_radius=10,
    command=popup_hintergrund_waehler,
)
bg_color_button.grid(row=0, column=len(AKZENTFARBEN), padx=6, pady=6)

sb_color_button = ctk.CTkButton(
    akzentfarbe_buttons_frame, text="Sidebar", width=100,
    fg_color="grey", text_color="white", corner_radius=10,
    command=popup_sidebar_waehler,
)
sb_color_button.grid(row=0, column=len(AKZENTFARBEN)+1, padx=6, pady=6)

txt_color_button = ctk.CTkButton(
    akzentfarbe_buttons_frame, text="Text", width=100,
    fg_color="grey", text_color="white", corner_radius=10,
    command=popup_text_waehler,
)
txt_color_button.grid(row=0, column=len(AKZENTFARBEN)+2, padx=6, pady=6)


    #--- Sektion: Erinnerungen ----------------------------------------------
erinnerungen_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)
erinnerungen_karte.grid(row=3, column=0, sticky="ew", padx=20, pady=10)
erinnerungen_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    erinnerungen_karte, text="Erinnerungen", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

def erinnerungen_umschalten():
    global ERINNERUNGEN_AKTIV
    ERINNERUNGEN_AKTIV = bool(erinnerungen_switch.get())
    _einstellungen_speichern()

erinnerungen_switch = ctk.CTkSwitch(
    erinnerungen_karte, text="Erinnerungen an ToDos aktiv (Prüfung alle 30 Sekunden)",
    text_color="white", command=erinnerungen_umschalten
)
erinnerungen_switch.grid(row=1, column=0, sticky="w", padx=15, pady=(0, 15))
if ERINNERUNGEN_AKTIV:
    erinnerungen_switch.select()
else:
    erinnerungen_switch.deselect()

    #--- Sektion: KI & Jarvis (Anbieter, Modellwahl, Verbrauch, Berechtigungen, Protokoll)
from ui.ki_einstellungen import KIEinstellungen
ki_einstellungen_bereich = KIEinstellungen(
    einstellungen_scroll,
    laufzeit=get_local_ai_manager(),
    werkzeug_register=jarvis_tool_registry,
    farbe_karte=FARBE_SIDEBAR,
    bei_katalog_aenderung=lambda: _jarvis_modellmenue_aktualisieren(),
    cloud_erlaubt=SITZUNG.darf(RECHT_KI_CLOUD),
    ki_einrichten=lambda: _ki_einrichten_oeffnen(),        # E41 (wird weiter unten definiert)
)
ki_einstellungen_bereich.grid(row=4, column=0, sticky="ew", padx=20, pady=10)

    #--- Sektion: Datenverwaltung --------------------------------------------
daten_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)

daten_karte.grid(row=5, column=0, sticky="ew", padx=20, pady=10)
daten_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    daten_karte, text="Datenverwaltung", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

ctk.CTkLabel(
    daten_karte,
    text=f"Backups landen im Ordner: {BACKUP_ORDNER}",
    text_color="white", font=ctk.CTkFont("Candara", size=12)
).grid(row=1, column=0, sticky="w", padx=15, pady=(0, 8))

daten_buttons_frame = ctk.CTkFrame(daten_karte, fg_color="transparent")
daten_buttons_frame.grid(row=2, column=0, sticky="w", padx=10, pady=(0, 15))

ctk.CTkButton(
    daten_buttons_frame, text="Backup erstellen", fg_color="#2e7d32",
    hover_color="#1b5e20", command=lambda: backup_erstellen()
).grid(row=0, column=0, padx=6, pady=6)

if SITZUNG.darf(RECHT_DATEN_VERWALTEN):
    ctk.CTkButton(
        daten_buttons_frame, text="Backup wiederherstellen", fg_color="#455a64",
        hover_color="#263238", command=lambda: backup_wiederherstellen()
    ).grid(row=0, column=1, padx=6, pady=6)

    ctk.CTkButton(
        daten_buttons_frame, text="Alle Nutzerdaten löschen", fg_color="#b71c1c",
        hover_color="#7f0000", command=lambda: alle_nutzerdaten_loeschen()
    ).grid(row=0, column=2, padx=6, pady=6)
else:
    ctk.CTkLabel(
        daten_buttons_frame, text="Wiederherstellen und Löschen sind für dieses Konto nicht freigegeben.",
        text_color="white", font=ctk.CTkFont("Candara", size=12)
    ).grid(row=0, column=1, padx=6, pady=6)

    #--- Sektion: Zurücksetzen ------------------------------------------------
reset_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)
reset_karte.grid(row=6, column=0, sticky="ew", padx=20, pady=10)
reset_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    reset_karte, text="Zurücksetzen", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

ctk.CTkButton(
    reset_karte, text="Erscheinungsbild & Akzentfarbe auf Standard zurücksetzen",
    fg_color="#455a64", hover_color="#263238",
    command=lambda: einstellungen_auf_standard_zuruecksetzen()
).grid(row=1, column=0, sticky="w", padx=15, pady=(0, 15))

    #--- Sektion: Info ----------------------------------------------------------
info_karte = ctk.CTkFrame(einstellungen_scroll, fg_color=FARBE_SIDEBAR, corner_radius=12)
info_karte.grid(row=7, column=0, sticky="ew", padx=20, pady=(10, 20))
info_karte.grid_columnconfigure(0, weight=1)

ctk.CTkLabel(
    info_karte, text="Über DLife", text_color="white",
    font=ctk.CTkFont("Candara", size=18, weight="bold")
).grid(row=0, column=0, sticky="w", padx=15, pady=(12, 5))

ctk.CTkLabel(
    info_karte,
    text="Deine persönliche Desktop-App - ToDo, Notizen, Kalender, Hobbytracker,\n"
         "Lernplaner, Jarvis, AI Content Studio und mehr, alles an einem Ort.",
    text_color="white", font=ctk.CTkFont("Candara", size=12), justify="left"
).grid(row=1, column=0, sticky="w", padx=15, pady=(0, 15))



_akzentfarbe_buttons_aktualisieren()


def einstellungen_auf_standard_zuruecksetzen():
    if not messagebox.askyesno(
        "Zurücksetzen",
        "Erscheinungsbild und Akzentfarbe auf die Standardwerte (Dunkel / Grün) zurücksetzen?"
    ):
        return
    erscheinungs_auswahl.set("Dunkel")
    erscheinung_setzen("Dunkel")
    akzentfarbe_setzen(STANDARD_AKZENTFARBE)
    messagebox.showinfo("Zurückgesetzt", "Erscheinungsbild und Akzentfarbe wurden zurückgesetzt.")


#--- Datenverwaltung: Ordner, Backup, Wiederherstellen, Alles löschen ------

def _alle_erforderlichen_datenordner_erstellen():
    """Stellt die von DLive zwingend erwarteten Unterordner wieder her -
    identisch zu den mkdir-Aufrufen ganz oben in dieser Datei. Wird nach
    dem Löschen/Wiederherstellen aufgerufen, damit die App ohne Neustart
    weiterläuft."""
    AKTIVE_TODOS.mkdir(parents=True, exist_ok=True)
    ERLEDIGTE_TODOS.mkdir(parents=True, exist_ok=True)
    GELOESCHTE_TODOS.mkdir(parents=True, exist_ok=True)
    HOBBY_ORDNER.mkdir(parents=True, exist_ok=True)
    LERNPLAN_ORDNER.mkdir(parents=True, exist_ok=True)
    Sql_Pfad.mkdir(parents=True, exist_ok=True)
    AI_CONTENT_STUDIO_ORDNER.mkdir(parents=True, exist_ok=True)


def _datenbank_freigeben():
    """Schließt die SQLite-Verbindung, damit die Datei ersetzt/gelöscht werden
    kann (unter Windows sonst gesperrt). Der nächste Zugriff öffnet sie neu."""
    DatabaseManager.reset()


def _nach_datenwechsel_neu_laden():
    """Ordner wiederherstellen, Datenbank neu öffnen und Listen aktualisieren."""
    global db_manager
    _alle_erforderlichen_datenordner_erstellen()
    db_manager = DatabaseManager()
    todo_service.db = db_manager
    note_service.db = db_manager
    dlive_tools.todo_service.db = db_manager
    dlive_tools.note_service.db = db_manager
    hobbys_laden()
    lernplaene_laden()
    todoseite_laden()
    uptade_progressbar()
    # Tresor sperren: Ein entsperrter Stand im Speicher würde sonst beim nächsten Speichern die eingespielte
    # (bzw. gelöschte) Tresor-Datei überschreiben (E34 Paket E).
    passwortmanager.sperren("Gesperrt – die Daten wurden ersetzt; bitte neu entsperren.")


def backup_erstellen():
    """Packt die Daten des angemeldeten Nutzers (ohne bisherige Backups und
    ohne Verwaltungsordner) in eine neue Zip-Datei im Ordner 'Backups'."""
    try:
        ziel = backup_service.backup_erstellen(Data_Pfad, BACKUP_ORDNER)
    except backup_service.BackupFehler as fehler:
        log.error("Backup fehlgeschlagen: %s", fehler)
        messagebox.showerror("Backup fehlgeschlagen", str(fehler))
        return
    messagebox.showinfo("Backup erstellt", f"Backup gespeichert unter:\n{ziel}")


def backup_wiederherstellen():
    """Ersetzt die aktuellen Daten durch ein Backup. Das Archiv wird zuerst
    geprüft; vor dem Austausch entsteht automatisch eine Sicherheitskopie des
    bisherigen Standes, aus der bei einem Fehler zurückgerollt wird."""
    if not SITZUNG.darf(RECHT_DATEN_VERWALTEN):
        messagebox.showinfo("Nicht freigegeben", "Dieses Konto darf keine Backups einspielen.")
        return
    zip_pfad = filedialog.askopenfilename(
        title="Backup auswählen",
        filetypes=[("DLive Backup", "*.zip")],
        initialdir=str(BACKUP_ORDNER) if BACKUP_ORDNER.exists() else str(Data_Pfad),
    )
    if not zip_pfad:
        return
    try:
        anzahl = backup_service.backup_pruefen(Path(zip_pfad))
    except backup_service.BackupFehler as fehler:
        messagebox.showerror("Backup ungültig", f"Es wurde nichts verändert.\n\n{fehler}")
        return
    if not messagebox.askyesno(
        "Backup wiederherstellen",
        f"Das Backup enthält {anzahl} Dateien.\n\n"
        "Alle aktuellen Daten werden durch den Inhalt dieses Backups ERSETZT.\n"
        "Vorher wird automatisch eine Sicherheitskopie des jetzigen Standes angelegt.\n\n"
        "Fortfahren?"
    ):
        return
    try:
        sicherung = backup_service.backup_wiederherstellen(
            Path(zip_pfad), Data_Pfad, BACKUP_ORDNER, vorher=_datenbank_freigeben
        )
    except backup_service.BackupFehler as fehler:
        log.error("Wiederherstellung fehlgeschlagen: %s", fehler)
        _nach_datenwechsel_neu_laden()
        messagebox.showerror("Wiederherstellung fehlgeschlagen", str(fehler))
        return
    _nach_datenwechsel_neu_laden()
    messagebox.showinfo(
        "Wiederhergestellt",
        "Das Backup wurde eingespielt.\n\n"
        f"Sicherheitskopie des vorherigen Standes: {sicherung.name}\n\n"
        "Ein Neustart von DLive wird empfohlen, damit auch Bereiche wie "
        "Jarvis-Chats sicher den neuen Stand zeigen."
    )


def alle_nutzerdaten_loeschen():
    """Löscht unwiderruflich die Daten des angemeldeten Nutzers (ToDos, Notizen,
    Hobbys, Lernpläne, Jarvis-Chats, ...). Backups, Benutzerkonten und die Daten
    anderer Konten bleiben erhalten. Erst Ja/Nein, dann Eintippen von "LÖSCHEN"."""
    if not SITZUNG.darf(RECHT_DATEN_VERWALTEN):
        messagebox.showinfo("Nicht freigegeben", "Dieses Konto darf seine Daten nicht selbst löschen.")
        return
    if not messagebox.askyesno(
        "Alle Nutzerdaten löschen?",
        "Das löscht WIRKLICH ALLES: ToDos, Notizen, Hobbys, Lernpläne, Jarvis-Chats\n"
        "und Karten.\n\n"
        "Vorhandene Backups im Ordner 'Backups' bleiben erhalten.\n\n"
        "Dieser Schritt kann NICHT rückgängig gemacht werden.\n"
        "Tipp: Erstelle vorher ein Backup, falls du unsicher bist.\n\n"
        "Wirklich fortfahren?",
        icon="warning",
    ):
        return

    eingabe = ctk.CTkInputDialog(
        text='Zur endgültigen Bestätigung "LÖSCHEN" eintippen:',
        title="Endgültig löschen",
    ).get_input()

    if not eingabe or eingabe.strip().upper() != "LÖSCHEN":
        messagebox.showinfo("Abgebrochen", "Es wurde nichts gelöscht.")
        return

    nicht_geloescht = backup_service.daten_loeschen(Data_Pfad, BACKUP_ORDNER, vorher=_datenbank_freigeben)
    _nach_datenwechsel_neu_laden()
    log.warning("Nutzerdaten gelöscht (nicht löschbar: %s)", len(nicht_geloescht))
    if nicht_geloescht:
        messagebox.showwarning(
            "Teilweise gelöscht",
            "Diese Einträge waren gesperrt und konnten nicht gelöscht werden:\n"
            + "\n".join(nicht_geloescht)
        )
        return
    messagebox.showinfo(
        "Gelöscht",
        "Alle Nutzerdaten wurden gelöscht.\n\nEin Neustart von DLive wird empfohlen, "
        "damit auch noch offene Ansichten (z.B. Jarvis) den leeren Stand zeigen."
    )


#--- Einstellungen-Box oben rechts (Dark Mode/Light Mode/Backup/Abmelden) --

def _einstellungen_oeffnen():
    app.show_frame(einstellungen_frame)
    ki_einstellungen_bereich.aktualisieren()


def einstellungen_auswahl_reagieren(auswahl):
    if auswahl == "Einstellungen":
        _einstellungen_oeffnen()
    elif auswahl == "Einrichtung":
        _einrichtung_oeffnen()
    elif auswahl == "Hilfe & Support":
        _hilfe_oeffnen()
    elif auswahl == "Dark Mode":
        erscheinungs_auswahl.set("Dunkel")
        erscheinung_setzen("Dunkel")
    elif auswahl == "Light Mode":
        erscheinungs_auswahl.set("Hell")
        erscheinung_setzen("Hell")
    elif auswahl == "Backup":
        backup_erstellen()
    elif auswahl in ("Abmelden", "Beenden"):
        _abmelden_oder_beenden()
    einstellungen_box.set("Einstellungen")

einstellungen_box.configure(command=einstellungen_auswahl_reagieren)


#--- Konto-Menü oben links: Passwort, Administration, Abmelden / Konten einrichten ---

def _abmelden_oder_beenden():
    if not SITZUNG.mehrbenutzer:
        if messagebox.askyesno("Beenden", "DLive wirklich schließen?"):
            window.destroy()
        return
    if not messagebox.askyesno(
        "Abmelden", f"{BENUTZER.name} abmelden?\n\nOffene Desktop-Widgets dieses Kontos werden geschlossen."
    ):
        return
    widget_sitzung.sitzung_beenden()
    log.info("Abmeldung")
    starter_aufrufen()          # Anmeldefenster für das nächste Konto
    window.destroy()


def _konten_einrichten():
    if SITZUNG.mehrbenutzer:
        return
    if not messagebox.askyesno(
        "DLife mit Passwort schützen",
        "Du legst jetzt dein Besitzerkonto an. Es behält alle bisherigen Daten, und DLife fragt danach "
        "bei jedem Start nach deinem Passwort.\n\n"
        "Wichtig: Wer dieses Konto anlegt, verwaltet DLife auf diesem Rechner. Richte es deshalb selbst ein. "
        "Ein vergessenes Passwort lässt sich nicht zurückholen.\n\n"
        "DLife wird dafür geschlossen und nach der Einrichtung neu gestartet.\n\nFortfahren?"
    ):
        return
    starter_aufrufen("--konto-einrichten")
    window.destroy()


def _passwort_aendern():
    from ui.anmeldung import passwort_dialog

    def pruefen(werte):
        altes, neues, wiederholung = werte
        if neues != wiederholung:
            raise ValueError("Die beiden neuen Passwörter stimmen nicht überein.")
        benutzer_verwaltung.passwort_aendern(BENUTZER, altes, neues)

    if passwort_dialog(window, "Passwort ändern",
                       ["Bisheriges Passwort", "Neues Passwort", "Neues Passwort wiederholen"], pruefen):
        messagebox.showinfo("Passwort geändert", "Dein Passwort wurde geändert.")


def _schnittstellen_status():
    """Echte Probeaufrufe gegen die Schnittstellen DIESES Kontos (läuft im Hintergrund-Thread).
    Liefert (Name, erreichbar, Hinweis) - nichts wird als erreichbar gemeldet, was nicht geantwortet hat."""
    ergebnis = []
    manager = get_local_ai_manager().model_manager
    for provider in manager.anbieter():
        if not provider.konfiguriert():
            ergebnis.append((provider.bezeichnung, False, "nicht eingerichtet"))
            continue
        status = manager.verbindung_pruefen(provider.id)
        ergebnis.append((provider.bezeichnung, status.ok, status.meldung))
    if not (microsoft_dienst.konfig.eingerichtet and microsoft_dienst.auth.angemeldet):
        ergebnis.append(("Microsoft Graph", False, "nicht verbunden"))
    else:
        try:
            microsoft_dienst.mail.profil()
            ergebnis.append(("Microsoft Graph", True, "angemeldet, Profil abrufbar"))
        except Exception as fehler:
            ergebnis.append(("Microsoft Graph", False, str(fehler)[:200]))
    if not mail_processor.config.ist_konfiguriert:
        ergebnis.append(("E-Mail (IMAP)", False, "nicht eingerichtet"))
    else:
        from mail.client import ImapMailClient, MailClientFehler
        try:
            ImapMailClient(mail_processor.config).hole_letzte_mails(1)     # nur lesend
            ergebnis.append(("E-Mail (IMAP)", True, f"Anmeldung an {mail_processor.config.imap_host} erfolgreich"))
        except MailClientFehler as fehler:
            ergebnis.append(("E-Mail (IMAP)", False, str(fehler)[:200]))
    return ergebnis


admin_frame = None
if SITZUNG.darf(RECHT_SYSTEM_EINSEHEN):
    from ui.admin_zentrum import AdminZentrum
    admin_frame = AdminZentrum(
        window, akteur=BENUTZER, mehrbenutzer=SITZUNG.mehrbenutzer, verwaltung=benutzer_verwaltung,
        zaehler=nutzungszaehler, farbe_hintergrund=FARBE_HINTERGRUND, farbe_karte=FARBE_SIDEBAR,
        api_status=_schnittstellen_status, konto_einrichten=_konten_einrichten,
    )
    admin_frame.grid(row=2, column=1, sticky="nsew", padx=10)
    admin_frame.grid_forget()


def _administration_oeffnen():
    if admin_frame is None:
        return
    app.show_frame(admin_frame)
    admin_frame.aktualisieren()


def konto_auswahl_reagieren(auswahl):
    if auswahl == "Passwort ändern":
        _passwort_aendern()
    elif auswahl == _ADMIN_SEITE:
        _administration_oeffnen()
    elif auswahl == "Abmelden":
        _abmelden_oder_beenden()
    elif auswahl == _SCHUETZEN:
        _konten_einrichten()
    acc_box.set(_KONTO_TITEL)

acc_box.configure(command=konto_auswahl_reagieren)

beste_schule_frame = BesteSchuleDashboard(
    window, data_pfad=Data_Pfad,
    farbe_hintergrund=FARBE_HINTERGRUND, farbe_sidebar=FARBE_SIDEBAR,
    corner_radius=0, height=800, width=1200,
)
beste_schule_frame.grid(row=2, column=1, sticky="nsew", padx=10)
beste_schule_frame.grid_forget()


# --- E41: Einrichtung sichtbar machen – KI, Schule, Mail mit Status, Test und direktem Weg zur Einrichtung ----------
from Dashboards.BesteSchule import config as _bs_config
from src.infrastructure.ai.modellkatalog import ist_installiert as _modell_installiert
from src.infrastructure.ai.ollama_client import OllamaClient
from ui.einrichtung import Aktion as _EinrichtungsAktion, EinrichtungsSeite, EinrichtungsSteuerung, StatusKarte
from ui.ki_modellverwaltung import KIModellverwaltung

_ki_fenster = None


def _ki_einrichten_oeffnen():
    """Fenster „KI einrichten“ – höchstens einmal offen; ein zweiter Aufruf holt es nach vorn."""
    global _ki_fenster
    if _ki_fenster is not None and _ki_fenster.winfo_exists():
        _ki_fenster.deiconify()
        _ki_fenster.lift()
        _ki_fenster.focus_force()
        return
    manager = get_local_ai_manager().model_manager
    _ki_fenster = KIModellverwaltung(
        window, basis_url=get_local_ai_manager().client.base_url,
        bevorzugt_holen=lambda: manager.bevorzugtes_modell,
        bei_auswahl=_jarvis_modell_waehlen,
        bei_aenderung=lambda: (einrichtung_steuerung.ki_pruefen(), _coding_model_refresh()),
    )


def _jarvis_bevorzugtes_anwenden(name):
    if not name:
        jarvis_model_menu.set("Auto")
        return
    werte = list(jarvis_model_menu.cget("values"))
    if name not in werte:
        jarvis_model_menu.configure(values=[*werte, name])
    jarvis_model_menu.set(name)


def _jarvis_modell_waehlen(name):
    """„Für Jarvis verwenden“ (bzw. '' = automatisch): dauerhaft merken und sofort im Jarvis-Menü wählen."""
    get_local_ai_manager().model_manager.bevorzugtes_modell_setzen(name)
    _jarvis_bevorzugtes_anwenden(name)


def _ki_status_erhalten(laufzeit):
    wunsch = get_local_ai_manager().model_manager.bevorzugtes_modell
    if wunsch and laufzeit.laeuft and _modell_installiert(wunsch, laufzeit.modelle):
        _jarvis_bevorzugtes_anwenden(wunsch)


def _schule_einrichten_oeffnen():
    app.show_frame(beste_schule_frame)
    beste_schule_frame.verbinden_zeigen()


def _mail_einrichten_oeffnen():
    _kommunikation_oeffnen()
    kommunikation.einrichtung_oeffnen()


einrichtung_steuerung = EinrichtungsSteuerung(
    window, daten_pfad=Data_Pfad, schule_token_holen=lambda: _bs_config.token_laden(Data_Pfad),
    mail_config_holen=lambda: mail_processor.config, schule_oeffnen=_schule_einrichten_oeffnen,
    mail_oeffnen=_mail_einrichten_oeffnen, ki_fenster_oeffnen=_ki_einrichten_oeffnen,
    ki_client=OllamaClient(base_url=get_local_ai_manager().client.base_url, timeout=2.0),
    bei_ki_status=_ki_status_erhalten,
)
# Statuskarten direkt in den Bereichen: Jarvis (KI), Schule, Kommunikation (Mail)
# Nur bei Bedarf sichtbar (Praxistest 13.12.): KI, wenn Jarvis nicht arbeiten kann; Schule/Mail nur bei Störung.
jarvis_ki_karte = einrichtung_steuerung.registrieren(
    "ki", StatusKarte(jarvis_frame, kompakt=True, nur_bei_bedarf=True)).platzieren(
    row=1, column=0, sticky="ew", padx=10, pady=(0, 8))
schule_status_karte = beste_schule_frame.statuskarte_einbauen(
    einrichtung_steuerung.registrieren("schule", StatusKarte(beste_schule_frame, kompakt=True, nur_bei_bedarf=True)))
beste_schule_frame.bei_verbindung_geaendert = lambda: einrichtung_steuerung.zugang_geaendert("schule")
mail_status_karte = einrichtung_steuerung.registrieren(
    "mail", StatusKarte(kommunikation.kopf, kompakt=True, nur_bei_bedarf=True)).platzieren(
    row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
_befehle = kommunikation.seite("DLive-Befehle")
_befehle.verbindung_testen = lambda: einrichtung_steuerung.mail_testen(rueckmeldung=_befehle.testergebnis_zeigen)
_befehle.bei_aenderung = lambda: einrichtung_steuerung.zugang_geaendert("mail")

einrichtung_frame = EinrichtungsSeite(
    window, farbe_hintergrund=FARBE_HINTERGRUND, steuerung=einrichtung_steuerung,
    weitere=[_EinrichtungsAktion("Einstellungen öffnen", lambda: _einstellungen_oeffnen())],
)
einrichtung_frame.grid(row=2, column=1, sticky="nsew", padx=10)
einrichtung_frame.grid_forget()


def _einrichtung_oeffnen():
    app.show_frame(einrichtung_frame)
    einrichtung_frame.aktualisieren()


window.after(1500, einrichtung_steuerung.ki_pruefen)      # nur lokal (localhost) – lädt nie etwas herunter


# --- E41: Nutzungsbedingungen, Ersteinrichtung, Demo-Modus, Hilfe & Support -------------------------------------------
from src.application.services import einfuehrung as _einfuehrung
from src.application.services import zustimmung as _zustimmung
from ui.einfuehrung import EinfuehrungsFenster
from ui import ersteinrichtung as _ersteinrichtung_ui
from ui.einrichtung import Aktion as _Aktion
from ui.hilfe import HilfeSeite
from ui.hintergrund import Hintergrund as _Hintergrund
from ui.rechtliches import ZustimmungsFenster

_e41_arbeiter = _Hintergrund(window)


def _profil_gesetzt(name):
    willkommen_label.configure(text=_begruessung(name))


def _besitzerkonto_anlegen(name, passwort):
    if SITZUNG.mehrbenutzer:
        return "Es gibt bereits Konten – weitere legt die Verwaltung unter „Administration“ an."
    try:
        benutzer_verwaltung.ersteinrichtung(name, passwort)
    except ValueError as fehler:              # BenutzerFehler, Passwortregeln
        return str(fehler)
    log.info("Besitzerkonto in der Ersteinrichtung angelegt")
    return None


def _demo_starten():
    if _demo.ist_demo():
        messagebox.showinfo("Demo", "Du bist bereits im Demo-Modus.")
        return
    _demo_meldung = messagebox.showinfo
    _e41_arbeiter.starten(_demo.starten, lambda _p: _demo_meldung(
        "Demo gestartet", "Die Demo öffnet sich in einem eigenen Fenster (gelb als DEMO markiert). Deine echten "
        "Daten sind davon nicht betroffen."), lambda fehler: messagebox.showerror(
        "Demo", f"Die Demo konnte nicht gestartet werden:\n{fehler}"), name="demo-start")


def _demo_zuruecksetzen():
    if not messagebox.askyesno("Demo zurücksetzen", "Alle Änderungen in der Demo verwerfen und die Beispieldaten neu "
                               "anlegen? Deine echten Daten sind davon nicht betroffen.\n\nBitte vorher ein offenes "
                               "Demo-Fenster schließen."):
        return
    _e41_arbeiter.starten(lambda: _demo.vorbereiten(neu=True), lambda _o: messagebox.showinfo(
        "Demo zurückgesetzt", "Die Demo ist wieder im Ausgangszustand."), lambda fehler: messagebox.showerror(
        "Demo", f"Zurücksetzen nicht möglich (ist noch ein Demo-Fenster offen?):\n{fehler}"), name="demo-reset")


def _einrichtungscheck_oeffnen():
    """Kurze Einrichtungsprüfung – zeigt nur, was fehlt (nur für ganz neue Nutzer automatisch)."""
    return _ersteinrichtung_ui.oeffnen(window, Data_Pfad, _ersteinrichtung_ui.Aktionen(
        status=einrichtung_steuerung.status,
        einrichten={"ki": _ki_einrichten_oeffnen, "schule": _schule_einrichten_oeffnen, "mail": _mail_einrichten_oeffnen},
        profil_gesetzt=_profil_gesetzt,
        besitzerkonto_anlegen=None if SITZUNG.mehrbenutzer else _besitzerkonto_anlegen), mehrbenutzer=SITZUNG.mehrbenutzer)


def _einfuehrung_abspielen():
    fehler = _einfuehrung.abspielen(_einfuehrung.laden())
    if fehler:
        messagebox.showinfo("Einführungsvideo", fehler)


def _mail_senden(an, betreff, text):
    from mail.postfach import Entwurf, Postfach
    return Postfach(mail_processor.config).senden(Entwurf(an=an, betreff=betreff, text=text))


hilfe_frame = HilfeSeite(
    window, farbe_hintergrund=FARBE_HINTERGRUND, farbe_karte=FARBE_SIDEBAR, datenordner=Data_Pfad,
    sicherungen=BACKUP_ORDNER, konto=BENUTZER.name if SITZUNG.mehrbenutzer else "lokal",
    einfuehrung_abspielen=_einfuehrung_abspielen if _einfuehrung.laden().vorhanden else None,
    demo_starten=None if _demo.ist_demo() else _demo_starten,
    demo_zuruecksetzen=None if _demo.ist_demo() else _demo_zuruecksetzen,
    mail_bereit=lambda: bool(mail_processor.config.ist_konfiguriert), mail_senden=_mail_senden)
hilfe_frame.grid(row=2, column=1, sticky="nsew", padx=10)
hilfe_frame.grid_forget()


def _hilfe_oeffnen():
    app.show_frame(hilfe_frame)
    hilfe_frame.aktualisieren()


# Einstellungen: Einrichtung, Hilfe und Support-Kontakt (E41 – nicht mehr in der Seitenleiste)
from src.application.services.produkt import produkt as _produkt
hilfe_karte = ui_theme.Karte(einstellungen_scroll, "Einrichtung, Hilfe & Support",
                             "KI, Schule und Mail einrichten oder prüfen; Hilfe, Einführungsvideo und Rechtliches. "
                             + _produkt().support_text(), farbe=FARBE_SIDEBAR)
hilfe_karte.grid(row=8, column=0, sticky="ew", padx=20, pady=(0, 20))
_hilfe_knoepfe = ctk.CTkFrame(hilfe_karte.inhalt, fg_color="transparent")
_hilfe_knoepfe.grid(row=0, column=0, sticky="w")
ui_theme.knopf(_hilfe_knoepfe, "Einrichtung öffnen", lambda: _einrichtung_oeffnen(), breite=190).grid(row=0, column=0, padx=(0, 8))
ui_theme.knopf(_hilfe_knoepfe, "Hilfe & Support öffnen", lambda: _hilfe_oeffnen(), breite=200).grid(row=0, column=1)

for _aktion in (((_Aktion("Demo ansehen", lambda: _demo_starten()),) if not _demo.ist_demo() else ()) +
                (_Aktion("Hilfe & Support", lambda: _hilfe_oeffnen()),)):     # Abnahmetest B12: kein Doppelknopf
    einrichtung_frame.aktion_hinzufuegen(_aktion)


def _erster_start():
    """Nur für ganz neue Nutzer: Einführungsvideo (falls vorhanden) → Nutzungsbedingungen/Datenschutz bestätigen →
    kurze Einrichtungsprüfung (nur Fehlendes). Ein schon benutztes Konto wird nie eingerichtet; es bestätigt nur neue
    Versionen der Rechtstexte. Im Demo-Modus nichts davon."""
    if _demo.ist_demo():
        return
    stand = _Ersteinrichtung(Data_Pfad)
    if _BESTEHENDE_NUTZUNG and stand.noetig:
        stand.als_bestehend_markieren()
    einfuehrung = _einfuehrung.laden()
    if stand.automatisch_zeigen and einfuehrung.vorhanden and not stand.einfuehrung_gesehen:
        stand.einfuehrung_gesehen_merken()
        EinfuehrungsFenster(window, einfuehrung=einfuehrung, weiter=_zustimmung_pruefen, automatisch_abspielen=True)
    else:
        _zustimmung_pruefen()


def _zustimmung_pruefen():
    protokoll = _zustimmung.ZustimmungsProtokoll(Data_Pfad)
    fehlend = protokoll.fehlende()
    if fehlend:
        ZustimmungsFenster(window, protokoll=protokoll, dokumente=fehlend,
                           konto=BENUTZER.name if SITZUNG.mehrbenutzer else "lokal",
                           bei_bestaetigt=_einrichtung_pruefen, bei_abgelehnt=window.destroy)
    else:
        _einrichtung_pruefen()


def _einrichtung_pruefen():
    stand = _Ersteinrichtung(Data_Pfad)
    if stand.automatisch_zeigen:
        stand.automatisch_gezeigt()
        _einrichtungscheck_oeffnen()


window.after(900, _erster_start)
    #Buttons schleifen:
    #Sidebar Buttons:
seitenbuttons = {
    "Start": startseite_frame,
    "Todo": todo_frame,
    "Notizen": notizen_frame,
    "Kalender":kalender_frame,
    "Hobbytracker": hobbytracker_frame,
    "Lernplaner":lernplaner_frame,
    "Schule": beste_schule_frame,
    "Jarvis": jarvis_frame,
    "Fitness": fitness_frame,
    "Entwicklung": human_development_frame,      # E37 F2: Human Development als eigener Bereich
    "Kommunikation": mail_frame,
    "Passwörter": passwort_frame,
    "Einstellungen": _einstellungen_oeffnen,
    
    }
if admin_frame is not None:
    seitenbuttons[_ADMIN_SEITE] = _administration_oeffnen


def _mit_zaehlung(seite, befehl):
    """Zählt das Öffnen eines Bereichs (nur DASS, keine Inhalte) und führt ihn dann aus."""
    def ausfuehren():
        nutzungszaehler.erfassen(BENUTZER.id, seite)
        befehl()
    return ausfuehren


def _kommunikation_oeffnen():
    """Bereich zeigen; der sichtbare Reiter lädt beim ersten Öffnen selbst (das Postfach ruft dann ab)."""
    app.show_frame(mail_frame)
    kommunikation.beim_zeigen()


_seiten_befehle = {}
for seite, frame in seitenbuttons.items():
    if seite in SEITEN_RECHTE and not SITZUNG.darf(SEITEN_RECHTE[seite]):
        continue        # dieser Bereich ist für die Rolle des Kontos nicht freigegeben
    if seite == "Start":
        befehl = _startseite_oeffnen                # E37 F2: Startseite „Heute“
    elif seite == "Entwicklung":
        befehl = _human_development_starten
    elif seite == "Fitness":
        befehl = _fitness_starten
    elif seite == "Kommunikation":
        befehl = _kommunikation_oeffnen
    elif callable(frame):
        befehl = frame
    else:
        befehl = lambda f=frame: app.show_frame(f)
    befehl = _mit_zaehlung(seite, befehl)
    _seiten_befehle[seite] = befehl
    button = ctk.CTkButton(sidebar_frame, text=seite, command=befehl)
    button.pack(pady=10, padx=10, fill="x")
    #Todo Buttons:
todo_buttons = {
    "Erledigt": todo_erledigt,
    "Löschen": todo_loeschen,
    "Bearbeiten": todo_bearbeiten,
    "zu Ordner hinzufügen": todo_kategorie_setzen,
    "Datum hinzufügen/ändern": todo_datum_setzen,
    "Uhrzeit hinzufügen": todo_uhrzeit_setzen,
    "Erinnern wann?": todo_erinnerung_setzen,
    "Anpinnen": todo_anpinnen,
    "Jarvis fragen": todo_jarvis_fragen,
    "Erledigt anzeigen": todo_erledigt_anzeigen,
    "Desktop-Widget erstellen": todo_desktop_widget_erstellen,
    }
for button_text, command in todo_buttons.items():
    button = ctk.CTkButton(
        todo_buttons_frame,
        text=button_text,
        command=command,
        fg_color="#4CAF50",
        hover_color="#45a049",
        text_color="black",
        font=ctk.CTkFont("Candara", 13, "bold"),
        height=34,
    )
    button.pack(pady=5, padx=8, fill="x")

notizen_buttons={
    "neuer Ordner":ordner_erstellen_notizen,
    "Alle Notizen anzeigen":notizen_alle_anzeigen,
    "Alle Ordner anzeigen":popup_auswahl_ordner_notiz,
    "Favoriten anzeigen":notizen_favoriten_anzeigen,
    "Angepinnte anzeigen":notizen_angepinnte_anzeigen,
    "Archiv anzeigen":notizen_archiv_anzeigen,
    "Papierkorb":notizen_papierkorb_anzeigen,
    }

for  text,command in notizen_buttons.items():
    button=ctk.CTkButton(notizen_sidebar_frame,text=text,command=command )
    button.pack(padx=3, pady=16, fill="x")

jarvis_sidebar_frame_buttons={
    "neuer Ordner":ordner_erstellen,
    "Alle Ordner anzeigen":popup_auswahl_ordner_jarvis,
    "Favoriten anzeigen":chats_favoriten_anzeigen,
    "Angepinnte anzeigen":chats_angepinnte_anzeigen,
    "Papierkorb":chats_papierkorb_anzeigen,
    
    }

for  text,command in jarvis_sidebar_frame_buttons.items():
    button=ctk.CTkButton(jarvis_sidebar_frame,text=text,command=command )
    button.pack(padx=3, pady=20, fill="x")

_theme_anwenden(FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_TEXT)
_akzentfarbe_buttons_aktualisieren()

hobbys_laden()
lernplaene_laden()
todoseite_laden()
uptade_progressbar()
_erinnerungen_pruefen()
_todo_sync_pruefen()

try:
    mail_dashboard.aktualisieren()
except Exception as _mail_start_fehler:
    print(f"Mail-Start-Abruf uebersprungen: {_mail_start_fehler}")

window.after(100, _poll_coding_agent_messages)
if os.environ.get("DLIVE_SMOKE_TEST") == "1":
    # Automatischer Start-Test: gesamte Oberfläche aufbauen, Schritte abarbeiten, schließen.
    #   DLIVE_SMOKE_SEITE=<Name>|alle   öffnet Seiten wie ein Klick in der Seitenleiste
    #   DLIVE_SMOKE_REITER=<Name>       Reiter innerhalb von "Kommunikation"/"Wissen"
    #   DLIVE_SMOKE_SCROLL=<0..1>       scrollt die Einstellungsseite
    #   DLIVE_SMOKE_AKZENT=<Name>       setzt eine Akzentfarbe (z. B. "Grün")
    #   DLIVE_SMOKE_SCREENSHOT=<Datei>  speichert ein Bild des Fensters (für Doku/Tests)
    # Die Schritte laufen strikt nacheinander: Jeder plant erst nach seinem Ende den
    # nächsten. Parallele Timer konnten sich überholen (Fenster zu, bevor das Bild entstand).
    _smoke_seite = os.environ.get("DLIVE_SMOKE_SEITE", "")
    _smoke_bild = os.environ.get("DLIVE_SMOKE_SCREENSHOT", "")
    _smoke_schritte = []      # (Pause davor in ms, Funktion)

    if os.environ.get("DLIVE_SMOKE_AKZENT") in AKZENTFARBEN:
        _smoke_schritte.append((400, lambda: akzentfarbe_setzen(os.environ["DLIVE_SMOKE_AKZENT"])))
    if _smoke_seite == "alle":
        _smoke_schritte.extend((350, _befehl) for _befehl in _seiten_befehle.values())
    elif _smoke_seite in _seiten_befehle:
        _smoke_schritte.append((500, _seiten_befehle[_smoke_seite]))
        if _smoke_seite == "Kommunikation" and os.environ.get("DLIVE_SMOKE_REITER"):
            _smoke_schritte.append((400, lambda: kommunikation.zeige(os.environ["DLIVE_SMOKE_REITER"])))
        if _smoke_seite == "Einstellungen" and os.environ.get("DLIVE_SMOKE_SCROLL"):
            _smoke_schritte.append((400, lambda: einstellungen_scroll._parent_canvas.yview_moveto(
                float(os.environ["DLIVE_SMOKE_SCROLL"]))))
    if os.environ.get("DLIVE_SMOKE_NOTIZEN") == "1":
        def _smoke_notizen_klickpfad():
            """Notizen v2 über die ECHTEN Editor-Felder und Handler (ohne Dialoge): füllen → speichern →
            neu → laden. Ausgabe als JSON-Zeile für tests/test_start.py (nur Wegwerf-Datenordner)."""
            neue_notiz()
            notizen_schreib_ueberschrift.insert(0, "Smoke-Notiz")
            notizen_schreib_notizen.insert("1.0", "Inhalt der Smoke-Notiz")
            notizen_tags_eingabe.insert(0, "#Schule, Geschichte")
            notizen_kategorie_auswahl.set("Lernen")
            notiz_meta["angepinnt"] = True
            notiz_meta["favorit"] = True
            notiz_speichern(meldung=False)
            gespeichert = note_service.get_note(current_notiz_file)
            neue_notiz()
            nach_neu = [notizen_tags_eingabe.get(), notizen_kategorie_auswahl.get()]
            notiz_laden(gespeichert.id)
            print("SMOKE_NOTIZEN " + json.dumps({
                "db": {"titel": gespeichert.titel, "tags": gespeichert.tags, "kategorie": gespeichert.kategorie,
                       "angepinnt": bool(gespeichert.angepinnt), "favorit": bool(gespeichert.favorit),
                       "archiviert": bool(gespeichert.archiviert)},
                "nach_neu": nach_neu,
                "geladen": {"titel": notizen_schreib_ueberschrift.get(), "tags": notizen_tags_eingabe.get(),
                            "kategorie": notizen_kategorie_auswahl.get(),
                            "knopf_anpinnen": notiz_arbeiten_anpinnen_button.cget("text"),
                            "knopf_favorit": notiz_arbeiten_favorit_button.cget("text")},
                "liste": [note_id for note_id, _ in _alle_notizen_finden()],
            }, ensure_ascii=False), flush=True)

        _smoke_schritte.append((300, _smoke_notizen_klickpfad))

    def _smoke_nach_vorne():
        window.attributes("-topmost", True)
        window.lift()

    def _smoke_bild_speichern():
        from PIL import ImageGrab
        window.update_idletasks()
        x, y = window.winfo_rootx(), window.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + window.winfo_width(), y + window.winfo_height())).save(_smoke_bild)

    if _smoke_bild:
        _smoke_schritte.extend([(700, _smoke_nach_vorne), (600, _smoke_bild_speichern)])
    _smoke_schritte.append((1200 if _smoke_schritte else 2500, lambda: None))

    def _smoke_weiter():
        if not _smoke_schritte:
            window.destroy()
            return
        _pause, _schritt = _smoke_schritte.pop(0)

        def _ausfuehren():
            try:
                _schritt()
            finally:
                _smoke_weiter()       # auch nach einem Fehler weiter: der Test sieht den Traceback und endet zügig

        window.after(_pause, _ausfuehren)

    _smoke_weiter()
window.mainloop()