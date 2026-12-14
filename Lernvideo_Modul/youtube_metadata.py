"""
Ermittelt (falls möglich) den echten Videotitel, Kanalnamen und die
Thumbnail-URL zu einer YouTube-Video-ID - OHNE eigenen API-Key, über
YouTubes öffentlichen oEmbed-Endpunkt. Das ist bewusst kein KI-Aufruf,
sondern ein einfacher, kostenloser HTTP-Request (Punkt 22: möglichst
geringe laufende Kosten).

Schlägt die Anfrage fehl (kein Internet, Video privat/gelöscht, Timeout,
...), wird NIE ein Titel erfunden (Punkt 5) - stattdessen liefert
`hole_metadaten` einen sinnvollen Fallback-Titel. Jeder Netzwerkfehler wird
hier abgefangen, niemals nach außen geworfen, damit ein einzelnes nicht
erreichbares Video nie den ganzen Import abbricht (Punkt 21).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote
_OEMBED_URL = (
    "https://www.youtube.com/oembed"
    "?url=https://www.youtube.com/watch%3Fv%3D{video_id}&format=json"
)
_ANFRAGE_TIMEOUT_SEKUNDEN = 4


@dataclass(frozen=True)
class VideoMetadaten:
    title: str
    channel_name: str | None
    thumbnail_url: str | None
    kam_von_youtube: bool  # False, wenn der Fallback-Titel verwendet wurde


def fallback_titel(video_id: str) -> str:
    return f"YouTube Video – {video_id}"


def thumbnail_url_aus_id(video_id: str, qualitaet: str = "hqdefault") -> str:
    """Baut die vorhersehbare YouTube-Thumbnail-URL - dafür ist KEIN
    Netzwerkzugriff nötig, YouTube stellt Thumbnails unter einem festen
    Schema bereit (Punkt 13). qualitaet: default, mqdefault, hqdefault,
    sddefault, maxresdefault."""
    return f"https://img.youtube.com/vi/{video_id}/{qualitaet}.jpg"


def hole_metadaten(video_id: str) -> VideoMetadaten:
    """Fragt den oEmbed-Endpunkt ab und fällt bei JEDEM Fehler sauber auf
    den Fallback zurück (Punkt 5, Priorität 3)."""
    anfrage_url = _OEMBED_URL.format(video_id=video_id)
    try:
        with urllib.request.urlopen(anfrage_url, timeout=_ANFRAGE_TIMEOUT_SEKUNDEN) as antwort:
            daten = json.loads(antwort.read().decode("utf-8"))
        titel = daten.get("title")
        if titel:
            return VideoMetadaten(
                title=titel,
                channel_name=daten.get("author_name"),
                thumbnail_url=daten.get("thumbnail_url") or thumbnail_url_aus_id(video_id),
                kam_von_youtube=True,
            )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            json.JSONDecodeError, ValueError, OSError):
        pass

    return VideoMetadaten(
        title=fallback_titel(video_id),
        channel_name=None,
        thumbnail_url=thumbnail_url_aus_id(video_id),
        kam_von_youtube=False,
    )
def hole_metadaten_fuer_url(url: str, fallback_titel: str) -> VideoMetadaten:
    anfrage_url = "https://www.youtube.com/oembed?url=" + quote(url, safe="") + "&format=json"
    try:
        with urllib.request.urlopen(anfrage_url, timeout=_ANFRAGE_TIMEOUT_SEKUNDEN) as antwort:
            daten = json.loads(antwort.read().decode("utf-8"))
        titel = daten.get("title")
        if titel:
            return VideoMetadaten(
                title=titel,
                channel_name=daten.get("author_name"),
                thumbnail_url=daten.get("thumbnail_url"),
                kam_von_youtube=True,
            )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            json.JSONDecodeError, ValueError, OSError):
        pass

    return VideoMetadaten(title=fallback_titel, channel_name=None, thumbnail_url=None, kam_von_youtube=False)

def lade_thumbnail_bytes(thumbnail_url: str) -> bytes | None:
    """Lädt die rohen Bilddaten eines Thumbnails für die Anzeige in der UI.
    Bei jedem Fehler wird None zurückgegeben statt einer Exception - die
    aufrufende UI muss damit klarkommen und darf niemals abstürzen, nur
    weil ein Thumbnail nicht geladen werden konnte (Punkt 13)."""
    try:
        with urllib.request.urlopen(thumbnail_url, timeout=_ANFRAGE_TIMEOUT_SEKUNDEN) as antwort:
            return antwort.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None
