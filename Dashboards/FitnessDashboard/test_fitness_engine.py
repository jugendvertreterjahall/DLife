"""
Tests für models.py, fitness_engine.py und data_store.py.

Bewusst mit pytest lauffähig (wie test_score_engine.py im
HumanDevelopmentDashboard). Diese Tests sind keine Formsache - sie
verifizieren, dass "Satz speichern", "PR erkennen" und "Statistik" (Punkt
24: keine Demo-Illusion) tatsächlich korrekt rechnen.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from . import fitness_engine as engine
from .data_store import FitnessDataStore
from .exercise_database import suche_uebungen, uebung_nach_id, BUILTIN_UEBUNGEN
from .models import (
    Fitnessziel, KoerperMesswert, SatzEintrag, Workout, WorkoutUebung,
    neue_id,
)


# ---------------------------------------------------------------------------
# SatzEintrag / Workout - Berechnungen
# ---------------------------------------------------------------------------

def test_epley_1rm_formel():
    satz = SatzEintrag(id="s1", gewicht_kg=100, wiederholungen=5)
    assert satz.geschaetztes_1rm() == pytest.approx(100 * (1 + 5 / 30), abs=0.01)


def test_1rm_bei_einer_wiederholung_ist_das_gewicht_selbst():
    satz = SatzEintrag(id="s1", gewicht_kg=140, wiederholungen=1)
    assert satz.geschaetztes_1rm() == 140


def test_volumen_satz_und_workout():
    u = WorkoutUebung(id="u1", uebung_id="x", uebung_name="Bankdrücken")
    u.saetze.append(SatzEintrag(id="s1", gewicht_kg=60, wiederholungen=10, erledigt=True))
    u.saetze.append(SatzEintrag(id="s2", gewicht_kg=70, wiederholungen=8, erledigt=True))
    u.saetze.append(SatzEintrag(id="s3", gewicht_kg=75, wiederholungen=6, erledigt=False))  # nicht erledigt
    assert u.volumen() == 60 * 10 + 70 * 8  # unerledigter Satz zählt nicht

    w = Workout(id="w1", name="Push", datum="2026-01-01")
    w.uebungen.append(u)
    assert w.volumen() == u.volumen()
    assert w.anzahl_saetze() == 2  # nur erledigte
    assert w.anzahl_saetze(nur_erledigt=False) == 3


def test_workout_dauer():
    w = Workout(id="w1", name="Push", datum="2026-01-01",
                startzeit="2026-01-01T18:00:00", endzeit="2026-01-01T19:15:00")
    assert w.dauer_minuten() == 75.0


def test_betroffene_muskelgruppen_ignoriert_uebersprungene():
    w = Workout(id="w1", name="Push", datum="2026-01-01")
    w.uebungen.append(WorkoutUebung(id="u1", uebung_id="a", uebung_name="Bankdrücken", muskelgruppe="Brust"))
    w.uebungen.append(WorkoutUebung(id="u2", uebung_id="b", uebung_name="Dips", muskelgruppe="Trizeps",
                                     uebersprungen=True))
    assert w.betroffene_muskelgruppen() == ["Brust"]


# ---------------------------------------------------------------------------
# Workout-Lebenszyklus
# ---------------------------------------------------------------------------

def test_workout_lebenszyklus():
    w = engine.neues_workout("Push Day")
    assert w.status == "geplant"
    engine.workout_starten(w)
    assert w.status == "laufend" and w.startzeit is not None
    ue = engine.uebung_zu_workout_hinzufuegen(w, "brust_bankdruecken", "Bankdrücken", "Brust")
    satz = engine.satz_hinzufuegen(ue, 80, 8)
    assert satz.erledigt is False
    engine.satz_abschliessen(satz)
    assert satz.erledigt is True and satz.zeitstempel is not None
    engine.workout_abschliessen(w)
    assert w.status == "abgeschlossen" and w.endzeit is not None


# ---------------------------------------------------------------------------
# PR-Erkennung (Punkt 10)
# ---------------------------------------------------------------------------

def _abgeschlossenes_workout(uebung_id, uebung_name, saetze_gewicht_wdh, datum="2026-01-01"):
    w = Workout(id=neue_id(), name="Test", datum=datum, status="abgeschlossen")
    ue = WorkoutUebung(id=neue_id(), uebung_id=uebung_id, uebung_name=uebung_name, muskelgruppe="Brust")
    for gewicht, wdh in saetze_gewicht_wdh:
        ue.saetze.append(SatzEintrag(id=neue_id(), gewicht_kg=gewicht, wiederholungen=wdh, erledigt=True))
    w.uebungen.append(ue)
    return w


def test_erstes_mal_einer_uebung_erzeugt_keinen_rekord_nur_die_basis():
    w1 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(60, 10), (70, 8), (75, 6)])
    neue_rekorde, bestwerte = engine.pruefe_neue_rekorde(w1, {})
    assert neue_rekorde == []
    assert bestwerte["brust_bankdruecken"]["max_gewicht"] == 75


def test_hoeheres_gewicht_ist_ein_max_gewicht_rekord():
    w1 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 6)], datum="2026-01-01")
    _, bestwerte = engine.pruefe_neue_rekorde(w1, {})

    w2 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(80, 5)], datum="2026-01-08")
    neue_rekorde, bestwerte2 = engine.pruefe_neue_rekorde(w2, bestwerte)

    typen = [r.typ for r in neue_rekorde]
    assert "max_gewicht" in typen
    assert bestwerte2["brust_bankdruecken"]["max_gewicht"] == 80


def test_mehr_wiederholungen_beim_gleichen_gewicht_ist_wiederholungsrekord():
    # Entspricht dem Beispiel aus Punkt 10: 75 kg x 7 statt bisher 75 kg x 6.
    w1 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 6)], datum="2026-01-01")
    _, bestwerte = engine.pruefe_neue_rekorde(w1, {})

    w2 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 7)], datum="2026-01-08")
    neue_rekorde, _ = engine.pruefe_neue_rekorde(w2, bestwerte)

    treffer = [r for r in neue_rekorde if r.typ == "wiederholungsrekord"]
    assert len(treffer) == 1
    assert treffer[0].wert == 7
    assert "+1" in treffer[0].kontext


def test_gleiche_leistung_ist_kein_neuer_rekord():
    w1 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 6)], datum="2026-01-01")
    _, bestwerte = engine.pruefe_neue_rekorde(w1, {})
    w2 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 6)], datum="2026-01-08")
    neue_rekorde, _ = engine.pruefe_neue_rekorde(w2, bestwerte)
    assert neue_rekorde == []


def test_volumen_rekord_pro_session():
    w1 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken",
                                   [(60, 10), (60, 10)], datum="2026-01-01")  # 1200 kg
    _, bestwerte = engine.pruefe_neue_rekorde(w1, {})
    w2 = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken",
                                   [(60, 10), (60, 10), (60, 10)], datum="2026-01-08")  # 1800 kg
    neue_rekorde, _ = engine.pruefe_neue_rekorde(w2, bestwerte)
    volumen_treffer = [r for r in neue_rekorde if r.typ == "volumen"]
    assert len(volumen_treffer) == 1
    assert volumen_treffer[0].wert == 1800


# ---------------------------------------------------------------------------
# Zielfortschritt (Punkt 12)
# ---------------------------------------------------------------------------

def test_zielfortschritt_gewicht_beispiel_aus_auftrag():
    # Punkt 12: Ziel 100 kg Bankdrücken, aktuell 80 kg -> Fortschritt 80%.
    ziel = Fitnessziel(id="z1", titel="Bankdrücken: 100 kg", typ="uebung_gewicht",
                        zielwert=100, uebung_id="brust_bankdruecken")
    bestwerte = {"brust_bankdruecken": {"max_gewicht": 80.0}}
    assert engine.ziel_fortschritt(ziel, [], bestwerte) == pytest.approx(0.8)


def test_zielfortschritt_wird_bei_erreichen_auf_1_gedeckelt():
    ziel = Fitnessziel(id="z1", titel="Bankdrücken: 100 kg", typ="uebung_gewicht",
                        zielwert=100, uebung_id="x")
    bestwerte = {"x": {"max_gewicht": 120.0}}
    assert engine.ziel_fortschritt(ziel, [], bestwerte) == 1.0


def test_zielfortschritt_trainingsanzahl():
    heute = engine.heute_iso if hasattr(engine, "heute_iso") else None
    from .models import heute_iso
    ziel = Fitnessziel(id="z1", titel="20 Trainings in 30 Tagen", typ="trainingsanzahl",
                        zielwert=20, zeitraum_tage=30)
    workouts = [_abgeschlossenes_workout("x", "x", [(10, 10)], datum=heute_iso()) for _ in range(5)]
    assert engine.ziel_fortschritt(ziel, workouts, {}) == pytest.approx(5 / 20)


# ---------------------------------------------------------------------------
# Trainingsserien & Achievements (Punkt 13)
# ---------------------------------------------------------------------------

def test_laengste_trainingsserie_erkennt_luecken():
    workouts = [
        _abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-01"),
        _abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-02"),
        _abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-03"),
        _abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-10"),  # Lücke
    ]
    assert engine.laengste_trainingsserie(workouts) == 3


def test_erstes_training_achievement_schaltet_frei():
    workouts = [_abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-01")]
    achievements = engine.pruefe_achievements(workouts, [], [])
    frei = {a.id for a in achievements if a.freigeschaltet}
    assert "erstes_training" in frei
    assert "10_trainings" not in frei


def test_neu_freigeschaltete_erkennt_nur_den_unterschied():
    alt = engine.pruefe_achievements([], [], [])
    workouts = [_abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-01")]
    neu = engine.pruefe_achievements(workouts, [], alt)
    frisch = engine.neu_freigeschaltete(alt, neu)
    assert [a.id for a in frisch] == ["erstes_training"]


def test_einmal_freigeschaltetes_achievement_bleibt_frei():
    workouts = [_abgeschlossenes_workout("x", "x", [(10, 10)], datum="2026-01-01")]
    erste_pruefung = engine.pruefe_achievements(workouts, [], [])
    # Zweite Prüfung ohne die Workouts (z.B. nach Löschen) - soll trotzdem frei bleiben.
    zweite_pruefung = engine.pruefe_achievements([], [], erste_pruefung)
    frei = {a.id for a in zweite_pruefung if a.freigeschaltet}
    assert "erstes_training" in frei


# ---------------------------------------------------------------------------
# Statistiken
# ---------------------------------------------------------------------------

def test_statistik_zeitraum_aggregiert_korrekt():
    from .models import heute_iso
    workouts = [
        _abgeschlossenes_workout("x", "x", [(50, 10), (50, 10)], datum=heute_iso()),
        _abgeschlossenes_workout("x", "x", [(50, 10)], datum=heute_iso()),
    ]
    stats = engine.statistik_zeitraum(workouts, tage=7)
    assert stats["trainingsanzahl"] == 2
    assert stats["gesamtvolumen_kg"] == 50 * 10 * 3
    assert stats["saetze_gesamt"] == 3
    assert stats["wiederholungen_gesamt"] == 30


# ---------------------------------------------------------------------------
# to_dict / from_dict Round-Trip
# ---------------------------------------------------------------------------

def test_workout_to_dict_from_dict_roundtrip():
    w = engine.neues_workout("Push Day")
    ue = engine.uebung_zu_workout_hinzufuegen(w, "brust_bankdruecken", "Bankdrücken", "Brust")
    satz = engine.satz_hinzufuegen(ue, 80, 8, rir=2)
    engine.satz_abschliessen(satz)

    kopie = Workout.from_dict(w.to_dict())
    assert kopie.id == w.id
    assert kopie.uebungen[0].saetze[0].gewicht_kg == 80
    assert kopie.uebungen[0].saetze[0].erledigt is True
    assert kopie.volumen() == w.volumen()


# ---------------------------------------------------------------------------
# Persistenz (data_store.py) - echte Dateien in einem Temp-Verzeichnis
# ---------------------------------------------------------------------------

def test_data_store_workout_speichern_und_laden():
    with tempfile.TemporaryDirectory() as tmp:
        store = FitnessDataStore(Path(tmp))
        w = engine.neues_workout("Push Day")
        store.workout_speichern(w)

        geladen = store.alle_workouts()
        assert len(geladen) == 1
        assert geladen[0].id == w.id
        assert geladen[0].name == "Push Day"


def test_data_store_umbenennen_erzeugt_keine_karteileiche():
    with tempfile.TemporaryDirectory() as tmp:
        store = FitnessDataStore(Path(tmp))
        w = engine.neues_workout("Altname")
        store.workout_speichern(w)
        w.name = "Neuer Name"
        store.workout_speichern(w)

        dateien = list(store.workouts_ordner.glob("*.json"))
        assert len(dateien) == 1  # alte Datei wurde entfernt, nicht dupliziert
        geladen = store.alle_workouts()
        assert geladen[0].name == "Neuer Name"


def test_data_store_namenskollision_zwischen_verschiedenen_workouts():
    with tempfile.TemporaryDirectory() as tmp:
        store = FitnessDataStore(Path(tmp))
        w1 = engine.neues_workout("Push Day")
        w2 = engine.neues_workout("Push Day")  # gleicher Name, andere ID
        store.workout_speichern(w1)
        store.workout_speichern(w2)
        assert len(store.alle_workouts()) == 2


def test_data_store_koerpermesswerte():
    with tempfile.TemporaryDirectory() as tmp:
        store = FitnessDataStore(Path(tmp))
        store.koerpermesswert_hinzufuegen(
            KoerperMesswert(id=neue_id(), datum="2026-01-01", koerpergewicht_kg=82.5))
        store.koerpermesswert_hinzufuegen(
            KoerperMesswert(id=neue_id(), datum="2026-01-08", koerpergewicht_kg=82.0))
        alle = store.koerpermesswerte_laden()
        assert len(alle) == 2
        assert alle[0].datum == "2026-01-01"  # sortiert


def test_data_store_rekorde_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        store = FitnessDataStore(Path(tmp))
        w = _abgeschlossenes_workout("brust_bankdruecken", "Bankdrücken", [(75, 6)])
        neue_rekorde, bestwerte = engine.pruefe_neue_rekorde(w, {})
        store.rekorde_speichern(bestwerte, neue_rekorde)

        geladen = store.rekorde_laden()
        assert geladen["bestwerte"]["brust_bankdruecken"]["max_gewicht"] == 75


# ---------------------------------------------------------------------------
# Übungsdatenbank
# ---------------------------------------------------------------------------

def test_uebungsdatenbank_hat_alle_muskelgruppen_abgedeckt():
    from .models import MUSKELGRUPPEN
    vorhandene_gruppen = {u.muskelgruppe for u in BUILTIN_UEBUNGEN}
    fehlend = set(MUSKELGRUPPEN) - vorhandene_gruppen
    assert not fehlend, f"Keine Übung für: {fehlend}"


def test_uebungsdatenbank_ids_sind_eindeutig():
    ids = [u.id for u in BUILTIN_UEBUNGEN]
    assert len(ids) == len(set(ids))


def test_suche_uebungen_nach_name():
    treffer = suche_uebungen(suchtext="bankdrücken")
    namen = {u.name.lower() for u in treffer}
    assert any("bankdrücken" in n for n in namen)


def test_suche_uebungen_nach_muskelgruppe_und_equipment():
    treffer = suche_uebungen(muskelgruppe="Beine".replace("Beine", "Quadrizeps"), equipment="Maschine")
    assert all(u.muskelgruppe == "Quadrizeps" and u.equipment == "Maschine" for u in treffer)
    assert len(treffer) > 0


def test_uebung_nach_id_findet_eingebaute_uebung():
    u = uebung_nach_id("brust_bankdruecken")
    assert u is not None and u.name == "Bankdrücken"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
