"""Was dieser Rechner für lokale KI-Modelle mitbringt (E41): Arbeitsspeicher, Grafik, freier Speicherplatz.

Nur lesend und ohne Netz. Arbeitsspeicher über die Betriebssystem-API, Grafikkarten unter Windows aus der Registry
(Gerätename und eigener Grafikspeicher), Speicherplatz des Laufwerks, auf dem Ollama seine Modelle ablegt. Was nicht
ermittelbar ist, bleibt ``None`` – die Empfehlung fällt dann vorsichtig aus.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

GIB = 1024 ** 3
_GRAFIK_KLASSE = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
# Eigene Grafikkarten (eigener Speicher) – alles andere gilt als integriert (teilt sich den Arbeitsspeicher).
_DEDIZIERT = re.compile(r"geforce|\brtx\b|\bgtx\b|quadro|tesla|radeon\s+(rx|pro|r9|r7|vii)|arc\S*\s+[ab]\d{3}", re.IGNORECASE)
_IGNORIEREN = re.compile(r"basic display|basic render|remote display|virtual|parsec|displaylink|citrix|vmware|hyper-v",
                         re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Grafik:
    name: str
    speicher_gb: float | None        # eigener Grafikspeicher (VRAM); bei integrierter Grafik nur der reservierte Teil
    dediziert: bool


@dataclass(frozen=True, slots=True)
class RechnerProfil:
    ram_gb: float | None
    grafik: tuple[Grafik, ...] = ()
    speicher_frei_gb: float | None = None
    modellordner: str = ""

    @property
    def dedizierte_grafik(self) -> Grafik | None:
        kandidaten = [g for g in self.grafik if g.dediziert]
        return max(kandidaten, key=lambda g: g.speicher_gb or 0.0, default=None)

    @property
    def vram_gb(self) -> float:
        """Grafikspeicher der besten eigenen Grafikkarte (0, wenn es keine gibt)."""
        grafik = self.dedizierte_grafik
        return float(grafik.speicher_gb or 0.0) if grafik else 0.0

    def grafik_text(self) -> str:
        if not self.grafik:
            return "Grafik nicht ermittelbar"
        teile = []
        for g in self.grafik:
            if g.dediziert:
                teile.append(f"{g.name} (eigene Grafikkarte" + (f", {g.speicher_gb:g} GB)" if g.speicher_gb else ")"))
            else:
                teile.append(f"{g.name} (integriert)")
        return " · ".join(teile)


def ist_dediziert(name: str, speicher_gb: float | None) -> bool:
    return bool(_DEDIZIERT.search(name or ""))


def _grafik_windows() -> list[Grafik]:
    import winreg

    ergebnis: list[Grafik] = []
    try:
        klasse = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _GRAFIK_KLASSE)
    except OSError:
        return ergebnis
    with klasse:
        index = 0
        while True:
            try:
                unterschluessel = winreg.EnumKey(klasse, index)
            except OSError:
                break
            index += 1
            if not unterschluessel.isdigit():
                continue
            try:
                with winreg.OpenKey(klasse, unterschluessel) as geraet:
                    name = str(winreg.QueryValueEx(geraet, "DriverDesc")[0]).strip()
                    speicher = None
                    for wert in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                        try:
                            roh = winreg.QueryValueEx(geraet, wert)[0]
                        except OSError:
                            continue
                        zahl = int.from_bytes(roh[:8], "little") if isinstance(roh, bytes) else int(roh)
                        if zahl > 0:
                            speicher = round(zahl / GIB, 1)
                            break
            except (OSError, ValueError, TypeError):
                continue
            if not name or _IGNORIEREN.search(name) or any(g.name == name for g in ergebnis):
                continue
            ergebnis.append(Grafik(name=name, speicher_gb=speicher, dediziert=ist_dediziert(name, speicher)))
    return ergebnis


def grafik_ermitteln() -> list[Grafik]:
    if sys.platform != "win32":
        return []
    try:
        return _grafik_windows()
    except Exception:                    # noqa: BLE001 – Hardwareabfrage darf DLife nie stören
        return []


def arbeitsspeicher_gb() -> float | None:
    from src.application.services.telemetrie import _arbeitsspeicher

    gesamt_mb, _frei = _arbeitsspeicher()
    return round(gesamt_mb / 1024, 1) if gesamt_mb else None


def ollama_modellordner() -> Path:
    """Wo Ollama Modelle ablegt: ``OLLAMA_MODELS`` oder ``~/.ollama/models``."""
    eigener = os.environ.get("OLLAMA_MODELS", "").strip()
    return Path(eigener).expanduser() if eigener else Path.home() / ".ollama" / "models"


def speicher_frei_gb(pfad: Path) -> float | None:
    """Freier Platz auf dem Laufwerk von ``pfad`` (der nächste vorhandene übergeordnete Ordner zählt)."""
    ort = Path(pfad)
    while not ort.exists() and ort.parent != ort:
        ort = ort.parent
    try:
        return round(shutil.disk_usage(ort).free / GIB, 1)
    except OSError:
        return None


def ermitteln(modellordner: Path | None = None) -> RechnerProfil:
    ordner = modellordner or ollama_modellordner()
    return RechnerProfil(ram_gb=arbeitsspeicher_gb(), grafik=tuple(grafik_ermitteln()),
                         speicher_frei_gb=speicher_frei_gb(ordner), modellordner=str(ordner))
