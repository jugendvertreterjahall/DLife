"""E41 – Notenvergleich ohne Fächergrenze: mit 15, 20 und 25 Fächern ist jedes Fach in jeder Ansicht vollständig da,
auf einer gemeinsamen Skala, und nichts wird abgeschnitten (die Fläche scrollt)."""
from __future__ import annotations

from datetime import date

import pytest

ctk = pytest.importorskip("customtkinter")

from Dashboards.BesteSchule import notenverlauf as nv
from Dashboards.BesteSchule.notenverlauf_ui import NotenverlaufFrame

pytestmark = pytest.mark.gui
FAECHER = ["Mathematik", "Deutsch", "Englisch", "Französisch", "Latein", "Spanisch", "Physik", "Chemie", "Biologie",
           "Informatik", "Geschichte", "Erdkunde", "Politik und Wirtschaft", "Religion", "Ethik", "Kunst", "Musik",
           "Sport", "Darstellendes Spiel", "Philosophie", "Psychologie", "Pädagogik", "Wirtschaft", "Technik",
           "Astronomie"]


def _texte(canvas) -> list[str]:
    return [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"
            and "tooltip" not in canvas.gettags(i)]


@pytest.fixture(params=[15, 20, 25], ids=lambda n: f"{n}_faecher")
def schule(request, tk_fenster, tmp_path):
    anzahl = request.param
    verlauf = nv.Notenverlauf(tmp_path)
    for nummer, fach in enumerate(FAECHER[:anzahl]):
        note = 1 + nummer % 6                                     # jede Note 1–6 kommt vor
        for tag, wert in ((date(2025, 10, 6), note), (date(2026, 3, 9), max(1, note - 1)),
                          (date(2026, 10, 5), note)):
            verlauf.eintragen(fach=fach, wert_text=str(wert), datum=tag, art="KA")
    ansicht = NotenverlaufFrame(tk_fenster, tmp_path, width=1000, height=700)
    ansicht.pack(fill="both", expand=True)
    ansicht._canvas.configure(width=800, height=320)
    tk_fenster.update()
    yield ansicht, FAECHER[:anzahl]
    ansicht.destroy()


def _innerhalb(ansicht) -> None:
    canvas = ansicht._canvas
    breite = max(canvas.winfo_width(), int(canvas.cget("width")))
    for element in canvas.find_all():
        x0, y0, x1, y1 = canvas.bbox(element)
        assert x0 >= -1 and x1 <= breite + 1 and y0 >= -1 and y1 <= canvas.inhalt_hoehe + 1, canvas.type(element)


def test_alle_faecher_gewaehlt_ohne_obergrenze(schule):
    ansicht, faecher = schule
    assert ansicht._auswahl == set(faecher) and len(ansicht._fach_vars) == len(faecher)
    assert ansicht._faecher_titel.cget("text") == f"Fächer ({len(faecher)} von {len(faecher)} gewählt)"
    ansicht._keine_faecher()
    ansicht._alle_faecher()
    assert ansicht._auswahl == set(faecher)                                  # „Alle“ wählt wirklich alle


@pytest.mark.parametrize("name", ["Verlauf je Fach", "Fächervergleich", "Alle Fächer", "Schuljahresvergleich"])
def test_jede_ansicht_zeigt_jedes_fach_vollstaendig(schule, name):
    ansicht, faecher = schule
    ansicht._ansicht.set(name)
    ansicht._zeichnen()
    texte = _texte(ansicht._canvas)
    for fach in faecher:
        assert any(t == fach or t.startswith(f"{fach} · Ø ") for t in texte), (name, fach)   # ganz, nicht gekürzt
    assert not any(t.endswith("…") for t in texte), [t for t in texte if t.endswith("…")]
    _innerhalb(ansicht)
    getroffen = {t.text.split("\n")[0].split(" · ")[0] for t in ansicht._tooltip.treffer}
    assert set(faecher) <= getroffen, set(faecher) - getroffen                # jedes Fach hat Tooltip-Werte


def test_viele_faecher_scrollen_statt_zu_stauchen(schule, tk_fenster):
    ansicht, faecher = schule
    ansicht._ansicht.set("Fächervergleich")
    ansicht._zeichnen()
    tk_fenster.update()
    assert ansicht._canvas.inhalt_hoehe > ansicht._canvas.winfo_height()
    assert ansicht._bildlauf.winfo_manager() == "grid"                        # Bildlaufleiste sichtbar
    ansicht.faecher_waehlen(faecher[:3])
    ansicht._zeichnen()
    tk_fenster.update()
    assert ansicht._bildlauf.winfo_manager() == ""                            # wenige Fächer: keine Leiste


def test_faechervergleich_hat_eine_gemeinsame_skala(schule):
    """Bestes Fach oben, gleiche Skala: Note 1 → längster Balken, Note 6 → kürzester; Werte am Balkenende."""
    ansicht, faecher = schule
    ansicht._ansicht.set("Fächervergleich")
    ansicht._zeichnen()
    canvas = ansicht._canvas
    balken = sorted((canvas.coords(i) for i in canvas.find_all() if canvas.type(i) == "rectangle"),
                    key=lambda c: c[1])
    assert len(balken) == len(faecher)
    laengen = [x1 - x0 for x0, _y0, x1, _y1 in balken]
    assert laengen == sorted(laengen, reverse=True)                            # sortiert: bestes Fach zuerst
    starts = {round(x0) for x0, *_ in balken}
    assert len(starts) == 1                                                    # alle Balken auf derselben Grundlinie
    texte = _texte(canvas)
    assert any(t.startswith("Fächervergleich (") and f"{len(faecher)} Fächer" in t for t in texte)
    treffer = [t.text for t in ansicht._tooltip.treffer]
    assert all("Noten" in t and "Schnitt" in t for t in treffer)


def test_punkte_system_ebenso_ohne_grenze(schule):
    ansicht, faecher = schule
    ansicht.verlauf.notensystem_setzen("punkte")
    ansicht.aktualisieren()
    ansicht._ansicht.set("Fächervergleich")
    ansicht._zeichnen()
    texte = _texte(ansicht._canvas)
    assert all(fach in texte for fach in faecher) and any(t.endswith(" P.") for t in texte)
