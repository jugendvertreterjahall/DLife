"""
Deterministische Erkennung und Normalisierung von YouTube-URLs in Freitext.

Bewusst OHNE KI umgesetzt (siehe Punkt 22 der Anforderung) - reine
Regex-/urlparse-Logik, zweistufig:

1. Kandidaten-Suche: eine grobe Regex findet alle Text-Abschnitte, die wie
   eine YouTube-URL aussehen.
2. Kandidaten-Auswertung: urllib.parse zerlegt jeden Kandidaten robust in
   Host/Pfad/Query, um daraus zuverlässig die 11-stellige Video-ID zu lesen.
   Das ist deutlich robuster als ein einzelner Mega-Regex, v. a. weil
   Query-Parameter (z. B. "&t=120s") in beliebiger Reihenfolge auftauchen
   können (siehe Punkt 3 der Anforderung).

Reine Channel-/Playlist-/Startseiten-Links liefern bewusst KEINE Video-ID
und werden dadurch automatisch ignoriert.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse, parse_qs, quote

_VIDEO_ID_MUSTER = re.compile(r"^[A-Za-z0-9_-]{11}$")

# Grobe Kandidatensuche: alles, was nach einer youtube(-nocookie).com/
# oder youtu.be/ URL aussieht, bis zum nächsten Whitespace.
_KANDIDAT_REGEX = re.compile(
    r"(?:https?://)?(?:[a-zA-Z0-9-]+\.)*"
    r"(?:youtube(?:-nocookie)?\.com|youtu\.be)/\S+",
    re.IGNORECASE,
)

# Satzzeichen/Klammern, die sich versehentlich an eine URL "anhängen"
# (z. B. am Satzende: "...schau dir das an: https://youtu.be/XXXXXXXXXXX.")
_UNERWUENSCHTE_ENDZEICHEN = ".,;:!?)]}\"'>»"


@dataclass(frozen=True)
class ErkannteYoutubeUrl:
    roher_treffer: str      # exakt wie im Dokument gefunden (fürs Debuggen)
    video_id: str            # kanonische 11-stellige ID
    kanonische_url: str      # https://www.youtube.com/watch?v=<id>
    start: int                # Zeichenposition im Originaltext (für Reihenfolge/Kontext)


def _id_aus_kandidat(kandidat: str) -> str | None:
    """Zerlegt einen einzelnen URL-Kandidaten robust und liefert die
    Video-ID, oder None, wenn es keine auf ein einzelnes Video zeigende
    YouTube-URL ist (z. B. ein reiner Channel- oder Playlist-Link)."""
    ohne_schema = kandidat
    if not re.match(r"^https?://", ohne_schema, re.IGNORECASE):
        ohne_schema = "https://" + ohne_schema

    zerlegt = urlparse(ohne_schema)
    host = zerlegt.netloc.lower()
    pfad = zerlegt.path

    video_id = None

    if "youtu.be" in host:
        teile = [t for t in pfad.split("/") if t]
        if teile:
            video_id = teile[0]

    elif "youtube.com" in host:
        if pfad.startswith("/watch"):
            werte = parse_qs(zerlegt.query).get("v")
            if werte:
                video_id = werte[0]
        elif pfad.startswith("/shorts/"):
            video_id = pfad[len("/shorts/"):].split("/")[0]
        elif pfad.startswith("/embed/"):
            video_id = pfad[len("/embed/"):].split("/")[0]
        elif pfad.startswith("/live/"):
            video_id = pfad[len("/live/"):].split("/")[0]

    if video_id and _VIDEO_ID_MUSTER.match(video_id):
        return video_id
    return None


def finde_youtube_urls(text: str) -> list[ErkannteYoutubeUrl]:
    """Findet alle YouTube-Video-URLs in `text`, in der Reihenfolge, in der
    sie vorkommen (Punkt 3/7 - Dokumentreihenfolge bleibt erhalten).
    Mehrfach vorkommende Treffer werden alle zurückgegeben; Deduplizierung
    ist bewusst NICHT Aufgabe dieser Funktion (siehe video_store /
    import_vorschau), damit sie einfach und für sich testbar bleibt."""
    ergebnisse: list[ErkannteYoutubeUrl] = []
    for treffer in _KANDIDAT_REGEX.finditer(text):
        roh = treffer.group(0).rstrip(_UNERWUENSCHTE_ENDZEICHEN)
        video_id = _id_aus_kandidat(roh)
        if video_id is None:
            continue
        ergebnisse.append(
            ErkannteYoutubeUrl(
                roher_treffer=roh,
                video_id=video_id,
                kanonische_url=f"https://www.youtube.com/watch?v={video_id}",
                start=treffer.start(),
            )
        )
    return ergebnisse


def ist_youtube_url(text: str) -> bool:
    """Praktischer Kurz-Check für eine einzelne Zeile/einen einzelnen String."""
    return bool(finde_youtube_urls(text))

# ---------------------------------------------------------------------
# Playlist-Links (kein einzelnes Video, aber bewusst importierbar)
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class ErkannterPlaylistLink:
    roher_treffer: str
    playlist_id: str
    kanonische_url: str
    start: int


def _playlist_id_aus_kandidat(kandidat: str) -> str | None:
    ohne_schema = kandidat
    if not re.match(r"^https?://", ohne_schema, re.IGNORECASE):
        ohne_schema = "https://" + ohne_schema
    zerlegt = urlparse(ohne_schema)
    if "youtube.com" not in zerlegt.netloc.lower():
        return None
    if not zerlegt.path.startswith("/playlist"):
        return None
    werte = parse_qs(zerlegt.query).get("list")
    return werte[0] if werte else None


def finde_playlist_urls(text: str) -> list[ErkannterPlaylistLink]:
    ergebnisse: list[ErkannterPlaylistLink] = []
    for treffer in _KANDIDAT_REGEX.finditer(text):
        roh = treffer.group(0).rstrip(_UNERWUENSCHTE_ENDZEICHEN)
        playlist_id = _playlist_id_aus_kandidat(roh)
        if playlist_id is None:
            continue
        ergebnisse.append(
            ErkannterPlaylistLink(
                roher_treffer=roh,
                playlist_id=playlist_id,
                kanonische_url=f"https://www.youtube.com/playlist?list={playlist_id}",
                start=treffer.start(),
            )
        )
    return ergebnisse


# ---------------------------------------------------------------------
# Such-Links (kein festes Video - nur ein Suchvorschlag)
# ---------------------------------------------------------------------

def _encode_uri_component(text: str) -> str:
    return quote(text, safe="!'()*-._~")


@dataclass(frozen=True)
class ErkannterSuchLink:
    roher_treffer: str
    suchbegriff: str
    kanonische_url: str
    start: int


def _suchbegriff_aus_kandidat(kandidat: str) -> str | None:
    ohne_schema = kandidat
    if not re.match(r"^https?://", ohne_schema, re.IGNORECASE):
        ohne_schema = "https://" + ohne_schema
    zerlegt = urlparse(ohne_schema)
    if "youtube.com" not in zerlegt.netloc.lower():
        return None
    if not zerlegt.path.startswith("/results"):
        return None
    werte = parse_qs(zerlegt.query).get("search_query")
    if not werte or not werte[0].strip():
        return None
    return werte[0].strip()


def finde_suchlink_urls(text: str) -> list[ErkannterSuchLink]:
    ergebnisse: list[ErkannterSuchLink] = []
    for treffer in _KANDIDAT_REGEX.finditer(text):
        roh = treffer.group(0).rstrip(_UNERWUENSCHTE_ENDZEICHEN)
        suchbegriff = _suchbegriff_aus_kandidat(roh)
        if suchbegriff is None:
            continue
        ergebnisse.append(
            ErkannterSuchLink(
                roher_treffer=roh,
                suchbegriff=suchbegriff,
                kanonische_url="https://www.youtube.com/results?search_query="
                + _encode_uri_component(suchbegriff),
                start=treffer.start(),
            )
        )
    return ergebnisse