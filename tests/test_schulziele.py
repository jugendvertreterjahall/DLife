"""E37 F7 (12.12.2026): eigene Schulziele – nie vorschnell negativ, nie „erreicht“ aus einem einzelnen Zwischenwert.

Erfundene Noten in einem Testordner; keine echten Daten.
"""
from __future__ import annotations

from datetime import date

import pytest

from Dashboards.BesteSchule import notenverlauf as nv
from Dashboards.BesteSchule import schulziele as sz

HEUTE = date(2025, 12, 12)      # Schuljahr 2025/26: alle Noten liegen in der Vergangenheit
DANACH = date(2026, 2, 1)


@pytest.fixture
def verlauf(tmp_path):
    return nv.Notenverlauf(tmp_path)


def ziel(fach="Mathe", wert="2", bis="31.01.2026", **weiteres):
    return sz.ziel_anlegen(fach, wert, bis, heute=HEUTE, **weiteres)


def test_vor_dem_zieldatum_wird_nie_bewertet(verlauf):
    z = ziel()
    verlauf.eintragen(fach="Mathe", wert_text="1", datum=date(2025, 12, 1))          # eine einzige sehr gute Note
    b = sz.bewerten(z, verlauf.aktuell(), HEUTE)
    assert b.status == sz.IN_BEARBEITUNG and "reicht im Moment" in b.text and "erst nach dem Zieldatum" in b.text
    for wert, tag in (("5", 5), ("6", 6)):
        verlauf.eintragen(fach="Mathe", wert_text=wert, datum=date(2025, 12, tag))
    b = sz.bewerten(z, verlauf.aktuell(), HEUTE)
    assert b.status == sz.IN_BEARBEITUNG and "noch nicht" in b.text                 # weit weg – trotzdem nicht verfehlt
    assert sz.bewerten(z, verlauf.aktuell(), date(2026, 1, 31)).status == sz.IN_BEARBEITUNG   # letzter Tag zählt noch
    leer = sz.bewerten(ziel(fach="Physik"), verlauf.aktuell(), HEUTE)
    assert (leer.status, leer.anzahl) == (sz.IN_BEARBEITUNG, 0) and "Noch keine Noten" in leer.text


def test_nach_dem_zieldatum_ehrlich(verlauf):
    z = ziel(wert="2,5")
    verlauf.eintragen(fach="Mathe", wert_text="1", datum=date(2025, 12, 1))
    assert sz.bewerten(z, verlauf.aktuell(), DANACH).status == sz.NICHT_BEWERTBAR        # eine Note reicht nicht
    for wert, tag in (("2", 5), ("3", 9)):
        verlauf.eintragen(fach="Mathe", wert_text=wert, datum=date(2026, 1, tag))
    b = sz.bewerten(z, verlauf.aktuell(), DANACH)
    assert b.status == sz.ERREICHT and b.anzahl == 3 and b.aktuell <= 2.5
    verlauf.eintragen(fach="Mathe", wert_text="6", datum=date(2026, 1, 20))
    assert sz.bewerten(z, verlauf.aktuell(), DANACH).status == sz.NICHT_ERREICHT
    verlauf.eintragen(fach="Mathe", wert_text="1", datum=date(2026, 3, 1))              # nach dem Zieldatum zählt nicht
    assert sz.bewerten(z, verlauf.aktuell(), date(2026, 3, 2)).status == sz.NICHT_ERREICHT
    vorher = sz.ziel_anlegen("Mathe", "2,5", "31.01.2026", seit_text="10.01.2026", heute=HEUTE)   # eigenes Startdatum
    assert sz.bewerten(vorher, verlauf.aktuell(), DANACH).anzahl == 1                   # nur die 6 vom 20.01.


def test_gesamtschnitt_und_punkte(verlauf):
    z = sz.ziel_anlegen(sz.GESAMT, "11", "31.01.2026", system="punkte", heute=HEUTE)    # 11 Punkte = Note 2
    assert z.zielwert == pytest.approx(2.0)
    assert z.beschreibung("punkte") == "Gesamtschnitt: 11 Punkte oder mehr bis 31.01.2026"
    for fach, wert in (("Mathe", "2"), ("Deutsch", "1"), ("Englisch", "3")):
        verlauf.eintragen(fach=fach, wert_text=wert, datum=date(2026, 1, 10))
    b = sz.bewerten(z, verlauf.aktuell(), DANACH, system="punkte")
    assert b.status == sz.ERREICHT and "P." in b.text


def test_eingaben_werden_geprueft():
    with pytest.raises(sz.ZielFehler, match="TT.MM.JJJJ"):
        ziel(bis="morgen")
    with pytest.raises(sz.ZielFehler, match="Vergangenheit"):
        ziel(bis="01.12.2025")
    with pytest.raises(sz.ZielFehler, match="Noten gehen von 1 bis 6"):
        ziel(wert="7")
    with pytest.raises(sz.ZielFehler, match="Startdatum liegt nach"):
        ziel(seit_text="01.02.2026")
    with pytest.raises(sz.ZielFehler, match="Fach"):
        ziel(fach="  ")


def test_speicher_und_beschaedigte_datei(tmp_path):
    speicher = sz.ZielSpeicher(tmp_path)
    assert speicher.alle() == []
    spaet, frueh = ziel(bis="31.03.2026"), ziel(fach="Deutsch", bis="31.01.2026")
    speicher.hinzufuegen(spaet)
    speicher.hinzufuegen(frueh)
    assert [z.fach for z in speicher.alle()] == ["Deutsch", "Mathe"]                     # nach Zieldatum
    assert speicher.entfernen(spaet.id) and not speicher.entfernen("gibt-es-nicht")
    speicher.datei.write_text("kaputt", encoding="utf-8")
    assert speicher.alle() == []
    with pytest.raises(sz.ZielFehler, match="nicht lesbar"):
        speicher.hinzufuegen(spaet)                                                       # nie still überschreiben
    assert speicher.datei.read_text(encoding="utf-8") == "kaputt"


@pytest.mark.gui
def test_oberflaeche_ziel_anlegen_und_loeschen(tk_fenster, tmp_path, monkeypatch):
    from tkinter import messagebox

    from Dashboards.BesteSchule.schulziele_ui import SchulzieleFrame, halbjahresende
    verlauf = nv.Notenverlauf(tmp_path)
    verlauf.eintragen(fach="Mathe", wert_text="2", datum=date(2025, 11, 3))
    ansicht = SchulzieleFrame(tk_fenster, tmp_path, heute=lambda: HEUTE)
    ansicht.formular_zeigen()
    assert ansicht.bis.get() == "31.01.2026" and halbjahresende(date(2027, 3, 1)) == date(2027, 7, 31)
    assert ansicht.fach.cget("values") == [sz.GESAMT, "Mathe"]
    ansicht.zielwert.insert(0, "9")
    assert ansicht.speichern() is False and "Noten gehen von 1 bis 6" in ansicht.fehler.cget("text")
    ansicht.zielwert.delete(0, "end")
    ansicht.zielwert.insert(0, "2,0")
    ansicht.fach.set("Mathe")
    assert ansicht.speichern() is True and len(ansicht.speicher.alle()) == 1

    def texte(widget):
        for kind in widget.winfo_children():
            try:
                wert = kind.cget("text")
            except Exception:  # noqa: BLE001 – nicht jedes Widget hat „text“
                wert = ""
            if isinstance(wert, str) and wert:
                yield wert
            yield from texte(kind)
    alle = list(texte(ansicht.liste))
    assert any(t.startswith("Mathe: Schnitt 2") and t.endswith("oder besser bis 31.01.2026") for t in alle)
    assert f"{sz.SYMBOL[sz.IN_BEARBEITUNG]} {sz.IN_BEARBEITUNG}" in alle
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: False)
    ansicht.loeschen(ansicht.speicher.alle()[0])
    assert len(ansicht.speicher.alle()) == 1                                             # abgelehnt → bleibt
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    ansicht.loeschen(ansicht.speicher.alle()[0])
    assert ansicht.speicher.alle() == []
    ansicht.destroy()
