"""F17: Jarvis-Chats sicher speichern – kein Überschreiben fremder Chats, bereinigte Namen, atomares Schreiben.

Nur Wegwerf-Ordner (tmp_path); vorhandene Chat-Dateien werden byte-genau auf Unversehrtheit geprüft.
"""
from __future__ import annotations

import json

from src.application.services.chat_speicher import schreiben, sicherer_name, zielpfad


def _chat(pfad, titel, text="hallo"):
    schreiben(pfad, {"titel": titel, "ordner": pfad.parent.name, "direkter_chat": [{"rolle": "user", "text": text}]})
    return pfad.read_bytes()


def test_neuer_chat_mit_vorhandenem_titel_ueberschreibt_nichts(tmp_path):
    vorhanden = tmp_path / "Allgemein" / "Mathe.json"
    vorher = _chat(vorhanden, "Mathe", "alter Chat")
    ziel = zielpfad(tmp_path, "Allgemein", "Mathe", aktuelle_datei=None)          # neuer, ungespeicherter Chat
    assert ziel.name == "Mathe (2).json"
    _chat(ziel, "Mathe", "neuer Chat")
    assert vorhanden.read_bytes() == vorher                                         # alter Chat unverändert
    assert zielpfad(tmp_path, "Allgemein", "Mathe").name == "Mathe (3).json"


def test_geoeffneter_chat_wird_an_seiner_stelle_aktualisiert(tmp_path):
    erster = tmp_path / "Allgemein" / "Mathe.json"
    zweiter = tmp_path / "Allgemein" / "Mathe (2).json"
    _chat(erster, "Mathe")
    _chat(zweiter, "Mathe")
    assert zielpfad(tmp_path, "Allgemein", "Mathe", aktuelle_datei=erster) == erster
    assert zielpfad(tmp_path, "Allgemein", "Mathe", aktuelle_datei=zweiter) == zweiter   # bleibt „(2)“
    erster.unlink()                                                                  # auch wenn „Mathe.json“ fehlt:
    assert zielpfad(tmp_path, "Allgemein", "Mathe", aktuelle_datei=zweiter) == zweiter   # keine zweite Kopie


def test_verschieben_in_ordner_mit_gleichnamigem_chat_ueberschreibt_nichts(tmp_path):
    quelle = tmp_path / "Allgemein" / "Notiz.json"
    belegt = tmp_path / "Schule" / "Notiz.json"
    _chat(quelle, "Notiz")
    vorher = _chat(belegt, "Notiz", "anderer Chat")
    ziel = zielpfad(tmp_path, "Schule", "Notiz", aktuelle_datei=quelle)
    assert ziel == tmp_path / "Schule" / "Notiz (2).json" and belegt.read_bytes() == vorher


def test_titel_und_ordner_werden_bereinigt_und_bleiben_im_chat_ordner(tmp_path):
    assert sicherer_name("a/b\\c:d*e?f\"g<h>i|j") == "a_b_c_d_e_f_g_h_i_j"
    assert sicherer_name("   ") == "Ohne Titel" and sicherer_name("..") == "Ohne Titel"
    assert sicherer_name("con") == "_con" and sicherer_name("LPT1.txt") == "_LPT1.txt"
    assert len(sicherer_name("x" * 500)) == 120
    for ordner in ("..", "../..", "", "a/../../b", "C:\\Windows"):
        ziel = zielpfad(tmp_path, ordner, "Titel")
        assert ziel.resolve().parent.parent == tmp_path.resolve(), (ordner, ziel)   # immer <wurzel>/<ordner>/…
    assert zielpfad(tmp_path, "Allgemein", "../../geheim").name == "_.._geheim.json"   # Pfadzeichen entschärft


def test_schreiben_ist_atomar_und_hinterlaesst_keine_temp_dateien(tmp_path):
    ziel = tmp_path / "Allgemein" / "Chat.json"
    _chat(ziel, "Chat", "Version 1")
    schreiben(ziel, {"titel": "Chat", "direkter_chat": [{"rolle": "user", "text": "Version 2"}]})
    assert json.loads(ziel.read_text(encoding="utf-8"))["direkter_chat"][0]["text"] == "Version 2"
    assert sorted(p.name for p in ziel.parent.iterdir()) == ["Chat.json"]
