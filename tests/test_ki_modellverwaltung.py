"""E41 – Fenster „KI einrichten“ im versteckten Fenster gegen die nachgebaute Ollama-Schnittstelle (kein Internet).

Geprüft: Status und Empfehlung sichtbar, Download nur nach Zustimmung, Fortschritt bis zum Ende, Abbruch, fehlendes
Ollama (Downloadseite statt Download), Auswahl für Jarvis, Farben im blauen Schema ohne Grün.
"""
from __future__ import annotations

import colorsys
import copy
import socket
import time

import pytest

ctk = pytest.importorskip("customtkinter")

from src.infrastructure.ai import modellkatalog as kat
from src.infrastructure.ai.rechner_profil import Grafik, RechnerProfil
from tests.ollama_attrappe import OllamaAttrappe
from ui import theme
from ui.ki_modellverwaltung import KIModellverwaltung

pytestmark = pytest.mark.gui
LAPTOP = RechnerProfil(ram_gb=16.0, grafik=(Grafik("Intel(R) UHD Graphics", 0.1, False),), speicher_frei_gb=200.0,
                       modellordner="C:/Test/.ollama/models")
TEST_MODELL = kat.KatalogModell("ok:test", "Testmodell", "Nur für Tests.", 0.1, 0.5, "MIT", "einstieg", True)


def _pumpen(fenster, bedingung, sekunden: float = 15.0) -> bool:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return True
        time.sleep(0.02)
    return False


def _freier_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def ollama():
    with OllamaAttrappe(modelle=("llama3.2:3b",)) as attrappe:
        yield attrappe


def _fenster(tk_fenster, url, **kwargs):
    besuche: list[str] = []
    fenster = KIModellverwaltung(tk_fenster, basis_url=url, profil_ermitteln=lambda: LAPTOP,
                                 programm_suchen=kwargs.pop("programm_suchen", lambda: None),
                                 browser_oeffnen=besuche.append, **kwargs)
    fenster.withdraw()
    assert _pumpen(fenster, lambda: fenster.laufzeit is not None)
    return fenster, besuche


def test_status_rechner_und_empfehlung_sichtbar(tk_fenster, ollama):
    fenster, _ = _fenster(tk_fenster, ollama.url)
    try:
        assert "Ollama 0.40.22 läuft" in fenster.laufzeit_status.cget("text")
        rechner = fenster.rechner_text.cget("text")
        assert "Arbeitsspeicher: 16 GB" in rechner and "Intel(R) UHD Graphics (integriert)" in rechner
        assert "Empfehlung: Llama 3.2 – 3 B" in rechner and "Alltag" in rechner
        zeilen = fenster.modell_zeilen
        assert set(zeilen) == {m.name for m in kat.KATALOG}
        assert zeilen["llama3.2:3b"]["installiert"] and zeilen["llama3.2:3b"]["knopf"].cget("text") == "Für Jarvis verwenden"
        assert zeilen["llama3.2:3b"]["eignung"].stufe == kat.EMPFOHLEN
        assert zeilen["phi4-mini"]["knopf"].cget("state") == "normal"            # passt, nicht installiert
        assert zeilen["gemma4:12b"]["eignung"].stufe == kat.LANGSAM
        assert not ollama.pulls                                                   # Öffnen lädt nichts
    finally:
        fenster.destroy()


def test_download_nur_nach_zustimmung(tk_fenster, ollama):
    fenster, _ = _fenster(tk_fenster, ollama.url)
    try:
        fragen: list[str] = []
        assert not fenster.installieren(TEST_MODELL, frage=lambda titel, text: fragen.append(text) or False)
        assert "es wurde nichts geladen" in fenster.meldung.cget("text")
        assert not ollama.pulls
        text = fragen[0]
        for teil in ("Download: ca. 0,1 GB", "Speicherplatz: ca. 1,1 GB", "200 GB frei", "Lizenz: MIT",
                     "jederzeit abbrechen", "nicht verändert"):
            assert teil in text
    finally:
        fenster.destroy()


def test_installation_mit_fortschritt(tk_fenster, ollama):
    geaendert: list[bool] = []
    fenster, _ = _fenster(tk_fenster, ollama.url, bei_aenderung=lambda: geaendert.append(True))
    try:
        assert fenster.installieren(TEST_MODELL, frage=lambda *_: True)
        assert fenster._fortschritt_karte.winfo_manager() == "grid"
        assert _pumpen(fenster, lambda: "ist installiert" in fenster.letzte_meldung)
        assert ollama.fertig == ["ok:test"] and geaendert == [True]
        assert fenster.fortschritt_balken.get() == pytest.approx(1.0)
        assert _pumpen(fenster, lambda: "ok:test" in (fenster.laufzeit.modelle if fenster.laufzeit else ()))
    finally:
        fenster.destroy()


def test_abbrechen_waehrend_des_downloads(tk_fenster, ollama):
    fenster, _ = _fenster(tk_fenster, ollama.url)
    try:
        langsam = kat.KatalogModell("langsam:test", "Langsam", "Test", 0.1, 0.5, "MIT", "einstieg", True)
        assert fenster.installieren(langsam, frage=lambda *_: True)
        assert _pumpen(fenster, lambda: fenster.fortschritt_balken.get() > 0)
        assert not fenster.installieren(TEST_MODELL, frage=lambda *_: True)      # nur eine Installation zugleich
        fenster.abbrechen()
        assert _pumpen(fenster, lambda: "abgebrochen" in fenster.letzte_meldung)
        assert ollama.warten(lambda: ollama.abgebrochen == ["langsam:test"])
        assert not ollama.fertig
    finally:
        fenster.destroy()


def test_ohne_ollama_fuehrt_zur_downloadseite(tk_fenster, tmp_path):
    fenster, besuche = _fenster(tk_fenster, f"http://127.0.0.1:{_freier_port()}")
    try:
        assert "nicht installiert" in fenster.laufzeit_status.cget("text")
        assert fenster.knopf_starten.cget("state") == "disabled"
        assert all(z["knopf"].cget("state") == "disabled" for z in fenster.modell_zeilen.values())
        fenster.knopf_download.invoke()
        assert besuche == ["https://ollama.com/download"]
    finally:
        fenster.destroy()


def test_installiert_aber_aus_bietet_start_an(tk_fenster, tmp_path):
    programm = tmp_path / "ollama.exe"
    programm.write_bytes(b"")
    fenster, _ = _fenster(tk_fenster, f"http://127.0.0.1:{_freier_port()}", programm_suchen=lambda: programm)
    try:
        assert "läuft aber gerade nicht" in fenster.laufzeit_status.cget("text")
        assert fenster.knopf_starten.cget("state") == "normal"
    finally:
        fenster.destroy()


def test_auswahl_fuer_jarvis(tk_fenster, ollama):
    gewaehlt: list[str] = []
    fenster, _ = _fenster(tk_fenster, ollama.url, bei_auswahl=gewaehlt.append, bevorzugt_holen=lambda: "llama3.2:3b")
    try:
        fenster.modell_zeilen["llama3.2:3b"]["knopf"].invoke()
        assert gewaehlt == ["llama3.2:3b"] and "Jarvis verwendet jetzt „llama3.2:3b“" in fenster.letzte_meldung
        fenster.verwenden("")
        assert gewaehlt[-1] == "" and "automatisch" in fenster.letzte_meldung
    finally:
        fenster.destroy()


def _gruenlich(farbe: str, fenster) -> bool:
    try:
        r, g, b = (wert / 65535 for wert in fenster.winfo_rgb(farbe))
    except Exception:  # noqa: BLE001 – kein Farbwert (z. B. "transparent")
        return False
    farbton, hell, saett = colorsys.rgb_to_hls(r, g, b)
    return 0.22 <= farbton <= 0.45 and saett > 0.25 and 0.12 < hell < 0.9


def test_farben_folgen_dem_blauen_schema(tk_fenster, ollama):
    alt = copy.copy(theme.palette)
    theme.palette_uebernehmen(theme.farbwelt("#568bc1", "#324a62", "#ffffff"))
    try:
        fenster, _ = _fenster(tk_fenster, ollama.url)
        try:
            gruen = []
            stapel = [fenster]
            while stapel:
                w = stapel.pop()
                stapel.extend(w.winfo_children())
                for option in ("fg_color", "hover_color", "border_color", "text_color", "progress_color"):
                    try:
                        wert = w.cget(option)
                    except Exception:  # noqa: BLE001 – Widget kennt die Option nicht
                        continue
                    for farbe in (wert if isinstance(wert, (list, tuple)) else [wert]):
                        if isinstance(farbe, str) and farbe.startswith("#") and farbe.lower() != theme.FARBE_OK \
                                and _gruenlich(farbe, fenster):
                            gruen.append((type(w).__name__, option, farbe))
            assert not gruen, gruen[:10]
        finally:
            fenster.destroy()
    finally:
        theme.palette_uebernehmen(alt)
