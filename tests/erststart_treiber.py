"""Treiber für tests/test_erststart.py (E41) – das echte Hauptprogramm mit Wegwerf-Datenordner.

Neuer Nutzer: (Einführungsvideo, falls vorhanden – ``ERSTSTART_VIDEO=<Ordner>`` setzt eine Attrappe ein, der Player
wird nicht gestartet) → Bestätigung der Rechtstexte → kurze Einrichtungsprüfung. Schon benutztes Konto: höchstens die
Bestätigung, nie eine Einrichtung. Demo (``DLIVE_DEMO=1``): nichts davon, deutliche DEMO-Kennzeichnung.
Ausgabe: eine JSON-Zeile „ERSTSTART {…}“.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

import customtkinter as ctk

PROJEKT = Path(__file__).resolve().parents[1]
HAUPTSKRIPT = PROJEKT / "DLive bis zum Ende.py"
sys.path.insert(0, str(PROJEKT))
os.chdir(PROJEKT)

import tkinter.messagebox as mb

mb.askyesno = lambda *a, **k: False
mb.showinfo = mb.showwarning = mb.showerror = lambda *a, **k: None
ctk.CTk.mainloop = lambda self, *a, **k: None
g: dict = {"__name__": "__main__", "__file__": str(HAUPTSKRIPT)}
VIDEO_AUFRUFE: list[str] = []
if os.environ.get("ERSTSTART_VIDEO"):
    import Lernvideo_Modul.video_store as _video_store
    import src.application.services.einfuehrung as _einfuehrung
    _einfuehrung.ordner = lambda: Path(os.environ["ERSTSTART_VIDEO"])
    _video_store.abspielen = lambda pfad: VIDEO_AUFRUFE.append(str(pfad))


def pumpen(sekunden: float) -> None:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        g["window"].update()
        time.sleep(0.03)


def fenster_der_art(klasse) -> list:
    return [w for w in g["window"].winfo_children() if isinstance(w, klasse) and w.winfo_exists()]


ergebnis: dict = {}
try:
    exec(compile(HAUPTSKRIPT.read_text(encoding="utf-8"), str(HAUPTSKRIPT), "exec"), g)  # noqa: S102 – eigenes Skript
    from ui.einfuehrung import EinfuehrungsFenster
    from ui.ersteinrichtung import EinrichtungsCheck
    from ui.rechtliches import ZustimmungsFenster
    pumpen(2.0)
    ergebnis["titel"] = g["window"].title()
    ergebnis["begruessung"] = g["willkommen_label"].cget("text")
    ergebnis["demo_banner"] = g["_demo_banner"] is not None
    ergebnis["bestehende_nutzung"] = g["_BESTEHENDE_NUTZUNG"]
    ergebnis["farben"] = {"hintergrund": g["FARBE_HINTERGRUND"], "seitenleiste": g["FARBE_SIDEBAR"],
                          "akzent": g["AKTUELLE_AKZENTFARBE"]}
    einfuehrung = fenster_der_art(EinfuehrungsFenster)
    ergebnis["einfuehrung"] = len(einfuehrung)
    warten_bis = time.monotonic() + 6.0     # Video startet 700 ms nach dem Fenster – unter Last später
    while einfuehrung and not VIDEO_AUFRUFE and time.monotonic() < warten_bis:
        pumpen(0.2)
    ergebnis["video_gestartet"] = len(VIDEO_AUFRUFE)
    ergebnis["zustimmung_vor_einfuehrung"] = len(fenster_der_art(ZustimmungsFenster))
    if einfuehrung:
        einfuehrung[0].weiter()
        pumpen(0.6)
    zustimmung = fenster_der_art(ZustimmungsFenster)
    ergebnis["zustimmungsfenster"] = len(zustimmung)
    if os.environ.get("ERSTSTART_ABLEHNEN") and zustimmung:      # Abnahmetest B1: Erststart abbrechen
        mb.askyesno = lambda *a, **k: True
        daten = Path(g["Data_Pfad"])
        zustimmung[0].ablehnen()
        ergebnis["abgelehnt"] = True
        ergebnis["eintraege"] = sorted(p.name for p in daten.iterdir())
        print("ERSTSTART " + json.dumps({"ergebnis": ergebnis, "fehler": None}, ensure_ascii=False), flush=True)
        os._exit(0)
    ergebnis["check_vor_bestaetigung"] = len(fenster_der_art(EinrichtungsCheck))
    if zustimmung:
        fenster = zustimmung[0]
        ergebnis["knopf_vor_haken"] = fenster.knopf.cget("state")
        for variable in fenster.haken.values():
            variable.set(True)
        fenster._pruefen()
        fenster.bestaetigen()
        pumpen(1.0)
    check = fenster_der_art(EinrichtungsCheck)
    ergebnis["einrichtungscheck"] = len(check)
    if check:
        ergebnis["fehlend"] = check[0].fehlend
        check[0].fertig()
        pumpen(0.3)
    daten = Path(g["Data_Pfad"])
    stand_datei = daten / "Einstellungen" / "ersteinrichtung.json"
    stand = json.loads(stand_datei.read_text(encoding="utf-8")) if stand_datei.exists() else {}
    ergebnis["stand"] = {"abgeschlossen": bool(stand.get("abgeschlossen")),
                         "bestehende_nutzung": bool(stand.get("bestehende_nutzung")),
                         "einfuehrung_gesehen": bool(stand.get("einfuehrung_gesehen"))}
    ergebnis["menue"] = list(g["einstellungen_box"].cget("values"))
    protokoll = daten / "Einstellungen" / "zustimmungen.jsonl"
    ergebnis["protokoll_zeilen"] = len(protokoll.read_text(encoding="utf-8").splitlines()) if protokoll.exists() else 0
    ergebnis["seiten"] = sorted(g["_seiten_befehle"])
    # zweiter Aufruf wie bei einem erneuten Start: nichts fehlt mehr, Ersteinrichtung nicht noch einmal automatisch
    g["_erster_start"]()
    pumpen(0.5)
    ergebnis["zweiter_start_fenster"] = len(fenster_der_art(ZustimmungsFenster)) + len(
        fenster_der_art(EinrichtungsCheck)) + len(fenster_der_art(EinfuehrungsFenster))
    fehler = None
except Exception:  # noqa: BLE001 – alles in den Befund
    fehler = traceback.format_exc()
print("ERSTSTART " + json.dumps({"ergebnis": ergebnis, "fehler": fehler}, ensure_ascii=False), flush=True)
try:
    g["window"].destroy()
except Exception:  # noqa: BLE001, S110
    pass
os._exit(0)
