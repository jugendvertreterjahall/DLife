"""Sicheres Speichern der Jarvis-Chats im BESTEHENDEN Format ``<Jarvis_Ordner>/<Ordner>/<Titel>.json``.

F17 (Nutzerentscheidung 17.11.): kein Formatwechsel, keine Migration, vorhandene Dateien bleiben unangetastet.
Vorher galt in ``chat_speichern`` (Hauptskript):
* Dateiname = ungeprüfter Titel → ein NEUER Chat mit dem Titel eines vorhandenen Chats im selben Ordner
  überschrieb diesen ohne Warnung (ebenso beim Verschieben in einen Ordner mit gleichnamigem Chat);
* Pfadzeichen in Titel oder Ordner wurden nicht abgefangen (``..`` hätte außerhalb des Chat-Ordners geschrieben);
* geschrieben wurde direkt in die Zieldatei – ein Abbruch mittendrin hinterließ einen halben Chat.
Jetzt: nur der GEÖFFNETE Chat selbst wird aktualisiert; jeder andere gleichnamige Chat bleibt erhalten
(neue Datei „Titel (2).json“ …); Namen werden bereinigt; geschrieben wird atomar.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

STANDARD_TITEL = "Ohne Titel"
STANDARD_ORDNER = "Allgemein"
_UNZULAESSIG = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVIERT = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_MAX_LAENGE = 120


def sicherer_name(roh: str | None, ersatz: str = STANDARD_TITEL) -> str:
    """Titel/Ordner → gültiger Datei- bzw. Ordnername (keine Pfadzeichen, kein „.“/„..“, keine Windows-Gerätenamen)."""
    name = _UNZULAESSIG.sub("_", str(roh or "").strip()).strip(" .")
    if not name:
        return ersatz
    if name.split(".")[0].casefold() in _RESERVIERT:
        name = f"_{name}"
    return name[:_MAX_LAENGE].rstrip(" .") or ersatz


def gleiche_datei(a: Path | None, b: Path | None) -> bool:
    """Dieselbe Datei? (aufgelöst, unter Windows ohne Groß-/Kleinschreibung) – schützt vor dem Löschen der eigenen Datei."""
    if a is None or b is None:
        return False
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


def zielpfad(wurzel: Path, ordner: str | None, titel: str | None, aktuelle_datei: Path | None = None) -> Path:
    """Datei, in die gespeichert werden darf, ohne einen ANDEREN Chat zu überschreiben.

    * Ist die geöffnete Datei (``aktuelle_datei``) bereits die Datei dieses Titels im Zielordner – auch in der
      Form „Titel (n).json“ –, wird sie aktualisiert.
    * Sonst: „Titel.json“, bei Belegung durch einen anderen Chat „Titel (2).json“, „Titel (3).json“ …
    """
    wurzel = Path(wurzel).resolve()
    ordner_pfad = (wurzel / sicherer_name(ordner, STANDARD_ORDNER)).resolve()
    if ordner_pfad.parent != wurzel:                    # Sicherheitsnetz: nie außerhalb des Chat-Ordners
        ordner_pfad = wurzel / STANDARD_ORDNER
    basis = sicherer_name(titel)
    if aktuelle_datei is not None and gleiche_datei(Path(aktuelle_datei).parent, ordner_pfad):
        stamm = Path(aktuelle_datei).stem
        if stamm == basis or re.fullmatch(re.escape(basis) + r" \(\d+\)", stamm):
            return Path(aktuelle_datei)
    kandidat, nummer = ordner_pfad / f"{basis}.json", 2
    while kandidat.exists() and not gleiche_datei(kandidat, aktuelle_datei):
        kandidat, nummer = ordner_pfad / f"{basis} ({nummer}).json", nummer + 1
    return kandidat


def schreiben(pfad: Path, daten: dict[str, Any]) -> None:
    """Atomar schreiben: erst eine temporäre Datei im selben Ordner, dann ersetzen (kein halber Chat)."""
    pfad = Path(pfad)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    temporaer = pfad.with_name(f".{pfad.name}.{os.getpid()}.tmp")
    try:
        temporaer.write_text(json.dumps(daten, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporaer, pfad)
    finally:
        if temporaer.exists():
            temporaer.unlink()
