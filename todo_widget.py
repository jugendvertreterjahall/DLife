# -*- coding: utf-8 -*-
"""
todo_widget.py - eigenständiges DLive-ToDo-Widget (läuft als eigener Prozess)
"""
from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import traceback
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

# ---------------------------------------------------------------------------
# Pfade und Konstanten
# ---------------------------------------------------------------------------
BASIS_PFAD = Path(__file__).resolve().parent
# Datenordner des angemeldeten Kontos: DLive gibt ihn dem Widget beim Start mit
# (Mehrbenutzerbetrieb). Ohne Vorgabe gilt wie bisher <DLive-Ordner>/Daten.
DATA_PFAD = Path(os.environ.get("DLIVE_DATA_DIR") or (BASIS_PFAD / "Daten"))
EINSTELLUNGEN_DATEI = DATA_PFAD / "app_einstellungen.json"   # schreibt DLive
ZUSTAND_DATEI = DATA_PFAD / "todo_widget_zustand.json"       # nur Fensterlage/Filter
LOG_DATEI = DATA_PFAD / "todo_widget.log"
ICON_PNG = BASIS_PFAD / "Assets" / "Icon.png"
ICON_ICO = DATA_PFAD / "todo_widget.ico"

PORT = 47831                 # nur lokal; verhindert, dass das Widget doppelt läuft
POLL_MS = 3000               # so oft wird die Datenbank auf Änderungen geprüft
MIN_B, MIN_H = 320, 420
RUNDE_ECKEN = True           # False = eckiges Fenster ohne Transparenz-Trick
KEY_FARBE = "#010203"        # wird unter Windows unsichtbar (runde Ecken)
FAMILIE = "Segoe UI"
FILTER = ("Offen", "Fällig", "Erledigt")
WOCHENTAGE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
PRIO_RANG = {"Hoch": 0, "Mittel": 1, "Niedrig": 2}
ROT, GELB, BLAU = "#e5534b", "#d99a2b", "#4f9fd6"
PRIO_FARBE = {"Hoch": ROT, "Mittel": GELB, "Niedrig": BLAU}


def _log(text: str) -> None:
    """pythonw.exe hat keine Konsole - Fehler landen deshalb in einer Datei."""
    try:
        DATA_PFAD.mkdir(parents=True, exist_ok=True)
        with LOG_DATEI.open("a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def _sitzung_gueltig() -> bool:
    """Mehrbenutzerbetrieb: False, sobald sich das Konto abgemeldet hat oder ein
    anderes angemeldet ist - das Widget schliesst sich dann, statt fremde Daten
    auf dem Desktop stehen zu lassen. Im Einzelnutzerbetrieb immer True."""
    try:
        from src.application.widget_sitzung import widget_noch_gueltig
        return widget_noch_gueltig()
    except Exception:
        _log("Sitzungspruefung fehlgeschlagen:\n" + traceback.format_exc())
        return True


def _json_lesen(pfad: Path) -> dict:
    try:
        with pfad.open("r", encoding="utf-8") as f:
            daten = json.load(f)
        return daten if isinstance(daten, dict) else {}
    except (OSError, ValueError):
        return {}


def _json_schreiben(pfad: Path, daten: dict) -> None:
    try:
        pfad.parent.mkdir(parents=True, exist_ok=True)
        tmp = pfad.with_suffix(pfad.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False, indent=2)
        os.replace(tmp, pfad)
    except OSError:
        pass


def _mtime(pfad: Path):
    try:
        return pfad.stat().st_mtime
    except OSError:
        return None


# ---------------------------------------------------------------------------
# Farben: das Widget übernimmt Akzent-/Sidebarfarbe und Hell/Dunkel von DLive
# ---------------------------------------------------------------------------
def _hex(farbe, fallback: str) -> str:
    if isinstance(farbe, (list, tuple)) and farbe:
        farbe = farbe[0]
    text = str(farbe or "").strip()
    if len(text) == 7 and text[0] == "#":
        try:
            int(text[1:], 16)
            return text.lower()
        except ValueError:
            pass
    return fallback


def _rgb(farbe: str):
    farbe = farbe.lstrip("#")
    return tuple(int(farbe[i:i + 2], 16) for i in (0, 2, 4))


def mischen(a: str, b: str, anteil: float) -> str:
    """anteil=0 -> a, anteil=1 -> b."""
    ra, rb = _rgb(a), _rgb(b)
    return "#{:02x}{:02x}{:02x}".format(*(round(x * (1 - anteil) + y * anteil) for x, y in zip(ra, rb)))


def luminanz(farbe: str) -> float:
    werte = []
    for kanal in _rgb(farbe):
        w = kanal / 255
        werte.append(w / 12.92 if w <= 0.04045 else ((w + 0.055) / 1.055) ** 2.4)
    return 0.2126 * werte[0] + 0.7152 * werte[1] + 0.0722 * werte[2]


def kontrast_sichern(farbe: str, hintergrund: str, ziel: float = 0.22) -> str:
    """Schiebt 'farbe' Richtung Weiß/Schwarz, bis sie sich genug vom Hintergrund abhebt."""
    pol = "#ffffff" if luminanz(hintergrund) < 0.5 else "#000000"
    kandidat = farbe
    for anteil in (0, 0.15, 0.3, 0.45, 0.6, 0.8):
        kandidat = mischen(farbe, pol, anteil)
        if abs(luminanz(kandidat) - luminanz(hintergrund)) >= ziel:
            break
    return kandidat


def lesbar_auf(hintergrund: str) -> str:
    return "#0f1a11" if luminanz(hintergrund) > 0.35 else "#ffffff"


def lade_theme() -> dict:
    werte = _json_lesen(EINSTELLUNGEN_DATEI)
    akzent = _hex(werte.get("background_color"), "#56c15f")
    sidebar = _hex(werte.get("sidebar_color"), "#326237")
    hell = werte.get("erscheinung") == "Hell"
    if hell:
        bg = mischen(akzent, "#ffffff", 0.90)
        hover = mischen(akzent, "#ffffff", 0.78)
        feld = "#ffffff"
        text = "#14231a"
        ton = kontrast_sichern(sidebar, bg)
    else:
        bg = mischen(sidebar, "#000000", 0.62)
        hover = mischen(sidebar, "#000000", 0.38)
        feld = mischen(sidebar, "#000000", 0.48)
        text = "#eef4ef"
        ton = kontrast_sichern(akzent, bg)
    pol = "#000000" if hell else "#ffffff"
    return {
        "hell": hell,
        "bg": bg,
        "zeile_hover": hover,
        "feld": feld,
        "linie": mischen(bg, pol, 0.12),
        "text": text,
        "muted": mischen(text, bg, 0.45),
        "akzent": ton,
        "akzent_hover": mischen(ton, pol, 0.12),
        "akzent_dim": mischen(ton, bg, 0.55),
        "akzent_text": lesbar_auf(ton),
        "menue_bg": mischen(bg, pol, 0.06),
    }


# ---------------------------------------------------------------------------
# ToDo-Daten: ein ToDoDTO -> kleines, unveränderliches Anzeige-Objekt
# ---------------------------------------------------------------------------
def faelligkeit(datum_text, uhrzeit_text, jetzt: datetime):
    """-> (zustand, text, frist). zustand: 'ueberfaellig' | 'heute' | 'morgen' | 'spaeter' | None"""
    try:
        tag = datetime.strptime(str(datum_text or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None, "", None
    try:
        zeit = datetime.strptime(str(uhrzeit_text or "").strip(), "%H:%M").time()
    except ValueError:
        zeit = None
    frist = datetime.combine(tag, zeit or dtime(23, 59))
    heute = jetzt.date()
    uhr = f" {zeit:%H:%M}" if zeit else ""
    kurz = f"{WOCHENTAGE[tag.weekday()]} {tag.day}.{tag.month}."
    if tag < heute:
        return "ueberfaellig", f"Überfällig seit {kurz}", frist
    if zeit and frist < jetzt:
        return "ueberfaellig", f"Überfällig seit {zeit:%H:%M}", frist
    if tag == heute:
        return "heute", f"Heute{uhr}", frist
    if tag == heute + timedelta(days=1):
        return "morgen", f"Morgen{uhr}", frist
    return "spaeter", f"{kurz}{uhr}", frist


def _feld(todo, name: str, standard=""):
    wert = getattr(todo, name, standard)
    return standard if wert is None else wert


@dataclass(frozen=True)
class Eintrag:
    id: object
    titel: str
    prioritaet: str
    kategorie: str
    angepinnt: bool
    status: str
    zustand: object
    faellig_text: str
    frist: object

    def signatur(self):
        return (self.id, self.titel, self.prioritaet, self.kategorie,
                self.angepinnt, self.status, self.zustand, self.faellig_text)

    def sortierschluessel(self):
        return (not self.angepinnt, self.frist or datetime.max,
                PRIO_RANG.get(self.prioritaet, 3), self.titel.casefold())


def eintrag_aus_todo(todo, jetzt: datetime) -> Eintrag:
    zustand, text, frist = faelligkeit(_feld(todo, "datum"), _feld(todo, "uhrzeit"), jetzt)
    return Eintrag(
        id=_feld(todo, "id", None),
        titel=str(_feld(todo, "titel")).strip() or "Ohne Titel",
        prioritaet=str(_feld(todo, "prioritaet")),
        kategorie=str(_feld(todo, "kategorie")).strip(),
        angepinnt=bool(_feld(todo, "angepinnt", False)),
        status=str(_feld(todo, "status", "aktiv")),
        zustand=zustand,
        faellig_text=text,
        frist=frist,
    )


# ---------------------------------------------------------------------------
# Nur eine Instanz: ein zweiter Start holt das laufende Widget nach vorne
# ---------------------------------------------------------------------------
class Einzelinstanz:
    def __init__(self, port: int = PORT):
        self.port = port
        self.signale: "queue.Queue[str]" = queue.Queue()
        self._srv = None
        self._beenden = False

    def anderes_fenster_nach_vorne(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1.0) as c:
                c.sendall(b"SHOW\n")
                return c.recv(4) == b"OK\n"
        except OSError:
            return False

    def starten(self) -> bool:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform != "win32":
            # Linux/macOS: ohne das blockieren TIME_WAIT-Reste den Port nach dem Schließen.
            # Unter Windows darf man es NICHT setzen (dort erlaubt es doppeltes Binden).
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", self.port))
            srv.listen(4)
        except OSError:
            srv.close()
            return False
        self._srv = srv
        self._beenden = False
        threading.Thread(target=self._schleife, args=(srv,), daemon=True).start()
        return True

    def _schleife(self, srv):
        # Läuft in einem Hintergrund-Thread und fasst NUR die Queue an,
        # nie Tk-Widgets (Tk ist nicht thread-sicher).
        while not self._beenden:
            try:
                verbindung, _ = srv.accept()
            except OSError:
                return
            with verbindung:
                if self._beenden:
                    return
                try:
                    if verbindung.recv(16).startswith(b"SHOW"):
                        self.signale.put("SHOW")
                        verbindung.sendall(b"OK\n")
                except OSError:
                    pass

    def stoppen(self):
        srv, self._srv = self._srv, None
        if srv is None:
            return
        self._beenden = True
        try:   # weckt den im accept() wartenden Thread auf
            socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
        except OSError:
            pass
        try:
            srv.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Fensterlage und Filter merken (kein ToDo-Datenbestand!)
# ---------------------------------------------------------------------------
def zustand_laden() -> dict:
    roh = _json_lesen(ZUSTAND_DATEI)

    def zahl(name, standard):
        wert = roh.get(name, standard)
        return wert if isinstance(wert, int) and not isinstance(wert, bool) else standard

    filter_name = roh.get("filter")
    return {
        "breite": zahl("breite", 360),
        "hoehe": zahl("hoehe", 560),
        "x": roh.get("x") if isinstance(roh.get("x"), int) else None,
        "y": roh.get("y") if isinstance(roh.get("y"), int) else None,
        "topmost": bool(roh.get("topmost", True)),
        "filter": filter_name if filter_name in FILTER else FILTER[0],
    }


# ---------------------------------------------------------------------------
# Das Widget
# ---------------------------------------------------------------------------
class ToDoWidget(ctk.CTk):
    def __init__(self, service, dto_klasse=None, frameless: bool = True, instanz=None):
        self.theme = lade_theme()
        ctk.set_appearance_mode("light" if self.theme["hell"] else "dark")
        super().__init__()
        self.service = service
        self._dto_klasse = dto_klasse
        self._instanz = instanz
        self._frameless = frameless
        self._transparent = frameless and RUNDE_ECKEN and sys.platform == "win32"
        self.zustand = zustand_laden()
        self._filter = self.zustand["filter"]
        self._topmost = self.zustand["topmost"]
        self._sichtbar: list = []
        self._signatur = None
        self._titel_labels: list = []
        self._offene_after: set = set()
        self._geschlossen = False
        self._undo = None
        self._meldung_nr = 0
        self._fehler_aktiv = False
        self._drag = None
        self._resize = None
        self._letzte_breite = None
        self._wrap_job = None

        self._schriften()
        self._fenster_einrichten()
        self._aufbauen()
        self._theme_zeit = _mtime(EINSTELLUNGEN_DATEI)
        self.protocol("WM_DELETE_WINDOW", self._schliessen)
        self.bind("<Configure>", self._on_configure, add="+")
        self._laden(erzwingen=True)
        self._spaeter(POLL_MS, self._poll)
        self._spaeter(250, self._signale_pruefen)

    # -- Hilfen ------------------------------------------------------------
    def _schriften(self):
        self.f_titel = ctk.CTkFont(family=FAMILIE, size=20, weight="bold")
        self.f_text = ctk.CTkFont(family=FAMILIE, size=14)
        self.f_text_durch = ctk.CTkFont(family=FAMILIE, size=14, overstrike=True)
        self.f_klein = ctk.CTkFont(family=FAMILIE, size=11)
        self.f_klein_fett = ctk.CTkFont(family=FAMILIE, size=12, weight="bold")
        self.f_icon = ctk.CTkFont(family=FAMILIE, size=15)

    def _skalierung(self) -> float:
        try:
            return float(self._get_window_scaling())
        except Exception:
            return 1.0

    def _spaeter(self, ms: int, funktion):
        """after() mit Buchführung: alles wird beim Schließen sauber abgebrochen."""
        def lauf():
            self._offene_after.discard(job)
            if not self._geschlossen:
                funktion()
        job = self.after(ms, lauf)
        self._offene_after.add(job)
        return job

    def report_callback_exception(self, exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        _log("Fehler in einem Tk-Callback:\n" + text)
        try:
            self._fehler_setzen(f"Fehler: {val}")
        except Exception:
            pass

    # -- Fenster -----------------------------------------------------------
    def _fenster_einrichten(self):
        self.title("DLive ToDos")
        self.minsize(MIN_B, MIN_H)
        z = self.zustand
        s = self._skalierung()
        b, h = max(MIN_B, z["breite"]), max(MIN_H, z["hoehe"])
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x, y = z["x"], z["y"]
        if x is None or y is None or x < -b * s + 80 or x > sw - 80 or y < 0 or y > sh - 80:
            x, y = int(sw - b * s - 24), 72
        self.geometry(f"{b}x{h}")
        self.wm_geometry(f"+{x}+{y}")
        self.attributes("-topmost", self._topmost)
        if sys.platform == "win32" and ICON_ICO.exists():
            try:
                self.iconbitmap(str(ICON_ICO))
            except tk.TclError:
                pass
        if self._frameless:
            self.overrideredirect(True)
        if self._transparent:
            self.configure(fg_color=KEY_FARBE)
            self.attributes("-transparentcolor", KEY_FARBE)
        else:
            self.configure(fg_color=self.theme["bg"])

    def _aufbauen(self):
        t = self.theme
        radius = 18 if self._transparent else 0
        self.huelle = ctk.CTkFrame(self, corner_radius=radius, fg_color=t["bg"],
                                   border_width=1, border_color=t["linie"])
        self.huelle.pack(fill="both", expand=True)
        self.huelle.grid_columnconfigure(0, weight=1)
        self.huelle.grid_rowconfigure(3, weight=1)

        # Kopf: Titel + Zähler, rechts Pin / Aktualisieren / Schließen
        kopf = ctk.CTkFrame(self.huelle, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        kopf.grid_columnconfigure(0, weight=1)
        self.titel_label = ctk.CTkLabel(kopf, text="ToDos", font=self.f_titel,
                                        text_color=t["text"], anchor="w")
        self.titel_label.grid(row=0, column=0, sticky="w")
        self.zaehler_label = ctk.CTkLabel(kopf, text="", font=self.f_klein,
                                          text_color=t["muted"], anchor="w")
        self.zaehler_label.grid(row=1, column=0, sticky="w")
        knoepfe = ctk.CTkFrame(kopf, fg_color="transparent")
        knoepfe.grid(row=0, column=1, rowspan=2, sticky="e")
        self.pin_btn = self._icon_button(knoepfe, "📌", self._topmost_umschalten)
        self.pin_btn.pack(side="left", padx=1)
        self._icon_button(knoepfe, "↻", self._manuell_aktualisieren).pack(side="left", padx=1)
        self._icon_button(knoepfe, "✕", self._schliessen, hover=ROT).pack(side="left", padx=1)
        self._pin_optik()
        if self._frameless:
            for w in (kopf, self.titel_label, self.zaehler_label):
                w.bind("<ButtonPress-1>", self._drag_start)
                w.bind("<B1-Motion>", self._drag_move)
                w.bind("<ButtonRelease-1>", self._drag_ende)

        # Filter
        self.filter_btn = ctk.CTkSegmentedButton(
            self.huelle, values=list(FILTER), command=self._filter_setzen, height=30,
            corner_radius=10, border_width=3, font=self.f_klein_fett, text_color=t["text"],
            fg_color=t["feld"], selected_color=t["akzent_dim"], selected_hover_color=t["akzent_dim"],
            unselected_color=t["feld"], unselected_hover_color=t["zeile_hover"])
        self.filter_btn.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 8))
        self.filter_btn.set(self._filter)

        # Schnell hinzufügen
        eingabe = ctk.CTkFrame(self.huelle, fg_color="transparent")
        eingabe.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 8))
        eingabe.grid_columnconfigure(0, weight=1)
        self.neu_entry = ctk.CTkEntry(
            eingabe, placeholder_text="Neues ToDo, Enter zum Hinzufügen", height=36,
            corner_radius=10, border_width=1, fg_color=t["feld"], border_color=t["linie"],
            text_color=t["text"], placeholder_text_color=t["muted"], font=self.f_text)
        self.neu_entry.grid(row=0, column=0, sticky="ew")
        self.neu_entry.bind("<Return>", self._hinzufuegen)
        # Rahmenlose Fenster bekommen unter Windows den Tastaturfokus nicht
        # von selbst - ein Klick muss ihn ausdrücklich holen.
        self.neu_entry.bind("<Button-1>", lambda _e: self.neu_entry.focus_force())
        ctk.CTkButton(eingabe, text="+", width=36, height=36, corner_radius=10,
                      fg_color=t["akzent"], hover_color=t["akzent_hover"],
                      text_color=t["akzent_text"], font=self.f_icon,
                      command=self._hinzufuegen).grid(row=0, column=1, padx=(8, 0))

        # Liste
        self.liste = ctk.CTkScrollableFrame(
            self.huelle, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=t["linie"], scrollbar_button_hover_color=t["muted"])
        self.liste.grid(row=3, column=0, sticky="nsew", padx=(10, 6))
        self.liste.grid_columnconfigure(0, weight=1)

        # Fuß: Meldung / Rückgängig / Größe ziehen
        fuss = ctk.CTkFrame(self.huelle, fg_color="transparent")
        fuss.grid(row=4, column=0, sticky="ew", padx=(16, 8), pady=(4, 8))
        fuss.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(fuss, text="", anchor="w", font=self.f_klein,
                                         text_color=t["muted"])
        self.status_label.grid(row=0, column=0, sticky="ew")
        self.undo_btn = ctk.CTkButton(
            fuss, text="Rückgängig", width=86, height=24, corner_radius=8,
            fg_color="transparent", border_width=1, border_color=t["linie"],
            text_color=t["text"], hover_color=t["zeile_hover"], font=self.f_klein,
            command=self._rueckgaengig)
        self.undo_btn.grid(row=0, column=1, padx=(6, 6))
        self.undo_btn.grid_remove()
        if self._frameless:
            grip = tk.Label(fuss, text="◢", bg=t["bg"], fg=t["muted"], font=(FAMILIE, 10))
            try:   # Cursor-Namen sind je System verschieden
                grip.configure(cursor="size_nw_se" if sys.platform == "win32" else "bottom_right_corner")
            except tk.TclError:
                pass
            grip.grid(row=0, column=2)
            grip.bind("<ButtonPress-1>", self._resize_start)
            grip.bind("<B1-Motion>", self._resize_move)
            grip.bind("<ButtonRelease-1>", self._resize_ende)

    def _icon_button(self, master, text, command, hover=None):
        t = self.theme
        return ctk.CTkButton(master, text=text, width=30, height=30, corner_radius=8,
                             fg_color="transparent", hover_color=hover or t["zeile_hover"],
                             text_color=t["text"], font=self.f_icon, command=command)

    def _pin_optik(self):
        self.pin_btn.configure(fg_color=self.theme["akzent_dim"] if self._topmost else "transparent")

    # -- Ziehen / Größe ändern (rahmenloses Fenster) -------------------------
    def _drag_start(self, ev):
        self._drag = (ev.x_root - self.winfo_x(), ev.y_root - self.winfo_y())

    def _drag_move(self, ev):
        if self._drag:
            self.wm_geometry(f"+{ev.x_root - self._drag[0]}+{ev.y_root - self._drag[1]}")

    def _drag_ende(self, _ev):
        self._drag = None
        self._zustand_speichern()

    def _resize_start(self, ev):
        self._resize = (ev.x_root, ev.y_root, self.winfo_width(), self.winfo_height())

    def _resize_move(self, ev):
        if self._resize:
            x0, y0, b0, h0 = self._resize
            s = self._skalierung()
            b = max(int(MIN_B * s), b0 + ev.x_root - x0)
            h = max(int(MIN_H * s), h0 + ev.y_root - y0)
            self.wm_geometry(f"{b}x{h}")

    def _resize_ende(self, _ev):
        self._resize = None
        self._zustand_speichern()

    def _on_configure(self, ev):
        if ev.widget is not self or ev.width == self._letzte_breite:
            return
        self._letzte_breite = ev.width
        if self._wrap_job is not None:
            try:
                self.after_cancel(self._wrap_job)
            except Exception:
                pass
            self._offene_after.discard(self._wrap_job)
        self._wrap_job = self._spaeter(80, self._wraplength_anpassen)

    def _wraplength_anpassen(self):
        wrap = max(120, int(self.winfo_width() / self._skalierung()) - 92)
        for label in self._titel_labels:
            try:
                label.configure(wraplength=wrap)
            except tk.TclError:
                pass

    # -- Zustand -------------------------------------------------------------
    def _zustand_speichern(self):
        if self._geschlossen:
            return
        s = self._skalierung()
        _json_schreiben(ZUSTAND_DATEI, {
            "breite": round(self.winfo_width() / s), "hoehe": round(self.winfo_height() / s),
            "x": self.winfo_x(), "y": self.winfo_y(),
            "topmost": self._topmost, "filter": self._filter,
        })

    def _topmost_umschalten(self):
        self._topmost = not self._topmost
        self.attributes("-topmost", self._topmost)
        self._pin_optik()
        self._zustand_speichern()

    def nach_vorne(self):
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self._spaeter(200, lambda: self.attributes("-topmost", self._topmost))
            self._laden()
        except tk.TclError:
            pass

    def _schliessen(self):
        if self._geschlossen:
            return
        self._zustand_speichern()
        self._geschlossen = True
        for job in list(self._offene_after):
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._offene_after.clear()
        if self._instanz is not None:
            self._instanz.stoppen()
        self.destroy()

    # -- Datenbank (alles über den vorhandenen ToDoService) ------------------
    def _db(self, funktion, *args, **kwargs):
        try:
            ergebnis = funktion(*args, **kwargs)
        except Exception as exc:
            _log(f"Datenbankfehler: {exc!r}")
            self._fehler_setzen(f"Datenbank nicht erreichbar: {exc}")
            return False, None
        self._fehler_setzen(None)
        return True, ergebnis

    def _laden(self, erzwingen: bool = False):
        jetzt = datetime.now()
        ok, aktiv = self._db(self.service.get_all_todos, status="aktiv")
        if not ok:
            return
        erledigt = []
        if self._filter == "Erledigt":
            ok, erledigt = self._db(self.service.get_all_todos, status="erledigt")
            if not ok:
                return
        offen = [eintrag_aus_todo(t, jetzt) for t in (aktiv or [])]
        if self._filter == "Erledigt":
            sichtbar = [eintrag_aus_todo(t, jetzt) for t in (erledigt or [])]
        elif self._filter == "Fällig":
            sichtbar = sorted((e for e in offen if e.zustand in ("ueberfaellig", "heute")),
                              key=Eintrag.sortierschluessel)
        else:
            sichtbar = sorted(offen, key=Eintrag.sortierschluessel)
        ueberfaellig = sum(1 for e in offen if e.zustand == "ueberfaellig")
        self._zaehler_setzen(len(offen), ueberfaellig)
        signatur = (self._filter, tuple(e.signatur() for e in sichtbar))
        if erzwingen or signatur != self._signatur:
            self._signatur = signatur
            self._sichtbar = sichtbar
            self._liste_neu_zeichnen()

    def _poll(self):
        if not _sitzung_gueltig():         # abgemeldet oder Konto gewechselt
            self._schliessen()
            return
        zeit = _mtime(EINSTELLUNGEN_DATEI)
        if zeit != self._theme_zeit:       # DLive hat Farben/Modus geändert
            self._theme_zeit = zeit
            self._theme_neu_laden()
        self._laden()
        self._spaeter(POLL_MS, self._poll)

    def _manuell_aktualisieren(self):
        self._theme_neu_laden()
        self._laden(erzwingen=True)

    def _theme_neu_laden(self):
        neu = lade_theme()
        if neu == self.theme:
            return
        self.theme = neu
        ctk.set_appearance_mode("light" if neu["hell"] else "dark")
        text = self.neu_entry.get()
        self.huelle.destroy()
        if not self._transparent:
            self.configure(fg_color=neu["bg"])
        self._aufbauen()
        if text:
            self.neu_entry.insert(0, text)
        self._laden(erzwingen=True)

    def _signale_pruefen(self):
        if self._instanz is not None:
            try:
                while True:
                    if self._instanz.signale.get_nowait() == "SHOW":
                        self.nach_vorne()
            except queue.Empty:
                pass
        self._spaeter(250, self._signale_pruefen)

    # -- Aktionen --------------------------------------------------------------
    def _neues_dto(self, titel: str):
        klasse = self._dto_klasse
        if klasse is None:
            from src.application.services.todo_service import ToDoDTO as klasse
        return klasse(titel=titel, beschreibung="", prioritaet="", datum="", uhrzeit="",
                      kategorie="", angepinnt=False, erinnerung="",
                      erinnerung_gezeigt=False, status="aktiv")

    def _hinzufuegen(self, _event=None):
        titel = self.neu_entry.get().strip()
        if not titel:
            return "break"
        ok, _ = self._db(self.service.add_todo, self._neues_dto(titel))
        if ok:
            self.neu_entry.delete(0, "end")
            if self._filter == "Erledigt":
                self.filter_btn.set("Offen")
                self._filter = "Offen"
            self._laden(erzwingen=True)
            self._status_zeigen("Hinzugefügt")
        return "break"

    def _filter_setzen(self, name: str):
        self._filter = name
        self.filter_btn.set(name)
        self._laden(erzwingen=True)
        self._zustand_speichern()

    def _abhaken(self, e: Eintrag, check, titel_label):
        ziel = "aktiv" if e.status == "erledigt" else "erledigt"
        check.configure(state="disabled")
        if ziel == "erledigt":       # kurzes Feedback, bevor die Zeile verschwindet
            titel_label.configure(font=self.f_text_durch, text_color=self.theme["muted"])
        self._spaeter(280, lambda: self._status_setzen(e, ziel))

    def _status_setzen(self, e: Eintrag, ziel: str):
        ok, _ = self._db(self.service.set_status, e.id, ziel)
        if ok:
            self._undo = (e.id, e.status)
            kurz = e.titel if len(e.titel) <= 34 else e.titel[:33] + "…"
            self._status_zeigen(("Erledigt: " if ziel == "erledigt" else "Wieder offen: ") + kurz,
                                undo=True)
        self._laden(erzwingen=True)

    def _rueckgaengig(self):
        if not self._undo:
            return
        todo_id, vorher = self._undo
        self._undo = None
        self.undo_btn.grid_remove()
        ok, _ = self._db(self.service.set_status, todo_id, vorher)
        if ok:
            self._status_zeigen("Rückgängig gemacht")
        self._laden(erzwingen=True)

    def _anpinnen(self, e: Eintrag):
        self._db(self.service.update_todo, e.id, angepinnt=not e.angepinnt)
        self._laden(erzwingen=True)

    def _prioritaet_setzen(self, e: Eintrag, wert: str):
        self._db(self.service.update_todo, e.id, prioritaet=wert)
        self._laden(erzwingen=True)

    def _loeschen(self, e: Eintrag):
        if not messagebox.askyesno("ToDo löschen", f"„{e.titel}“ wirklich löschen?", parent=self):
            return
        ok, _ = self._db(self.service.delete_todo, e.id)
        if ok:
            self._status_zeigen("Gelöscht")
        self._laden(erzwingen=True)

    # -- Anzeige: Meldungen ------------------------------------------------------
    def _zaehler_setzen(self, offen: int, ueberfaellig: int):
        if offen == 0:
            text = "Alles erledigt"
        else:
            text = f"{offen} offen" + (f", {ueberfaellig} überfällig" if ueberfaellig else "")
        self.zaehler_label.configure(text=text)

    def _status_zeigen(self, text: str, undo: bool = False, dauer: int = 6000):
        self._meldung_nr += 1
        nr = self._meldung_nr
        if not self._fehler_aktiv:
            self.status_label.configure(text=text, text_color=self.theme["muted"])
            if undo:
                self.undo_btn.grid()
            else:
                self.undo_btn.grid_remove()
        self._spaeter(dauer, lambda: self._status_leeren(nr))

    def _status_leeren(self, nr: int):
        if nr == self._meldung_nr and not self._fehler_aktiv:
            self.status_label.configure(text="")
            self.undo_btn.grid_remove()
            self._undo = None

    def _fehler_setzen(self, text):
        if text:
            self._fehler_aktiv = True
            self.status_label.configure(text=text[:90], text_color=ROT)
            self.undo_btn.grid_remove()
        elif self._fehler_aktiv:
            self._fehler_aktiv = False
            self.status_label.configure(text="", text_color=self.theme["muted"])

    # -- Anzeige: Liste ------------------------------------------------------------
    def _liste_neu_zeichnen(self):
        try:
            pos = self.liste._parent_canvas.yview()[0]
        except Exception:
            pos = 0.0
        for kind in self.liste.winfo_children():
            kind.destroy()
        self._titel_labels.clear()
        if not self._sichtbar:
            self._leerzustand()
        for i, e in enumerate(self._sichtbar):
            self._zeile_bauen(i, e)
        self._wraplength_anpassen()
        self._spaeter(30, lambda: self._scroll_setzen(pos))

    def _scroll_setzen(self, pos: float):
        try:
            self.liste._parent_canvas.yview_moveto(pos)
        except Exception:
            pass

    def _leerzustand(self):
        t = self.theme
        kopf, unter = {
            "Offen": ("Nichts offen", "Oben ein neues ToDo eintippen."),
            "Fällig": ("Nichts fällig", "Heute und überfällig ist alles erledigt."),
            "Erledigt": ("Noch nichts erledigt", "Abgehakte ToDos erscheinen hier."),
        }[self._filter]
        rahmen = ctk.CTkFrame(self.liste, fg_color="transparent")
        rahmen.grid(row=0, column=0, pady=50)
        ctk.CTkLabel(rahmen, text=kopf, font=self.f_klein_fett, text_color=t["text"]).pack()
        ctk.CTkLabel(rahmen, text=unter, font=self.f_klein, text_color=t["muted"]).pack(pady=(2, 0))

    def _chip(self, master, text: str, farbe: str):
        bg = mischen(farbe, self.theme["bg"], 0.80)
        return ctk.CTkLabel(master, text=f" {text} ", font=self.f_klein, height=20,
                            corner_radius=8, fg_color=bg,
                            text_color=kontrast_sichern(farbe, bg, 0.30))

    def _zeile_bauen(self, index: int, e: Eintrag):
        t = self.theme
        erledigt = e.status == "erledigt"
        zeile = ctk.CTkFrame(self.liste, fg_color="transparent", corner_radius=10)
        zeile.grid(row=index * 2, column=0, sticky="ew")
        zeile.grid_columnconfigure(1, weight=1)

        # Der Rand des Kreises trägt die Priorität (rot/gelb/blau, sonst dezent)
        rand = PRIO_FARBE.get(e.prioritaet, t["muted"])
        check = ctk.CTkCheckBox(
            zeile, text="", width=26, height=26, checkbox_width=22, checkbox_height=22,
            corner_radius=11, border_width=2, fg_color=t["akzent"], hover_color=t["akzent_hover"],
            border_color=rand, checkmark_color=t["akzent_text"])
        check.grid(row=0, column=0, padx=(10, 4), pady=8, sticky="n")
        if erledigt:
            check.select()

        inhalt = ctk.CTkFrame(zeile, fg_color="transparent")
        inhalt.grid(row=0, column=1, sticky="ew", padx=(4, 10), pady=(8, 8))
        inhalt.grid_columnconfigure(0, weight=1)
        titel = ctk.CTkLabel(
            inhalt, text=("📌 " if e.angepinnt else "") + e.titel, anchor="w", justify="left",
            font=self.f_text_durch if erledigt else self.f_text,
            text_color=t["muted"] if erledigt else t["text"], wraplength=240)
        titel.grid(row=0, column=0, sticky="w")
        self._titel_labels.append(titel)

        chips = []
        if e.faellig_text:
            farbe = {"ueberfaellig": ROT, "heute": GELB}.get(e.zustand, t["muted"])
            chips.append((e.faellig_text, farbe))
        if e.kategorie:
            chips.append((e.kategorie, t["muted"]))
        if chips:
            meta = ctk.CTkFrame(inhalt, fg_color="transparent")
            meta.grid(row=1, column=0, sticky="w", pady=(3, 0))
            for text, farbe in chips:
                self._chip(meta, text, farbe).pack(side="left", padx=(0, 6))

        check.configure(command=lambda: self._abhaken(e, check, titel))
        self._zeile_verdrahten(zeile, e, ausser=check)
        if index < len(self._sichtbar) - 1:
            ctk.CTkFrame(self.liste, height=1, fg_color=t["linie"], corner_radius=0).grid(
                row=index * 2 + 1, column=0, sticky="ew", padx=14)

    def _zeile_verdrahten(self, zeile, e: Eintrag, ausser=None):
        t = self.theme

        def betreten(_ev=None):
            zeile.configure(fg_color=t["zeile_hover"])

        def verlassen(_ev=None):
            try:
                x, y = zeile.winfo_pointerxy()
                unter = zeile.winfo_containing(x, y)
            except (tk.TclError, KeyError):
                unter = None
            while unter is not None:
                if unter is zeile:
                    return
                unter = getattr(unter, "master", None)
            zeile.configure(fg_color="transparent")

        def rechtsklick(ev):
            self._kontextmenue(ev, e)

        def binden(widget):
            if widget is ausser:
                return
            for folge, fn in (("<Enter>", betreten), ("<Leave>", verlassen), ("<Button-3>", rechtsklick)):
                try:
                    widget.bind(folge, fn, add="+")
                except (tk.TclError, ValueError, TypeError):
                    pass
            for kind in widget.winfo_children():
                binden(kind)

        binden(zeile)

    def _kontextmenue(self, ev, e: Eintrag):
        t = self.theme
        stil = dict(bg=t["menue_bg"], fg=t["text"], activebackground=t["akzent_dim"],
                    activeforeground=t["text"], bd=0, tearoff=0, font=(FAMILIE, 10))
        menue = tk.Menu(self, **stil)
        if e.status == "erledigt":
            menue.add_command(label="Wieder öffnen", command=lambda: self._status_setzen(e, "aktiv"))
        else:
            menue.add_command(label="Als erledigt markieren",
                              command=lambda: self._status_setzen(e, "erledigt"))
        menue.add_command(label="Lösen" if e.angepinnt else "Anpinnen",
                          command=lambda: self._anpinnen(e))
        prio = tk.Menu(menue, **stil)
        aktuell = e.prioritaet if e.prioritaet in PRIO_FARBE else "Keine"
        for name in ("Keine", "Niedrig", "Mittel", "Hoch"):
            prio.add_command(label=("✓ " if name == aktuell else "    ") + name,
                             command=lambda n=name: self._prioritaet_setzen(e, "" if n == "Keine" else n))
        menue.add_cascade(label="Priorität", menu=prio)
        menue.add_separator()
        menue.add_command(label="Löschen …", command=lambda: self._loeschen(e))
        try:
            menue.tk_popup(ev.x_root, ev.y_root)
        finally:
            menue.grab_release()


# ---------------------------------------------------------------------------
# Windows-Integration: Startmenü / Autostart (Verknüpfung via PowerShell)
# ---------------------------------------------------------------------------
def _ps_text(wert) -> str:
    return str(wert).replace("'", "''")


def verknuepfung_befehl(lnk, python_exe, skript, arbeitsordner, icon=None) -> str:
    teile = [
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s')" % _ps_text(lnk),
        "$s.TargetPath='%s'" % _ps_text(python_exe),
        "$s.Arguments='\"%s\"'" % _ps_text(skript),
        "$s.WorkingDirectory='%s'" % _ps_text(arbeitsordner),
        "$s.Description='DLive ToDo-Widget'",
    ]
    if icon:
        teile.append("$s.IconLocation='%s'" % _ps_text(icon))
    teile.append("$s.Save()")
    return "; ".join(teile)


def _pythonw() -> Path:
    exe = Path(sys.executable)
    if sys.platform == "win32":
        pw = exe.with_name("pythonw.exe")
        if pw.exists():
            return pw
    return exe


def _start_menue_ordner() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def _autostart_ordner() -> Path:
    return _start_menue_ordner() / "Startup"


def _icon_erzeugen():
    """Wandelt Assets/Icon.png in eine .ico um (Verknüpfungen brauchen .ico)."""
    try:
        from PIL import Image
        if not ICON_PNG.exists():
            return None
        with Image.open(ICON_PNG) as bild:
            bild = bild.convert("RGBA")
            kante = max(bild.size)
            quadrat = Image.new("RGBA", (kante, kante), (0, 0, 0, 0))
            quadrat.paste(bild, ((kante - bild.width) // 2, (kante - bild.height) // 2))
            DATA_PFAD.mkdir(parents=True, exist_ok=True)
            quadrat.save(ICON_ICO, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        return ICON_ICO
    except Exception as exc:
        _log(f"Icon konnte nicht erzeugt werden: {exc!r}")
        return None


def verknuepfung_anlegen(ziel_ordner: Path) -> Path:
    if sys.platform != "win32":
        raise RuntimeError("Verknüpfungen lassen sich nur unter Windows anlegen.")
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    lnk = ziel_ordner / "DLive ToDo.lnk"
    befehl = verknuepfung_befehl(lnk, _pythonw(), Path(__file__).resolve(), BASIS_PFAD, _icon_erzeugen())
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", befehl],
        check=True, capture_output=True, text=True, creationflags=0x08000000)  # CREATE_NO_WINDOW
    return lnk


def verknuepfung_entfernen(ziel_ordner: Path) -> bool:
    lnk = ziel_ordner / "DLive ToDo.lnk"
    if lnk.exists():
        lnk.unlink()
        return True
    return False


def _cli(argv):
    """None = kein Installer-Befehl (Widget normal starten), sonst Exit-Code."""
    try:
        if "--installieren" in argv:
            print("Startmenü-Eintrag angelegt:", verknuepfung_anlegen(_start_menue_ordner()))
            return 0
        if "--deinstallieren" in argv:
            a = verknuepfung_entfernen(_start_menue_ordner())
            b = verknuepfung_entfernen(_autostart_ordner())
            print("Entfernt." if (a or b) else "Es war nichts eingerichtet.")
            return 0
        if "--autostart" in argv:
            i = argv.index("--autostart")
            wert = argv[i + 1] if i + 1 < len(argv) else ""
            if wert == "an":
                print("Autostart eingerichtet:", verknuepfung_anlegen(_autostart_ordner()))
                return 0
            if wert == "aus":
                print("Autostart entfernt." if verknuepfung_entfernen(_autostart_ordner())
                      else "Autostart war nicht eingerichtet.")
                return 0
            print("Benutzung: todo_widget.py --autostart an|aus")
            return 2
    except Exception as exc:
        print("Fehlgeschlagen:", exc)
        return 1
    return None


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rc = _cli(argv)
    if rc is not None:
        return rc

    # Gleiche Arbeitsbasis wie DLive, damit relative Datenbankpfade übereinstimmen.
    os.chdir(BASIS_PFAD)
    if str(BASIS_PFAD) not in sys.path:
        sys.path.insert(0, str(BASIS_PFAD))

    try:
        from src.application.widget_sitzung import widget_freigabe
        erlaubt, grund = widget_freigabe()
    except Exception as exc:
        _log("Sitzungsprüfung fehlgeschlagen:\n" + traceback.format_exc())
        erlaubt, grund = False, f"Die Sitzung konnte nicht geprüft werden:\n{exc}"
    if not erlaubt:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("DLive ToDo-Widget", grund)
        root.destroy()
        return 1

    instanz = Einzelinstanz()
    if instanz.anderes_fenster_nach_vorne():
        return 0
    instanz.starten()

    try:
        from src.application.services.todo_service import ToDoService
        service = ToDoService()
    except Exception as exc:
        _log("ToDoService konnte nicht gestartet werden:\n" + traceback.format_exc())
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("DLive ToDo-Widget",
                             f"Der ToDoService konnte nicht geladen werden:\n{exc}\n\n"
                             f"Liegt todo_widget.py im DLive-Ordner?\nDetails: {LOG_DATEI}")
        root.destroy()
        return 1

    widget = ToDoWidget(service, frameless="--rahmen" not in argv, instanz=instanz)
    widget.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())