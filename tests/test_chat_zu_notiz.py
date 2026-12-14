"""F16 „Zu Notizen hinzufügen“ (Jarvis-Chat → klassische Notiz) – Logik mit Wegwerf-Datenbank.

Der Ablauf über den echten Knopf in der laufenden App steht in ``test_jarvis_ablaeufe.py``.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from src.application.services.note_service import NoteService
from src.infrastructure.database.repository import DatabaseManager
from ui.notizen import (
    CHAT_ORDNER,
    CHAT_TAG,
    chat_schon_als_notiz,
    chat_verlauf_text,
    leere_meta,
    notiz_aus_chat,
    notiz_speichern,
    notizen_fuer_liste,
)

ZEIT = datetime(2026, 11, 18, 12, 30)


def _chat(titel="Photosynthese", *nachrichten):
    nachrichten = nachrichten or (("user", "Was ist Photosynthese?"), ("assistant", "Pflanzen bauen mit Licht Zucker auf."))
    return {"titel": titel, "ordner": "Allgemein", "direkter_chat": [{"rolle": r, "text": t} for r, t in nachrichten]}


@pytest.fixture
def dienst(tmp_path, monkeypatch):
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield NoteService()
    DatabaseManager.reset()


def _uebernehmen(dienst, vorschlag) -> str:
    """Wie ``chat_zu_notiz`` im Hauptskript: neue Notiz im vorgeschlagenen Ordner mit Tag."""
    meta = leere_meta()
    meta["ordner"] = vorschlag["ordner"]
    return notiz_speichern(dienst, meta, vorschlag["titel"], vorschlag["inhalt"], tags=vorschlag["tags"])


@pytest.mark.parametrize("verlauf", [[], [{"rolle": "user", "text": "   "}, {"rolle": "assistant", "text": ""}]])
def test_leerer_chat_ergibt_keine_notiz(verlauf):
    assert notiz_aus_chat({"titel": "Leer", "direkter_chat": verlauf}) is None


def test_notiz_enthaelt_kopf_verlauf_tag_und_ordner():
    vorschlag = notiz_aus_chat(_chat(), datum=ZEIT)
    assert (vorschlag["titel"], vorschlag["ordner"], vorschlag["tags"]) == ("Photosynthese", CHAT_ORDNER, CHAT_TAG)
    kopf, verlauf = vorschlag["inhalt"].split("\n\n", 1)
    assert kopf.startswith("Aus Jarvis-Chat „Photosynthese“ übernommen am 18.11.2026 12:30.")
    assert "ungeprüft" in kopf                              # Modellantworten sind nicht faktengeprüft
    assert verlauf == "Du: Was ist Photosynthese?\n\nJarvis: Pflanzen bauen mit Licht Zucker auf."
    assert verlauf == vorschlag["verlauf"] == chat_verlauf_text(_chat())


def test_reihenfolge_bleibt_und_leere_eintraege_entfallen():
    chat = _chat("T", ("user", "eins"), ("assistant", ""), ("assistant", "zwei"), ("user", " drei "))
    assert chat_verlauf_text(chat) == "Du: eins\n\nJarvis: zwei\n\nDu: drei"


@pytest.mark.parametrize("titel", ["", "   ", "Ohne Titel", None])
def test_ohne_titel_dient_die_erste_frage_als_titel(titel):
    lang = "Erkläre mir bitte ausführlich die Ursachen des Ersten Weltkriegs und ihre Folgen"
    vorschlag = notiz_aus_chat(_chat(titel, ("assistant", "Hallo!"), ("user", lang)))
    assert vorschlag["titel"] == lang[:60].rstrip() + "…" and len(vorschlag["titel"]) <= 61
    assert notiz_aus_chat(_chat(titel, ("user", "Kurz?")))["titel"] == "Kurz?"
    assert notiz_aus_chat(_chat(titel, ("user", "Zwei\n  Zeilen\tFrage")))["titel"] == "Zwei Zeilen Frage"
    assert notiz_aus_chat(_chat(titel, ("assistant", "Nur Jarvis")))["titel"] == "Jarvis-Chat"


def test_uebernahme_legt_echte_notiz_an_und_verhindert_doppel(dienst):
    vorschlag = notiz_aus_chat(_chat(), datum=ZEIT)
    assert not chat_schon_als_notiz(dienst, vorschlag)
    note_id = _uebernehmen(dienst, vorschlag)
    notiz = dienst.get_note(note_id)
    assert (notiz.titel, notiz.ordner, notiz.tags, notiz.inhalt) == ("Photosynthese", "Jarvis", "jarvis", vorschlag["inhalt"])
    assert note_id in [nid for nid, _ in notizen_fuer_liste(dienst)]          # erscheint in den normalen Listen
    # Derselbe Chat später noch einmal (anderer Zeitstempel im Kopf) → Doppel erkannt
    assert chat_schon_als_notiz(dienst, notiz_aus_chat(_chat(), datum=datetime(2026, 11, 19, 8, 0)))
    # Weitergeführter Chat = neuer Inhalt → eigene neue Notiz erlaubt; die alte bleibt unverändert
    weiter = notiz_aus_chat(_chat("Photosynthese", ("user", "Was ist Photosynthese?"),
                                  ("assistant", "Pflanzen bauen mit Licht Zucker auf."), ("user", "Und Chlorophyll?")))
    assert not chat_schon_als_notiz(dienst, weiter)


def test_notiz_im_papierkorb_zaehlt_nicht_als_doppel(dienst):
    vorschlag = notiz_aus_chat(_chat())
    note_id = _uebernehmen(dienst, vorschlag)
    dienst.in_papierkorb(note_id)                                                 # „Löschen“ der Oberfläche
    assert dienst.get_all_notes(papierkorb=True) and not chat_schon_als_notiz(dienst, vorschlag)
