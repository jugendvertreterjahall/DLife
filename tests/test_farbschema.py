"""E37 F1 (12.12.2026): Ein Farbschema-Wechsel aktualisiert ALLE Oberflächenelemente – samt Hover-, Auswahl-,
Rahmen-, Aufklapp-, Häkchen- und Bildlaufleisten-Farben, Ecken und lesbarer Schrift; auch später geöffnete Fenster.

* Annahmetest: ``farbschema_treiber.py`` startet die echte App (Wegwerf-Datenordner), öffnet alle Seiten, schaltet
  Dunkel/Blau → Hell/Lila → Dunkel/Orange → Dunkel/Grün und öffnet nach jedem Wechsel neue Fenster; danach darf kein
  Widget eine Farbe des vorigen Schemas, eine grüne Standardfarbe (bei nicht grünem Schema) oder Schrift unter
  4,5:1 tragen.
* Bausteine von ``ui.theme`` einzeln (verstecktes Testfenster).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ui import theme

PROJEKT = Path(__file__).resolve().parents[1]
TREIBER = Path(__file__).resolve().parent / "farbschema_treiber.py"
GRUEN = theme.farbwelt("#56c15f", "#326237", "white")
BLAU = theme.farbwelt("#568bc1", "#324a62", "white")


# ------------------------------------------------------------------ Rechnen
def test_lesbare_schrift_nach_wcag():
    assert theme.kontrast("#ffffff", "#000000") == pytest.approx(21.0)
    assert theme.kontrast("white", "#56c15f") < 4.5                      # vorher Standard: Weiß auf Hellgrün (≈ 2:1)
    assert theme.lesbar("white", "#56c15f") in (theme.DUNKEL, "#000000")
    assert theme.lesbar("white", "#326237") == "white"                   # lesbar bleibt Wunschfarbe
    assert theme.lesbar("white", "#9A5FC4") == "#000000"                 # mittlerer Ton: nur reines Schwarz reicht
    for grund in ("#56c15f", "#568bc1", "#9456c1", "#c18856", "#c1565a", "#56c1bd", "#E0E0E0", "#1e1e1e"):
        assert theme.kontrast(theme.lesbar("white", grund), grund) >= 4.5
        assert theme.kontrast(theme.gedaempft(theme.lesbar("white", grund), grund), grund) >= 4.5
    gemeinsam = theme.lesbar_auf("white", "#56c15f", "#326237")
    assert min(theme.kontrast(gemeinsam, g) for g in ("#56c15f", "#326237")) == pytest.approx(
        max(min(theme.kontrast(k, g) for g in ("#56c15f", "#326237")) for k in (theme.HELL, theme.DUNKEL, "#000000")))


def test_farbwelt_vollstaendig_und_lesbar():
    for p in (GRUEN, BLAU, theme.farbwelt("#E0E0E0", "#BDBDBD", "black")):
        assert p.gesetzt and all(getattr(p, f) for f in ("hintergrund", "sidebar", "karte", "feld", "kontur", "knopf",
                                                         "knopf_hover", "knopf_kontur"))
        assert theme.kontrast(p.text, p.sidebar) >= 4.5 and theme.kontrast(p.text_knopf, p.knopf) >= 4.5
        assert theme.kontrast(p.text_hintergrund, p.hintergrund) >= 4.5 and theme.kontrast(p.text_feld, p.feld) >= 4.5


# ------------------------------------------------------------------ Färben (verstecktes Fenster)
@pytest.fixture
def wiederherstellen():
    """Globale Palette und CustomTkinter-Standardfarben nach dem Test zurücksetzen."""
    import copy

    import customtkinter as ctk
    vorher_palette = copy.copy(theme.palette)
    vorher_thema = copy.deepcopy(ctk.ThemeManager.theme)
    yield
    theme.palette_uebernehmen(vorher_palette)
    ctk.ThemeManager.theme.clear()
    ctk.ThemeManager.theme.update(vorher_thema)


@pytest.mark.gui
def test_wechsel_faerbt_alle_zustaende_um(tk_fenster, wiederherstellen):
    import customtkinter as ctk
    rahmen = ctk.CTkFrame(tk_fenster, fg_color=GRUEN.roh_sidebar)
    karte = ctk.CTkFrame(rahmen, fg_color=GRUEN.roh_hintergrund, border_width=1, border_color=GRUEN.kontur)
    knopf = ctk.CTkButton(karte, text="Speichern", fg_color="#4CAF50", hover_color="#45a049")
    zeile = ctk.CTkButton(karte, text="Listenzeile", fg_color="transparent", hover_color="#106A43")
    loeschen = ctk.CTkButton(karte, text="Löschen", fg_color=theme.FARBE_FEHLER)          # Hover blieb grün
    haken = ctk.CTkCheckBox(karte, text="Haken")
    menue = ctk.CTkOptionMenu(karte, values=["a", "b"])
    schalter = ctk.CTkSegmentedButton(karte, values=["x", "y"])
    liste = ctk.CTkScrollableFrame(karte)
    hinweis = ctk.CTkLabel(karte, text="Hinweis", text_color="white")
    fehler = ctk.CTkLabel(karte, text="Fehler", text_color=theme.FARBE_FEHLER)
    for w in (knopf, zeile, loeschen, haken, menue, schalter, liste, hinweis, fehler):
        w.pack()
    theme.anwenden(rahmen, GRUEN)
    theme.anwenden(rahmen, BLAU, alt=GRUEN)

    assert rahmen.cget("fg_color") == BLAU.sidebar and karte.cget("fg_color") == BLAU.karte
    assert karte.cget("border_color") == BLAU.kontur                              # Rahmen der alten Rolle → neue
    assert (knopf.cget("fg_color"), knopf.cget("hover_color")) == (BLAU.knopf, BLAU.knopf_hover)
    assert zeile.cget("fg_color") == "transparent" and zeile.cget("hover_color") == theme.hover(BLAU.karte)
    assert loeschen.cget("hover_color") == theme.FARBE_FEHLER_HOVER and loeschen.cget("text_color") == "white"
    assert (haken.cget("fg_color"), haken.cget("hover_color"), haken.cget("checkmark_color")) == (
        BLAU.knopf, BLAU.knopf_hover, BLAU.text_knopf)
    assert (menue.cget("dropdown_fg_color"), menue.cget("dropdown_hover_color")) == (BLAU.karte, theme.hover(BLAU.karte))
    assert (schalter.cget("selected_color"), schalter.cget("unselected_color")) == (BLAU.knopf, BLAU.karte)
    assert liste.cget("scrollbar_button_hover_color") == BLAU.knopf_hover
    assert theme.kontrast(hinweis.cget("text_color"), BLAU.karte) >= 4.5
    rot = theme._rgb(fehler.cget("text_color"))                                  # Signalfarbe bleibt rot, wird lesbar
    assert rot[0] > rot[1] and rot[0] > rot[2] and theme.kontrast(fehler.cget("text_color"), BLAU.karte) >= 4.5
    for w in (knopf, zeile, haken, menue, schalter, hinweis):                    # Ecken zeigen die neue Fläche
        assert str(w.cget("bg_color")).lower() == BLAU.karte.lower(), type(w).__name__
    for innen in schalter._buttons_dict.values():
        assert str(innen.cget("bg_color")).lower() == BLAU.karte.lower()
    rahmen.destroy()


@pytest.mark.gui
def test_neue_fenster_entstehen_im_aktuellen_schema(tk_fenster, wiederherstellen):
    import customtkinter as ctk
    theme.palette_uebernehmen(BLAU)
    theme.standards_setzen(BLAU)
    theme.fenster_automatisch_einfaerben()
    fenster = ctk.CTkToplevel(tk_fenster)
    fenster.withdraw()
    knopf = ctk.CTkButton(fenster, text="Standard")                 # ohne eigene Farben → früher Grün des Grundthemas
    haken = ctk.CTkCheckBox(fenster, text="Haken")
    alt = ctk.CTkButton(fenster, text="Alt", fg_color="#4CAF50", hover_color="#45a049")   # fest grün im Code
    for w in (knopf, haken, alt):
        w.pack()
    assert (knopf.cget("fg_color"), knopf.cget("hover_color")) in ((BLAU.knopf, BLAU.knopf_hover),
                                                                   ([BLAU.knopf, BLAU.knopf], [BLAU.knopf_hover] * 2))
    ende = time.monotonic() + 5
    while time.monotonic() < ende and alt.cget("fg_color") != BLAU.knopf:
        tk_fenster.update()                                         # Einfärben nach dem Aufbau (after_idle)
        time.sleep(0.02)
    assert (alt.cget("fg_color"), alt.cget("hover_color")) == (BLAU.knopf, BLAU.knopf_hover)
    assert haken.cget("hover_color") in (BLAU.knopf_hover, [BLAU.knopf_hover] * 2)
    fenster.destroy()


@pytest.mark.gui
def test_reiter_und_scrollbare_listen_folgen_dem_schema(tk_fenster, wiederherstellen):
    """Sichtprüfung 12.12. (Schule → Ziele): CTkTabview ist kein CTkFrame und blieb graugrün; Listen mit
    „transparentem“ Hintergrund zeigten zwischen ihren Karten die Fläche von vor dem Wechsel (grüne Ränder)."""
    import customtkinter as ctk
    rahmen = ctk.CTkFrame(tk_fenster, fg_color=GRUEN.roh_hintergrund)
    reiter = ctk.CTkTabview(rahmen, fg_color="#94a892")
    seite = reiter.add("Ziele")
    liste = ctk.CTkScrollableFrame(seite, fg_color="transparent")
    karte = ctk.CTkFrame(liste, fg_color=GRUEN.karte)
    for w in (reiter, liste, karte):
        w.pack()
    theme.anwenden(rahmen, GRUEN)
    theme.anwenden(rahmen, BLAU, alt=GRUEN)
    leiste = reiter._segmented_button       # CTkTabview.cget reicht „segmented_button_…“ falsch weiter (customtkinter)
    assert reiter.cget("fg_color") != "#94a892" and leiste.cget("selected_color") == BLAU.knopf
    grund = theme.effektiver_hintergrund(seite)
    assert grund and str(liste._parent_canvas.cget("bg")).lower() == grund.lower()     # keine alte Fläche dazwischen
    assert theme.effektiver_hintergrund(liste) == grund                                  # nicht die innere Zeichenfläche
    assert str(karte.cget("bg_color")).lower() == grund.lower() and karte.cget("fg_color") == BLAU.karte
    rahmen.destroy()


@pytest.mark.gui
def test_karten_folgen_dem_schema_auch_beim_hover(tk_fenster, wiederherstellen):
    """Nutzerbefund 12.12.: Lernplan-Karten wurden beim Überfahren grün (fest „#3f7a46“) und blieben danach im
    Ursprungsgrün „#326237“ – bei jedem Farbschema. Gilt für alle Karten (gemeinsame Basis ``WidgetCard``)."""
    import customtkinter as ctk

    from Cards.HobbyCard import HobbyCard
    from Cards.LernplanCard import LernplanCard
    from Cards.WidgetCard import WidgetCard
    theme.palette_uebernehmen(BLAU)
    theme.standards_setzen(BLAU)

    def beschriftungen(widget):
        for kind in widget.winfo_children():
            if isinstance(kind, ctk.CTkLabel) and kind.cget("text"):
                yield kind
            yield from beschriftungen(kind)

    for karte in (LernplanCard(tk_fenster, lernplanname="Mathe", aktuelles_fach="Mathe", fortschritt_prozent=40),
                  HobbyCard(tk_fenster, hobbyname="Klettern", definition="draußen")):
        karte.pack()
        assert karte.cget("fg_color") == BLAU.sidebar                     # neue Karte gleich im aktuellen Schema
        karte._on_hover_enter()
        assert karte.cget("fg_color") == theme.hover(BLAU.sidebar)         # früher fest Grün
        karte._on_hover_leave()
        assert karte.cget("fg_color") == BLAU.sidebar                     # früher blieb danach das Ursprungsgrün
        karte.refresh()                                                  # Neuaufbau (z. B. nach Bearbeiten)
        for label in beschriftungen(karte):
            assert str(label.cget("text_color")).lower() != WidgetCard.FARBE_TEXT.lower(), label.cget("text")
            assert theme.kontrast(label.cget("text_color"), BLAU.sidebar) >= 4.5, label.cget("text")
        karte.destroy()


# ------------------------------------------------------------------ Annahmetest in der echten App
@pytest.mark.gui
@pytest.mark.langsam
def test_farbschema_wechsel_in_der_laufenden_app(tmp_path):
    daten = tmp_path / "Daten"
    umgebung = {k: v for k, v in os.environ.items()
                if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER"} and not k.startswith("DLIVE_SMOKE")}
    umgebung.update({"DLIVE_BASE_DIR": str(daten), "DLIVE_DATA_DIR": str(daten), "DLIVE_MAIL_ADDRESS": "",
                     "DLIVE_MAIL_PASSWORD": "", "OLLAMA_HOST": "http://127.0.0.1:9", "PYTHONIOENCODING": "utf-8"})
    ergebnis = subprocess.run([sys.executable, str(TREIBER)], cwd=str(PROJEKT), env=umgebung, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300, check=False)
    zeile = next((z for z in ergebnis.stdout.splitlines() if z.startswith("FARBSCHEMA ")), None)
    assert zeile, f"STDOUT:\n{ergebnis.stdout[-2000:]}\nSTDERR:\n{ergebnis.stderr[-3000:]}"
    befund = json.loads(zeile.removeprefix("FARBSCHEMA "))
    assert befund["fehler"] is None, befund["fehler"]
    assert [e["schema"] for e in befund["ergebnisse"]] == ["Dunkel/Blau", "Hell/Lila", "Dunkel/Orange", "Dunkel/Grün"]
    for schritt, e in enumerate(befund["ergebnisse"]):
        assert e["anzahl"] == {"veraltet": 0, "gruen": 0, "kontrast": 0, "karten": 0, "lernplaner": 0, "fitness": 0}, (
            e["schema"], e["beispiele"])
        assert e["lernplaner_zeilen"] >= 5, e["schema"]                  # Modulkopf + Schritte + 2 Videozeilen geprüft
        assert e["fitness_geprueft"] >= 300, e["schema"]                  # E41: alle Fitness-Ansichten mit Inhalten
        assert e["karten_geprueft"] == 4 + schritt, e["schema"]   # 2 Startkarten + Lernplan im Detailbereich + je Wechsel 1
