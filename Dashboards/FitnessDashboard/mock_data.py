"""
Entwicklungs-/Test-Hilfsdaten für die Fitness-Sektion.

WICHTIG: Ausschließlich zum manuellen Testen der UI während der
Entwicklung gedacht (Punkt 24 des Fitness-Auftrags: "keine Fake-Daten
verwenden, wenn echte Daten möglich sind" - entspricht dem bestehenden
mock_data.py-Muster im HumanDevelopmentDashboard). testdaten_erzeugen()
wird an keiner Stelle automatisch aufgerufen; der reguläre Programmstart
lädt ausschließlich echte, vom Nutzer gespeicherte Daten.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from . import fitness_engine as engine
from .data_store import FitnessDataStore
from .exercise_database import uebung_nach_id
from .models import SatzEintrag, Workout, WorkoutUebung, neue_id


def testdaten_erzeugen(store: FitnessDataStore, anzahl_workouts: int = 12) -> None:
    """Erzeugt `anzahl_workouts` plausible, abgeschlossene Beispiel-Workouts
    in `store` - nur zum manuellen Testen aus einer Python-Konsole heraus
    aufrufen. Wird von der App selbst nie automatisch ausgeführt."""
    push = ["brust_bankdruecken", "schulter_druecken", "trizeps_pushdown"]
    pull = ["ruecken_klimmzuege", "ruecken_kabelrudern", "bizeps_kh_curls"]
    legs = ["quadrizeps_kniebeugen", "beinbeuger_rumaenisches_kreuzheben", "waden_stehend"]
    plaene = [("Push", push), ("Pull", pull), ("Legs", legs)]

    start_gewichte = {uid: random.uniform(20, 60) for uid in push + pull + legs}
    heute = date.today()

    for i in range(anzahl_workouts):
        name, uebungs_ids = plaene[i % 3]
        datum = (heute - timedelta(days=(anzahl_workouts - i) * 3)).isoformat()
        w = Workout(id=neue_id(), name=f"{name}-Tag", datum=datum, status="abgeschlossen",
                    startzeit=f"{datum}T18:00:00", endzeit=f"{datum}T19:10:00")
        for uid in uebungs_ids:
            uebung = uebung_nach_id(uid)
            ue = WorkoutUebung(id=neue_id(), uebung_id=uid,
                                uebung_name=uebung.name if uebung else uid,
                                muskelgruppe=uebung.muskelgruppe if uebung else "")
            fortschritt = start_gewichte[uid] + i * random.uniform(0.5, 1.5)
            for satz_nr in range(3):
                ue.saetze.append(SatzEintrag(
                    id=neue_id(), gewicht_kg=round(fortschritt - satz_nr * 2.5, 1),
                    wiederholungen=random.randint(6, 10), erledigt=True,
                    zeitstempel=f"{datum}T18:{20 + satz_nr * 15:02d}:00",
                ))
            w.uebungen.append(ue)
        store.workout_speichern(w)

    # Rekorde & Achievements aus den erzeugten Testdaten ableiten, damit die
    # UI auch dort echte (aus den Testdaten berechnete) Werte zeigt.
    alle = store.alle_workouts()
    bestwerte: dict = {}
    verlauf = []
    for w in sorted(alle, key=lambda w: w.datum):
        neue_rekorde, bestwerte = engine.pruefe_neue_rekorde(w, bestwerte)
        verlauf.extend(neue_rekorde)
    store.rekorde_speichern(bestwerte, verlauf)
    achievements = engine.pruefe_achievements(alle, verlauf, [])
    store.achievements_speichern(achievements)


if __name__ == "__main__":
    import sys
    import tempfile
    from pathlib import Path

    ziel = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
    testdaten_erzeugen(FitnessDataStore(ziel))
    print(f"Testdaten erzeugt unter: {ziel / 'Fitness_Ordner'}")
