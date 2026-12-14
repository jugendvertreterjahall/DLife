"""Persistiert verarbeitete Mail-IDs (Duplikatschutz, Abschnitt 11) und die
Command History (Abschnitt 12) als JSON-Dateien - im selben dateibasierten
Stil wie der Rest von DLive (vgl. _einstellungen_laden/_einstellungen_speichern
in DLive_bis_zum_Ende.py).

DLive besitzt aktuell kein eigenes Activity-/Log-System (geprüft: keine
Treffer für 'aktivitaet'/'activity'/'verlauf' außerhalb des Jarvis-Chats).
Deshalb verwaltet dieses Modul, wie in Abschnitt 12 vorgesehen, eine
eigene kleine History."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import List, Set

from .models import VerarbeitungsErgebnis

VERARBEITETE_DATEI = "verarbeitete_mails.json"
VERLAUF_DATEI = "command_verlauf.json"
MAX_VERLAUF_EINTRAEGE = 200


class MailStorage:
    def __init__(self, mail_ordner: Path):
        self._ordner = Path(mail_ordner)
        self._ordner.mkdir(parents=True, exist_ok=True)
        self._verarbeitete_pfad = self._ordner / VERARBEITETE_DATEI
        self._verlauf_pfad = self._ordner / VERLAUF_DATEI
        self._verarbeitete_ids: Set[str] = self._lade_verarbeitete_ids()

    def _lade_verarbeitete_ids(self) -> Set[str]:
        if not self._verarbeitete_pfad.exists():
            return set()
        try:
            with self._verarbeitete_pfad.open("r", encoding="utf-8") as f:
                return set(json.load(f))
        except (json.JSONDecodeError, OSError):
            return set()

    def ist_verarbeitet(self, message_id: str) -> bool:
        return bool(message_id) and message_id in self._verarbeitete_ids

    def als_verarbeitet_markieren(self, message_id: str) -> None:
        if not message_id:
            return
        self._verarbeitete_ids.add(message_id)
        with self._verarbeitete_pfad.open("w", encoding="utf-8") as f:
            json.dump(sorted(self._verarbeitete_ids), f, ensure_ascii=False, indent=2)

    def eintrag_hinzufuegen(self, ergebnis: VerarbeitungsErgebnis) -> None:
        verlauf = self.lade_verlauf()
        eintrag = asdict(ergebnis)
        eintrag["zeitpunkt"] = ergebnis.zeitpunkt.isoformat(timespec="seconds")
        verlauf.insert(0, eintrag)
        verlauf = verlauf[:MAX_VERLAUF_EINTRAEGE]
        with self._verlauf_pfad.open("w", encoding="utf-8") as f:
            json.dump(verlauf, f, ensure_ascii=False, indent=2)

    def lade_verlauf(self) -> List[dict]:
        if not self._verlauf_pfad.exists():
            return []
        try:
            with self._verlauf_pfad.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return []
