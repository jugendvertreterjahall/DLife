"""
Trainingshistorie (Punkt 14). Liste aller abgeschlossenen/abgebrochenen
Workouts, sortiert nach Datum absteigend, mit vollständiger, nachvoll-
ziehbarer Detailansicht je Training (Übungen, Sätze, Gewichte,
Wiederholungen, Volumen, Dauer, Notizen, in diesem Training erzielte PRs).
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from . import ui_kit as ui
from .models import PersoenlicherRekord, Workout


class HistoryFrame(ctk.CTkFrame):
    def __init__(self, master, farbe_hintergrund: str,
                 workouts_lieferant: Callable[[], list[Workout]],
                 rekord_verlauf_lieferant: Callable[[], list[PersoenlicherRekord]], **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.workouts_lieferant = workouts_lieferant
        self.rekord_verlauf_lieferant = rekord_verlauf_lieferant
        self._ausgewaehltes_workout: Optional[Workout] = None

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
        if self._ausgewaehltes_workout is not None:
            self._detail_zeichnen(self._ausgewaehltes_workout)
        else:
            self._liste_zeichnen()

    def _liste_zeichnen(self) -> None:
        for kind in self._kopf.winfo_children():
            kind.destroy()
        for kind in self._koerper.winfo_children():
            kind.destroy()
        ui.abschnittstitel(self._kopf, "Trainingshistorie").grid(row=0, column=0, sticky="w")

        relevante = sorted(
            (w for w in self.workouts_lieferant() if w.status in ("abgeschlossen", "abgebrochen")),
            key=lambda w: (w.datum, w.startzeit or ""), reverse=True,
        )
        if not relevante:
            ui.leerer_hinweis(
                self._koerper,
                "Noch keine vergangenen Trainings.\nAbgeschlossene Workouts erscheinen hier."
            ).grid(row=0, column=0, sticky="w", pady=20)
            return

        for i, w in enumerate(relevante):
            self._workout_zeile(self._koerper, w).grid(row=i, column=0, sticky="ew", pady=5)

    def _workout_zeile(self, master, w: Workout) -> ctk.CTkFrame:
        zeile = ui.karte(master, corner_radius=10)
        zeile.grid_columnconfigure(0, weight=1)
        info = ctk.CTkFrame(zeile, fg_color="transparent")
        info.grid(row=0, column=0, sticky="w", padx=16, pady=10)
        status_praefix = "" if w.status == "abgeschlossen" else "⚠ abgebrochen · "
        ctk.CTkLabel(info, text=f"{w.name}  ·  {w.datum}", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(anchor="w")
        dauer = w.dauer_minuten()
        unterzeile = status_praefix + (f"{dauer:.0f} min · " if dauer else "") + f"{w.volumen():.0f} kg Volumen"
        gruppen = w.betroffene_muskelgruppen()
        if gruppen:
            unterzeile += "  ·  " + ", ".join(gruppen)
        ctk.CTkLabel(info, text=unterzeile, font=ui.SCHRIFT_KLEIN,
                     text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w", wraplength=560).pack(anchor="w")
        ui.sekundaerer_button(zeile, "Details", lambda: self._workout_oeffnen(w),
                               width=90, height=32).grid(row=0, column=1, padx=14)
        return zeile

    def _workout_oeffnen(self, w: Workout) -> None:
        self._ausgewaehltes_workout = w
        self.aktualisieren()

    def _detail_zeichnen(self, w: Workout) -> None:
        for kind in self._kopf.winfo_children():
            kind.destroy()
        for kind in self._koerper.winfo_children():
            kind.destroy()

        ui.abschnittstitel(self._kopf, w.name).grid(row=0, column=0, sticky="w")
        ui.sekundaerer_button(self._kopf, "Zurück zur Liste", self._zur_liste,
                               width=150).grid(row=0, column=1, sticky="e")

        kopf_karte = ui.karte(self._koerper)
        kopf_karte.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        dauer = w.dauer_minuten()
        kennzahlen = f"{w.datum}"
        if dauer:
            kennzahlen += f"  ·  {dauer:.0f} min"
        kennzahlen += f"  ·  {w.volumen():.0f} kg Volumen  ·  {w.anzahl_saetze()} Sätze"
        if w.plan_name:
            kennzahlen += f"  ·  Plan: {w.plan_name}"
        ctk.CTkLabel(kopf_karte, text=kennzahlen, font=ui.SCHRIFT_TEXT, text_color=ui.farbe("text"),
                     anchor="w", wraplength=560).pack(fill="x", padx=16, pady=12)
        if w.notiz:
            ctk.CTkLabel(kopf_karte, text=w.notiz, font=ui.SCHRIFT_KLEIN,
                         text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w",
                         wraplength=560, justify="left").pack(fill="x", padx=16, pady=(0, 12))

        pr_in_diesem_workout = [r for r in self.rekord_verlauf_lieferant() if r.workout_id == w.id]
        if pr_in_diesem_workout:
            pr_karte = ui.karte(self._koerper, fg_color=ui.farbe("feld"))
            pr_karte.grid(row=1, column=0, sticky="ew", pady=(0, 14))
            ctk.CTkLabel(pr_karte, text="🏆 In diesem Training erzielte Rekorde",
                         font=ui.SCHRIFT_KARTE_TITEL, text_color=ui.akzent_text(),
                         anchor="w").pack(fill="x", padx=16, pady=(10, 4))
            for r in pr_in_diesem_workout:
                ctk.CTkLabel(pr_karte, text=f"{r.uebung_name}: {r.kontext}", font=ui.SCHRIFT_TEXT,
                             text_color=ui.farbe("text"), anchor="w", wraplength=560).pack(
                    fill="x", padx=16, pady=2)
            ctk.CTkLabel(pr_karte, text="", height=8).pack()

        for i, ue in enumerate(w.uebungen):
            self._uebung_detail(self._koerper, ue).grid(
                row=2 + i, column=0, sticky="ew", pady=6)

    def _uebung_detail(self, master, ue) -> ctk.CTkFrame:
        rahmen = ui.karte(master, corner_radius=10)
        titel = ue.uebung_name + ("  (übersprungen)" if ue.uebersprungen else "")
        ctk.CTkLabel(rahmen, text=titel, font=ui.SCHRIFT_KARTE_TITEL, text_color=ui.farbe("text"),
                     anchor="w").pack(fill="x", padx=16, pady=(10, 4))
        erledigte = [s for s in ue.saetze if s.erledigt]
        if not erledigte:
            ui.leerer_hinweis(rahmen, "Keine abgeschlossenen Sätze.").pack(
                anchor="w", padx=16, pady=(0, 10))
        for i, s in enumerate(erledigte, start=1):
            rir_text = f"  ·  RIR {s.rir:g}" if s.rir is not None else ""
            ctk.CTkLabel(rahmen, text=f"Satz {i}:  {s.gewicht_kg:g} kg × {s.wiederholungen}{rir_text}",
                         font=ui.SCHRIFT_TEXT, text_color=ui.FARBE_TEXT_GEDAEMPFT,
                         anchor="w").pack(fill="x", padx=16, pady=1)
        if ue.notiz:
            ctk.CTkLabel(rahmen, text=ue.notiz, font=ui.SCHRIFT_KLEIN,
                         text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w",
                         wraplength=560).pack(fill="x", padx=16, pady=(4, 0))
        ctk.CTkLabel(rahmen, text="", height=8).pack()
        return rahmen

    def _zur_liste(self) -> None:
        self._ausgewaehltes_workout = None
        self.aktualisieren()
