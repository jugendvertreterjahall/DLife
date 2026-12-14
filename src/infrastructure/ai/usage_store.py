"""Verbrauchsprotokoll der KI-Aufrufe (Tokens, Dauer, Kosten soweit bekannt).

Gespeichert werden ausschließlich Zähler und Metadaten – niemals Prompts oder
Antworten. Kosten entstehen nur, wenn für das Modell ein Preis hinterlegt ist;
sonst bleibt das Feld leer („unbekannt“) statt geschätzt zu werden.
"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Preis:
    """US-Dollar je 1 Million Tokens."""
    eingabe: float
    ausgabe: float

    def kosten(self, eingabe_tokens: int, ausgabe_tokens: int) -> float:
        return (eingabe_tokens * self.eingabe + ausgabe_tokens * self.ausgabe) / 1_000_000


@dataclass(frozen=True, slots=True)
class VerbrauchsZeile:
    anbieter: str
    modell: str
    aufrufe: int
    fehler: int
    eingabe_tokens: int
    ausgabe_tokens: int
    kosten_usd: float | None      # None = für mindestens einen Aufruf kein Preis bekannt
    mittlere_dauer_ms: float


class UsageStore:
    def __init__(self, pfad: Path):
        self._pfad = Path(pfad)
        self._pfad.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._verbindung():
            pass

    @contextlib.contextmanager
    def _verbindung(self) -> Iterator[sqlite3.Connection]:
        """Kurze Verbindung je Vorgang (E39, 12.12.2026): Vorher blieb die Datei dauerhaft offen und war unter Windows
        gesperrt – „Backup wiederherstellen“ scheiterte deshalb, solange DLive lief. Legt die Tabelle bei Bedarf an
        (auch, wenn die Datei inzwischen ersetzt oder gelöscht wurde)."""
        conn = sqlite3.connect(self._pfad, timeout=10.0)
        try:
            with conn:
                self._schema(conn)
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _schema(conn: sqlite3.Connection) -> None:
        conn.execute(
                """CREATE TABLE IF NOT EXISTS ki_aufrufe (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       zeit TEXT NOT NULL,
                       anbieter TEXT NOT NULL,
                       modell TEXT NOT NULL,
                       aufgabe TEXT NOT NULL DEFAULT '',
                       eingabe_tokens INTEGER NOT NULL DEFAULT 0,
                       ausgabe_tokens INTEGER NOT NULL DEFAULT 0,
                       kosten_usd REAL,
                       dauer_ms INTEGER NOT NULL DEFAULT 0,
                       erfolg INTEGER NOT NULL DEFAULT 1,
                       fehlerart TEXT NOT NULL DEFAULT ''
                   )"""
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ki_aufrufe_zeit ON ki_aufrufe(zeit)")

    def close(self) -> None:
        """Bleibt für bestehende Aufrufer – es gibt keine dauerhaft offene Verbindung mehr."""

    def erfassen(
        self,
        *,
        anbieter: str,
        modell: str,
        aufgabe: str = "",
        eingabe_tokens: int = 0,
        ausgabe_tokens: int = 0,
        dauer_ms: int = 0,
        erfolg: bool = True,
        fehlerart: str = "",
        preis: Preis | None = None,
        zeit: datetime | None = None,
    ) -> None:
        kosten = preis.kosten(eingabe_tokens, ausgabe_tokens) if (preis is not None and erfolg) else None
        with self._lock, self._verbindung() as conn:
            conn.execute(
                "INSERT INTO ki_aufrufe (zeit, anbieter, modell, aufgabe, eingabe_tokens, ausgabe_tokens,"
                " kosten_usd, dauer_ms, erfolg, fehlerart) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ((zeit or datetime.now(timezone.utc)).isoformat(), anbieter, modell, aufgabe,
                 max(0, eingabe_tokens), max(0, ausgabe_tokens), kosten, max(0, dauer_ms), int(erfolg), fehlerart),
            )

    def zusammenfassung(self, tage: int = 30) -> list[VerbrauchsZeile]:
        seit = (datetime.now(timezone.utc) - timedelta(days=tage)).isoformat()
        with self._lock, self._verbindung() as conn:
            zeilen = conn.execute(
                """SELECT anbieter, modell, COUNT(*), SUM(erfolg = 0), SUM(eingabe_tokens), SUM(ausgabe_tokens),
                          SUM(kosten_usd), SUM(erfolg = 1 AND kosten_usd IS NULL), AVG(dauer_ms)
                   FROM ki_aufrufe WHERE zeit >= ? GROUP BY anbieter, modell ORDER BY COUNT(*) DESC""",
                (seit,),
            ).fetchall()
        return [
            VerbrauchsZeile(
                anbieter=z[0], modell=z[1], aufrufe=z[2], fehler=z[3] or 0,
                eingabe_tokens=z[4] or 0, ausgabe_tokens=z[5] or 0,
                kosten_usd=None if (z[7] or 0) > 0 else float(z[6] or 0.0),
                mittlere_dauer_ms=float(z[8] or 0.0),
            )
            for z in zeilen
        ]

    def gesamt(self, tage: int = 30) -> dict[str, int]:
        seit = (datetime.now(timezone.utc) - timedelta(days=tage)).isoformat()
        with self._lock, self._verbindung() as conn:
            z = conn.execute(
                "SELECT COUNT(*), SUM(erfolg = 0), SUM(eingabe_tokens), SUM(ausgabe_tokens)"
                " FROM ki_aufrufe WHERE zeit >= ?", (seit,),
            ).fetchone()
        return {"aufrufe": z[0] or 0, "fehler": z[1] or 0, "eingabe_tokens": z[2] or 0, "ausgabe_tokens": z[3] or 0}
