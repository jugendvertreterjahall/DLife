"""
Berechnungs- und Auswertungslogik der Fitness-Sektion.

Reine Funktionen auf Basis der Datenklassen aus models.py - kein
Dateizugriff (übernimmt data_store.py), keine UI. Entspricht dem
bestehenden Muster von score_engine.py im HumanDevelopmentDashboard.

Deckt ab: Volumen-/1RM-Berechnung, automatische PR-Erkennung (Punkt 10),
Zielfortschritt (Punkt 12), Achievement-Freischaltung (Punkt 13),
Zeitraum-Statistiken (Punkt 8) sowie eine strukturierte KI-Kontext-
Zusammenfassung als sauberer Ansatzpunkt für eine spätere Jarvis-Anbindung
(Punkt 15) - reine Datenaufbereitung, keine KI-Logik.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from .models import (
    Achievement, Fitnessziel, PersoenlicherRekord, SatzEintrag, Workout,
    WorkoutUebung, heute_iso, jetzt_iso, neue_id,
)

ZEITRAEUME: dict[str, Optional[int]] = {
    "7 Tage": 7, "30 Tage": 30, "3 Monate": 90, "6 Monate": 182,
    "1 Jahr": 365, "Gesamt": None,
}


# ---------------------------------------------------------------------------
# Workout-Lebenszyklus
# ---------------------------------------------------------------------------

def neues_workout(name: str, datum: Optional[str] = None,
                   plan_id: Optional[str] = None,
                   plan_name: Optional[str] = None) -> Workout:
    return Workout(id=neue_id(), name=name or "Training",
                    datum=datum or heute_iso(), plan_id=plan_id, plan_name=plan_name)


def workout_starten(workout: Workout) -> Workout:
    workout.status = "laufend"
    if not workout.startzeit:
        workout.startzeit = jetzt_iso()
    return workout


def workout_abbrechen(workout: Workout) -> Workout:
    workout.status = "abgebrochen"
    workout.endzeit = jetzt_iso()
    return workout


def workout_abschliessen(workout: Workout) -> Workout:
    workout.status = "abgeschlossen"
    workout.endzeit = jetzt_iso()
    return workout


def uebung_zu_workout_hinzufuegen(workout: Workout, uebung_id: str, uebung_name: str,
                                   muskelgruppe: str = "") -> WorkoutUebung:
    eintrag = WorkoutUebung(id=neue_id(), uebung_id=uebung_id,
                             uebung_name=uebung_name, muskelgruppe=muskelgruppe)
    workout.uebungen.append(eintrag)
    return eintrag


def satz_hinzufuegen(workout_uebung: WorkoutUebung, gewicht_kg: float,
                      wiederholungen: int, rir: Optional[float] = None) -> SatzEintrag:
    satz = SatzEintrag(id=neue_id(), gewicht_kg=gewicht_kg,
                        wiederholungen=wiederholungen, rir=rir)
    workout_uebung.saetze.append(satz)
    return satz


def satz_abschliessen(satz: SatzEintrag) -> None:
    satz.erledigt = True
    satz.zeitstempel = jetzt_iso()


# ---------------------------------------------------------------------------
# Grundlegende Kennzahlen
# ---------------------------------------------------------------------------

def gesamtvolumen(workouts: list[Workout]) -> float:
    return round(sum(w.volumen() for w in workouts if w.status == "abgeschlossen"), 2)


def volumen_pro_muskelgruppe(workouts: list[Workout]) -> dict[str, float]:
    ergebnis: dict[str, float] = defaultdict(float)
    for w in workouts:
        if w.status != "abgeschlossen":
            continue
        for u in w.uebungen:
            if u.uebersprungen or not u.muskelgruppe:
                continue
            ergebnis[u.muskelgruppe] += u.volumen()
    return {k: round(v, 2) for k, v in ergebnis.items()}


def frequenz_pro_muskelgruppe(workouts: list[Workout]) -> dict[str, int]:
    """In wie vielen abgeschlossenen Workouts jede Muskelgruppe vorkam."""
    ergebnis: dict[str, int] = defaultdict(int)
    for w in workouts:
        if w.status != "abgeschlossen":
            continue
        for gruppe in w.betroffene_muskelgruppen():
            ergebnis[gruppe] += 1
    return dict(ergebnis)


def letzte_belastung_pro_muskelgruppe(workouts: list[Workout]) -> dict[str, str]:
    """Datum der letzten abgeschlossenen Einheit je Muskelgruppe."""
    ergebnis: dict[str, str] = {}
    for w in sorted((w for w in workouts if w.status == "abgeschlossen"), key=lambda w: w.datum):
        for gruppe in w.betroffene_muskelgruppen():
            ergebnis[gruppe] = w.datum
    return ergebnis


def letzte_workout_uebung(uebung_id: str, workouts: list[Workout],
                           vor_datum: Optional[str] = None) -> Optional[WorkoutUebung]:
    """Zuletzt abgeschlossene Ausführung einer Übung - für die Anzeige der
    vorherigen Leistung im Live-Tracker ('Letztes Training: 75 kg × 6',
    siehe Punkt 5)."""
    kandidaten = [
        (w.datum, u) for w in workouts if w.status == "abgeschlossen"
        for u in w.uebungen
        if u.uebung_id == uebung_id and not u.uebersprungen
        and any(s.erledigt for s in u.saetze)
        and (vor_datum is None or w.datum < vor_datum)
    ]
    if not kandidaten:
        return None
    kandidaten.sort(key=lambda paar: paar[0])
    return kandidaten[-1][1]


# ---------------------------------------------------------------------------
# Persönliche Rekorde (Punkt 10)
# ---------------------------------------------------------------------------

def pruefe_neue_rekorde(workout: Workout, bestwerte: dict) -> tuple[list[PersoenlicherRekord], dict]:
    """
    Vergleicht alle abgeschlossenen Sätze eines Workouts gegen die
    bisherigen Bestwerte. Gibt (neue_rekorde, aktualisierte_bestwerte)
    zurück, verändert `bestwerte` NICHT in-place.

    Beim allerersten Mal einer Übung wird bewusst noch kein "Rekord"
    gemeldet, nur die Basis gelegt - sonst würde jede neue Übung sofort
    eine Rekord-Meldung auslösen, obwohl es noch nichts zu übertreffen gab.
    """
    neue_bestwerte = {k: {**v, "beste_wdh_bei_gewicht": dict(v.get("beste_wdh_bei_gewicht", {}))}
                       for k, v in bestwerte.items()}
    neue_rekorde: list[PersoenlicherRekord] = []
    volumen_je_uebung: dict[str, float] = defaultdict(float)

    for u in workout.uebungen:
        if u.uebersprungen:
            continue
        erledigte = [s for s in u.saetze if s.erledigt]
        if not erledigte:
            continue
        volumen_je_uebung[u.uebung_id] += u.volumen()

        war_bereits_bekannt = u.uebung_id in bestwerte
        eintrag = neue_bestwerte.setdefault(u.uebung_id, {
            "uebung_name": u.uebung_name, "max_gewicht": 0.0, "bestes_1rm": 0.0,
            "beste_wdh_bei_gewicht": {}, "bestes_volumen_pro_session": 0.0,
        })

        for satz in erledigte:
            est_1rm = satz.geschaetztes_1rm()

            if war_bereits_bekannt and satz.gewicht_kg > eintrag["max_gewicht"]:
                neue_rekorde.append(PersoenlicherRekord(
                    id=neue_id(), uebung_id=u.uebung_id, uebung_name=u.uebung_name,
                    typ="max_gewicht", wert=satz.gewicht_kg, einheit="kg",
                    datum=workout.datum, workout_id=workout.id,
                    kontext=f"{satz.gewicht_kg:g} kg × {satz.wiederholungen}",
                ))
            eintrag["max_gewicht"] = max(eintrag["max_gewicht"], satz.gewicht_kg)

            gewicht_key = str(satz.gewicht_kg)
            bisherige_wdh = eintrag["beste_wdh_bei_gewicht"].get(gewicht_key, 0)
            if war_bereits_bekannt and satz.wiederholungen > bisherige_wdh:
                neue_rekorde.append(PersoenlicherRekord(
                    id=neue_id(), uebung_id=u.uebung_id, uebung_name=u.uebung_name,
                    typ="wiederholungsrekord", wert=satz.wiederholungen, einheit="Wdh.",
                    datum=workout.datum, workout_id=workout.id,
                    kontext=(f"{satz.gewicht_kg:g} kg × {satz.wiederholungen}"
                             + (f" (+{satz.wiederholungen - bisherige_wdh} Wdh. bei "
                                f"{satz.gewicht_kg:g} kg)" if bisherige_wdh else "")),
                ))
            eintrag["beste_wdh_bei_gewicht"][gewicht_key] = max(bisherige_wdh, satz.wiederholungen)

            if war_bereits_bekannt and est_1rm > eintrag["bestes_1rm"]:
                neue_rekorde.append(PersoenlicherRekord(
                    id=neue_id(), uebung_id=u.uebung_id, uebung_name=u.uebung_name,
                    typ="geschaetztes_1rm", wert=est_1rm, einheit="kg (geschätzt)",
                    datum=workout.datum, workout_id=workout.id,
                    kontext=f"geschätzt aus {satz.gewicht_kg:g} kg × {satz.wiederholungen}",
                ))
            eintrag["bestes_1rm"] = max(eintrag["bestes_1rm"], est_1rm)

    for uebung_id, volumen in volumen_je_uebung.items():
        eintrag = neue_bestwerte[uebung_id]
        bisheriges_volumen = bestwerte.get(uebung_id, {}).get("bestes_volumen_pro_session", 0.0)
        war_bereits_bekannt = uebung_id in bestwerte and bisheriges_volumen > 0
        if war_bereits_bekannt and volumen > bisheriges_volumen:
            neue_rekorde.append(PersoenlicherRekord(
                id=neue_id(), uebung_id=uebung_id, uebung_name=eintrag["uebung_name"],
                typ="volumen", wert=round(volumen, 2), einheit="kg (Volumen/Training)",
                datum=workout.datum, workout_id=workout.id,
                kontext=f"{volumen:.0f} kg Gesamtvolumen in diesem Training",
            ))
        eintrag["bestes_volumen_pro_session"] = max(bisheriges_volumen, volumen)

    return neue_rekorde, neue_bestwerte


# ---------------------------------------------------------------------------
# Fitnessziele (Punkt 12)
# ---------------------------------------------------------------------------

def ziel_aktueller_wert(ziel: Fitnessziel, workouts: list[Workout], bestwerte: dict) -> float:
    if ziel.typ == "uebung_gewicht":
        return float(bestwerte.get(ziel.uebung_id or "", {}).get("max_gewicht", 0.0))
    if ziel.typ == "uebung_wiederholungen":
        beste_wdh = bestwerte.get(ziel.uebung_id or "", {}).get("beste_wdh_bei_gewicht", {})
        return float(max(beste_wdh.values())) if beste_wdh else 0.0
    if ziel.typ in ("trainingsfrequenz", "trainingsanzahl"):
        tage = ziel.zeitraum_tage or (7 if ziel.typ == "trainingsfrequenz" else 30)
        grenze = (datetime.now() - timedelta(days=tage)).date().isoformat()
        return float(len([w for w in workouts if w.status == "abgeschlossen" and w.datum >= grenze]))
    if ziel.typ == "volumen":
        seit = (ziel.erstellt_am or "")[:10]
        return round(sum(
            w.volumen() for w in workouts
            if w.status == "abgeschlossen" and (not seit or w.datum >= seit)
        ), 2)
    return 0.0


def ziel_fortschritt(ziel: Fitnessziel, workouts: list[Workout], bestwerte: dict) -> float:
    """0.0-1.0. Beispiel Punkt 12: Ziel 100 kg Bankdrücken, aktuell 80 kg
    -> 0.8 (80 %)."""
    if ziel.zielwert <= 0:
        return 0.0
    aktuell = ziel_aktueller_wert(ziel, workouts, bestwerte)
    return max(0.0, min(1.0, aktuell / ziel.zielwert))


# ---------------------------------------------------------------------------
# Trainingsserien & Achievements (Punkt 13)
# ---------------------------------------------------------------------------

def laengste_trainingsserie(workouts: list[Workout]) -> int:
    """Längste Serie aufeinanderfolgender Kalendertage mit mindestens einem
    abgeschlossenen Training."""
    tage = sorted({date.fromisoformat(w.datum) for w in workouts if w.status == "abgeschlossen"})
    if not tage:
        return 0
    laengste = aktuelle = 1
    for i in range(1, len(tage)):
        differenz = (tage[i] - tage[i - 1]).days
        if differenz == 1:
            aktuelle += 1
            laengste = max(laengste, aktuelle)
        elif differenz > 1:
            aktuelle = 1
    return laengste


def aktuelle_trainingsserie(workouts: list[Workout]) -> int:
    """Serie bis heute/gestern, fürs Dashboard ('aktuelle Serie: 4 Tage')."""
    tage = sorted({date.fromisoformat(w.datum) for w in workouts if w.status == "abgeschlossen"})
    if not tage:
        return 0
    heute = date.today()
    if tage[-1] not in (heute, heute - timedelta(days=1)):
        return 0
    serie = 1
    for i in range(len(tage) - 1, 0, -1):
        if (tage[i] - tage[i - 1]).days == 1:
            serie += 1
        else:
            break
    return serie


def _achievement_katalog() -> list[Achievement]:
    """Fester Katalog möglicher Achievements (Beispiele aus Punkt 13)."""
    return [
        Achievement("erstes_training", "Erstes Training", "Schließe dein erstes Training ab."),
        Achievement("10_trainings", "10 Trainings", "Schließe 10 Trainings ab."),
        Achievement("50_trainings", "50 Trainings", "Schließe 50 Trainings ab."),
        Achievement("100_trainings", "100 Trainings", "Schließe 100 Trainings ab."),
        Achievement("erster_pr", "Erster Rekord", "Stelle deinen ersten persönlichen Rekord auf."),
        Achievement("10_prs", "10 Rekorde", "Stelle 10 persönliche Rekorde auf."),
        Achievement("10000kg_volumen", "10.000 kg bewegt", "Erreiche 10.000 kg Gesamtvolumen."),
        Achievement("100000kg_volumen", "100.000 kg bewegt", "Erreiche 100.000 kg Gesamtvolumen."),
        Achievement("30_tage_serie", "30-Tage-Trainingsserie", "Trainiere an 30 aufeinanderfolgenden Tagen."),
    ]


def pruefe_achievements(workouts: list[Workout], rekord_verlauf: list[PersoenlicherRekord],
                         bisherige: list[Achievement]) -> list[Achievement]:
    """Gibt die vollständige, aktualisierte Achievement-Liste zurück. Wird
    ein einmal freigeschaltetes Achievement später erneut geprüft, bleibt
    es freigeschaltet (auch wenn sich Zwischenwerte ändern könnten)."""
    bisherige_nach_id = {a.id: a for a in bisherige}
    anzahl_trainings = len([w for w in workouts if w.status == "abgeschlossen"])
    anzahl_prs = len(rekord_verlauf)
    volumen = gesamtvolumen(workouts)
    serie = laengste_trainingsserie(workouts)

    schwellen = {
        "erstes_training": (anzahl_trainings, 1), "10_trainings": (anzahl_trainings, 10),
        "50_trainings": (anzahl_trainings, 50), "100_trainings": (anzahl_trainings, 100),
        "erster_pr": (anzahl_prs, 1), "10_prs": (anzahl_prs, 10),
        "10000kg_volumen": (volumen, 10000), "100000kg_volumen": (volumen, 100000),
        "30_tage_serie": (serie, 30),
    }

    ergebnis = []
    for vorlage in _achievement_katalog():
        aktuell, ziel = schwellen[vorlage.id]
        bereits = bisherige_nach_id.get(vorlage.id)
        war_frei = bool(bereits and bereits.freigeschaltet)
        freigeschaltet = war_frei or aktuell >= ziel
        freigeschaltet_am = bereits.freigeschaltet_am if war_frei else (heute_iso() if freigeschaltet else None)
        fortschritt = 1.0 if freigeschaltet else max(0.0, min(1.0, aktuell / ziel))
        ergebnis.append(Achievement(
            id=vorlage.id, titel=vorlage.titel, beschreibung=vorlage.beschreibung,
            freigeschaltet=freigeschaltet, freigeschaltet_am=freigeschaltet_am,
            fortschritt=fortschritt,
        ))
    return ergebnis


def neu_freigeschaltete(alt: list[Achievement], neu: list[Achievement]) -> list[Achievement]:
    alte_ids_frei = {a.id for a in alt if a.freigeschaltet}
    return [a for a in neu if a.freigeschaltet and a.id not in alte_ids_frei]


# ---------------------------------------------------------------------------
# Zeitraum-Statistiken & Zeitreihen (Punkt 8)
# ---------------------------------------------------------------------------

def _im_zeitraum(workouts: list[Workout], tage: Optional[int]) -> list[Workout]:
    fertige = [w for w in workouts if w.status == "abgeschlossen"]
    if tage is None:
        return fertige
    grenze = (datetime.now() - timedelta(days=tage)).date().isoformat()
    return [w for w in fertige if w.datum >= grenze]


def statistik_zeitraum(workouts: list[Workout], tage: Optional[int] = None) -> dict:
    relevante = _im_zeitraum(workouts, tage)
    dauern = [d for d in (w.dauer_minuten() for w in relevante) if d is not None]
    return {
        "trainingsanzahl": len(relevante),
        "trainingszeit_minuten": round(sum(dauern), 1) if dauern else 0.0,
        "durchschnittliche_dauer_minuten": round(sum(dauern) / len(dauern), 1) if dauern else 0.0,
        "gesamtvolumen_kg": round(sum(w.volumen() for w in relevante), 2),
        "saetze_gesamt": sum(w.anzahl_saetze() for w in relevante),
        "wiederholungen_gesamt": sum(
            s.wiederholungen for w in relevante for u in w.uebungen for s in u.saetze if s.erledigt
        ),
    }


def volumen_zeitreihe(workouts: list[Workout], tage: Optional[int] = None) -> list[tuple[str, float]]:
    """(Datum, Tagesvolumen) für abgeschlossene Trainings, aufsteigend."""
    pro_tag: dict[str, float] = defaultdict(float)
    for w in _im_zeitraum(workouts, tage):
        pro_tag[w.datum] += w.volumen()
    return sorted(pro_tag.items())


def einrm_zeitreihe(uebung_id: str, workouts: list[Workout],
                     tage: Optional[int] = None) -> list[tuple[str, float]]:
    """Bestes geschätztes 1RM je Trainingstag für eine bestimmte Übung."""
    pro_tag: dict[str, float] = {}
    for w in _im_zeitraum(workouts, tage):
        bester_wert = 0.0
        for u in w.uebungen:
            if u.uebung_id != uebung_id:
                continue
            for s in u.saetze:
                if s.erledigt:
                    bester_wert = max(bester_wert, s.geschaetztes_1rm())
        if bester_wert > 0:
            pro_tag[w.datum] = bester_wert
    return sorted(pro_tag.items())


# ---------------------------------------------------------------------------
# KI-Kontext-Zusammenfassung (Punkt 15) - reine Datenaufbereitung
# ---------------------------------------------------------------------------

def ki_kontext_zusammenfassung(workouts: list[Workout], rekord_verlauf: list[PersoenlicherRekord],
                                ziele: list[Fitnessziel], tage: int = 90) -> dict:
    """
    Strukturierte, maschinenlesbare Zusammenfassung der Fitnessdaten der
    letzten `tage` Tage. Reine Datenaufbereitung ohne KI-Logik - gedacht
    als sauberer Einstiegspunkt für eine spätere Anbindung an Jarvis
    (KI_Module/ki_manager.py, frage_ki) für Fragen wie "Wie hat sich mein
    Bankdrücken in den letzten 3 Monaten entwickelt?".
    """
    relevante = _im_zeitraum(workouts, tage)
    return {
        "zeitraum_tage": tage,
        **statistik_zeitraum(workouts, tage),
        "volumen_pro_muskelgruppe": volumen_pro_muskelgruppe(relevante),
        "haeufigkeit_pro_muskelgruppe": frequenz_pro_muskelgruppe(relevante),
        "aktuelle_trainingsserie_tage": aktuelle_trainingsserie(workouts),
        "letzte_rekorde": [
            {"uebung": r.uebung_name, "typ": r.typ, "wert": r.wert,
             "einheit": r.einheit, "datum": r.datum}
            for r in sorted(rekord_verlauf, key=lambda r: r.datum, reverse=True)[:10]
        ],
        "aktive_ziele": [
            {"titel": z.titel, "typ": z.typ, "zielwert": z.zielwert, "einheit": z.einheit}
            for z in ziele if not z.erreicht
        ],
    }
