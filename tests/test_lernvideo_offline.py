"""Paket C (E34, 11.12.2026) – Lernplan-Videos: richtiger Datenordner und rechtmäßige lokale Dateien offline.

Vorher: ``video_store`` schrieb fest nach ``<Projekt>/Daten/Lernplan_Ordner/Videos`` – unabhängig vom Konto und von
DLIVE_DATA_DIR (weitere Konten, Testinstanzen, USB-Stick); Offline-Videos gab es nicht.
Jetzt: Datenordner aus ``config.settings`` (alte Dateien werden dort nur gelesen); eigene Dateien werden geprüft in den
Datenordner kopiert (SHA-256, inhaltsadressiert), Duplikate erkannt, nicht mehr genutzte Kopien entfernt.
Nachweisart: Logik mit Wegwerfordnern; die Originaldateien werden auf Unverändertheit geprüft.
"""
from __future__ import annotations

import json

import pytest

from Lernvideo_Modul import video_store as vs


@pytest.fixture
def daten_ordner(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path / "Daten")
    monkeypatch.setattr(vs, "_ALTER_VIDEO_ORDNER", tmp_path / "Projekt" / "Daten" / "Lernplan_Ordner" / "Videos")
    return tmp_path


def _datei(ordner, name, inhalt: bytes):
    ordner.mkdir(parents=True, exist_ok=True)
    pfad = ordner / name
    pfad.write_bytes(inhalt)
    return pfad


def test_videodaten_im_datenordner_des_nutzers(daten_ordner):
    daten = vs.lade_videodaten("plan-1")
    vs.speichere_videodaten(daten)
    assert (daten_ordner / "Daten" / "Lernplan_Ordner" / "Videos" / "plan-1.json").exists()
    assert not (daten_ordner / "Projekt").exists()


def test_alte_datei_wird_gelesen_und_nie_veraendert(daten_ordner):
    alt = vs._ALTER_VIDEO_ORDNER / "plan-2.json"
    alt.parent.mkdir(parents=True)
    alt.write_text(json.dumps({"learning_plan_id": "plan-2", "sections": [], "videos": [
        {"youtube_video_id": "abc", "youtube_url": "https://youtu.be/abc", "title": "Alt", "section_id": "s",
         "position": 0}]}), encoding="utf-8")
    vorher = alt.read_bytes()
    daten = vs.lade_videodaten("plan-2")
    assert [v.title for v in daten.videos] == ["Alt"] and daten.videos[0].quelle == "youtube"
    vs.video_status_umschalten(daten, daten.videos[0].id)             # Schreiben geht in den neuen Ordner
    assert alt.read_bytes() == vorher
    assert vs.lade_videodaten("plan-2").videos[0].completed is True


def test_lokale_datei_kopiert_geprueft_und_dedupliziert(daten_ordner):
    original = _datei(daten_ordner / "Eigene", "Mitschnitt Bio.mp4", b"video" * 1000)
    vorher = original.read_bytes()
    plan_a = vs.lade_videodaten("plan-a")
    video = vs.lokale_datei_hinzufuegen(plan_a, original)
    assert (video.quelle, video.title, video.lokale_groesse) == ("datei", "Mitschnitt Bio", 5000)
    kopie = vs.lokale_datei_pfad(video)
    assert kopie is not None and kopie.read_bytes() == vorher and original.read_bytes() == vorher
    assert [a.name for a in plan_a.sections] == [vs.ABSCHNITT_LOKAL]
    with pytest.raises(vs.DuplikatFehler, match="Mitschnitt Bio"):
        vs.lokale_datei_hinzufuegen(plan_a, _datei(daten_ordner / "Kopie", "anderer Name.mp4", b"video" * 1000))
    # Dieselbe Datei in einem zweiten Lernplan: kein zweites Exemplar auf der Platte
    plan_b = vs.lade_videodaten("plan-b")
    vs.lokale_datei_hinzufuegen(plan_b, original, titel="Bio für Plan B")
    assert vs.speicherbelegung() == (1, 5000)


def test_entfernen_raeumt_nur_unbenutzte_kopien_auf(daten_ordner):
    original = _datei(daten_ordner / "Eigene", "Vortrag.webm", b"x" * 300)
    plan_a, plan_b = vs.lade_videodaten("plan-a"), vs.lade_videodaten("plan-b")
    video_a = vs.lokale_datei_hinzufuegen(plan_a, original)
    vs.lokale_datei_hinzufuegen(plan_b, original)
    vs.video_entfernen(plan_a, video_a.id)
    assert vs.speicherbelegung() == (1, 300)                            # Plan B nutzt sie noch
    vs.loesche_videodaten("plan-b")
    assert vs.speicherbelegung() == (0, 0) and original.exists()        # Original bleibt immer


def test_lokale_kopie_eines_youtube_eintrags(daten_ordner):
    daten = vs.lade_videodaten("plan-y")
    abschnitt = vs.LernVideoAbschnitt(name="Kapitel 1", position=0)
    youtube = vs.LernVideo(youtube_video_id="abc", youtube_url="https://youtu.be/abc", title="Online",
                           section_id=abschnitt.id, position=0)
    daten.sections.append(abschnitt)
    daten.videos.append(youtube)
    vs.speichere_videodaten(daten)
    vs.lokale_datei_hinzufuegen(daten, _datei(daten_ordner / "Eigene", "online.mp4", b"y" * 50), zu_video_id=youtube.id)
    geladen = vs.lade_videodaten("plan-y").videos[0]
    assert (geladen.quelle, geladen.youtube_url) == ("youtube", "https://youtu.be/abc") and vs.lokale_datei_pfad(geladen)
    vs.lokale_kopie_entfernen(daten, youtube.id)
    geladen = vs.lade_videodaten("plan-y").videos[0]
    assert geladen.lokale_datei is None and vs.speicherbelegung() == (0, 0) and geladen.title == "Online"


def test_unlesbare_videodatei_verhindert_das_aufraeumen(daten_ordner):
    original = _datei(daten_ordner / "Eigene", "a.mp4", b"z" * 10)
    daten = vs.lade_videodaten("plan-a")
    video = vs.lokale_datei_hinzufuegen(daten, original)
    (vs._video_ordner() / "kaputt.json").write_text("{", encoding="utf-8")
    daten.videos.clear()
    vs.speichere_videodaten(daten)
    assert vs.unbenutzte_dateien_entfernen() == 0 and vs.lokale_datei_pfad(video) is not None   # vorsichtshalber nichts


@pytest.mark.parametrize("name", ["Folien.pdf", "ohne_endung"])
def test_nur_video_und_audioformate(daten_ordner, name):
    with pytest.raises(ValueError, match="kein unterstütztes"):
        vs.lokale_datei_hinzufuegen(vs.lade_videodaten("p"), _datei(daten_ordner / "Eigene", name, b"1"))
    assert vs.speicherbelegung() == (0, 0)


@pytest.mark.parametrize("groesse, text", [(0, "0 Bytes"), (2048, "2 KB"), (5 * 1024 ** 2, "5,0 MB"),
                                           (3 * 1024 ** 3, "3,0 GB")])
def test_groesse_text(groesse, text):
    assert vs.groesse_text(groesse) == text


# ------------------------------------------------------------------ Reiter „YouTube-Videos“ (verstecktes Testfenster)
def _alle(widget, art):
    for kind in widget.winfo_children():
        if isinstance(kind, art):
            yield kind
        yield from _alle(kind, art)


@pytest.mark.gui
def test_reiter_offline_rechte_knoepfe_abspielen_duplikat(tk_fenster, daten_ordner, monkeypatch):
    ctk = pytest.importorskip("customtkinter")
    from Cards.LernplanCard import LernplanCard
    from Dashboards import LernplanDashboard as modul

    rahmen = ctk.CTkFrame(tk_fenster)
    plan = LernplanCard(rahmen, lernplanname="Bio", on_open=lambda *_: None, on_delete=lambda *_: None)
    dashboard = modul.LernplanDashboard(tk_fenster, on_speichern=lambda _p: None, on_loeschen=lambda _p: None,
                                        zurueck_callback=lambda: None)
    try:
        dashboard.laden(plan)
        original = _datei(daten_ordner / "Eigene", "Zellteilung.mp4", b"v" * 64)
        monkeypatch.setattr(modul.filedialog, "askopenfilename", lambda **_: str(original))
        antworten = iter([False, True])
        monkeypatch.setattr(modul.messagebox, "askyesno", lambda *a, **k: next(antworten))
        dashboard._lokale_datei_hinzufuegen()                       # Rechte verneint → nichts übernommen
        assert dashboard._aktuelle_videodaten.videos == [] and vs.speicherbelegung() == (0, 0)
        dashboard._lokale_datei_hinzufuegen()                       # bestätigt
        video = dashboard._aktuelle_videodaten.videos[0]
        knoepfe = [k.cget("text") for k in _alle(dashboard.videos_liste_frame, ctk.CTkButton)]
        labels = [k.cget("text") for k in _alle(dashboard.videos_liste_frame, ctk.CTkLabel)]
        assert "▶ Offline" in knoepfe and "▶ Online" not in knoepfe and "Eigene Datei · offline · 64 Bytes" in labels
        assert "Offline-Dateien (alle Lernpläne): 1 · 64 Bytes" in dashboard.video_speicherort_label.cget("text")

        gespielt = []
        monkeypatch.setattr(modul.video_store, "abspielen", lambda pfad: gespielt.append(pfad))
        dashboard._lokal_abspielen(video)
        assert gespielt == [vs.lokale_datei_pfad(video)]

        meldungen = []
        monkeypatch.setattr(modul.messagebox, "showinfo", lambda *a, **k: meldungen.append(a))
        monkeypatch.setattr(modul.messagebox, "askyesno", lambda *a, **k: True)
        dashboard._lokale_datei_hinzufuegen()                       # dieselbe Datei noch einmal
        assert len(dashboard._aktuelle_videodaten.videos) == 1 and "schon vorhanden" in meldungen[-1][1]

        daten = dashboard._aktuelle_videodaten                      # ein YouTube-Eintrag ohne Offline-Kopie
        abschnitt = vs.LernVideoAbschnitt(name="Online", position=5)
        daten.sections.append(abschnitt)
        daten.videos.append(vs.LernVideo(youtube_video_id="abc", youtube_url="https://youtu.be/abc", title="Mitose",
                                         section_id=abschnitt.id, position=0))
        vs.speichere_videodaten(daten)
        dashboard._videos_aktualisieren()
        knoepfe = [k.cget("text") for k in _alle(dashboard.videos_liste_frame, ctk.CTkButton)]
        assert {"▶ Online", "Eigene Kopie …", "▶ Offline"} <= set(knoepfe)
        assert "YouTube · online" in [k.cget("text") for k in _alle(dashboard.videos_liste_frame, ctk.CTkLabel)]
    finally:
        dashboard.destroy()
        rahmen.destroy()


@pytest.mark.gui
def test_lernplan_notizen_werden_gespeichert_und_geladen(tk_fenster):
    """Befund 11.12.: ``LernplanCard`` hatte kein Feld ``notizen`` – das Öffnen eines neu angelegten Plans brach im
    Notizen-Reiter ab, und Notizen (auch aus „Notiz/Chat → Lernplan“) gingen beim Neustart verloren."""
    ctk = pytest.importorskip("customtkinter")
    from Cards.LernplanCard import LernplanCard

    rahmen = ctk.CTkFrame(tk_fenster)
    try:
        neu = LernplanCard(rahmen, lernplanname="Mathe")
        assert neu.notizen == ""
        neu.notizen = "Formeln wiederholen"
        daten = neu.to_dict()
        assert daten["notizen"] == "Formeln wiederholen"
        assert LernplanCard.from_dict(rahmen, daten).notizen == "Formeln wiederholen"
        assert LernplanCard.from_dict(rahmen, {k: v for k, v in daten.items() if k != "notizen"}).notizen == ""
    finally:
        rahmen.destroy()
