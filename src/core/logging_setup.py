"""Zentrales Logging mit Geheimnis-Filter.

DLive hat bisher ausschließlich ``print`` benutzt; Fehler waren damit nach dem
Schließen des Fensters verloren. Dieses Modul richtet ein rotierendes Logfile
unter ``Daten/System/logs/dlive.log`` ein. Ein Filter entfernt Zugangsdaten,
bevor eine Zeile geschrieben wird – API-Schlüssel dürfen nie im Log landen.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.core.paths import log_dir

LOG_DATEINAME = "dlive.log"
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

# Muster für Werte, die niemals protokolliert werden dürfen.
_GEHEIMNIS_MUSTER = (
    re.compile(r"\b(sk-(?:ant-)?[A-Za-z0-9_\-]{12,})"),                  # OpenAI-/Anthropic-Schlüssel
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/\-]{12,}=*"),            # Authorization-Header
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"),  # JWT
    re.compile(
        r"(?i)\b(api[_-]?key|token|passwor[dt]|secret|client_secret|refresh_token|access_token)"
        r"(\"?\s*[:=]\s*\"?)([^\s\"',;&]{4,})"
    ),
)


def redigiere(text: str) -> str:
    """Ersetzt erkannte Zugangsdaten durch einen Platzhalter."""
    text = _GEHEIMNIS_MUSTER[0].sub("<geheim>", text)
    text = _GEHEIMNIS_MUSTER[1].sub(r"\1 <geheim>", text)
    text = _GEHEIMNIS_MUSTER[2].sub("<geheim>", text)
    text = _GEHEIMNIS_MUSTER[3].sub(r"\1\2<geheim>", text)
    return text


class GeheimnisFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            nachricht = record.getMessage()
        except Exception:  # fehlerhafte Formatargumente dürfen das Logging nicht stoppen
            nachricht = str(record.msg)
        record.msg = redigiere(nachricht)
        record.args = ()
        if record.exc_info and record.exc_info[1] is not None:
            # Auch Exception-Texte können URLs mit Token enthalten.
            record.exc_text = redigiere(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


_eingerichtet = False


def logging_einrichten(level: int = logging.INFO, verzeichnis: Path | None = None) -> Path:
    """Richtet das Root-Logging genau einmal ein und gibt den Logpfad zurück."""
    global _eingerichtet
    pfad = (verzeichnis or log_dir()) / LOG_DATEINAME
    if _eingerichtet:
        return pfad
    handler = RotatingFileHandler(pfad, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler.addFilter(GeheimnisFilter())
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)
    # Bibliotheken, die sonst vollständige URLs samt Query-Token ausgeben würden.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    _eingerichtet = True
    return pfad


def letzte_logzeilen(anzahl: int = 200, nur_fehler: bool = False, verzeichnis: Path | None = None) -> list[str]:
    """Liest die jüngsten Logzeilen für das Administrationszentrum."""
    pfad = (verzeichnis or log_dir()) / LOG_DATEINAME
    try:
        zeilen = pfad.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if nur_fehler:
        zeilen = [zeile for zeile in zeilen if " ERROR " in zeile or " CRITICAL" in zeile or " WARNING" in zeile]
    return zeilen[-anzahl:]
