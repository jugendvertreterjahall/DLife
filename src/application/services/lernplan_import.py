"""Strukturierte Lernpläne importieren und gliedern (E37 F3, 12.12.2026) – für jedes Konto gleich, inhaltlich neutral.

Format „DLive-Lernplan“ (JSON, Version 1)::

    {"format": "DLive-Lernplan", "version": 1, "name": "...", "fach": "...", "beschreibung": "...",
     "quellen": ["..."], "hinweise": ["..."],
     "module": [{"id": "m01", "titel": "...", "zeitraum": "...", "ziele": ["..."], "voraussetzungen": ["m00"],
                 "warum": "...", "schritte": [{"text": "...", "art": "thema|praxis|projekt|pruefung|ressource",
                                              "url": "https://… (nur bei Ressourcen)"}],
                 "videos": [{"titel": "...", "url": "https://www.youtube.com/…", "meta": "Kanal · Dauer",
                             "aufgabe": "...", "herkunft": "...", "geprueft": "JJJJ-MM-TT", "verfuegbar": true}]}]}

Der Import legt einen NEUEN Lernplan im Datenordner des angemeldeten Kontos an – nie über einen bestehenden –, mit
Schritten je Modul und einem Video-Abschnitt je Modul. Links, die keine YouTube-Videos/-Playlists sind (Kurse,
Übungsplattformen, Artikel), werden Schritte der Art „ressource“ mit Adresse. Persönliche Inhalte stehen nur in der
importierten Datei und danach in den Daten des Kontos, nie im Programm.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

FORMAT, VERSION = "DLive-Lernplan", 1
ARTEN = ("thema", "praxis", "projekt", "pruefung", "ressource")
ART_TEXT = {"thema": "", "praxis": "Praxis: ", "projekt": "Projekt: ", "pruefung": "Prüfung: ", "ressource": "Ressource: "}
_MAX_DATEI = 2 * 1024 * 1024
_GRENZEN = {"name": 120, "fach": 120, "beschreibung": 4000, "id": 20, "titel": 200, "zeitraum": 160, "warum": 2000,
            "text": 500, "url": 600, "meta": 240, "aufgabe": 600, "herkunft": 200}


class LernplanImportFehler(ValueError):
    """Verständliche Meldung, warum eine Datei nicht importiert werden kann."""


def _text(eintrag: dict, schluessel: str, ort: str, *, pflicht: bool = False) -> str:
    wert = eintrag.get(schluessel, "")
    if not isinstance(wert, str):
        raise LernplanImportFehler(f"{ort}: „{schluessel}“ muss Text sein.")
    wert = wert.strip()
    if pflicht and not wert:
        raise LernplanImportFehler(f"{ort}: „{schluessel}“ fehlt.")
    if len(wert) > _GRENZEN.get(schluessel, 500):
        raise LernplanImportFehler(f"{ort}: „{schluessel}“ ist zu lang.")
    return wert


def _liste(eintrag: dict, schluessel: str, ort: str, hoechstens: int) -> list:
    wert = eintrag.get(schluessel, [])
    if not isinstance(wert, list):
        raise LernplanImportFehler(f"{ort}: „{schluessel}“ muss eine Liste sein.")
    if len(wert) > hoechstens:
        raise LernplanImportFehler(f"{ort}: zu viele Einträge in „{schluessel}“ (höchstens {hoechstens}).")
    return wert


def _adresse(url: str, ort: str) -> str:
    teile = urlparse(url)
    if teile.scheme not in ("http", "https") or not teile.hostname:
        raise LernplanImportFehler(f"{ort}: „{url[:80]}“ ist keine gültige Web-Adresse.")
    return url


def pruefen(daten: Any) -> dict:
    """Prüft Aufbau, Typen und Längen; gibt eine bereinigte Fassung zurück."""
    if not isinstance(daten, dict) or daten.get("format") != FORMAT:
        raise LernplanImportFehler("Das ist keine DLive-Lernplan-Datei.")
    if daten.get("version") != VERSION:
        raise LernplanImportFehler("Diese Lernplan-Datei hat eine andere Version und kann hier nicht gelesen werden.")
    sauber = {"format": FORMAT, "version": VERSION, "name": _text(daten, "name", "Lernplan", pflicht=True),
              "fach": _text(daten, "fach", "Lernplan"), "beschreibung": _text(daten, "beschreibung", "Lernplan"),
              "quellen": [str(q)[:300] for q in _liste(daten, "quellen", "Lernplan", 30)],
              "hinweise": [str(h)[:600] for h in _liste(daten, "hinweise", "Lernplan", 30)], "module": []}
    ids: set[str] = set()
    for nummer, modul in enumerate(_liste(daten, "module", "Lernplan", 60), start=1):
        if not isinstance(modul, dict):
            raise LernplanImportFehler(f"Modul {nummer}: falscher Aufbau.")
        ort = f"Modul {nummer}"
        mid = _text(modul, "id", ort, pflicht=True)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", mid) or mid in ids:
            raise LernplanImportFehler(f"{ort}: Kennung „{mid}“ ist ungültig oder doppelt.")
        ids.add(mid)
        schritte = []
        for s_nr, schritt in enumerate(_liste(modul, "schritte", ort, 120), start=1):
            s_ort = f"{ort}, Schritt {s_nr}"
            if not isinstance(schritt, dict):
                raise LernplanImportFehler(f"{s_ort}: falscher Aufbau.")
            art = schritt.get("art", "thema")
            if art not in ARTEN:
                raise LernplanImportFehler(f"{s_ort}: unbekannte Art „{art}“.")
            eintrag = {"text": _text(schritt, "text", s_ort, pflicht=True), "art": art}
            if schritt.get("url"):
                eintrag["url"] = _adresse(_text(schritt, "url", s_ort), s_ort)
            schritte.append(eintrag)
        videos = []
        for v_nr, video in enumerate(_liste(modul, "videos", ort, 60), start=1):
            v_ort = f"{ort}, Video {v_nr}"
            if not isinstance(video, dict):
                raise LernplanImportFehler(f"{v_ort}: falscher Aufbau.")
            videos.append({"titel": _text(video, "titel", v_ort, pflicht=True),
                           "url": _adresse(_text(video, "url", v_ort, pflicht=True), v_ort),
                           "meta": _text(video, "meta", v_ort), "aufgabe": _text(video, "aufgabe", v_ort),
                           "herkunft": _text(video, "herkunft", v_ort), "geprueft": str(video.get("geprueft", ""))[:10],
                           "verfuegbar": video.get("verfuegbar", None) if video.get("verfuegbar") in (True, False) else None})
        sauber["module"].append({
            "id": mid, "titel": _text(modul, "titel", ort, pflicht=True), "zeitraum": _text(modul, "zeitraum", ort),
            "ziele": [str(z)[:300] for z in _liste(modul, "ziele", ort, 30)],
            "voraussetzungen": [str(v) for v in _liste(modul, "voraussetzungen", ort, 20)],
            "warum": _text(modul, "warum", ort), "schritte": schritte, "videos": videos})
    for modul in sauber["module"]:
        fremd = [v for v in modul["voraussetzungen"] if v not in ids or v == modul["id"]]
        if fremd:
            raise LernplanImportFehler(f"Modul {modul['id']}: unbekannte Voraussetzung {', '.join(fremd)}.")
    if not sauber["module"]:
        raise LernplanImportFehler("Die Datei enthält keine Module.")
    return sauber


def lesen(pfad: Path) -> dict:
    pfad = Path(pfad)
    try:
        if pfad.stat().st_size > _MAX_DATEI:
            raise LernplanImportFehler("Die Datei ist zu groß für einen Lernplan.")
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LernplanImportFehler("Die Datei wurde nicht gefunden.") from exc
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        if isinstance(exc, LernplanImportFehler):
            raise
        raise LernplanImportFehler("Die Datei ist nicht lesbar (kein gültiges JSON in UTF-8).") from exc
    return pruefen(daten)


def _youtube(url: str) -> tuple[str, str, str] | None:
    """(Art, Kennung, kanonische Adresse) für YouTube-Videos und -Playlists, sonst None."""
    from Lernvideo_Modul import youtube_parser
    playlist = youtube_parser.finde_playlist_urls(url)
    if playlist:
        return "playlist", playlist[0].playlist_id, playlist[0].kanonische_url
    videos = youtube_parser.finde_youtube_urls(url)
    if videos:
        return "video", videos[0].video_id, videos[0].kanonische_url
    return None


def karten_und_videos(daten: dict, plan_id: str):
    """Baut die Lernplan-Daten (wie ``LernplanCard.to_dict``) und die Videodaten des Plans."""
    from Lernvideo_Modul.video_store import (
        LernplanVideoDaten,
        LernVideo,
        LernVideoAbschnitt,
    )
    schritte, module = [], []
    videodaten = LernplanVideoDaten(learning_plan_id=plan_id, learning_plan_name=daten["name"])
    gesehen: dict[str, str] = {}
    for position, modul in enumerate(daten["module"]):
        abschnitt = LernVideoAbschnitt(name=f"{modul['id']} · {modul['titel']}"[:200], position=position)
        videodaten.sections.append(abschnitt)
        for schritt in modul["schritte"]:
            schritte.append({"text": schritt["text"], "erledigt": False, "faellig_am": "", "modul": modul["id"],
                             "art": schritt["art"], **({"url": schritt["url"]} if schritt.get("url") else {})})
        for video in modul["videos"]:
            erkannt = _youtube(video["url"])
            hinweis = " · ".join(t for t in (f"Praxis: {video['aufgabe']}" if video["aufgabe"] else "",
                                             f"Herkunft: {video['herkunft']}" if video["herkunft"] else "",
                                             f"geprüft {video['geprueft']}" if video["geprueft"] else "") if t)
            if erkannt is None:                          # Kurs, Übungsplattform, Artikel → Schritt mit Adresse
                schritte.append({"text": f"{video['titel']}" + (f" ({video['meta']})" if video["meta"] else ""),
                                 "erledigt": False, "faellig_am": "", "modul": modul["id"], "art": "ressource",
                                 "url": video["url"], **({"hinweis": hinweis} if hinweis else {})})
                continue
            art, kennung, kanonisch = erkannt
            if kennung in gesehen:                       # dasselbe Video schon in einem anderen Modul
                schritte.append({"text": f"{video['titel']} – Video steht bei {gesehen[kennung]}"
                                         + (f"; {video['aufgabe']}" if video["aufgabe"] else ""),
                                 "erledigt": False, "faellig_am": "", "modul": modul["id"], "art": "thema"})
                continue
            gesehen[kennung] = modul["id"]
            beschreibung = hinweis
            if video["verfuegbar"] is False:
                beschreibung = (beschreibung + " · " if beschreibung else "") + "⚠ zuletzt NICHT verfügbar"
            videodaten.videos.append(LernVideo(
                youtube_video_id=kennung, youtube_url=kanonisch, title=video["titel"], section_id=abschnitt.id,
                position=sum(1 for v in videodaten.videos if v.section_id == abschnitt.id),
                channel_name=video["meta"] or None, description=beschreibung or None, art=art))
        module.append({k: modul[k] for k in ("id", "titel", "zeitraum", "ziele", "voraussetzungen", "warum")})
    notizen = "\n".join(filter(None, [
        daten["beschreibung"],
        ("Quellen: " + "; ".join(daten["quellen"])) if daten["quellen"] else "",
        *(f"Hinweis: {h}" for h in daten["hinweise"]),
    ]))
    karte = {"typ": "lernplan", "id": plan_id, "lernplanname": daten["name"], "aktuelles_fach": daten["fach"],
             "aktuelles_thema": module[0]["titel"] if module else "", "fortschritt_prozent": 0, "schritte": schritte,
             "notizen": notizen, "module": module}
    return karte, videodaten


def importieren(daten: dict, plan_ordner: Path) -> dict:
    """Legt den Lernplan als NEUE Datei im Lernplan-Ordner des Kontos an (atomar) und speichert seine Videos.
    → Lernplan-Daten (wie ``LernplanCard.to_dict``)."""
    from Lernvideo_Modul import video_store
    daten = pruefen(daten)
    plan_ordner = Path(plan_ordner)
    plan_ordner.mkdir(parents=True, exist_ok=True)
    plan_id = uuid.uuid4().hex
    while (plan_ordner / f"{plan_id}.json").exists():
        plan_id = uuid.uuid4().hex
    karte, videodaten = karten_und_videos(daten, plan_id)
    ziel = plan_ordner / f"{plan_id}.json"
    temporaer = ziel.with_suffix(".json.tmp")
    temporaer.write_text(json.dumps(karte, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporaer, ziel)
    try:
        video_store.speichere_videodaten(videodaten)
    except OSError:
        ziel.unlink(missing_ok=True)               # halber Import wäre schlimmer als keiner
        raise
    return karte


# ------------------------------------------------------------------ Gliederung für die Anzeige
def module_gliedern(module: list[dict], schritte: list[dict]) -> list[dict]:
    """Ordnet Schritte ihren Modulen zu und bewertet den Stand nachvollziehbar:
    erledigt (alle Schritte), läuft (einige), bereit (Voraussetzungen erledigt), Voraussetzungen offen.
    Schritte ohne bekanntes Modul landen in einer Gruppe „Weitere Schritte“."""
    bekannte = {m.get("id") for m in module}
    gruppen = [{"modul": m, "schritte": [s for s in schritte if s.get("modul") == m.get("id")]} for m in module]
    weitere = [s for s in schritte if s.get("modul") not in bekannte]
    fertig = {g["modul"].get("id") for g in gruppen if g["schritte"] and all(s.get("erledigt") for s in g["schritte"])}
    for gruppe in gruppen:
        erledigt = sum(1 for s in gruppe["schritte"] if s.get("erledigt"))
        offen = [v for v in gruppe["modul"].get("voraussetzungen", []) if v not in fertig]
        gesamt = len(gruppe["schritte"])
        gruppe.update(erledigt=erledigt, gesamt=gesamt, voraussetzungen_offen=offen, status=(
            "erledigt" if gesamt and erledigt == gesamt else "läuft" if erledigt else
            "Voraussetzungen offen" if offen else "bereit"))
    if weitere:
        gruppen.append({"modul": {"id": "", "titel": "Weitere Schritte", "ziele": [], "voraussetzungen": []},
                        "schritte": weitere, "erledigt": sum(1 for s in weitere if s.get("erledigt")),
                        "gesamt": len(weitere), "voraussetzungen_offen": [], "status": ""})
    return gruppen
