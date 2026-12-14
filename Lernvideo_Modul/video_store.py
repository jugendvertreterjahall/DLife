"""
Persistenz-Schicht für importierte Lern-Videos (Punkte 4, 9, 11, 14, 20).

Folgt bewusst demselben Muster wie der Rest von DLive (ein JSON pro
Datensatz, siehe z. B. lernplan_speichern/hobby_speichern in der
Hauptdatei) statt eine komplett neue SQLite-Anbindung einzuführen: Der
bestehende Lernplan selbst wird ausschließlich als JSON gespeichert - zwei
unterschiedliche Speicherarten für ein und denselben Lernplan wären genau
die Datenredundanz/Doppelstruktur, die Punkt 20/24 vermeiden will.

Pro Lernplan gibt es GENAU EINE Videos-Datei (Dateiname = Lernplan-ID)
unter Daten/Lernplan_Ordner/Videos/<plan_id>.json. Das braucht KEINE
Änderung an Cards/LernplanCard.py - dieses Modul kennt nur die
Lernplan-ID (`plan.id`), die im bestehenden Code bereits überall verwendet
wird.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

_MODUL_PFAD = Path(__file__).resolve().parent
# Bis 11.12.2026 fest verdrahtet – unabhängig vom angemeldeten Konto und von DLIVE_DATA_DIR (Fehler: weitere Konten,
# Testinstanzen und der USB-Stick schrieben alle in den Projektordner). Wird nur noch gelesen (siehe lade_videodaten).
_ALTER_VIDEO_ORDNER = _MODUL_PFAD.parent / "Daten" / "Lernplan_Ordner" / "Videos"
VIDEO_ENDUNGEN = (".mp4", ".m4v", ".webm", ".mkv", ".mov", ".avi", ".wmv", ".mpg", ".mpeg", ".ogv",
                  ".mp3", ".m4a", ".ogg", ".wav")
_DATEI_ORDNER = "Dateien"              # lokale Kopien, inhaltsadressiert: <sha256><endung>
ABSCHNITT_LOKAL = "Lokale Videos"


def _video_ordner() -> Path:
    """Videodaten liegen im Datenordner des angemeldeten Nutzers – wie die Lernpläne selbst (``config.settings``). Für
    das erste Konto bzw. ohne Anmeldung ist das derselbe Ordner wie früher (``<Projekt>/Daten``)."""
    from config import settings
    return Path(settings.DATA_PFAD) / "Lernplan_Ordner" / "Videos"


def _jetzt_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _neue_id() -> str:
    return uuid.uuid4().hex


@dataclass
class LernVideo:
    youtube_video_id: str
    youtube_url: str
    title: str
    section_id: str
    position: int
    id: str = field(default_factory=_neue_id)
    thumbnail_url: str | None = None
    channel_name: str | None = None
    duration_seconds: int | None = None
    description: str | None = None
    completed: bool = False
    completed_at: str | None = None
    created_at: str = field(default_factory=_jetzt_iso)
    art: str = "video"  # "video" | "playlist" | "search" - alte Datensätze ohne Feld gelten als "video"
    # Offline (11.12.2026): rechtmäßige eigene Datei bzw. lokale Kopie eines YouTube-Eintrags (nie von YouTube geladen)
    quelle: str = "youtube"            # "youtube" | "datei"
    lokale_datei: str | None = None    # relativ zum Videos-Ordner, z. B. "Dateien/<sha256>.mp4"
    lokale_groesse: int | None = None
    lokal_sha256: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, daten: dict) -> "LernVideo":
        bekannte_felder = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in daten.items() if k in bekannte_felder})


@dataclass
class LernVideoAbschnitt:
    name: str
    position: int
    id: str = field(default_factory=_neue_id)
    created_at: str = field(default_factory=_jetzt_iso)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, daten: dict) -> "LernVideoAbschnitt":
        bekannte_felder = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in daten.items() if k in bekannte_felder})


@dataclass
class LernplanVideoDaten:
    """Alle Videos + Abschnitte EINES Lernplans."""
    learning_plan_id: str
    learning_plan_name: str | None = None  # nur informativ (siehe unten), NICHT der Schlüssel
    sections: list[LernVideoAbschnitt] = field(default_factory=list)
    videos: list[LernVideo] = field(default_factory=list)

    @property
    def fortschritt_prozent(self) -> float:
        return berechne_fortschritt(self.videos)

    def videos_in_abschnitt(self, section_id: str) -> list[LernVideo]:
        return sorted((v for v in self.videos if v.section_id == section_id), key=lambda v: v.position)

    def abschnitte_sortiert(self) -> list[LernVideoAbschnitt]:
        return sorted(self.sections, key=lambda a: a.position)


def _datei_fuer_plan(plan_id: str) -> Path:
    return _video_ordner() / f"{plan_id}.json"


def projektrelativer_pfad_fuer_plan(plan_id: str) -> str:
    """Für die UI: zeigt an, WO genau die Videodaten eines Plans liegen -
    relativ zum Projekt-Wurzelverzeichnis (funktioniert also auf jedem
    Rechner gleich, unabhängig vom absoluten Installationspfad)."""
    absoluter_pfad = _datei_fuer_plan(plan_id)
    projekt_wurzel = _MODUL_PFAD.parent
    try:
        return str(absoluter_pfad.relative_to(projekt_wurzel))
    except ValueError:
        return str(absoluter_pfad)


def lade_videodaten(plan_id: str) -> LernplanVideoDaten:
    """Lädt die Videodaten eines Lernplans. Existiert noch keine Datei
    (erster Import für diesen Plan) oder ist sie beschädigt, wird ein
    leerer Datensatz geliefert statt eines Fehlers (Punkt 21: leere/kaputte
    Daten sauber behandeln, nie abstürzen)."""
    pfad = _datei_fuer_plan(plan_id)
    if not pfad.exists():
        # Früher fest im Projektordner gespeichert: dort nur LESEN; der nächste Speichervorgang schreibt in den
        # richtigen Ordner (die alte Datei bleibt unangetastet).
        alt = _ALTER_VIDEO_ORDNER / f"{plan_id}.json"
        if alt.resolve() == pfad.resolve() or not alt.exists():
            return LernplanVideoDaten(learning_plan_id=plan_id)
        pfad = alt

    try:
        with pfad.open("r", encoding="utf-8") as f:
            roh = json.load(f)
    except (json.JSONDecodeError, OSError):
        return LernplanVideoDaten(learning_plan_id=plan_id)

    return LernplanVideoDaten(
        learning_plan_id=roh.get("learning_plan_id", plan_id),
        learning_plan_name=roh.get("learning_plan_name"),
        sections=[LernVideoAbschnitt.from_dict(a) for a in roh.get("sections", [])],
        videos=[LernVideo.from_dict(v) for v in roh.get("videos", [])],
    )


def speichere_videodaten(daten: LernplanVideoDaten) -> None:
    _video_ordner().mkdir(parents=True, exist_ok=True)
    pfad = _datei_fuer_plan(daten.learning_plan_id)
    roh = {
        "learning_plan_id": daten.learning_plan_id,
        "learning_plan_name": daten.learning_plan_name,
        "sections": [a.to_dict() for a in daten.sections],
        "videos": [v.to_dict() for v in daten.videos],
    }
    # erst in eine temporäre Datei schreiben, dann atomar umbenennen -
    # verhindert eine halb geschriebene/kaputte JSON-Datei, falls die App
    # währenddessen abstürzt (robuster als das direkte json.dump der
    # bestehenden ToDo/Notiz-Speicherfunktionen, aber ohne deren Verhalten
    # sonst zu verändern).
    temp_pfad = pfad.with_suffix(".json.tmp")
    with temp_pfad.open("w", encoding="utf-8") as f:
        json.dump(roh, f, indent=2, ensure_ascii=False)
    temp_pfad.replace(pfad)


def loesche_videodaten(plan_id: str) -> None:
    """Für den Fall, dass der zugehörige Lernplan selbst gelöscht wird -
    damit keine verwaisten Videos-Dateien liegen bleiben. Aktuell noch
    NICHT an lernplan_loeschen() in der Hauptdatei angebunden (siehe
    LIESMICH.md), da das eine Änderung an einer Datei außerhalb dieses
    Moduls wäre."""
    pfad = _datei_fuer_plan(plan_id)
    if pfad.exists():
        pfad.unlink()
    unbenutzte_dateien_entfernen()         # lokale Kopien, die nur dieser Plan nutzte


def berechne_fortschritt(videos: list[LernVideo]) -> float:
    """completed_videos / total_videos * 100 (Punkt 14). 0 bei keinen
    Videos statt einer Division durch Null."""
    if not videos:
        return 0.0
    erledigt = sum(1 for v in videos if v.completed)
    return erledigt / len(videos) * 100


def video_status_umschalten(daten: LernplanVideoDaten, video_id: str) -> LernplanVideoDaten:
    for video in daten.videos:
        if video.id == video_id:
            video.completed = not video.completed
            video.completed_at = _jetzt_iso() if video.completed else None
            break
    speichere_videodaten(daten)
    return daten


def video_entfernen(daten: LernplanVideoDaten, video_id: str) -> LernplanVideoDaten:
    """Entfernt EIN Video endgültig aus den Videodaten eines Plans (Löschen
    aus der UI). Der zugehörige Abschnitt bleibt bestehen (auch wenn er
    dadurch leer wird) - eine leere Abschnittsüberschrift wird beim
    Anzeigen ohnehin übersprungen, taucht also nirgends störend auf."""
    daten.videos = [v for v in daten.videos if v.id != video_id]
    speichere_videodaten(daten)
    unbenutzte_dateien_entfernen()         # seine lokale Kopie, falls kein anderer Eintrag sie nutzt
    return daten


def naechste_position(elemente: list) -> int:
    return max((e.position for e in elemente), default=-1) + 1


def _lernplan_ordner() -> Path:
    """Geschwister-Ordner von Daten/Lernplan_Ordner/Videos/ - rein LESEND
    verwendet, um Diagnose-Warnungen zu erstellen (siehe unten). Dieses
    Modul schreibt/löscht NIE etwas in diesem Ordner - das bleibt
    ausschließlich Sache der Hauptdatei."""
    return _video_ordner().parent


def _lernplan_datei_fuer_id(plan_id: str) -> Path | None:
    """Nur zur Diagnose: sucht im Lernplan-Ordner nach einer Datei mit
    passender ID. Liest nur, verändert/löscht nichts."""
    if not plan_id:
        return None
    ordner = _lernplan_ordner()
    if not ordner.exists():
        return None
    for datei in ordner.glob("*.json"):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if daten.get("id") == plan_id:
            return datei
    return None


# ID (str) -> Python id() der zugehörigen Plan-Instanz, NUR für die
# aktuelle Laufzeit (kein Persistenzmechanismus). Damit lässt sich
# erkennen, ob zwei UNTERSCHIEDLICHE Plan-Objekte dieselbe `.id` tragen -
# unabhängig davon, WARUM (ob die ID fehlt, oder ob Cards/WidgetCard.py sie
# aus einem anderen Grund mehrfach identisch vergibt, z. B. ein
# Dataclass-Default, der nur einmal statt pro Objekt ausgewertet wird).
_bekannte_plan_ids: dict[str, int] = {}


def stelle_stabile_plan_id_sicher(plan, on_speichern) -> tuple[str, str | None]:
    """Stellt sicher, dass `plan` eine stabile, garantiert eindeutige ID
    (`plan.id`) hat, und liefert (plan_id, warnung) zurück - `warnung` ist
    ein für die UI geeigneter Hinweistext, oder None im Normalfall.

    Behebt/verhindert den gemeldeten Fehler auf zwei Wegen:

    1. Fehlt die ID (None/leer), wird eine neue erzeugt.
    2. UNABHÄNGIG davon: trägt `plan` eine ID, die bereits einem ANDEREN
       Plan-Objekt in dieser Sitzung gehört (Kollision - z. B. weil
       Cards/WidgetCard.py mehreren Objekten dieselbe, nicht-leere
       Standard-ID gibt statt pro Objekt eine neue zu erzeugen), wird
       ERZWUNGEN eine neue, garantiert einmalige ID vergeben. Das greift
       auch dann, wenn Fall 1 nicht zutrifft.

    In beiden Fällen wird die neue ID sofort über `on_speichern(plan)`
    persistiert. Bekannter Nebeneffekt der BESTEHENDEN Speicherlogik in
    der Hauptdatei (lernplan_speichern sucht die alte Datei über die ID,
    die zu diesem Zeitpunkt aber schon die NEUE ist): dabei kann eine
    zusätzliche "Name (2).json" statt eines Updates der Originaldatei
    entstehen. Wird das für wahrscheinlich gehalten, landet ein
    entsprechender Hinweis in `warnung`."""
    plan_id = getattr(plan, "id", None)
    kollision_erkannt = False

    if plan_id:
        bekannter_besitzer = _bekannte_plan_ids.get(plan_id)
        if bekannter_besitzer is None or bekannter_besitzer == id(plan):
            _bekannte_plan_ids[plan_id] = id(plan)
            return plan_id, None
        kollision_erkannt = True

    # Nur zur Diagnose (rein lesend) - wird VOR dem Überschreiben von
    # plan.id ermittelt, weil danach die alte ID nicht mehr abrufbar ist.
    vermutlich_dupliziert = False
    try:
        vermutlich_dupliziert = _lernplan_datei_fuer_id(plan_id) is not None
    except Exception:
        vermutlich_dupliziert = False  # rein informativ, darf die Kernfunktion nie stoppen

    neue_id = _neue_id()
    try:
        plan.id = neue_id
    except Exception as fehler:
        raise RuntimeError(
            "Dieser Lernplan hat keine eindeutige ID, und DLive konnte ihm "
            "keine zuweisen (plan.id ist nicht beschreibbar). Ohne eine "
            "eindeutige, dauerhafte ID können die YouTube-Videos dieses "
            "Lernplans nicht von denen anderer Lernpläne getrennt werden - "
            "bitte Cards/WidgetCard.py so anpassen, dass `id` beschreibbar "
            "ist (z. B. ein normales Attribut statt einer reinen Property)."
        ) from fehler

    on_speichern(plan)
    _bekannte_plan_ids[neue_id] = id(plan)

    warnung = None
    if kollision_erkannt:
        warnung = (
            "Dieser Lernplan hatte dieselbe ID wie ein anderer, bereits "
            "geöffneter Lernplan - er hat jetzt eine eigene, neue ID "
            "bekommen. Videos, die hier eben zu sehen waren, gehörten "
            "eigentlich zum anderen Plan; eigene Videos bitte neu "
            "importieren."
        )
    if vermutlich_dupliziert:
        zusatz = (
            "Hinweis: Dadurch könnte im Lernplaner jetzt ein zusätzlicher "
            "Eintrag mit demselben Namen entstanden sein (z. B. „... (2)“). "
            "Falls ja: den Eintrag ohne Inhalt/Fortschritt einfach löschen "
            "- siehe LIESMICH.md, Abschnitt zur ID-Kollision."
        )
        warnung = f"{warnung}\n\n{zusatz}" if warnung else zusatz

    return neue_id, warnung


def archiviere_verwaiste_geteilte_datei() -> Path | None:
    """Einmaliges Aufräumen des ALTEN Fehlers: Videos, die früher (vor
    stelle_stabile_plan_id_sicher) unter einer fehlenden Plan-ID
    gespeichert wurden, landeten alle in derselben Datei ("None.json" bzw.
    ".json") statt in eigenen - das war genau die geteilte Videos-Datei.

    Seit stelle_stabile_plan_id_sicher() kann eine solche Datei nicht mehr
    NEU entstehen. Eine schon vorhandene wird hier nicht gelöscht (die
    Videos darin lassen sich im Nachhinein nicht mehr zuverlässig einem
    einzelnen Plan zuordnen - genau deshalb war es ja der Fehler), sondern
    einmalig archiviert, damit sie nicht länger fälschlich geladen werden
    kann. Gibt den Pfad der archivierten Datei zurück, oder None, wenn
    keine gefunden wurde (Normalfall nach dem ersten Aufräumen - die
    Prüfung ist danach nur noch ein billiger Datei-Existenz-Check)."""
    archiviert = None
    zeitstempel = datetime.now().strftime("%Y%m%d_%H%M%S")
    for name in ("None.json", ".json"):
        pfad = _video_ordner() / name
        if pfad.exists():
            ziel = _video_ordner() / f"_archiviert_geteilte_videos_{name}_{zeitstempel}.json.bak"
            pfad.replace(ziel)
            archiviert = ziel
    return archiviert


# ---------------------------------------------------------------------------
# Offline: rechtmäßige eigene Dateien (11.12.2026, Arbeitsauftrag E34 Paket C)
# ---------------------------------------------------------------------------
# DLive lädt nichts von YouTube herunter (die Nutzungsbedingungen erlauben das ohne Freigabe von YouTube bzw. dem
# Rechteinhaber nicht). Offline verfügbar wird nur, was der Nutzer selbst als Datei hat und nutzen darf (eigene
# Aufnahmen, frei lizenzierte oder bereitgestellte Videos) – kopiert in den Datenordner, damit es auch auf dem USB-Stick
# mitwandert. Inhaltsadressiert: dieselbe Datei liegt nur einmal da, egal in wie vielen Lernplänen.
class DuplikatFehler(ValueError):
    def __init__(self, titel: str):
        super().__init__(f"Diese Datei ist in diesem Lernplan schon vorhanden: „{titel}“.")
        self.titel = titel


def _dateien_ordner() -> Path:
    return _video_ordner() / _DATEI_ORDNER


def _sha256(pfad: Path) -> str:
    pruefsumme = hashlib.sha256()
    with Path(pfad).open("rb") as datei:
        for block in iter(lambda: datei.read(1024 * 1024), b""):
            pruefsumme.update(block)
    return pruefsumme.hexdigest()


def lokale_datei_pfad(video: LernVideo) -> Path | None:
    """Pfad der lokalen Kopie – None, wenn es keine gibt oder sie fehlt."""
    if not video.lokale_datei:
        return None
    pfad = _video_ordner() / video.lokale_datei
    return pfad if pfad.is_file() else None


def lokale_datei_hinzufuegen(daten: LernplanVideoDaten, quelle: Path, *, titel: str | None = None,
                             zu_video_id: str | None = None) -> LernVideo:
    """Eigene Datei offline verfügbar machen: in den Datenordner kopieren (geprüft per SHA-256), dann als neuer Eintrag im
    Abschnitt „Lokale Videos“ oder als lokale Kopie eines vorhandenen Eintrags (``zu_video_id``). Dieselbe Datei zweimal im
    selben Lernplan → ``DuplikatFehler``. Das Original wird nie verändert."""
    quelle = Path(quelle)
    if not quelle.is_file():
        raise FileNotFoundError(f"Datei nicht gefunden: {quelle.name}")
    endung = quelle.suffix.lower()
    if endung not in VIDEO_ENDUNGEN:
        raise ValueError(f"„{quelle.name}“ ist kein unterstütztes Video- oder Audioformat.")
    ziel_eintrag = None
    if zu_video_id is not None:
        ziel_eintrag = next((v for v in daten.videos if v.id == zu_video_id), None)
        if ziel_eintrag is None:
            raise KeyError(zu_video_id)
    pruefsumme = _sha256(quelle)
    vorhanden = next((v for v in daten.videos if v.lokal_sha256 == pruefsumme), None)
    if vorhanden is not None:
        raise DuplikatFehler(vorhanden.title)
    ziel = _dateien_ordner() / f"{pruefsumme}{endung}"
    if not ziel.is_file():                  # schon von einem anderen Lernplan da → nicht noch einmal kopieren
        ziel.parent.mkdir(parents=True, exist_ok=True)
        groesse_quelle, frei = quelle.stat().st_size, shutil.disk_usage(ziel.parent).free
        if groesse_quelle + 256 * 1024 ** 2 > frei:          # E39: vorher prüfen statt mittendrin abzubrechen
            raise OSError(f"Nicht genug freier Speicher für „{quelle.name}“ ({groesse_text(groesse_quelle)} nötig, "
                          f"{groesse_text(frei)} frei) – nichts gespeichert.")
        temporaer = ziel.with_name(ziel.name + ".tmp")
        try:
            shutil.copyfile(quelle, temporaer)
            if _sha256(temporaer) != pruefsumme:
                raise OSError("Die Kopie ist unvollständig – nichts gespeichert.")
            temporaer.replace(ziel)
        finally:
            temporaer.unlink(missing_ok=True)          # E39: eine halbe Kopie (z. B. Stick voll) nie liegen lassen
    relativ, groesse = f"{_DATEI_ORDNER}/{ziel.name}", ziel.stat().st_size
    if ziel_eintrag is not None:
        ziel_eintrag.lokale_datei, ziel_eintrag.lokale_groesse, ziel_eintrag.lokal_sha256 = relativ, groesse, pruefsumme
        video = ziel_eintrag
    else:
        abschnitt = next((a for a in daten.sections if a.name == ABSCHNITT_LOKAL), None)
        if abschnitt is None:
            abschnitt = LernVideoAbschnitt(name=ABSCHNITT_LOKAL, position=naechste_position(daten.sections))
            daten.sections.append(abschnitt)
        video = LernVideo(youtube_video_id="", youtube_url="", title=" ".join((titel or quelle.stem).split()) or quelle.name,
                          section_id=abschnitt.id, position=naechste_position(daten.videos_in_abschnitt(abschnitt.id)),
                          quelle="datei", lokale_datei=relativ, lokale_groesse=groesse, lokal_sha256=pruefsumme)
        daten.videos.append(video)
    speichere_videodaten(daten)
    return video


def lokale_kopie_entfernen(daten: LernplanVideoDaten, video_id: str) -> LernplanVideoDaten:
    """Nur die lokale Kopie eines YouTube-Eintrags lösen (der Eintrag bleibt); eine eigene Datei-Eintragung wird ganz
    entfernt. Die Datei selbst verschwindet erst, wenn kein Lernplan sie mehr nutzt."""
    video = next((v for v in daten.videos if v.id == video_id), None)
    if video is None:
        return daten
    if video.quelle == "datei":
        return video_entfernen(daten, video_id)
    video.lokale_datei = video.lokale_groesse = video.lokal_sha256 = None
    speichere_videodaten(daten)
    unbenutzte_dateien_entfernen()
    return daten


def _referenzierte_dateien() -> set[str] | None:
    """Alle lokalen Dateien, auf die irgendein Lernplan noch verweist – None, wenn eine Videos-Datei unlesbar ist (dann
    wird vorsichtshalber nichts aufgeräumt)."""
    belegt: set[str] = set()
    for datei in _video_ordner().glob("*.json"):
        try:
            roh = json.loads(datei.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        for video in roh.get("videos", []) if isinstance(roh, dict) else []:
            if isinstance(video, dict) and video.get("lokale_datei"):
                belegt.add(str(video["lokale_datei"]))
    return belegt


def unbenutzte_dateien_entfernen() -> int:
    """Lokale Kopien löschen, die kein Lernplan mehr nutzt (die Originale bleiben, wo sie waren). → Anzahl."""
    ordner = _dateien_ordner()
    if not ordner.is_dir():
        return 0
    belegt = _referenzierte_dateien()
    if belegt is None:
        return 0
    entfernt = 0
    for datei in ordner.iterdir():
        if datei.is_file() and f"{_DATEI_ORDNER}/{datei.name}" not in belegt:
            datei.unlink()
            entfernt += 1
    return entfernt


def speicherbelegung() -> tuple[int, int]:
    """(Anzahl, Bytes) der lokalen Video-/Audiodateien des Nutzers."""
    ordner = _dateien_ordner()
    dateien = [d for d in ordner.iterdir() if d.is_file()] if ordner.is_dir() else []
    return len(dateien), sum(d.stat().st_size for d in dateien)


def groesse_text(anzahl_bytes: int | None) -> str:
    wert = float(anzahl_bytes or 0)
    for einheit in ("Bytes", "KB", "MB", "GB"):
        if wert < 1024 or einheit == "GB":
            return (f"{wert:.0f} {einheit}" if einheit in ("Bytes", "KB") else f"{wert:.1f} {einheit}").replace(".", ",")
        wert /= 1024
    return ""


def abspielen(pfad: Path) -> str | None:
    """Mit dem Standardprogramm des Systems öffnen (Windows, macOS, Linux/USB-Stick). → Fehlertext oder None."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(pfad))     # nur eine lokale Datei aus dem eigenen Datenordner
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(pfad)])
        else:
            subprocess.Popen(["xdg-open", str(pfad)])
    except (OSError, ValueError) as exc:
        return f"Kein Programm zum Abspielen gefunden ({exc})."
    return None
