"""Nutzungszähler und Systemstatus für das Administrationszentrum.

Datenschutz durch Aufbau, nicht durch Versprechen:

* Gezählt wird nur, DASS ein Bereich an einem Tag geöffnet wurde (Zähler je Tag,
  Bereich und Konto) sowie Programmstarts. Keine Inhalte, keine Suchbegriffe,
  keine Uhrzeiten, keine Klickpfade.
* Das Administrationszentrum zeigt Modulnutzung nur als Summe über alle Konten.
  Je Konto sichtbar sind: Rolle, Status, letzte Anmeldung, aktive Tage, belegter
  Speicher. Mehr gibt die Datenbank bewusst nicht her.
* Die Daten liegen lokal in ``Daten/System/dlive_system.db`` und werden nirgendwohin
  übertragen. Zähler älter als ``AUFBEWAHRUNG_TAGE`` werden gelöscht.

Hinweis: Bei sehr wenigen Konten lassen Summen Rückschlüsse auf Einzelne zu. Das
ist bei einer Familien-/Einzelplatzinstallation nicht vermeidbar und steht so im
Administrationszentrum.
"""
from __future__ import annotations

import ctypes
import logging
import os
import platform
import shutil
import sqlite3
import sys
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from src.core import paths
from src.core.version import __version__

log = logging.getLogger(__name__)

AUFBEWAHRUNG_TAGE = 180
START = "__start__"


@dataclass(frozen=True, slots=True)
class Kennzahlen:
    registriert: int
    aktiv_7_tage: int
    aktiv_30_tage: int
    starts_30_tage: int
    modul_aufrufe_30_tage: tuple[tuple[str, int], ...]      # Summe über alle Konten
    aktive_tage_je_konto: dict[str, int]                    # Konto-ID → Tage mit Nutzung (30 Tage)
    aufrufe_je_tag: tuple[tuple[str, int], ...]             # letzte 14 Tage, Summe


class Nutzungszaehler:
    def __init__(self, db_pfad: Path | None = None, heute: Callable[[], date] = date.today):
        from src.application.services.benutzer import DB_NAME

        self._pfad = Path(db_pfad) if db_pfad else paths.system_dir() / DB_NAME
        self._pfad.parent.mkdir(parents=True, exist_ok=True)
        self._heute = heute
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._pfad, check_same_thread=False, timeout=10.0)
        with self._conn:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS nutzung (
                       tag TEXT NOT NULL, benutzer_id TEXT NOT NULL, modul TEXT NOT NULL,
                       aufrufe INTEGER NOT NULL DEFAULT 0,
                       PRIMARY KEY (tag, benutzer_id, modul))"""
            )
            self._conn.execute("DELETE FROM nutzung WHERE tag < ?",
                               ((self._heute() - timedelta(days=AUFBEWAHRUNG_TAGE)).isoformat(),))

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def erfassen(self, benutzer_id: str, modul: str) -> None:
        """Zählt einen Aufruf. Fehler hier dürfen die Anwendung nie stören."""
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    "INSERT INTO nutzung (tag, benutzer_id, modul, aufrufe) VALUES (?,?,?,1) "
                    "ON CONFLICT(tag, benutzer_id, modul) DO UPDATE SET aufrufe = aufrufe + 1",
                    (self._heute().isoformat(), benutzer_id, modul[:60]),
                )
        except sqlite3.Error:
            log.exception("Nutzungszähler konnte nicht schreiben")

    def start_erfassen(self, benutzer_id: str) -> None:
        self.erfassen(benutzer_id, START)

    def kennzahlen(self, registriert: int) -> Kennzahlen:
        heute = self._heute()
        seit_7, seit_30, seit_14 = ((heute - timedelta(days=n)).isoformat() for n in (6, 29, 13))
        with self._lock:
            c = self._conn
            aktiv_7 = c.execute("SELECT COUNT(DISTINCT benutzer_id) FROM nutzung WHERE tag >= ?", (seit_7,)).fetchone()[0]
            aktiv_30 = c.execute("SELECT COUNT(DISTINCT benutzer_id) FROM nutzung WHERE tag >= ?", (seit_30,)).fetchone()[0]
            starts = c.execute("SELECT COALESCE(SUM(aufrufe), 0) FROM nutzung WHERE tag >= ? AND modul = ?", (seit_30, START)).fetchone()[0]
            module = c.execute(
                "SELECT modul, SUM(aufrufe) FROM nutzung WHERE tag >= ? AND modul != ? GROUP BY modul ORDER BY SUM(aufrufe) DESC, modul",
                (seit_30, START)).fetchall()
            tage = c.execute("SELECT benutzer_id, COUNT(DISTINCT tag) FROM nutzung WHERE tag >= ? GROUP BY benutzer_id", (seit_30,)).fetchall()
            verlauf = dict(c.execute(
                "SELECT tag, SUM(aufrufe) FROM nutzung WHERE tag >= ? AND modul != ? GROUP BY tag", (seit_14, START)).fetchall())
        je_tag = tuple(((heute - timedelta(days=n)).isoformat(), int(verlauf.get((heute - timedelta(days=n)).isoformat(), 0)))
                       for n in range(13, -1, -1))
        return Kennzahlen(
            registriert=registriert, aktiv_7_tage=aktiv_7, aktiv_30_tage=aktiv_30, starts_30_tage=int(starts),
            modul_aufrufe_30_tage=tuple((m, int(a)) for m, a in module),
            aktive_tage_je_konto={k: int(t) for k, t in tage}, aufrufe_je_tag=je_tag,
        )

    def konto_entfernen(self, benutzer_id: str) -> None:
        """Löscht die Zähler eines Kontos (Teil der Kontolöschung)."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM nutzung WHERE benutzer_id = ?", (benutzer_id,))


# --------------------------------------------------------------------------- Systemstatus
@dataclass(frozen=True, slots=True)
class Systemstatus:
    version: str
    python: str
    betriebssystem: str
    cpu_kerne: int
    ram_gesamt_mb: int | None
    ram_frei_mb: int | None
    platte_gesamt_gb: float
    platte_frei_gb: float
    datenstamm: str
    portabel: bool


def _arbeitsspeicher() -> tuple[int | None, int | None]:
    """(gesamt, frei) in MB – ohne Zusatzpaket; ``None``, wenn das System es nicht verrät."""
    try:
        if os.name == "nt":
            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None, None
            return int(status.ullTotalPhys // 2 ** 20), int(status.ullAvailPhys // 2 ** 20)
        seite = os.sysconf("SC_PAGE_SIZE")
        gesamt = os.sysconf("SC_PHYS_PAGES") * seite // 2 ** 20
        try:
            frei = os.sysconf("SC_AVPHYS_PAGES") * seite // 2 ** 20
        except (ValueError, OSError):
            frei = None                                   # macOS kennt SC_AVPHYS_PAGES nicht
        return int(gesamt), frei
    except (ValueError, OSError, AttributeError):
        return None, None


def systemstatus() -> Systemstatus:
    stamm = paths.base_data_dir()
    stamm.mkdir(parents=True, exist_ok=True)
    platte = shutil.disk_usage(stamm)
    gesamt, frei = _arbeitsspeicher()
    return Systemstatus(
        version=__version__,
        python=f"{platform.python_implementation()} {platform.python_version()}",
        betriebssystem=f"{platform.system()} {platform.release()} ({platform.machine()})",
        cpu_kerne=os.cpu_count() or 1,
        ram_gesamt_mb=gesamt, ram_frei_mb=frei,
        platte_gesamt_gb=round(platte.total / 2 ** 30, 1), platte_frei_gb=round(platte.free / 2 ** 30, 1),
        datenstamm=str(stamm),
        portabel=_liegt_unter(stamm, paths.app_root()),
    )


def _liegt_unter(pfad: Path, wurzel: Path) -> bool:
    try:
        pfad.resolve().relative_to(wurzel.resolve())
        return True
    except ValueError:
        return False


def ordnergroesse_mb(ordner: Path, ausser: tuple[str, ...] = ()) -> float:
    """Belegter Speicher eines Ordners – liest nur Dateigrößen, nie Inhalte."""
    summe = 0
    try:
        for wurzel, verzeichnisse, dateien in os.walk(ordner):
            if Path(wurzel) == Path(ordner):
                verzeichnisse[:] = [v for v in verzeichnisse if v not in ausser]
            for datei in dateien:
                try:
                    summe += os.path.getsize(os.path.join(wurzel, datei))
                except OSError:
                    continue
    except OSError:
        return 0.0
    return round(summe / 2 ** 20, 1)


def fehler_im_protokoll(zeilen: list[str], stunden: int = 24, jetzt: datetime | None = None) -> tuple[int, int]:
    """(Fehler, Warnungen) der letzten ``stunden`` aus Logzeilen im DLive-Format."""
    grenze = (jetzt or datetime.now()) - timedelta(hours=stunden)
    fehler = warnungen = 0
    for zeile in zeilen:
        try:
            zeit = datetime.strptime(zeile[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if zeit < grenze:
            continue
        if " ERROR " in zeile or " CRITICAL" in zeile:
            fehler += 1
        elif " WARNING" in zeile:
            warnungen += 1
    return fehler, warnungen


def laufzeit_info() -> dict[str, str]:
    return {"Interpreter": sys.executable, "Programmordner": str(paths.app_root()), "Protokolle": str(paths.log_dir())}
