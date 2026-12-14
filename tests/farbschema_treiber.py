"""Treiber für tests/test_farbschema.py – eigener Prozess, Wegwerf-Datenordner (E37 F1, 12.12.2026).

Baut die komplette Oberfläche auf, öffnet alle Seiten der Seitenleiste, schaltet mehrere Farbschemata durch
(Akzentfarben und Hell/Dunkel) und öffnet nach jedem Wechsel neue Unterfenster. Danach wird JEDES Widget geprüft –
auch verborgene Seiten und offene Fenster – mit allen Farbzuständen: Fläche, Hover, Rahmen, Text, deaktivierter
Text, Knopf-/Aufklapp-/Auswahl-/Fortschritts-/Häkchen- und Bildlaufleisten-Farben, Eckenhintergrund.

Gemeldet wird:
* „veraltet“ – eine Farbe, die nur zum vorherigen Schema gehörte;
* „grün“ – eine grünliche Farbe, obwohl das Schema nicht grün ist (z. B. Standardfarben von CustomTkinter);
* „kontrast“ – Text mit einem Kontrast unter 4,5:1 zu seinem tatsächlichen Hintergrund.

Ausnahmen: die Vorschau-Knöpfe der Farbauswahl (zeigen bewusst jede Farbe) und Zeichenflächen-Inhalte (Diagramme).
Ausgabe: eine JSON-Zeile „FARBSCHEMA {…}“.
"""
from __future__ import annotations

import colorsys
import json
import os
import sys
import tkinter as tk
import tkinter.messagebox as mb
import traceback
from collections import Counter
from pathlib import Path

import customtkinter as ctk

PROJEKT = Path(__file__).resolve().parents[1]
HAUPTSKRIPT = PROJEKT / "DLive bis zum Ende.py"
sys.path.insert(0, str(PROJEKT))
os.chdir(PROJEKT)

mb.askyesno = lambda *a, **k: False
mb.showinfo = mb.showwarning = mb.showerror = lambda *a, **k: None
ctk.CTk.mainloop = lambda self, *a, **k: None

g: dict = {"__name__": "__main__", "__file__": str(HAUPTSKRIPT)}
OPTIONEN = ("fg_color", "hover_color", "border_color", "text_color", "text_color_disabled", "button_color",
            "button_hover_color", "progress_color", "selected_color", "selected_hover_color", "unselected_color",
            "unselected_hover_color", "dropdown_fg_color", "dropdown_hover_color", "dropdown_text_color",
            "scrollbar_button_color", "scrollbar_button_hover_color", "checkmark_color", "label_fg_color",
            "placeholder_text_color", "bg_color")
NEUTRALE_SCHRIFT = {"white", "black", "#ffffff", "#000000", "#111111", "#fff", "#000"}
TK_OPTIONEN = ("background", "foreground", "selectbackground", "selectforeground", "highlightcolor",
               "highlightbackground", "insertbackground", "activebackground", "activeforeground")


def pump(mal: int = 4) -> None:
    for _ in range(mal):
        g["window"].update()


def rgb(farbe: str) -> tuple[float, float, float] | None:
    if not isinstance(farbe, str) or not farbe or farbe == "transparent":
        return None
    try:
        r, gruen, b = g["window"].winfo_rgb(farbe)
    except tk.TclError:
        return None
    return r / 65535, gruen / 65535, b / 65535


def gruenlich(farbe: str) -> bool:
    werte = rgb(farbe)
    if werte is None:
        return False
    farbton, saettigung, hell = colorsys.rgb_to_hsv(*werte)
    return 75 / 360 <= farbton <= 165 / 360 and saettigung > 0.25 and hell > 0.15


def luminanz(werte: tuple[float, float, float]) -> float:
    kanal = [w / 12.92 if w <= 0.04045 else ((w + 0.055) / 1.055) ** 2.4 for w in werte]
    return 0.2126 * kanal[0] + 0.7152 * kanal[1] + 0.0722 * kanal[2]


def kontrast(a: str, b: str) -> float | None:
    ra, rb = rgb(a), rgb(b)
    if ra is None or rb is None:
        return None
    hell, dunkel = sorted((luminanz(ra), luminanz(rb)), reverse=True)
    return (hell + 0.05) / (dunkel + 0.05)


def aktuell(farbe):
    """CustomTkinter-Farben sind oft (hell, dunkel) – maßgeblich ist die zum Erscheinungsbild passende."""
    if isinstance(farbe, (tuple, list)):
        return farbe[1] if ctk.get_appearance_mode() == "Dark" and len(farbe) > 1 else farbe[0]
    return farbe


def farben(widget) -> dict[str, str]:
    ergebnis = {}
    if isinstance(widget, (ctk.CTkBaseClass, ctk.CTkScrollableFrame)) or hasattr(widget, "_fg_color"):
        for option in OPTIONEN:
            try:
                wert = aktuell(widget.cget(option))
            except (ValueError, tk.TclError, AttributeError, KeyError, TypeError):
                continue
            if isinstance(wert, str) and wert and wert != "transparent":
                ergebnis[option] = wert
    elif isinstance(widget, (tk.Listbox, tk.Text, tk.Canvas, tk.Label, tk.Frame, tk.Entry)):
        for option in TK_OPTIONEN:
            try:
                wert = widget.cget(option)
            except (tk.TclError, ValueError):
                continue
            if isinstance(wert, str) and wert:
                ergebnis[option] = wert
    return ergebnis


def alle_widgets(wurzel):
    stapel = [wurzel]
    while stapel:
        w = stapel.pop()
        yield w
        try:
            stapel.extend(w.winfo_children())
        except tk.TclError:
            pass


def hintergrund_von(widget) -> str | None:
    w = widget
    while w is not None:
        try:
            wert = aktuell(w.cget("fg_color")) if hasattr(w, "_fg_color") else w.cget("background")
        except (ValueError, tk.TclError, AttributeError):
            wert = None
        if isinstance(wert, str) and wert and wert != "transparent":
            return wert
        w = getattr(w, "master", None)
    return None


def beschreibung(widget) -> dict:
    kette, w = [], getattr(widget, "master", None)
    while w is not None and len(kette) < 4:
        kette.append(type(w).__name__)
        w = getattr(w, "master", None)
    text = ""
    try:
        text = str(widget.cget("text"))[:40]
    except (ValueError, tk.TclError, AttributeError):
        pass
    return {"klasse": type(widget).__name__, "modul": type(widget).__module__, "text": text, "eltern": kette,
            "pfad": str(widget)}


def ausnahmen() -> set:
    menge = set(g.get("_akzentfarbe_buttons", {}).values())
    kalender = g.get("kalender_dashboard")
    menge.update(getattr(kalender, "filter_checkboxes", {}).values())     # zeigen bewusst die Kategorienfarben
    for name in ("bg_color_button", "sb_color_button", "txt_color_button"):
        if name in g:
            menge.add(g[name])
    return menge


def palette_farben() -> set[str]:
    from ui import theme
    p = theme.palette
    return {str(v).lower() for v in (p.text, p.hintergrund, p.sidebar, p.karte, p.feld, p.kontur, p.knopf,
                                     p.knopf_hover, p.knopf_kontur) if v}


def pruefen(name: str, alt: set[str], gruen_verboten: bool, wurzel=None) -> dict:
    neu = palette_farben()
    veraltet_menge = {f for f in alt if f not in neu}
    ausgenommen = ausnahmen()
    funde = {"veraltet": [], "gruen": [], "kontrast": []}
    for widget in alle_widgets(wurzel if wurzel is not None else g["window"]):
        if widget in ausgenommen or any(widget is a or str(widget).startswith(str(a) + ".") for a in ausgenommen):
            continue
        knopf = widget if isinstance(widget, ctk.CTkButton) else getattr(widget, "master", None)
        gefahr = isinstance(knopf, ctk.CTkButton) and str(aktuell(knopf.cget("fg_color"))).lower() in {"#c62828", "red", "#b71c1c"}
        for option, wert in farben(widget).items():
            if gefahr and option in ("text_color", "foreground"):
                continue                                             # Weiß auf Rot ist gewollt
            if option == "border_color" and isinstance(widget, ctk.CTkSegmentedButton):
                continue                                             # bei Umschaltern nicht änderbar und unsichtbar
            if option in ("text_color", "foreground") and wert.lower() in NEUTRALE_SCHRIFT:
                continue                                             # Weiß/Schwarz: Lesbarkeit prüft der Kontrasttest
            if wert.lower() in veraltet_menge:
                funde["veraltet"].append({**beschreibung(widget), "option": option, "farbe": wert})
            elif gruen_verboten and gruenlich(wert):
                funde["gruen"].append({**beschreibung(widget), "option": option, "farbe": wert})
        if isinstance(widget, (ctk.CTkLabel, ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkRadioButton, ctk.CTkSwitch)):
            try:
                text, text_farbe = str(widget.cget("text")), aktuell(widget.cget("text_color"))
            except (ValueError, tk.TclError):
                continue
            if not text.strip() or not widget.winfo_ismapped():
                continue
            # eigene Fläche zählt (Knöpfe; 13.12.: auch Labels mit eigenem Hintergrund wie der Video-Platzhalter)
            eigen = aktuell(widget.cget("fg_color")) if isinstance(widget, (ctk.CTkButton, ctk.CTkLabel)) else "transparent"
            grund = eigen if isinstance(eigen, str) and eigen != "transparent" else hintergrund_von(widget.master)
            wert = kontrast(text_farbe, grund) if grund else None
            if wert is not None and wert < 4.5:
                funde["kontrast"].append({**beschreibung(widget), "text_farbe": text_farbe, "hintergrund": grund,
                                          "kontrast": round(wert, 2)})
    zusammen = {art: Counter(f"{f['klasse']}.{f.get('option', 'text')} @ {f['modul']}" for f in liste).most_common(25)
                for art, liste in funde.items()}
    return {"schema": name, "anzahl": {k: len(v) for k, v in funde.items()}, "gruppen": zusammen,
            "beispiele": {k: v[:12] for k, v in funde.items()}}


def unterfenster_oeffnen() -> None:
    """Nach dem Wechsel geöffnete Fenster: Standard-Widgets ohne eigene Farben und echte Dialoge."""
    fenster = ctk.CTkToplevel(g["window"])
    fenster.withdraw()
    for klasse, args in ((ctk.CTkButton, {"text": "Knopf"}), (ctk.CTkCheckBox, {"text": "Haken"}),
                         (ctk.CTkOptionMenu, {"values": ["a", "b"]}), (ctk.CTkEntry, {}), (ctk.CTkSwitch, {"text": "S"}),
                         (ctk.CTkSegmentedButton, {"values": ["x", "y"]}), (ctk.CTkSlider, {}), (ctk.CTkProgressBar, {}),
                         (ctk.CTkRadioButton, {"text": "R"}), (ctk.CTkComboBox, {"values": ["1"]}), (ctk.CTkTextbox, {}),
                         (ctk.CTkScrollableFrame, {}), (ctk.CTkLabel, {"text": "Text"})):
        klasse(fenster, **args).pack()
    from mail.postfach import Entwurf
    from ui.passwortmanager import TresorAuswahl
    from ui.postfach import VerfassenFenster
    for neu in (VerfassenFenster(g["window"], Entwurf(an="", betreff="", text=""), lambda *_: None),
                TresorAuswahl(g["window"], g["passwort_tresor"], lambda _e: None)):
        neu.withdraw()
    g["chats_favoriten_anzeigen"]()
    pump(6)


KARTEN: list = []


def karten_anlegen() -> None:
    """Echte Karten in Lernplaner und Hobbytracker – der Wegwerf-Ordner ist leer, sonst prüfte der Scan keine Karte."""
    from Cards.HobbyCard import HobbyCard
    from Cards.LernplanCard import LernplanCard
    for spalte, (klasse, rahmen, feld) in enumerate(((LernplanCard, "lernplankarten_frame_dasboard", "lernplanname"),
                                                     (HobbyCard, "hobbytrackerkard_frame_dasboard", "hobbyname"))):
        karte = klasse(g[rahmen], **{feld: f"Scan-Karte {spalte}"})
        karte.grid(row=0, column=spalte, padx=8, pady=8)
        KARTEN.append(karte)
    pump()


def karten_nach_wechsel(schritt: int) -> None:
    """Nach einem Wechsel: neue Karte anlegen (muss im aktuellen Schema entstehen) und eine vorhandene neu aufbauen."""
    from Cards.LernplanCard import LernplanCard
    neu = LernplanCard(g["lernplankarten_frame_dasboard"], lernplanname=f"Nach Wechsel {schritt}", fortschritt_prozent=50)
    neu.grid(row=1, column=schritt, padx=8, pady=8)
    KARTEN.append(neu)
    KARTEN[0].refresh()
    pump()


LERNPLAN: dict = {}


def lernplaner_vorbereiten() -> None:
    """13.12.: Ein Plan mit Modul, Schritten und zwei Offline-Videos (Mini-Dateien im Wegwerf-Ordner) – im Detailbereich
    geöffnet. Vorher öffnete der Scan nie einen Plan: Videozeilen und Schrittzeilen wurden gar nicht geprüft."""
    import Dashboards.LernplanDashboard as ld
    from Cards.LernplanCard import LernplanCard
    from Lernvideo_Modul import video_store
    ld._thumbnail_asynchron_laden = lambda *_a, **_k: None                 # keine Vorschaubilder aus dem Netz
    plan = LernplanCard(g["lernplankarten_frame_dasboard"], lernplanname="Scan-Lernplan")
    plan.module = [{"id": "m1", "titel": "Grundlagen", "ziele": ["anfangen"], "zeitraum": "Woche 1"}]
    plan.schritte = [{"text": "Lesen", "modul": "m1", "erledigt": False, "art": "thema"},
                     {"text": "Üben", "modul": "m1", "erledigt": True, "art": "praxis"}]
    daten = video_store.lade_videodaten(plan.id)
    for name, inhalt in (("scan_a.mp4", b"a" * 64), ("scan_b.mp4", b"b" * 64)):
        quelle = Path(g["Data_Pfad"]) / name
        quelle.write_bytes(inhalt)
        video_store.lokale_datei_hinzufuegen(daten, quelle)
    daten.videos[1].completed = True
    video_store.speichere_videodaten(daten)
    LERNPLAN["plan"] = plan
    g["lernplan_oeffnen"](plan)
    g["lernplan_dashboard_frame"]._bereich_anzeigen("videos")
    pump()


def lernplaner_neu_laden(gruen_verboten: bool, alt: set[str]) -> tuple[int, list]:
    """Nach einem Wechsel: Plan neu laden OHNE Nachfärben – geprüft wird, was beim Erzeugen entsteht (kein Aufblitzen
    alter Farben). Ergebnis: (geprüfte Zeilen, Fehler)."""
    from ui import theme
    ansicht = g["lernplan_dashboard_frame"]
    echt, theme.nachfaerben = theme.nachfaerben, lambda *_a, **_k: None
    try:
        ansicht.laden(LERNPLAN["plan"])
        ansicht._bereich_anzeigen("schritte")
    finally:
        theme.nachfaerben = echt
    pump()
    veraltet = alt - palette_farben()
    fehler, zeilen = [], 0
    for widget in alle_widgets(ansicht):
        if widget.master in (ansicht.schritte_liste_frame, ansicht.videos_liste_frame) and isinstance(widget, ctk.CTkFrame):
            zeilen += 1
        for option, wert in farben(widget).items():
            if option in ("text_color", "foreground") and wert.lower() in NEUTRALE_SCHRIFT:
                continue
            if wert.lower() in veraltet or (gruen_verboten and gruenlich(wert)):
                fehler.append({**beschreibung(widget), "option": option, "farbe": wert})
    return zeilen, fehler


FITNESS_ANSICHTEN = ("start", "plaene", "uebungen", "fortschritt", "verlauf", "ziele")


def fitness_vorbereiten() -> None:
    """E41: Fitness mit echten Inhalten (Wegwerf-Ordner): abgeschlossene Trainings, Rekorde, Erfolge, ein Plan und
    ein Ziel – sonst zeigten die Ansichten nur Leer-Zustände und der Scan prüfte keine Trainingskarte."""
    import random

    from Dashboards.FitnessDashboard.mock_data import testdaten_erzeugen
    from Dashboards.FitnessDashboard.models import (
        Fitnessziel,
        Trainingsplan,
        TrainingsplanUebung,
        neue_id,
    )
    random.seed(41)
    fit = g["fitness_frame"]
    testdaten_erzeugen(fit.store, 9)
    fit.store.plan_speichern(Trainingsplan(id=neue_id(), name="Scan-Plan", uebungen=[
        TrainingsplanUebung(id=neue_id(), uebung_id="brust_bankdruecken", uebung_name="Bankdrücken")]))
    fit.store.ziel_speichern(Fitnessziel(id=neue_id(), titel="Scan-Ziel", typ="trainingsfrequenz", zielwert=3, zeitraum_tage=7))
    g["_fitness_starten"]()
    pump()


def fitness_neu_laden(name: str, gruen_verboten: bool, alt: set[str]) -> tuple[int, list]:
    """Nach einem Wechsel: jede Fitness-Ansicht neu aufbauen OHNE Nachfärben – geprüft wird, was beim Erzeugen
    entsteht (Karten, Diagramme, Balken, Knöpfe), samt Kontrast. Ergebnis: (geprüfte Widgets, Fehler)."""
    from ui import theme
    fit = g["fitness_frame"]
    echt, theme.nachfaerben = theme.nachfaerben, lambda *_a, **_k: None
    fehler, geprueft = [], 0
    try:
        g["app"].show_frame(fit)
        for ansicht in FITNESS_ANSICHTEN:
            fit.zeige(ansicht)
            pump()
            geprueft += sum(1 for _ in alle_widgets(fit))
            ergebnis = pruefen(f"{name}/fitness/{ansicht}", alt, gruen_verboten, wurzel=fit)
            for art, liste in ergebnis["beispiele"].items():
                fehler.extend({**f, "art": art, "ansicht": ansicht} for f in liste)
            for art, anzahl in ergebnis["anzahl"].items():
                if anzahl > len(ergebnis["beispiele"][art]):
                    fehler.append({"art": art, "ansicht": ansicht, "weitere": anzahl - len(ergebnis["beispiele"][art])})
    finally:
        theme.nachfaerben = echt
    return geprueft, fehler


def karten_hover(gruen_verboten: bool) -> tuple[int, list]:
    """Jede Karte in Ruhe, beim Überfahren und danach: Fläche = Seitenleisten-Rolle des Schemas, Hover daraus berechnet
    (früher fest Grün, und nach dem Verlassen blieb das Ursprungsgrün)."""
    from Cards.WidgetCard import WidgetCard
    from ui import theme
    erwartet, hover_erwartet = theme.palette.sidebar.lower(), theme.hover(theme.palette.sidebar).lower()
    fehler, anzahl = [], 0
    for widget in alle_widgets(g["window"]):
        if not isinstance(widget, WidgetCard):
            continue
        anzahl += 1
        ruhe = str(aktuell(widget.cget("fg_color"))).lower()
        widget._on_hover_enter()                                     # derselbe Aufruf wie die <Enter>-Bindung
        darueber = str(aktuell(widget.cget("fg_color"))).lower()
        widget._on_hover_leave()
        danach = str(aktuell(widget.cget("fg_color"))).lower()
        if (ruhe, darueber, danach) != (erwartet, hover_erwartet, erwartet) or (gruen_verboten and gruenlich(darueber)):
            fehler.append({"karte": type(widget).__name__, "ruhe": ruhe, "hover": darueber, "danach": danach,
                           "erwartet": erwartet})
    return anzahl, fehler


try:
    exec(compile(HAUPTSKRIPT.read_text(encoding="utf-8"), str(HAUPTSKRIPT), "exec"), g)  # noqa: S102 – eigenes Hauptskript
    pump()
    for seite, befehl in list(g["_seiten_befehle"].items()):
        befehl()
        pump()
    for befehl in ("_einrichtung_oeffnen", "_hilfe_oeffnen"):           # E41: im Einstellungsmenü statt Seitenleiste
        g[befehl]()
        pump()
    karten_anlegen()
    lernplaner_vorbereiten()
    fitness_vorbereiten()
    ergebnisse, alt = [], palette_farben()
    for schritt, (erscheinung, akzent) in enumerate((("Dunkel", "Blau"), ("Hell", "Lila"), ("Dunkel", "Orange"),
                                                     ("Dunkel", "Grün"))):
        if erscheinung != g["AKTUELLE_ERSCHEINUNG"]:
            g["erscheinung_setzen"](erscheinung)
        g["akzentfarbe_setzen"](akzent)
        pump()
        unterfenster_oeffnen()
        karten_nach_wechsel(schritt)
        ergebnis = pruefen(f"{erscheinung}/{akzent}", alt, gruen_verboten=akzent != "Grün")
        geprueft, karten_fehler = karten_hover(gruen_verboten=akzent != "Grün")
        ergebnis["anzahl"]["karten"], ergebnis["beispiele"]["karten"] = len(karten_fehler), karten_fehler[:12]
        ergebnis["karten_geprueft"] = geprueft
        zeilen, lernplan_fehler = lernplaner_neu_laden(akzent != "Grün", alt)
        ergebnis["anzahl"]["lernplaner"], ergebnis["beispiele"]["lernplaner"] = len(lernplan_fehler), lernplan_fehler[:12]
        ergebnis["lernplaner_zeilen"] = zeilen
        fitness_geprueft, fitness_fehler = fitness_neu_laden(f"{erscheinung}/{akzent}", akzent != "Grün", alt)
        ergebnis["anzahl"]["fitness"], ergebnis["beispiele"]["fitness"] = len(fitness_fehler), fitness_fehler[:12]
        ergebnis["fitness_geprueft"] = fitness_geprueft
        ergebnisse.append(ergebnis)
        alt = palette_farben()
    fehler = None
except Exception:  # noqa: BLE001 – jeder Fehler gehört in den Befund
    ergebnisse, fehler = [], traceback.format_exc()
print("FARBSCHEMA " + json.dumps({"ergebnisse": ergebnisse, "fehler": fehler}, ensure_ascii=False), flush=True)
try:
    g["window"].destroy()
except Exception:  # noqa: BLE001, S110 – Fenster ist evtl. schon zu
    pass
os._exit(0)
