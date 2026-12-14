"""DLive-Designsystem: Maße, Schriften, Palette und wiederverwendbare Bausteine.

Abgeleitet aus dem Bestand (Einstellungsseite, Dashboards) – keine neue
Optik, sondern die vorhandene als verbindliche Regel:

* Schrift Candara; Seitentitel 28 fett, Kartentitel 18 fett, Fließtext 13, Hinweise 12.
* Karten: Eckenradius 12, Innenabstand 15, Abstand zwischen Karten 10, Seitenrand 20.
* Farben legt der Nutzer fest (Akzentfarbe/eigene Farben). ``_theme_anwenden`` im
  Hauptskript berechnet daraus die Farbwelt, färbt alle vorhandenen Widgets um und
  meldet das Ergebnis hier als ``palette``. Bausteine dieses Moduls verwenden die
  Palette schon beim Entstehen; ``nachfaerben`` bringt später aufgebaute Teilbäume
  (Listen, Tabellenzeilen) auf denselben Stand. Fest sind nur Signalfarben für
  Zustände und Löschaktionen.

Neue Oberflächen verwenden ausschließlich diese Bausteine, damit sich jedes
Modul wie derselbe Teil von DLive anfühlt.
"""
from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, fields

import customtkinter as ctk

SCHRIFT = "Candara"
GROESSE_SEITENTITEL = 28
GROESSE_KARTENTITEL = 18
GROESSE_TEXT = 13
GROESSE_HINWEIS = 12

RADIUS_KARTE = 12
ABSTAND_INNEN = 15
ABSTAND_KARTEN = 10
RAND_SEITE = 20

# Signalfarben (unabhängig von der Akzentfarbe, in Hell und Dunkel lesbar)
FARBE_OK = "#2e7d32"
FARBE_WARNUNG = "#f9a825"
FARBE_FEHLER = "#c62828"        # steht auch in der Warnknopf-Liste der Färbe-Logik
FARBE_FEHLER_HOVER = "#7f0000"
FARBE_NEUTRAL = "#455a64"
TEXT_AUF_KARTE = "white"
_GEFAHR_FARBEN = {FARBE_FEHLER, "red", "#b71c1c"}
_SIGNAL_FARBEN = {FARBE_OK, FARBE_WARNUNG, FARBE_FEHLER, "#ff6b6b", "red", "#b71c1c"}
HELL, DUNKEL = "#ffffff", "#111111"
_FEHLERARTEN = (ValueError, TypeError, KeyError, AttributeError, tk.TclError)
_SIGNAL_VARIANTEN: dict[str, str] = {}      # angepasste Signalfarbe → ursprüngliche (für spätere Wechsel)


def _ist_signal(farbe: str) -> bool:
    return farbe.lower() in _SIGNAL_FARBEN or farbe.lower() in _SIGNAL_VARIANTEN


def _signal_grundton(farbe: str) -> str:
    return _SIGNAL_VARIANTEN.get(farbe.lower(), farbe)


@dataclass
class Palette:
    """Die aktuell geltende Farbwelt (E37 F1: zentral berechnet, mit lesbaren Textfarben je Fläche)."""
    gesetzt: bool = False
    text: str = TEXT_AUF_KARTE      # lesbar auf Karten/Seitenleiste – Standard für neue Bausteine
    hintergrund: str = ""           # Seitenfläche
    sidebar: str = ""               # Seitenleiste, Karten und Leisten der neuen Ansichten
    karte: str = ""                 # leicht abgesetzte Fläche auf dem Hintergrund
    feld: str = ""                  # Eingabefelder, Textboxen
    kontur: str = ""                # Rahmen von Feldern
    knopf: str = ""
    knopf_hover: str = ""
    knopf_kontur: str = ""
    text_wunsch: str = TEXT_AUF_KARTE   # vom Nutzer gewählt; je Fläche nur verwendet, wenn lesbar
    text_hintergrund: str = TEXT_AUF_KARTE
    text_knopf: str = TEXT_AUF_KARTE
    text_feld: str = TEXT_AUF_KARTE
    text_gedaempft: str = "#bbbbbb"
    roh_hintergrund: str = ""       # Rohwerte aus den Einstellungen (mit ihnen sind ältere Widgets entstanden)
    roh_sidebar: str = ""

    def farben(self) -> set[str]:
        return {str(getattr(self, f.name)).lower() for f in fields(self) if f.name != "gesetzt" and getattr(self, f.name)}


palette = Palette()


def palette_setzen(**farben: str) -> None:
    """Einzelne Palettenfarben setzen (Kompatibilität; das Hauptfenster nutzt ``palette_uebernehmen``)."""
    for name, wert in farben.items():
        if not hasattr(palette, name):
            raise AttributeError(f"Unbekannte Palettenfarbe: {name}")
        setattr(palette, name, wert)
    palette.gesetzt = True


def palette_uebernehmen(neu: Palette) -> None:
    """Die globale Palette auf ``neu`` setzen – dasselbe Objekt, damit alle Module sie sehen."""
    for feld in fields(Palette):
        setattr(palette, feld.name, getattr(neu, feld.name))


def schrift(groesse: int = GROESSE_TEXT, fett: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(SCHRIFT, size=groesse, weight="bold" if fett else "normal")


# --------------------------------------------------------------------------- Farben rechnen
_RGB: dict[str, tuple[int, int, int] | None] = {}
_BENANNT = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0)}


def _aktuell(farbe):
    """CustomTkinter-Farben sind oft (hell, dunkel) – maßgeblich ist die zum Erscheinungsbild passende."""
    if isinstance(farbe, (tuple, list)):
        return farbe[1] if ctk.get_appearance_mode() == "Dark" and len(farbe) > 1 else farbe[0]
    return farbe


def _rgb(farbe) -> tuple[int, int, int] | None:
    farbe = _aktuell(farbe)
    if not isinstance(farbe, str) or not farbe or farbe == "transparent":
        return None
    schluessel = farbe.lower()
    if schluessel not in _RGB:
        wert = _BENANNT.get(schluessel)
        roh = schluessel.lstrip("#")
        if schluessel.startswith("#") and len(roh) in (3, 6):
            roh = "".join(z * 2 for z in roh) if len(roh) == 3 else roh
            try:
                wert = tuple(int(roh[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                wert = None
        elif wert is None and tk._default_root is not None:       # benannte Tk-Farben („gray20“ …)
            try:
                r, g, b = tk._default_root.winfo_rgb(farbe)
                wert = (r // 257, g // 257, b // 257)
            except tk.TclError:
                wert = None
        _RGB[schluessel] = wert
    return _RGB[schluessel]


def luminanz(farbe) -> float:
    werte = _rgb(farbe)
    if werte is None:
        return 0.5
    kanal = [w / 255 for w in werte]
    kanal = [k / 12.92 if k <= 0.04045 else ((k + 0.055) / 1.055) ** 2.4 for k in kanal]
    return 0.2126 * kanal[0] + 0.7152 * kanal[1] + 0.0722 * kanal[2]


def kontrast(a, b) -> float:
    """Kontrastverhältnis nach WCAG (1 … 21)."""
    hell, dunkel = sorted((luminanz(a), luminanz(b)), reverse=True)
    return (hell + 0.05) / (dunkel + 0.05)


def mischen(vorne, hinten, anteil: float) -> str:
    a, b = _rgb(vorne) or (128, 128, 128), _rgb(hinten) or (128, 128, 128)
    return "#{:02x}{:02x}{:02x}".format(*(round(a[i] * (1 - anteil) + b[i] * anteil) for i in range(3)))


def hover(farbe) -> str:
    """Hover-Ton einer Fläche: etwas heller auf dunklem, etwas dunkler auf hellem Grund."""
    return mischen(farbe, "#000000" if luminanz(farbe) >= 0.5 else "#ffffff", 0.12)


def lesbar(text, grund, mindest: float = 4.5) -> str:
    """Die Wunsch-Textfarbe, wenn sie auf ``grund`` lesbar ist (WCAG AA), sonst Weiß oder Fast-Schwarz."""
    if _rgb(grund) is None:
        return text
    if _rgb(text) is not None and kontrast(text, grund) >= mindest:
        return text
    return _beste_schrift(lambda kandidat: kontrast(kandidat, grund), mindest)


def _beste_schrift(wert: Callable[[str], float], mindest: float) -> str:
    """Weiß oder Fast-Schwarz – je nachdem, was besser lesbar ist; reicht beides nicht (mittlere Töne), reines Schwarz."""
    besser = max((HELL, DUNKEL), key=wert)
    if wert(besser) >= mindest or wert("#000000") <= wert(besser):
        return besser
    return "#000000"


def lesbar_auf(text, *gruende, mindest: float = 4.5) -> str:
    """Wie ``lesbar``, aber für Schrift, die auf mehreren Flächen erscheint: die Farbe mit dem besten schlechtesten Wert."""
    gruende = [g for g in gruende if _rgb(g) is not None]
    if not gruende or (_rgb(text) is not None and min(kontrast(text, g) for g in gruende) >= mindest):
        return text
    return _beste_schrift(lambda kandidat: min(kontrast(kandidat, g) for g in gruende), mindest)


def gedaempft(text, grund, mindest: float = 4.5) -> str:
    """Zurückgenommene Schrift (Hinweise, deaktiviert): so weit zum Hintergrund gemischt, wie der Kontrast erlaubt."""
    for anteil in (0.35, 0.28, 0.2, 0.12, 0.0):
        kandidat = mischen(text, grund, anteil)
        if kontrast(kandidat, grund) >= mindest:
            return kandidat
    return text


def signal_lesbar(farbe, grund, mindest: float = 4.5) -> str:
    """Signalfarbe (Fehler rot, OK grün …) behält ihren Farbton und wird nur so weit aufgehellt bzw. abgedunkelt, bis
    sie auf ``grund`` lesbar ist – statt durch Schwarz/Weiß ersetzt zu werden und ihre Bedeutung zu verlieren."""
    if _rgb(grund) is None or _rgb(farbe) is None or kontrast(farbe, grund) >= mindest:
        return farbe
    for anteil in (0.15, 0.3, 0.45, 0.6, 0.75, 0.9):
        for ziel in ("#000000", "#ffffff"):
            kandidat = mischen(farbe, ziel, anteil)
            if kontrast(kandidat, grund) >= mindest:
                _SIGNAL_VARIANTEN[kandidat.lower()] = _SIGNAL_VARIANTEN.get(str(farbe).lower(), farbe)
                return kandidat
    return lesbar(farbe, grund, mindest)


def gedaempft_auf(text, *gruende, mindest: float = 4.5) -> str:
    """Zurückgenommene Schrift, die auf ALLEN genannten Flächen lesbar bleibt (für Ansichten mit mehreren Flächen)."""
    gruende = [g for g in gruende if _rgb(g) is not None]
    if not gruende:
        return text
    for anteil in (0.35, 0.28, 0.2, 0.12, 0.06, 0.0):
        kandidat = mischen(text, gruende[0], anteil)
        if min(kontrast(kandidat, g) for g in gruende) >= mindest:
            return kandidat
    return lesbar_auf(text, *gruende)


def farbwelt(hintergrund: str, sidebar: str, text: str) -> Palette:
    """Berechnet aus den Nutzerfarben die komplette Farbwelt (ohne etwas zu verändern)."""
    zielton = "#ffffff" if luminanz(hintergrund) < 0.5 else "#000000"
    seitenleiste = sidebar
    if abs(luminanz(seitenleiste) - luminanz(hintergrund)) < 0.16:      # Seitenleiste muss sich abheben
        for anteil in (0.18, 0.30, 0.45, 0.60, 0.78, 1.0):
            seitenleiste = mischen(sidebar, zielton, anteil)
            if abs(luminanz(seitenleiste) - luminanz(hintergrund)) >= 0.16:
                break
    knopf = mischen(seitenleiste, zielton, 0.06)
    feld = mischen(hintergrund, zielton, 0.14)
    auf_karte = lesbar(text, seitenleiste)
    return Palette(
        gesetzt=True, text=auf_karte, hintergrund=hintergrund, sidebar=seitenleiste,
        karte=mischen(hintergrund, zielton, 0.055), feld=feld, kontur=mischen(hintergrund, zielton, 0.30),
        knopf=knopf, knopf_hover=hover(knopf), knopf_kontur=mischen(seitenleiste, zielton, 0.22), text_wunsch=text,
        text_hintergrund=lesbar(text, hintergrund), text_knopf=lesbar(text, knopf), text_feld=lesbar(text, feld),
        text_gedaempft=gedaempft(auf_karte, seitenleiste), roh_hintergrund=hintergrund, roh_sidebar=sidebar,
    )


# --------------------------------------------------------------------------- Färben
def _aussen(widget):
    """Nächstes Widget nach oben. Bei CTkScrollableFrame der Rahmen, in den sie gesetzt wurde – NICHT ihre innere
    Zeichenfläche: deren Farbe stammt vom Aufbau und war nach einem Wechsel alt (12.12.: grüne Ränder zwischen den
    Karten einer Liste im blauen Schema)."""
    if isinstance(widget, ctk.CTkScrollableFrame) and getattr(widget, "_parent_frame", None) is not None:
        return widget._parent_frame.master
    return getattr(widget, "master", None)


def rolle(name: str, ersatz: str) -> str:
    """Aktuelle Farbe einer Rolle der Farbwelt (``sidebar`` = Karten/Leisten, ``text`` = Schrift darauf,
    ``text_gedaempft``, ``hintergrund``, ``text_hintergrund``, ``knopf``, ``knopf_hover`` …) – vor dem ersten Farbschema
    ``ersatz``. Für alles, was nach dem Start entsteht (Listenzeilen, Karten, Dialoge): Es bekommt beim Erzeugen gleich
    die richtige Farbe, statt erst in der Grundfarbe zu erscheinen und später nachgefärbt zu werden (12./13.12.2026:
    Lernplaner – Schrittzeilen blitzten grün auf, Videozeilen blieben grün)."""
    wert = getattr(palette, name, "") if palette.gesetzt else ""
    return wert if isinstance(wert, str) and wert else ersatz


def effektiver_hintergrund(widget) -> str | None:
    """Die Farbe, auf der ein Widget tatsächlich liegt (erste nicht transparente Fläche nach oben)."""
    while widget is not None:
        try:
            if isinstance(widget, (ctk.CTkBaseClass, ctk.CTkScrollableFrame, ctk.CTk, ctk.CTkToplevel)):
                farbe = _aktuell(widget.cget("fg_color"))
            else:
                farbe = widget.cget("background")
        except _FEHLERARTEN:
            farbe = None
        if isinstance(farbe, str) and farbe and farbe != "transparent":
            return farbe
        widget = _aussen(widget)
    return None


def _alle(wurzel):
    stapel = [wurzel]
    while stapel:
        widget = stapel.pop()
        yield widget
        try:
            stapel.extend(widget.winfo_children())
        except tk.TclError:
            pass


_CTK_MIT_INNEREM = (ctk.CTkButton, ctk.CTkLabel, ctk.CTkOptionMenu, ctk.CTkEntry, ctk.CTkCheckBox, ctk.CTkRadioButton,
                    ctk.CTkSwitch, ctk.CTkComboBox, ctk.CTkTextbox, ctk.CTkSegmentedButton, ctk.CTkSlider,
                    ctk.CTkProgressBar, ctk.CTkScrollbar)


def _regeln(w, p: Palette, flaeche: Callable[[object, str], str], tk_zuordnung: dict[str, str]) -> None:
    """Farbregeln für EIN Widget – alle Zustände (Fläche, Hover, Rahmen, Auswahl, Aufklappmenü, Häkchen, Text,
    deaktivierter Text). Text wird gegen den tatsächlichen Hintergrund lesbar gewählt."""
    if isinstance(w, (ctk.CTk, ctk.CTkToplevel)):
        w.configure(fg_color=p.hintergrund)
    elif isinstance(w, ctk.CTkSegmentedButton):
        text = p.text_knopf if kontrast(p.text_knopf, p.karte) >= 4.5 else lesbar(p.text_wunsch, p.karte)
        w.configure(fg_color=p.karte, selected_color=p.knopf, selected_hover_color=p.knopf_hover,   # border_color: nicht änderbar
                    unselected_color=p.karte, unselected_hover_color=hover(p.karte), text_color=text,
                    text_color_disabled=gedaempft(text, p.karte, 3.0))
    elif isinstance(w, ctk.CTkTabview):
        # 12.12. (Sichtprüfung Schule → Ziele): CTkTabview ist kein CTkFrame – seine Fläche und die Reiterleiste
        # blieben in der fest eingebauten Farbe (z. B. Graugrün im blauen Schema).
        farbe = _aktuell(w.cget("fg_color"))
        text = p.text_knopf if kontrast(p.text_knopf, p.karte) >= 4.5 else lesbar(p.text_wunsch, p.karte)
        w.configure(fg_color=flaeche(w, farbe) if farbe != "transparent" else p.hintergrund, border_color=p.kontur,
                    segmented_button_fg_color=p.karte, segmented_button_selected_color=p.knopf,
                    segmented_button_selected_hover_color=p.knopf_hover, segmented_button_unselected_color=p.karte,
                    segmented_button_unselected_hover_color=hover(p.karte), text_color=text,
                    text_color_disabled=gedaempft(text, p.karte, 3.0))
    elif isinstance(w, (ctk.CTkFrame, ctk.CTkScrollableFrame)):
        farbe = _aktuell(w.cget("fg_color"))
        if farbe != "transparent":
            w.configure(fg_color=flaeche(w, farbe))
        if isinstance(w, ctk.CTkScrollableFrame):
            w.configure(scrollbar_button_color=p.kontur, scrollbar_button_hover_color=p.knopf_hover,
                        label_fg_color=p.sidebar, label_text_color=lesbar(p.text_wunsch, p.sidebar))
    elif isinstance(w, ctk.CTkButton):
        farbe = _aktuell(w.cget("fg_color"))
        if isinstance(farbe, str) and farbe.lower() in _GEFAHR_FARBEN:
            w.configure(text_color="white", hover_color=FARBE_FEHLER_HOVER)   # vorher blieb hier das Grün des Grundthemas
        elif farbe == "transparent":                 # Listenzeilen, Menüpunkte: Hover passt zur Fläche darunter
            grund = effektiver_hintergrund(w.master) or p.hintergrund
            text = lesbar(p.text_wunsch, grund)
            w.configure(hover_color=hover(grund), text_color=text, text_color_disabled=gedaempft(text, grund, 3.0))
        else:
            w.configure(fg_color=p.knopf, hover_color=p.knopf_hover, border_width=1, border_color=p.knopf_kontur,
                        text_color=p.text_knopf, text_color_disabled=gedaempft(p.text_knopf, p.knopf, 3.0))
    elif isinstance(w, (ctk.CTkOptionMenu, ctk.CTkComboBox)):
        menue = {"dropdown_fg_color": p.karte, "dropdown_hover_color": hover(p.karte),
                 "dropdown_text_color": lesbar(p.text_wunsch, p.karte)}
        if isinstance(w, ctk.CTkOptionMenu):
            w.configure(fg_color=p.knopf, button_color=p.knopf, button_hover_color=p.knopf_hover, text_color=p.text_knopf,
                        text_color_disabled=gedaempft(p.text_knopf, p.knopf, 3.0), **menue)
        else:
            w.configure(fg_color=p.feld, border_color=p.kontur, button_color=p.knopf, button_hover_color=p.knopf_hover,
                        text_color=p.text_feld, text_color_disabled=gedaempft(p.text_feld, p.feld, 3.0), **menue)
    elif isinstance(w, ctk.CTkEntry):
        w.configure(fg_color=p.feld, text_color=p.text_feld, border_color=p.kontur, border_width=1,
                    placeholder_text_color=gedaempft(p.text_feld, p.feld, 3.0))
    elif isinstance(w, ctk.CTkTextbox):
        w.configure(fg_color=p.feld, text_color=p.text_feld, border_color=p.kontur, border_width=1,
                    scrollbar_button_color=p.kontur, scrollbar_button_hover_color=p.knopf_hover)
    elif isinstance(w, (ctk.CTkCheckBox, ctk.CTkRadioButton, ctk.CTkSwitch)):
        grund = effektiver_hintergrund(w.master) or p.hintergrund
        text = lesbar(p.text_wunsch, grund)
        gemeinsam = {"text_color": text, "text_color_disabled": gedaempft(text, grund, 3.0)}
        if isinstance(w, ctk.CTkSwitch):
            w.configure(fg_color=p.kontur, progress_color=p.sidebar, button_color=p.knopf, button_hover_color=p.knopf_hover,
                        **gemeinsam)
        else:
            extra = {"checkmark_color": p.text_knopf} if isinstance(w, ctk.CTkCheckBox) else {}
            w.configure(fg_color=p.knopf, hover_color=p.knopf_hover, border_color=p.kontur, **extra, **gemeinsam)
    elif isinstance(w, ctk.CTkProgressBar):
        grund = effektiver_hintergrund(w.master)
        fortschritt = p.knopf_kontur if grund and grund.lower() == p.sidebar.lower() else p.sidebar
        w.configure(fg_color=p.kontur, progress_color=fortschritt, border_color=p.kontur)
    elif isinstance(w, ctk.CTkSlider):
        w.configure(fg_color=p.kontur, progress_color=p.sidebar, button_color=p.knopf, button_hover_color=p.knopf_hover)
    elif isinstance(w, ctk.CTkScrollbar):
        w.configure(button_color=p.kontur, button_hover_color=p.knopf_hover)
    elif isinstance(w, ctk.CTkLabel):
        farbe = _aktuell(w.cget("fg_color"))
        if farbe != "transparent":
            farbe = flaeche(w, farbe)
            w.configure(fg_color=farbe)
            grund = farbe
        else:
            grund = effektiver_hintergrund(w.master) or p.hintergrund
        bisher = _aktuell(w.cget("text_color"))
        signal = isinstance(bisher, str) and _ist_signal(bisher)
        text = signal_lesbar(_signal_grundton(bisher), grund) if signal else lesbar(p.text_wunsch, grund)
        w.configure(text_color=text, text_color_disabled=gedaempft(text, grund, 3.0))
    elif isinstance(w, tk.Listbox):
        w.configure(background=p.feld, foreground=p.text_feld, selectbackground=p.knopf, selectforeground=p.text_knopf,
                    highlightbackground=p.kontur, highlightcolor=p.kontur, highlightthickness=1, relief="flat", borderwidth=0)
    elif isinstance(w, (tk.Canvas, tk.Frame, tk.Label, tk.Text)) and type(w).__name__ != "CTkCanvas" \
            and not isinstance(getattr(w, "master", None), _CTK_MIT_INNEREM):
        for option in ("background", "foreground"):     # reine Tk-Widgets: alte Palettenfarbe → gleiche Rolle neu
            try:
                wert = str(w.cget(option)).lower()
            except tk.TclError:
                continue
            if wert in tk_zuordnung:
                w.configure(**{option: tk_zuordnung[wert]})


def _ecken_angleichen(wurzel) -> None:
    """Abgerundete Ecken zeigen die Farbe darunter (``bg_color``). Sie entsteht beim Aufbau und blieb bei einem
    Wechsel oft alt (z. B. innere Knöpfe eines Umschalters) – hier für ALLE Widgets neu bestimmt."""
    for w in _alle(wurzel):
        if isinstance(w, (ctk.CTk, ctk.CTkToplevel)) or not isinstance(w, (ctk.CTkBaseClass, ctk.CTkScrollableFrame)):
            continue                         # auch Ausnahmen (Farbvorschau): ihre Ecken zeigen den Grund darunter
        if isinstance(w, ctk.CTkScrollableFrame) and getattr(w, "_parent_frame", None) is not None:
            grund = effektiver_hintergrund(w._parent_frame.master)
            if grund is not None:
                with contextlib.suppress(*_FEHLERARTEN):
                    w._parent_frame.configure(bg_color=grund)
                    w.configure(fg_color=w._parent_frame.cget("fg_color"))   # innere Fläche neu (auch „transparent“)
            continue
        grund = effektiver_hintergrund(w.master)
        if grund is None:
            continue
        try:
            if str(_aktuell(w.cget("bg_color"))).lower() != grund.lower():
                w.configure(bg_color=grund)
        except _FEHLERARTEN:
            pass


_FLAECHEN_OPTIONEN = ("fg_color", "hover_color", "border_color", "button_color", "button_hover_color", "progress_color",
                      "selected_color", "selected_hover_color", "unselected_color", "unselected_hover_color",
                      "dropdown_fg_color", "dropdown_hover_color", "scrollbar_button_color",
                      "scrollbar_button_hover_color", "label_fg_color")


def _rollen_nachziehen(wurzel, zuordnung: dict[str, str], ausnahmen: set) -> None:
    """Alles, was nach den Regeln noch eine Farbe des alten Schemas trägt (Rahmen, Ansichten mit eigener Färbung),
    bekommt die Farbe derselben Rolle im neuen Schema."""
    if not zuordnung:
        return
    for w in _alle(wurzel):
        if w in ausnahmen or not isinstance(w, (ctk.CTkBaseClass, ctk.CTkScrollableFrame)):
            continue
        for option in _FLAECHEN_OPTIONEN:
            try:
                wert = _aktuell(w.cget(option))
            except _FEHLERARTEN:
                continue
            if isinstance(wert, str) and wert.lower() in zuordnung:
                try:
                    w.configure(**{option: zuordnung[wert.lower()]})
                except _FEHLERARTEN:
                    pass


def _texte_pruefen(wurzel, ausnahmen: set, p: Palette, alte_texte: set[str]) -> None:
    """Letzte Sicherung, auch in Ansichten mit eigener Färbung: Text unter 4,5:1 wird lesbar gemacht; die Farbe für
    deaktivierte Schrift passt immer zur aktuellen Schrift und Fläche."""
    for w in _alle(wurzel):
        if w in ausnahmen or not isinstance(w, (ctk.CTkLabel, ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkRadioButton,
                                                ctk.CTkSwitch)):
            continue
        try:
            eigen = _aktuell(w.cget("fg_color")) if isinstance(w, (ctk.CTkButton, ctk.CTkLabel)) else "transparent"
            grund = eigen if isinstance(eigen, str) and eigen != "transparent" else effektiver_hintergrund(w.master)
            text = _aktuell(w.cget("text_color"))
            if not grund or not isinstance(text, str) or not _rgb(text):
                continue
            gefahr = isinstance(eigen, str) and eigen.lower() in _GEFAHR_FARBEN
            if not gefahr and text.lower() in alte_texte:   # Schrift des alten Schemas (eigene Ansichten) → neue Wunschfarbe
                text = lesbar(p.text_wunsch, grund)
                w.configure(text_color=text)
            if kontrast(text, grund) < 4.5:
                text = signal_lesbar(_signal_grundton(text), grund) if _ist_signal(text) else lesbar(text, grund)
                w.configure(text_color=text)
            w.configure(text_color_disabled=gedaempft(text, grund, 3.0))
        except _FEHLERARTEN:
            pass


def anwenden(wurzel, p: Palette | None = None, *, alt: Palette | None = None, sidebar_wurzeln=(),
             sonderfaelle: dict | None = None, ausnahmen=()) -> None:
    """Färbt einen Widget-Baum vollständig nach ``p`` (Standard: aktuelle Palette).

    ``alt``: die vorherige Farbwelt – Flächen in deren Seitenleisten- bzw. Kartenfarbe bekommen die neue derselben
    Rolle, reine Tk-Widgets ebenso. ``sidebar_wurzeln``: alles darin ist Seitenleiste. ``sonderfaelle``: Klasse →
    Funktion(widget, p) für Ansichten mit eigener Färbung (deren Inneres wird nicht nach den Regeln gefärbt, aber
    Ecken und Lesbarkeit werden geprüft). ``ausnahmen``: Widgets, die bewusst eigene Farben zeigen (Farbvorschau)."""
    p = p or palette
    if not p.gesetzt:
        return
    alt = alt or p
    sidebar_alt = {f.lower() for f in (alt.roh_sidebar, alt.sidebar) if f}
    karte_alt = {f.lower() for f in (alt.roh_hintergrund, alt.karte) if f}
    aktuelle = p.farben()
    tk_zuordnung = {}
    for rolle in ("hintergrund", "sidebar", "karte", "feld", "kontur", "knopf", "knopf_hover", "knopf_kontur", "text"):
        wert_alt, wert_neu = getattr(alt, rolle), getattr(p, rolle)
        if wert_alt and wert_alt.lower() not in tk_zuordnung:
            tk_zuordnung[wert_alt.lower()] = wert_neu
    tk_zuordnung.update({f: p.sidebar for f in sidebar_alt})
    sidebars, ausnahmen, sonderfaelle = set(sidebar_wurzeln), set(ausnahmen), dict(sonderfaelle or {})

    def in_sidebar(w) -> bool:
        while w is not None:
            if w in sidebars:
                return True
            w = getattr(w, "master", None)
        return False

    def flaeche(w, farbe: str) -> str:
        f = str(farbe).lower()
        if f in sidebar_alt or in_sidebar(w):
            return p.sidebar
        if f in karte_alt:
            return p.karte
        return farbe if f in aktuelle else p.hintergrund

    def faerben(w, eigene_faerbung: bool) -> None:
        if w in ausnahmen:
            return
        for klasse, funktion in sonderfaelle.items():
            if isinstance(w, klasse):
                try:
                    funktion(w, p)
                except _FEHLERARTEN:
                    pass
                eigene_faerbung = True
                break
        else:
            if not eigene_faerbung:
                try:
                    _regeln(w, p, flaeche, tk_zuordnung)
                except _FEHLERARTEN:
                    pass                     # ein einzelnes Widget darf das Einfärben der übrigen nicht verhindern
        if isinstance(w, ctk.CTkSegmentedButton):
            return                           # die inneren Knöpfe gehören dem Schalter selbst
        try:
            kinder = w.winfo_children()
        except tk.TclError:
            return
        for kind in kinder:
            faerben(kind, eigene_faerbung)

    faerben(wurzel, False)
    if alt is not p:
        zuordnung = {}
        for rolle_alt, rolle_neu in ((alt.knopf_hover, p.knopf_hover), (alt.knopf, p.knopf), (alt.knopf_kontur, p.knopf_kontur),
                                     (alt.kontur, p.kontur), (alt.feld, p.feld), (alt.karte, p.karte),
                                     (alt.sidebar, p.sidebar), (alt.roh_sidebar, p.sidebar), (alt.hintergrund, p.hintergrund),
                                     (hover(alt.karte), hover(p.karte)), (hover(alt.feld), hover(p.feld)),
                                     (hover(alt.hintergrund), hover(p.hintergrund)), (hover(alt.sidebar), hover(p.sidebar))):
            if rolle_alt and rolle_alt.lower() not in zuordnung and rolle_alt.lower() != rolle_neu.lower():
                zuordnung[rolle_alt.lower()] = rolle_neu
        _rollen_nachziehen(wurzel, zuordnung, ausnahmen)
    _ecken_angleichen(wurzel)
    alte_texte = set() if alt is p else {f.lower() for f in (alt.text, alt.text_wunsch, alt.text_hintergrund, alt.text_knopf,
                                                              alt.text_feld) if f} - {f.lower() for f in (p.text,
                                                              p.text_wunsch, p.text_hintergrund, p.text_knopf, p.text_feld)}
    _texte_pruefen(wurzel, ausnahmen, p, alte_texte)


def standards_setzen(p: Palette) -> None:
    """Standardfarben von CustomTkinter auf die Farbwelt setzen: Jedes später erzeugte Widget – auch in Fenstern,
    die nicht nachgefärbt werden – entsteht in den richtigen Farben statt im grünen Grundthema."""
    if not p.gesetzt:
        return
    gedimmt = gedaempft(p.text_knopf, p.knopf, 3.0)
    werte = {
        "CTk": {"fg_color": p.hintergrund}, "CTkToplevel": {"fg_color": p.hintergrund},
        "CTkFrame": {"fg_color": p.hintergrund, "top_fg_color": p.karte, "border_color": p.kontur},
        "CTkButton": {"fg_color": p.knopf, "hover_color": p.knopf_hover, "border_color": p.knopf_kontur,
                      "text_color": p.text_knopf, "text_color_disabled": gedimmt},
        "CTkLabel": {"text_color": p.text_hintergrund},
        "CTkEntry": {"fg_color": p.feld, "border_color": p.kontur, "text_color": p.text_feld,
                     "placeholder_text_color": gedaempft(p.text_feld, p.feld, 3.0)},
        "CTkCheckBox": {"fg_color": p.knopf, "border_color": p.kontur, "hover_color": p.knopf_hover,
                        "checkmark_color": p.text_knopf, "text_color": p.text_hintergrund,
                        "text_color_disabled": gedaempft(p.text_hintergrund, p.hintergrund, 3.0)},
        "CTkSwitch": {"fg_color": p.kontur, "progress_color": p.sidebar, "button_color": p.knopf,
                      "button_hover_color": p.knopf_hover, "text_color": p.text_hintergrund,
                      "text_color_disabled": gedaempft(p.text_hintergrund, p.hintergrund, 3.0)},
        "CTkRadioButton": {"fg_color": p.knopf, "border_color": p.kontur, "hover_color": p.knopf_hover,
                           "text_color": p.text_hintergrund,
                           "text_color_disabled": gedaempft(p.text_hintergrund, p.hintergrund, 3.0)},
        "CTkProgressBar": {"fg_color": p.kontur, "progress_color": p.sidebar, "border_color": p.kontur},
        "CTkSlider": {"fg_color": p.kontur, "progress_color": p.sidebar, "button_color": p.knopf,
                      "button_hover_color": p.knopf_hover},
        "CTkOptionMenu": {"fg_color": p.knopf, "button_color": p.knopf, "button_hover_color": p.knopf_hover,
                          "text_color": p.text_knopf, "text_color_disabled": gedimmt},
        "CTkComboBox": {"fg_color": p.feld, "border_color": p.kontur, "button_color": p.knopf,
                        "button_hover_color": p.knopf_hover, "text_color": p.text_feld,
                        "text_color_disabled": gedaempft(p.text_feld, p.feld, 3.0)},
        "CTkScrollbar": {"button_color": p.kontur, "button_hover_color": p.knopf_hover},
        "CTkSegmentedButton": {"fg_color": p.karte, "selected_color": p.knopf, "selected_hover_color": p.knopf_hover,
                               "unselected_color": p.karte, "unselected_hover_color": hover(p.karte),
                               "text_color": p.text_knopf, "text_color_disabled": gedimmt},
        "CTkTextbox": {"fg_color": p.feld, "border_color": p.kontur, "text_color": p.text_feld,
                       "scrollbar_button_color": p.kontur, "scrollbar_button_hover_color": p.knopf_hover},
        "CTkScrollableFrame": {"label_fg_color": p.sidebar},
        "DropdownMenu": {"fg_color": p.karte, "hover_color": hover(p.karte), "text_color": lesbar(p.text_wunsch, p.karte)},
    }
    thema = ctk.ThemeManager.theme
    for klasse, farben in werte.items():
        for schluessel, wert in farben.items():
            if klasse in thema and schluessel in thema[klasse]:
                thema[klasse][schluessel] = [wert, wert]


def fenster_automatisch_einfaerben() -> None:
    """Jedes neue Unterfenster (``CTkToplevel``) bekommt nach seinem Aufbau die aktuelle Farbwelt – auch die
    älteren Dialoge, die selbst nie nachfärben. Einmalig vom Hauptfenster eingerichtet."""
    if getattr(ctk.CTkToplevel, "_dlive_nachfaerben", False):
        return
    aufbau = ctk.CTkToplevel.__init__

    def __init__(self, *args, **kwargs):
        aufbau(self, *args, **kwargs)
        try:
            self.after_idle(lambda: self.winfo_exists() and nachfaerben(self))
        except tk.TclError:
            pass
    ctk.CTkToplevel.__init__ = __init__
    ctk.CTkToplevel._dlive_nachfaerben = True


def nachfaerben(wurzel) -> None:
    """Bringt einen nachträglich aufgebauten Teilbaum (Liste, Dialog) auf die aktuelle Farbwelt – dieselben Regeln
    wie beim Wechsel des Farbschemas."""
    if palette.gesetzt:
        anwenden(wurzel, palette)


def umbruch_folgt_breite(label: ctk.CTkLabel, maximal: int, bezug=None, rand: int = 2 * ABSTAND_INNEN) -> None:
    """Lässt den Zeilenumbruch eines Labels der Breite seines Rahmens folgen.

    Ein fester ``wraplength`` schnitt lange Hinweise ab, sobald das Fenster schmaler
    war als der Text. ``maximal`` bleibt die Obergrenze (gut lesbare Zeilenlänge).
    """
    rahmen = bezug if bezug is not None else label.master
    zustand = {"breite": maximal}

    def anpassen(ereignis) -> None:
        skalierung = ctk.ScalingTracker.get_widget_scaling(label) or 1.0
        breite = max(160, min(maximal, int(ereignis.width / skalierung) - rand))
        if abs(breite - zustand["breite"]) >= 12:          # nicht bei jedem Pixel neu umbrechen
            zustand["breite"] = breite
            try:
                label.configure(wraplength=breite)
            except Exception:
                pass                                       # Label existiert nicht mehr

    rahmen.bind("<Configure>", anpassen, add="+")


class Karte(ctk.CTkFrame):
    """Abschnittskarte mit Titel und optionalem Untertitel; Inhalt kommt in ``self.inhalt``."""

    def __init__(self, master, titel: str, untertitel: str = "", *, farbe: str, **kwargs):
        super().__init__(master, fg_color=palette.sidebar if palette.gesetzt else farbe,
                         corner_radius=RADIUS_KARTE, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self, text=titel, text_color=palette.text, font=schrift(GROESSE_KARTENTITEL, True)).grid(
            row=0, column=0, sticky="w", padx=ABSTAND_INNEN, pady=(12, 5 if untertitel else 10))
        if untertitel:
            beschreibung = ctk.CTkLabel(self, text=untertitel, text_color=palette.text, font=schrift(GROESSE_HINWEIS),
                                        justify="left", anchor="w", wraplength=900)
            beschreibung.grid(row=1, column=0, sticky="w", padx=ABSTAND_INNEN, pady=(0, 10))
            umbruch_folgt_breite(beschreibung, 1100, bezug=self)
        self.inhalt = ctk.CTkFrame(self, fg_color="transparent")
        self.inhalt.grid(row=2, column=0, sticky="ew", padx=ABSTAND_INNEN, pady=(0, ABSTAND_INNEN))
        self.inhalt.grid_columnconfigure(0, weight=1)


def seitentitel(master, text: str) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=text, text_color=palette.text if palette.gesetzt else "black",
                        font=schrift(GROESSE_SEITENTITEL, True))


def _mit_umbruch(label: ctk.CTkLabel, kwargs: dict) -> ctk.CTkLabel:
    """Labels mit ``wraplength`` brechen höchstens dort um – und früher, wenn der Rahmen schmaler ist."""
    if kwargs.get("wraplength"):
        umbruch_folgt_breite(label, int(kwargs["wraplength"]), rand=ABSTAND_INNEN)
    return label


def hinweis(master, text: str, **kwargs) -> ctk.CTkLabel:
    return _mit_umbruch(ctk.CTkLabel(master, text=text, text_color=palette.text, font=schrift(GROESSE_HINWEIS),
                                     justify="left", anchor="w", **kwargs), kwargs)


def text(master, inhalt: str, fett: bool = False, **kwargs) -> ctk.CTkLabel:
    return _mit_umbruch(ctk.CTkLabel(master, text=inhalt, text_color=palette.text, font=schrift(GROESSE_TEXT, fett),
                                     anchor="w", **kwargs), kwargs)


def knopf(master, beschriftung: str, befehl: Callable[[], None], *, breite: int = 120, **kwargs) -> ctk.CTkButton:
    if palette.gesetzt and "fg_color" not in kwargs:
        kwargs = {"fg_color": palette.knopf, "hover_color": palette.knopf_hover, "border_width": 1,
                  "border_color": palette.knopf_kontur, "text_color": palette.text, **kwargs}
    return ctk.CTkButton(master, text=beschriftung, command=befehl, width=breite, font=schrift(GROESSE_TEXT), **kwargs)


def gefahr_knopf(master, beschriftung: str, befehl: Callable[[], None], *, breite: int = 120) -> ctk.CTkButton:
    return ctk.CTkButton(master, text=beschriftung, command=befehl, width=breite, font=schrift(GROESSE_TEXT),
                         fg_color=FARBE_FEHLER, hover_color=FARBE_FEHLER_HOVER, text_color="white")


class StatusZeile(ctk.CTkLabel):
    """Einheitliche Rückmeldung: neutral, lädt, ok, Warnung, Fehler."""

    _SYMBOL = {"ok": "✓ ", "fehler": "✗ ", "warnung": "⚠ ", "laedt": "… ", "neutral": ""}

    def __init__(self, master, **kwargs):
        super().__init__(master, text="", text_color=palette.text, font=schrift(GROESSE_HINWEIS),
                         anchor="w", justify="left", wraplength=700, **kwargs)

    def zeige(self, nachricht: str, art: str = "neutral") -> None:
        self.configure(text=f"{self._SYMBOL.get(art, '')}{nachricht}")


class Tabelle(ctk.CTkFrame):
    """Schlichte Texttabelle (Kopfzeile fett). ``setze`` ersetzt den Inhalt vollständig."""

    def __init__(self, master, spalten: list[str], **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self._spalten = spalten
        self._zellen: list[ctk.CTkLabel] = []
        for index, titel in enumerate(spalten):
            self.grid_columnconfigure(index, weight=1)
            text(self, titel, fett=True).grid(row=0, column=index, sticky="w", padx=(0, 12), pady=(0, 4))

    def setze(self, zeilen: list[list[str]], leer_text: str = "Noch keine Einträge.") -> None:
        for zelle in self._zellen:
            zelle.destroy()
        self._zellen = []
        if not zeilen:
            zelle = hinweis(self, leer_text)
            zelle.grid(row=1, column=0, columnspan=len(self._spalten), sticky="w")
            self._zellen.append(zelle)
            return
        for zeilen_index, zeile in enumerate(zeilen, start=1):
            for spalten_index, wert in enumerate(zeile):
                zelle = text(self, str(wert))
                zelle.grid(row=zeilen_index, column=spalten_index, sticky="w", padx=(0, 12), pady=1)
                self._zellen.append(zelle)


# --------------------------------------------------------------------------- Fenster (Abnahmetest 13.12.2026)
def ueber_fenster(fenster, eltern, breite: int, hoehe: int) -> None:
    """Größe und Lage eines Zusatzfensters: mittig über seinem Hauptfenster (Abnahmetest B6). Ohne Lage stellt Windows
    neue Fenster oft in die linke obere Bildschirmecke – auf breiten Bildschirmen weit weg von DLife. CustomTkinter
    skaliert nur Breite und Höhe, nicht die Lage; deshalb wird mit der echten Pixelgröße gerechnet."""
    try:
        skalierung = ctk.ScalingTracker.get_window_scaling(fenster)
        eltern = eltern.winfo_toplevel()
        eltern.update_idletasks()
        x = eltern.winfo_rootx() + max(0, (eltern.winfo_width() - int(breite * skalierung)) // 2)
        y = eltern.winfo_rooty() + max(0, (eltern.winfo_height() - int(hoehe * skalierung)) // 3)
        fenster.geometry(f"{breite}x{hoehe}+{x}+{y}")
    except Exception:  # noqa: BLE001 – die Lage ist Komfort, das Fenster muss trotzdem erscheinen
        fenster.geometry(f"{breite}x{hoehe}")


def nach_vorne(fenster, verzoegerung: int = 200) -> None:
    """Holt ein Fenster sichtbar nach vorne (Abnahmetest B6), ohne es dauerhaft „immer oben“ zu halten."""
    def holen() -> None:
        try:
            fenster.attributes("-topmost", True)
            fenster.lift()
            fenster.focus_force()
            fenster.after(400, lambda: _still(lambda: fenster.attributes("-topmost", False)))
        except tk.TclError:
            pass
    _still(lambda: fenster.after(verzoegerung, holen))


def _still(aktion: Callable[[], object]) -> None:
    with contextlib.suppress(tk.TclError):
        aktion()


def programmsymbol_setzen(pfad) -> None:
    """Alle Zusatzfenster (CTkToplevel) zeigen das DLife-Symbol statt des CustomTkinter-Standards (Abnahmetest B11).
    CustomTkinter setzt sein eigenes Symbol 200 ms nach dem Öffnen – DLife setzt seines danach."""
    from pathlib import Path
    symbol = str(pfad)
    if not Path(symbol).is_file() or getattr(ctk.CTkToplevel, "_dlife_symbol", None) == symbol:
        return
    original = getattr(ctk.CTkToplevel, "_dlife_original_init", ctk.CTkToplevel.__init__)

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        _still(lambda: self.after(260, lambda: _still(lambda: self.iconbitmap(symbol))))

    ctk.CTkToplevel._dlife_original_init = original
    ctk.CTkToplevel.__init__ = init
    ctk.CTkToplevel._dlife_symbol = symbol
