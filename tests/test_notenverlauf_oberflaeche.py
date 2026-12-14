"""E30 Phase 1.1 – Notenverlauf-Ansicht: Bausteine im versteckten Fenster mit Wegwerfdaten (kein Netzwerk).

Geprüft wird, was die Ansicht zeichnet und speichert: Linien/Punkte je Fach in fester Farbe, Ein-/Ausblenden ohne
Umfärben, höchstens 8 Fächer, Tooltip, Gesamtverlauf, Schuljahresvergleich (Balken + Legende), Filter, Dialog
(eintragen, korrigieren = neue Fassung, Fehler ohne Speichern), API-Noten nur ausblenden, Schulmodul ohne Verbindung.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

ctk = pytest.importorskip("customtkinter")

from Dashboards.BesteSchule import notenverlauf as nv
from Dashboards.BesteSchule.notenverlauf_diagramm import PALETTE
from Dashboards.BesteSchule.notenverlauf_ui import NotenDialog, NotenverlaufFrame

# Ohne grafische Sitzung überspringt conftest.py alle mit "gui" markierten Tests.
pytestmark = pytest.mark.gui
FARBEN = PALETTE["hell"]


@pytest.fixture
def bestand(tmp_path):
    verlauf = nv.Notenverlauf(tmp_path)
    for fach, wert, tag in [("Mathe", "3", date(2025, 9, 10)), ("Mathe", "2", date(2025, 11, 5)),
                            ("Deutsch", "2", date(2025, 10, 1)), ("Mathe", "1", date(2026, 9, 15))]:
        verlauf.eintragen(fach=fach, wert_text=wert, datum=tag, art="KA")
    return tmp_path


@pytest.fixture
def ansicht(tk_fenster, bestand):
    rahmen = NotenverlaufFrame(tk_fenster, bestand, width=1000, height=700)
    rahmen.pack(fill="both", expand=True)
    rahmen._canvas.configure(width=800, height=320)
    tk_fenster.update()
    rahmen._zeichnen()
    yield rahmen
    rahmen.destroy()


def _elemente(canvas, art):
    return [i for i in canvas.find_all() if canvas.type(i) == art and "tooltip" not in canvas.gettags(i)]


def _linienfarben(canvas):
    return {canvas.itemcget(i, "fill") for i in _elemente(canvas, "line") if canvas.itemcget(i, "width") == "2.0"}


def _punktfarben(canvas):
    return {canvas.itemcget(i, "fill") for i in _elemente(canvas, "oval")}


def _texte(canvas):
    return [canvas.itemcget(i, "text") for i in _elemente(canvas, "text")]


def test_linien_und_punkte_je_fach_in_fester_farbe(ansicht):
    # alphabetisch: Deutsch Platz 1, Mathe Platz 2; Mathe hat 2025/26 zwei Noten → eine Linie, 2026/27 nur einen Punkt
    assert ansicht._slots == {"Deutsch": 0, "Mathe": 1}
    assert _linienfarben(ansicht._canvas) == {FARBEN["reihen"][1]}
    assert _punktfarben(ansicht._canvas) == {FARBEN["reihen"][0], FARBEN["reihen"][1]}
    assert any(t.startswith("Laufender Schnitt je Fach") for t in _texte(ansicht._canvas))


def test_farbfelder_ueberstehen_das_dlive_farbschema(ansicht):
    """Oberflächenprüfung 11.12.: Das Farbschema des Hauptprogramms färbt alle CTkFrames um – die Farbfelder der
    Legende wurden grau. Jetzt sind sie Canvas-Flächen; ein dunkles Schema schaltet das Diagramm auf dunkle Stufen."""
    def fuellung(fach):
        return ansicht._felder[fach].itemcget("farbe", "fill")

    assert (fuellung("Deutsch"), fuellung("Mathe")) == FARBEN["reihen"][:2]
    ansicht._diagramm_rahmen.configure(fg_color="#1e1e1e")        # wie _theme_anwenden bei dunklem Schema
    ansicht._zeichnen()
    dunkel = PALETTE["dunkel"]
    assert (fuellung("Deutsch"), fuellung("Mathe")) == dunkel["reihen"][:2]
    assert ansicht._canvas.cget("bg") == dunkel["flaeche"]
    assert _punktfarben(ansicht._canvas) == set(dunkel["reihen"][:2])


def test_fach_ausblenden_faerbt_die_anderen_nicht_um(ansicht):
    ansicht._fach_vars["Deutsch"].set(False)
    ansicht._fach_umgeschaltet("Deutsch")
    assert _punktfarben(ansicht._canvas) == {FARBEN["reihen"][1]}          # Mathe behält seine Farbe
    ansicht._fach_vars["Deutsch"].set(True)
    ansicht._fach_umgeschaltet("Deutsch")
    assert ansicht._slots == {"Mathe": 1, "Deutsch": 0}


def test_keine_obergrenze_bei_der_faecherauswahl(ansicht):
    """E41 (ersetzt den früheren Test „höchstens acht“): jedes Fach ist wählbar; bis 8 farbige Linien, darüber je Fach
    ein eigenes Feld mit gleicher Skala – ohne erfundene neunte Farbe."""
    for i in range(9):
        ansicht.verlauf.eintragen(fach=f"Fach {i:02d}", wert_text="2", datum=date(2025, 10, 2))
    ansicht.aktualisieren()
    assert len(ansicht._auswahl) == 11 and all(var.get() for var in ansicht._fach_vars.values())
    assert not ansicht.farbig and "Mehr als 8 Fächer" in ansicht._hinweis.cget("text")
    assert ansicht._faecher_titel.cget("text") == "Fächer (11 von 11 gewählt)"
    ansicht._zeichnen()
    texte = _texte(ansicht._canvas)
    assert any(t.startswith("Verlauf je Fach (11 Fächer, je ein Feld)") for t in texte)
    for fach in ("Deutsch", "Mathe", *(f"Fach {i:02d}" for i in range(9))):
        assert any(t.startswith(f"{fach} · Ø ") for t in texte), fach
    assert _punktfarben(ansicht._canvas) == {FARBEN["reihen"][0]}            # eine Farbe, Name am Feld
    ansicht.faecher_waehlen(["Deutsch", "Mathe", "Fach 00"])                  # wieder wenige: farbige Linien
    assert ansicht.farbig and ansicht._hinweis.cget("text") == ""
    ansicht._zeichnen()
    assert len(_linienfarben(ansicht._canvas)) == 2 or len(_punktfarben(ansicht._canvas)) == 3


def test_alle_faecher_als_kleine_einzeldiagramme(ansicht):
    """E37 F6: alle Fächer grafisch – auch mehr als 8 und auch im Vergleich ausgeblendete; nie eine neunte, erfundene
    Farbe (Name und Schnitt stehen am Feld); passt es nicht auf die Fläche, scrollt sie (E41)."""
    for i in range(10):
        ansicht.verlauf.eintragen(fach=f"Fach {i:02d}", wert_text=str(1 + i % 5), datum=date(2025, 10, 2 + i))
    ansicht.aktualisieren()
    ansicht._fach_vars["Mathe"].set(False)
    ansicht._fach_umgeschaltet("Mathe")                                   # im Vergleich ausgeblendet …
    ansicht._ansicht.set("Alle Fächer")
    ansicht._zeichnen()
    texte = _texte(ansicht._canvas)
    assert any(t.startswith("Alle Fächer (12) – laufender Schnitt") for t in texte)
    for fach in ("Deutsch", "Mathe", *(f"Fach {i:02d}" for i in range(10))):    # … hier trotzdem dabei
        assert any(t.startswith(f"{fach} · Ø ") for t in texte), fach
    assert _punktfarben(ansicht._canvas) == {FARBEN["reihen"][0]} and _linienfarben(ansicht._canvas) <= {FARBEN["reihen"][0]}
    breite = ansicht._canvas.winfo_width()
    if breite <= 1:
        breite = int(ansicht._canvas.cget("width"))
    hoehe = ansicht._canvas.inhalt_hoehe                                    # E41: Fläche wird länger statt enger
    for punkt in _elemente(ansicht._canvas, "oval"):
        x0, y0, x1, y1 = ansicht._canvas.coords(punkt)
        assert 0 <= x0 and x1 <= breite and 0 <= y0 and y1 <= hoehe
    assert ansicht._tooltip is not None and len(_elemente(ansicht._canvas, "oval")) == 14   # 12 Fächer, Mathe 3 Noten
    ansicht._ansicht_gewechselt()                                          # Liste „Auswahl wie oben“: alle Fächer
    assert ansicht._status.cget("text").startswith("14 Noten")


def test_tooltip_zeigt_fach_datum_und_schnitt(ansicht):
    ziel = next(t for t in ansicht._tooltip.treffer if t.text.startswith("Deutsch"))
    ansicht._tooltip._bewegt(SimpleNamespace(x=ziel.x + 3, y=ziel.y - 2))
    texte = [ansicht._canvas.itemcget(i, "text") for i in ansicht._canvas.find_withtag("tooltip")
             if ansicht._canvas.type(i) == "text"]
    assert texte == ["Deutsch\n01.10.2025: Schnitt 2,00"]
    ansicht._tooltip._bewegt(SimpleNamespace(x=2, y=2))                     # weit weg: kein Tooltip
    assert not ansicht._canvas.find_withtag("tooltip")


def test_gesamtverlauf_und_schuljahresvergleich(ansicht):
    ansicht._ansicht.set("Gesamtverlauf")
    ansicht._zeichnen()
    assert _linienfarben(ansicht._canvas) == {FARBEN["gesamt"]}
    ansicht._ansicht.set("Schuljahresvergleich")
    ansicht._zeichnen()
    rechtecke = {ansicht._canvas.itemcget(i, "fill") for i in _elemente(ansicht._canvas, "rectangle")}
    assert {FARBEN["reihen"][0], FARBEN["reihen"][1]} <= rechtecke           # 2025/26 und 2026/27
    texte = _texte(ansicht._canvas)
    assert {"2025/26", "2026/27", "Deutsch", "Mathe", "Gesamt"} <= set(texte)
    treffer = [t.text for t in ansicht._tooltip.treffer]
    assert "Mathe · 2026/27\nSchnitt 1,00" in treffer


def test_filter_schuljahr_wirkt_auf_diagramm_und_liste(ansicht):
    ansicht._jahr.set("2026/27")
    ansicht._filter_geaendert()
    assert _punktfarben(ansicht._canvas) == {FARBEN["reihen"][1]}            # nur Mathe 2026/27
    assert ansicht._status.cget("text").startswith("1 Noten")


def test_punkte_system_zeigt_punkte(ansicht):
    ansicht._system.set("Punkte 0–15")
    ansicht._system_gewaehlt("Punkte 0–15")
    assert ansicht.verlauf.notensystem() == "punkte"
    assert any(t.text.endswith("Schnitt 11,0 P.") for t in ansicht._tooltip.treffer)   # Deutsch 2 = 11 Punkte


def test_dialog_eintragen_korrigieren_und_fehler(ansicht, tk_fenster):
    dialog = NotenDialog(ansicht, ansicht.verlauf, ansicht.verlauf.faecher(), "noten", None, ansicht.aktualisieren)
    dialog._fach.set("Physik")
    dialog._wert.insert(0, "7")
    dialog._speichern()
    assert "1 bis 6" in dialog._fehler.cget("text") and "Physik" not in ansicht.verlauf.faecher()
    dialog._wert.delete(0, "end")
    dialog._wert.insert(0, "2-")
    dialog._datum.delete(0, "end")
    dialog._datum.insert(0, "03.11.2025")
    dialog._speichern()
    physik = next(l for l in ansicht.verlauf.aktuell() if l.fach == "Physik")
    assert (physik.wert_text, physik.datum, physik.halbjahr, physik.art) == ("2-", date(2025, 11, 3), 1, "KA")

    korrektur = NotenDialog(ansicht, ansicht.verlauf, ansicht.verlauf.faecher(), "noten", physik,
                            ansicht.aktualisieren)
    korrektur._wert.delete(0, "end")
    korrektur._wert.insert(0, "1")
    korrektur._speichern()
    assert [f.wert_text for f in ansicht.verlauf.historie(physik.schluessel)] == ["2-", "1"]
    tk_fenster.update()


def test_api_note_wird_nur_ausgeblendet(ansicht):
    ansicht.uebernehmen([{"id": 7, "value": "4", "given_at": "2025-10-20", "subject": {"name": "Chemie"},
                          "collection": {"type": "KA", "weighting": 1}}])
    chemie = next(l for l in ansicht.verlauf.aktuell() if l.fach == "Chemie")
    assert ansicht.letzte_uebernahme["neu"] == 1
    ansicht._zeile_gewaehlt(chemie)
    assert "Chemie" not in ansicht.verlauf.faecher()
    assert [f.ausgeblendet for f in ansicht.verlauf.historie("bs:7")] == [False, True]


def test_schulmodul_ohne_verbindung_bietet_notenverlauf(tk_fenster, bestand):
    from Dashboards.BesteSchule import BesteSchuleDashboard

    modul = BesteSchuleDashboard(tk_fenster, data_pfad=bestand, farbe_hintergrund="#94a892", farbe_sidebar="#326237",
                                 width=1100, height=700)
    try:
        assert modul._api is None                                             # kein Token im Wegwerfordner
        assert isinstance(modul._notenverlauf, NotenverlaufFrame)
        assert {"Deutsch", "Mathe"} == set(modul._notenverlauf._slots)
    finally:
        modul.destroy()
