"""Prüfung der Systemvoraussetzungen vor dem Start (für Launcher und Diagnose).

Nur Standardbibliothek – diese Datei muss auch dann laufen, wenn sonst noch
nichts installiert ist. Sie installiert selbst NICHTS; sie stellt fest und
erklärt. Installieren darf nur der Launcher, und nur nach Zustimmung.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

MIN_PYTHON = (3, 10)
MIN_FREI_MB = 200

#: Importname → (Paketname für pip, wofür)
PFLICHT = {
    "customtkinter": ("customtkinter", "Oberfläche"),
    "PIL": ("pillow", "Bilder und Symbole"),
    "requests": ("requests", "Netzwerkzugriffe (Ollama, Microsoft, KI-Anbieter)"),
}
OPTIONAL = {
    "tzdata": ("tzdata", "Zeitzonen unter Windows (Kalender, Jarvis-Datumslogik)"),
    "anthropic": ("anthropic", "Claude als KI-Anbieter"),
    "keyring": ("keyring", "sicherer Schlüsselspeicher unter Linux/macOS"),
    "pyautogui": ("pyautogui", "Jarvis-Desktopsteuerung (Maus/Tastatur)"),
    "pypdf": ("pypdf", "PDF-Import im Lernvideo-Modul"),
    "docx": ("python-docx", "Word-Import im Lernvideo-Modul"),
}

OK, WARNUNG, FEHLER = "ok", "warnung", "fehler"


@dataclass(frozen=True, slots=True)
class Pruefpunkt:
    name: str
    stufe: str
    meldung: str
    abhilfe: str = ""


@dataclass(frozen=True, slots=True)
class Pruefbericht:
    punkte: tuple[Pruefpunkt, ...]
    fehlende_pflichtpakete: tuple[str, ...]
    fehlende_optionale: tuple[str, ...]

    @property
    def startbereit(self) -> bool:
        return not any(p.stufe == FEHLER for p in self.punkte)

    def als_text(self) -> str:
        zeichen = {OK: "[ok]     ", WARNUNG: "[Hinweis]", FEHLER: "[FEHLER] "}
        zeilen = []
        for punkt in self.punkte:
            zeilen.append(f"{zeichen[punkt.stufe]} {punkt.name}: {punkt.meldung}")
            if punkt.abhilfe:
                zeilen.append(f"           → {punkt.abhilfe}")
        return "\n".join(zeilen)


def _modul_vorhanden(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def pruefen(datenstamm: Path, programmordner: Path) -> Pruefbericht:
    punkte: list[Pruefpunkt] = []

    version = sys.version_info[:3]
    if version[:2] >= MIN_PYTHON:
        punkte.append(Pruefpunkt("Python", OK, ".".join(map(str, version))))
    else:
        punkte.append(Pruefpunkt(
            "Python", FEHLER, f"{'.'.join(map(str, version))} ist zu alt (benötigt ab {MIN_PYTHON[0]}.{MIN_PYTHON[1]}).",
            "Aktuelles Python von python.org installieren oder die portable Laufzeit auf dem Stick verwenden."))

    punkte.append(Pruefpunkt("Betriebssystem", OK, f"{platform.system()} {platform.release()} ({platform.machine()})"))

    if _modul_vorhanden("tkinter"):
        punkte.append(Pruefpunkt("Tk (Fenstersystem)", OK, "vorhanden"))
    else:
        hilfe = {"Linux": "Paket nachinstallieren, z. B.: sudo apt install python3-tk",
                 "Darwin": "Python von python.org verwenden (enthält Tk) oder: brew install python-tk"}.get(
            platform.system(), "Python mit der Option „tcl/tk“ neu installieren.")
        punkte.append(Pruefpunkt("Tk (Fenstersystem)", FEHLER, "fehlt – ohne Tk kann kein Fenster geöffnet werden.", hilfe))

    fehlend_pflicht = tuple(paket for modul, (paket, _) in PFLICHT.items() if not _modul_vorhanden(modul))
    if fehlend_pflicht:
        punkte.append(Pruefpunkt(
            "Pflichtpakete", FEHLER, "fehlen: " + ", ".join(fehlend_pflicht),
            "Der Starter kann sie nach deiner Zustimmung installieren (pip install -r requirements.txt)."))
    else:
        punkte.append(Pruefpunkt("Pflichtpakete", OK, ", ".join(paket for paket, _ in PFLICHT.values())))

    fehlend_optional = tuple(paket for modul, (paket, _) in OPTIONAL.items() if not _modul_vorhanden(modul))
    for modul, (paket, zweck) in OPTIONAL.items():
        if paket in fehlend_optional and not (paket == "keyring" and os.name == "nt") and not (paket == "tzdata" and os.name != "nt"):
            punkte.append(Pruefpunkt(f"Optional: {paket}", WARNUNG, f"nicht installiert – ohne: kein(e) {zweck}.",
                                     f"pip install {paket}"))

    try:
        datenstamm.mkdir(parents=True, exist_ok=True)
        probe = datenstamm / ".schreibtest"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        frei_mb = shutil.disk_usage(datenstamm).free // 2 ** 20
        if frei_mb < MIN_FREI_MB:
            punkte.append(Pruefpunkt("Datenordner", WARNUNG, f"{datenstamm} – nur noch {frei_mb} MB frei.",
                                     "Speicher freigeben; Backups brauchen Platz."))
        else:
            punkte.append(Pruefpunkt("Datenordner", OK, f"{datenstamm} (beschreibbar, {frei_mb // 1024} GB frei)"))
    except OSError as exc:
        punkte.append(Pruefpunkt(
            "Datenordner", FEHLER, f"{datenstamm} ist nicht beschreibbar ({exc.__class__.__name__}).",
            "Schreibschutz des Datenträgers aufheben oder einen anderen Ordner über DLIVE_BASE_DIR wählen."))

    if not (programmordner / "DLive bis zum Ende.py").exists():
        punkte.append(Pruefpunkt("Programmdateien", FEHLER, "Das Hauptprogramm fehlt im Programmordner.",
                                 "DLive vollständig neu entpacken."))
    return Pruefbericht(tuple(punkte), fehlend_pflicht, fehlend_optional)
