"""
Generische Speicherschicht für Nutzer-Einträge (Sleep/Academic/Development/
Social/Finance) - ein JSON-Ordner pro Säule unter HumanDevelopment_Ordner/,
ein JSON-File pro Eintrag (Muster: "<Datum>.json", bei Kollision am selben
Tag "<Datum>_2.json" usw. - gleiche Idee wie an anderen Stellen in DLive,
siehe z.B. _freier_todo_dateipfad in der Hauptdatei).

Diese Datei kennt keine Bewertungslogik (Abschnitt 32) - nur speichern/
laden/löschen. Die Score-Berechnung je Säule steht in data_store.py.
"""

import json
from datetime import date, datetime, timedelta
from pathlib import Path


ORDNER_NAMEN = {
    "sleep": "Sleep_Eintraege",
    "academic": "Academic_Eintraege",
    "development": "Development_Eintraege",
    "social": "Social_Eintraege",
    "finance": "Finance_Eintraege",
}


def eintraege_ordner(hd_ordner: Path, pillar_key: str) -> Path:
    return hd_ordner / ORDNER_NAMEN[pillar_key]


def ist_gueltiges_datum(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


def ist_gueltige_uhrzeit(text: str) -> bool:
    try:
        datetime.strptime(text, "%H:%M")
        return True
    except (ValueError, TypeError):
        return False


def eintrag_speichern(ordner: Path, daten: dict) -> Path:
    """Speichert einen neuen Eintrag. Dateiname ist datumsbasiert, damit
    mehrere Einträge am selben Tag möglich sind (z.B. zwei Schulnoten an
    einem Tag), ohne sich gegenseitig zu überschreiben."""
    ordner.mkdir(parents=True, exist_ok=True)
    datum = daten.get("datum") or date.today().isoformat()
    daten = dict(daten)
    daten["datum"] = datum
    daten["_gespeichert_am"] = datetime.now().isoformat(timespec="seconds")

    pfad = ordner / f"{datum}.json"
    zaehler = 2
    while pfad.exists():
        pfad = ordner / f"{datum}_{zaehler}.json"
        zaehler += 1

    with pfad.open("w", encoding="utf-8") as f:
        json.dump(daten, f, indent=2, ensure_ascii=False)
    return pfad


def alle_eintraege(ordner: Path) -> list:
    """Gibt [(Pfad, Daten-Dict), ...] zurück, neueste zuerst."""
    if not ordner.exists():
        return []
    eintraege = []
    for pfad in ordner.glob("*.json"):
        try:
            with pfad.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        eintraege.append((pfad, daten))
    eintraege.sort(
        key=lambda pd: (pd[1].get("datum", ""), pd[1].get("_gespeichert_am", "")),
        reverse=True,
    )
    return eintraege


def eintraege_seit(ordner: Path, tage: int) -> list:
    """Nur die Daten-Dicts (ohne Pfad) der letzten `tage` Tage."""
    grenze = (date.today() - timedelta(days=tage)).isoformat()
    return [daten for _, daten in alle_eintraege(ordner) if daten.get("datum", "") >= grenze]


def eintrag_loeschen(pfad: Path) -> None:
    if pfad.exists():
        pfad.unlink()
