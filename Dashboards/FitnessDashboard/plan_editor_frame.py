"""
Trainingsplan-Editor (Punkt 7). Verwaltet zwei Ansichten in einem Frame:
eine Liste aller gespeicherten Pläne und den eigentlichen Editor für einen
einzelnen Plan (Übungen hinzufügen/entfernen/in der Reihenfolge
verschieben, je Übung Sätze/Wiederholungsbereich/Zielgewicht/RIR/
Pausenzeit festlegen).
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from . import ui_kit as ui
from .data_store import FitnessDataStore
from .exercise_browser_frame import ExerciseBrowserFrame
from .models import Trainingsplan, TrainingsplanUebung, Uebung, jetzt_iso, neue_id


class PlanEditorFrame(ctk.CTkFrame):
    def __init__(self, master, store: FitnessDataStore, farbe_hintergrund: str,
                 eigene_uebungen_lieferant: Callable[[], list[Uebung]],
                 on_eigene_uebung_speichern: Callable[[Uebung], None],
                 on_training_aus_plan_starten: Callable[[Trainingsplan], None], **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.store = store
        self.eigene_uebungen_lieferant = eigene_uebungen_lieferant
        self.on_eigene_uebung_speichern = on_eigene_uebung_speichern
        self.on_training_aus_plan_starten = on_training_aus_plan_starten

        self._modus = "liste"
        self._plan: Optional[Trainingsplan] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._kopf = ctk.CTkFrame(self, fg_color="transparent")
        self._kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 6))
        self._kopf.grid_columnconfigure(0, weight=1)
        self._koerper = ui.scrollbarer_bereich(self)
        self._koerper.grid(row=1, column=0, sticky="nsew", padx=20, pady=(6, 16))
        self._koerper.grid_columnconfigure(0, weight=1)
        self.aktualisieren()

    def aktualisieren(self) -> None:
        if self._modus == "liste":
            self._liste_zeichnen()
        else:
            self._editor_zeichnen()

    # -------------------------------------------------------------- Liste
    def _liste_zeichnen(self) -> None:
        for kind in self._kopf.winfo_children():
            kind.destroy()
        for kind in self._koerper.winfo_children():
            kind.destroy()

        ui.abschnittstitel(self._kopf, "Trainingspläne").grid(row=0, column=0, sticky="w")
        ui.primaerer_button(self._kopf, "+ Neuer Plan", self._neuen_plan_beginnen,
                             width=150).grid(row=0, column=1, sticky="e")

        plaene = self.store.alle_plaene()
        if not plaene:
            ui.leerer_hinweis(
                self._koerper,
                "Noch keine Trainingspläne angelegt.\nErstelle deinen ersten Plan, "
                "z.B. 'Push / Pull / Legs'."
            ).grid(row=0, column=0, sticky="w", pady=20)
            return

        for i, plan in enumerate(plaene):
            self._plan_zeile(self._koerper, plan).grid(row=i, column=0, sticky="ew", pady=6)

    def _plan_zeile(self, master, plan: Trainingsplan) -> ctk.CTkFrame:
        zeile = ui.karte(master)
        zeile.grid_columnconfigure(0, weight=1)
        info = ctk.CTkFrame(zeile, fg_color="transparent")
        info.grid(row=0, column=0, sticky="w", padx=16, pady=12)
        ctk.CTkLabel(info, text=plan.name, font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(anchor="w")
        anzahl = len(plan.uebungen)
        ctk.CTkLabel(info, text=f"{anzahl} Übung{'en' if anzahl != 1 else ''}"
                                 + (f" · {plan.beschreibung}" if plan.beschreibung else ""),
                     font=ui.SCHRIFT_KLEIN, text_color=ui.FARBE_TEXT_GEDAEMPFT,
                     anchor="w", wraplength=320).pack(anchor="w")

        knoepfe = ctk.CTkFrame(zeile, fg_color="transparent")
        knoepfe.grid(row=0, column=1, padx=14)
        ui.primaerer_button(knoepfe, "Starten", lambda: self.on_training_aus_plan_starten(plan),
                             width=90, height=32).pack(side="left", padx=3)
        ui.sekundaerer_button(knoepfe, "Bearbeiten", lambda: self._plan_bearbeiten(plan),
                               width=90, height=32).pack(side="left", padx=3)
        ctk.CTkButton(knoepfe, text="Löschen", width=80, height=32, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_GEFAHR, hover_color=ui.FARBE_GEFAHR_HOVER,
                      command=lambda: self._plan_loeschen(plan)).pack(side="left", padx=3)
        return zeile

    def _plan_loeschen(self, plan: Trainingsplan) -> None:
        self.store.plan_loeschen(plan.id)
        self._liste_zeichnen()

    # -------------------------------------------------------------- Editor
    def _neuen_plan_beginnen(self) -> None:
        self._plan = Trainingsplan(id=neue_id(), name="Neuer Plan", erstellt_am=jetzt_iso())
        self._modus = "editor"
        self.aktualisieren()

    def _plan_bearbeiten(self, plan: Trainingsplan) -> None:
        self._plan = plan
        self._modus = "editor"
        self.aktualisieren()

    def _editor_zeichnen(self) -> None:
        for kind in self._kopf.winfo_children():
            kind.destroy()
        for kind in self._koerper.winfo_children():
            kind.destroy()
        plan = self._plan
        assert plan is not None

        ui.abschnittstitel(self._kopf, "Plan bearbeiten").grid(row=0, column=0, sticky="w")
        ui.sekundaerer_button(self._kopf, "Zurück zur Liste", self._editor_verlassen,
                               width=150).grid(row=0, column=1, sticky="e")

        felder = ctk.CTkFrame(self._koerper, fg_color="transparent")
        felder.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        felder.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(felder, text="Name", font=ui.SCHRIFT_TEXT, anchor="w").grid(
            row=0, column=0, sticky="w")
        self._name_feld = ctk.CTkEntry(felder, height=36)
        self._name_feld.insert(0, plan.name)
        self._name_feld.grid(row=1, column=0, sticky="ew", pady=(2, 8))
        ctk.CTkLabel(felder, text="Beschreibung (optional)", font=ui.SCHRIFT_TEXT,
                     anchor="w").grid(row=2, column=0, sticky="w")
        self._beschreibung_feld = ctk.CTkEntry(felder, height=36)
        self._beschreibung_feld.insert(0, plan.beschreibung)
        self._beschreibung_feld.grid(row=3, column=0, sticky="ew", pady=(2, 0))

        uebungen_titel = ctk.CTkFrame(self._koerper, fg_color="transparent")
        uebungen_titel.grid(row=1, column=0, sticky="ew", pady=(10, 6))
        uebungen_titel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(uebungen_titel, text="Übungen", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").grid(row=0, column=0, sticky="w")
        ui.sekundaerer_button(uebungen_titel, "+ Übung hinzufügen", self._uebung_picker_oeffnen,
                               width=170).grid(row=0, column=1, sticky="e")

        if not plan.uebungen:
            ui.leerer_hinweis(self._koerper, "Noch keine Übungen in diesem Plan.").grid(
                row=2, column=0, sticky="w", pady=10)
        for i, pu in enumerate(plan.uebungen):
            self._plan_uebung_zeile(self._koerper, pu, i).grid(row=2 + i, column=0, sticky="ew", pady=5)

        knopfzeile = ctk.CTkFrame(self._koerper, fg_color="transparent")
        knopfzeile.grid(row=2 + len(plan.uebungen), column=0, sticky="ew", pady=(16, 0))
        ui.primaerer_button(knopfzeile, "Plan speichern", self._plan_speichern).pack(
            fill="x")

    def _plan_uebung_zeile(self, master, pu: TrainingsplanUebung, index: int) -> ctk.CTkFrame:
        zeile = ui.karte(master, corner_radius=10)
        zeile.grid_columnconfigure(1, weight=1)

        pfeile = ctk.CTkFrame(zeile, fg_color="transparent")
        pfeile.grid(row=0, column=0, rowspan=2, padx=(10, 4), pady=10)
        ctk.CTkButton(pfeile, text="↑", width=28, height=24, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_KARTE_HELL,
                      command=lambda: self._uebung_verschieben(index, -1)).pack(pady=1)
        ctk.CTkButton(pfeile, text="↓", width=28, height=24, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_KARTE_HELL,
                      command=lambda: self._uebung_verschieben(index, 1)).pack(pady=1)

        ctk.CTkLabel(zeile, text=pu.uebung_name, font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").grid(row=0, column=1, sticky="w", padx=6, pady=(10, 2))

        werte = ctk.CTkFrame(zeile, fg_color="transparent")
        werte.grid(row=1, column=1, sticky="w", padx=6, pady=(0, 10))

        saetze_feld = self._zahl_feld(werte, "Sätze", pu.ziel_saetze, 0)
        min_feld = self._zahl_feld(werte, "Wdh. min", pu.ziel_wiederholungen_min, 1)
        max_feld = self._zahl_feld(werte, "Wdh. max", pu.ziel_wiederholungen_max, 2)
        gewicht_feld = self._zahl_feld(werte, "Zielgewicht", pu.ziel_gewicht_kg, 3)
        pause_feld = self._zahl_feld(werte, "Pause (s)", pu.pausenzeit_sekunden, 4)

        def uebernehmen(_e=None):
            pu.ziel_saetze = self._int_oder(saetze_feld.get(), pu.ziel_saetze)
            pu.ziel_wiederholungen_min = self._int_oder(min_feld.get(), pu.ziel_wiederholungen_min)
            pu.ziel_wiederholungen_max = self._int_oder(max_feld.get(), pu.ziel_wiederholungen_max)
            pu.ziel_gewicht_kg = self._float_oder(gewicht_feld.get(), pu.ziel_gewicht_kg)
            pu.pausenzeit_sekunden = self._int_oder(pause_feld.get(), pu.pausenzeit_sekunden)

        for feld in (saetze_feld, min_feld, max_feld, gewicht_feld, pause_feld):
            feld.bind("<FocusOut>", uebernehmen)

        ctk.CTkButton(zeile, text="Entfernen", width=90, height=28, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_GEFAHR, hover_color=ui.FARBE_GEFAHR_HOVER,
                      command=lambda: self._uebung_aus_plan_entfernen(index)).grid(
            row=0, column=2, rowspan=2, padx=12)
        return zeile

    def _zahl_feld(self, master, label: str, wert, spalte: int) -> ctk.CTkEntry:
        rahmen = ctk.CTkFrame(master, fg_color="transparent")
        rahmen.grid(row=0, column=spalte, padx=6)
        ctk.CTkLabel(rahmen, text=label, font=ui.SCHRIFT_KLEIN,
                     text_color=ui.FARBE_TEXT_GEDAEMPFT).pack()
        feld = ctk.CTkEntry(rahmen, width=70, height=28)
        if wert is not None:
            feld.insert(0, f"{wert:g}" if isinstance(wert, float) else str(wert))
        feld.pack()
        return feld

    @staticmethod
    def _int_oder(text: str, standard):
        try:
            return int(text)
        except ValueError:
            return standard

    @staticmethod
    def _float_oder(text: str, standard):
        text = (text or "").strip().replace(",", ".")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return standard

    def _uebung_verschieben(self, index: int, richtung: int) -> None:
        uebungen = self._plan.uebungen
        ziel = index + richtung
        if 0 <= ziel < len(uebungen):
            uebungen[index], uebungen[ziel] = uebungen[ziel], uebungen[index]
        self._editor_zeichnen()

    def _uebung_aus_plan_entfernen(self, index: int) -> None:
        del self._plan.uebungen[index]
        self._editor_zeichnen()

    def _uebung_picker_oeffnen(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Übung zum Plan hinzufügen")
        dialog.geometry("480x620")
        dialog.grab_set()

        def hinzugefuegt(u: Uebung):
            self._plan.uebungen.append(TrainingsplanUebung(
                id=neue_id(), uebung_id=u.id, uebung_name=u.name))
            dialog.destroy()
            self._editor_zeichnen()

        browser = ExerciseBrowserFrame(
            dialog, farbe_hintergrund=self.cget("fg_color"),
            eigene_uebungen_lieferant=self.eigene_uebungen_lieferant,
            on_eigene_uebung_speichern=self.on_eigene_uebung_speichern,
            on_auswahl=hinzugefuegt)
        browser.pack(fill="both", expand=True)

    def _plan_speichern(self) -> None:
        self._plan.name = self._name_feld.get().strip() or "Trainingsplan"
        self._plan.beschreibung = self._beschreibung_feld.get().strip()
        self.store.plan_speichern(self._plan)
        self._editor_verlassen()

    def _editor_verlassen(self) -> None:
        self._plan = None
        self._modus = "liste"
        self.aktualisieren()
