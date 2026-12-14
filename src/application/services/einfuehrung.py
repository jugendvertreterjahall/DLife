"""Einführungsvideo (E41) – vom Anbieter selbst aufgenommen, nicht von DLife erzeugt.

* Ablage: ``Assets/Einfuehrung/`` – Video, optional Vorschaubild und Untertitel; Texte und Kapitel in
  ``einfuehrung.json``. Die Videodatei ist von Git ausgenommen (groß), kommt aber ins Installationspaket.
* Neue Nutzer sehen es beim allerersten Start (vor allem anderen); jederzeit erneut unter Hilfe & Support.
* Abgespielt wird im Videoplayer von Windows (wie die Offline-Lernvideos): volle Bedienung, Vollbild, Untertitel –
  ohne zusätzliches Paket. Fehlt das Video, gibt es keine Einführung (Nutzer sehen keinen Platzhalter).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from src.core import paths


@dataclass(frozen=True)
class Kapitel:
    zeit: str
    titel: str


@dataclass(frozen=True)
class Einfuehrung:
    titel: str = "Willkommen bei DLife"
    beschreibung: str = ""
    datei: Path = Path()
    dauer: str = ""
    vorschaubild: Path | None = None
    untertitel: Path | None = None
    kapitel: tuple[Kapitel, ...] = field(default_factory=tuple)

    @property
    def vorhanden(self) -> bool:
        return self.datei.is_file() and self.datei.stat().st_size > 0


def ordner() -> Path:
    return paths.app_root() / "Assets" / "Einfuehrung"


def laden(basis: Path | None = None) -> Einfuehrung:
    basis = Path(basis) if basis else ordner()
    try:
        daten = json.loads((basis / "einfuehrung.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        daten = {}
    if not isinstance(daten, dict):
        daten = {}

    def pfad(schluessel: str) -> Path | None:
        name = str(daten.get(schluessel) or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:       # nur Dateien aus diesem Ordner
            return None
        kandidat = basis / name
        return kandidat if kandidat.is_file() else None

    kapitel = tuple(Kapitel(str(k.get("zeit", "")), str(k.get("titel", ""))) for k in daten.get("kapitel") or []
                    if isinstance(k, dict) and k.get("titel"))
    video = str(daten.get("datei") or "DLife_Einfuehrung.mp4").strip()
    return Einfuehrung(titel=str(daten.get("titel") or "Willkommen bei DLife"),
                       beschreibung=str(daten.get("beschreibung") or ""),
                       datei=basis / video if video and not any(z in video for z in ("/", "\\", "..")) else Path(),
                       dauer=str(daten.get("dauer") or ""), vorschaubild=pfad("vorschaubild"),
                       untertitel=pfad("untertitel"), kapitel=kapitel)


def abspielen(einfuehrung: Einfuehrung) -> str | None:
    """Öffnet das Video im Videoplayer von Windows. → Fehlermeldung oder ``None``."""
    if not einfuehrung.vorhanden:
        return "Das Einführungsvideo ist in dieser Fassung nicht enthalten."
    from Lernvideo_Modul import video_store
    return video_store.abspielen(einfuehrung.datei)
