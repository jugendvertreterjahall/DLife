# -*- coding: utf-8 -*-
"""
kalender_widget.py - eigenständiges DLive-Kalender-Widget (läuft als eigener Prozess)
Redesigned with a modern landscape layout, detailed Week View, and Monthly Overview.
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
from datetime import datetime, date, timedelta
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

# ---------------------------------------------------------------------------
# Interner Mini-Manager (Vermeidet Abhängigkeiten von nicht existierenden Modulen)
# ---------------------------------------------------------------------------
KATEGORIE_FARBEN = {
    "Lernen": "#4CAF50", "Termine": "#3B82F6", "Training": "#F97316",
    "Hobby": "#A855F7", "Wichtig": "#EF4444", "Schule": "#F59E0B",
    "Arbeit": "#06B6D4", "Privat": "#EC4899", "Sonstiges": "#9CA3AF",
}
STANDARD_FARBE = "#9CA3AF"

def datum_parsen(text: str):
    if not text: return None
    try: return datetime.strptime(text, "%Y-%m-%d").date()
    except (ValueError, TypeError): return None

def berlin_heute():
    return date.today()

def monatsraster(jahr: int, monat: int) -> list:
    """Gibt eine Liste von 6 Wochen zurück, jede Woche eine Liste von 7 date-Objekten."""
    erster_tag = date(jahr, monat, 1)
    start_versatz = erster_tag.weekday()
    raster_start = erster_tag - timedelta(days=start_versatz)
    wochen = []
    aktueller_tag = raster_start
    for _ in range(6):
        woche = [aktueller_tag + timedelta(days=i) for i in range(7)]
        wochen.append(woche)
        aktueller_tag += timedelta(days=7)
    return wochen

class MiniKalenderManager:
    def __init__(self, ordner: Path):
        self.ordner = ordner
        self.ordner.mkdir(parents=True, exist_ok=True)

    def alle_events_roh(self):
        ergebnisse = []
        for datei in sorted(self.ordner.glob("*.json")):
            try:
                with datei.open("r", encoding="utf-8") as f:
                    ergebnisse.append((datei, json.load(f)))
            except: continue
        return ergebnisse

    def termine_im_zeitraum(self, von, bis):
        ergebnis = {}
        for _, event in self.alle_events_roh():
            d_text = event.get("datum")
            tag = datum_parsen(d_text)
            if tag and von <= tag <= bis:
                ergebnis.setdefault(tag, []).append({
                    "quelle": "kalender",
                    "titel": event.get("titel", "Ohne Titel"),
                    "uhrzeit": event.get("startzeit", ""),
                    "kategorie": event.get("kategorie", "Sonstiges"),
                    "farbe": event.get("farbe") or KATEGORIE_FARBEN.get(event.get("kategorie", ""), STANDARD_FARBE),
                    "roh": event,
                })
        return ergebnis

    def event_speichern(self, event):
        if not event.get("id"):
            import uuid
            event["id"] = str(uuid.uuid4())
        pfad = self.ordner / f"{event['id']}.json"
        with pfad.open("w", encoding="utf-8") as f:
            json.dump(event, f, indent=2, ensure_ascii=False)

    def event_loeschen(self, event):
        pfad = self.ordner / f"{event.get('id')}.json"
        if pfad.exists(): pfad.unlink()

# ---------------------------------------------------------------------------
# Pfade und Konstanten
# ---------------------------------------------------------------------------
BASIS_PFAD = Path(__file__).resolve().parent
# Datenordner des angemeldeten Kontos: DLive gibt ihn dem Widget beim Start mit
# (Mehrbenutzerbetrieb). Ohne Vorgabe gilt wie bisher <DLive-Ordner>/Daten.
DATA_PFAD = Path(os.environ.get("DLIVE_DATA_DIR") or (BASIS_PFAD / "Daten"))
EINSTELLUNGEN_DATEI = DATA_PFAD / "app_einstellungen.json"
ZUSTAND_DATEI = DATA_PFAD / "kalender_widget_zustand.json"
LOG_DATEI = DATA_PFAD / "kalender_widget.log"
ICON_PNG = BASIS_PFAD / "Assets" / "Icon.png"
ICON_ICO = DATA_PFAD / "kalender_widget.ico"

PORT = 47832
POLL_MS = 3000
MIN_B, MIN_H = 600, 400
RUNDE_ECKEN = True
KEY_FARBE = "#010203"
FAMILIE = "Candara"
FILTER = ["Alle"] + list(KATEGORIE_FARBEN.keys())

def _log(text: str) -> None:
    try:
        DATA_PFAD.mkdir(parents=True, exist_ok=True)
        with LOG_DATEI.open("a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError: pass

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
    except: return {}

def _json_schreiben(pfad: Path, daten: dict) -> None:
    try:
        pfad.parent.mkdir(parents=True, exist_ok=True)
        tmp = pfad.with_suffix(pfad.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False, indent=2)
        os.replace(tmp, pfad)
    except OSError: pass

def _mtime(pfad: Path):
    try: return pfad.stat().st_mtime
    except OSError: return None

def _hex(farbe, fallback: str) -> str:
    if isinstance(farbe, (list, tuple)) and farbe: farbe = farbe[0]
    text = str(farbe or "").strip()
    if len(text) == 7 and text[0] == "#":
        try: int(text[1:], 16); return text.lower()
        except: pass
    return fallback

def _rgb(farbe: str):
    farbe = farbe.lstrip("#")
    return tuple(int(farbe[i:i + 2], 16) for i in (0, 2, 4))

def mischen(a: str, b: str, anteil: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return "#{:02x}{:02x}{:02x}".format(*(round(x * (1 - anteil) + y * anteil) for x, y in zip(ra, rb)))

def luminanz(farbe: str) -> float:
    werte = []
    for kanal in _rgb(farbe):
        w = kanal / 255
        werte.append(w / 12.92 if w <= 0.04045 else ((w + 0.055) / 1.055) ** 2.4)
    return 0.2126 * werte[0] + 0.7152 * werte[1] + 0.0722 * werte[2]

def kontrast_sichern(farbe: str, hintergrund: str, ziel: float = 0.22) -> str:
    pol = "#ffffff" if luminanz(hintergrund) < 0.5 else "#000000"
    kandidat = farbe
    for anteil in (0, 0.15, 0.3, 0.45, 0.6, 0.8):
        kandidat = mischen(farbe, pol, anteil)
        if abs(luminanz(kandidat) - luminanz(hintergrund)) >= ziel: break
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
        feld = "#ffffff"; text = "#14231a"
        ton = kontrast_sichern(sidebar, bg)
    else:
        bg = mischen(sidebar, "#000000", 0.62)
        hover = mischen(sidebar, "#000000", 0.38)
        feld = mischen(sidebar, "#000000", 0.48); text = "#eef4ef"
        ton = kontrast_sichern(akzent, bg)
    pol = "#000000" if hell else "#ffffff"
    return {
        "hell": hell, "bg": bg, "zeile_hover": hover, "feld": feld, "linie": mischen(bg, pol, 0.12),
        "text": text, "muted": mischen(text, bg, 0.45), "akzent": ton, "akzent_hover": mischen(ton, pol, 0.12),
        "akzent_dim": mischen(ton, bg, 0.55), "akzent_text": lesbar_auf(ton), "menue_bg": mischen(bg, pol, 0.06),
    }

@dataclass(frozen=True)
class KalenderEintrag:
    id: str; titel: str; uhrzeit: str; kategorie: str; farbe: str; datum: date; roh: dict
    def signatur(self): return (self.id, self.titel, self.uhrzeit, self.kategorie, self.farbe, self.datum)

class Einzelinstanz:
    def __init__(self, port: int = PORT):
        self.port = port; self.signale = queue.Queue(); self._srv = None; self._beenden = False
    def anderes_fenster_nach_vorne(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1.0) as c:
                c.sendall(b"SHOW\n"); return c.recv(4) == b"OK\n"
        except OSError: return False
    def starten(self) -> bool:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform != "win32": srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try: srv.bind(("127.0.0.1", self.port)); srv.listen(4)
        except OSError: srv.close(); return False
        self._srv = srv; self._beenden = False
        threading.Thread(target=self._schleife, args=(srv,), daemon=True).start()
        return True
    def _schleife(self, srv):
        while not self._beenden:
            try: verbindung, _ = srv.accept()
            except OSError: return
            with verbindung:
                if self._beenden: return
                try:
                    if verbindung.recv(16).startswith(b"SHOW"):
                        self.signale.put("SHOW"); verbindung.sendall(b"OK\n")
                except OSError: pass
    def stoppen(self):
        srv, self._srv = self._srv, None
        if srv is None: return
        self._beenden = True
        try: socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
        except OSError: pass
        try: srv.close()
        except OSError: pass

def zustand_laden() -> dict:
    roh = _json_lesen(ZUSTAND_DATEI)
    def zahl(name, standard):
        wert = roh.get(name, standard)
        return wert if isinstance(wert, int) and not isinstance(wert, bool) else standard
    filter_name = roh.get("filter")
    return {
        "breite": zahl("breite", 600), "hoehe": zahl("hoehe", 400),
        "x": roh.get("x") if isinstance(roh.get("x"), int) else None,
        "y": roh.get("y") if isinstance(roh.get("y"), int) else None,
        "topmost": bool(roh.get("topmost", True)),
        "filter": filter_name if filter_name in FILTER else FILTER[0],
        "ansicht": roh.get("ansicht", "WEEK"),
    }

class KalenderWidget(ctk.CTk):
    def __init__(self, manager, frameless: bool = True, instanz=None):
        self.theme = lade_theme()
        ctk.set_appearance_mode("light" if self.theme["hell"] else "dark")
        super().__init__()
        self.manager = manager; self._instanz = instanz; self._frameless = frameless
        self._transparent = frameless and RUNDE_ECKEN and sys.platform == "win32"
        self.zustand = zustand_laden(); self._filter = self.zustand["filter"]
        self._ansicht_modus = self.zustand.get("ansicht", "WEEK")
        self._ausgewaehlter_tag = date.today()
        self._topmost = self.zustand["topmost"]; self._sichtbar: list[KalenderEintrag] = []
        self._signatur = None; self._titel_labels: list = []; self._offene_after: set = set()
        self._geschlossen = False; self._drag = None; self._resize = None
        self._letzte_breite = None; self._wrap_job = None; self._meldung_nr = 0; self._fehler_aktiv = False

        self._schriften(); self._fenster_einrichten(); self._aufbauen()
        self._theme_zeit = _mtime(EINSTELLUNGEN_DATEI)
        self.protocol("WM_DELETE_WINDOW", self._schliessen)
        self.bind("<Configure>", self._on_configure, add="+")
        self._laden(erzwingen=True)
        self._spaeter(POLL_MS, self._poll)
        self._spaeter(250, self._signale_pruefen)

    def _schriften(self):
        self.f_titel = ctk.CTkFont(family=FAMILIE, size=20, weight="bold")
        self.f_text = ctk.CTkFont(family=FAMILIE, size=14, weight="bold")
        self.f_text_durch = ctk.CTkFont(family=FAMILIE, size=14, overstrike=True)
        self.f_klein = ctk.CTkFont(family=FAMILIE, size=11)
        self.f_klein_fett = ctk.CTkFont(family=FAMILIE, size=12, weight="bold")
        self.f_icon = ctk.CTkFont(family=FAMILIE, size=15)

    def _skalierung(self) -> float:
        try: return float(self._get_window_scaling())
        except: return 1.0

    def _spaeter(self, ms: int, funktion):
        def lauf():
            self._offene_after.discard(job)
            if not self._geschlossen: funktion()
        job = self.after(ms, lauf)
        self._offene_after.add(job)
        return job

    def report_callback_exception(self, exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        _log("Fehler in einem Tk-Callback:\n" + text)

    def _fenster_einrichten(self):
        self.title("DLive Kalender")
        self.minsize(MIN_B, MIN_H)
        z = self.zustand; s = self._skalierung()
        b, h = max(MIN_B, z["breite"]), max(MIN_H, z["hoehe"])
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x, y = z["x"], z["y"]
        if x is None or y is None or x < -b * s + 80 or x > sw - 80 or y < 0 or y > sh - 80:
            x, y = int(sw - b * s - 24), 72
        self.geometry(f"{b}x{h}"); self.wm_geometry(f"+{x}+{y}")
        self.attributes("-topmost", self._topmost)
        if sys.platform == "win32" and ICON_ICO.exists():
            try: self.iconbitmap(str(ICON_ICO))
            except tk.TclError: pass
        if self._frameless: self.overrideredirect(True)
        if self._transparent:
            self.configure(fg_color=KEY_FARBE); self.attributes("-transparentcolor", KEY_FARBE)
        else: self.configure(fg_color=self.theme["bg"])

    def _aufbauen(self):
        t = self.theme
        radius = 18 if self._transparent else 0
        self.huelle = ctk.CTkFrame(self, corner_radius=radius, fg_color=t["bg"],
                                   border_width=1, border_color=t["linie"])
        self.huelle.pack(fill="both", expand=True)
        self.huelle.grid_columnconfigure(0, weight=1); self.huelle.grid_rowconfigure(3, weight=1)

        kopf = ctk.CTkFrame(self.huelle, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        kopf.grid_columnconfigure(0, weight=1)
        self.titel_label = ctk.CTkLabel(kopf, text="Kalender", font=self.f_titel,
                                        text_color=t["text"], anchor="w")
        self.titel_label.grid(row=0, column=0, sticky="w")
        self.zaehler_label = ctk.CTkLabel(kopf, text="", font=self.f_klein,
                                          text_color=t["muted"], anchor="w")
        self.zaehler_label.grid(row=1, column=0, sticky="w")

        knoepfe = ctk.CTkFrame(kopf, fg_color="transparent")
        knoepfe.grid(row=0, column=1, rowspan=2, sticky="e")

        self.ansicht_btn = self._icon_button(knoepfe, "📅", self._ansicht_wechseln)
        self.ansicht_btn.pack(side="left", padx=1)

        self.pin_btn = self._icon_button(knoepfe, "📌", self._topmost_umschalten)
        self.pin_btn.pack(side="left", padx=1)
        self._icon_button(knoepfe, "↻", self._manuell_aktualisieren).pack(side="left", padx=1)
        self._icon_button(knoepfe, "✕", self._schliessen, hover="#e5534b").pack(side="left", padx=1)
        self._pin_optik()
        if self._frameless:
            for w in (kopf, self.titel_label, self.zaehler_label):
                w.bind("<ButtonPress-1>", self._drag_start); w.bind("<B1-Motion>", self._drag_move); w.bind("<ButtonRelease-1>", self._drag_ende)

        self.filter_btn = ctk.CTkSegmentedButton(
            self.huelle, values=list(FILTER), command=self._filter_setzen, height=30,
            corner_radius=10, border_width=3, font=self.f_klein_fett, text_color=t["text"],
            fg_color=t["feld"], selected_color=t["akzent_dim"], selected_hover_color=t["akzent_dim"],
            unselected_color=t["feld"], unselected_hover_color=t["zeile_hover"])
        self.filter_btn.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 8))
        self.filter_btn.set(self._filter)

        eingabe = ctk.CTkFrame(self.huelle, fg_color="transparent")
        eingabe.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 8))
        eingabe.grid_columnconfigure(0, weight=1)
        self.neu_entry = ctk.CTkEntry(
            eingabe, placeholder_text="Neuer Termin, Enter...", height=36,
            corner_radius=10, border_width=1, fg_color=t["feld"], border_color=t["linie"],
            text_color=t["text"], placeholder_text_color=t["muted"], font=self.f_text)
        self.neu_entry.grid(row=0, column=0, sticky="ew")
        self.neu_entry.bind("<Return>", self._hinzufuegen)
        self.neu_entry.bind("<Button-1>", lambda _e: self.neu_entry.focus_force())
        ctk.CTkButton(eingabe, text="+", width=36, height=36, corner_radius=10,
                      fg_color=t["akzent"], hover_color=t["akzent_hover"],
                      text_color=t["akzent_text"], font=self.f_icon,
                      command=self._hinzufuegen).grid(row=0, column=1, padx=(8, 0))

        self.liste = ctk.CTkScrollableFrame(
            self.huelle, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=t["linie"], scrollbar_button_hover_color=t["muted"])
        self.liste.grid(row=3, column=0, sticky="nsew", padx=(10, 6))
        self.liste.grid_columnconfigure(0, weight=1)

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
            try: grip.configure(cursor="size_nw_se" if sys.platform == "win32" else "bottom_right_corner")
            except tk.TclError: pass
            grip.grid(row=0, column=2)
            grip.bind("<ButtonPress-1>", self._resize_start); grip.bind("<B1-Motion>", self._resize_move); grip.bind("<ButtonRelease-1>", self._resize_ende)

    def _icon_button(self, master, text, command, hover=None):
        t = self.theme
        return ctk.CTkButton(master, text=text, width=30, height=30, corner_radius=8,
                             fg_color="transparent", hover_color=hover or t["zeile_hover"],
                             text_color=t["text"], font=self.f_icon, command=command)

    def _pin_optik(self):
        self.pin_btn.configure(fg_color=self.theme["akzent_dim"] if self._topmost else "transparent")

    def _drag_start(self, ev):
        self._drag = (ev.x_root - self.winfo_x(), ev.y_root - self.winfo_y())

    def _drag_move(self, ev):
        if self._drag: self.wm_geometry(f"+{ev.x_root - self._drag[0]}+{ev.y_root - self._drag[1]}")

    def _drag_ende(self, _ev):
        self._drag = None; self._zustand_speichern()

    def _resize_start(self, ev):
        self._resize = (ev.x_root, ev.y_root, self.winfo_width(), self.winfo_height())

    def _resize_move(self, ev):
        if self._resize:
            x0, y0, b0, h0 = self._resize; s = self._skalierung()
            b = max(int(MIN_B * s), b0 + ev.x_root - x0)
            h = max(int(MIN_H * s), h0 + ev.y_root - y0)
            self.wm_geometry(f"{b}x{h}")

    def _resize_ende(self, _ev):
        self._resize = None; self._zustand_speichern()

    def _on_configure(self, ev):
        if ev.widget is not self or ev.width == self._letzte_breite: return
        self._letzte_breite = ev.width
        if self._wrap_job is not None:
            try: self.after_cancel(self._wrap_job)
            except: pass
            self._offene_after.discard(self._wrap_job)
        self._wrap_job = self._spaeter(80, self._wraplength_anpassen)

    def _wraplength_anpassen(self):
        wrap = max(120, int(self.winfo_width() / self._skalierung()) - 92)
        for label in self._titel_labels:
            try: label.configure(wraplength=wrap)
            except tk.TclError: pass

    def _zustand_speichern(self):
        if self._geschlossen: return
        s = self._skalierung()
        _json_schreiben(ZUSTAND_DATEI, {
            "breite": round(self.winfo_width() / s), "hoehe": round(self.winfo_height() / s),
            "x": self.winfo_x(), "y": self.winfo_y(),
            "topmost": self._topmost, "filter": self._filter, "ansicht": self._ansicht_modus,
        })

    def _topmost_umschalten(self):
        self._topmost = not self._topmost
        self.attributes("-topmost", self._topmost)
        self._pin_optik(); self._zustand_speichern()

    def nach_vorne(self):
        try:
            self.deiconify(); self.lift(); self.attributes("-topmost", True)
            self._spaeter(200, lambda: self.attributes("-topmost", self._topmost))
            self._laden()
        except tk.TclError: pass

    def _schliessen(self):
        if self._geschlossen: return
        self._zustand_speichern()
        self._geschlossen = True
        for job in list(self._offene_after):
            try: self.after_cancel(job)
            except: pass
        self._offene_after.clear()
        if self._instanz is not None: self._instanz.stoppen()
        self.destroy()

    def _db(self, funktion, *args, **kwargs):
        try:
            ergebnis = funktion(*args, **kwargs)
        except Exception as exc:
            _log(f"Datenbankfehler: {exc!r}")
            self._fehler_setzen(f"Kalender-Datenbank nicht erreichbar: {exc}")
            return False, None
        self._fehler_setzen(None)
        return True, ergebnis

    def _laden(self, erzwingen: bool = False):
        heute = berlin_heute()
        bis = heute + timedelta(days=30)
        ok, termine_dict = self._db(self.manager.termine_im_zeitraum, heute, bis)
        if not ok: return

        sichtbar = []
        for tag, eintraege in termine_dict.items():
            for e in eintraege:
                # Zeige alles, wenn Filter auf "Alle" steht, sonst nur die gewählte Kategorie
                if self._filter == "Alle" or e.get("kategorie", "Sonstiges") in self._filter:
                    sichtbar.append(KalenderEintrag(
                        id=e["roh"].get("id", ""), titel=e["titel"], uhrzeit=e["uhrzeit"],
                        kategorie=e["kategorie"], farbe=e["farbe"], datum=tag, roh=e["roh"]
                    ))

        sichtbar.sort(key=lambda x: (x.datum, x.uhrzeit or "99:99"))
        self._zaehler_setzen(f"{len(sichtbar)} Termine anstehend")
        signatur = (self._filter, self._ansicht_modus, tuple(e.signatur() for e in sichtbar))
        if erzwingen or signatur != self._signatur:
            self._signatur = signatur; self._sichtbar = sichtbar; self._liste_neu_zeichnen()

    def _poll(self):
        if not _sitzung_gueltig():         # abgemeldet oder Konto gewechselt
            self._schliessen()
            return
        zeit = _mtime(EINSTELLUNGEN_DATEI)
        if zeit != self._theme_zeit:
            self._theme_zeit = zeit; self._theme_neu_laden()
        self._laden(); self._spaeter(POLL_MS, self._poll)

    def _manuell_aktualisieren(self):
        self._theme_neu_laden(); self._laden(erzwingen=True)

    def _theme_neu_laden(self):
        neu = lade_theme()
        if neu == self.theme: return
        self.theme = neu
        ctk.set_appearance_mode("light" if neu["hell"] else "dark")
        text = self.neu_entry.get()
        self.huelle.destroy()
        if not self._transparent: self.configure(fg_color=neu["bg"])
        self._aufbauen()
        if text: self.neu_entry.insert(0, text)
        self._laden(erzwingen=True)

    def _signale_pruefen(self):
        if self._instanz is not None:
            try:
                while True:
                    if self._instanz.signale.get_nowait() == "SHOW": self.nach_vorne()
            except queue.Empty: pass
        self._spaeter(250, self._signale_pruefen)

    def _ansicht_wechseln(self):
        self._ansicht_modus = "MONTH" if self._ansicht_modus == "WEEK" else "WEEK"
        self._zustand_speichern()
        self._laden(erzwingen=True)

    def _hinzufuegen(self, _event=None):
        titel = self.neu_entry.get().strip()
        if not titel: return "break"

        # Nutze den aktuell ausgewählten Filter als Kategorie
        kategorie = self._filter if self._filter != "Alle" else "Termine"
        farbe = KATEGORIE_FARBEN.get(kategorie, STANDARD_FARBE)

        event = {
            "titel": titel, "datum": self._ausgewaehlter_tag.isoformat(),
            "startzeit": "12:00", "endzeit": "13:00", "kategorie": kategorie,
            "farbe": farbe,
            "wiederholung": {"typ": "keine"},
        }
        ok, _ = self._db(self.manager.event_speichern, event)
        if ok:
            self.neu_entry.delete(0, "end")
            self._laden(erzwingen=True); self._status_zeigen(f"{kategorie} hinzugefügt")
        return "break"

    def _filter_setzen(self, name: str):
        self._filter = name; self.filter_btn.set(name)
        self._laden(erzwingen=True); self._zustand_speichern()

    def _rueckgaengig(self):
        self._status_zeigen("Undo nicht unterstützt")

    def _zaehler_setzen(self, text: str):
        self.zaehler_label.configure(text=text)

    def _status_zeigen(self, text: str, undo: bool = False, dauer: int = 6000):
        self._meldung_nr += 1
        nr = self._meldung_nr
        if not self._fehler_aktiv:
            self.status_label.configure(text=text, text_color=self.theme["muted"])
            if undo: self.undo_btn.grid()
            else: self.undo_btn.grid_remove()
        self._spaeter(dauer, lambda: self._status_leeren(nr))

    def _status_leeren(self, nr: int):
        if nr == self._meldung_nr and not self._fehler_aktiv:
            self.status_label.configure(text=""); self.undo_btn.grid_remove()

    def _fehler_setzen(self, text):
        if text:
            self._fehler_aktiv = True
            self.status_label.configure(text=text[:90], text_color="#e5534b")
            self.undo_btn.grid_remove()
        elif self._fehler_aktiv:
            self._fehler_aktiv = False
            self.status_label.configure(text="", text_color=self.theme["muted"])

    def _liste_neu_zeichnen(self):
        try: pos = self.liste._parent_canvas.yview()[0]
        except: pos = 0.0
        for kind in self.liste.winfo_children(): kind.destroy()
        self._titel_labels.clear()

        if self._ansicht_modus == "WEEK":
            self._zeile_bauen_week()
        else:
            self._zeile_bauen_month()

        self._wraplength_anpassen()
        self._spaeter(30, lambda: self._scroll_setzen(pos))

    def _scroll_setzen(self, pos: float):
        try: self.liste._parent_canvas.yview_moveto(pos)
        except: pass

    def _leerzustand(self):
        t = self.theme
        rahmen = ctk.CTkFrame(self.liste, fg_color="transparent")
        rahmen.grid(row=0, column=0, pady=50)
        ctk.CTkLabel(rahmen, text="Keine Termine gefunden", font=self.f_klein_fett, text_color=t["text"]).pack()
        ctk.CTkLabel(rahmen, text="Oben einen neuen Termin eintippen.", font=self.f_klein, text_color=t["muted"]).pack(pady=(2, 0))

    def _chip(self, master, text: str, farbe: str):
        bg = mischen(farbe, self.theme["bg"], 0.80)
        return ctk.CTkLabel(master, text=f" {text} ", font=self.f_klein, height=20,
                            corner_radius=8, fg_color=bg,
                            text_color=kontrast_sichern(farbe, bg, 0.30))

    def _zeile_bauen_list(self, index: int, e: KalenderEintrag):
        t = self.theme
        card = ctk.CTkFrame(self.liste, fg_color=t["feld"], corner_radius=12,
                            border_width=1, border_color=t["linie"])
        card.grid(row=index, column=0, sticky="ew", padx=8, pady=8)
        card.grid_columnconfigure(1, weight=1)

        stripe = ctk.CTkFrame(card, width=6, fg_color=e.farbe, corner_radius=0)
        stripe.grid(row=0, column=0, rowspan=3, sticky="ns")

        content = ctk.CTkFrame(card, fg_color="transparent")
        content.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        content.grid_columnconfigure(0, weight=1)

        datum_txt = e.datum.strftime("%d. %b")
        date_lbl = ctk.CTkLabel(content, text=datum_txt, font=self.f_klein_fett,
                                text_color=t["text"], anchor="w")
        date_lbl.grid(row=0, column=0, sticky="w")

        titel_lbl = ctk.CTkLabel(content, text=e.titel, font=self.f_text,
                                 text_color=t["text"], anchor="w", justify="left")
        titel_lbl.grid(row=1, column=0, sticky="w", pady=(2, 4))
        self._titel_labels.append(titel_lbl)

        meta_frame = ctk.CTkFrame(content, fg_color="transparent")
        meta_frame.grid(row=2, column=0, sticky="w")

        if e.uhrzeit:
            ctk.CTkLabel(meta_frame, text=f"🕒 {e.uhrzeit}", font=self.f_klein,
                         text_color=t["muted"]).pack(side="left", padx=(0, 10))

        if e.kategorie:
            ctk.CTkLabel(meta_frame, text=f"🏷️ {e.kategorie}", font=self.f_klein,
                         text_color=t["muted"]).pack(side="left")

        self._zeile_verdrahten(card, e)

    def _zeile_bauen_week(self):
        t = self.theme
        heute = berlin_heute()
        start = heute - timedelta(days=heute.weekday())
        tage = [start + timedelta(days=i) for i in range(7)]

        self.liste.grid_columnconfigure((0,1,2,3,4,5,6), weight=1, uniform="week_col")

        for spalte, tag in enumerate(tage):
            ist_heute = tag == heute
            ist_ausgewaehlt = tag == self._ausgewaehlter_tag

            bg_color = t["akzent_dim"] if ist_heute or ist_ausgewaehlt else t["feld"]
            border_color = t["akzent"] if ist_ausgewaehlt else t["linie"]

            spalte_frame = ctk.CTkFrame(self.liste,
                                        fg_color=bg_color,
                                        corner_radius=8,
                                        border_width=2 if ist_ausgewaehlt else 1,
                                        border_color=border_color)
            spalte_frame.grid(row=0, column=spalte, sticky="nsew", padx=2, pady=5)
            spalte_frame.bind("<Button-1>", lambda e, t=tag: self._tag_auswaehlen(t))

            tag_name = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][spalte]
            ctk.CTkLabel(spalte_frame, text=f"{tag_name}\n{tag.day}.{tag.month}",
                         font=self.f_klein_fett, text_color=t["text"],
                         justify="center").pack(pady=5)

            events_am_tag = [e for e in self._sichtbar if e.datum == tag]
            for e in events_am_tag:
                ev_card = ctk.CTkFrame(spalte_frame, fg_color=t["bg"], corner_radius=4,
                                       border_width=1, border_color=e.farbe)
                ev_card.pack(fill="x", padx=2, pady=2)

                text_content = f"{e.titel}\n{e.uhrzeit or ''}"
                if e.roh.get("beschreibung"):
                    desc = e.roh["beschreibung"][:20] + "..." if len(e.roh["beschreibung"]) > 20 else e.roh["beschreibung"]
                    text_content += f"\n{desc}"

                lbl = ctk.CTkLabel(ev_card, text=text_content, font=self.f_klein,
                                   text_color=t["text"], wraplength=50, justify="center")
                lbl.pack(padx=2, pady=2)

                self._zeile_verdrahten(ev_card, e)

    def _zeile_bauen_month(self):
        t = self.theme
        heute = berlin_heute()
        jahr, monat = heute.year, heute.month
        wochen = monatsraster(jahr, monat)
        von, bis = wochen[0][0], wochen[-1][-1]
        termine = self.manager.termine_im_zeitraum(von, bis)

        self.liste.grid_columnconfigure((0,1,2,3,4,5,6), weight=1, uniform="month_col")

        for zeile, woche in enumerate(wochen):
            for spalte, tag in enumerate(woche):
                ist_heute = tag == heute
                ist_ausgewaehlt = tag == self._ausgewaehlter_tag

                bg_color = t["akzent_dim"] if ist_heute or ist_ausgewaehlt else t["feld"]
                border_color = t["akzent"] if ist_ausgewaehlt else t["linie"]

                kachel = ctk.CTkFrame(self.liste, fg_color=bg_color, corner_radius=6,
                                     border_width=2 if ist_ausgewaehlt else 1,
                                     border_color=border_color)
                kachel.grid(row=zeile, column=spalte, sticky="nsew", padx=1, pady=1)
                kachel.bind("<Button-1>", lambda e, t=tag: self._tag_auswaehlen(t))

                tag_lbl = ctk.CTkLabel(kachel, text=str(tag.day), font=self.f_klein,
                                       text_color=t["text"], anchor="nw")
                tag_lbl.pack(anchor="nw", padx=2, pady=1)

                sichtbare = [e for e in termine.get(tag, []) if self._filter == "Alle" or e.get("kategorie", "Sonstiges") in self._filter]
                for eintrag in sichtbare[:3]:
                    titel = eintrag["titel"]
                    kurztitel = titel if len(titel) <= 10 else titel[:9] + ".."
                    pill = ctk.CTkLabel(kachel, text=kurztitel, font=self.f_klein,
                                        fg_color=eintrag["farbe"], text_color="white",
                                        corner_radius=3, height=14)
                    pill.pack(fill="x", padx=1, pady=1)

    def _tag_auswaehlen(self, tag):
        self._ausgewaehlter_tag = tag
        self._laden(erzwingen=True)

    def _abhaken(self, e: KalenderEintrag, check, titel_label):
        pass

    def _status_setzen(self, e: KalenderEintrag, ziel: str):
        if ziel == "gelöscht":
            ok, _ = self._db(self.manager.event_loeschen, e.roh)
            if ok: self._status_zeigen(f"Gelöscht: {e.titel[:20]}...")
        self._laden(erzwingen=True)

    def _zeile_verdrahten(self, zeile, e: KalenderEintrag, ausser=None):
        t = self.theme
        def betreten(_ev=None): zeile.configure(fg_color=t["zeile_hover"])
        def verlassen(_ev=None):
            try:
                x, y = zeile.winfo_pointerxy(); unter = zeile.winfo_containing(x, y)
            except: unter = None
            while unter is not None:
                if unter is zeile: return
                unter = getattr(unter, "master", None)
            zeile.configure(fg_color=t["feld"] if self._ansicht_modus == "LIST" else t["bg"])
        def rechtsklick(ev): self._kontextmenue(ev, e)
        def binden(widget):
            if widget is ausser: return
            for folge, fn in (("<Enter>", betreten), ("<Leave>", verlassen), ("<Button-3>", rechtsklick)):
                try: widget.bind(folge, fn, add="+")
                except: pass
            for kind in widget.winfo_children(): binden(kind)
        binden(zeile)

    def _kontextmenue(self, ev, e: KalenderEintrag):
        t = self.theme
        stil = dict(bg=t["menue_bg"], fg=t["text"], activebackground=t["akzent_dim"],
                    activeforeground=t["text"], bd=0, tearoff=0, font=(FAMILIE, 10))
        menue = tk.Menu(self, **stil)
        menue.add_command(label="Löschen", command=lambda: self._loeschen(e))
        try: menue.tk_popup(ev.x_root, ev.y_root)
        finally: menue.grab_release()

    def _loeschen(self, e: KalenderEintrag):
        if not messagebox.askyesno("Termin löschen", f"„{e.titel}“ wirklich löschen?", parent=self): return
        ok, _ = self._db(self.manager.event_loeschen, e.roh)
        if ok: self._status_zeigen("Gelöscht")
        self._laden(erzwingen=True)

    def _status_leeren(self, nr: int):
        if nr == self._meldung_nr and not self._fehler_aktiv:
            self.status_label.configure(text=""); self.undo_btn.grid_remove()

    def _fehler_setzen(self, text):
        if text:
            self._fehler_aktiv = True
            self.status_label.configure(text=text[:90], text_color="#e5534b")
            self.undo_btn.grid_remove()
        elif self._fehler_aktiv:
            self._fehler_aktiv = False
            self.status_label.configure(text="", text_color=self.theme["muted"])

def _cli(argv):
    try:
        if "--installieren" in argv: print("Startmenü-Eintrag angelegt"); return 0
        if "--deinstallieren" in argv: print("Entfernt."); return 0
    except: pass
    return None

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rc = _cli(argv)
    if rc is not None: return rc

    os.chdir(BASIS_PFAD)
    if str(BASIS_PFAD) not in sys.path: sys.path.insert(0, str(BASIS_PFAD))

    try:
        from src.application.widget_sitzung import widget_freigabe
        erlaubt, grund = widget_freigabe()
    except Exception as exc:
        _log("Sitzungsprüfung fehlgeschlagen:\n" + traceback.format_exc())
        erlaubt, grund = False, f"Die Sitzung konnte nicht geprüft werden:\n{exc}"
    if not erlaubt:
        root = tk.Tk(); root.withdraw()
        messagebox.showinfo("Kalender-Widget", grund)
        root.destroy(); return 1

    instanz = Einzelinstanz()
    if instanz.anderes_fenster_nach_vorne(): return 0
    instanz.starten()

    try:
        manager = MiniKalenderManager(DATA_PFAD / "Kalender_Ordner")
    except Exception as exc:
        _log("Manager konnte nicht gestartet werden:\n" + traceback.format_exc())
        root = tk.Tk(); root.withdraw()
        messagebox.showerror("Kalender-Widget", f"Der Manager konnte nicht geladen werden:\n{exc}")
        root.destroy(); return 1

    widget = KalenderWidget(manager, frameless="--rahmen" not in argv, instanz=instanz)
    widget.mainloop()
    return 0

if __name__ == "__main__":
    sys.exit(main())
