"""Konfiguration für das DLive Mail-Modul (IMAP).

Reihenfolge, in der Zugangsdaten gesucht werden:

1. Geschützter Speicher des angemeldeten Kontos (``SecretStore``) – der
   empfohlene Weg; das Passwort liegt dann nie im Klartext auf der Platte.
2. Umgebungsvariablen bzw. die Datei ``.env`` im Programmordner – der bisherige
   Weg. Er gilt nur noch für das erste Konto bzw. den Einzelnutzerbetrieb, weil
   die ``.env`` installationsweit ist: Weitere Konten bekämen sonst Zugriff auf
   das Postfach des ersten.

Niemals aus dem Quellcode (siehe DLive Mail Feature Spezifikation, Abschnitt 9).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

SCHLUESSEL_IMAP = "mail/imap"


def _lade_dotenv(pfad: Path) -> None:
    """Sehr kleiner .env-Loader (bewusst ohne Zusatzpaket wie python-dotenv,
    da DLive bisher keine externen Env-Loader nutzt).

    Liest KEY=VALUE-Zeilen aus 'pfad' und setzt sie in os.environ, ohne
    bereits gesetzte Umgebungsvariablen zu überschreiben.
    """
    if not pfad.exists():
        return
    # "utf-8-sig" statt "utf-8": entfernt automatisch ein eventuelles BOM
    # (Windows-Editoren wie Notepad speichern "UTF-8"-Dateien oft mit BOM -
    # ohne dies würde die erste Zeile z.B. zu "﻿DLIVE_MAIL_ADDRESS"
    # und der Schlüssel wäre für os.environ nicht mehr wiederzuerkennen).
    for zeile in pfad.read_text(encoding="utf-8-sig").splitlines():
        zeile = zeile.strip().lstrip("﻿")
        if not zeile or zeile.startswith("#") or "=" not in zeile:
            continue
        schluessel, wert = zeile.split("=", 1)
        schluessel = schluessel.strip().lstrip("﻿")
        wert = wert.strip().strip('"').strip("'")
        if schluessel:
            os.environ.setdefault(schluessel, wert)


@dataclass(frozen=True)
class MailConfig:
    adresse: str
    passwort: str
    imap_host: str = "imap.web.de"
    imap_port: int = 993
    erlaubter_absender: str = ""
    betreff_praefix: str = "[DLive]"
    abrufanzahl: int = 30
    #: Woher die Zugangsdaten stammen: "speicher", "umgebung" oder "" (keine).
    quelle: str = ""

    @property
    def ist_konfiguriert(self) -> bool:
        return bool(self.adresse and self.passwort)


def _port(wert: Any, standard: int = 993) -> int:
    try:
        port = int(wert)
    except (TypeError, ValueError):
        return standard
    return port if 0 < port < 65536 else standard


def _aus_speicher(store: Any) -> Optional[MailConfig]:
    try:
        daten = json.loads(store.get(SCHLUESSEL_IMAP) or "null")
    except (json.JSONDecodeError, RuntimeError):
        return None
    if not isinstance(daten, dict) or not daten.get("adresse") or not daten.get("passwort"):
        return None
    adresse = str(daten["adresse"]).strip()
    return MailConfig(
        adresse=adresse, passwort=str(daten["passwort"]),
        imap_host=str(daten.get("imap_host") or "imap.web.de").strip(),
        imap_port=_port(daten.get("imap_port")),
        erlaubter_absender=str(daten.get("erlaubter_absender") or adresse).strip(),
        abrufanzahl=_port(daten.get("abrufanzahl"), 30),
        quelle="speicher",
    )


def speichere_mail_config(store: Any, adresse: str, passwort: str, imap_host: str = "imap.web.de",
                          imap_port: int = 993, erlaubter_absender: str = "") -> MailConfig:
    """Legt die IMAP-Zugangsdaten im geschützten Speicher des Kontos ab."""
    adresse = adresse.strip()
    if "@" not in adresse or " " in adresse:
        raise ValueError("Bitte eine gültige E-Mail-Adresse eingeben.")
    if not passwort:
        raise ValueError("Bitte das (Anwendungs-)Passwort eingeben.")
    imap_host = imap_host.strip()
    if not imap_host or " " in imap_host or "/" in imap_host:
        raise ValueError("Bitte einen gültigen IMAP-Server eingeben, z. B. imap.web.de.")
    store.set(SCHLUESSEL_IMAP, json.dumps({
        "adresse": adresse, "passwort": passwort, "imap_host": imap_host, "imap_port": _port(imap_port),
        "erlaubter_absender": erlaubter_absender.strip() or adresse,
    }))
    config = _aus_speicher(store)
    if config is None:  # pragma: no cover - der Speicher hat den Wert nicht zurückgegeben
        raise RuntimeError("Die Zugangsdaten konnten nicht gespeichert werden.")
    return config


def loesche_mail_config(store: Any) -> None:
    store.delete(SCHLUESSEL_IMAP)


def lade_mail_config(
    basis_pfad: Optional[Path] = None,
    *,
    store: Any = None,
    umgebung_erlaubt: bool = True,
) -> MailConfig:
    """basis_pfad = Ordner, in dem eine .env-Datei liegen darf (typischerweise
    das DLive-Projektverzeichnis). ``store`` = geschützter Speicher des Kontos.
    ``umgebung_erlaubt=False`` ignoriert Umgebung und .env (weitere Konten)."""
    if store is not None:
        config = _aus_speicher(store)
        if config is not None:
            return config
    if not umgebung_erlaubt:
        return MailConfig(adresse="", passwort="")

    if basis_pfad is not None:
        _lade_dotenv(Path(basis_pfad) / ".env")

    adresse = os.environ.get("DLIVE_MAIL_ADDRESS", "").strip()
    passwort = os.environ.get("DLIVE_MAIL_PASSWORD", "").strip()
    imap_host = os.environ.get("DLIVE_MAIL_IMAP_HOST", "imap.web.de").strip()
    imap_port = _port(os.environ.get("DLIVE_MAIL_IMAP_PORT", "993"))
    erlaubter_absender = os.environ.get("DLIVE_MAIL_ALLOWED_SENDER", adresse).strip()
    abrufanzahl = _port(os.environ.get("DLIVE_MAIL_FETCH_LIMIT", "30"), 30)

    return MailConfig(
        adresse=adresse,
        passwort=passwort,
        imap_host=imap_host,
        imap_port=imap_port,
        erlaubter_absender=erlaubter_absender,
        abrufanzahl=abrufanzahl,
        quelle="umgebung" if adresse and passwort else "",
    )
