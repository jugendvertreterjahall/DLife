"""Produktangaben an einer Stelle (E41): Name, Version, Support-Kontakt.

Die Support-Adresse ist zentral in ``config/produkt.json`` konfigurierbar. Ausgeliefert wird ein klar erkennbarer
Platzhalter – DLife erfindet nie eine Adresse. Solange der Platzhalter steht, zeigen alle Stellen den Hinweis, dass die
Adresse noch fehlt, statt einer falschen Adresse.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.core import paths
from src.core.version import __version__

PLATZHALTER = "SUPPORT-ADRESSE-EINTRAGEN"
_ADRESSE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[A-Za-z]{2,}$")


@dataclass(frozen=True, slots=True)
class Produkt:
    name: str = "DLife"
    untertitel: str = "Dive in your Life"
    version: str = __version__
    support_adresse: str = PLATZHALTER
    support_hinweis: str = "Fragen, Probleme oder Verbesserungsvorschläge? Kontaktiere den DLife-Support."
    #: Kontakt ohne öffentliche E-Mail-Adresse, z. B. die GitHub-Issues des Projekts (Entscheidung 13.12.2026)
    support_url: str = ""
    rechteinhaber: str = ""

    @property
    def support_eingerichtet(self) -> bool:
        return self.support_adresse != PLATZHALTER and bool(_ADRESSE.match(self.support_adresse))

    @property
    def kontakt_eingerichtet(self) -> bool:
        return self.support_eingerichtet or self.support_url.startswith("https://")

    def support_text(self) -> str:
        """Einzeiliger Kontakthinweis für Fehlermeldungen, Hilfe, Einrichtungsassistent."""
        if self.support_eingerichtet:
            return f"{self.support_hinweis} E-Mail: {self.support_adresse}"
        if self.support_url.startswith("https://"):
            return f"{self.support_hinweis} Über GitHub: {self.support_url}"
        return f"{self.support_hinweis} (Die Support-Adresse ist in dieser Fassung noch nicht hinterlegt.)"

    def mailto(self, betreff: str = "") -> str:
        if not self.support_eingerichtet:
            return ""
        from urllib.parse import quote
        return f"mailto:{self.support_adresse}" + (f"?subject={quote(betreff)}" if betreff else "")


def konfig_datei() -> Path:
    return paths.app_root() / "config" / "produkt.json"


@lru_cache(maxsize=1)
def produkt() -> Produkt:
    try:
        daten = json.loads(konfig_datei().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        daten = {}
    if not isinstance(daten, dict):
        daten = {}
    standard = Produkt()
    return Produkt(
        name=str(daten.get("produktname") or standard.name),
        untertitel=str(daten.get("untertitel") or standard.untertitel),
        support_adresse=str(daten.get("support_adresse") or PLATZHALTER).strip(),
        support_hinweis=str(daten.get("support_hinweis") or standard.support_hinweis),
        support_url=str(daten.get("support_url") or "").strip() if str(daten.get("support_url") or "").strip().startswith(
            "https://") else "",
        rechteinhaber=str(daten.get("rechteinhaber") or "").strip(),
    )
