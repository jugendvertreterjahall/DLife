"""Erzeugt ``requirements-lock.txt`` und ``docs/DRITTANBIETER_LIZENZEN.md`` aus der geprüften ``.venv``.

Aufruf im Projektordner: ``.venv/Scripts/python.exe docs/lizenzliste_erzeugen.py``

Grundlage sind die direkten Pakete aus ``requirements.txt`` (Pflicht), ``requirements-optional.txt`` und
``requirements-dev.txt``; dazu kommen alle Pakete, die diese in der Umgebung tatsächlich nachziehen. Version und
Lizenz stammen aus den Metadaten der installierten Pakete – nicht installierte optionale Pakete werden als solche
gekennzeichnet. Keine Rechtsberatung: Die Liste ist die Grundlage für die Lizenzentscheidung (F5) des Nutzers.
"""
from __future__ import annotations

import re
import sys
from datetime import date
from importlib import metadata
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
COPYLEFT = re.compile(r"\b(A?GPL|LGPL)", re.IGNORECASE)
SCHWACH = re.compile(r"\bMPL\b", re.IGNORECASE)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def direkte_pakete(datei: str) -> list[str]:
    namen = []
    for zeile in (WURZEL / datei).read_text(encoding="utf-8").splitlines():
        zeile = zeile.split("#", 1)[0].strip()
        if not zeile or zeile.startswith("-"):
            continue
        treffer = _NAME.match(zeile)
        if treffer:
            namen.append(treffer.group(1))
    return namen


def _installiert() -> dict[str, metadata.Distribution]:
    return {_norm(d.metadata["Name"]): d for d in metadata.distributions()}


def huelle(namen: list[str], installiert: dict[str, metadata.Distribution]) -> list[str]:
    """Alle installierten Pakete, die ``namen`` (ohne Extras) nachziehen – Reihenfolge stabil, ohne Doppel."""
    gesehen: list[str] = []
    offen = [_norm(n) for n in namen]
    while offen:
        name = offen.pop(0)
        if name in gesehen or name not in installiert:
            continue
        gesehen.append(name)
        for anforderung in installiert[name].metadata.get_all("Requires-Dist") or []:
            if "extra ==" in anforderung:
                continue
            treffer = _NAME.match(anforderung)
            if treffer:
                offen.append(_norm(treffer.group(1)))
    return gesehen


def lizenz(dist: metadata.Distribution) -> str:
    m = dist.metadata
    text = m.get("License-Expression") or m.get("License") or ""
    text = text.splitlines()[0].strip() if text.strip() else ""
    if not text or len(text) > 60 or text.lower().startswith("copyright"):
        klassen = [c.split(" :: ")[-1] for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
        text = "; ".join(klassen) or text or "unbekannt"
    return text


def zeile(name: str, installiert: dict[str, metadata.Distribution]) -> str:
    if name not in installiert:
        return f"| {name} | – | nicht installiert (ungetestet) | |"
    d = installiert[name]
    text = lizenz(d)
    hinweis = "**Copyleft – vor Weitergabe klären**" if COPYLEFT.search(text) else (
        "Datei-Copyleft: unverändert weitergeben, Lizenz beilegen" if SCHWACH.search(text) else "")
    return f"| {d.metadata['Name']} | {d.metadata['Version']} | {text} | {hinweis} |"


def main() -> None:
    installiert = _installiert()
    pflicht = huelle(direkte_pakete("requirements.txt"), installiert)
    optional_direkt = direkte_pakete("requirements-optional.txt")
    optional = [n for n in huelle(optional_direkt, installiert) if n not in pflicht]
    optional += [_norm(n) for n in optional_direkt if _norm(n) not in installiert]
    dev = [n for n in huelle(direkte_pakete("requirements-dev.txt"), installiert) if n not in pflicht and n not in optional]

    lock = ["# Exakte, geprüfte Fassungen der Pflicht-Pakete samt allem, was sie nachziehen.",
            (f"# Erzeugt von docs/lizenzliste_erzeugen.py am {date.today():%d.%m.%Y} aus der .venv "
             f"(Python {sys.version.split()[0]}, {sys.platform}). Für reproduzierbare Installationen (z. B. USB-Stick):"),
            "#   python -m pip install -r requirements-lock.txt"]
    lock += sorted(f"{installiert[n].metadata['Name']}=={installiert[n].metadata['Version']}" for n in pflicht)
    (WURZEL / "requirements-lock.txt").write_text("\n".join(lock) + "\n", encoding="utf-8", newline="\n")

    kopf = "| Paket | Version | Lizenz (laut Paket-Metadaten) | Hinweis |\n|---|---|---|---|"
    gpl = [installiert[n].metadata["Name"] for n in optional if n in installiert and COPYLEFT.search(lizenz(installiert[n]))]
    gpl_pflicht = [installiert[n].metadata["Name"] for n in pflicht if COPYLEFT.search(lizenz(installiert[n]))]
    text = [
        "# Drittanbieter-Lizenzen",
        "",
        (f"Erzeugt von `docs/lizenzliste_erzeugen.py` am {date.today():%d.%m.%Y} aus der geprüften Umgebung "
         f"(Python {sys.version.split()[0]}). Die Angaben stammen aus den Metadaten der Pakete und sind die Grundlage "
         "für die Lizenzentscheidung (F5) – **keine Rechtsberatung**."),
        "",
        "## Laufzeit (immer nötig)",
        "",
        ("Alle Pflicht-Pakete stehen unter freizügigen Lizenzen (keine GPL/LGPL)." if not gpl_pflicht
         else f"**Achtung: Copyleft in Pflicht-Paketen: {', '.join(gpl_pflicht)}.**"),
        "",
        ("DLive selbst: Python (PSF-2.0) mit Tcl/Tk (BSD-artige Tcl/Tk-Lizenz). Wird ein Python-Laufzeitpaket mitgeliefert "
         "(z. B. auf dem USB-Stick), gehören deren Lizenztexte dazu."),
        "",
        kopf, *(zeile(n, installiert) for n in pflicht),
        "",
        "## Optional (nur für einzelne Funktionen)",
        "",
        "Ohne diese Pakete startet DLive; der jeweilige Bereich meldet, was fehlt. "
        + (f"Laut Metadaten unter Copyleft-Lizenz: **{', '.join(gpl)}** – alle nachgezogen von `pyautogui` (Jarvis steuert "
           "Maus und Tastatur). Für eine Weitergabe oder einen Verkauf ist das zu klären oder `pyautogui` wegzulassen. "
           if gpl else "") + "`anthropic` (Cloud-KI) ist bis zur Freigabe externer Datenübertragung gesperrt (F28b).",
        "",
        kopf, *(zeile(n, installiert) for n in optional),
        "",
        "## Nur Entwicklung und Tests (wird nicht ausgeliefert)",
        "",
        kopf, *(zeile(n, installiert) for n in dev),
        "",
        "## Dienste (keine Bibliotheken)",
        "",
        ("beste.schule (API, mit Konto), Microsoft Graph (Outlook/Teams, mit eigener App-Registrierung), YouTube-oEmbed "
         "(nur Titel beim Import von Links), eigenes IMAP-/SMTP-Konto, lokale KI über Ollama (eigene Installation; "
         "Modelle haben eigene Lizenzen). Schrift Candara ist eine Windows-Systemschrift und wird nicht mitgeliefert."),
        "",
    ]
    (WURZEL / "docs" / "DRITTANBIETER_LIZENZEN.md").write_text("\n".join(text), encoding="utf-8", newline="\n")
    print(f"Pflicht {len(pflicht)}, optional {len(optional)}, Entwicklung {len(dev)}")


if __name__ == "__main__":
    main()
