"""Lernplaner folgt dem Farbschema – beim Laden, nach einem Wechsel und für neu erzeugte Elemente (13.12.2026).

Nutzerbefund: Videobanner blieben grün, Schrittkarten blitzten beim Laden grün auf, weitere Karten/Flächen übernahmen
das Schema nur teilweise. Ursache: feste Grünwerte beim Erzeugen; nachgefärbt wurde erst danach (Schritte) oder gar
nicht (Videos); die gemerkte Knopffarbe der Navigation war das Grün des Grundthemas.
Geprüft wird ohne Nachfärben (``ui.theme.nachfaerben`` stillgelegt) – also genau das, was beim Erzeugen entsteht.
Erfundener Plan, Mini-Videodateien in einem Testordner, keine Netzzugriffe.
"""
from __future__ import annotations

import colorsys
import copy
import tkinter as tk
from types import SimpleNamespace

import pytest

from ui import theme

pytestmark = pytest.mark.gui
GRUEN = theme.farbwelt("#56c15f", "#326237", "white")
BLAU = theme.farbwelt("#568bc1", "#324a62", "white")
LILA = theme.farbwelt("#c9a4f5", "#6a3fa0", "black")
OPTIONEN = ("fg_color", "hover_color", "border_color", "text_color", "button_color", "button_hover_color",
            "progress_color", "checkmark_color", "bg_color")


def _gruenlich(farbe: str) -> bool:
    werte = theme._rgb(farbe)
    if werte is None:
        return False
    farbton, saettigung, hell = colorsys.rgb_to_hsv(*(w / 255 for w in werte))
    return 75 / 360 <= farbton <= 165 / 360 and saettigung > 0.25 and hell > 0.15


def _alle(widget):
    yield widget
    for kind in widget.winfo_children():
        yield from _alle(kind)


def _farben(wurzel) -> list[tuple[str, str, str]]:
    import customtkinter as ctk
    gefunden = []
    for w in _alle(wurzel):
        if not isinstance(w, (ctk.CTkBaseClass, ctk.CTkScrollableFrame)):
            continue
        for option in OPTIONEN:
            try:
                wert = theme._aktuell(w.cget(option))
            except (ValueError, tk.TclError, AttributeError):
                continue
            if isinstance(wert, str) and wert and wert != "transparent":
                gefunden.append((type(w).__name__, option, wert))
        if isinstance(w, ctk.CTkScrollableFrame):
            gefunden.append(("CTkScrollableFrame", "innen", str(w._parent_canvas.cget("bg"))))
    return gefunden


def _gruene(wurzel):
    return [f for f in _farben(wurzel) if _gruenlich(f[2])]


NEUTRALE_SCHRIFT = {"white", "black", "#ffffff", "#000000", "#111111", "#fff", "#000"}   # wie im App-Scan


def _veraltet(wurzel, alt, neu):
    """Farben des vorigen Schemas, die das neue nicht hat. Neutrale Schrift zählt nicht: z. B. ist „#111111“ die
    lesbare Schrift auf reinem Rot (Löschknöpfe) – in JEDEM Schema –, im blauen zufällig auch eine Palettenfarbe."""
    weg = {f.lower() for f in alt.farben()} - {f.lower() for f in neu.farben()}
    return [f for f in _farben(wurzel) if f[2].lower() in weg
            and not (f[1] == "text_color" and f[2].lower() in NEUTRALE_SCHRIFT)]


@pytest.fixture
def theme_zurueck():
    import customtkinter as ctk
    vorher_palette, vorher_thema = copy.copy(theme.palette), copy.deepcopy(ctk.ThemeManager.theme)
    theme.palette_uebernehmen(theme.Palette())               # wie beim Start: noch kein Farbschema
    yield
    theme.palette_uebernehmen(vorher_palette)
    ctk.ThemeManager.theme.clear()
    ctk.ThemeManager.theme.update(vorher_thema)


def _schema(p, wurzel=None, alt=None):
    if wurzel is not None:
        theme.anwenden(wurzel, p, alt=alt)
    theme.palette_uebernehmen(p)
    theme.standards_setzen(p)


@pytest.fixture
def lernplaner(tk_fenster, tmp_path, monkeypatch, theme_zurueck):
    import Dashboards.LernplanDashboard as ld
    from Cards.LernplanCard import LernplanCard
    from config import settings
    from Lernvideo_Modul import video_store
    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path / "Daten")
    monkeypatch.setattr(video_store, "_ALTER_VIDEO_ORDNER", tmp_path / "alt")
    monkeypatch.setattr(ld, "_thumbnail_asynchron_laden", lambda *_a, **_k: None)      # kein Netz
    monkeypatch.setattr(ld.messagebox, "showwarning", lambda *_a, **_k: None)
    # Wie in DLive: die Ansicht entsteht beim Start im Grundgrün, danach wird das gewählte Schema angewandt.
    ansicht = ld.LernplanDashboard(tk_fenster, on_speichern=lambda _p: None, on_loeschen=lambda _p: None,
                                   zurueck_callback=lambda: None, fg_color_bg=GRUEN.roh_hintergrund,
                                   fg_color_sb=GRUEN.roh_sidebar)
    ansicht.pack(fill="both", expand=True)
    _schema(BLAU, ansicht, alt=GRUEN)
    plan = LernplanCard(tk_fenster, lernplanname="Mathe-Plan")
    plan.module = [{"id": "m1", "titel": "Grundlagen", "ziele": ["Brüche sicher"], "zeitraum": "Woche 1"}]
    plan.schritte = [{"text": "Brüche wiederholen", "modul": "m1", "erledigt": False, "art": "thema"},
                     {"text": "Übungsblatt", "modul": "m1", "erledigt": True, "art": "praxis"}]
    daten = video_store.lade_videodaten(plan.id)
    for name, inhalt in (("erklaerung.mp4", b"a" * 64), ("uebung.mp4", b"b" * 64)):
        (tmp_path / name).write_bytes(inhalt)
        video_store.lokale_datei_hinzufuegen(daten, tmp_path / name)
    daten.videos[1].completed = True                                   # „Geschaute Videos“ mit eigener Überschrift
    video_store.speichere_videodaten(daten)
    yield ansicht, plan, daten, video_store, tmp_path
    ansicht.destroy()


def _zeilen(liste):
    import customtkinter as ctk
    return [w for w in liste.winfo_children() if isinstance(w, ctk.CTkFrame) and not isinstance(w, ctk.CTkScrollableFrame)]


def test_laden_ohne_gruen_schon_beim_erzeugen(lernplaner, monkeypatch):
    ansicht, plan, *_ = lernplaner
    monkeypatch.setattr(theme, "nachfaerben", lambda *_a, **_k: None)       # nur, was beim Erzeugen gesetzt wird
    ansicht.laden(plan)
    ansicht._bereich_anzeigen("videos")
    assert _gruene(ansicht) == []
    schritte, videos = _zeilen(ansicht.schritte_liste_frame), _zeilen(ansicht.videos_liste_frame)
    assert len(videos) == 2 and len(schritte) >= 3                          # Modulkopf + 2 Schritte
    assert all(z.cget("fg_color") == BLAU.sidebar for z in schritte + videos)
    assert ansicht.schritte_liste_frame.cget("fg_color") == BLAU.karte == ansicht.videos_liste_frame.cget("fg_color")
    assert ansicht.nav_buttons["videos"].cget("fg_color") == BLAU.knopf_hover        # vorher fest „#1f4d24“
    assert ansicht.nav_buttons["schritte"].cget("fg_color") == BLAU.knopf            # vorher gemerktes Grundgrün


def test_wechsel_und_neu_erzeugte_schritte_und_videobanner(lernplaner, monkeypatch):
    ansicht, plan, daten, video_store, tmp_path = lernplaner
    ansicht.laden(plan)
    _schema(LILA, ansicht, alt=BLAU)                                          # Farbschema wechseln
    assert _gruene(ansicht) == [] and _veraltet(ansicht, BLAU, LILA) == []
    monkeypatch.setattr(theme, "nachfaerben", lambda *_a, **_k: None)
    plan.schritte.append({"text": "Neuer Schritt", "modul": "m1", "erledigt": False})
    ansicht._schritte_aktualisieren()                                          # dynamisch neu erzeugt
    (tmp_path / "neu.mp4").write_bytes(b"c" * 64)
    video_store.lokale_datei_hinzufuegen(daten, tmp_path / "neu.mp4")
    ansicht._videos_aktualisieren()
    ansicht._bereich_anzeigen("schritte")
    assert _gruene(ansicht) == [] and _veraltet(ansicht, BLAU, LILA) == []
    schritte, videos = _zeilen(ansicht.schritte_liste_frame), _zeilen(ansicht.videos_liste_frame)
    assert len(videos) == 3 and all(z.cget("fg_color") == LILA.sidebar for z in schritte + videos)
    texte = [w for z in schritte + videos for w in _alle(z) if type(w).__name__ == "CTkLabel" and w.cget("text")]
    assert texte and all(theme.kontrast(w.cget("text_color"), LILA.sidebar) >= 4.5 for w in texte
                         if w.cget("fg_color") == "transparent" and w.cget("text") != "🎬")


def test_import_dialog_entsteht_im_schema(tk_fenster, theme_zurueck, monkeypatch):
    import customtkinter as ctk

    from Dashboards.LernplanVideoImportPopup import LernplanVideoImportPopup
    _schema(BLAU)
    monkeypatch.setattr(theme, "nachfaerben", lambda *_a, **_k: None)
    monkeypatch.setattr(ctk.CTkToplevel, "grab_set", lambda self: None)
    dialog = LernplanVideoImportPopup(tk_fenster, SimpleNamespace(lernplanname="Mathe-Plan", id="plan-1"), lambda: None)
    dialog.withdraw()
    dialog._vorschau = SimpleNamespace(
        erkannte_abschnittsnamen=["Grundlagen"], anzahl_gefunden=2, anzahl_neu=1, anzahl_duplikate=1,
        videos=[SimpleNamespace(ausgewaehlt=True, title="Brüche erklärt", abschnitt_name="Grundlagen", ist_duplikat=False),
                SimpleNamespace(ausgewaehlt=False, title="Schon da", abschnitt_name="Grundlagen", ist_duplikat=True)])
    dialog._vorschau_seite_befuellen()                                         # dynamisch erzeugte Vorschauzeilen
    assert _gruene(dialog) == []
    assert [z.cget("fg_color") for z in _zeilen(dialog.vorschau_liste_frame)] == [BLAU.sidebar, BLAU.sidebar]
    dialog.destroy()
