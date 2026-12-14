"""Offline-Prüfung (E39, 12.12.2026): DLive ohne Internet und ohne KI-Dienst – für tests/test_offline.py.

Startet das ECHTE Hauptskript in einem eigenen Prozess mit Wegwerf-Datenordner (vom Test gesetzt), sperrt im Prozess
JEDE Verbindung außer zu localhost (Namensauflösung und connect) und protokolliert jeden Versuch mit dem auslösenden
Projektcode. Ein KI-Dienst läuft nicht (OLLAMA_HOST zeigt auf einen geschlossenen Port). Die Schritte laufen in der
ECHTEN Tk-Hauptschleife (manche Netzfunktionen melden ihr Ergebnis per ``after()`` aus einem Thread – das geht nur mit
laufender Hauptschleife, wie im normalen Betrieb). Fehler in Tk-Rückrufen, in Threads und ERROR-Logs werden gesammelt.

Geprüft werden Start, alle Bereiche, Kernfunktionen (ToDo, Notiz, Termin, Lernplan-Import, Noten, Schulziel,
Passwort-Tresor, Startseite, Jarvis-Direktpfad, Farbschema, Backup samt Wiederherstellung) und die netzabhängigen
Funktionen (freie Jarvis-Frage, beste.schule, Postfach und Mail-Aufträge mit einem ERFUNDENEN Konto, Outlook,
YouTube-Titel) – sie müssen verständlich scheitern, ohne Absturz. Ausgabe: eine JSON-Zeile „OFFLINE {…}“.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import sys
import threading
import time
import tkinter as tk
import tkinter.filedialog as fd
import tkinter.messagebox as mb
import traceback
from datetime import date
from pathlib import Path

import customtkinter as ctk

# DLIVE_PRUEF_PROGRAMM: anderer Programmordner, z. B. der eines gebauten USB-Pakets (packaging/usb_bauen.py)
PROJEKT = Path(os.environ.get("DLIVE_PRUEF_PROGRAMM") or Path(__file__).resolve().parents[1]).resolve()
HAUPTSKRIPT = PROJEKT / "DLive bis zum Ende.py"
sys.path.insert(0, str(PROJEKT))
os.chdir(PROJEKT)

pruefungen: dict[str, bool] = {}
befunde: dict[str, str] = {}             # Klartext-Ergebnisse (z. B. angezeigte Meldungen)
netzversuche: list[dict] = []
fehler_rueckruf: list[str] = []
fehler_thread: list[str] = []
fehler_log: list[str] = []
dialoge: list[dict] = []
zeiten: dict[str, float] = {}


# ------------------------------------------------------------------ Netz sperren (nur localhost erlaubt)
def _lokal(host) -> bool:
    host = str(host).strip("[]")
    return host in {"localhost", "::1"} or host.startswith("127.")


def _ursprung() -> str:
    for rahmen in reversed(traceback.extract_stack()[:-2]):
        datei = Path(rahmen.filename)
        if str(PROJEKT) in str(datei) and datei.name != "offline_treiber.py" and ".venv" not in datei.parts:
            return f"{datei.relative_to(PROJEKT).as_posix()}:{rahmen.lineno} {rahmen.name}"
    return "?"


_aufloesen = socket.getaddrinfo
_verbinden = socket.socket.connect
_verbinden_ex = socket.socket.connect_ex


def _getaddrinfo(host, *args, **kwargs):
    if host is not None and not _lokal(host):
        netzversuche.append({"ziel": str(host), "ursprung": _ursprung()})
        raise socket.gaierror(socket.EAI_NONAME, "Offline-Prüfung: kein Netz")
    return _aufloesen(host, *args, **kwargs)


def _connect(self, adresse):
    if isinstance(adresse, tuple) and not _lokal(adresse[0]):
        netzversuche.append({"ziel": f"{adresse[0]}:{adresse[1]}", "ursprung": _ursprung()})
        raise OSError("Offline-Prüfung: kein Netz")
    return _verbinden(self, adresse)


def _connect_ex(self, adresse):
    if isinstance(adresse, tuple) and not _lokal(adresse[0]):
        netzversuche.append({"ziel": f"{adresse[0]}:{adresse[1]}", "ursprung": _ursprung()})
        return 101                                            # ENETUNREACH
    return _verbinden_ex(self, adresse)


socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = _getaddrinfo, _connect, _connect_ex


# ------------------------------------------------------------------ Fehler und Dialoge mitschreiben
class _LogSammler(logging.Handler):
    def emit(self, eintrag: logging.LogRecord) -> None:
        fehler_log.append(f"{eintrag.name}: {eintrag.getMessage()[:200]}")


logging.getLogger().addHandler(_LogSammler(level=logging.ERROR))
threading.excepthook = lambda a: fehler_thread.append(f"{a.exc_type.__name__}: {str(a.exc_value)[:200]}")
ANTWORTEN = {"Lernplan importieren": True, "Backup wiederherstellen": True}


def _frage(titel, text="", **_):
    antwort = next((wert for teil, wert in ANTWORTEN.items() if teil in str(titel)), False)
    dialoge.append({"art": "frage", "titel": str(titel), "antwort": antwort})
    return antwort


def _meldung(art):
    def melden(titel, text="", **_):
        dialoge.append({"art": art, "titel": str(titel), "text": str(text)[:300]})
    return melden


mb.askyesno = _frage
mb.showinfo, mb.showwarning, mb.showerror = _meldung("info"), _meldung("warnung"), _meldung("fehler")
_echte_hauptschleife = ctk.CTk.mainloop
ctk.CTk.mainloop = lambda self, *a, **k: None                # im Hauptskript nicht blockieren

g: dict = {"__name__": "__main__", "__file__": str(HAUPTSKRIPT)}


def pruefe(name: str, bedingung) -> None:
    pruefungen[name] = bool(bedingung)


def warten(bedingung, sekunden: float):
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        with contextlib.suppress(Exception):               # Bedingung evtl. noch nicht auswertbar
            if bedingung():
                return True
        yield 0.05
    return False


def _texte(widget) -> list[str]:
    gefunden = []
    for kind in widget.winfo_children():
        try:
            wert = kind.cget("text")
        except (ValueError, tk.TclError):
            wert = ""
        if isinstance(wert, str) and wert:
            gefunden.append(wert)
        gefunden.extend(_texte(kind))
    return gefunden


# ------------------------------------------------------------------ Ablauf
def ablauf():
    app = g["app"]
    daten = Path(g["Data_Pfad"])

    # Start: Intro → START → Startseite
    g["start_button_main"].invoke()
    yield 0.3
    pruefe("start_startseite", app.aktueller_main_frame is g["startseite_frame"])

    # Alle Bereiche öffnen
    fehler_vorher, offen = len(fehler_rueckruf), []
    for seite, befehl in list(g["_seiten_befehle"].items()):
        try:
            befehl()
            offen.append(seite)
        except Exception as exc:  # noqa: BLE001
            befunde[f"seite_{seite}"] = f"{type(exc).__name__}: {exc}"
        yield 0.15
    pruefe("alle_bereiche_oeffnen", len(offen) == len(g["_seiten_befehle"]) and len(fehler_rueckruf) == fehler_vorher)
    befunde["bereiche"] = ", ".join(offen)

    # ToDo über die Eingabezeile
    g["_seiten_befehle"]["Todo"]()
    g["todo_eingabe_Eingabe"].insert(0, "Offline-ToDo")
    g["toto_hinzufuegen"]()
    yield 0.1
    todos = g["todo_service"]
    pruefe("todo_anlegen", any(t.titel == "Offline-ToDo" for t in todos.get_all_todos(status="aktiv")))

    # Notiz über das Formular
    g["_seiten_befehle"]["Notizen"]()
    g["neue_notiz"]()
    g["notizen_schreib_ueberschrift"].insert(0, "Offline-Notiz")
    g["notizen_schreib_notizen"].insert("1.0", "Geschrieben ohne Netz.")
    g["notiz_speichern"](meldung=False)
    yield 0.1
    pruefe("notiz_speichern", g["current_notiz_file"] is not None and not [d for d in dialoge if d["art"] == "fehler"])

    # Termin im Kalender
    heute = date.today()
    g["kalender_manager"].event_speichern({"titel": "Offline-Termin", "datum": heute.isoformat(), "startzeit": "10:00",
                                           "kategorie": "Schule"})
    g["kalender_dashboard"].aktualisieren()
    pruefe("termin_anlegen", any(e.get("titel") == "Offline-Termin"
                                 for e in g["kalender_manager"].termine_im_zeitraum(heute, heute).get(heute, [])))

    # Lernplan-Import mit YouTube-Links (Titel stehen in der Datei – kein Netz nötig)
    plan = daten / "offline_plan.json"
    plan.write_text(json.dumps({
        "format": "DLive-Lernplan", "version": 1, "name": "Offline-Plan", "fach": "Test", "beschreibung": "erfunden",
        "module": [{"id": "m1", "titel": "Start", "voraussetzungen": [], "schritte": [{"text": "Lesen", "art": "thema"}],
                    "videos": [{"titel": "Video", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa"}]}]}),
        encoding="utf-8")
    neuer_plan = g["lernplan_importieren"](str(plan))
    yield 0.2
    pruefe("lernplan_import", neuer_plan is not None and neuer_plan.lernplanname == "Offline-Plan")

    # Note, Notenverlauf und Schulziel
    g["_seiten_befehle"]["Schule"]()
    schule = g["beste_schule_frame"]
    schule._notenverlauf.verlauf.eintragen(fach="Mathe", wert_text="2", datum=heute)
    schule._notenverlauf.aktualisieren()
    ziele = schule._schulziele
    ziele.formular_zeigen()
    ziele.zielwert.insert(0, "2,0")
    pruefe("note_und_schulziel", ziele.speichern() and len(schule._notenverlauf.verlauf.aktuell()) == 1)

    # Passwort-Tresor (Argon2id, rein lokal)
    g["_seiten_befehle"]["Passwörter"]()
    pm = g["passwortmanager"]
    satz = "Offline-Testsatz für den Tresor"
    pm.master_feld.insert(0, satz)
    pm.wiederholen_feld.insert(0, satz)
    pm.anlegen()
    angelegt = yield from warten(lambda: pm._war_entsperrt and hasattr(pm, "felder"), 30)
    if angelegt:
        pm.felder["titel"].insert(0, "Offline-Dienst")
        pm.felder["passwort"].insert(0, "Offline-Geheimnis-1")
        angelegt = pm.speichern()
    pruefe("passwort_tresor", angelegt and pm.tresor.vorhanden)

    # Startseite zeigt die Daten, Jarvis-Direktpfad ohne KI, Farbschema
    g["_seiten_befehle"]["Start"]()
    yield 0.2
    pruefe("startseite_zeigt_daten", "Offline-Termin" in _texte(g["startseite"]))
    g["_seiten_befehle"]["Jarvis"]()
    eingabe = g["jarvis_eingabe_entry"]
    eingabe.delete(0, "end")
    eingabe.insert(0, "Lege ein ToDo Offline-Jarvis an")
    start = time.monotonic()
    g["jarvis_chatten"]()
    direkt = yield from warten(lambda: any("Offline-Jarvis" in t.titel for t in todos.get_all_todos(status="aktiv")), 45)
    zeiten["jarvis_direktpfad_s"] = round(time.monotonic() - start, 2)
    pruefe("jarvis_direktpfad_ohne_ki", direkt)
    yield from warten(lambda: not _jarvis_beschaeftigt(), 30)
    g["akzentfarbe_setzen"]("Blau")
    yield 0.2
    pruefe("farbschema_wechsel", len(fehler_rueckruf) == 0)

    # Backup anlegen und wiederherstellen (rein lokal)
    vorher = len(dialoge)
    g["backup_erstellen"]()
    zips = sorted((daten.parent / "Backups").glob("*.zip")) + sorted((daten / "Backups").glob("*.zip"))
    befunde["backup"] = next((d.get("text", "") for d in dialoge[vorher:] if d["art"] in ("info", "fehler")), "")
    if zips:
        fd.askopenfilename = lambda **_: str(zips[-1])
        g["backup_wiederherstellen"]()
        yield 0.3
    pruefe("backup_anlegen_und_wiederherstellen", bool(zips) and any(d["titel"] == "Wiederhergestellt"
                                                                       for d in dialoge[vorher:]))

    # ---------------------------------------------------------- Netzabhängiges: muss verständlich scheitern
    g["_seiten_befehle"]["Jarvis"]()
    verlauf = g["jarvis_chatverlauf"]
    laenge = len(verlauf.get("1.0", "end"))
    eingabe.delete(0, "end")
    eingabe.insert(0, "Erkläre mir kurz die Photosynthese")
    start = time.monotonic()
    g["jarvis_chatten"]()
    yield from warten(lambda: len(verlauf.get("1.0", "end")) > laenge + 40 and not _jarvis_beschaeftigt(), 90)
    yield 1.5                                                  # letzte Meldungen der Sitzung in die Ansicht
    zeiten["jarvis_ohne_ki_s"] = round(time.monotonic() - start, 2)
    antwort = verlauf.get("1.0", "end")[laenge:].strip()
    befunde["jarvis_ohne_ki"] = antwort[-400:]
    pruefe("jarvis_frage_ohne_ki_ohne_absturz", bool(antwort) and not _jarvis_beschaeftigt())

    g["_seiten_befehle"]["Schule"]()
    schule = g["beste_schule_frame"]
    if hasattr(schule, "_token_eingabe"):
        schule._token_eingabe.insert(0, "offline-test-token")
        schule._verbinden()
        ok = yield from warten(lambda: schule._verbindungsfehler_label.cget("text"), 40)
        befunde["beste_schule"] = schule._verbindungsfehler_label.cget("text")
        pruefe("beste_schule_offline_meldung", ok and "fehlgeschlagen" in befunde["beste_schule"])

    # Erfundenes Mailkonto im Wegwerf-Ordner (nie das echte): Postfach, Mail-Aufträge, Startseite
    from mail.config import speichere_mail_config
    from src.infrastructure.security.secret_store import secret_store
    speichere_mail_config(secret_store(daten), "offline@example.invalid", "erfunden", "imap.example.invalid", 993,
                          "offline@example.invalid")
    g["_seiten_befehle"]["Kommunikation"]()
    zentrum = g["kommunikation"]
    if "Postfach" in zentrum._seiten:
        zentrum.zeige("Postfach")
        postfach = zentrum.seite("Postfach")
        postfach.schon_abgerufen = False
        postfach.abrufen()
        ok = yield from warten(lambda: postfach.status.cget("text").startswith("✗"), 40)
        befunde["postfach"] = postfach.status.cget("text")
        pruefe("postfach_offline_meldung", ok)
    steuerung = g["mail_auftrags_steuerung"]
    steuerung.jetzt_pruefen()
    ok = yield from warten(lambda: steuerung.zustand.startswith("✗"), 40)
    befunde["mail_auftraege"] = steuerung.zustand
    pruefe("mail_auftraege_offline_meldung", ok and not steuerung.dienst.automatisch and not steuerung.geplant)
    if "Outlook" in zentrum._seiten:
        zentrum.zeige("Outlook")
        yield 0.3
        befunde["outlook"] = " | ".join(t for t in _texte(zentrum.seite("Outlook")) if len(t) > 20)[:300]
    g["_seiten_befehle"]["Start"]()
    g["startseite"].aktualisieren(extern_erzwingen=True)
    ok = yield from warten(lambda: any(t.startswith("✗") for t in _texte(g["startseite"].kommunikation_karte)), 40)
    pruefe("startseite_mail_offline_meldung", ok)

    from Lernvideo_Modul import youtube_metadata
    meta = youtube_metadata.hole_metadaten("aaaaaaaaaaa")
    pruefe("youtube_titel_offline_ersatz", not meta.kam_von_youtube and bool(meta.title))

    pruefe("keine_fehler_in_rueckrufen", not fehler_rueckruf)
    pruefe("keine_fehler_in_threads", not fehler_thread)


def _jarvis_beschaeftigt() -> bool:
    sitzung = g.get("coding_agent_session")
    for name in ("busy", "is_busy", "running", "beschaeftigt"):
        wert = getattr(sitzung, name, None)
        if isinstance(wert, bool):
            return wert
        if callable(wert):
            try:
                return bool(wert())
            except Exception:  # noqa: BLE001
                return False
    return False


ergebnis: dict = {}


def _fertig(fehler: str | None) -> None:
    ergebnis.update(pruefungen=pruefungen, befunde=befunde, netzversuche=netzversuche, fehler_rueckruf=fehler_rueckruf,
                    fehler_thread=fehler_thread, fehler_log=fehler_log[:40], dialoge=dialoge, zeiten=zeiten, fehler=fehler)
    with contextlib.suppress(Exception):
        g["window"].quit()


def main() -> None:
    start = time.monotonic()
    try:
        exec(compile(HAUPTSKRIPT.read_text(encoding="utf-8"), str(HAUPTSKRIPT), "exec"), g)  # noqa: S102
    except Exception:  # noqa: BLE001
        _fertig("Start fehlgeschlagen:\n" + traceback.format_exc())
        return
    zeiten["start_s"] = round(time.monotonic() - start, 2)
    fenster = g["window"]
    fenster.report_callback_exception = lambda typ, wert, tb: fehler_rueckruf.append(
        f"{typ.__name__}: {str(wert)[:200]} @ {traceback.extract_tb(tb)[-1].name if tb else '?'}")
    schritte = ablauf()

    def weiter() -> None:
        try:
            pause = next(schritte)
        except StopIteration:
            _fertig(None)
            return
        except Exception:  # noqa: BLE001
            _fertig(traceback.format_exc())
            return
        fenster.after(int(pause * 1000), weiter)

    fenster.after(200, weiter)
    fenster.after(600_000, lambda: _fertig("Zeitüberschreitung des Ablaufs"))
    _echte_hauptschleife(fenster)                              # echte Hauptschleife – wie im normalen Betrieb


main()
print("OFFLINE " + json.dumps(ergebnis, ensure_ascii=False, default=str), flush=True)
try:
    g["window"].destroy()
except Exception:  # noqa: BLE001, S110
    pass
os._exit(0)
