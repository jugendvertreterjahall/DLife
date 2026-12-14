"""Funktionstest v3 - prüft die tiefere Sub-Dimensions-Aufschlüsselung:
Development nach Physical/Mental/Personal, Social nach Family/Friends/
Skills (+ sanft gewichtete Freundeszahl), Finance nach Tracking/Income-
Quality/Literacy, Academic nach Grade/Understanding/Lernplan + Bildungsstufe."""
import json
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

HEUTE = date.today()

from Dashboards.HumanDevelopmentDashboard import data_store, score_engine, entries_store, profile_settings  # noqa: E402


def test_profile_settings_roundtrip():
    basis = Path("/tmp/fake_profile_settings")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"

    standard = profile_settings.laden(hd_ordner)
    assert standard["sleep"]["ziel_stunden"] == 8.0
    assert standard["academic"]["bildungsstufe"] == ""
    assert standard["social"]["anzahl_freunde"] is None
    assert standard["finance"]["finanzwissen_pct"] is None

    profile_settings.teil_speichern(hd_ordner, "academic", {"bildungsstufe": "Klasse 11"})
    profile_settings.teil_speichern(hd_ordner, "sleep", {"ziel_stunden": 7.5})

    neu = profile_settings.laden(hd_ordner)
    assert neu["academic"]["bildungsstufe"] == "Klasse 11"
    assert neu["sleep"]["ziel_stunden"] == 7.5
    # Andere Säulen dürfen durch teil_speichern nicht verändert werden
    assert neu["social"]["anzahl_freunde"] is None

    print("OK: test_profile_settings_roundtrip")


def test_development_kategorien_aufschluesselung():
    basis = Path("/tmp/fake_dev_kategorien")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "development")

    # 3 physical, 1 mental, 0 personal
    for i in range(3):
        entries_store.eintrag_speichern(ordner, {
            "datum": (HEUTE - timedelta(days=i)).isoformat(), "kategorie": "physical",
            "aktivitaet": "Laufen", "dauer_minuten": 30, "engagement_pct": 80,
        })
    entries_store.eintrag_speichern(ordner, {
        "datum": HEUTE.isoformat(), "kategorie": "mental",
        "aktivitaet": "Schach", "dauer_minuten": 20, "engagement_pct": 90,
    })

    pillar, _ = data_store._load_development_pillar(basis / "Hobby_Ordner", hd_ordner)
    assert pillar.has_data
    assert pillar.detail["physical_score"] is not None
    assert pillar.detail["mental_score"] is not None
    assert pillar.detail["personal_score"] is None, "ohne Personal-Einträge muss der Sub-Score None sein"
    assert pillar.detail["physical_score"] > pillar.detail["mental_score"], (
        "3 Physical-Einheiten sollten einen höheren Sub-Score ergeben als 1 Mental-Einheit"
    )

    print(
        "OK: test_development_kategorien_aufschluesselung (Physical:", pillar.detail["physical_score"],
        "| Mental:", pillar.detail["mental_score"], "| Personal:", pillar.detail["personal_score"], ")"
    )


def test_social_family_friends_skills_und_freundeszahl():
    basis = Path("/tmp/fake_social_kategorien")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "social")

    entries_store.eintrag_speichern(ordner, {"datum": HEUTE.isoformat(), "kategorie": "family", "verbindung_pct": 80})
    entries_store.eintrag_speichern(ordner, {"datum": HEUTE.isoformat(), "kategorie": "skills", "verbindung_pct": 40})
    # keine "friends"-Einträge -> friends_quality muss None sein

    pillar_ohne_freunde = data_store._load_social_pillar(hd_ordner)
    assert pillar_ohne_freunde.detail["family"] == 80.0
    assert pillar_ohne_freunde.detail["social_skills"] == 40.0
    assert pillar_ohne_freunde.detail["friends_quality"] is None

    # 0 Freunde darf NICHT zu einem Nullpunkt führen (Introvertierte nicht bestrafen)
    profile_settings.teil_speichern(hd_ordner, "social", {"anzahl_freunde": 0})
    pillar_mit_null_freunden = data_store._load_social_pillar(hd_ordner)
    assert pillar_mit_null_freunden.value > 40, (
        f"0 Freunde sollte NICHT den Score stark drücken, war {pillar_mit_null_freunden.value}"
    )

    print(
        "OK: test_social_family_friends_skills_und_freundeszahl (ohne Freunde-Angabe:",
        pillar_ohne_freunde.value, "| mit 0 Freunden:", pillar_mit_null_freunden.value, ")"
    )


def test_finance_tracking_income_quality_literacy():
    basis = Path("/tmp/fake_finance_v3")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "finance")

    entries_store.eintrag_speichern(ordner, {
        "datum": HEUTE.isoformat(), "art": "einkommen", "betrag": 50,
        "selbst_verdient": True, "nachhaltigkeit_pct": 80,
    })

    # Nur Tracking, keine Literacy gesetzt
    pillar_ohne_literacy = data_store._load_finance_pillar(hd_ordner)
    assert pillar_ohne_literacy.detail["income_quality_score"] == 80.0
    assert pillar_ohne_literacy.detail["literacy_score"] is None

    profile_settings.teil_speichern(hd_ordner, "finance", {"finanzwissen_pct": 90})
    pillar_mit_literacy = data_store._load_finance_pillar(hd_ordner)
    assert pillar_mit_literacy.detail["literacy_score"] == 90
    # Score darf die reine Betragshöhe NICHT direkt widerspiegeln - mit
    # Literacy dazu sollte der Score eher steigen (mehr positive Signale)
    assert pillar_mit_literacy.value >= pillar_ohne_literacy.value

    print(
        "OK: test_finance_tracking_income_quality_literacy (ohne Literacy:",
        pillar_ohne_literacy.value, "| mit Literacy:", pillar_mit_literacy.value, ")"
    )


def test_academic_bildungsstufe_und_verstaendnis():
    basis = Path("/tmp/fake_academic_v3")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "academic")

    entries_store.eintrag_speichern(ordner, {"datum": HEUTE.isoformat(), "fach": "Mathe", "note": 2.0, "verstaendnis_pct": 60})
    profile_settings.teil_speichern(hd_ordner, "academic", {"bildungsstufe": "Klasse 12"})

    pillar = data_store._load_academic_pillar(basis / "Lernplan_Ordner", hd_ordner)
    assert pillar.detail["bildungsstufe"] == "Klasse 12"
    assert pillar.detail["verstaendnis_score"] == 60.0
    assert pillar.detail["grade_score"] == score_engine.grade_to_score(2.0)

    print("OK: test_academic_bildungsstufe_und_verstaendnis (Score:", pillar.value, ")")


def test_end_to_end_alle_saeulen_vollstaendig():
    """Simuliert eine Person, die WIRKLICH alle 5 Bereiche pflegt, und
    prüft, dass am Ende überall ECHTE, unterscheidbare Sub-Scores stehen."""
    basis = Path("/tmp/fake_vollstaendige_person")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"

    # Sleep
    sleep_ordner = entries_store.eintraege_ordner(hd_ordner, "sleep")
    for i in range(5):
        entries_store.eintrag_speichern(sleep_ordner, {
            "datum": (HEUTE - timedelta(days=i)).isoformat(), "bettzeit": "22:30", "aufwachzeit": "06:30",
            "dauer_stunden": 8.0, "qualitaet_pct": 85,
        })
    profile_settings.teil_speichern(hd_ordner, "sleep", {"ziel_stunden": 8.0})

    # Academic
    academic_ordner = entries_store.eintraege_ordner(hd_ordner, "academic")
    entries_store.eintrag_speichern(academic_ordner, {"datum": HEUTE.isoformat(), "fach": "Mathe", "note": 1.3, "verstaendnis_pct": 85})
    profile_settings.teil_speichern(hd_ordner, "academic", {"bildungsstufe": "Klasse 12"})

    # Development - alle drei Kategorien
    dev_ordner = entries_store.eintraege_ordner(hd_ordner, "development")
    entries_store.eintrag_speichern(dev_ordner, {"datum": HEUTE.isoformat(), "kategorie": "physical", "aktivitaet": "Laufen", "dauer_minuten": 40, "engagement_pct": 85})
    entries_store.eintrag_speichern(dev_ordner, {"datum": HEUTE.isoformat(), "kategorie": "mental", "aktivitaet": "Schach", "dauer_minuten": 30, "engagement_pct": 90})
    entries_store.eintrag_speichern(dev_ordner, {"datum": HEUTE.isoformat(), "kategorie": "personal", "aktivitaet": "Zeichnen", "dauer_minuten": 25, "engagement_pct": 95})

    # Social - alle drei Kategorien + Freundeszahl
    social_ordner = entries_store.eintraege_ordner(hd_ordner, "social")
    entries_store.eintrag_speichern(social_ordner, {"datum": HEUTE.isoformat(), "kategorie": "family", "verbindung_pct": 85})
    entries_store.eintrag_speichern(social_ordner, {"datum": HEUTE.isoformat(), "kategorie": "friends", "verbindung_pct": 75})
    entries_store.eintrag_speichern(social_ordner, {"datum": HEUTE.isoformat(), "kategorie": "skills", "verbindung_pct": 65})
    profile_settings.teil_speichern(hd_ordner, "social", {"anzahl_freunde": 5})

    # Finance
    finance_ordner = entries_store.eintraege_ordner(hd_ordner, "finance")
    entries_store.eintrag_speichern(finance_ordner, {"datum": HEUTE.isoformat(), "art": "verfuegbares_geld", "betrag": 300})
    entries_store.eintrag_speichern(finance_ordner, {"datum": HEUTE.isoformat(), "art": "einkommen", "betrag": 60, "selbst_verdient": True, "nachhaltigkeit_pct": 70})
    profile_settings.teil_speichern(hd_ordner, "finance", {"finanzwissen_pct": 65})

    data = data_store.load_dashboard_data(basis)
    p = data.pillars

    for key in score_engine.PILLAR_ORDER:
        assert p[key].has_data, f"{key} sollte bei vollständiger Pflege echte Daten haben"
        assert p[key].is_mock is False

    assert p["development"].detail["physical_score"] is not None
    assert p["development"].detail["mental_score"] is not None
    assert p["development"].detail["personal_score"] is not None

    assert p["social"].detail["family"] is not None
    assert p["social"].detail["friends_quality"] is not None
    assert p["social"].detail["social_skills"] is not None
    assert p["social"].detail["anzahl_freunde"] == 5

    assert p["finance"].detail["tracking_score"] is not None
    assert p["finance"].detail["income_quality_score"] is not None
    assert p["finance"].detail["literacy_score"] == 65

    assert p["academic"].detail["bildungsstufe"] == "Klasse 12"
    assert p["academic"].detail["verstaendnis_score"] is not None

    overall = data.overall
    assert overall.value is not None
    assert overall.strongest is not None
    assert overall.most_potential is not None
    assert overall.includes_mock is False

    print(
        "OK: test_end_to_end_alle_saeulen_vollstaendig (Overall:", overall.value,
        "| Strongest:", overall.strongest, "| Potential:", overall.most_potential, ")"
    )


def test_komplett_leerer_ordner():
    basis = Path("/tmp/fake_v3_leer")
    if basis.exists():
        shutil.rmtree(basis)
    basis.mkdir(parents=True)

    data = data_store.load_dashboard_data(basis)
    for key, pillar in data.pillars.items():
        assert pillar.value is None, f"{key} sollte ohne jede Eingabe None sein"
        assert pillar.is_mock is False

    assert data.overall.value is None
    assert data.overall.strongest is None

    print("OK: test_komplett_leerer_ordner")


def test_development_trend_progress():
    basis = Path("/tmp/fake_dev_trend")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "development")

    # Ältere Hälfte: niedriges Engagement, neuere Hälfte: hohes Engagement -> steigender Trend
    for i, tag_offset in enumerate([20, 15, 10, 5, 2, 1]):
        engagement = 40 if i < 3 else 90  # erste 3 alt/niedrig, letzte 3 neu/hoch
        entries_store.eintrag_speichern(ordner, {
            "datum": (HEUTE - timedelta(days=tag_offset)).isoformat(), "kategorie": "mental",
            "aktivitaet": "Programmieren", "dauer_minuten": 30, "engagement_pct": engagement,
        })

    pillar, _ = data_store._load_development_pillar(basis / "Hobby_Ordner", hd_ordner)
    assert pillar.detail["mental_trend"] is not None
    assert pillar.detail["mental_trend"] > 0, (
        f"steigendes Engagement sollte einen positiven Trend ergeben, war {pillar.detail['mental_trend']}"
    )
    # Zu wenige Einträge (< 4) müssen None ergeben, nicht crashen
    assert pillar.detail["physical_trend"] is None
    print("OK: test_development_trend_progress (Mental-Trend:", pillar.detail["mental_trend"], ")")


def test_academic_geburtsjahr_gespeichert_aber_nicht_scorewirksam():
    basis = Path("/tmp/fake_academic_geburtsjahr")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "academic")
    entries_store.eintrag_speichern(ordner, {"datum": HEUTE.isoformat(), "fach": "Mathe", "note": 2.0})

    pillar_ohne_jahr = data_store._load_academic_pillar(basis / "Lernplan_Ordner", hd_ordner)
    assert pillar_ohne_jahr.detail["geburtsjahr"] is None

    profile_settings.teil_speichern(hd_ordner, "academic", {"geburtsjahr": 2000})
    pillar_mit_jahr = data_store._load_academic_pillar(basis / "Lernplan_Ordner", hd_ordner)
    assert pillar_mit_jahr.detail["geburtsjahr"] == 2000
    # Geburtsjahr wird gespeichert/angezeigt, darf den SCORE aber (noch) nicht verändern
    assert pillar_mit_jahr.value == pillar_ohne_jahr.value, (
        "Geburtsjahr ist Architektur-Vorbereitung (wie Balance Score) - darf den Score noch nicht beeinflussen"
    )
    print("OK: test_academic_geburtsjahr_gespeichert_aber_nicht_scorewirksam")


def test_social_geuebte_faehigkeiten():
    basis = Path("/tmp/fake_social_faehigkeiten")
    if basis.exists():
        shutil.rmtree(basis)
    hd_ordner = basis / "HumanDevelopment_Ordner"
    ordner = entries_store.eintraege_ordner(hd_ordner, "social")
    entries_store.eintrag_speichern(ordner, {
        "datum": HEUTE.isoformat(), "kategorie": "skills", "verbindung_pct": 70,
        "faehigkeit": "Conflict resolution",
    })
    entries_store.eintrag_speichern(ordner, {
        "datum": HEUTE.isoformat(), "kategorie": "skills", "verbindung_pct": 60,
        "faehigkeit": "Empathy",
    })

    pillar = data_store._load_social_pillar(hd_ordner)
    assert set(pillar.detail["geuebte_faehigkeiten"]) == {"Conflict resolution", "Empathy"}
    print("OK: test_social_geuebte_faehigkeiten (", pillar.detail["geuebte_faehigkeiten"], ")")


def test_score_engine_isoliert():
    assert score_engine.grade_to_score(1.0) == 100.0
    assert score_engine.grade_to_score(4.0) == 40.0
    assert score_engine.blend_scores([(80, 0.6), (60, 0.4)]) == round(80 * 0.6 + 60 * 0.4, 1)
    assert score_engine.blend_scores([(None, 0.6), (60, 0.4)]) == 60.0
    assert score_engine.blend_scores([(None, 0.5), (None, 0.5)]) is None

    leere_pillars = {k: score_engine.PillarScore(key=k, value=None) for k in score_engine.PILLAR_ORDER}
    result = score_engine.compute_overall_score(leere_pillars)
    assert result.value is None
    assert result.strongest is None

    print("OK: test_score_engine_isoliert")


if __name__ == "__main__":
    test_score_engine_isoliert()
    test_profile_settings_roundtrip()
    test_development_kategorien_aufschluesselung()
    test_social_family_friends_skills_und_freundeszahl()
    test_finance_tracking_income_quality_literacy()
    test_academic_bildungsstufe_und_verstaendnis()
    test_end_to_end_alle_saeulen_vollstaendig()
    test_komplett_leerer_ordner()
    test_development_trend_progress()
    test_academic_geburtsjahr_gespeichert_aber_nicht_scorewirksam()
    test_social_geuebte_faehigkeiten()
    print("\nALLE TESTS BESTANDEN")
