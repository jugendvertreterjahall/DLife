"""Sitzungsaufbau beim Start der Anwendung.

MUSS vor ``config.settings`` importiert und aufgerufen werden: Hier wird
festgelegt, welcher Datenordner gilt. Der Launcher übergibt ein Einmal-Token;
aus dem Token – nicht aus einer Umgebungsvariable – ergibt sich der Nutzer und
damit sein Datenordner. Eine von außen gesetzte ``DLIVE_DATA_DIR`` kann deshalb
keinen fremden Ordner unterschieben.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from dataclasses import dataclass

from src.core import paths

log = logging.getLogger(__name__)

TOKEN_VARIABLE = "DLIVE_SESSION_TOKEN"


@dataclass(frozen=True, slots=True)
class Sitzung:
    benutzer: "object"            # Benutzer
    mehrbenutzer: bool

    def darf(self, recht: str) -> bool:
        return self.benutzer.darf(recht)


class AnmeldungNoetig(RuntimeError):
    """Es gibt Konten, aber kein gültiges Sitzungstoken: Start nur über den Launcher."""


def sitzung_aufbauen(umgebung: dict[str, str] | None = None) -> Sitzung:
    from src.application.services.benutzer import LOKALER_NUTZER, BenutzerVerwaltung

    umgebung = os.environ if umgebung is None else umgebung
    token = umgebung.pop(TOKEN_VARIABLE, "")          # nicht an Kindprozesse (Widgets) weiterreichen
    verwaltung = BenutzerVerwaltung()
    try:
        if not verwaltung.hat_konten():
            # Einzelnutzer-Betrieb: unveränderter Datenbestand, keine Anmeldung.
            umgebung["DLIVE_DATA_DIR"] = str(paths.base_data_dir())
            return Sitzung(LOKALER_NUTZER, mehrbenutzer=False)
        benutzer = verwaltung.sitzung_einloesen(token)
    finally:
        verwaltung.close()
    if benutzer is None:
        raise AnmeldungNoetig("Bitte über den DLive-Starter anmelden.")
    ordner = benutzer.datenordner
    ordner.mkdir(parents=True, exist_ok=True)
    umgebung["DLIVE_DATA_DIR"] = str(ordner)
    return Sitzung(benutzer, mehrbenutzer=True)


def starter_aufrufen(*argumente: str) -> None:
    """Startet den Launcher (Anmeldung/Einrichtung) als eigenen Prozess.

    Sitzungsbezogene Variablen werden nicht vererbt: Der neue Prozess soll nichts
    vom bisherigen Konto wissen.
    """
    starter = paths.app_root() / "launcher.py"
    gesperrt = {TOKEN_VARIABLE, "DLIVE_DATA_DIR", "DLIVE_WIDGET_BENUTZER"}
    umgebung = {k: v for k, v in os.environ.items() if k not in gesperrt}
    subprocess.Popen([sys.executable, str(starter), *argumente], cwd=str(paths.app_root()), env=umgebung, close_fds=True)
