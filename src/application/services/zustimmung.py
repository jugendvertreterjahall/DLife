"""Nutzungsbedingungen und Datenschutzhinweise: Versionen, Bestätigung, Protokoll, Nachweis (E41).

* Die Texte liegen versioniert in ``rechtliches/`` (``rechtliches.json``). Eine neue Version verlangt beim nächsten Start
  eine erneute Bestätigung.
* Bestätigt wird aktiv (zwei Häkchen). Protokolliert werden – nur anhängend – Zeitpunkt, Dokument, Version, SHA-256 des
  Textes, Konto (bzw. „lokal“) und DLife-Version in ``<Daten>/Einstellungen/zustimmungen.jsonl``. Keine weiteren
  persönlichen Daten.
* Der Nachweis lässt sich als Datei exportieren und – nur auf ausdrücklichen Wunsch und mit eingerichtetem Mailkonto –
  an die Support-Adresse senden. Er ist eine einfache elektronische Bestätigung, **keine** qualifizierte elektronische
  Signatur. Die Texte selbst sind Entwürfe und rechtlich zu prüfen.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.core import paths
from src.core.version import __version__

HINWEIS_SIGNATUR = ("Hinweis: Diese Bestätigung ist eine einfache elektronische Erklärung (Häkchen und Zeitstempel in "
                    "DLife). Sie ist keine qualifizierte elektronische Signatur. Die Rechtstexte sind Entwürfe und "
                    "vor einem kommerziellen Einsatz rechtlich zu prüfen.")
ART = {"nutzungsbedingungen": "akzeptiert", "datenschutz": "zur Kenntnis genommen"}


@dataclass(frozen=True)
class Dokument:
    id: str
    titel: str
    datei: Path
    version: str
    stand: str

    @property
    def text(self) -> str:
        return self.datei.read_text(encoding="utf-8")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.datei.read_bytes()).hexdigest()


def ordner() -> Path:
    return paths.app_root() / "rechtliches"


def dokumente(basis: Path | None = None) -> list[Dokument]:
    basis = Path(basis) if basis else ordner()
    daten = json.loads((basis / "rechtliches.json").read_text(encoding="utf-8"))
    return [Dokument(id=str(d["id"]), titel=str(d["titel"]), datei=basis / str(d["datei"]),
                     version=str(d["version"]), stand=str(d.get("stand", ""))) for d in daten["dokumente"]]


class ZustimmungsProtokoll:
    def __init__(self, datenordner: Path):
        self.datei = Path(datenordner) / "Einstellungen" / "zustimmungen.jsonl"

    def eintraege(self) -> list[dict]:
        try:
            zeilen = self.datei.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        ergebnis = []
        for zeile in zeilen:
            try:
                eintrag = json.loads(zeile)
            except json.JSONDecodeError:
                continue
            if isinstance(eintrag, dict):
                ergebnis.append(eintrag)
        return ergebnis

    def letzte(self) -> dict[str, dict]:
        """Jüngste Bestätigung je Dokument."""
        ergebnis: dict[str, dict] = {}
        for eintrag in self.eintraege():
            ergebnis[str(eintrag.get("dokument"))] = eintrag
        return ergebnis

    def fehlende(self, liste: list[Dokument] | None = None) -> list[Dokument]:
        """Dokumente, deren aktuelle Version noch nicht bestätigt ist."""
        liste = dokumente() if liste is None else liste
        letzte = self.letzte()
        return [d for d in liste if letzte.get(d.id, {}).get("version") != d.version]

    def bestaetigen(self, liste: list[Dokument], konto: str = "lokal", jetzt: datetime | None = None) -> list[dict]:
        zeit = (jetzt or datetime.now()).astimezone().replace(microsecond=0).isoformat()
        neu = [{"zeit": zeit, "dokument": d.id, "titel": d.titel, "version": d.version, "sha256": d.sha256,
                "art": ART.get(d.id, "bestätigt"), "konto": konto or "lokal", "dlife_version": __version__}
               for d in liste]
        self.datei.parent.mkdir(parents=True, exist_ok=True)
        with self.datei.open("a", encoding="utf-8", newline="\n") as datei:     # nur anhängen – nie überschreiben
            for eintrag in neu:
                datei.write(json.dumps(eintrag, ensure_ascii=False) + "\n")
        return neu

    def nachweis_text(self) -> str:
        letzte = self.letzte()
        if not letzte:
            return "Es liegt noch keine Bestätigung vor."
        zeilen = ["DLife – Nachweis über die Bestätigung der Nutzungsbedingungen und Datenschutzhinweise", ""]
        for eintrag in letzte.values():
            zeilen += [(f"• {eintrag.get('titel', eintrag.get('dokument'))} – Version {eintrag.get('version')} – "
                        f"{eintrag.get('art')} am {eintrag.get('zeit')}"),
                       f"  Prüfsumme (SHA-256) des Textes: {eintrag.get('sha256')}",
                       f"  Konto: {eintrag.get('konto')} · DLife {eintrag.get('dlife_version')}"]
        zeilen += ["", HINWEIS_SIGNATUR]
        return "\n".join(zeilen)

    def exportieren(self, ziel: Path) -> Path:
        """Nachweis als Textdatei mit angehängtem maschinenlesbarem Protokoll (alle Einträge)."""
        ziel = Path(ziel)
        ziel.parent.mkdir(parents=True, exist_ok=True)
        inhalt = (self.nachweis_text() + "\n\n--- Protokoll (JSON, alle Bestätigungen) ---\n" +
                  json.dumps(self.eintraege(), ensure_ascii=False, indent=1) + "\n")
        ziel.write_text(inhalt, encoding="utf-8")
        return ziel

    def support_mail(self) -> tuple[str, str]:
        """Betreff und Text für den Versand an den Support – nur Bestätigungsdaten, keine Inhalte."""
        return ("DLife – Bestätigung Nutzungsbedingungen/Datenschutz",
                self.nachweis_text() + "\n\nDiese Nachricht wurde auf ausdrücklichen Wunsch aus DLife gesendet.")
