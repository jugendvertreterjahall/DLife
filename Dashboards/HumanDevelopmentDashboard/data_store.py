"""
Datenzugriffsschicht für das Human Development Dashboard.

STAND v3 - jede Säule zeigt jetzt ECHTE interne Sub-Dimensionen statt nur
einer einzelnen Zahl (siehe Abschnitte 12-16 des Masterprompts):

    Säule         Sub-Dimensionen                                    Quelle(n)
    -----         ---------------                                    ---------
    sleep         Duration, Quality, Consistency                     Sleep_Eintraege + Schlafziel (Profil)
    academic      Grades, Understanding, Learning-plan progress       Academic_Eintraege + Lernplan_Ordner + Bildungsstufe (Profil)
    development   Physical, Mental, Personal                          Development_Eintraege (nach Kategorie) + Hobby_Ordner
    social        Family, Friends (Qualität), Social Skills           Social_Eintraege (nach Kategorie) + Freundeszahl (Profil, sanft gewichtet)
    finance       Tracking-Konsistenz, Income Quality, Literacy        Finance_Eintraege + Financial-Literacy-Selbsteinschätzung (Profil)

Wichtig: Bei Social wird die Freundes-ANZAHL bewusst nur sehr sanft
gewichtet (siehe Abschnitt 16: Introvertiertheit darf nicht automatisch
schlecht bewertet werden) - 0 Freunde ergibt keinen Nullpunkt, sondern
einen moderaten Basiswert; die eigentliche Bewertung stützt sich auf die
Qualität geloggter Kontakte.

Finance bewertet weiterhin NICHT die Höhe des Geldes, sondern Tracking-
Konsistenz, Einkommensqualität (Nachhaltigkeit/Skalierbarkeit) und
selbst eingeschätztes Finanzwissen (Abschnitt 15).
"""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from .score_engine import (
    PillarScore,
    OverallScoreResult,
    compute_overall_score,
    compute_sleep_score,
    grade_to_score,
    blend_scores,
)
from . import entries_store
from . import profile_settings


# ---------------------------------------------------------------------------
# VERLAUF / HISTORIE (Abschnitt 33) - unverändert
# ---------------------------------------------------------------------------

HISTORY_DATEINAME = "score_verlauf.json"


def _history_pfad(hd_ordner: Path) -> Path:
    return hd_ordner / HISTORY_DATEINAME


def lade_verlauf(hd_ordner: Path) -> list:
    pfad = _history_pfad(hd_ordner)
    if not pfad.exists():
        return []
    try:
        with pfad.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def verlauf_eintrag_speichern(hd_ordner: Path, overall_value: Optional[float]) -> None:
    if overall_value is None:
        return
    hd_ordner.mkdir(parents=True, exist_ok=True)
    verlauf = lade_verlauf(hd_ordner)
    heute = date.today().isoformat()

    if verlauf and verlauf[-1].get("datum") == heute:
        verlauf[-1]["wert"] = overall_value
    else:
        verlauf.append({"datum": heute, "wert": overall_value})

    with _history_pfad(hd_ordner).open("w", encoding="utf-8") as f:
        json.dump(verlauf, f, indent=2, ensure_ascii=False)


def veraenderung_seit(verlauf: list, tage: int) -> Optional[float]:
    if len(verlauf) < 2:
        return None
    ziel_datum = date.today() - timedelta(days=tage)
    fruehester_passender = None
    for eintrag in verlauf:
        try:
            eintrag_datum = date.fromisoformat(eintrag["datum"])
        except (ValueError, KeyError, TypeError):
            continue
        if eintrag_datum <= ziel_datum:
            fruehester_passender = eintrag
    if fruehester_passender is None:
        return None
    aktuellster = verlauf[-1]
    return round(aktuellster["wert"] - fruehester_passender["wert"], 1)


# ---------------------------------------------------------------------------
# SLEEP - Sleep_Eintraege + konfigurierbares Schlafziel
# ---------------------------------------------------------------------------

def _bettzeit_zu_minuten(hh_mm: str) -> float:
    stunde, minute = map(int, hh_mm.split(":"))
    total = stunde * 60 + minute
    if total < 12 * 60:
        total += 24 * 60
    return total


def _schlaf_konsistenz(bettzeiten: list) -> Optional[float]:
    if len(bettzeiten) < 3:
        return None
    minuten = [_bettzeit_zu_minuten(b) for b in bettzeiten]
    mittelwert = sum(minuten) / len(minuten)
    varianz = sum((m - mittelwert) ** 2 for m in minuten) / len(minuten)
    stddev = varianz ** 0.5
    return round(max(0.0, 100 - (stddev / 120) * 100), 1)


def _load_sleep_pillar(hd_ordner: Path) -> PillarScore:
    ziel_stunden = profile_settings.laden(hd_ordner)["sleep"].get("ziel_stunden") or 8.0

    ordner = entries_store.eintraege_ordner(hd_ordner, "sleep")
    eintraege = entries_store.eintraege_seit(ordner, tage=14)
    if not eintraege:
        return PillarScore(key="sleep", value=None, confidence=0.0)

    dauern = [e["dauer_stunden"] for e in eintraege if isinstance(e.get("dauer_stunden"), (int, float))]
    qualitaeten = [e["qualitaet_pct"] for e in eintraege if isinstance(e.get("qualitaet_pct"), (int, float))]
    bettzeiten = [e["bettzeit"] for e in eintraege if e.get("bettzeit")]

    duration_pct = min(100.0, (sum(dauern) / len(dauern)) / ziel_stunden * 100) if dauern else None
    quality_pct = round(sum(qualitaeten) / len(qualitaeten), 1) if qualitaeten else None
    consistency_pct = _schlaf_konsistenz(bettzeiten)

    score = compute_sleep_score(duration_pct, quality_pct, consistency_pct)
    if score is None:
        return PillarScore(key="sleep", value=None, confidence=0.0)

    avg_stunden = round(sum(dauern) / len(dauern), 1) if dauern else None
    confidence = min(1.0, 0.15 + 0.08 * len(eintraege))

    return PillarScore(
        key="sleep", value=score, confidence=round(confidence, 2), is_mock=False,
        detail={
            "duration_pct": duration_pct,
            "quality_pct": quality_pct,
            "consistency_pct": consistency_pct,
            "duration_label": f"{avg_stunden}h" if avg_stunden is not None else "–",
            "ziel_stunden": ziel_stunden,
            "anzahl_eintraege": len(eintraege),
        },
    )


# ---------------------------------------------------------------------------
# ACADEMIC - Noten + Verständnis + Lernplan-Fortschritt + Bildungsstufe
# ---------------------------------------------------------------------------

def _load_academic_pillar(lernplan_ordner: Path, hd_ordner: Path) -> PillarScore:
    lernplan_score = None
    lernplan_confidence = 0.0
    anzahl_lernplaene = 0

    if lernplan_ordner.exists():
        fortschritte = []
        for datei in lernplan_ordner.glob("*.json"):
            try:
                with datei.open("r", encoding="utf-8") as f:
                    daten = json.load(f)
            except (json.JSONDecodeError, OSError):
                continue
            wert = daten.get("fortschritt_prozent")
            if isinstance(wert, (int, float)):
                fortschritte.append(float(wert))
        if fortschritte:
            anzahl_lernplaene = len(fortschritte)
            lernplan_score = round(sum(fortschritte) / len(fortschritte), 1)
            lernplan_confidence = min(1.0, 0.25 + 0.15 * anzahl_lernplaene)

    ordner = entries_store.eintraege_ordner(hd_ordner, "academic")
    eintraege = [d for _, d in entries_store.alle_eintraege(ordner)]
    noten = [d["note"] for d in eintraege if isinstance(d.get("note"), (int, float))]
    verstaendnis_werte = [d["verstaendnis_pct"] for d in eintraege if isinstance(d.get("verstaendnis_pct"), (int, float))]

    grade_score = None
    grade_confidence = 0.0
    if noten:
        grade_score = grade_to_score(sum(noten) / len(noten))
        grade_confidence = min(1.0, 0.2 + 0.12 * len(noten))

    verstaendnis_score = round(sum(verstaendnis_werte) / len(verstaendnis_werte), 1) if verstaendnis_werte else None
    verstaendnis_confidence = min(1.0, 0.2 + 0.1 * len(verstaendnis_werte)) if verstaendnis_werte else 0.0

    # Noten sind das direkteste Leistungsmaß, Verständnis ergänzt (nicht nur
    # "welche Note", sondern "wirklich verstanden?"), Lernplan-Fortschritt
    # bleibt drittes, schwächeres Signal.
    score = blend_scores([(grade_score, 0.5), (verstaendnis_score, 0.2), (lernplan_score, 0.3)])
    if score is None:
        return PillarScore(key="academic", value=None, confidence=0.0)

    teile = [(grade_confidence, 0.5), (verstaendnis_confidence, 0.2), (lernplan_confidence, 0.3)]
    vorhandene = [(k, g) for k, g in teile if k > 0]
    gesamt_konfidenz = sum(k * g for k, g in vorhandene) / sum(g for _, g in vorhandene) if vorhandene else 0.0

    bildungsstufe = profile_settings.laden(hd_ordner)["academic"].get("bildungsstufe") or None
    geburtsjahr = profile_settings.laden(hd_ordner)["academic"].get("geburtsjahr")

    return PillarScore(
        key="academic", value=score, confidence=round(gesamt_konfidenz, 2), is_mock=False,
        detail={
            "anzahl_lernplaene": anzahl_lernplaene,
            "anzahl_noten": len(noten),
            "avg_note": round(sum(noten) / len(noten), 2) if noten else None,
            "grade_score": grade_score,
            "verstaendnis_score": verstaendnis_score,
            "lernplan_score": lernplan_score,
            "bildungsstufe": bildungsstufe,
            # Geburtsjahr wird gespeichert und angezeigt, ABER (noch) nicht
            # in die Formel eingerechnet - Abschnitt 13 warnt ausdrücklich
            # davor, Alter blind in die Bewertung zu multiplizieren, bevor
            # eine saubere Formel dafür definiert ist (gleiches Prinzip wie
            # beim Balance Score in score_engine.py).
            "geburtsjahr": geburtsjahr,
        },
    )


# ---------------------------------------------------------------------------
# DEVELOPMENT - echte Physical/Mental/Personal-Aufschlüsselung + Hobby-Log
# ---------------------------------------------------------------------------

_DEV_KATEGORIEN = ("physical", "mental", "personal")


def _hobby_trained_today(training_log: list) -> Optional[bool]:
    heute = date.today().isoformat()
    hat_datumsfeld = False
    for eintrag in training_log:
        if isinstance(eintrag, dict) and "datum" in eintrag:
            hat_datumsfeld = True
            if eintrag["datum"] == heute:
                return True
    return False if hat_datumsfeld else None


def _development_kategorie_score(eintraege_dieser_kategorie: list) -> Optional[float]:
    if not eintraege_dieser_kategorie:
        return None
    anzahl = len(eintraege_dieser_kategorie)
    minuten = sum(e.get("dauer_minuten") or 0 for e in eintraege_dieser_kategorie)
    engagement_werte = [
        e["engagement_pct"] for e in eintraege_dieser_kategorie if isinstance(e.get("engagement_pct"), (int, float))
    ]
    einheiten_score = min(100.0, anzahl * 8)
    minuten_score = min(100.0, minuten / 4)
    engagement_score = sum(engagement_werte) / len(engagement_werte) if engagement_werte else 70.0
    return round(einheiten_score * 0.4 + minuten_score * 0.3 + engagement_score * 0.3, 1)


def _development_kategorie_trend(eintraege_dieser_kategorie: list) -> Optional[float]:
    """'Progress' als eigenes Konzept neben Performance/Consistency/
    Engagement (Abschnitt 14): vergleicht die ältere Hälfte der Einträge
    mit der neueren. Braucht mindestens 4 Einträge, sonst zu verrauscht."""
    if len(eintraege_dieser_kategorie) < 4:
        return None
    sortiert = sorted(eintraege_dieser_kategorie, key=lambda e: e.get("datum", ""))
    mitte = len(sortiert) // 2
    aeltere_haelfte_score = _development_kategorie_score(sortiert[:mitte])
    neuere_haelfte_score = _development_kategorie_score(sortiert[mitte:])
    if aeltere_haelfte_score is None or neuere_haelfte_score is None:
        return None
    return round(neuere_haelfte_score - aeltere_haelfte_score, 1)


def _load_development_pillar(hobby_ordner: Path, hd_ordner: Path):
    """Gibt (PillarScore, hat_heute_trainiert_oder_None) zurück."""
    hobby_score = None
    hobby_confidence = 0.0
    anzahl_hobbys = 0
    hobby_einheiten = 0
    hobby_minuten = 0
    heute_trainiert = None

    if hobby_ordner.exists():
        for datei in hobby_ordner.glob("*.json"):
            try:
                with datei.open("r", encoding="utf-8") as f:
                    daten = json.load(f)
            except (json.JSONDecodeError, OSError):
                continue
            anzahl_hobbys += 1
            log = daten.get("training_log", [])
            if not isinstance(log, list):
                continue
            hobby_einheiten += len(log)
            hobby_minuten += sum(e.get("dauer_minuten", 0) for e in log if isinstance(e, dict))
            heute_check = _hobby_trained_today(log)
            if heute_check is True:
                heute_trainiert = True
            elif heute_check is False and heute_trainiert is None:
                heute_trainiert = False

        if hobby_einheiten > 0:
            einheiten_score = min(100.0, hobby_einheiten * 6)
            minuten_score = min(100.0, hobby_minuten / 6)
            hobby_score = round(einheiten_score * 0.6 + minuten_score * 0.4, 1)
            hobby_confidence = min(1.0, 0.2 + 0.1 * hobby_einheiten)

    ordner = entries_store.eintraege_ordner(hd_ordner, "development")
    alle_manuellen = entries_store.eintraege_seit(ordner, tage=30)

    kategorie_scores = {}
    kategorie_trends = {}
    for kategorie in _DEV_KATEGORIEN:
        gefiltert = [e for e in alle_manuellen if e.get("kategorie") == kategorie]
        kategorie_scores[kategorie] = _development_kategorie_score(gefiltert)
        kategorie_trends[kategorie] = _development_kategorie_trend(gefiltert)

    sub_scores_vorhanden = [(v, 1.0) for v in kategorie_scores.values() if v is not None]
    manual_score = blend_scores(sub_scores_vorhanden) if sub_scores_vorhanden else None
    manual_confidence = min(1.0, 0.2 + 0.1 * len(alle_manuellen)) if alle_manuellen else 0.0

    score = blend_scores([(hobby_score, 0.5), (manual_score, 0.5)])
    if score is None:
        return PillarScore(key="development", value=None, confidence=0.0), heute_trainiert

    teile = [(hobby_confidence, 0.5), (manual_confidence, 0.5)]
    vorhandene = [(k, g) for k, g in teile if k > 0]
    gesamt_konfidenz = sum(k * g for k, g in vorhandene) / sum(g for _, g in vorhandene) if vorhandene else 0.0

    pillar = PillarScore(
        key="development", value=score, confidence=round(gesamt_konfidenz, 2), is_mock=False,
        detail={
            "anzahl_hobbys": anzahl_hobbys,
            "einheiten": hobby_einheiten,
            "minuten": hobby_minuten,
            "manuelle_eintraege": len(alle_manuellen),
            "physical_score": kategorie_scores["physical"],
            "mental_score": kategorie_scores["mental"],
            "personal_score": kategorie_scores["personal"],
            "physical_trend": kategorie_trends["physical"],
            "mental_trend": kategorie_trends["mental"],
            "personal_trend": kategorie_trends["personal"],
        },
    )
    return pillar, heute_trainiert


# ---------------------------------------------------------------------------
# SOCIAL - Family/Friends/Skills getrennt + sanft gewichtete Freundeszahl
# ---------------------------------------------------------------------------

def _load_social_pillar(hd_ordner: Path) -> PillarScore:
    ordner = entries_store.eintraege_ordner(hd_ordner, "social")
    eintraege = entries_store.eintraege_seit(ordner, tage=30)

    def _kategorie_schnitt(name):
        treffer = [
            e["verbindung_pct"] for e in eintraege
            if e.get("kategorie") == name and isinstance(e.get("verbindung_pct"), (int, float))
        ]
        return round(sum(treffer) / len(treffer), 1) if treffer else None

    family_score = _kategorie_schnitt("family")
    friends_score = _kategorie_schnitt("friends")
    skills_score = _kategorie_schnitt("skills")

    # Welche konkreten Social-Skills (Abschnitt 16: Gespräche beginnen,
    # Empathie, Konfliktlösung, Körpersprache, Anpassungsfähigkeit, ...)
    # wurden zuletzt tatsächlich geübt? Nur für Anzeige/Insights, fließt
    # NICHT separat in den Score ein (das würde die Formel unnötig
    # aufblähen, ohne die Bewertung selbst treffsicherer zu machen).
    geuebte_faehigkeiten = sorted({
        e["faehigkeit"] for e in eintraege
        if e.get("kategorie") == "skills" and e.get("faehigkeit")
    })

    quality_score = blend_scores([(family_score, 1.0), (friends_score, 1.0), (skills_score, 1.0)])

    # Freundes-ANZAHL: bewusst sanfte Kurve (0 Freunde -> 60, nicht 0!) und
    # nur geringes Gewicht - Introvertiertheit darf nicht bestraft werden
    # (Abschnitt 16). Die eigentliche Bewertung stützt sich auf die
    # QUALITÄT geloggter Kontakte, nicht auf die Menge.
    anzahl_freunde = profile_settings.laden(hd_ordner)["social"].get("anzahl_freunde")
    quantity_score = None
    if anzahl_freunde is not None:
        quantity_score = round(min(100.0, 60 + anzahl_freunde * 8), 1)

    score = blend_scores([(quality_score, 0.8), (quantity_score, 0.2)])
    if score is None:
        return PillarScore(key="social", value=None, confidence=0.0)

    confidence = min(1.0, 0.15 + 0.08 * len(eintraege)) if eintraege else (0.3 if quantity_score is not None else 0.0)

    return PillarScore(
        key="social", value=score, confidence=round(confidence, 2), is_mock=False,
        detail={
            "family": family_score,
            "friends_quality": friends_score,
            "social_skills": skills_score,
            "anzahl_freunde": anzahl_freunde,
            "anzahl_eintraege": len(eintraege),
            "geuebte_faehigkeiten": geuebte_faehigkeiten,
        },
    )


# ---------------------------------------------------------------------------
# FINANCE - Tracking + Income Quality + Financial Literacy (KEINE Bewertung
# der reinen Geld-Höhe, siehe Abschnitt 15)
# ---------------------------------------------------------------------------

def _load_finance_pillar(hd_ordner: Path) -> PillarScore:
    ordner = entries_store.eintraege_ordner(hd_ordner, "finance")
    eintraege = [d for _, d in entries_store.alle_eintraege(ordner)]

    tracking_score = None
    letzter_kontostand = None
    if eintraege:
        anzahl = len(eintraege)
        basis = 40.0
        konsistenz_bonus = min(40.0, anzahl * 4)
        selbst_verdient = any(d.get("art") == "einkommen" and d.get("selbst_verdient") for d in eintraege)
        bonus = 20.0 if selbst_verdient else 0.0
        tracking_score = round(min(100.0, basis + konsistenz_bonus + bonus), 1)
        letzter_kontostand = next((d.get("betrag") for d in eintraege if d.get("art") == "verfuegbares_geld"), None)
    else:
        selbst_verdient = False

    income_quality_werte = [
        d["nachhaltigkeit_pct"] for d in eintraege
        if d.get("art") == "einkommen" and isinstance(d.get("nachhaltigkeit_pct"), (int, float))
    ]
    income_quality_score = round(sum(income_quality_werte) / len(income_quality_werte), 1) if income_quality_werte else None

    literacy_score = profile_settings.laden(hd_ordner)["finance"].get("finanzwissen_pct")

    score = blend_scores([(tracking_score, 0.5), (income_quality_score, 0.2), (literacy_score, 0.3)])
    if score is None:
        return PillarScore(key="finance", value=None, confidence=0.0)

    confidence = min(1.0, 0.2 + 0.08 * len(eintraege)) if eintraege else (0.25 if literacy_score is not None else 0.0)

    return PillarScore(
        key="finance", value=score, confidence=round(confidence, 2), is_mock=False,
        detail={
            "anzahl_eintraege": len(eintraege),
            "letzter_kontostand": letzter_kontostand,
            "selbst_verdient": selbst_verdient,
            "tracking_score": tracking_score,
            "income_quality_score": income_quality_score,
            "literacy_score": literacy_score,
        },
    )


# ---------------------------------------------------------------------------
# TODAY - ausschließlich echte Daten (ToDo_Ordner)
# ---------------------------------------------------------------------------

def load_today_summary(aktive_todos: Path, erledigte_todos: Path) -> dict:
    heute = date.today().isoformat()
    faellig_heute = 0
    aktive_gesamt = 0

    if aktive_todos.exists():
        for datei in aktive_todos.glob("*.json"):
            try:
                with datei.open("r", encoding="utf-8") as f:
                    todo = json.load(f)
            except (json.JSONDecodeError, OSError):
                continue
            aktive_gesamt += 1
            if todo.get("datum") == heute:
                faellig_heute += 1

    erledigt_gesamt = 0
    if erledigte_todos.exists():
        erledigt_gesamt = len(list(erledigte_todos.glob("*.json")))

    return {"faellig_heute": faellig_heute, "aktive_gesamt": aktive_gesamt, "erledigt_gesamt": erledigt_gesamt}


# ---------------------------------------------------------------------------
# ORCHESTRIERUNG
# ---------------------------------------------------------------------------

@dataclass
class DashboardData:
    pillars: dict
    today: dict
    verlauf: list
    change_week: Optional[float]
    change_month: Optional[float]
    trained_today: Optional[bool]
    overall: OverallScoreResult


def load_dashboard_data(data_pfad: Path) -> DashboardData:
    hobby_ordner = data_pfad / "Hobby_Ordner"
    lernplan_ordner = data_pfad / "Lernplan_Ordner"
    aktive_todos = data_pfad / "ToDo_Ordner" / "aktive_ToDos"
    erledigte_todos = data_pfad / "ToDo_Ordner" / "erledigte_ToDos"
    hd_ordner = data_pfad / "HumanDevelopment_Ordner"

    development_pillar, trained_today = _load_development_pillar(hobby_ordner, hd_ordner)

    pillars = {
        "sleep": _load_sleep_pillar(hd_ordner),
        "academic": _load_academic_pillar(lernplan_ordner, hd_ordner),
        "development": development_pillar,
        "social": _load_social_pillar(hd_ordner),
        "finance": _load_finance_pillar(hd_ordner),
    }

    today = load_today_summary(aktive_todos, erledigte_todos)

    overall = compute_overall_score(pillars)
    verlauf_eintrag_speichern(hd_ordner, overall.value)
    verlauf = lade_verlauf(hd_ordner)

    return DashboardData(
        pillars=pillars,
        today=today,
        verlauf=verlauf,
        change_week=veraenderung_seit(verlauf, 7),
        change_month=veraenderung_seit(verlauf, 30),
        trained_today=trained_today,
        overall=overall,
    )
