"""
Baut aus einem Analyseergebnis (dokument_import) + den bereits im Plan
vorhandenen Videos die Import-Vorschau (Punkt 16) inklusive
Duplikat-Kennzeichnung (Punkt 9) und - falls gewünscht - echten
YouTube-Titeln/Thumbnails (Punkt 5/13). Die Vorschau ist vom Aufrufer
(UI) frei bearbeitbar (Punkt 17: abwählen, Titel/Abschnitt ändern,
Reihenfolge ändern, entfernen), bevor `uebernehme_vorschau` sie endgültig
in die Videodaten des Plans überführt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import youtube_metadata
from .dokument_import import DokumentAnalyseErgebnis
from .video_store import (
    LernplanVideoDaten,
    LernVideo,
    LernVideoAbschnitt,
    naechste_position,
    speichere_videodaten,
)


@dataclass
class VorschauVideo:
    """Ein einzelnes Video in der Import-Vorschau - vom Benutzer noch
    bearbeitbar, bevor daraus ein echtes LernVideo wird (Punkt 17)."""
    youtube_video_id: str
    youtube_url: str
    title: str
    abschnitt_name: str
    ist_duplikat: bool
    thumbnail_url: str | None = None
    channel_name: str | None = None
    ausgewaehlt: bool = True
    art: str = "video"  # "video" | "playlist" | "search"


@dataclass
class ImportVorschau:
    videos: list[VorschauVideo] = field(default_factory=list)
    erkannte_abschnittsnamen: list[str] = field(default_factory=list)

    @property
    def anzahl_gefunden(self) -> int:
        return len(self.videos)

    @property
    def anzahl_neu(self) -> int:
        return sum(1 for v in self.videos if not v.ist_duplikat)

    @property
    def anzahl_duplikate(self) -> int:
        return sum(1 for v in self.videos if v.ist_duplikat)


def erstelle_vorschau(
    analyse: DokumentAnalyseErgebnis,
    bestehende_video_ids: set[str],
    metadaten_laden: bool = True,
) -> ImportVorschau:
    """metadaten_laden=True fragt für jedes Video den YouTube-oEmbed-
    Endpunkt ab (echte Titel/Thumbnails, Punkt 5) - das kostet Zeit
    proportional zur Videoanzahl, da hier bewusst synchron und ohne
    Parallelisierung gehalten (einfach, robust, keine zusätzliche
    Abhängigkeit). Der Aufrufer (UI) sollte das daher in einem
    Hintergrund-Thread laufen lassen, siehe LernplanVideoImportPopup."""
    gesehen_in_diesem_import: set[str] = set()
    vorschau_videos: list[VorschauVideo] = []
    abschnittsnamen: list[str] = []

    for abschnitt in analyse.abschnitte:
        if abschnitt.name not in abschnittsnamen:
            abschnittsnamen.append(abschnitt.name)
        for video in abschnitt.videos:
            if video.youtube_video_id in gesehen_in_diesem_import:
                continue  # dieselbe ID mehrfach im selben Dokument -> nur einmal
            gesehen_in_diesem_import.add(video.youtube_video_id)

            ist_duplikat = video.youtube_video_id in bestehende_video_ids

            if video.art == "search":
                titel = video.anzeige_titel or youtube_metadata.fallback_titel(video.youtube_video_id)
                thumbnail = None
                kanal = None
            elif video.art == "playlist":
                fallback = f"YouTube-Playlist – {video.youtube_video_id}"
                if metadaten_laden:
                    meta = youtube_metadata.hole_metadaten_fuer_url(video.youtube_url, fallback)
                    titel, thumbnail, kanal = meta.title, meta.thumbnail_url, meta.channel_name
                else:
                    titel, thumbnail, kanal = fallback, None, None
            else:
                if metadaten_laden:
                    meta = youtube_metadata.hole_metadaten(video.youtube_video_id)
                    titel, thumbnail, kanal = meta.title, meta.thumbnail_url, meta.channel_name
                else:
                    titel = youtube_metadata.fallback_titel(video.youtube_video_id)
                    thumbnail = youtube_metadata.thumbnail_url_aus_id(video.youtube_video_id)
                    kanal = None

            vorschau_videos.append(
                VorschauVideo(
                    youtube_video_id=video.youtube_video_id,
                    youtube_url=video.youtube_url,
                    title=titel,
                    thumbnail_url=thumbnail,
                    channel_name=kanal,
                    abschnitt_name=abschnitt.name,
                    ist_duplikat=ist_duplikat,
                    ausgewaehlt=not ist_duplikat,
                    art=video.art,
                )
            )
    return ImportVorschau(videos=vorschau_videos, erkannte_abschnittsnamen=abschnittsnamen)


def _abschnittsnamen_in_reihenfolge(vorschau: ImportVorschau) -> list[str]:
    gesehen: list[str] = []
    for eintrag in vorschau.videos:
        if eintrag.ausgewaehlt and eintrag.abschnitt_name not in gesehen:
            gesehen.append(eintrag.abschnitt_name)
    return gesehen


def uebernehme_vorschau(daten: LernplanVideoDaten, vorschau: ImportVorschau) -> LernplanVideoDaten:
    """Übernimmt die (vom Benutzer ggf. angepasste) Vorschau endgültig in
    die Videodaten des Plans, speichert sie und gibt sie zurück. Nur
    `ausgewaehlt=True`-Einträge werden übernommen; bereits vorhandene IDs
    werden trotzdem übersprungen (Punkt 9), auch falls der Benutzer sie
    versehentlich angehakt lässt. Reihenfolge = Reihenfolge in
    `vorschau.videos` (dort kann die UI sie vorher per Auf/Ab verändert
    haben, Punkt 17)."""
    bestehende_ids = {v.youtube_video_id for v in daten.videos}

    for name in _abschnittsnamen_in_reihenfolge(vorschau):
        if not any(a.name == name for a in daten.sections):
            daten.sections.append(LernVideoAbschnitt(name=name, position=naechste_position(daten.sections)))

    abschnitt_id_je_name = {a.name: a.id for a in daten.sections}

    for eintrag in vorschau.videos:
        if not eintrag.ausgewaehlt or eintrag.youtube_video_id in bestehende_ids:
            continue

        section_id = abschnitt_id_je_name.get(eintrag.abschnitt_name)
        if section_id is None:
            # Benutzer hat beim Bearbeiten der Vorschau einen neuen,
            # bisher unbekannten Abschnittsnamen eingetragen.
            neuer_abschnitt = LernVideoAbschnitt(name=eintrag.abschnitt_name, position=naechste_position(daten.sections))
            daten.sections.append(neuer_abschnitt)
            abschnitt_id_je_name[neuer_abschnitt.name] = neuer_abschnitt.id
            section_id = neuer_abschnitt.id

        position = naechste_position([v for v in daten.videos if v.section_id == section_id])
        daten.videos.append(
            LernVideo(
                youtube_video_id=eintrag.youtube_video_id,
                youtube_url=eintrag.youtube_url,
                title=eintrag.title,
                section_id=section_id,
                position=position,
                thumbnail_url=eintrag.thumbnail_url,
                channel_name=eintrag.channel_name,
                art=eintrag.art,
            )
        )

        bestehende_ids.add(eintrag.youtube_video_id)

    speichere_videodaten(daten)
    return daten
