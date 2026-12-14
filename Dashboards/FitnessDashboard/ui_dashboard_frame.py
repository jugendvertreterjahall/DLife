"""
FitnessDashboard - Einstiegspunkt der gesamten Fitness-Sektion (Punkt 3:
Fitness-Dashboard). Vom Konstruktor her bewusst identisch zu
HumanDevelopmentDashboard gehalten (gleiche Parameter, ist selbst ein
CTkFrame, besitzt eine .refresh()-Methode) - siehe INTEGRATION_GUIDE.md
für die genaue Einbindung ins Hauptprogramm.

Baut alle Unteransichten (Tracker, Übungen, Pläne, Fortschritt, Historie,
Ziele) einmalig auf und schaltet zwischen ihnen um wie das Hauptprogramm
zwischen seinen Top-Level-Frames (grid()/grid_forget()) - dieselbe
Grundidee nur eine Ebene tiefer, innerhalb der Fitness-Sektion.
"""

from __future__ import annotations

import customtkinter as ctk
import tkinter as tk

from . import fitness_engine as engine
from . import ui_kit as ui
from .data_store import FitnessDataStore
from .exercise_browser_frame import ExerciseBrowserFrame
from .goals_frame import GoalsFrame
from .history_frame import HistoryFrame
from .models import Trainingsplan, Uebung, Workout, heute_iso, jetzt_iso, neue_id
from .plan_editor_frame import PlanEditorFrame
from .progress_frame import ProgressFrame
from .workout_tracker_frame import WorkoutTrackerFrame

NAV_EINTRAEGE = [
    ("start", "Start"), ("plaene", "Pläne"), ("uebungen", "Übungen"),
    ("fortschritt", "Fortschritt"), ("verlauf", "Verlauf"), ("ziele", "Ziele & Erfolge"),
]


class FitnessDashboard(ctk.CTkFrame):
    def __init__(self, master, data_pfad, farbe_hintergrund: str, farbe_sidebar: str,
                 corner_radius: int = 0, height: int = 800, width: int = 1200, **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=corner_radius,
                          height=height, width=width, **kwargs)
        self.farbe_hintergrund = farbe_hintergrund
        self.farbe_sidebar = farbe_sidebar
        self.store = FitnessDataStore(data_pfad)
        # Farben, mit denen die Ansicht gerade gebaut ist – set_theme ordnet sie beim Wechsel den neuen zu (E41).
        self._theme_palette = {
            "background": farbe_hintergrund,
            "sidebar": farbe_sidebar,
            "panel": ui.farbe("karte"),
            "panel_alt": ui.farbe("feld"),
            "outline": ui.farbe("kontur"),
            "hover": ui.farbe("knopf_hover"),
            "text": ui.farbe("text"),
            "muted_text": ui.farbe("text_gedaempft"),
        }

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._nav_bauen()
        self._start_frame_bauen()
        self._unteransichten_bauen()

        self._aktuelle_ansicht = "start"
        self.zeige("start")

    def set_theme(self, background, sidebar, panel, panel_alt, accent, field, outline,
                  hover, text, muted_text):
        """Färbt alle vorhandenen Fitness-Ansichten beim Schemawechsel um (Aufruf aus ``ui.theme.anwenden``).

        Neu entstehende Karten fragen ihre Farben selbst bei ``ui_kit.farbe`` ab (E41); hier werden nur die bereits
        vorhandenen Widgets umgefärbt. Gelb (Hauptaktionen/Erfolg) und Rot (Löschen) bleiben Signalfarben."""
        old = self._theme_palette
        color_map = {
            old["background"]: background,
            old["sidebar"]: sidebar,
            old["panel"]: panel,
            old["panel_alt"]: panel_alt,
            old["outline"]: outline,
            old["hover"]: hover,
            old["text"]: text,
            old["muted_text"]: muted_text,
            # frühere feste Grünwerte (Altbestand vor E41)
            "#14501f": panel_alt,
            "#0d3814": panel_alt,
            "#1c3d1e": sidebar,
            "#26502c": hover,
            "#3a6b1f": panel,
        }

        def remap(value):
            if isinstance(value, (tuple, list)):
                return tuple(remap(item) for item in value)
            return color_map.get(value, value)

        self.farbe_hintergrund = background
        self.farbe_sidebar = sidebar
        self.configure(fg_color=background)
        self._theme_palette = {
            "background": background,
            "sidebar": sidebar,
            "panel": panel,
            "panel_alt": panel_alt,
            "outline": outline,
            "hover": hover,
            "text": text,
            "muted_text": muted_text,
        }

        def recolor(widget):
            if hasattr(widget, "farbe_hintergrund"):
                widget.farbe_hintergrund = background
            if hasattr(widget, "farbe_sidebar"):
                widget.farbe_sidebar = sidebar

            try:
                if isinstance(widget, (ctk.CTkFrame, ctk.CTkScrollableFrame)):
                    farbe = widget.cget("fg_color")
                    if farbe != "transparent":
                        widget.configure(fg_color=remap(farbe))
                elif isinstance(widget, ctk.CTkButton):
                    farbe = widget.cget("fg_color")
                    if farbe == ui.FARBE_ERFOLG:          # Hauptaktion: bleibt gelb, Schrift dunkel
                        widget.configure(hover_color=ui.FARBE_ERFOLG_HOVER, text_color=ui.TEXT_AUF_AKZENT)
                    elif farbe == ui.FARBE_GEFAHR:
                        widget.configure(text_color=ui.farbe("text"))
                    else:
                        widget.configure(
                            fg_color=remap(farbe),
                            hover_color=remap(widget.cget("hover_color")),
                            text_color=remap(widget.cget("text_color")),
                        )
                elif isinstance(widget, (ctk.CTkEntry, ctk.CTkComboBox, ctk.CTkTextbox)):
                    widget.configure(fg_color=field, text_color=text, border_color=outline)
                    if isinstance(widget, ctk.CTkComboBox):
                        widget.configure(button_color=panel_alt, button_hover_color=hover, dropdown_fg_color=panel,
                                         dropdown_hover_color=hover, dropdown_text_color=text)
                elif isinstance(widget, ctk.CTkOptionMenu):
                    widget.configure(
                        fg_color=panel_alt,
                        button_color=panel_alt,
                        button_hover_color=hover,
                        text_color=text,
                        dropdown_fg_color=panel,          # E41: auch die aufgeklappte Liste
                        dropdown_hover_color=hover,
                        dropdown_text_color=text,
                    )
                elif isinstance(widget, ctk.CTkLabel):
                    widget.configure(text_color=remap(widget.cget("text_color")))
                elif isinstance(widget, ctk.CTkProgressBar):
                    farbe = widget.cget("progress_color")
                    widget.configure(
                        fg_color=remap(widget.cget("fg_color")),
                        progress_color=farbe if farbe == ui.FARBE_ERFOLG else remap(farbe),
                    )
                elif isinstance(widget, ctk.CTkSlider):
                    widget.configure(
                        progress_color=remap(widget.cget("progress_color")),
                        button_color=panel_alt,
                        button_hover_color=hover,
                    )
                elif isinstance(widget, tk.Canvas):
                    widget.configure(bg=remap(widget.cget("bg")))
            except Exception:
                pass

            for child in widget.winfo_children():
                recolor(child)

        recolor(self)
        if self._aktuelle_ansicht != "tracker":
            self._nav_hervorheben(self._aktuelle_ansicht)
            # Diagramme (Zeichenflächen) und Karten der sichtbaren Ansicht neu aufbauen – sobald die neue Farbwelt gilt.
            try:
                if self.winfo_ismapped():
                    self.after_idle(lambda: self.winfo_exists() and self.zeige(self._aktuelle_ansicht))
            except Exception:
                pass

    # ------------------------------------------------------------- Navigation
    def _nav_bauen(self) -> None:
        titel = ctk.CTkLabel(self, text="Fitness", font=("Candara", 30, "bold"), text_color=ui.farbe("text"))
        titel.grid(row=0, column=0, sticky="w", padx=24, pady=(18, 4))

        self._nav = ctk.CTkFrame(self, fg_color="transparent")
        self._nav.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 8))
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        for schluessel, label in NAV_EINTRAEGE:
            btn = ctk.CTkButton(
                self._nav, text=label, height=34, corner_radius=8, font=ui.SCHRIFT_TEXT,
                fg_color="transparent", hover_color=ui.farbe("feld"), text_color=ui.farbe("text"),
                command=lambda s=schluessel: self.zeige(s))
            btn.pack(side="left", padx=4)
            self._nav_buttons[schluessel] = btn

    def _nav_hervorheben(self, aktiv: str) -> None:
        for schluessel, btn in self._nav_buttons.items():
            if schluessel == aktiv:
                btn.configure(fg_color=self.farbe_sidebar, hover_color=self.farbe_sidebar,
                              text_color=ui.farbe("text_sidebar"))
            else:
                btn.configure(fg_color="transparent", hover_color=ui.farbe("feld"), text_color=ui.farbe("text"))

    def zeige(self, ansicht: str) -> None:
        aktuelle = getattr(self, "_frames", {}).get(self._aktuelle_ansicht)
        if aktuelle is not None:
            aktuelle.grid_forget()
        if ansicht == "start":
            self._nav.grid()
            self._start_frame.grid(row=2, column=0, sticky="nsew", padx=0, pady=0)
            self._start_zeichnen()
        else:
            frame = self._frames[ansicht]
            zeigt_tracker = ansicht == "tracker"
            if zeigt_tracker:
                self._nav.grid_remove()
            else:
                self._nav.grid()
            if hasattr(frame, "aktualisieren"):
                frame.aktualisieren()
            frame.grid(row=1 if zeigt_tracker else 2, column=0, rowspan=2 if zeigt_tracker else 1,
                       sticky="nsew", padx=0, pady=0)
        self._aktuelle_ansicht = ansicht
        self._nav_hervorheben(ansicht if ansicht != "tracker" else "start")
        ui.lesbarkeit_sichern(self)            # E41: vor dem ersten Zeichnen – jede Schrift lesbar auf ihrem Grund

    # --------------------------------------------------------- Unteransichten
    def _unteransichten_bauen(self) -> None:
        self._frames = {}
        self._frames["tracker"] = WorkoutTrackerFrame(
            self, store=self.store, farbe_hintergrund=self.farbe_hintergrund,
            farbe_sidebar=self.farbe_sidebar, on_beendet=self._tracker_beendet)
        self._frames["uebungen"] = ExerciseBrowserFrame(
            self, farbe_hintergrund=self.farbe_hintergrund,
            eigene_uebungen_lieferant=self.store.alle_eigenen_uebungen,
            on_eigene_uebung_speichern=self.store.eigene_uebung_speichern)
        self._frames["plaene"] = PlanEditorFrame(
            self, store=self.store, farbe_hintergrund=self.farbe_hintergrund,
            eigene_uebungen_lieferant=self.store.alle_eigenen_uebungen,
            on_eigene_uebung_speichern=self.store.eigene_uebung_speichern,
            on_training_aus_plan_starten=self._training_aus_plan_starten)
        self._frames["fortschritt"] = ProgressFrame(
            self, farbe_hintergrund=self.farbe_hintergrund,
            workouts_lieferant=self.store.alle_workouts,
            rekord_verlauf_lieferant=self.store.rekord_verlauf)
        self._frames["verlauf"] = HistoryFrame(
            self, farbe_hintergrund=self.farbe_hintergrund,
            workouts_lieferant=self.store.alle_workouts,
            rekord_verlauf_lieferant=self.store.rekord_verlauf)
        self._frames["ziele"] = GoalsFrame(
            self, store=self.store, farbe_hintergrund=self.farbe_hintergrund,
            eigene_uebungen_lieferant=self.store.alle_eigenen_uebungen)

    # -------------------------------------------------------------- Start-Tab
    def _start_frame_bauen(self) -> None:
        self._start_frame = ui.scrollbarer_bereich(self)
        self._start_frame.grid_columnconfigure(0, weight=1)

    def _start_zeichnen(self) -> None:
        for kind in self._start_frame.winfo_children():
            kind.destroy()

        workouts = self.store.alle_workouts()
        laufende = [w for w in workouts if w.status == "laufend"]
        heute = heute_iso()
        geplante_heute = [w for w in workouts if w.status == "geplant" and w.datum == heute]
        heute_abgeschlossen = [w for w in workouts if w.status == "abgeschlossen" and w.datum == heute]

        self._heute_bereich(self._start_frame, laufende, geplante_heute, heute_abgeschlossen).grid(
            row=0, column=0, sticky="ew", padx=24, pady=(4, 18))
        self._fortschritt_bereich(self._start_frame, workouts).grid(
            row=1, column=0, sticky="ew", padx=24, pady=(0, 18))
        self._schnellaktionen_bereich(self._start_frame).grid(
            row=2, column=0, sticky="ew", padx=24, pady=(0, 24))

    def _heute_bereich(self, master, laufende, geplante_heute, heute_abgeschlossen) -> ctk.CTkFrame:
        bereich = ui.karte(master)
        ctk.CTkLabel(bereich, text="Heute", font=ui.SCHRIFT_ABSCHNITT, text_color=ui.farbe("text"),
                     anchor="w").pack(fill="x", padx=20, pady=(16, 8))

        if laufende:
            w = laufende[0]
            ctk.CTkLabel(bereich, text=f"⏱ '{w.name}' läuft bereits", font=ui.SCHRIFT_TEXT,
                         text_color=ui.akzent_text(), anchor="w").pack(fill="x", padx=20)
            ui.primaerer_button(bereich, "Training fortsetzen",
                                 lambda: self._training_fortsetzen(w)).pack(
                fill="x", padx=20, pady=(8, 18))
        elif geplante_heute:
            w = geplante_heute[0]
            uebungen_text = ", ".join(u.uebung_name for u in w.uebungen) or "noch keine Übungen festgelegt"
            ctk.CTkLabel(bereich, text=f"Geplant: {w.name}", font=ui.SCHRIFT_TEXT,
                         text_color=ui.farbe("text"), anchor="w").pack(fill="x", padx=20)
            ctk.CTkLabel(bereich, text=uebungen_text, font=ui.SCHRIFT_KLEIN,
                         text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w", wraplength=500).pack(
                fill="x", padx=20, pady=(2, 8))
            ui.primaerer_button(bereich, "Training starten", lambda: self._geplantes_training_starten(w)).pack(
                fill="x", padx=20, pady=(0, 18))
        else:
            hinweis = "Kein Training für heute geplant."
            if heute_abgeschlossen:
                hinweis += f" (heute bereits {len(heute_abgeschlossen)}× trainiert 💪)"
            ui.leerer_hinweis(bereich, hinweis).pack(fill="x", padx=20)
            ui.primaerer_button(bereich, "Freies Training starten", self._freies_training_starten).pack(
                fill="x", padx=20, pady=(8, 18))
        return bereich

    def _fortschritt_bereich(self, master, workouts: list[Workout]) -> ctk.CTkFrame:
        bereich = ctk.CTkFrame(master, fg_color="transparent")
        bereich.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="stat")
        ctk.CTkLabel(bereich, text="Fortschritt", font=ui.SCHRIFT_ABSCHNITT, text_color=ui.farbe("text"),
                     anchor="w").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        stats = engine.statistik_zeitraum(workouts, tage=30)
        serie = engine.aktuelle_trainingsserie(workouts)
        ui.StatKarte(bereich, "Trainings (30 Tage)", str(stats["trainingsanzahl"])).grid(
            row=1, column=0, sticky="ew", padx=4)
        ui.StatKarte(bereich, "Volumen (30 Tage)", f"{stats['gesamtvolumen_kg']:.0f} kg").grid(
            row=1, column=1, sticky="ew", padx=4)
        ui.StatKarte(bereich, "Aktuelle Serie", f"{serie} Tag{'e' if serie != 1 else ''}").grid(
            row=1, column=2, sticky="ew", padx=4)
        verlauf = self.store.rekord_verlauf()
        letzter_pr = max(verlauf, key=lambda r: r.datum, default=None)
        ui.StatKarte(bereich, "Letzter Rekord",
                     letzter_pr.uebung_name if letzter_pr else "–",
                     letzter_pr.kontext if letzter_pr else "noch keiner").grid(
            row=1, column=3, sticky="ew", padx=4)
        return bereich

    def _schnellaktionen_bereich(self, master) -> ctk.CTkFrame:
        bereich = ctk.CTkFrame(master, fg_color="transparent")
        bereich.grid_columnconfigure((0, 1, 2), weight=1, uniform="aktion")
        ctk.CTkLabel(bereich, text="Schnellaktionen", font=ui.SCHRIFT_ABSCHNITT, text_color=ui.farbe("text"),
                     anchor="w").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        aktionen = [
            ("Training starten", self._freies_training_starten),
            ("Training planen", self._training_planen_dialog),
            ("Trainingsplan erstellen", lambda: self.zeige("plaene")),
            ("Übungen durchsuchen", lambda: self.zeige("uebungen")),
            ("Statistik öffnen", lambda: self.zeige("fortschritt")),
            ("Verlauf ansehen", lambda: self.zeige("verlauf")),
        ]
        for i, (text, befehl) in enumerate(aktionen):
            ui.sekundaerer_button(bereich, text, befehl, height=44).grid(
                row=1 + i // 3, column=i % 3, sticky="ew", padx=4, pady=4)
        return bereich

    # ------------------------------------------------------- Trainingsstart
    def _freies_training_starten(self) -> None:
        name = f"Training – {heute_iso()}"
        self.zeige("tracker")
        self._frames["tracker"].training_starten(name, eigene_uebungen=self.store.alle_eigenen_uebungen())

    def _training_aus_plan_starten(self, plan: Trainingsplan) -> None:
        self.zeige("tracker")
        self._frames["tracker"].training_starten(
            plan.name, plan=plan, eigene_uebungen=self.store.alle_eigenen_uebungen())

    def _geplantes_training_starten(self, workout: Workout) -> None:
        self.zeige("tracker")
        self._frames["tracker"].laufendes_training_fortsetzen(
            engine.workout_starten(workout), eigene_uebungen=self.store.alle_eigenen_uebungen())
        self.store.workout_speichern(workout)

    def _training_fortsetzen(self, workout: Workout) -> None:
        self.zeige("tracker")
        self._frames["tracker"].laufendes_training_fortsetzen(
            workout, eigene_uebungen=self.store.alle_eigenen_uebungen())

    def _tracker_beendet(self) -> None:
        self.zeige("start")

    def _training_planen_dialog(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Training planen")
        dialog.geometry("380x360")
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Name", font=ui.SCHRIFT_TEXT, anchor="w").pack(
            fill="x", padx=16, pady=(16, 0))
        name_feld = ctk.CTkEntry(dialog, height=36, placeholder_text="z.B. Push Day")
        name_feld.pack(fill="x", padx=16, pady=(2, 10))

        ctk.CTkLabel(dialog, text="Datum (JJJJ-MM-TT)", font=ui.SCHRIFT_TEXT, anchor="w").pack(
            fill="x", padx=16)
        datum_feld = ctk.CTkEntry(dialog, height=36)
        datum_feld.insert(0, heute_iso())
        datum_feld.pack(fill="x", padx=16, pady=(2, 10))

        plaene = self.store.alle_plaene()
        ctk.CTkLabel(dialog, text="Auf Trainingsplan basieren (optional)", font=ui.SCHRIFT_TEXT,
                     anchor="w").pack(fill="x", padx=16)
        plan_menu = ctk.CTkOptionMenu(dialog, values=["Kein Plan"] + [p.name for p in plaene])
        plan_menu.pack(fill="x", padx=16, pady=(2, 10))

        fehler_label = ui.leerer_hinweis(dialog, "")
        fehler_label.pack(fill="x", padx=16)

        def speichern():
            import datetime as _dt
            try:
                _dt.date.fromisoformat(datum_feld.get().strip())
            except ValueError:
                fehler_label.configure(text="Ungültiges Datum.", text_color=ui.FARBE_GEFAHR)
                return
            gewaehlter_plan = next((p for p in plaene if p.name == plan_menu.get()), None)
            name = name_feld.get().strip() or (gewaehlter_plan.name if gewaehlter_plan else "Training")
            workout = engine.neues_workout(
                name, datum=datum_feld.get().strip(),
                plan_id=gewaehlter_plan.id if gewaehlter_plan else None,
                plan_name=gewaehlter_plan.name if gewaehlter_plan else None)
            if gewaehlter_plan:
                for pu in gewaehlter_plan.uebungen:
                    engine.uebung_zu_workout_hinzufuegen(workout, pu.uebung_id, pu.uebung_name)
            self.store.workout_speichern(workout)
            dialog.destroy()
            self._start_zeichnen()

        ui.primaerer_button(dialog, "Training speichern", speichern).pack(
            fill="x", padx=16, pady=(10, 16))

    # ------------------------------------------------------------- Refresh
    def refresh(self) -> None:
        """Wird von außen aufgerufen, wenn die Fitness-Sektion (wieder)
        geöffnet wird - lädt aktuelle Daten. Ein laufendes Training bleibt
        dabei bestehen (kein Zurücksetzen auf die Startseite mitten im
        Training)."""
        if self._aktuelle_ansicht == "tracker" and self._frames["tracker"].workout is not None:
            return
        self.zeige("start")
