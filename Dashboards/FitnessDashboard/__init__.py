"""
Fitness-Sektion für DLive.

Öffentliche Schnittstelle des Pakets: die Klasse FitnessDashboard (wird
im Hauptprogramm genau wie HumanDevelopmentDashboard eingebunden - siehe
INTEGRATION_GUIDE.md) sowie die Untermodule fitness_engine/models für
eine spätere Jarvis-/KI-Anbindung.
"""

from .ui_dashboard_frame import FitnessDashboard

__all__ = ["FitnessDashboard"]
