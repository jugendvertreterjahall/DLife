"""
Liest Lernplan-Dokumente (eingefügter Text oder Datei) und zerlegt sie in
Abschnitte + darin enthaltene YouTube-Videos (Punkte 2, 3, 7, 8, 18).

Die Struktur-Erkennung (Punkt 7) ist eine deterministische Heuristik, KEIN
KI-Aufruf (Punkt 22). Für sehr unaufgeräumte Dokumente wird sie nicht
perfekt sein - das ist bewusst in Kauf genommen, statt dafür laufend
externe KI-Kosten zu erzeugen. Ein optionaler KI-Fallback ließe sich hier
später an `_sieht_wie_ueberschrift_aus` andocken (z. B. über
KI_Module.ki_manager.frage_ki für Zeilen, bei denen die Heuristik unsicher
ist) - Punkt 22 nennt das explizit als sinnvollen KI-Einsatzort, falls sich
das in der Praxis als nötig erweist. Aktuell bewusst nicht verdrahtet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .youtube_parser import finde_youtube_urls, finde_playlist_urls, finde_suchlink_urls

STANDARD_ABSCHNITTSNAME = "Importierte YouTube-Videos"

_MAX_HEADING_LAENGE = 80
_HEADING_SCHLUESSELWOERTER = (
    "modul", "kapitel", "abschnitt", "teil", "woche", "tag ", "einheit",
    "lektion", "thema", "block", "unit",
)
_NUMMERIERUNG_REGEX = re.compile(r"^\d+[.\)]\s+\S")


@dataclass
class ErkanntesVideo:
    youtube_video_id: str
    youtube_url: str
    art: str = "video"  # "video" | "playlist" | "search"
    anzeige_titel: str | None = None 


@dataclass
class ErkannterAbschnitt:
    name: str
    videos: list[ErkanntesVideo] = field(default_factory=list)


@dataclass
class DokumentAnalyseErgebnis:
    abschnitte: list[ErkannterAbschnitt]

    @property
    def anzahl_videos(self) -> int:
        return sum(len(a.videos) for a in self.abschnitte)


def _sieht_wie_ueberschrift_aus(zeile: str) -> str | None:
    """Gibt den bereinigten Überschriftstext zurück, wenn `zeile` wie eine
    Kapitel-/Abschnittsüberschrift aussieht, sonst None. Eine Zeile MIT
    YouTube-Link ist nie eine reine Überschrift (Punkt 3: Zwischentext wird
    nicht blind übernommen, aber ein Link markiert eindeutig einen Task)."""
    zeile = zeile.strip()
    if not zeile or len(zeile) > _MAX_HEADING_LAENGE:
        return None
    if finde_youtube_urls(zeile) or finde_playlist_urls(zeile) or finde_suchlink_urls(zeile):
        return None   
    markdown_treffer = re.match(r"^#{1,6}\s+(.+)$", zeile)
    if markdown_treffer:
        return markdown_treffer.group(1).strip()

    endet_wie_ein_satz = zeile.endswith((".", ",", ";"))
    if endet_wie_ein_satz:
        return None

    zeile_klein = zeile.lower()
    beginnt_mit_schluesselwort = zeile_klein.startswith(_HEADING_SCHLUESSELWOERTER)
    beginnt_mit_nummerierung = bool(_NUMMERIERUNG_REGEX.match(zeile))
    ist_grossgeschrieben = zeile.isupper() and any(c.isalpha() for c in zeile)
    ist_titelform = (
        len(zeile.split()) <= 8 and (zeile == zeile.title() or zeile == zeile.capitalize())
    )

    if beginnt_mit_schluesselwort or beginnt_mit_nummerierung or ist_grossgeschrieben or ist_titelform:
        return zeile
    return None

@dataclass(frozen=True)
class _PositionierterFund:
    start: int
    eintrag: ErkanntesVideo


def _alle_funde_positioniert(text: str) -> list[_PositionierterFund]:
    funde: list[_PositionierterFund] = []

    for link in finde_youtube_urls(text):
        funde.append(_PositionierterFund(
            start=link.start,
            eintrag=ErkanntesVideo(youtube_video_id=link.video_id, youtube_url=link.kanonische_url),
        ))

    for playlist in finde_playlist_urls(text):
        funde.append(_PositionierterFund(
            start=playlist.start,
            eintrag=ErkanntesVideo(
                youtube_video_id=playlist.playlist_id,
                youtube_url=playlist.kanonische_url,
                art="playlist",
            ),
        ))

    for suche in finde_suchlink_urls(text):
        funde.append(_PositionierterFund(
            start=suche.start,
            eintrag=ErkanntesVideo(
                youtube_video_id=f"suche:{suche.suchbegriff.lower()}",
                youtube_url=suche.kanonische_url,
                art="search",
                anzeige_titel=f"Suche: {suche.suchbegriff}",
            ),
        ))

    funde.sort(key=lambda f: f.start)
    return funde

def analysiere_text(text: str) -> DokumentAnalyseErgebnis:
    gefundene_funde = _alle_funde_positioniert(text)

    abschnitte: list[ErkannterAbschnitt] = []
    aktueller_abschnitt: ErkannterAbschnitt | None = None

    def _abschnitt_sicherstellen(name: str) -> ErkannterAbschnitt:
        nonlocal aktueller_abschnitt
        aktueller_abschnitt = ErkannterAbschnitt(name=name)
        abschnitte.append(aktueller_abschnitt)
        return aktueller_abschnitt

    fund_index = 0
    zeilen_start = 0
    for zeile in text.splitlines():
        zeilen_ende = zeilen_start + len(zeile)

        ueberschrift = _sieht_wie_ueberschrift_aus(zeile)
        if ueberschrift is not None:
            _abschnitt_sicherstellen(ueberschrift)
            zeilen_start = zeilen_ende + 1
            continue

        while fund_index < len(gefundene_funde) and gefundene_funde[fund_index].start < zeilen_ende:
            if aktueller_abschnitt is None:
                _abschnitt_sicherstellen(STANDARD_ABSCHNITTSNAME)
            aktueller_abschnitt.videos.append(gefundene_funde[fund_index].eintrag)
            fund_index += 1

        zeilen_start = zeilen_ende + 1

    while fund_index < len(gefundene_funde):
        if aktueller_abschnitt is None:
            _abschnitt_sicherstellen(STANDARD_ABSCHNITTSNAME)
        aktueller_abschnitt.videos.append(gefundene_funde[fund_index].eintrag)
        fund_index += 1

    abschnitte = [a for a in abschnitte if a.videos]

    return DokumentAnalyseErgebnis(abschnitte=abschnitte)


# ---------------------------------------------------------------------
# Datei-Einlesen (Punkt 18)
# ---------------------------------------------------------------------

_DOCX_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DOCX_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _docx_absatz_text(absatz_element, rels) -> str:
    """Text EINES <w:p>-Elements - inklusive der Ziel-URL von
    Word-Hyperlinks, nicht nur ihres sichtbaren Linktexts.

    `Paragraph.text` (die Standard-python-docx-API) ignoriert Inhalte
    innerhalb eines <w:hyperlink>-Elements komplett, weil dessen Runs
    keine direkten Kinder des Absatzes sind - ein Link, dessen Anzeigetext
    z. B. nur "Video 1" lautet, taucht dort NIRGENDS mit seiner echten URL
    auf. Deshalb hier ein eigener Durchlauf über die rohe XML-Struktur:
    für jedes <w:hyperlink> wird die echte Ziel-URL über die r:id in den
    Beziehungsdaten der Datei (`document.part.rels`) aufgelöst und direkt
    mit in den Text aufgenommen - der YouTube-Parser findet sie dann ganz
    normal, unabhängig vom sichtbaren Linktext."""
    teile = []
    for kind in absatz_element.iter():
        if kind.tag == f"{_DOCX_W_NS}t":
            teile.append(kind.text or "")
        elif kind.tag == f"{_DOCX_W_NS}hyperlink":
            r_id = kind.get(f"{_DOCX_R_NS}id")
            beziehung = rels.get(r_id) if r_id else None
            ziel = getattr(beziehung, "target_ref", None) if beziehung is not None else None
            if ziel:
                teile.append(f" {ziel} ")
    return "".join(teile)


def _docx_alle_absaetze(container_element, rels):
    """Liefert die Textzeilen ALLER Absätze in `container_element` -
    inklusive solcher innerhalb von Tabellen (auch verschachtelter
    Tabellen). `Document.paragraphs` sieht nur die obersten Absätze und
    NICHTS, was in einer Tabelle steht - Lernpläne sind aber oft
    tabellarisch aufgebaut (z. B. Spalte "Thema" / Spalte "Link").
    `container_element` ist entweder document.element.body oder eine
    Tabellenzelle (<w:tc>), beide können <w:p> und <w:tbl> als direkte
    Kinder haben. Nutzt bewusst nur `iterchildren()` (direkte Kinder) auf
    jeder Ebene und rekursiert selbst - `.iter()` würde bei verschachtelten
    Tabellen sonst Zeilen doppelt einsammeln."""
    for kind in container_element.iterchildren():
        if kind.tag == f"{_DOCX_W_NS}p":
            yield _docx_absatz_text(kind, rels)
        elif kind.tag == f"{_DOCX_W_NS}tbl":
            for zeile in kind.iterchildren(f"{_DOCX_W_NS}tr"):
                for zelle in zeile.iterchildren(f"{_DOCX_W_NS}tc"):
                    yield from _docx_alle_absaetze(zelle, rels)


def lese_text_aus_datei(pfad: Path) -> str:
    """Liest den Rohtext aus TXT/MD (immer verfügbar) oder PDF/DOCX (nur,
    wenn die jeweilige Bibliothek installiert ist - klare Fehlermeldung
    statt Absturz, siehe Punkt 21)."""
    endung = pfad.suffix.lower()

    if endung in (".txt", ".md", ".markdown"):
        return pfad.read_text(encoding="utf-8", errors="replace")

    if endung == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError(
                "Für den PDF-Import wird das Paket 'pypdf' benötigt. "
                "Bitte installieren mit: pip install pypdf"
            ) from exc
        reader = PdfReader(str(pfad))
        return "\n".join(seite.extract_text() or "" for seite in reader.pages)

    if endung == ".docx":
        try:
            import docx
        except ImportError as exc:
            raise RuntimeError(
                "Für den DOCX-Import wird das Paket 'python-docx' benötigt. "
                "Bitte installieren mit: pip install python-docx"
            ) from exc
        dokument = docx.Document(str(pfad))
        zeilen = _docx_alle_absaetze(dokument.element.body, dokument.part.rels)
        return "\n".join(zeilen)

    raise ValueError(
        f"Dateiformat '{endung}' wird nicht unterstützt. "
        "Unterstützt werden: .txt, .md, .pdf, .docx"
    )


def analysiere_datei(pfad: Path) -> DokumentAnalyseErgebnis:
    text = lese_text_aus_datei(pfad)
    return analysiere_text(text)
