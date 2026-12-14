"""Notizen v2 in der Oberfläche – echte Tests (Wegwerf-Datenbank, echtes verstecktes Tk-Fenster).

Geprüft wird das Verhalten, das die Oberfläche auslöst: Speichern aller Felder (auch Anheften/Favorit, die
vorher verloren gingen), Papierkorb statt endgültigem Löschen, Wiederherstellen, endgültiges Löschen nur
bewusst und nur aus dem Papierkorb, Leeren, Archiv getrennt von den normalen Listen, Suche mit Tags,
Kategorie-Auswahl und die Übernahme des alten Datei-Papierkorbs (Dateien bleiben unangetastet).
"""
from __future__ import annotations

import json

import pytest

from src.application.services.note_service import NoteDTO, NoteService
from src.infrastructure.database.repository import DatabaseManager
from ui.notizen import (
    ABBRECHEN,
    KEINE_KATEGORIE,
    SPEICHERN,
    VERWERFEN,
    NotizenPapierkorb,
    UngespeichertDialog,
    archiv_umschalten,
    kategorie_aus_auswahl,
    kategorie_auswahlwerte,
    kategorie_fuer_auswahl,
    leere_meta,
    meta_aus_notiz,
    notiz_speichern,
    notizen_fuer_liste,
    passt_zur_suche,
    ungespeicherte_aenderungen,
)


@pytest.fixture
def dienst(tmp_path, monkeypatch):
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield NoteService()
    DatabaseManager.reset()


# ------------------------------------------------------------------ Logik (ohne Fenster)
def test_speichern_schreibt_alle_felder_auch_anheften_und_favorit(dienst):
    meta = leere_meta()
    meta.update(angepinnt=True, favorit=True, ordner="Schule\\Geschichte")
    note_id = notiz_speichern(dienst, meta, "Industrialisierung", "Text", tags="#Geschichte, abi", kategorie="Lernen")
    notiz = dienst.get_note(note_id)
    assert (notiz.angepinnt, notiz.favorit, notiz.tags, notiz.kategorie, notiz.ordner) == (
        True, True, "geschichte, abi", "Lernen", "Schule/Geschichte")
    meta["favorit"] = False                                            # vorher ging dieser Wechsel beim Speichern verloren
    notiz_speichern(dienst, meta, "Industrialisierung", "Text 2", tags="geschichte", kategorie="Lernen")
    notiz = dienst.get_note(note_id)
    assert notiz.favorit is False and notiz.angepinnt is True and notiz.inhalt == "Text 2"
    assert meta_aus_notiz(notiz)["tags"] == "geschichte" and meta["id"] == note_id


def test_leerer_titel_wird_ohne_titel(dienst):
    note_id = notiz_speichern(dienst, leere_meta(), "   ", "nur Inhalt")
    assert dienst.get_note(note_id).titel == "Ohne Titel"


def test_archiv_blendet_aus_und_holt_zurueck(dienst):
    meta = leere_meta()
    note_id = notiz_speichern(dienst, meta, "Alt", "x")
    sichtbar = notiz_speichern(dienst, leere_meta(), "Neu", "y")
    assert archiv_umschalten(dienst, meta) is True
    assert [i for i, _ in notizen_fuer_liste(dienst)] == [sichtbar]                  # normale Listen ohne Archiv
    assert [i for i, _ in notizen_fuer_liste(dienst, nur_archiv=True)] == [note_id]  # Archiv-Ansicht nur Archiv
    assert dienst.get_note(note_id).archiviert is True
    assert archiv_umschalten(dienst, meta) is False
    assert {i for i, _ in notizen_fuer_liste(dienst)} == {note_id, sichtbar}
    assert notizen_fuer_liste(dienst, nur_archiv=True) == []


def test_papierkorb_erscheint_in_keiner_liste(dienst):
    weg = dienst.add_note(NoteDTO(titel="Weg"))
    archiviert = dienst.add_note(NoteDTO(titel="Archiv", archiviert=True))
    dienst.in_papierkorb(weg)
    dienst.in_papierkorb(archiviert)
    assert notizen_fuer_liste(dienst) == [] and notizen_fuer_liste(dienst, nur_archiv=True) == []


def test_suche_findet_titel_inhalt_und_tags():
    daten = {"titel": "Industrialisierung", "inhalt": "Soziale Frage", "tags": "geschichte, abi"}
    assert passt_zur_suche(daten, "industrial") and passt_zur_suche(daten, "SOZIALE")
    assert passt_zur_suche(daten, "abi") and passt_zur_suche(daten, "#Geschichte")
    assert not passt_zur_suche(daten, "mathe") and not passt_zur_suche(daten, "   ")


def test_kategorie_auswahl_bleibt_verlustfrei():
    assert kategorie_auswahlwerte()[0] == KEINE_KATEGORIE and "Lernen" in kategorie_auswahlwerte()
    assert kategorie_aus_auswahl(KEINE_KATEGORIE) == "" and kategorie_aus_auswahl("Idee") == "Idee"
    assert kategorie_fuer_auswahl("") == KEINE_KATEGORIE
    assert kategorie_fuer_auswahl("Eigene") == "Eigene" and kategorie_aus_auswahl("Eigene") == "Eigene"


def test_ungespeicherte_aenderungen_werden_erkannt(dienst):
    """F12: Grundlage der Rückfrage Speichern / Verwerfen / Abbrechen."""
    assert not ungespeicherte_aenderungen(leere_meta(), "", "\n", "", "")                  # leerer neuer Editor
    assert ungespeicherte_aenderungen(leere_meta(), "", "Entwurf", "", "")                   # neue Notiz mit Text
    meta = leere_meta()
    notiz_speichern(dienst, meta, "Titel", "Inhalt", tags="#Schule", kategorie="Lernen")
    assert not ungespeicherte_aenderungen(meta, "Titel", "Inhalt\n", "schule", "Lernen")     # = gespeicherter Stand
    assert ungespeicherte_aenderungen(meta, "Titel", "Inhalt geändert", "schule", "Lernen")
    assert ungespeicherte_aenderungen(meta, "Neuer Titel", "Inhalt", "schule", "Lernen")
    assert ungespeicherte_aenderungen(meta, "Titel", "Inhalt", "schule, abi", "Lernen")
    assert ungespeicherte_aenderungen(meta, "Titel", "Inhalt", "schule", "")
    leer = leere_meta()
    notiz_speichern(dienst, leer, "", "x")                                                   # gespeichert als „Ohne Titel“
    assert not ungespeicherte_aenderungen(leer, "", "x", "", "")


@pytest.mark.gui
@pytest.mark.parametrize("knopf, erwartet", [("speichern_knopf", SPEICHERN), ("verwerfen_knopf", VERWERFEN),
                                              ("abbrechen_knopf", ABBRECHEN)])
def test_rueckfrage_hat_genau_drei_moeglichkeiten(tk_fenster, knopf, erwartet):
    dialog = UngespeichertDialog(tk_fenster, "Entwurf")
    assert {b.cget("text") for b in (dialog.speichern_knopf, dialog.verwerfen_knopf, dialog.abbrechen_knopf)} == {
        "Speichern", "Verwerfen", "Abbrechen"}
    getattr(dialog, knopf).invoke()
    assert dialog.ergebnis == erwartet and not dialog.winfo_exists()


@pytest.mark.gui
def test_rueckfrage_schliessen_gilt_als_abbrechen(tk_fenster):
    dialog = UngespeichertDialog(tk_fenster, "Entwurf")
    dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))                                      # wie Klick aufs Fenster-X
    assert dialog.ergebnis == ABBRECHEN


# ------------------------------------------------------------------ Papierkorb-Fenster (echtes Tk)
@pytest.mark.gui
def test_papierkorb_wiederherstellen_und_endgueltig_loeschen_nur_bewusst(dienst, tk_fenster):
    behalten = dienst.add_note(NoteDTO(titel="Behalten", inhalt="a"))
    weg = dienst.add_note(NoteDTO(titel="Weg", inhalt="b"))
    aktiv = dienst.add_note(NoteDTO(titel="Aktiv", inhalt="c"))
    dienst.in_papierkorb(behalten)
    dienst.in_papierkorb(weg)
    antworten = iter([False, True])
    aenderungen = []
    fenster = NotizenPapierkorb(tk_fenster, dienst, bestaetigen=lambda titel, text: next(antworten),
                                nach_aenderung=lambda: aenderungen.append(1), zeilenfarbe="#326237", textfarbe="white")
    try:
        assert {n.titel for n in fenster.eintraege()} == {"Behalten", "Weg"}
        fenster.wiederherstellen(behalten)
        assert dienst.get_note(behalten).im_papierkorb is False and len(aenderungen) == 1
        assert fenster.endgueltig_loeschen(weg, "Weg") is False            # Rückfrage verneint → nichts gelöscht
        assert dienst.get_note(weg) is not None
        assert fenster.endgueltig_loeschen(aktiv, "Aktiv") is False        # nicht im Papierkorb → nie endgültig löschen
        assert fenster.endgueltig_loeschen(weg, "Weg") is True             # bestätigt → endgültig weg
        assert dienst.get_note(weg) is None and dienst.get_note(aktiv) is not None
    finally:
        fenster.destroy()


@pytest.mark.gui
def test_papierkorb_leeren_fragt_und_loescht_nur_den_papierkorb(dienst, tk_fenster):
    for titel in ("a", "b"):
        dienst.in_papierkorb(dienst.add_note(NoteDTO(titel=titel)))
    bleibt = dienst.add_note(NoteDTO(titel="bleibt"))
    nein = NotizenPapierkorb(tk_fenster, dienst, bestaetigen=lambda *a: False)
    try:
        assert nein.leeren() == 0 and len(nein.eintraege()) == 2
    finally:
        nein.destroy()
    ja = NotizenPapierkorb(tk_fenster, dienst, bestaetigen=lambda *a: True)
    try:
        assert ja.leeren() == 2 and ja.eintraege() == []
        assert ja.leeren_knopf.cget("state") == "disabled"
    finally:
        ja.destroy()
    assert dienst.get_note(bleibt) is not None


@pytest.mark.gui
def test_alter_datei_papierkorb_wird_angezeigt_und_bleibt_unangetastet(dienst, tk_fenster, tmp_path):
    alt = tmp_path / "Notizen_Papierkorb"
    alt.mkdir()
    datei = alt / "Alte Notiz.text"
    datei.write_text(json.dumps({"titel": "Alte Notiz", "inhalt": "von früher", "ordner": "Schule"}), encoding="utf-8")
    (alt / "kaputt.text").write_text("{kein json", encoding="utf-8")         # beschädigte Datei: übersprungen
    vorher = datei.read_bytes()
    fenster = NotizenPapierkorb(tk_fenster, dienst, alter_papierkorb=alt, bestaetigen=lambda *a: True)
    try:
        assert fenster.uebernommen == 1
        assert [n.titel for n in fenster.eintraege()] == ["Alte Notiz"]
        assert "aus dem alten Datei-Papierkorb übernommen" in fenster.hinweis.cget("text")
    finally:
        fenster.destroy()
    assert datei.read_bytes() == vorher and (alt / "kaputt.text").exists()
    zweites = NotizenPapierkorb(tk_fenster, dienst, alter_papierkorb=alt)        # zweites Öffnen: keine Dubletten
    try:
        assert zweites.uebernommen == 0 and len(zweites.eintraege()) == 1
    finally:
        zweites.destroy()


@pytest.mark.gui
def test_fehlender_alter_papierkorb_wird_nicht_angelegt(dienst, tk_fenster, tmp_path):
    """Vorher legte das Papierkorb-Fenster den Ordner ``Notizen_Papierkorb`` bei jedem Öffnen an."""
    fehlt = tmp_path / "Notizen_Papierkorb"
    fenster = NotizenPapierkorb(tk_fenster, dienst, alter_papierkorb=fehlt)
    try:
        assert fenster.uebernommen == 0 and fenster.eintraege() == []
        assert fenster.leeren_knopf.cget("state") == "disabled"
    finally:
        fenster.destroy()
    assert not fehlt.exists()
