"""
Human Development Dashboard - Start-Dashboard-Erweiterung für DLive.

Öffentliche API dieses Pakets:
    HumanDevelopmentDashboard  - die CTkFrame-Klasse fürs Dashboard
    SCORE_WEIGHTS              - zentrale Gewichtung der 5 Säulen
    SLEEP_SUB_WEIGHTS          - Gewichtung innerhalb der Sleep-Säule
"""

from .ui_dashboard_frame import HumanDevelopmentDashboard
from .score_engine import SCORE_WEIGHTS, SLEEP_SUB_WEIGHTS

__all__ = ["HumanDevelopmentDashboard", "SCORE_WEIGHTS", "SLEEP_SUB_WEIGHTS"]
