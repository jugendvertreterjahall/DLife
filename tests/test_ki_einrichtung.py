"""E41 – KI einrichten: Laufzeit erkennen, Hardware einstufen, Modelle nur auf Wunsch installieren."""
from __future__ import annotations

import socket
import threading
from pathlib import Path

import pytest

from src.infrastructure.ai import modellkatalog as kat
from src.infrastructure.ai import ollama_einrichtung as oe
from src.infrastructure.ai.ollama_client import OllamaClient
from src.infrastructure.ai.rechner_profil import (
    Grafik,
    RechnerProfil,
    ist_dediziert,
    speicher_frei_gb,
)
from tests.ollama_attrappe import OllamaAttrappe


def _freier_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _installieren(client, name, installierte=()):
    ende, meldungen = threading.Event(), []
    stand: list = []
    auftrag = oe.ModellInstallation(client, name, installierte, bei_fortschritt=lambda f: stand.append(f.anteil),
                                    bei_ende=lambda art, text: (meldungen.append((art, text)), ende.set()))
    return auftrag, ende, meldungen, stand


# --------------------------------------------------------------------------- Laufzeit
def test_laufzeit_erkannt_mit_modellen():
    with OllamaAttrappe(modelle=("llama3.2:3b",)) as ollama:
        status = oe.status_pruefen(OllamaClient(base_url=ollama.url), lambda: None)
    assert status.laeuft and status.bereit and status.version == "0.40.22"
    assert status.modelle == ("llama3.2:3b",)
    assert "läuft" in status.kurztext()
    assert not ollama.pulls                                   # Prüfen lädt nie etwas herunter


def test_laufzeit_installiert_aber_aus(tmp_path):
    programm = tmp_path / "ollama.exe"
    programm.write_bytes(b"")
    client = OllamaClient(base_url=f"http://127.0.0.1:{_freier_port()}")
    status = oe.status_pruefen(client, lambda: programm)
    assert status.installiert and not status.laeuft
    assert status.kurztext() == "Ollama ist installiert, läuft aber gerade nicht"


def test_laufzeit_fehlt():
    status = oe.status_pruefen(OllamaClient(base_url=f"http://127.0.0.1:{_freier_port()}"), lambda: None)
    assert not status.installiert and not status.laeuft
    assert status.kurztext() == "Ollama ist nicht installiert"


def test_laufzeit_ohne_modell():
    with OllamaAttrappe(modelle=()) as ollama:
        status = oe.status_pruefen(OllamaClient(base_url=ollama.url), lambda: None)
    assert status.laeuft and not status.bereit
    assert "noch kein Modell" in status.kurztext()


# --------------------------------------------------------------------------- Installation
def test_installation_mit_fortschritt():
    with OllamaAttrappe(modelle=()) as ollama:
        client = OllamaClient(base_url=ollama.url)
        auftrag, ende, meldungen, stand = _installieren(client, "ok:modell")
        auftrag.starten()
        assert ende.wait(10)
    assert meldungen[0][0] == "fertig"
    assert auftrag.fortschritt.gesamt == 1500 and auftrag.fortschritt.geladen == 1500
    assert stand and stand[-1] == 1.0 and min(stand) < 1.0
    assert ollama.fertig == ["ok:modell"]


def test_abbruch_beendet_den_download():
    with OllamaAttrappe(modelle=()) as ollama:
        client = OllamaClient(base_url=ollama.url)
        auftrag, ende, meldungen, stand = _installieren(client, "langsam:modell")
        auftrag.starten()
        assert ollama.warten(lambda: len(stand) >= 5)
        auftrag.abbrechen()
        assert ende.wait(10)
        assert ollama.warten(lambda: ollama.abgebrochen == ["langsam:modell"])
    assert meldungen[0][0] == "abgebrochen" and "fortsetzt" in meldungen[0][1].replace("setzt dort fort", "fortsetzt")
    assert not ollama.fertig


@pytest.mark.parametrize("name, erwartet", [("fehlt:modell", "gibt es im Ollama-Verzeichnis"),
                                            ("voll:modell", "nicht genug Platz")])
def test_fehler_mit_loesungsvorschlag(name, erwartet):
    with OllamaAttrappe(modelle=()) as ollama:
        auftrag, ende, meldungen, _ = _installieren(OllamaClient(base_url=ollama.url), name)
        auftrag.starten()
        assert ende.wait(10)
    art, text = meldungen[0]
    assert art == "fehler" and erwartet in text and "Lösung" in text


def test_installiertes_modell_wird_nie_neu_geladen():
    with OllamaAttrappe(modelle=("llama3.2:3b",)) as ollama, pytest.raises(ValueError, match="bereits installiert"):
        _installieren(OllamaClient(base_url=ollama.url), "llama3.2:3b", installierte=("llama3.2:3b",))
    assert not ollama.pulls


def test_ollama_nicht_erreichbar_beim_installieren():
    client = OllamaClient(base_url=f"http://127.0.0.1:{_freier_port()}")
    auftrag, ende, meldungen, _ = _installieren(client, "ok:modell")
    auftrag.starten()
    assert ende.wait(10)
    assert meldungen[0][0] == "fehler" and "Ollama läuft nicht" in meldungen[0][1]


@pytest.mark.parametrize("roh, erwartet", [
    ("dial tcp: lookup registry.ollama.ai: no such host", "Internetverbindung"),
    ("pull model manifest: 412: requires a newer version of Ollama", "neuere Ollama-Version"),
    ("etwas ganz anderes", "DLife-Support"),
])
def test_fehler_erklaeren(roh, erwartet):
    assert erwartet in oe.fehler_erklaeren(roh)


# --------------------------------------------------------------------------- Hardware und Katalog
SCHWACH = RechnerProfil(ram_gb=4.0, speicher_frei_gb=50.0)
LAPTOP = RechnerProfil(ram_gb=16.0, grafik=(Grafik("Intel(R) UHD Graphics", 0.1, False),), speicher_frei_gb=200.0)
GPU8 = RechnerProfil(ram_gb=32.0, grafik=(Grafik("AMD Radeon(TM) Graphics", 2.0, False),
                                          Grafik("NVIDIA GeForce RTX 3070 Laptop GPU", 8.0, True)), speicher_frei_gb=300.0)
GPU12 = RechnerProfil(ram_gb=32.0, grafik=(Grafik("NVIDIA GeForce RTX 4070", 12.0, True),), speicher_frei_gb=300.0)


@pytest.mark.parametrize("profil, klasse, empfohlen", [
    (SCHWACH, "einstieg", "qwen2.5:0.5b"),
    (LAPTOP, "alltag", "llama3.2:3b"),
    (GPU8, "leistung", "qwen2.5:7b"),
    (GPU12, "stark", "qwen3.5:9b"),
])
def test_empfehlung_je_hardwareklasse(profil, klasse, empfohlen):
    assert kat.rechnerklasse(profil) == klasse
    assert kat.empfehlung(profil).name == empfohlen
    assert kat.bewerten(kat.empfehlung(profil), profil).stufe == kat.GUT


def test_bewertung_erklaert_grenzen():
    gross = next(m for m in kat.KATALOG if m.name == "gemma4:12b")
    assert kat.bewerten(gross, SCHWACH).stufe == kat.ZU_GROSS
    assert kat.bewerten(next(m for m in kat.KATALOG if m.name == "qwen2.5:7b"), LAPTOP).stufe == kat.LANGSAM
    voll = RechnerProfil(ram_gb=16.0, speicher_frei_gb=3.0)
    phi = next(m for m in kat.KATALOG if m.name == "phi4-mini")
    eignung = kat.bewerten(phi, voll)
    assert eignung.stufe == kat.KEIN_PLATZ and not eignung.installierbar and "3 GB frei" in eignung.text
    unbekannt = kat.bewerten(next(m for m in kat.KATALOG if m.name == "qwen3.5:4b"), RechnerProfil(ram_gb=None))
    assert unbekannt.stufe == kat.UNBEKANNT


def test_katalog_ist_vollstaendig_beschrieben():
    klassen = {m.klasse for m in kat.KATALOG}
    assert klassen == set(kat.KLASSEN)                       # jede Hardwareklasse hat Modelle
    for modell in kat.KATALOG:
        assert modell.download_gb > 0 and modell.speicher_gb >= modell.download_gb
        assert modell.lizenz and modell.beschreibung and modell.seite.startswith("https://ollama.com/library/")
    assert max(m.download_gb for m in kat.KATALOG if m.klasse == "einstieg") < 2


def test_ist_installiert_mit_tags():
    assert kat.ist_installiert("phi4-mini", ("phi4-mini:latest",))
    assert not kat.ist_installiert("llama3.2:3b", ("llama3.2:latest",))
    assert kat.ist_installiert("Qwen3.5:9b", ("qwen3.5:9b",))


@pytest.mark.parametrize("name, erwartet", [
    ("NVIDIA GeForce RTX 3070 Laptop GPU", True), ("AMD Radeon(TM) Graphics", False), ("AMD Radeon RX 7800 XT", True),
    ("Intel(R) UHD Graphics 620", False), ("Intel(R) Arc(TM) A770 Graphics", True), ("Intel(R) Arc(TM) Graphics", False),
    ("AMD Radeon 780M Graphics", False),
])
def test_grafik_einstufung(name, erwartet):
    assert ist_dediziert(name, None) is erwartet


def test_profil_texte_und_platz(tmp_path):
    assert "eigene Grafikkarte, 8 GB" in GPU8.grafik_text() and "integriert" in GPU8.grafik_text()
    assert GPU8.vram_gb == 8.0 and LAPTOP.vram_gb == 0.0
    assert speicher_frei_gb(tmp_path / "gibt" / "es" / "nicht") is not None      # nächster vorhandener Ordner zählt


def test_hardware_wird_auf_diesem_rechner_ermittelt():
    from src.infrastructure.ai import rechner_profil
    profil = rechner_profil.ermitteln(Path.home())
    assert profil.ram_gb is None or profil.ram_gb > 0.5
    assert isinstance(profil.grafik, tuple)
