"""Bindet die Desktop-Widgets (eigene Prozesse) an das angemeldete Konto.

Problem: Die Widgets überleben das DLive-Fenster. Im Mehrbenutzerbetrieb würde
ein Widget sonst nach einem Kontowechsel weiter die Daten des vorherigen Kontos
auf dem Desktop zeigen – oder ließe sich per Verknüpfung ganz ohne Anmeldung
öffnen.

Lösung: Die Anwendung schreibt beim Start eine Markierung mit der ID des
angemeldeten Kontos und entfernt sie beim Abmelden. Ein Widget

* startet im Mehrbenutzerbetrieb nur, wenn es aus der laufenden Sitzung heraus
  geöffnet wurde (Umgebungsvariable + passende Markierung), und
* schließt sich selbst, sobald die Markierung nicht mehr zu ihm passt.

Im Einzelnutzerbetrieb (keine Konten) gilt nichts davon – die Widgets verhalten
sich wie bisher.

Grenze: Das ist eine Bedienlogik, kein Zugriffsschutz. Wer am selben
Betriebssystem-Konto arbeitet, kann die Datendateien ohnehin direkt öffnen
(siehe docs/SECURITY.md).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Mapping

from src.core import paths

MARKER_NAME = "aktive_sitzung.json"
ENV_BENUTZER = "DLIVE_WIDGET_BENUTZER"


def _marker() -> Path:
    return paths.system_dir() / MARKER_NAME


def sitzung_markieren(benutzer_id: str) -> None:
    """Beim Start der Anwendung im Mehrbenutzerbetrieb aufrufen."""
    temporaer = _marker().with_suffix(".tmp")
    temporaer.write_text(json.dumps({"benutzer_id": benutzer_id}), encoding="utf-8")
    os.replace(temporaer, _marker())


def sitzung_beenden() -> None:
    """Beim Abmelden aufrufen: offene Widgets dieses Kontos schließen sich daraufhin."""
    try:
        _marker().unlink()
    except FileNotFoundError:
        pass


def _aktive_benutzer_id() -> str | None:
    """ID aus der Markierung; ``""`` = keine Sitzung, ``None`` = gerade nicht lesbar."""
    try:
        daten = json.loads(_marker().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, json.JSONDecodeError):
        return None          # z. B. mitten im Schreiben erwischt – nicht als Abmeldung werten
    return str(daten.get("benutzer_id", "")) if isinstance(daten, dict) else ""


def widget_freigabe(umgebung: Mapping[str, str] | None = None) -> tuple[bool, str]:
    """Darf ein Widget jetzt starten? Liefert ``(ja/nein, Erklärung für den Nutzer)``."""
    from src.application.services.benutzer import BenutzerVerwaltung

    umgebung = os.environ if umgebung is None else umgebung
    verwaltung = BenutzerVerwaltung()
    try:
        mehrbenutzer = verwaltung.hat_konten()
    finally:
        verwaltung.close()
    if not mehrbenutzer:
        return True, ""
    eigene_id = umgebung.get(ENV_BENUTZER, "")
    if eigene_id and eigene_id == _aktive_benutzer_id():
        return True, ""
    return False, ("DLive verwendet Benutzerkonten. Bitte DLive starten, anmelden und das Widget "
                   "von dort aus öffnen – so zeigt es die Daten des angemeldeten Kontos.")


def widget_noch_gueltig(umgebung: Mapping[str, str] | None = None) -> bool:
    """Regelmäßig vom Widget aufgerufen: False = Konto hat sich abgemeldet oder gewechselt."""
    umgebung = os.environ if umgebung is None else umgebung
    eigene_id = umgebung.get(ENV_BENUTZER, "")
    if not eigene_id:
        return True                      # Einzelnutzerbetrieb
    aktiv = _aktive_benutzer_id()
    return True if aktiv is None else aktiv == eigene_id
