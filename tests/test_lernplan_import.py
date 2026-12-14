"""E37 F3 (12.12.2026): Strukturierte Lernpläne importieren (für jedes Konto gleich, inhaltlich neutral).

Mit einem ERFUNDENEN Testplan – persönliche Inhalte gehören nie in Tests oder Code. Geprüft: Aufbau und Grenzen,
Import als neuer Plan (nie über einen bestehenden), Videos/Playlists je Modul, andere Links als Ressourcen-Schritte,
doppelte Videos, Gliederung mit nachvollziehbarem Stand.
"""
from __future__ import annotations

import copy
import json
import uuid

import pytest

from src.application.services import lernplan_import as L

PLAN = {
    "format": "DLive-Lernplan", "version": 1, "name": "Testplan Netzwerke", "fach": "Informatik",
    "beschreibung": "Erfundener Plan für Tests.", "quellen": ["Testquelle"], "hinweise": ["Nur ein Test."],
    "module": [
        {"id": "a1", "titel": "Grundlagen", "zeitraum": "Woche 1", "ziele": ["Bits verstehen"], "voraussetzungen": [],
         "warum": "Weil.", "schritte": [{"text": "Binär rechnen", "art": "thema"}, {"text": "Übungsblatt", "art": "praxis"}],
         "videos": [{"titel": "Bits", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "meta": "Kanal A · 10 Min",
                     "aufgabe": "Zahlen umrechnen", "herkunft": "Test", "geprueft": "2026-12-12", "verfuegbar": True}]},
        {"id": "a2", "titel": "Netze", "zeitraum": "Woche 2", "ziele": [], "voraussetzungen": ["a1"], "warum": "",
         "schritte": [{"text": "Subnetting", "art": "thema"}],
         "videos": [{"titel": "Kurs-Playlist", "url": "https://www.youtube.com/playlist?list=PLtest123", "meta": "Kanal B",
                     "aufgabe": "", "herkunft": "Test", "geprueft": "", "verfuegbar": None},
                    {"titel": "Bits nochmal", "url": "https://youtu.be/aaaaaaaaaaa", "meta": "", "aufgabe": "Kapitel 2",
                     "herkunft": "Test", "geprueft": "", "verfuegbar": None},
                    {"titel": "Übungsplattform", "url": "https://example.org/labs", "meta": "Labore", "aufgabe": "",
                     "herkunft": "Test", "geprueft": "2026-12-12", "verfuegbar": True},
                    {"titel": "Weg", "url": "https://www.youtube.com/watch?v=bbbbbbbbbbb", "meta": "", "aufgabe": "",
                     "herkunft": "Test", "geprueft": "2026-12-12", "verfuegbar": False}]},
    ],
}


@pytest.fixture
def datenordner(tmp_path, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    return tmp_path


def test_gueltiger_plan_und_bereinigung():
    sauber = L.pruefen(copy.deepcopy(PLAN))
    assert [m["id"] for m in sauber["module"]] == ["a1", "a2"] and sauber["module"][1]["voraussetzungen"] == ["a1"]


@pytest.mark.parametrize("aendern, meldung", [
    (lambda p: p.update(format="Etwas"), "keine DLive-Lernplan-Datei"),
    (lambda p: p.update(version=2), "andere Version"),
    (lambda p: p.update(name=" "), "„name“ fehlt"),
    (lambda p: p["module"][1].update(id="a1"), "ungültig oder doppelt"),
    (lambda p: p["module"][1].update(voraussetzungen=["zz"]), "unbekannte Voraussetzung"),
    (lambda p: p["module"][0]["videos"][0].update(url="javascript:alert(1)"), "keine gültige Web-Adresse"),
    (lambda p: p["module"][0]["schritte"][0].update(art="geheim"), "unbekannte Art"),
    (lambda p: p["module"][0]["schritte"][0].update(text="x" * 600), "zu lang"),
    (lambda p: p.update(module=[]), "keine Module"),
])
def test_ungueltige_dateien_werden_abgelehnt(aendern, meldung):
    plan = copy.deepcopy(PLAN)
    aendern(plan)
    with pytest.raises(L.LernplanImportFehler, match=meldung):
        L.pruefen(plan)


def test_lesen_meldet_verstaendlich(tmp_path):
    with pytest.raises(L.LernplanImportFehler, match="nicht gefunden"):
        L.lesen(tmp_path / "fehlt.json")
    kaputt = tmp_path / "kaputt.json"
    kaputt.write_text("{kein json", encoding="utf-8")
    with pytest.raises(L.LernplanImportFehler, match="nicht lesbar"):
        L.lesen(kaputt)


def test_import_legt_neuen_plan_mit_videos_und_ressourcen_an(datenordner, monkeypatch):
    from Lernvideo_Modul import video_store
    plan_ordner = datenordner / "Lernplan_Ordner"
    plan_ordner.mkdir()
    vorhanden = plan_ordner / "feste-id.json"
    vorhanden.write_text('{"typ": "lernplan", "id": "feste-id"}', encoding="utf-8")
    echt, folge = uuid.uuid4, [uuid.UUID(int=0), uuid.UUID(int=1)]
    monkeypatch.setattr(L.uuid, "uuid4", lambda: folge.pop(0) if folge else echt())
    (plan_ordner / f"{uuid.UUID(int=0).hex}.json").write_text("{}", encoding="utf-8")   # Kollision → neue ID

    karte = L.importieren(copy.deepcopy(PLAN), plan_ordner)
    assert karte["id"] == uuid.UUID(int=1).hex and vorhanden.read_text(encoding="utf-8").startswith('{"typ"')
    gespeichert = json.loads((plan_ordner / f"{karte['id']}.json").read_text(encoding="utf-8"))
    assert gespeichert["lernplanname"] == "Testplan Netzwerke" and [m["id"] for m in gespeichert["module"]] == ["a1", "a2"]
    texte = [(s["modul"], s["art"], s["text"]) for s in gespeichert["schritte"]]
    assert ("a1", "thema", "Binär rechnen") in texte and ("a2", "ressource", "Übungsplattform (Labore)") in texte
    assert any(m == "a2" and "Video steht bei a1" in t for m, _a, t in texte)          # Doppel nur einmal als Video
    ressource = next(s for s in gespeichert["schritte"] if s["art"] == "ressource")
    assert ressource["url"] == "https://example.org/labs" and "Quellen: Testquelle" in gespeichert["notizen"]

    videos = video_store.lade_videodaten(karte["id"])
    assert [a.name for a in videos.sections] == ["a1 · Grundlagen", "a2 · Netze"]
    arten = {v.title: (v.art, v.youtube_video_id) for v in videos.videos}
    assert arten["Bits"] == ("video", "aaaaaaaaaaa") and arten["Kurs-Playlist"] == ("playlist", "PLtest123")
    assert "Praxis: Zahlen umrechnen" in next(v for v in videos.videos if v.title == "Bits").description
    assert "NICHT verfügbar" in next(v for v in videos.videos if v.title == "Weg").description


def test_gliederung_bewertet_nachvollziehbar():
    module = [{"id": "a1", "voraussetzungen": []}, {"id": "a2", "voraussetzungen": ["a1"]},
              {"id": "a3", "voraussetzungen": []}]
    schritte = [{"modul": "a1", "erledigt": True}, {"modul": "a1", "erledigt": False}, {"modul": "a2", "erledigt": False},
                {"modul": "a3", "erledigt": False}, {"text": "eigener Schritt", "erledigt": False}]
    gruppen = L.module_gliedern(module, schritte)
    assert [(g["modul"]["id"], g["status"], g["erledigt"], g["gesamt"]) for g in gruppen] == [
        ("a1", "läuft", 1, 2), ("a2", "Voraussetzungen offen", 0, 1), ("a3", "bereit", 0, 1), ("", "", 0, 1)]
    assert gruppen[1]["voraussetzungen_offen"] == ["a1"]
    schritte[1]["erledigt"] = True
    gruppen = L.module_gliedern(module, schritte)
    assert gruppen[0]["status"] == "erledigt" and gruppen[1]["status"] == "bereit"
