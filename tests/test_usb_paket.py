"""E39 (12.12.2026): tragbares Windows-Paket (packaging/usb_bauen.py) – nie Daten, Geheimnisse oder Entwicklerdateien,
nie einen fremden Ordner überschreiben, beim Neubau die Daten auf dem Stick behalten; das gebaute Paket ist eigenständig.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]


def _modul():
    spec = importlib.util.spec_from_file_location("usb_bauen", PROJEKT / "packaging" / "usb_bauen.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def test_nur_programmdateien_ohne_daten_geheimnisse_und_entwicklung():
    dateien = _modul()._programmdateien()
    assert "DLive bis zum Ende.py" in dateien and "requirements-lock.txt" in dateien
    assert not [p for p in dateien if p.startswith(("tests/", "packaging/", "Daten/", ".venv/")) or p in {
        "AI_HANDOFF.md", ".env", "requirements-dev.txt"} or "__pycache__" in p or p.endswith((".pyc", ".db", ".zip"))]
    entwicklerdoku = {"docs/USB_PAKETIERUNG.md", "docs/STARTSEITE_VORSCHLAG.md", "docs/lizenzliste_erzeugen.py",
                      "docs/AI_HANDOFF_ARCHIV.md", "Design_Update_Bericht.md"}
    assert entwicklerdoku <= set(_modul().AUSSCHLUSS) and not entwicklerdoku & set(dateien)   # auch wenn committet
    assert not [p for p in dateien if "tests" in p.split("/")[:-1] or p.rsplit("/", 1)[-1].startswith("test_")
                or p.endswith(("conftest.py", "INTEGRATION_GUIDE.md"))]                        # auch in Unterordnern
    assert "Lernvideo_Modul/LIESMICH.md" in dateien                    # eine Meldung der App verweist darauf
    # E41: neue, noch nicht committete Programmdateien kommen mit – Entwicklerdoku (docs/entwicklung/) nicht
    assert {"src/installation/installation.py", "ui/einrichtung.py", "config/produkt.json", "Assets/DLife.ico"} <= set(dateien)
    assert not [p for p in dateien if p.startswith("docs/entwicklung/")]


def test_lock_und_fremde_ziele(tmp_path):
    usb = _modul()
    assert len(usb._lock_pakete()) >= 10 and "customtkinter" in usb._lock_pakete()
    fremd = tmp_path / "Stick" / "DLife"
    fremd.mkdir(parents=True)
    (fremd / "urlaubsfotos.txt").write_text("fremd", encoding="utf-8")
    with pytest.raises(usb.PaketFehler, match="kein DLife-Paket"):
        usb._ziel_vorbereiten(fremd)
    assert (fremd / "urlaubsfotos.txt").exists()
    with pytest.raises(usb.PaketFehler, match="Projektordner"):
        usb._ziel_vorbereiten(PROJEKT / "build" / "DLife")


def test_neubau_ueber_paket_behaelt_die_daten(tmp_path):
    usb = _modul()
    paket = tmp_path / "Stick" / "DLife"
    for teil in ("python", "programm", "Daten/Notizen_Ordner"):
        (paket / teil).mkdir(parents=True)
    (paket / usb.MARKE).write_text("{}", encoding="utf-8")
    (paket / "Daten" / "Notizen_Ordner" / "meine.json").write_text("bleibt", encoding="utf-8")
    (paket / "programm" / "alt.py").write_text("alt", encoding="utf-8")
    assert usb._ziel_vorbereiten(paket) is True
    assert not (paket / "programm").exists() and not (paket / "python").exists()
    assert (paket / "Daten" / "Notizen_Ordner" / "meine.json").read_text(encoding="utf-8") == "bleibt"


@pytest.mark.langsam
@pytest.mark.skipif(platform.system() != "Windows" or sys.prefix == sys.base_prefix,
                    reason="Paket wird unter Windows aus der Projekt-.venv gebaut")
def test_gebautes_paket_ist_eigenstaendig(tmp_path):
    bericht = _modul().bauen(tmp_path)
    paket = Path(bericht["ziel"])
    assert bericht["gesamt_mib"] < 200 and (paket / "Daten").is_dir() and (paket / "LIESMICH.txt").is_file()
    assert "DLIVE_BASE_DIR" in (paket / "DLife starten.bat").read_text(encoding="ascii")
    assert (paket / "DLife.exe").stat().st_size > 4000 and "launcher.py" in (paket / "DLife starten.bat").read_text(encoding="ascii")
    assert list((paket / "LIZENZEN").glob("*license.terms"))                  # E41: Tcl/Tk-Lizenz liegt bei
    assert not list(paket.rglob(".env")) and not (paket / "programm" / "tests").exists()
    umgebung = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}}
    umgebung["PYTHONNOUSERSITE"] = "1"
    probe = subprocess.run(
        [str(paket / "python" / "python.exe"), "-c",
         ("import sys, tkinter, customtkinter, PIL, requests, cryptography, tzdata; "
          "print(all('DLife' in p for p in sys.path if p))")],
        capture_output=True, text=True, env=umgebung, timeout=120, check=False)
    assert probe.returncode == 0 and probe.stdout.strip() == "True", probe.stderr[-1500:]
