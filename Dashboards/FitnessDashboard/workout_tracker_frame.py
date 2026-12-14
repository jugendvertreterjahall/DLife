"""
Live-Workout-Tracker (Punkt 5 und 17 des Fitness-Auftrags).

Der zentrale, möglichst reibungslose Ablauf: Training starten -> Übung
auswählen -> Satz eintragen -> Satz abschließen -> nächster Satz. Alle
Übungen eines Workouts stehen scrollbar auf einem Screen (kein Springen
durch Unterseiten während des Trainings). Nach jedem abgeschlossenen Satz
wird sofort gespeichert (data_store), damit bei einem Absturz/Schließen
keine Trainingsdaten verloren gehen - ein "laufendes" Workout kann beim
nächsten Öffnen der Fitness-Sektion fortgesetzt werden.
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from . import fitness_engine as engine
from . import ui_kit as ui
from .data_store import FitnessDataStore
from .exercise_database import suche_uebungen, uebung_nach_id
from .models import Trainingsplan, Uebung, Workout, WorkoutUebung

STANDARD_PAUSE_SEKUNDEN = 90


class WorkoutTrackerFrame(ctk.CTkFrame):
    def __init__(self, master, store: FitnessDataStore, farbe_hintergrund: str,
                 farbe_sidebar: str, on_beendet: Callable[[], None], **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.store = store
        self.farbe_sidebar = farbe_sidebar
        self.on_beendet = on_beendet

        self.workout: Optional[Workout] = None
        self._eigene_uebungen: list[Uebung] = []
        self._alle_workouts_cache: list[Workout] = []
        self._timer_lauf_id: Optional[str] = None
        self._pause_lauf_id: Optional[str] = None
        self._pause_restsekunden = 0
        self._suchfeld_offen = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._kopfzeile_bauen()
        self._pausenzeile_bauen()
        self._inhalt_bauen()

    # ------------------------------------------------------------ Aufbau
    def _kopfzeile_bauen(self) -> None:
        kopf = ctk.CTkFrame(self, fg_color=self.farbe_sidebar, corner_radius=0, height=64)
        kopf.grid(row=0, column=0, sticky="ew")
        kopf.grid_columnconfigure(1, weight=1)
        kopf.grid_propagate(False)

        self._abbrechen_btn = ctk.CTkButton(
            kopf, text="✕", width=40, height=40, fg_color="transparent",
            hover_color=ui.farbe("knopf_hover"), font=("Candara", 18, "bold"),
            command=self._training_abbrechen)
        self._abbrechen_btn.grid(row=0, column=0, padx=(14, 6), pady=12)

        self._name_label = ctk.CTkLabel(kopf, text="Training", font=ui.SCHRIFT_ABSCHNITT,
                                         text_color=ui.farbe("text_sidebar"), anchor="w")
        self._name_label.grid(row=0, column=1, sticky="w")

        self._timer_label = ctk.CTkLabel(kopf, text="0:00", font=("Candara", 18, "bold"),
                                          text_color=ui.akzent_text(ui.farbe("sidebar")))
        self._timer_label.grid(row=0, column=2, padx=16)

        self._beenden_btn = ui.primaerer_button(
            kopf, "Training beenden", self._training_beenden, height=34, width=150)
        self._beenden_btn.grid(row=0, column=3, padx=14)

    def _pausenzeile_bauen(self) -> None:
        self._pausenzeile = ctk.CTkFrame(self, fg_color=ui.farbe("sidebar"), corner_radius=0, height=40)
        self._pausenzeile.grid(row=1, column=0, sticky="ew")
        self._pausenzeile.grid_columnconfigure(0, weight=1)
        self._pausenzeile.grid_propagate(False)
        self._pause_label = ctk.CTkLabel(self._pausenzeile, text="", font=ui.SCHRIFT_TEXT,
                                          text_color=ui.akzent_text(ui.farbe("sidebar")))
        self._pause_label.grid(row=0, column=0, sticky="e", padx=(0, 10))
        self._pause_ueberspringen_btn = ctk.CTkButton(
            self._pausenzeile, text="Überspringen", width=110, height=26,
            fg_color=ui.FARBE_KARTE_HELL, hover_color=ui.FARBE_KARTE,
            font=ui.SCHRIFT_KLEIN, command=self._pause_ueberspringen)
        self._pause_ueberspringen_btn.grid(row=0, column=1, padx=14)
        self._pausenzeile.grid_remove()

    def _inhalt_bauen(self) -> None:
        self._scroll = ui.scrollbarer_bereich(self)
        self._scroll.grid(row=2, column=0, sticky="nsew", padx=20, pady=(14, 6))
        self._scroll.grid_columnconfigure(0, weight=1)

        unten = ctk.CTkFrame(self, fg_color="transparent")
        unten.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 16))
        unten.grid_columnconfigure(0, weight=1)
        self._uebung_hinzufuegen_btn = ui.sekundaerer_button(
            unten, "+ Übung hinzufügen", self._suchfeld_umschalten)
        self._uebung_hinzufuegen_btn.grid(row=0, column=0, sticky="ew")

        self._suchbereich = ctk.CTkFrame(self, fg_color=ui.FARBE_KARTE, corner_radius=12)
        self._such_eingabe = ctk.CTkEntry(self._suchbereich, placeholder_text="Übung suchen…",
                                           font=ui.SCHRIFT_TEXT, height=36)
        self._such_eingabe.pack(fill="x", padx=12, pady=(12, 8))
        self._such_eingabe.bind("<KeyRelease>", lambda e: self._suche_aktualisieren())
        self._suchergebnisse = ctk.CTkFrame(self._suchbereich, fg_color="transparent")
        self._suchergebnisse.pack(fill="x", padx=12, pady=(0, 12))

    # -------------------------------------------------------- Steuerung
    def training_starten(self, name: str, plan: Optional[Trainingsplan] = None,
                          eigene_uebungen: Optional[list[Uebung]] = None) -> None:
        self._eigene_uebungen = eigene_uebungen or []
        self._alle_workouts_cache = self.store.alle_workouts()
        workout = engine.neues_workout(
            name, plan_id=plan.id if plan else None, plan_name=plan.name if plan else None)
        if plan:
            for pu in plan.uebungen:
                u = uebung_nach_id(pu.uebung_id, self._eigene_uebungen)
                engine.uebung_zu_workout_hinzufuegen(
                    workout, pu.uebung_id, pu.uebung_name, u.muskelgruppe if u else "")
        engine.workout_starten(workout)
        self.store.workout_speichern(workout)
        self._workout_anzeigen(workout)

    def laufendes_training_fortsetzen(self, workout: Workout,
                                       eigene_uebungen: Optional[list[Uebung]] = None) -> None:
        self._eigene_uebungen = eigene_uebungen or []
        self._alle_workouts_cache = self.store.alle_workouts()
        self._workout_anzeigen(workout)

    def _workout_anzeigen(self, workout: Workout) -> None:
        self.workout = workout
        self._name_label.configure(text=workout.name)
        self._pausenzeile.grid_remove()
        self._suchbereich.grid_remove()
        self._suchfeld_offen = False
        self._neu_zeichnen()
        self._timer_tick()

    # ------------------------------------------------------- Zeichnen
    def _neu_zeichnen(self) -> None:
        for kind in self._scroll.winfo_children():
            kind.destroy()
        if not self.workout or not self.workout.uebungen:
            ui.leerer_hinweis(
                self._scroll,
                "Noch keine Übungen in diesem Training.\nFüge unten deine erste Übung hinzu."
            ).grid(row=0, column=0, sticky="w", pady=20)
            return
        vorherige_workouts = [w for w in self._alle_workouts_cache if w.id != self.workout.id]
        for index, ue in enumerate(self.workout.uebungen):
            karte = self._uebung_karte_bauen(self._scroll, ue, index, vorherige_workouts)
            karte.grid(row=index, column=0, sticky="ew", pady=(0, 14))

    def _uebung_karte_bauen(self, container, ue: WorkoutUebung, index: int,
                             vorherige_workouts: list[Workout]) -> ctk.CTkFrame:
        rahmen = ui.karte(container)
        rahmen.grid_columnconfigure(0, weight=1)
        if ue.uebersprungen:
            rahmen.configure(fg_color=ui.farbe("feld"))

        kopf = ctk.CTkFrame(rahmen, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        kopf.grid_columnconfigure(0, weight=1)
        titel_text = ue.uebung_name + ("  (übersprungen)" if ue.uebersprungen else "")
        ctk.CTkLabel(kopf, text=titel_text, font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").grid(row=0, column=0, sticky="w")
        if ue.muskelgruppe:
            ctk.CTkLabel(kopf, text=ue.muskelgruppe, font=ui.SCHRIFT_KLEIN,
                         text_color=ui.FARBE_TEXT_GEDAEMPFT).grid(row=0, column=1, padx=8)
        aktions_menu = ctk.CTkFrame(kopf, fg_color="transparent")
        aktions_menu.grid(row=0, column=2, sticky="e")
        ctk.CTkButton(aktions_menu, text="Überspringen" if not ue.uebersprungen else "Reaktivieren",
                      width=110, height=24, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_KARTE_HELL, hover_color=ui.FARBE_KARTE,
                      command=lambda: self._uebung_ueberspringen(ue)).pack(side="left", padx=3)
        ctk.CTkButton(aktions_menu, text="Entfernen", width=80, height=24, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_GEFAHR, hover_color=ui.FARBE_GEFAHR_HOVER,
                      command=lambda: self._uebung_entfernen(ue)).pack(side="left", padx=3)

        letzte = engine.letzte_workout_uebung(ue.uebung_id, vorherige_workouts,
                                               vor_datum=self.workout.datum)
        if letzte and letzte.saetze:
            bester = max((s for s in letzte.saetze if s.erledigt),
                         key=lambda s: s.geschaetztes_1rm(), default=None)
            if bester:
                ctk.CTkLabel(rahmen, text=f"Letztes Mal: {bester.gewicht_kg:g} kg × {bester.wiederholungen}",
                             font=ui.SCHRIFT_KLEIN, text_color=ui.akzent_text(), anchor="w").grid(
                    row=1, column=0, sticky="w", padx=16, pady=(0, 6))

        zeilen = ctk.CTkFrame(rahmen, fg_color="transparent")
        zeilen.grid(row=2, column=0, sticky="ew", padx=16)
        zeilen.grid_columnconfigure(0, weight=1)
        for satz_index, satz in enumerate(ue.saetze):
            self._satz_zeile_bauen(zeilen, ue, satz, satz_index).grid(
                row=satz_index, column=0, sticky="ew", pady=3)

        if not ue.uebersprungen:
            eingabe = self._satz_eingabe_bauen(rahmen, ue, len(ue.saetze) + 1)
            eingabe.grid(row=3, column=0, sticky="ew", padx=16, pady=(6, 14))
        else:
            ctk.CTkFrame(rahmen, fg_color="transparent", height=8).grid(row=3, column=0)
        return rahmen

    def _satz_zeile_bauen(self, master, ue: WorkoutUebung, satz, satz_index: int) -> ctk.CTkFrame:
        zeile = ctk.CTkFrame(master, fg_color=ui.farbe("feld"), corner_radius=8, height=34)
        zeile.grid_columnconfigure(1, weight=1)
        rir_text = f" · RIR {satz.rir:g}" if satz.rir is not None else ""
        text = f"Satz {satz_index + 1}:  {satz.gewicht_kg:g} kg × {satz.wiederholungen}{rir_text}  ✓"
        ctk.CTkLabel(zeile, text=text, font=ui.SCHRIFT_TEXT, text_color=ui.farbe("text"),
                     anchor="w").grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=6)
        ctk.CTkButton(zeile, text="✕", width=26, height=22, font=ui.SCHRIFT_KLEIN,
                      fg_color="transparent", hover_color=ui.FARBE_GEFAHR,
                      command=lambda: self._satz_loeschen(ue, satz)).grid(row=0, column=2, padx=6)
        return zeile

    def _satz_eingabe_bauen(self, master, ue: WorkoutUebung, satz_nummer: int) -> ctk.CTkFrame:
        zeile = ctk.CTkFrame(master, fg_color="transparent")
        zeile.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(zeile, text=f"Satz {satz_nummer}", font=ui.SCHRIFT_KLEIN,
                     text_color=ui.FARBE_TEXT_GEDAEMPFT, width=52).grid(row=0, column=0, padx=(0, 6))
        gewicht_feld = ctk.CTkEntry(zeile, placeholder_text="kg", width=70, height=34)
        gewicht_feld.grid(row=0, column=1, padx=3)
        wdh_feld = ctk.CTkEntry(zeile, placeholder_text="Wdh.", width=60, height=34)
        wdh_feld.grid(row=0, column=2, padx=3)
        rir_feld = ctk.CTkEntry(zeile, placeholder_text="RIR", width=55, height=34)
        rir_feld.grid(row=0, column=3, padx=3, sticky="w")
        ui.primaerer_button(
            zeile, "Satz abschließen",
            lambda: self._satz_abschliessen(ue, gewicht_feld, wdh_feld, rir_feld),
            width=150, height=34,
        ).grid(row=0, column=4, padx=(6, 0))
        # Enter-Taste im Wiederholungsfeld schließt den Satz ab (schnellerer Ablauf).
        wdh_feld.bind("<Return>", lambda e: self._satz_abschliessen(ue, gewicht_feld, wdh_feld, rir_feld))
        return zeile

    # -------------------------------------------------------- Aktionen
    def _satz_abschliessen(self, ue: WorkoutUebung, gewicht_feld, wdh_feld, rir_feld) -> None:
        try:
            gewicht = float(gewicht_feld.get().replace(",", "."))
            wiederholungen = int(wdh_feld.get())
        except ValueError:
            gewicht_feld.configure(border_color=ui.FARBE_GEFAHR)
            wdh_feld.configure(border_color=ui.FARBE_GEFAHR)
            return
        rir_text = rir_feld.get().strip().replace(",", ".")
        rir = float(rir_text) if rir_text else None

        satz = engine.satz_hinzufuegen(ue, gewicht, wiederholungen, rir)
        engine.satz_abschliessen(satz)
        self.store.workout_speichern(self.workout)
        self._neu_zeichnen()
        self._pause_starten(STANDARD_PAUSE_SEKUNDEN)

    def _satz_loeschen(self, ue: WorkoutUebung, satz) -> None:
        ue.saetze.remove(satz)
        self.store.workout_speichern(self.workout)
        self._neu_zeichnen()

    def _uebung_ueberspringen(self, ue: WorkoutUebung) -> None:
        ue.uebersprungen = not ue.uebersprungen
        self.store.workout_speichern(self.workout)
        self._neu_zeichnen()

    def _uebung_entfernen(self, ue: WorkoutUebung) -> None:
        self.workout.uebungen.remove(ue)
        self.store.workout_speichern(self.workout)
        self._neu_zeichnen()

    def _suchfeld_umschalten(self) -> None:
        self._suchfeld_offen = not self._suchfeld_offen
        if self._suchfeld_offen:
            self._suchbereich.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 16))
            self._such_eingabe.delete(0, "end")
            self._suche_aktualisieren()
            self._such_eingabe.focus_set()
        else:
            self._suchbereich.grid_remove()

    def _suche_aktualisieren(self) -> None:
        for kind in self._suchergebnisse.winfo_children():
            kind.destroy()
        treffer = suche_uebungen(self._such_eingabe.get(), eigene=self._eigene_uebungen)[:8]
        if not treffer:
            ui.leerer_hinweis(self._suchergebnisse, "Keine Übung gefunden.").pack(anchor="w")
            return
        for u in treffer:
            zeile = ctk.CTkButton(
                self._suchergebnisse, text=f"{u.name}  ·  {u.muskelgruppe}",
                anchor="w", font=ui.SCHRIFT_TEXT, fg_color=ui.FARBE_KARTE_HELL,
                hover_color=ui.FARBE_KARTE, height=32,
                command=lambda u=u: self._uebung_aus_suche_hinzufuegen(u))
            zeile.pack(fill="x", pady=2)

    def _uebung_aus_suche_hinzufuegen(self, u: Uebung) -> None:
        engine.uebung_zu_workout_hinzufuegen(self.workout, u.id, u.name, u.muskelgruppe)
        self.store.workout_speichern(self.workout)
        self._suchfeld_umschalten()
        self._neu_zeichnen()

    # ---------------------------------------------------------- Timer
    def _timer_tick(self) -> None:
        if not self.workout or not self.workout.startzeit:
            return
        from datetime import datetime
        vergangen = datetime.now() - datetime.fromisoformat(self.workout.startzeit)
        self._timer_label.configure(text=ui.sekunden_als_text(int(vergangen.total_seconds())))
        self._timer_lauf_id = self.after(1000, self._timer_tick)

    def _pause_starten(self, sekunden: int) -> None:
        self._pause_restsekunden = sekunden
        self._pausenzeile.grid()
        self._pause_tick()

    def _pause_tick(self) -> None:
        if self._pause_restsekunden <= 0:
            self._pausenzeile.grid_remove()
            return
        self._pause_label.configure(text=f"Pause: {ui.sekunden_als_text(self._pause_restsekunden)}")
        self._pause_restsekunden -= 1
        self._pause_lauf_id = self.after(1000, self._pause_tick)

    def _pause_ueberspringen(self) -> None:
        self._pause_restsekunden = 0
        if self._pause_lauf_id:
            self.after_cancel(self._pause_lauf_id)
        self._pausenzeile.grid_remove()

    def _timer_stoppen(self) -> None:
        if self._timer_lauf_id:
            self.after_cancel(self._timer_lauf_id)
            self._timer_lauf_id = None
        if self._pause_lauf_id:
            self.after_cancel(self._pause_lauf_id)
            self._pause_lauf_id = None

    # ------------------------------------------------------- Abschluss
    def _training_abbrechen(self) -> None:
        self._bestaetigungs_dialog(
            "Training abbrechen?",
            "Bereits eingetragene Sätze bleiben gespeichert, das Training zählt "
            "aber nicht in deiner Statistik.",
            "Abbrechen", self._training_abbrechen_bestaetigt,
        )

    def _training_abbrechen_bestaetigt(self) -> None:
        self._timer_stoppen()
        engine.workout_abbrechen(self.workout)
        self.store.workout_speichern(self.workout)
        self.workout = None
        self.on_beendet()

    def _training_beenden(self) -> None:
        if self.workout and not any(
            s.erledigt for ue in self.workout.uebungen for s in ue.saetze
        ):
            self._bestaetigungs_dialog(
                "Training ohne Sätze beenden?",
                "Du hast noch keinen einzigen Satz abgeschlossen.",
                "Trotzdem beenden", self._training_beenden_durchfuehren,
            )
        else:
            self._training_beenden_durchfuehren()

    def _training_beenden_durchfuehren(self) -> None:
        self._timer_stoppen()
        workout = self.workout
        engine.workout_abschliessen(workout)
        self.store.workout_speichern(workout)

        rekorde_daten = self.store.rekorde_laden()
        neue_rekorde, neue_bestwerte = engine.pruefe_neue_rekorde(
            workout, rekorde_daten.get("bestwerte", {}))
        voller_verlauf = self.store.rekord_verlauf() + neue_rekorde
        self.store.rekorde_speichern(neue_bestwerte, voller_verlauf)

        alte_achievements = self.store.achievements_laden()
        neue_achievements = engine.pruefe_achievements(
            self.store.alle_workouts(), voller_verlauf, alte_achievements)
        frisch_freigeschaltet = engine.neu_freigeschaltete(alte_achievements, neue_achievements)
        self.store.achievements_speichern(neue_achievements)

        self.workout = None
        self._zusammenfassung_zeigen(workout, neue_rekorde, frisch_freigeschaltet)

    def _zusammenfassung_zeigen(self, workout: Workout, neue_rekorde, frisch_freigeschaltet) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Training abgeschlossen")
        dialog.geometry("420x480")
        dialog.configure(fg_color=self.farbe_sidebar)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="💪 Training abgeschlossen!", font=ui.SCHRIFT_TITEL,
                     text_color=ui.farbe("text")).pack(pady=(24, 10))
        stats = ctk.CTkFrame(dialog, fg_color=ui.FARBE_KARTE, corner_radius=12)
        stats.pack(fill="x", padx=24, pady=10)
        dauer = workout.dauer_minuten() or 0
        for zeile in (
            f"Dauer: {dauer:.0f} min", f"Volumen: {workout.volumen():.0f} kg",
            f"Sätze: {workout.anzahl_saetze()}",
        ):
            ctk.CTkLabel(stats, text=zeile, font=ui.SCHRIFT_TEXT, text_color=ui.farbe("text"),
                         anchor="w").pack(fill="x", padx=14, pady=6)

        bereich = ui.scrollbarer_bereich(dialog, fg_color="transparent")
        bereich.pack(fill="both", expand=True, padx=24, pady=10)
        if neue_rekorde:
            ctk.CTkLabel(bereich, text="🏆 Neue Rekorde", font=ui.SCHRIFT_KARTE_TITEL,
                         text_color=ui.akzent_text(), anchor="w").pack(fill="x", pady=(4, 4))
            for r in neue_rekorde:
                ctk.CTkLabel(bereich, text=f"{r.uebung_name}: {r.kontext}", font=ui.SCHRIFT_TEXT,
                             text_color=ui.farbe("text"), anchor="w", wraplength=340).pack(fill="x", pady=2)
        if frisch_freigeschaltet:
            ctk.CTkLabel(bereich, text="🎖️ Neue Achievements", font=ui.SCHRIFT_KARTE_TITEL,
                         text_color=ui.akzent_text(), anchor="w").pack(fill="x", pady=(12, 4))
            for a in frisch_freigeschaltet:
                ctk.CTkLabel(bereich, text=a.titel, font=ui.SCHRIFT_TEXT,
                             text_color=ui.farbe("text"), anchor="w").pack(fill="x", pady=2)
        if not neue_rekorde and not frisch_freigeschaltet:
            ui.leerer_hinweis(bereich, "Kein neuer Rekord diesmal - weiter dranbleiben!").pack(
                anchor="w", pady=6)

        def schliessen():
            dialog.destroy()
            self.on_beendet()

        ui.primaerer_button(dialog, "Weiter", schliessen).pack(pady=18, padx=24, fill="x")
        dialog.protocol("WM_DELETE_WINDOW", schliessen)

    # ----------------------------------------------------------- Utils
    def _bestaetigungs_dialog(self, titel: str, text: str, aktion_text: str,
                               aktion: Callable[[], None]) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title(titel)
        dialog.geometry("360x200")
        dialog.configure(fg_color=self.farbe_sidebar)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text=titel, font=ui.SCHRIFT_KARTE_TITEL, text_color=ui.farbe("text"),
                     wraplength=320).pack(pady=(20, 8), padx=16)
        ctk.CTkLabel(dialog, text=text, font=ui.SCHRIFT_TEXT, text_color=ui.FARBE_TEXT_GEDAEMPFT,
                     wraplength=320, justify="left").pack(pady=4, padx=16)
        knopfzeile = ctk.CTkFrame(dialog, fg_color="transparent")
        knopfzeile.pack(pady=18, fill="x", padx=16)
        knopfzeile.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(knopfzeile, text="Zurück", fg_color=ui.FARBE_KARTE_HELL,
                      command=dialog.destroy).grid(row=0, column=0, sticky="ew", padx=4)

        def bestaetigt():
            dialog.destroy()
            aktion()

        ctk.CTkButton(knopfzeile, text=aktion_text, fg_color=ui.FARBE_GEFAHR,
                      hover_color=ui.FARBE_GEFAHR_HOVER, command=bestaetigt).grid(row=0, column=1, sticky="ew", padx=4)
