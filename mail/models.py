"""Reine Datenmodelle für das Mail-Modul - keine Logik, keine DLive- oder
IMAP-Abhängigkeit."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional


@dataclass
class RawEmail:
    """Eine roh aus IMAP gelesene E-Mail, unabhängig von DLive."""
    message_id: str
    absender: str
    betreff: str
    body: str
    datum: Optional[datetime] = None


@dataclass
class Command:
    """Ein aus einer E-Mail geparster, aber noch nicht ausgeführter Befehl."""
    typ: str  # "todo" | "kalender" | "notiz" | "habit"
    daten: Dict[str, Any] = field(default_factory=dict)
    quelle: Optional[RawEmail] = None


@dataclass
class VerarbeitungsErgebnis:
    """Ergebnis eines Verarbeitungsversuchs - Grundlage für die Command
    History (siehe DLive Mail Feature Spezifikation, Abschnitt 12)."""
    erfolgreich: bool
    typ: Optional[str]
    titel: str
    fehler: Optional[str] = None
    zeitpunkt: datetime = field(default_factory=datetime.now)
