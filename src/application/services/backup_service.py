"""Backup, Wiederherstellung und Löschen der Daten EINES Nutzers.

Ersetzt die Logik, die bisher direkt im Hauptskript stand. Behobene Fehler:

* Die Wiederherstellung löschte alle Daten, BEVOR das Archiv geprüft war. Ein
  beschädigtes ZIP hinterließ einen leeren Datenordner.
* Unter Windows scheiterte das Löschen an der geöffneten SQLite-Datei – nachdem
  ein Teil der Ordner schon entfernt war.
* Für den Primärnutzer (Datenordner == Datenstamm) hätten Backup/Löschen auch
  ``System/`` (Konten) und ``Benutzer/`` (Daten anderer Konten) erfasst.

Ablauf der Wiederherstellung: Archiv prüfen → Sicherheitskopie des Ist-Standes →
in einen Zwischenordner entpacken → erst dann den Bestand austauschen. Schlägt
der Austausch fehl, wird aus der Sicherheitskopie zurückgerollt.

Große Offline-Videos (E39, 12.12.2026, gemessen mit 2,25 GiB): Vorher wurde jedes Archiv über 2 GiB als „entpackt zu
groß“ abgelehnt – ein von DLive selbst angelegtes Backup mit Videos ließ sich nie zurückspielen; Videos wurden zudem
sinnlos komprimiert (≈ 1 Minute). Jetzt: bereits gepackte Formate werden nur gespeichert, der Schutz vor ZIP-Bomben
prüft das Packverhältnis, und vor dem Schreiben wird geprüft, ob genug freier Speicher da ist (statt mittendrin
abzubrechen). Alles läuft blockweise – der Arbeitsspeicher wächst nicht mit der Dateigröße.
"""
from __future__ import annotations

import logging
import shutil
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from src.core.paths import GESCHUETZTE_STAMMORDNER, ist_geschuetzter_stammeintrag

log = logging.getLogger(__name__)

MAX_EINTRAEGE = 200_000
MAX_VERHAELTNIS = 200                  # entpackt : gepackt – ZIP-Bomben liegen um 1000:1, echte Daten weit darunter
GROSS_AB = 64 * 1024 ** 2              # ab dieser Größe wird das Packverhältnis geprüft
RESERVE_BYTES = 256 * 1024 ** 2        # so viel soll nach dem Schreiben mindestens frei bleiben
_SCHON_GEPACKT = frozenset({             # nur speichern – erneutes Packen kostet Zeit und spart nichts
    ".mp4", ".m4v", ".webm", ".mkv", ".mov", ".avi", ".wmv", ".mpg", ".mpeg", ".ogv", ".mp3", ".m4a", ".aac", ".ogg",
    ".oga", ".opus", ".flac", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".zip", ".gz", ".7z", ".rar", ".xz",
    ".bz2", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"})
_ZWISCHENORDNER = ".wiederherstellung_tmp"


class BackupFehler(RuntimeError):
    """Backup oder Wiederherstellung konnte nicht sicher durchgeführt werden."""


def _gib(anzahl_bytes: int) -> str:
    return f"{anzahl_bytes / 1024 ** 3:.1f} GiB".replace(".", ",")


def _groesse(pfade) -> int:
    summe = 0
    for pfad in pfade:
        try:
            summe += pfad.stat().st_size
        except OSError:
            pass                      # inzwischen verschwunden – zählt nicht
    return summe


def _platz_pruefen(ort: Path, benoetigt: int, was: str) -> None:
    frei = shutil.disk_usage(ort).free
    if benoetigt + RESERVE_BYTES > frei:
        raise BackupFehler(f"Nicht genug freier Speicher für {was}: nötig etwa {_gib(benoetigt + RESERVE_BYTES)}, "
                           f"frei {_gib(frei)}. Es wurde nichts verändert.")


def _nutzerdateien(datenordner: Path, backup_ordner: Path):
    for pfad in sorted(datenordner.rglob("*")):
        if not pfad.is_file():
            continue
        relativ = pfad.relative_to(datenordner)
        oberster = datenordner / relativ.parts[0]
        if oberster == backup_ordner or oberster.name == _ZWISCHENORDNER:
            continue
        if ist_geschuetzter_stammeintrag(oberster, datenordner):
            continue
        yield pfad, relativ


def backup_erstellen(datenordner: Path, backup_ordner: Path, praefix: str = "DLive_Backup") -> Path:
    """Packt die Daten des Nutzers in ein ZIP mit Zeitstempel."""
    datenordner, backup_ordner = Path(datenordner), Path(backup_ordner)
    backup_ordner.mkdir(parents=True, exist_ok=True)
    ziel = backup_ordner / f"{praefix}_{datetime.now():%Y-%m-%d_%H-%M-%S}.zip"
    zaehler = 1
    while ziel.exists():
        ziel = ziel.with_name(f"{ziel.stem}_{zaehler}.zip")
        zaehler += 1
    dateien = list(_nutzerdateien(datenordner, backup_ordner))
    _platz_pruefen(backup_ordner, _groesse(p for p, _ in dateien), "das Backup")
    temporaer = ziel.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporaer, "w", zipfile.ZIP_DEFLATED) as archiv:
            for pfad, relativ in dateien:
                art = zipfile.ZIP_STORED if pfad.suffix.lower() in _SCHON_GEPACKT else zipfile.ZIP_DEFLATED
                try:
                    archiv.write(pfad, relativ.as_posix(), compress_type=art)
                except OSError as exc:  # z. B. gesperrte Logdatei eines Widgets
                    log.warning("Datei nicht im Backup: %s (%s)", relativ, exc)
        temporaer.replace(ziel)
    except OSError as exc:
        raise BackupFehler(f"Das Backup konnte nicht geschrieben werden: {exc}") from exc
    finally:
        if temporaer.exists():
            temporaer.unlink()
    return ziel


def _zu_stark_gepackt(entpackt: int, gepackt: int) -> bool:
    return entpackt > GROSS_AB and entpackt > MAX_VERHAELTNIS * max(1, gepackt)


def entpackte_groesse(zip_pfad: Path) -> int:
    with zipfile.ZipFile(zip_pfad, "r") as archiv:
        return sum(eintrag.file_size for eintrag in archiv.infolist())


def backup_pruefen(zip_pfad: Path) -> int:
    """Prüft Archiv und Pfade. Gibt die Zahl der Dateien zurück oder wirft BackupFehler."""
    try:
        with zipfile.ZipFile(zip_pfad, "r") as archiv:
            eintraege = archiv.infolist()
            if len(eintraege) > MAX_EINTRAEGE:
                raise BackupFehler("Das Archiv enthält ungewöhnlich viele Einträge.")
            if any(_zu_stark_gepackt(e.file_size, e.compress_size) for e in eintraege) or _zu_stark_gepackt(
                    sum(e.file_size for e in eintraege), sum(e.compress_size for e in eintraege)):
                raise BackupFehler("Das Archiv ist ungewöhnlich stark gepackt (Schutz vor ZIP-Bomben) – nicht entpackt.")
            for eintrag in eintraege:
                name = eintrag.filename.replace("\\", "/")
                teile = PurePosixPath(name).parts
                if name.startswith("/") or ".." in teile or (teile and ":" in teile[0]):
                    raise BackupFehler(f"Unzulässiger Pfad im Archiv: {eintrag.filename}")
                if teile and teile[0] in GESCHUETZTE_STAMMORDNER:
                    raise BackupFehler(
                        f"Das Archiv enthält den Verwaltungsordner '{teile[0]}' und ist kein Nutzer-Backup."
                    )
            defekt = archiv.testzip()
            if defekt is not None:
                raise BackupFehler(f"Beschädigte Datei im Archiv: {defekt}")
            return sum(1 for eintrag in eintraege if not eintrag.is_dir())
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupFehler(f"Die Datei ist kein lesbares Backup-Archiv: {exc}") from exc


def _nutzereintraege(datenordner: Path, backup_ordner: Path) -> list[Path]:
    return [
        eintrag for eintrag in datenordner.iterdir()
        if eintrag != backup_ordner
        and eintrag.name != _ZWISCHENORDNER
        and not ist_geschuetzter_stammeintrag(eintrag, datenordner)
    ]


def _entfernen(eintrag: Path) -> None:
    if eintrag.is_dir() and not eintrag.is_symlink():
        shutil.rmtree(eintrag)
    else:
        eintrag.unlink()


def daten_loeschen(
    datenordner: Path,
    backup_ordner: Path,
    *,
    vorher: Callable[[], None] | None = None,
) -> list[str]:
    """Löscht die Daten des Nutzers. Gibt Namen zurück, die nicht löschbar waren."""
    datenordner, backup_ordner = Path(datenordner), Path(backup_ordner)
    if vorher is not None:
        vorher()  # z. B. Datenbankverbindung schließen
    fehlgeschlagen: list[str] = []
    for eintrag in _nutzereintraege(datenordner, backup_ordner):
        try:
            _entfernen(eintrag)
        except OSError as exc:
            log.error("Nicht löschbar: %s (%s)", eintrag.name, exc)
            fehlgeschlagen.append(eintrag.name)
    return fehlgeschlagen


def backup_wiederherstellen(
    zip_pfad: Path,
    datenordner: Path,
    backup_ordner: Path,
    *,
    vorher: Callable[[], None] | None = None,
) -> Path:
    """Ersetzt die Nutzerdaten durch den Archivinhalt. Gibt die Sicherheitskopie zurück."""
    zip_pfad, datenordner, backup_ordner = Path(zip_pfad), Path(datenordner), Path(backup_ordner)
    backup_pruefen(zip_pfad)
    # Platz für Zwischenordner (entpackt) und Sicherheitskopie des Ist-Standes – vorher prüfen statt mittendrin scheitern
    _platz_pruefen(datenordner, entpackte_groesse(zip_pfad) + _groesse(p for p, _ in _nutzerdateien(datenordner,
                                                                                                    backup_ordner)),
                   "die Wiederherstellung")

    if vorher is not None:
        vorher()
    sicherung = backup_erstellen(datenordner, backup_ordner, praefix="Vor_Wiederherstellung")

    zwischen = datenordner / _ZWISCHENORDNER
    if zwischen.exists():
        shutil.rmtree(zwischen)
    try:
        zwischen.mkdir(parents=True)
        with zipfile.ZipFile(zip_pfad, "r") as archiv:
            archiv.extractall(zwischen)
    except (OSError, zipfile.BadZipFile) as exc:
        shutil.rmtree(zwischen, ignore_errors=True)
        raise BackupFehler(f"Das Archiv konnte nicht entpackt werden – es wurde nichts verändert: {exc}") from exc

    try:
        nicht_loeschbar = daten_loeschen(datenordner, backup_ordner)
        if nicht_loeschbar:
            raise OSError("gesperrt: " + ", ".join(nicht_loeschbar))
        for eintrag in zwischen.iterdir():
            shutil.move(str(eintrag), str(datenordner / eintrag.name))
    except OSError as exc:
        log.exception("Wiederherstellung fehlgeschlagen, rolle aus Sicherheitskopie zurück")
        _zurueckrollen(sicherung, datenordner, backup_ordner)
        raise BackupFehler(
            "Die Wiederherstellung wurde abgebrochen und der vorherige Stand zurückgespielt "
            f"(Sicherheitskopie: {sicherung.name}). Ursache: {exc}"
        ) from exc
    finally:
        shutil.rmtree(zwischen, ignore_errors=True)
    return sicherung


def _zurueckrollen(sicherung: Path, datenordner: Path, backup_ordner: Path) -> None:
    for eintrag in _nutzereintraege(datenordner, backup_ordner):
        try:
            _entfernen(eintrag)
        except OSError:
            pass  # gesperrte Datei bleibt bestehen und wird unten überschrieben, soweit möglich
    with zipfile.ZipFile(sicherung, "r") as archiv:
        for eintrag in archiv.infolist():
            try:
                archiv.extract(eintrag, datenordner)
            except OSError as exc:
                log.error("Beim Zurückrollen nicht schreibbar: %s (%s)", eintrag.filename, exc)
