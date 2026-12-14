"""Gemeinsame Test-Konfiguration.

Wichtigste Aufgabe: Tests dürfen NIE die echten Nutzerdaten unter ``Daten/``
anfassen. Deshalb werden die Datenpfade auf ein Wegwerfverzeichnis umgebogen,
bevor irgendein DLive-Modul importiert wird (``config.settings`` liest die
Pfade beim Import).
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest

_PROJEKT = Path(__file__).resolve().parent
if str(_PROJEKT) not in sys.path:
    sys.path.insert(0, str(_PROJEKT))

_TEST_DATEN = tempfile.TemporaryDirectory(prefix="dlive_tests_", ignore_cleanup_errors=True)
os.environ["DLIVE_BASE_DIR"] = _TEST_DATEN.name
os.environ["DLIVE_DATA_DIR"] = _TEST_DATEN.name
# Kein Test darf versehentlich mit echten Zugangsdaten ins Netz gehen.
os.environ["DLIVE_MAIL_ADDRESS"] = ""
os.environ["DLIVE_MAIL_PASSWORD"] = ""
# Sitzungsreste eines aufrufenden DLive-Prozesses dürfen Tests nicht beeinflussen.
for _variable in ("DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER", "DLIVE_SMOKE_TEST"):
    os.environ.pop(_variable, None)


def _display_vorhanden() -> bool:
    """Ob GUI-Tests laufen können – OHNE dafür ein Tk-Fenster zu öffnen.

    Unter Windows schlägt das Anlegen eines zweiten Tk-Interpreters im selben
    Prozess gelegentlich fehl („Can't find a usable init.tcl“). Die Prüfung darf
    deshalb selbst keinen Interpreter verbrauchen.
    """
    if importlib.util.find_spec("tkinter") is None:
        return False
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def pytest_configure(config):
    config.addinivalue_line("markers", "gui: benötigt eine grafische Sitzung (Tk)")
    config.addinivalue_line("markers", "langsam: startet die komplette Anwendung")


def pytest_collection_modifyitems(config, items):
    if _display_vorhanden():
        return
    ueberspringen = pytest.mark.skip(reason="keine grafische Sitzung (unter Linux z. B. mit xvfb-run starten)")
    for item in items:
        if "gui" in item.keywords:
            item.add_marker(ueberspringen)


@pytest.fixture(scope="session")
def tk_fenster():
    """Das EINE versteckte Hauptfenster für alle GUI-Tests dieses Laufs."""
    import customtkinter as ctk

    try:
        wurzel = ctk.CTk()
    except Exception as exc:  # z. B. defekte Tk-Installation
        pytest.skip(f"Tk ist nicht nutzbar: {exc}")
    wurzel.withdraw()
    yield wurzel
    try:
        wurzel.destroy()
    except Exception:
        pass


def pytest_sessionfinish(session, exitstatus):
    # Offene SQLite-Verbindung schliessen, sonst kann Windows den Wegwerfordner nicht entfernen.
    try:
        from src.infrastructure.database.repository import DatabaseManager

        DatabaseManager.reset()
    except Exception:
        pass
