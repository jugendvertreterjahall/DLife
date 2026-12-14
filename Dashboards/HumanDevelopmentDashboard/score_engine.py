"""
Score Engine für das DLive Human Development Dashboard.

WICHTIG (siehe Masterprompt Abschnitt 32 - "Score Engine"):
Diese Datei enthält AUSSCHLIESSLICH Berechnungslogik. Kein tkinter- oder
customtkinter-Import, keine UI-Zugriffe. Die UI-Schicht (ui_dashboard_frame.py)
darf berechnete Werte nur ANZEIGEN, nie selbst berechnen.

Pipeline (Abschnitt 32):
    Raw Data -> Category Metrics -> Pillar Scores (0-100)
    -> Weighted Overall Score -> Balance Score (Platzhalter) -> Insights

Alle Gewichtungen liegen zentral in diesem Modul (Abschnitt 8) - nicht an
mehreren Stellen im Code verstreut.
"""

from dataclasses import dataclass, field
from typing import Optional


# ---------------------------------------------------------------------------
# 1) GEWICHTUNGEN - zentral, einfach änderbar (Abschnitt 8)
# ---------------------------------------------------------------------------

SCORE_WEIGHTS = {
    "sleep": 0.30,
    "academic": 0.25,
    "development": 0.20,
    "social": 0.20,
    "finance": 0.05,
}

SLEEP_SUB_WEIGHTS = {
    "duration": 0.40,
    "quality": 0.40,
    "consistency": 0.20,
}

# Unterhalb dieser gemeinsamen Gewichtung der verfügbaren Säulen zeigt das
# Dashboard "nicht genug Daten für einen Gesamtwert" statt einer Zahl, die
# eigentlich nur auf 1-2 Säulen basiert (Abschnitt 34/35).
MIN_CONFIDENT_WEIGHT = 0.35

PILLAR_ORDER = ["sleep", "academic", "development", "social", "finance"]

PILLAR_LABELS = {
    "sleep": "Sleep",
    "academic": "Academic",
    "development": "Development",
    "social": "Social",
    "finance": "Finance",
}

PILLAR_ICONS = {
    "sleep": "😴",
    "academic": "🎓",
    "development": "🏋️",
    "social": "👥",
    "finance": "💰",
}


# ---------------------------------------------------------------------------
# 2) DATENKLASSEN
# ---------------------------------------------------------------------------

@dataclass
class PillarScore:
    """Ergebnis EINER Säule. `value=None` bedeutet 'unbekannt/keine Daten' -
    das ist bewusst etwas anderes als `value=0` (Abschnitt 34)."""

    key: str
    value: Optional[float]
    confidence: float = 1.0          # 0-1: Datenabdeckung (Abschnitt 35)
    is_mock: bool = False            # True = Demo-/Platzhalterdaten (Abschnitt 39)
    trend_week: Optional[float] = None
    trend_month: Optional[float] = None
    detail: dict = field(default_factory=dict)

    @property
    def has_data(self) -> bool:
        return self.value is not None


@dataclass
class OverallScoreResult:
    value: Optional[float]
    confidence: float
    contributing_weight: float
    includes_mock: bool
    pillars: dict
    strongest: Optional[str]
    most_potential: Optional[str]


# ---------------------------------------------------------------------------
# 3) SCHLAF-FORMEL (Abschnitt 11)
# ---------------------------------------------------------------------------

def compute_sleep_score(duration_pct, quality_pct, consistency_pct) -> Optional[float]:
    """
    Alle drei Parameter je 0-100 oder None. Fehlt eine Komponente, wird nur
    mit den vorhandenen (neu normierten) Gewichten gerechnet. Fehlen ALLE,
    gibt es None zurück (siehe PillarScore.has_data).
    """
    parts = {
        "duration": duration_pct,
        "quality": quality_pct,
        "consistency": consistency_pct,
    }
    available = {k: v for k, v in parts.items() if v is not None}
    if not available:
        return None
    weight_sum = sum(SLEEP_SUB_WEIGHTS[k] for k in available)
    weighted = sum(v * SLEEP_SUB_WEIGHTS[k] for k, v in available.items())
    return round(weighted / weight_sum, 1)


# ---------------------------------------------------------------------------
# 4) GESAMT-SCORE (Abschnitt 8)
# ---------------------------------------------------------------------------

def compute_overall_score(pillars: dict) -> OverallScoreResult:
    """
    pillars: dict[str, PillarScore]. Fehlende/None-Säulen werden aus der
    Gewichtung ausgeschlossen und die übrigen Gewichte neu normiert - statt
    sie als 0 zu werten, was Nutzer mit wenig Daten künstlich schlecht
    aussehen lassen würde.
    """
    available = {k: p for k, p in pillars.items() if p.has_data}
    contributing_weight = sum(SCORE_WEIGHTS.get(k, 0) for k in available)

    if contributing_weight <= 0:
        overall = None
    else:
        weighted_sum = sum(p.value * SCORE_WEIGHTS.get(k, 0) for k, p in available.items())
        overall = round(weighted_sum / contributing_weight, 1)

    # Für "Strongest" / "Biggest Potential" zählen nur ECHTE Säulen - Demo-
    # Daten sollen nie als "deine Stärke" verkauft werden (Abschnitt 39).
    real_scored = [(k, p.value) for k, p in available.items() if not p.is_mock]
    if len(real_scored) >= 2:
        strongest = max(real_scored, key=lambda kv: kv[1])[0]
        most_potential = min(real_scored, key=lambda kv: kv[1])[0]
    else:
        strongest = None
        most_potential = None

    includes_mock = any(p.is_mock for p in available.values())

    return OverallScoreResult(
        value=overall,
        confidence=contributing_weight,
        contributing_weight=contributing_weight,
        includes_mock=includes_mock,
        pillars=pillars,
        strongest=strongest,
        most_potential=most_potential,
    )


def overall_has_enough_data(result: OverallScoreResult) -> bool:
    return result.value is not None and result.contributing_weight >= MIN_CONFIDENT_WEIGHT


# ---------------------------------------------------------------------------
# 5) BALANCE SCORE - Architektur-Platzhalter (Abschnitt 9)
# ---------------------------------------------------------------------------

def compute_balance_score(pillars: dict) -> Optional[float]:
    """
    ABSICHTLICH NICHT FINAL.

    Masterprompt Abschnitt 9 ist explizit: keine Formel erfinden und als
    endgültig festlegen, solange sie nicht sauber definiert ist. Diese
    Funktion ist der vorgesehene Erweiterungspunkt - sie liefert aktuell
    immer None, damit die UI einen "Coming soon"-Zustand zeigen kann statt
    einer nicht abgesegneten Zahl. Sobald die Formel feststeht, gehört die
    Implementierung ausschließlich hierher.
    """
    return None


# ---------------------------------------------------------------------------
# 6) HILFSFORMELN für mehrere Datenquellen pro Säule
# ---------------------------------------------------------------------------

def grade_to_score(note: float) -> float:
    """Wandelt eine deutsche Schulnote (1.0 = beste, 6.0 = schlechteste) in
    einen 0-100-Score um: 1.0 -> 100, 4.0 -> 40, 6.0 -> 0."""
    note = max(1.0, min(6.0, note))
    return round((6.0 - note) / 5.0 * 100, 1)


def blend_scores(pairs) -> Optional[float]:
    """
    pairs: Liste von (wert, gewicht)-Tupeln. `wert` darf None sein (Signal
    fehlt) - wird dann ausgeschlossen und die übrigen Gewichte neu normiert,
    nach demselben Prinzip wie compute_overall_score. Nützlich, wenn eine
    Säule aus mehreren Quellen gespeist wird (z.B. Academic aus Lernplan-
    Fortschritt UND echten Noteneinträgen).
    """
    verfuegbar = [(w, g) for w, g in pairs if w is not None and g > 0]
    if not verfuegbar:
        return None
    gewicht_summe = sum(g for _, g in verfuegbar)
    gewichtet = sum(w * g for w, g in verfuegbar)
    return round(gewichtet / gewicht_summe, 1)
