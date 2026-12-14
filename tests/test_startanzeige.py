"""Startanzeige beim Start (Abnahmetest 13.12.2026, B4): sofort sichtbar, verschwindet von selbst."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from src.core import startanzeige

PROJEKT = Path(__file__).resolve().parents[1]


@pytest.mark.gui
def test_startanzeige_oeffnet_sofort_und_wartet_nicht_auf_einen_beendeten_start():
    anzeige = startanzeige.oeffnen(PROJEKT / "Assets" / "DLife_Symbol.png")
    assert anzeige is not None
    try:
        beginn = time.monotonic()
        assert anzeige.warten_auf_fenster(4242424, laeuft=lambda: False, zeitlimit=30) is False
        assert time.monotonic() - beginn < 2
    finally:
        anzeige.schliessen()


@pytest.mark.gui
def test_fenster_wird_am_prozess_und_titel_erkannt():
    import tkinter as tk
    wurzel = tk.Tk()
    try:
        wurzel.title("DLife – Fenstertest")
        wurzel.update()
        assert startanzeige.fenster_sichtbar(os.getpid(), "DLife – Fenstertest")
        assert not startanzeige.fenster_sichtbar(os.getpid(), "Ganz anderer Titel")
    finally:
        wurzel.destroy()


def test_starter_schliesst_die_anzeige_sobald_das_hauptfenster_da_ist(monkeypatch):
    import launcher

    class Prozess:
        pid = 1234

        @staticmethod
        def poll():
            return None

    class Anzeige:
        geschlossen = False
        gewartet_auf = None

        def warten_auf_fenster(self, pid, *, laeuft):
            Anzeige.gewartet_auf = pid
            return laeuft()

        def schliessen(self):
            Anzeige.geschlossen = True

    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: Prozess())
    monkeypatch.setattr(launcher, "_ANZEIGE", Anzeige())
    assert launcher._anwendung_starten() == 0
    assert Anzeige.gewartet_auf == 1234 and Anzeige.geschlossen and launcher._ANZEIGE is None
