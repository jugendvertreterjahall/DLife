"""
BesteSchule-Integration für DLive.

Bindet die offizielle beste.schule API (Noten, Stundenplan/Klassenbuch,
Profil) als eigene Seite in DLive ein. Siehe ui_frame.py für die
Einbindungs-Anleitung in DLive_bis_zum_Ende.py.
"""

from .ui_frame import BesteSchuleDashboard

__all__ = ["BesteSchuleDashboard"]
