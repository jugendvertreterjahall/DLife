"""
Gemeinsame Bausteine für die Fitness-UI: Farben, Schriften und
wiederverwendbare kleine Widgets (Stat-Karten, Fortschrittsbalken,
Leer-Zustände). Verhindert Styling-Duplikate über die vielen Screens
hinweg und sorgt für konsistente Typografie (Punkt 16 des Fitness-
Auftrags).

E41 (Farbschema): Es gibt keine festen Grüntöne mehr. Jede Fläche fragt beim
Erzeugen die aktuelle Farbwelt (``ui.theme``) nach ihrer Rolle – Karte, zweite
Fläche, Rahmen, Text. So entsteht jede Karte gleich im gewählten Schema (kein
grünes Aufblitzen, auch bei dynamisch erzeugten Karten). Die alten Namen
(``FARBE_KARTE`` …) bleiben lesbar und liefern die aktuelle Rollenfarbe.
Fest bleiben nur Signalfarben: Gelb für Hauptaktionen/Erfolg, Rot für Löschen.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from ui import theme

SCHRIFT_TITEL = ("Candara", 26, "bold")
SCHRIFT_ABSCHNITT = ("Candara", 18, "bold")
SCHRIFT_KARTE_TITEL = ("Candara", 15, "bold")
SCHRIFT_TEXT = ("Candara", 13)
SCHRIFT_KLEIN = ("Candara", 11)
SCHRIFT_ZAHL_GROSS = ("Candara", 30, "bold")
SCHRIFT_BUTTON = ("Candara", 14, "bold")

FARBE_ERFOLG = "#ffd54a"            # Akzent für Hauptaktionen und Erfolge – in jedem Schema gleich (kein Grün)
FARBE_ERFOLG_HOVER = "#e6bd3f"
TEXT_AUF_AKZENT = "#1a1a1a"
FARBE_GEFAHR = theme.FARBE_FEHLER            # dasselbe Rot wie überall in DLife (weiße Schrift ≥ 4,5:1)
FARBE_GEFAHR_HOVER = theme.FARBE_FEHLER_HOVER

# Ersatzwerte nur für den Fall, dass noch keine Farbwelt gesetzt ist (z. B. Einzeltests ohne Hauptprogramm).
_ERSATZ = {"karte": "#1f7a34", "feld": "#14501f", "kontur": "#0d3814", "knopf_hover": "#26502c",
           "sidebar": "#326237", "hintergrund": "#56c15f"}
_ALTE_NAMEN = {"FARBE_KARTE": "karte", "FARBE_KARTE_HELL": "feld", "FARBE_TEXT_HELL": "text",
               "FARBE_TEXT_GEDAEMPFT": "text_gedaempft"}


def farbe(rolle: str) -> str:
    """Aktuelle Fitness-Farbe einer Rolle: ``karte`` (Karten), ``feld`` (zweite Fläche, Zeilen, gesperrte Erfolge),
    ``kontur`` (Spur von Fortschrittsbalken), ``knopf_hover``, ``sidebar``, ``hintergrund``, ``text`` (auf Karte,
    zweiter Fläche und Hintergrund lesbar), ``text_gedaempft``, ``text_sidebar`` (auf der Leiste). Werte wie die, mit denen das Hauptprogramm beim
    Schemawechsel ``FitnessDashboard.set_theme`` aufruft – dadurch passen Neuaufbau und Umfärbung zusammen."""
    p = theme.palette
    if rolle == "text":                      # auf Karte, zweiter Fläche und Seitenhintergrund lesbar
        return theme.lesbar_auf(p.text_wunsch, p.karte, p.feld, p.hintergrund) if p.gesetzt else "#ffffff"
    if rolle == "text_gedaempft":
        return theme.gedaempft_auf(farbe("text"), p.karte, p.feld, p.hintergrund) if p.gesetzt else "#dcf2e1"
    if rolle == "text_sidebar":              # auf der dunkleren Leiste (Trainingskopf, Pausenzeile)
        return theme.rolle("text", "#ffffff")
    return theme.rolle(rolle, _ERSATZ[rolle])


def _akzent_wenn(mindest: float, grund: str | None) -> str:
    gruende = (grund,) if grund else (farbe("karte"), farbe("feld"), farbe("hintergrund"))
    if min(theme.kontrast(FARBE_ERFOLG, g) for g in gruende) >= mindest:
        return FARBE_ERFOLG
    return theme.lesbar(farbe("text"), grund) if grund else farbe("text")


def akzent_text(grund: str | None = None) -> str:
    """Gelber Akzent als Schrift nur, wo er lesbar ist (Kontrast ≥ 4,5:1) – sonst die normale Schrift.
    Ohne ``grund`` muss er auf Karte, zweiter Fläche, Seitenleiste und Hintergrund lesbar sein."""
    return _akzent_wenn(4.5, grund)


def akzent_grafik(grund: str | None = None) -> str:
    """Gelb für Linien/Balken, wenn es sich vom Grund abhebt (≥ 3:1), sonst die Schriftfarbe."""
    return _akzent_wenn(3.0, grund)


def diagramm_farben() -> dict[str, str]:
    """Farben für Liniendiagramme auf einer Karte – gleich beim Zeichnen aus der aktuellen Farbwelt."""
    return {"linienfarbe": akzent_grafik(farbe("karte")), "achsenfarbe": farbe("text_gedaempft"),
            "punktfarbe": farbe("text")}


def balken_farben() -> dict[str, str]:
    return {"balkenfarbe": akzent_grafik(farbe("karte")), "textfarbe": farbe("text")}


_MIT_SCHRIFT = (ctk.CTkLabel, ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkRadioButton, ctk.CTkSwitch)


def lesbarkeit_sichern(wurzel) -> int:
    """Schrift, die auf ihrem tatsächlichen Untergrund zu schwach ist (< 4,5:1), bekommt eine lesbare Farbe – direkt
    nach dem Aufbau einer Ansicht, bevor sie gezeichnet wird (Abschnittstitel auf der Seite, Text auf Karten,
    Navigation). Fitness färbt sich selbst (Sonderfall im Farbschema), deshalb sichert sie ihre Lesbarkeit hier.
    Rückgabe: Anzahl angepasster Widgets."""
    if not theme.palette.gesetzt:
        return 0
    angepasst, stapel = 0, [wurzel]
    while stapel:
        widget = stapel.pop()
        try:
            stapel.extend(widget.winfo_children())
        except tk.TclError:
            continue
        if not isinstance(widget, _MIT_SCHRIFT):
            continue
        try:
            schrift = theme._aktuell(widget.cget("text_color"))
            eigen = theme._aktuell(widget.cget("fg_color")) if isinstance(widget, (ctk.CTkButton, ctk.CTkLabel)) \
                else "transparent"
        except (ValueError, tk.TclError):
            continue
        grund = eigen if isinstance(eigen, str) and eigen != "transparent" else theme.effektiver_hintergrund(widget.master)
        if not grund or theme._rgb(schrift) is None or theme._rgb(grund) is None:
            continue
        if theme.kontrast(schrift, grund) < 4.5:
            widget.configure(text_color=theme.lesbar(schrift, grund))
            angepasst += 1
    return angepasst


def __getattr__(name: str) -> str:
    """Alte Konstantennamen (``ui.FARBE_KARTE`` …) liefern die aktuelle Rollenfarbe – nie einen festen Grünwert."""
    if name in _ALTE_NAMEN:
        return farbe(_ALTE_NAMEN[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def karte(master, **kwargs) -> ctk.CTkFrame:
    einstellungen = dict(fg_color=farbe("karte"), corner_radius=14)
    einstellungen.update(kwargs)
    return ctk.CTkFrame(master, **einstellungen)


def abschnittstitel(master, text: str, **kwargs) -> ctk.CTkLabel:
    einstellungen = dict(font=SCHRIFT_ABSCHNITT, text_color=farbe("text"), anchor="w")
    einstellungen.update(kwargs)
    return ctk.CTkLabel(master, text=text, **einstellungen)


def primaerer_button(master, text: str, command: Callable, **kwargs) -> ctk.CTkButton:
    einstellungen = dict(
        font=SCHRIFT_BUTTON, height=40, corner_radius=10,
        fg_color=FARBE_ERFOLG, hover_color=FARBE_ERFOLG_HOVER, text_color=TEXT_AUF_AKZENT,
    )
    einstellungen.update(kwargs)
    return ctk.CTkButton(master, text=text, command=command, **einstellungen)


def sekundaerer_button(master, text: str, command: Callable, **kwargs) -> ctk.CTkButton:
    einstellungen = dict(
        font=SCHRIFT_TEXT, height=36, corner_radius=10,
        fg_color=farbe("feld"), hover_color=farbe("knopf_hover"), text_color=farbe("text"),
    )
    einstellungen.update(kwargs)
    return ctk.CTkButton(master, text=text, command=command, **einstellungen)


def leerer_hinweis(master, text: str) -> ctk.CTkLabel:
    """Für Punkt 'Empty-States müssen erkennbar sein': ein klar als 'noch
    keine Daten' erkennbarer Hinweistext statt einer stummen 0 oder einer
    leeren Fläche."""
    return ctk.CTkLabel(master, text=text, font=SCHRIFT_TEXT,
                         text_color=farbe("text_gedaempft"), justify="left")


class StatKarte(ctk.CTkFrame):
    """Kompakte Kennzahl-Karte: großer Wert + Titel (+ optionale Unterzeile)."""

    def __init__(self, master, titel: str, wert: str, unterzeile: str = "", **kwargs):
        super().__init__(master, fg_color=farbe("karte"), corner_radius=14, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        self._wert_label = ctk.CTkLabel(self, text=wert, font=SCHRIFT_ZAHL_GROSS,
                                         text_color=farbe("text"), anchor="w")
        self._wert_label.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 0))
        ctk.CTkLabel(self, text=titel, font=SCHRIFT_TEXT, text_color=farbe("text_gedaempft"),
                     anchor="w").grid(row=1, column=0, sticky="w", padx=16,
                                       pady=(0, 4 if unterzeile else 14))
        self._unterzeile_label: Optional[ctk.CTkLabel] = None
        if unterzeile:
            self._unterzeile_label = ctk.CTkLabel(
                self, text=unterzeile, font=SCHRIFT_KLEIN,
                text_color=farbe("text_gedaempft"), anchor="w")
            self._unterzeile_label.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 14))

    def aktualisieren(self, wert: str, unterzeile: Optional[str] = None) -> None:
        self._wert_label.configure(text=wert)
        if unterzeile is not None and self._unterzeile_label is not None:
            self._unterzeile_label.configure(text=unterzeile)


class Fortschrittskarte(ctk.CTkFrame):
    """Karte mit Titel, Fortschrittsbalken und Prozentanzeige - für Ziele
    und zielbasierte Achievements."""

    def __init__(self, master, titel: str, unterzeile: str, anteil: float, **kwargs):
        super().__init__(master, fg_color=farbe("karte"), corner_radius=14, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        kopf.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(kopf, text=titel, font=SCHRIFT_KARTE_TITEL,
                     text_color=farbe("text"), anchor="w").grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(kopf, text=f"{round(anteil * 100)} %", font=SCHRIFT_KARTE_TITEL,
                     text_color=akzent_text()).grid(row=0, column=1, sticky="e")
        self._balken = ctk.CTkProgressBar(self, progress_color=akzent_grafik(farbe("kontur")),
                                           fg_color=farbe("kontur"), height=10, corner_radius=6)
        self._balken.set(min(1.0, max(0.0, anteil)))
        self._balken.grid(row=1, column=0, sticky="ew", padx=16)
        ctk.CTkLabel(self, text=unterzeile, font=SCHRIFT_KLEIN,
                     text_color=farbe("text_gedaempft"), anchor="w").grid(
            row=2, column=0, sticky="w", padx=16, pady=(6, 14))


def sekunden_als_text(sekunden: int) -> str:
    sekunden = max(0, int(sekunden))
    minuten, rest = divmod(sekunden, 60)
    return f"{minuten}:{rest:02d}"


def scrollbarer_bereich(master, **kwargs) -> ctk.CTkScrollableFrame:
    einstellungen = dict(fg_color="transparent")
    einstellungen.update(kwargs)
    return ctk.CTkScrollableFrame(master, **einstellungen)
