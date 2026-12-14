"""
Lokaler Funktionstest für FitnessDashboard - kein pytest nötig, einfach
ausführen:

    python Dashboards/FitnessDashboard/lokaler_funktionstest.py

Erzeugt ein echtes (kurz sichtbares) Fenster in einem Temp-Ordner und
klickt automatisiert durch die zentralen Abläufe: Training starten,
Übung suchen/hinzufügen, Satz über die echten Eingabefelder eintragen
und abschließen, Training beenden (inkl. echter PR-Erkennung im
Abschluss-Dialog), Plan anlegen, Ziel anlegen und dessen Fortschritt
prüfen. Deine echten Daten unter Daten/ werden dabei nicht angerührt -
alles läuft in einem temporären Ordner, der am Ende automatisch gelöscht
wird. Am Ende steht entweder "ALLE SCHRITTE ERFOLGREICH" oder eine Liste
der fehlgeschlagenen Schritte mit vollständigem Traceback.
"""

import sys
import tempfile
import traceback
from pathlib import Path

# Erlaubt den Aufruf sowohl aus dem Projekt-Hauptordner als auch direkt
# aus dem FitnessDashboard-Ordner heraus.
_PROJEKT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJEKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJEKT_ROOT))

import customtkinter as ctk

from Dashboards.FitnessDashboard import FitnessDashboard
from Dashboards.FitnessDashboard.mock_data import testdaten_erzeugen

FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"

fehler = []


def alle_toplevels(widget):
    """CTkToplevel-Fenster werden mit dem jeweils aufrufenden Frame als
    master erzeugt (nicht zwingend `root`) - hier rekursiv über den
    gesamten Widget-Baum suchen, unabhängig davon wo genau sie hängen."""
    treffer = []
    for kind in widget.winfo_children():
        if isinstance(kind, ctk.CTkToplevel):
            treffer.append(kind)
        treffer.extend(alle_toplevels(kind))
    return treffer


def schritt(beschreibung, funktion):
    try:
        funktion()
        print(f"OK   - {beschreibung}")
    except Exception:
        print(f"FEHLER - {beschreibung}")
        traceback.print_exc()
        fehler.append(beschreibung)


with tempfile.TemporaryDirectory() as tmp:
    data_pfad = Path(tmp)

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("green")
    root = ctk.CTk()
    root.geometry("1200x800")

    dash = None

    def _erzeugen():
        global dash
        dash = FitnessDashboard(root, data_pfad=data_pfad, farbe_hintergrund=FARBE_HINTERGRUND,
                                 farbe_sidebar=FARBE_SIDEBAR, corner_radius=0, height=800, width=1200)
        dash.grid(row=0, column=0, sticky="nsew")
        root.grid_rowconfigure(0, weight=1)
        root.grid_columnconfigure(0, weight=1)
        root.update()

    schritt("FitnessDashboard erzeugen (leerer Zustand, Start-Tab)", _erzeugen)

    def _alle_tabs_oeffnen():
        for schluessel in ("plaene", "uebungen", "fortschritt", "verlauf", "ziele", "start"):
            dash.zeige(schluessel)
            root.update()

    schritt("Alle Tabs im leeren Zustand öffnen (Empty States)", _alle_tabs_oeffnen)

    def _refresh_ohne_laufendes_training():
        dash.refresh()
        root.update()

    schritt(".refresh() ohne laufendes Training", _refresh_ohne_laufendes_training)

    # -------------------------------------------------- Freies Training
    def _freies_training():
        dash._freies_training_starten()
        root.update()
        assert dash._aktuelle_ansicht == "tracker"
        tracker = dash._frames["tracker"]
        assert tracker.workout is not None and tracker.workout.status == "laufend"

    schritt("Freies Training starten -> Tracker aktiv", _freies_training)

    def _uebung_hinzufuegen_und_saetze():
        tracker = dash._frames["tracker"]
        tracker._suchfeld_umschalten()
        root.update()
        tracker._such_eingabe.insert(0, "Bankdrücken")
        tracker._suche_aktualisieren()
        root.update()
        from Dashboards.FitnessDashboard.exercise_database import uebung_nach_id
        bankdruecken = uebung_nach_id("brust_bankdruecken")
        tracker._uebung_aus_suche_hinzufuegen(bankdruecken)
        root.update()
        assert len(tracker.workout.uebungen) == 1
        ue = tracker.workout.uebungen[0]

        # ersten Satz über die echten Eingabefelder eintragen ("Satz speichern"
        # muss wirklich einen Satz speichern - Punkt 24)
        rahmen = tracker._scroll.winfo_children()[0]
        # Eingabezeile ist das letzte Kind im Übungs-Rahmen (Grid-Reihe 3)
        eingabezeile = [w for w in rahmen.winfo_children()
                        if isinstance(w, type(rahmen)) and w.grid_info().get("row") == 3][0]
        felder = eingabezeile.winfo_children()
        gewicht_feld = felder[1]
        wdh_feld = felder[2]
        gewicht_feld.insert(0, "60")
        wdh_feld.insert(0, "10")
        tracker._satz_abschliessen(ue, gewicht_feld, wdh_feld, felder[3])
        root.update()
        assert len(ue.saetze) == 1 and ue.saetze[0].erledigt is True
        assert ue.saetze[0].gewicht_kg == 60 and ue.saetze[0].wiederholungen == 10

        # Pause-Timer sollte jetzt sichtbar sein
        assert tracker._pausenzeile.winfo_ismapped()

    schritt("Übung suchen+hinzufügen, Satz über echte Eingabefelder abschließen", _uebung_hinzufuegen_und_saetze)

    def _training_beenden_und_gespeichert_pruefen():
        tracker = dash._frames["tracker"]
        workout_id = tracker.workout.id
        tracker._training_beenden_durchfuehren()
        root.update()
        gespeicherte = dash.store.alle_workouts()
        passende = [w for w in gespeicherte if w.id == workout_id]
        assert len(passende) == 1
        assert passende[0].status == "abgeschlossen"
        assert passende[0].volumen() == 600

    schritt("Training beenden -> wirklich als 'abgeschlossen' gespeichert, Volumen korrekt",
            _training_beenden_und_gespeichert_pruefen)

    def _zusammenfassungsdialog_schliessen():
        # Der Zusammenfassungs-Dialog ist ein eigenes Toplevel - für den Test
        # einfach das zuletzt geöffnete Toplevel-Fenster schließen (entspricht
        # einem Klick auf "Weiter").
        toplevels = alle_toplevels(root)
        assert toplevels, "Zusammenfassungsdialog wurde nicht angezeigt"
        # "Weiter"-Button ist der letzte Button im Dialog
        knopf = [w for w in toplevels[0].winfo_children() if isinstance(w, ctk.CTkButton)][-1]
        knopf.invoke()
        root.update()
        assert dash._aktuelle_ansicht == "start"

    schritt("Zusammenfassungs-Dialog zeigt sich und 'Weiter' führt zurück zum Start",
            _zusammenfassungsdialog_schliessen)

    # ------------------------------------------------ Zweites Training: PR
    def _zweites_training_mit_pr():
        dash._freies_training_starten()
        tracker = dash._frames["tracker"]
        from Dashboards.FitnessDashboard.exercise_database import uebung_nach_id
        from Dashboards.FitnessDashboard import fitness_engine as engine
        bankdruecken = uebung_nach_id("brust_bankdruecken")
        tracker._uebung_aus_suche_hinzufuegen(bankdruecken)
        ue = tracker.workout.uebungen[0]
        satz = engine.satz_hinzufuegen(ue, 65, 10)  # schwerer als beim ersten Mal (60kg)
        engine.satz_abschliessen(satz)
        dash.store.workout_speichern(tracker.workout)
        tracker._neu_zeichnen()
        root.update()
        tracker._training_beenden_durchfuehren()
        root.update()
        toplevels = alle_toplevels(root)
        assert toplevels, "Zusammenfassungsdialog (2. Training) fehlt"
        text_labels = []
        def sammle(widget):
            for kind in widget.winfo_children():
                if isinstance(kind, ctk.CTkLabel):
                    text_labels.append(kind.cget("text"))
                sammle(kind)
        sammle(toplevels[0])
        gefunden = any("Rekord" in t or "🏆" in t for t in text_labels)
        assert gefunden, f"Kein PR-Hinweis im Dialog gefunden: {text_labels}"
        knopf = [w for w in toplevels[0].winfo_children() if isinstance(w, ctk.CTkButton)][-1]
        knopf.invoke()
        root.update()

    schritt("Zweites (schwereres) Training -> echte PR-Erkennung zeigt sich im Abschluss-Dialog",
            _zweites_training_mit_pr)

    def _achievement_erstes_training_frei():
        achievements = dash.store.achievements_laden()
        frei = {a.id for a in achievements if a.freigeschaltet}
        assert "erstes_training" in frei, f"Achievements: {achievements}"

    schritt("Achievement 'Erstes Training' nach Abschluss automatisch freigeschaltet",
            _achievement_erstes_training_frei)

    # --------------------------------------------------------------- Plan
    def _plan_erstellen_und_editor_oeffnen():
        dash.zeige("plaene")
        root.update()
        plan_frame = dash._frames["plaene"]
        plan_frame._neuen_plan_beginnen()
        root.update()
        plan_frame._name_feld.delete(0, "end")
        plan_frame._name_feld.insert(0, "Push Day Test")
        plan_frame._uebung_picker_oeffnen()
        root.update()
        toplevels = alle_toplevels(root)
        assert toplevels, "Übungs-Picker-Dialog wurde nicht geöffnet"
        browser = toplevels[-1].winfo_children()[0]
        # Ersten Ergebnis-Button im Browser anklicken (führt on_auswahl aus)
        ergebnisse = browser._liste.winfo_children()
        assert ergebnisse, "Übungsbrowser zeigt keine Ergebnisse"
        erste_karte = ergebnisse[0]
        hinzufuegen_btn = [w for w in erste_karte.winfo_children()
                            if isinstance(w, ctk.CTkButton)][0]
        hinzufuegen_btn.invoke()
        root.update()
        assert len(plan_frame._plan.uebungen) == 1
        plan_frame._plan_speichern()
        root.update()
        assert len(dash.store.alle_plaene()) == 1

    schritt("Trainingsplan erstellen: Name setzen, Übung per Picker hinzufügen, speichern",
            _plan_erstellen_und_editor_oeffnen)

    def _plan_training_starten():
        dash.zeige("plaene")
        root.update()
        plan = dash.store.alle_plaene()[0]
        dash._training_aus_plan_starten(plan)
        root.update()
        tracker = dash._frames["tracker"]
        assert tracker.workout is not None
        assert len(tracker.workout.uebungen) == len(plan.uebungen)
        tracker._training_abbrechen_bestaetigt()
        root.update()

    schritt("Training aus Plan starten übernimmt die Plan-Übungen", _plan_training_starten)

    # --------------------------------------------------------------- Ziel
    def _ziel_erstellen_und_fortschritt():
        from Dashboards.FitnessDashboard.models import Fitnessziel, neue_id, jetzt_iso
        ziel = Fitnessziel(id=neue_id(), titel="Bankdrücken: 100 kg", typ="uebung_gewicht",
                            zielwert=100, uebung_id="brust_bankdruecken", einheit="kg",
                            erstellt_am=jetzt_iso())
        dash.store.ziel_speichern(ziel)
        dash.zeige("ziele")
        root.update()
        # Bestwert für Bankdrücken war 65 kg (zweites Training oben) -> 65%.
        rekorde = dash.store.rekorde_laden()
        from Dashboards.FitnessDashboard import fitness_engine as engine
        fortschritt = engine.ziel_fortschritt(ziel, dash.store.alle_workouts(),
                                               rekorde.get("bestwerte", {}))
        assert abs(fortschritt - 0.65) < 1e-6, fortschritt

    schritt("Ziel anlegen: Fortschritt wird korrekt aus echten Bestwerten berechnet",
            _ziel_erstellen_und_fortschritt)

    def _mock_daten_und_fortschrittsansicht():
        testdaten_erzeugen(dash.store, anzahl_workouts=9)
        dash.zeige("fortschritt")
        root.update()
        dash.zeige("verlauf")
        root.update()
        historie = dash._frames["verlauf"]
        alle = [w for w in dash.store.alle_workouts() if w.status == "abgeschlossen"]
        historie._workout_oeffnen(alle[0])
        root.update()
        historie._zur_liste()
        root.update()

    schritt("Mock-Testdaten laden, Fortschrittsansicht + Trainingshistorie (Liste & Detail) rendern",
            _mock_daten_und_fortschrittsansicht)

    root.destroy()

print()
if fehler:
    print(f"{len(fehler)} Schritt(e) fehlgeschlagen:")
    for f in fehler:
        print(" -", f)
    sys.exit(1)
else:
    print("ALLE SCHRITTE ERFOLGREICH - die Fitness-Sektion läuft in dieser Umgebung.")
