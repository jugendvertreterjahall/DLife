"""E37 F2 (12.12.2026): Startseite „Heute“ – Übersichts-Logik und Ansicht (verstecktes Testfenster, erfundene Daten)."""
from __future__ import annotations

import time
import tkinter as tk
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.application.services import tagesuebersicht as tu

HEUTE = date(2026, 12, 10)            # Donnerstag


class Todos:
    def __init__(self, aktiv, erledigt=0):
        self.aktiv, self.erledigt, self.status = aktiv, erledigt, {}

    def get_all_todos(self, status="aktiv"):
        if status == "aktiv":
            return [t for t in self.aktiv if self.status.get(t.id) != "erledigt"]
        return [SimpleNamespace()] * (self.erledigt + sum(1 for v in self.status.values() if v == "erledigt"))

    def set_status(self, todo_id, status):
        self.status[todo_id] = status


def _todo(i, titel, datum="", uhrzeit="", erinnerung="", gezeigt=False):
    return SimpleNamespace(id=i, titel=titel, datum=datum, uhrzeit=uhrzeit, prioritaet="", erinnerung=erinnerung,
                           erinnerung_gezeigt=gezeigt)


class Kalender:
    def termine_im_zeitraum(self, von, bis):
        assert (von, bis) == (HEUTE, HEUTE + timedelta(days=7))
        return {HEUTE: [{"quelle": "kalender", "titel": "Mathe-Klausur", "uhrzeit": "09:00"},
                        {"quelle": "todo", "titel": "✅ Aufgabe", "uhrzeit": ""}],
                HEUTE + timedelta(days=1): [{"quelle": "hobby", "titel": "🏅 Klettern", "uhrzeit": ""},
                                            {"quelle": "kalender", "titel": "Elternabend", "uhrzeit": "18:00"}]}


def _plaene():
    gegliedert = SimpleNamespace(lernplanname="IT-Weg", module=[{"id": "m1", "titel": "Grundlagen"},
                                                                {"id": "m2", "titel": "Netze"}],
                                 schritte=[{"text": "A", "modul": "m1", "erledigt": True},
                                           {"text": "B", "modul": "m2", "erledigt": False},
                                           {"text": "C", "modul": "m2", "erledigt": False}])
    neu = SimpleNamespace(lernplanname="Mathe", module=[], schritte=[{"text": "Kapitel 1", "erledigt": False}])
    fertig = SimpleNamespace(lernplanname="Fertig", module=[], schritte=[{"text": "x", "erledigt": True}])
    return [neu, fertig, gegliedert]


def test_aufgaben_termine_erinnerungen():
    todos = Todos([_todo("1", "Bewerbung", "2026-12-08"), _todo("2", "Kapitel 4 lesen", "2026-12-10", "16:00"),
                   _todo("3", "Irgendwann"), _todo("4", "Arzt", "2026-12-10", erinnerung="2026-12-10 08:00", gezeigt=True)],
                  erledigt=5)
    a = tu.aufgaben_sammeln(todos, HEUTE, datetime(2026, 12, 10, 12, 0))
    assert [x.titel for x in a["ueberfaellig"]] == ["Bewerbung"] and a["ueberfaellig"][0].ueberfaellig
    assert [x.titel for x in a["heute"]] == ["Kapitel 4 lesen", "Arzt"] and (a["offen"], a["erledigt"]) == (4, 5)
    assert a["erinnerungen"] == ["08:00 Arzt (schon angezeigt)"]
    heute, demnaechst = tu.termine_sammeln(Kalender(), HEUTE)
    assert [t.titel for t in heute] == ["Mathe-Klausur"]                         # Aufgaben stehen gesondert
    assert [(t.titel, t.quelle) for t in demnaechst] == [("🏅 Klettern", "hobby"), ("Elternabend", "kalender")]


def test_lernplaene_hobbys_und_texte():
    plaene = tu.lernplaene_sammeln(_plaene())
    assert [(p.name, p.fortschritt, p.naechster_schritt, p.modul) for p in plaene] == [
        ("IT-Weg", 33, "B", "m2 · Netze"), ("Mathe", 0, "Kapitel 1", "")]           # angefangene zuerst, fertige nicht
    hobbys = tu.hobbys_sammeln([SimpleNamespace(hobbyname="Klettern", training_log=[
        {"datum": "2026-12-08", "dauer_minuten": 90}, {"datum": "2026-10-01", "dauer_minuten": 60}, {"datum": "kaputt"}]),
        SimpleNamespace(hobbyname="Gitarre", training_log=[])], HEUTE)
    assert [(h.name, h.letztes_training, h.trainings_30_tage, h.minuten_30_tage) for h in hobbys] == [
        ("Klettern", date(2026, 12, 8), 1, 90), ("Gitarre", None, 0, 0)]
    assert tu.begruessung(datetime(2026, 12, 10, 8)) == "Guten Morgen" and tu.begruessung(datetime(2026, 12, 10, 20)) == "Guten Abend"
    assert tu.datum_lang(HEUTE) == "Donnerstag, 10. Dezember 2026"
    assert (tu.tag_kurz(HEUTE, HEUTE), tu.tag_kurz(HEUTE + timedelta(days=1), HEUTE), tu.tag_kurz(date(2026, 12, 14), HEUTE)) == (
        "heute", "morgen", "Mo 14.12.")


def test_noten_aus_dem_notenverlauf(tmp_path):
    from Dashboards.BesteSchule.notenverlauf import Notenverlauf
    verlauf = Notenverlauf(tmp_path)
    assert tu.noten_sammeln(verlauf) is None
    verlauf.eintragen(fach="Mathe", wert_text="2", datum=date(2026, 12, 1), art="KA")
    verlauf.eintragen(fach="Deutsch", wert_text="3", datum=date(2026, 12, 5))
    stand = tu.noten_sammeln(verlauf)
    assert stand.anzahl == 2 and stand.schnitt == pytest.approx(2.5) and stand.letzte == "Deutsch 3 am 05.12."
    assert stand.schuljahr == "2026/27"


def test_ein_kaputtes_modul_verhindert_die_anderen_nicht():
    class Kaputt:
        def get_all_todos(self, status="aktiv"):
            raise OSError("Datenbank weg")

        def termine_im_zeitraum(self, von, bis):
            raise ValueError("kaputt")
    u = tu.erstellen(todo_service=Kaputt(), kalender_manager=Kaputt(), lernplan_karten=_plaene(), hobby_karten=[],
                     heute=HEUTE)
    assert u.aufgaben_offen == 0 and u.termine_heute == [] and [p.name for p in u.lernplaene] == ["IT-Weg", "Mathe"]


# ------------------------------------------------------------------ Ansicht
def warte_bis(fenster, bedingung, sekunden=8.0):
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return
        time.sleep(0.02)
    raise AssertionError("Zeitüberschreitung")


def _text_von(widget):
    try:
        wert = widget.cget("text")
    except (ValueError, tk.TclError):            # nicht jedes Widget hat „text“
        return ""
    return wert if isinstance(wert, str) else ""


def texte(widget):
    gefunden = []
    for kind in widget.winfo_children():
        if wert := _text_von(kind):
            gefunden.append(wert)
        gefunden.extend(texte(kind))
    return gefunden


def knoepfe(widget, beschriftung):
    import customtkinter as ctk
    treffer = []
    for kind in widget.winfo_children():
        if isinstance(kind, ctk.CTkButton) and _text_von(kind) == beschriftung:
            treffer.append(kind)
        treffer.extend(knoepfe(kind, beschriftung))
    return treffer


@pytest.mark.gui
def test_startseite_zeigt_heute_und_hakt_ab(tk_fenster):
    from ui.startseite import MailStand, StartseiteAnsicht
    todos = Todos([_todo("1", "Bewerbung", "2026-12-08"), _todo("2", "Kapitel 4 lesen", "2026-12-10")], erledigt=1)
    aufgerufen = []

    def daten():
        return tu.erstellen(todo_service=todos, kalender_manager=Kalender(), lernplan_karten=_plaene(), hobby_karten=[],
                            heute=HEUTE)

    extern = [tu.Termin(titel="Projekt-Call", tag=HEUTE, uhrzeit="11:00", quelle="teams"),
              tu.Termin(titel="Abgabe Präsentation", tag=HEUTE + timedelta(days=2), quelle="outlook")]
    ansicht = StartseiteAnsicht(
        tk_fenster, name="Tim", daten_holen=daten, aufgabe_erledigen=lambda i: todos.set_status(i, "erledigt"),
        aktionen={"aufgabe_neu": lambda: aufgerufen.append("neu"),
                  "lernplan_oeffnen": lambda plan: aufgerufen.append(plan.lernplanname),
                  "passwoerter": lambda: aufgerufen.append("tresor"), "postfach": lambda: aufgerufen.append("postfach")},
        mail_eingerichtet=lambda: True, mail_holen=lambda: MailStand(ungelesen=2, neueste=[("Anna", "Hausaufgaben")]),
        extern_verbunden=lambda: True, termine_extern_holen=lambda: extern,
        passwort_stand=lambda: "Tresor gesperrt.", jetzt=lambda: datetime(2026, 12, 10, 9, 30))
    ansicht.aktualisieren()
    alle = texte(ansicht)
    assert "Guten Morgen, Tim" in alle and "Donnerstag, 10. Dezember 2026" in alle and "Mathe-Klausur" in alle
    assert any(t.startswith("Bewerbung") and "fällig seit" in t for t in alle) and "Tresor gesperrt." in alle
    assert "Ø" not in " ".join(alle) and "Noch keine Noten eingetragen" in alle           # keine Beispieldaten
    warte_bis(tk_fenster, lambda: "2 ungelesen" in texte(ansicht) and "Teams · Projekt-Call" in texte(ansicht))
    alle = texte(ansicht)
    assert "Anna – Hausaufgaben" in alle and "1 Termin heute" in alle and "Outlook · Abgabe Präsentation" in alle

    ansicht.aufgaben_haken["1"].toggle()                                              # direkt abhaken
    tk_fenster.update()
    assert todos.status == {"1": "erledigt"} and set(ansicht.aufgaben_haken) == {"2"}
    knoepfe(ansicht.naechstes_karte, "Öffnen")[0].invoke()                            # angefangener Plan zuerst
    knoepfe(ansicht, "Postfach")[0].invoke()                                          # Schnellzugriff
    assert aufgerufen == ["IT-Weg", "postfach"]
    ansicht.destroy()


@pytest.mark.gui
def test_startseite_ohne_daten_und_ohne_konten(tk_fenster):
    from ui.startseite import StartseiteAnsicht
    ansicht = StartseiteAnsicht(tk_fenster, name="", daten_holen=lambda: tu.Tagesuebersicht(heute=HEUTE),
                                aufgabe_erledigen=lambda i: None,
                                aktionen={"aufgabe_neu": lambda: None, "termin_neu": lambda: None},
                                jetzt=lambda: datetime(2026, 12, 10, 19, 0))
    ansicht.aktualisieren()
    alle = texte(ansicht)
    assert "Guten Abend" in alle and "Heute keine Termine." in alle and "Keine offenen Aufgaben." in alle
    assert "Noch nicht eingerichtet." in alle and "Nicht verbunden." in alle and knoepfe(ansicht, "+ Termin")
    ansicht.destroy()


@pytest.mark.gui
def test_kommunikation_nur_mit_recht_des_kontos(tk_fenster):
    from ui.startseite import NICHT_FREIGEGEBEN, StartseiteAnsicht
    abgefragt = []
    ansicht = StartseiteAnsicht(tk_fenster, name="", daten_holen=lambda: tu.Tagesuebersicht(heute=HEUTE),
                                aufgabe_erledigen=lambda i: None, aktionen={"postfach": lambda: None},
                                kommunikation_erlaubt=False, mail_eingerichtet=lambda: True,
                                mail_holen=lambda: abgefragt.append("mail"), extern_verbunden=lambda: True,
                                termine_extern_holen=lambda: abgefragt.append("outlook") or [],
                                jetzt=lambda: datetime(2026, 12, 10, 12, 0))
    ansicht.aktualisieren(extern_erzwingen=True)
    tk_fenster.update()
    assert NICHT_FREIGEGEBEN in texte(ansicht) and abgefragt == []
    assert knoepfe(ansicht, "Postfach") == [] and knoepfe(ansicht, "Postfach öffnen") == []
    ansicht.destroy()
