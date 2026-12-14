"""
KLAR MARKIERTE MOCK-/PLATZHALTERDATEN - siehe Abschnitt 22 und 39 des
Masterprompts.

Diese Datei existiert NUR, damit sich das Dashboard vollständig anfühlt,
obwohl DLive aktuell (noch) keinen Sleep- oder Social-Tracker besitzt. Die
Werte sind FEST (nicht zufällig), damit Verlauf/Trend-Anzeigen im Dashboard
nicht bei jedem Neustart widersprüchlich wirken.

REGEL FÜR SPÄTER: Sobald ein echter Tracker existiert, wird NUR die
jeweilige Funktion hier durch eine echte Ladefunktion in data_store.py
ersetzt (siehe dort _load_academic_pillar / _load_development_pillar als
Vorlage, wie eine "echte" Ladefunktion aussieht). Diese Datei kann für den
jeweiligen Bereich dann ersatzlos entfallen.

Diese Werte werden NIEMALS in eine JSON-Datei geschrieben oder als echte
Nutzerdaten gespeichert - sie werden bei jedem Laden neu erzeugt.
"""

from .score_engine import PillarScore, compute_sleep_score


def mock_sleep_pillar() -> PillarScore:
    duration_pct = 82.0
    quality_pct = 76.0
    consistency_pct = 68.0

    score = compute_sleep_score(duration_pct, quality_pct, consistency_pct)

    return PillarScore(
        key="sleep",
        value=score,
        confidence=1.0,
        is_mock=True,
        detail={
            "duration_pct": duration_pct,
            "quality_pct": quality_pct,
            "consistency_pct": consistency_pct,
            "duration_label": "8h 14m",
        },
    )


def mock_social_pillar() -> PillarScore:
    family = 74.0
    friends_quality = 71.0
    social_skills = 64.0
    score = round(family * 0.4 + friends_quality * 0.35 + social_skills * 0.25, 1)

    return PillarScore(
        key="social",
        value=score,
        confidence=1.0,
        is_mock=True,
        detail={
            "family": family,
            "friends_quality": friends_quality,
            "social_skills": social_skills,
        },
    )
