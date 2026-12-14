"""E41 – Fitness folgt dem Farbschema: keine festen Grüntöne, neue Karten sofort in den Schemafarben, Diagramme und
Balken aus der Farbwelt, lesbare Schrift. Ergänzt den großen Farbschema-Test (tests/test_farbschema.py)."""
from __future__ import annotations

import colorsys
import copy
import random
import re
from pathlib import Path

import pytest

ctk = pytest.importorskip("customtkinter")

from Dashboards.FitnessDashboard import ui_kit as ui
from Dashboards.FitnessDashboard.mock_data import (
    testdaten_erzeugen as _beispieltrainings,
)
from Dashboards.FitnessDashboard.ui_dashboard_frame import FitnessDashboard
from ui import theme

pytestmark = pytest.mark.gui
ORDNER = Path(__file__).resolve().parents[1] / "Dashboards" / "FitnessDashboard"
ALTE_GRUENTOENE = {"#1f7a34", "#2f8f45", "#14501f", "#0d3814", "#1c3d1e", "#26502c", "#3a6b1f", "#dcf2e1"}
ANSICHTEN = ("start", "plaene", "uebungen", "fortschritt", "verlauf", "ziele")


def _gruenlich(fenster, farbe: str) -> bool:
    try:
        r, g, b = (wert / 65535 for wert in fenster.winfo_rgb(farbe))
    except Exception:  # noqa: BLE001 – kein Farbwert
        return False
    farbton, hell, saett = colorsys.rgb_to_hls(r, g, b)
    return 0.22 <= farbton <= 0.45 and saett > 0.25 and 0.12 < hell < 0.9


@pytest.fixture
def blau():
    alt = copy.copy(theme.palette)
    theme.palette_uebernehmen(theme.farbwelt("#568bc1", "#324a62", "#ffffff"))
    yield theme.palette
    theme.palette_uebernehmen(alt)


@pytest.fixture
def fitness(tk_fenster, tmp_path, blau):
    random.seed(41)
    ansicht = FitnessDashboard(tk_fenster, tmp_path, blau.hintergrund, blau.sidebar, width=1100, height=800)
    _beispieltrainings(ansicht.store, 8)
    ansicht.pack(fill="both", expand=True)
    tk_fenster.update()
    yield ansicht
    ansicht.destroy()


def _alle(widget):
    stapel = [widget]
    while stapel:
        w = stapel.pop()
        yield w
        stapel.extend(w.winfo_children())


def test_keine_festen_gruentoene_mehr_im_quelltext():
    """Grünwerte stehen nur noch als Ersatz (ohne Farbwelt) in ui_kit und als Altbestand-Zuordnung in set_theme."""
    erlaubt = {"ui_kit.py", "ui_dashboard_frame.py", "test_fitness_engine.py", "lokaler_funktionstest.py"}
    funde = []
    for datei in ORDNER.glob("*.py"):
        if datei.name in erlaubt:
            continue
        for nr, zeile in enumerate(datei.read_text(encoding="utf-8").splitlines(), 1):
            funde += [(datei.name, nr, w) for w in re.findall(r"#[0-9a-fA-F]{6}\b", zeile) if w.lower() in ALTE_GRUENTOENE]
    assert not funde, funde
    quelltext = (ORDNER / "ui_dashboard_frame.py").read_text(encoding="utf-8")
    assert "ui.FARBE_KARTE =" not in quelltext                 # keine Konstanten mehr überschreiben (PEP 562)


def test_alte_namen_liefern_die_aktuelle_rollenfarbe(blau):
    assert ui.FARBE_KARTE == blau.karte and ui.FARBE_KARTE_HELL == blau.feld
    assert theme.kontrast(ui.FARBE_TEXT_HELL, blau.karte) >= 4.5
    assert theme.kontrast(ui.farbe("text_sidebar"), blau.sidebar) >= 4.5
    lila = theme.farbwelt("#9456c1", "#4e3262", "#000000")
    theme.palette_uebernehmen(lila)
    assert ui.FARBE_KARTE == lila.karte and ui.FARBE_KARTE_HELL == lila.feld      # sofort die neue Farbe


def test_jede_ansicht_ohne_gruen_und_lesbar(tk_fenster, fitness):
    funde = []
    for ansicht in ANSICHTEN:
        fitness.zeige(ansicht)
        tk_fenster.update()
        for w in _alle(fitness):
            for option in ("fg_color", "hover_color", "border_color", "text_color", "progress_color", "button_color",
                           "dropdown_fg_color", "dropdown_text_color"):
                try:
                    wert = theme._aktuell(w.cget(option))
                except Exception:  # noqa: BLE001 – Option gibt es nicht
                    continue
                if isinstance(wert, str) and wert.startswith("#") and (wert.lower() in ALTE_GRUENTOENE
                                                                       or _gruenlich(tk_fenster, wert)):
                    funde.append((ansicht, type(w).__name__, option, wert))
            if isinstance(w, ctk.CTkLabel) and w.winfo_ismapped() and str(w.cget("text")).strip():
                grund = theme._aktuell(w.cget("fg_color"))
                grund = grund if grund != "transparent" else theme.effektiver_hintergrund(w.master)
                schrift = theme._aktuell(w.cget("text_color"))
                if grund and theme._rgb(schrift) and theme._rgb(grund) and theme.kontrast(schrift, grund) < 4.5:
                    funde.append((ansicht, "Kontrast", w.cget("text"), schrift, grund))
    assert not funde, funde[:15]


def test_diagramme_und_balken_aus_der_farbwelt(tk_fenster, fitness):
    fitness.zeige("fortschritt")
    for _ in range(5):
        tk_fenster.update()
        tk_fenster.after(30)
    flaechen = [w for w in _alle(fitness) if w.winfo_class() == "Canvas" and type(w).__name__ == "Canvas"]
    assert flaechen, "keine Diagramme gezeichnet"
    elemente = 0
    for canvas in flaechen:
        assert not _gruenlich(tk_fenster, canvas.cget("bg")) and canvas.cget("bg").lower() not in ALTE_GRUENTOENE
        for element in canvas.find_all():
            for option in ("fill", "outline"):
                try:
                    farbe = canvas.itemcget(element, option)
                except Exception:  # noqa: BLE001 – Element hat die Option nicht
                    continue
                if farbe:
                    elemente += 1
                    assert not _gruenlich(tk_fenster, farbe), (option, farbe)
    assert elemente > 10
    balken = [w for w in _alle(fitness) if isinstance(w, ctk.CTkProgressBar)]
    for b in balken:
        assert not _gruenlich(tk_fenster, theme._aktuell(b.cget("fg_color")))


def test_neue_karte_entsteht_sofort_im_neuen_schema(tk_fenster, fitness):
    """Dynamisch erzeugte Karten: kein Aufblitzen alter Farben – ohne Nachfärben direkt richtig."""
    orange = theme.farbwelt("#c18856", "#624832", "#ffffff")
    theme.palette_uebernehmen(orange)
    neu = ui.StatKarte(fitness, "Test", "1")
    try:
        assert theme._aktuell(neu.cget("fg_color")) == orange.karte
        texte = [theme._aktuell(k.cget("text_color")) for k in neu.winfo_children() if isinstance(k, ctk.CTkLabel)]
        assert texte and all(theme.kontrast(t, orange.karte) >= 4.5 for t in texte)
    finally:
        neu.destroy()


def test_gefahr_und_hauptaktion_behalten_lesbare_signalfarben(tk_fenster, fitness):
    knopf = ui.primaerer_button(fitness, "Training starten", lambda: None)
    loeschen = ctk.CTkButton(fitness, text="Löschen", fg_color=ui.FARBE_GEFAHR, text_color="white")
    try:
        assert theme.kontrast(ui.TEXT_AUF_AKZENT, ui.FARBE_ERFOLG) >= 4.5
        assert theme.kontrast("#ffffff", ui.FARBE_GEFAHR) >= 4.5
        assert knopf.cget("fg_color") == ui.FARBE_ERFOLG and not _gruenlich(tk_fenster, ui.FARBE_ERFOLG)
        assert loeschen.cget("fg_color") == theme.FARBE_FEHLER
    finally:
        knopf.destroy()
        loeschen.destroy()
