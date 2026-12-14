"""
Einstellungen, die sich SELTEN ändern (im Gegensatz zu den häufigen
Einträgen aus entries_store.py) - z.B. Bildungsstufe, Schlafziel, Anzahl
enger Freunde, Financial-Literacy-Selbsteinschätzung. Eine einzige JSON-
Datei für alle 5 Säulen, damit nicht für jede Kleinigkeit ein eigener
Ordner entsteht - diese Werte werden typischerweise einmal gesetzt und
höchstens gelegentlich aktualisiert, nicht täglich neu erfasst.
"""

import json
from pathlib import Path

DATEINAME = "profil_einstellungen.json"

STANDARD = {
    "sleep": {"ziel_stunden": 8.0},
    "academic": {"bildungsstufe": "", "geburtsjahr": None},
    "social": {"anzahl_freunde": None},
    "finance": {"finanzwissen_pct": None},
}


def _pfad(hd_ordner: Path) -> Path:
    return hd_ordner / DATEINAME


def laden(hd_ordner: Path) -> dict:
    pfad = _pfad(hd_ordner)
    ergebnis = {k: dict(v) for k, v in STANDARD.items()}
    if not pfad.exists():
        return ergebnis
    try:
        with pfad.open("r", encoding="utf-8") as f:
            gespeichert = json.load(f)
    except (json.JSONDecodeError, OSError):
        return ergebnis
    for key, werte in gespeichert.items():
        if key in ergebnis and isinstance(werte, dict):
            ergebnis[key].update(werte)
    return ergebnis


def speichern(hd_ordner: Path, einstellungen: dict) -> None:
    hd_ordner.mkdir(parents=True, exist_ok=True)
    with _pfad(hd_ordner).open("w", encoding="utf-8") as f:
        json.dump(einstellungen, f, indent=2, ensure_ascii=False)


def teil_speichern(hd_ordner: Path, pillar_key: str, werte: dict) -> None:
    """Aktualisiert nur den Teil EINER Säule, ohne die anderen zu berühren."""
    aktuell = laden(hd_ordner)
    aktuell.setdefault(pillar_key, {}).update(werte)
    speichern(hd_ordner, aktuell)
