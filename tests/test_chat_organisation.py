"""F16 Elemente 2–9 – Chat-Organisation (Arbeitsauftrag 11.12.2026, Paket B).

Vorher hatten „zu ToDo hinzufügen“, „Als lernplan umsetzen“, „Anpinnen“, „Favoritisieren“, die Seitenleisten-Einträge
und das Suchfeld der Jarvis-Seite keine Funktion; „Löschen“ war endgültig. Geprüft wird die Logik im bestehenden
Dateiformat (Wegwerfordner) und die Fenster im versteckten Testfenster.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from src.application.services import chat_organisation as co
from src.application.services import chat_speicher


def _chat(wurzel: Path, ordner: str, titel: str, nachrichten=(), **felder) -> Path:
    daten = {"titel": titel, "ordner": ordner, "modell": "gemma4", "favorit": False, "angepinnt": False,
             "direkter_chat": [{"rolle": r, "text": t} for r, t in nachrichten], **felder}
    pfad = chat_speicher.zielpfad(wurzel, ordner, titel)
    chat_speicher.schreiben(pfad, daten)
    return pfad


@pytest.fixture
def wurzel(tmp_path):
    w = tmp_path / "Jarvis_Ordner"
    _chat(w, "Schule", "Photosynthese", [("user", "Erkläre die Photosynthese"), ("assistant", "Pflanzen nutzen Licht …")])
    _chat(w, "Allgemein", "Urlaub", [("user", "Packliste für Italien"), ("assistant", "Sonnencreme, Pass …")], favorit=True)
    _chat(w, "Allgemein", "Mathe", [("user", "Wie löse ich quadratische Gleichungen?")], angepinnt=True)
    return w


def test_uebersichten_ohne_papierkorb(wurzel):
    assert {e.titel for e in co.alle_chats(wurzel)} == {"Photosynthese", "Urlaub", "Mathe"}
    assert [e.titel for e in co.gefiltert(wurzel, "favorit")] == ["Urlaub"]
    assert [e.titel for e in co.gefiltert(wurzel, "angepinnt")] == ["Mathe"]
    with pytest.raises(ValueError):
        co.gefiltert(wurzel, "archiviert")


def test_markieren_aendert_nur_das_feld(wurzel):
    pfad = next(e.pfad for e in co.alle_chats(wurzel) if e.titel == "Photosynthese")
    vorher = json.loads(pfad.read_text(encoding="utf-8"))
    co.markieren(pfad, "favorit", True)
    nachher = json.loads(pfad.read_text(encoding="utf-8"))
    assert nachher == {**vorher, "favorit": True}
    co.markieren(pfad, "favorit", False)
    assert json.loads(pfad.read_text(encoding="utf-8")) == vorher


def test_papierkorb_hin_und_zurueck_ueberschreibt_nie(wurzel):
    pfad = next(e.pfad for e in co.alle_chats(wurzel) if e.titel == "Urlaub")
    original = json.loads(pfad.read_text(encoding="utf-8"))
    im_korb = co.in_papierkorb(pfad, wurzel)
    assert not pfad.exists() and im_korb.parent.name == co.PAPIERKORB
    assert "Urlaub" not in {e.titel for e in co.alle_chats(wurzel)}          # nicht mehr in Listen und Suche
    eintrag = co.alle_chats(wurzel, papierkorb=True)[0]
    assert (eintrag.titel, eintrag.herkunft) == ("Urlaub", "Allgemein") and eintrag.geloescht_am

    _chat(wurzel, "Allgemein", "Urlaub", [("user", "ein ANDERER Chat mit gleichem Titel")])
    zurueck = co.wiederherstellen(im_korb, wurzel)
    assert zurueck.name == "Urlaub (2).json" and zurueck.parent.name == "Allgemein"
    assert json.loads(zurueck.read_text(encoding="utf-8")) == original           # Herkunft/Zeitpunkt wieder entfernt
    anderer = json.loads((wurzel / "Allgemein" / "Urlaub.json").read_text(encoding="utf-8"))
    assert anderer["direkter_chat"][0]["text"] == "ein ANDERER Chat mit gleichem Titel"
    assert co.alle_chats(wurzel, papierkorb=True) == []


def test_endgueltig_nur_im_papierkorb(wurzel):
    pfad = next(e.pfad for e in co.alle_chats(wurzel) if e.titel == "Mathe")
    with pytest.raises(PermissionError):
        co.endgueltig_loeschen(pfad, wurzel)
    assert pfad.exists()
    im_korb = co.in_papierkorb(pfad, wurzel)
    with pytest.raises(ValueError):
        co.in_papierkorb(im_korb, wurzel)
    co.endgueltig_loeschen(im_korb, wurzel)
    assert not im_korb.exists()


def test_wiederherstellen_ohne_herkunft_landet_in_allgemein(wurzel):
    korb = wurzel / co.PAPIERKORB
    chat_speicher.schreiben(korb / "Alt.json", {"titel": "Alt", "direkter_chat": []})
    assert co.wiederherstellen(korb / "Alt.json", wurzel).parent.name == "Allgemein"
    with pytest.raises(ValueError):
        co.wiederherstellen(wurzel / "Allgemein" / "Mathe.json", wurzel)       # nur aus dem Papierkorb


def test_unlesbare_datei_wird_uebersprungen_und_nicht_veraendert(wurzel):
    kaputt = wurzel / "Schule" / "kaputt.json"
    kaputt.write_text("{ nicht json", encoding="utf-8")
    assert "kaputt" not in {e.pfad.stem for e in co.alle_chats(wurzel)}
    assert kaputt.read_text(encoding="utf-8") == "{ nicht json"
    with pytest.raises(FileNotFoundError):
        co.in_papierkorb(kaputt, wurzel)
    assert kaputt.exists()


def test_suche_in_titel_und_nachrichten_mit_auszug(wurzel):
    treffer, teilweise = co.suchen(wurzel, "Sonnencreme")
    assert not teilweise and [t.titel for t in treffer] == ["Urlaub"]
    assert treffer[0].auszug == "Sonnencreme, Pass …"                          # die passende Nachricht
    assert [t.titel for t in co.suchen(wurzel, "photosynthese")[0]] == ["Photosynthese"]
    co.in_papierkorb(next(e.pfad for e in co.alle_chats(wurzel) if e.titel == "Mathe"), wurzel)
    assert co.suchen(wurzel, "quadratische Gleichungen")[0] == []             # Papierkorb wird nicht durchsucht


@pytest.mark.parametrize("markiert, erwartet", [
    ("", "Wie löse ich quadratische Gleichungen?"),                            # letzte eigene Nachricht
    ("  Jarvis: Formel auswendig lernen\nzweite Zeile ", "Formel auswendig lernen"),
    ("x" * 200, "x" * 119 + "…"),
])
def test_todo_vorschlag(markiert, erwartet):
    meta = {"direkter_chat": [{"rolle": "user", "text": "Hallo"}, {"rolle": "assistant", "text": "Hi"},
                              {"rolle": "user", "text": "Wie löse ich quadratische Gleichungen?"}]}
    assert co.todo_vorschlag(meta, markiert) == erwartet
    assert co.todo_vorschlag({"direkter_chat": []}) == ""


def test_lernplan_aus_chat():
    meta = {"direkter_chat": [{"rolle": "user", "text": "Erkläre die  Photosynthese"},
                              {"rolle": "assistant", "text": "Pflanzen nutzen Licht."}]}
    plan = co.lernplan_aus_chat(meta, "Bio-Lernchat")
    assert plan["name"] == "Bio-Lernchat" and plan["thema"] == "Erkläre die Photosynthese"
    assert plan["notizen"].startswith("Aus dem Jarvis-Chat „Bio-Lernchat“ – Antworten von Jarvis sind ungeprüft.")
    assert "Du: Erkläre die  Photosynthese\n\nJarvis: Pflanzen nutzen Licht." in plan["notizen"]
    assert co.lernplan_aus_chat({"direkter_chat": []}, "x") is None
    assert co.lernplan_aus_chat(meta, "  ")["name"] == "Lernplan aus Jarvis-Chat"


def test_reservierter_name():
    assert co.ist_reserviert("_papierkorb ") and not co.ist_reserviert("Papierkorb")


# ------------------------------------------------------------------ Fenster (verstecktes Testfenster)
@pytest.mark.gui
def test_fenster_liste_papierkorb_und_todo_dialog(tk_fenster, wurzel):
    pytest.importorskip("customtkinter")
    from ui.chat_organisation import ChatListe, ToDoAusChat

    geoeffnet = []
    liste = ChatListe(tk_fenster, "Favoriten", lambda: co.gefiltert(wurzel, "favorit"), oeffnen=geoeffnet.append)
    tk_fenster.update()
    assert len(liste.liste.winfo_children()) == 1
    liste.oeffnen(co.gefiltert(wurzel, "favorit")[0].pfad)
    assert [p.stem for p in geoeffnet] == ["Urlaub"]

    co.in_papierkorb(next(e.pfad for e in co.alle_chats(wurzel) if e.titel == "Mathe"), wurzel)
    antworten = iter([False, True])
    korb = ChatListe(tk_fenster, "Papierkorb", lambda: co.alle_chats(wurzel, papierkorb=True), oeffnen=geoeffnet.append,
                     wurzel=wurzel, papierkorb=True, bestaetigen=lambda *_: next(antworten))
    pfad = co.alle_chats(wurzel, papierkorb=True)[0].pfad
    assert korb.endgueltig_loeschen(pfad, "Mathe") is False and pfad.exists()      # abgelehnt → bleibt
    ziel = korb.wiederherstellen(pfad)
    assert ziel is not None and ziel.parent.name == "Allgemein" and "wieder im Ordner" in korb.hinweis.cget("text")
    korb.destroy()

    angelegt = []
    dialog = ToDoAusChat(tk_fenster, "Formel lernen", "Aus dem Jarvis-Chat „Mathe“",
                         lambda *werte: angelegt.append(werte) or None,
                         lambda text: date(2026, 12, 14) if text == "Montag" else None)
    dialog.faellig.insert(0, "irgendwann")
    assert dialog.speichern() is False and "nicht verstanden" in dialog.fehler.cget("text") and not angelegt
    dialog.faellig.delete(0, "end")
    dialog.faellig.insert(0, "Montag")
    assert dialog.speichern() is True
    assert angelegt == [("Formel lernen", "2026-12-14", "Aus dem Jarvis-Chat „Mathe“")]
