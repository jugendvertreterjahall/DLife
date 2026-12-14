"""
Fortschritts- und Statistikansicht (Punkt 8: Fortschritt, Punkt 9:
Muskelgruppen-Analyse). Zeitraum wählbar (7/30 Tage, 3/6 Monate, 1 Jahr,
Gesamt - Punkt 8), zeigt Kennzahlen, Volumen- und 1RM-Verlauf als Diagramm
sowie eine Muskelgruppen-Übersicht (Volumen/Frequenz/letzte Belastung).

Die Muskelgruppen-Analyse ist bewusst ein datengetreues Balkendiagramm
statt einer anatomischen Körperdarstellung: Letzteres bräuchte eigene
Grafik-Assets, die hier nicht vorlagen - fachlich sagt das Balkendiagramm
dieselbe Information (welche Muskelgruppe wie viel Volumen/Frequenz hatte)
korrekt aus.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk

from . import charts
from . import fitness_engine as engine
from . import ui_kit as ui
from .exercise_database import uebung_nach_id
from .models import MUSKELGRUPPEN, Workout


class ProgressFrame(ctk.CTkFrame):
    def __init__(self, master, farbe_hintergrund: str,
                 workouts_lieferant: Callable[[], list[Workout]],
                 rekord_verlauf_lieferant, **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.workouts_lieferant = workouts_lieferant
        self.rekord_verlauf_lieferant = rekord_verlauf_lieferant
        self._zeitraum_label = "3 Monate"
        self._gewaehlte_uebung_id: str | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._kopf_bauen()
        self._koerper = ui.scrollbarer_bereich(self)
        self._koerper.grid(row=1, column=0, sticky="nsew", padx=20, pady=(6, 16))
        self._koerper.grid_columnconfigure((0, 1), weight=1, uniform="spalte")
        self.aktualisieren()

    def _kopf_bauen(self) -> None:
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 6))
        kopf.grid_columnconfigure(0, weight=1)
        ui.abschnittstitel(kopf, "Fortschritt").grid(row=0, column=0, sticky="w")
        self._zeitraum_menu = ctk.CTkOptionMenu(
            kopf, values=list(engine.ZEITRAEUME.keys()), width=140,
            command=self._zeitraum_geaendert)
        self._zeitraum_menu.set(self._zeitraum_label)
        self._zeitraum_menu.grid(row=0, column=1, sticky="e")

    def _zeitraum_geaendert(self, wert: str) -> None:
        self._zeitraum_label = wert
        self.aktualisieren()

    def aktualisieren(self) -> None:
        for kind in self._koerper.winfo_children():
            kind.destroy()
        workouts = self.workouts_lieferant()
        tage = engine.ZEITRAEUME[self._zeitraum_label]

        if not any(w.status == "abgeschlossen" for w in workouts):
            ui.leerer_hinweis(
                self._koerper,
                "Noch keine abgeschlossenen Trainings - hier erscheinen Statistiken und "
                "Diagramme, sobald du dein erstes Training abgeschlossen hast."
            ).grid(row=0, column=0, columnspan=2, sticky="w", pady=20)
            return

        stats = engine.statistik_zeitraum(workouts, tage)
        self._stat_karten(self._koerper, stats).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 16))
        self._volumen_chart(self._koerper, workouts, tage).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 16))
        self._einrm_bereich(self._koerper, workouts, tage).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 16))
        self._muskelgruppen_bereich(self._koerper, workouts).grid(row=3, column=0, sticky="new", padx=(0, 8))
        self._rekorde_bereich(self._koerper).grid(row=3, column=1, sticky="new", padx=(8, 0))

    def _stat_karten(self, master, stats: dict) -> ctk.CTkFrame:
        reihe = ctk.CTkFrame(master, fg_color="transparent")
        reihe.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="stat")
        ui.StatKarte(reihe, "Trainings", str(stats["trainingsanzahl"])).grid(
            row=0, column=0, sticky="ew", padx=4)
        ui.StatKarte(reihe, "Trainingszeit", f"{stats['trainingszeit_minuten']:.0f} min").grid(
            row=0, column=1, sticky="ew", padx=4)
        ui.StatKarte(reihe, "Volumen", f"{stats['gesamtvolumen_kg']:.0f} kg").grid(
            row=0, column=2, sticky="ew", padx=4)
        ui.StatKarte(reihe, "Sätze", str(stats["saetze_gesamt"])).grid(
            row=0, column=3, sticky="ew", padx=4)
        return reihe

    def _volumen_chart(self, master, workouts: list[Workout], tage) -> ctk.CTkFrame:
        rahmen = ui.karte(master)
        ctk.CTkLabel(rahmen, text="Volumen über Zeit", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(fill="x", padx=16, pady=(12, 4))
        canvas = tk.Canvas(rahmen, height=180, bg=ui.FARBE_KARTE, highlightthickness=0)
        canvas.pack(fill="x", padx=16, pady=(0, 14))
        punkte = engine.volumen_zeitreihe(workouts, tage)
        rahmen.after(10, lambda: charts.linienchart_zeichnen(canvas, punkte, einheit="kg", **ui.diagramm_farben()))
        return rahmen

    def _einrm_bereich(self, master, workouts: list[Workout], tage) -> ctk.CTkFrame:
        rahmen = ui.karte(master)
        kopf = ctk.CTkFrame(rahmen, fg_color="transparent")
        kopf.pack(fill="x", padx=16, pady=(12, 4))
        ctk.CTkLabel(kopf, text="Geschätztes 1RM über Zeit", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(side="left")

        trainierte_ids = sorted({
            u.uebung_id for w in workouts if w.status == "abgeschlossen"
            for u in w.uebungen if not u.uebersprungen and any(s.erledigt for s in u.saetze)
        })
        if not trainierte_ids:
            ui.leerer_hinweis(rahmen, "Noch keine Übung mit abgeschlossenen Sätzen.").pack(
                anchor="w", padx=16, pady=(0, 14))
            return rahmen

        namen = {uid: (uebung_nach_id(uid).name if uebung_nach_id(uid) else uid) for uid in trainierte_ids}
        if self._gewaehlte_uebung_id not in trainierte_ids:
            self._gewaehlte_uebung_id = trainierte_ids[0]

        auswahl = ctk.CTkOptionMenu(kopf, values=[namen[uid] for uid in trainierte_ids],
                                     width=200, command=lambda name: self._uebung_fuer_1rm_gewaehlt(name, namen))
        auswahl.set(namen[self._gewaehlte_uebung_id])
        auswahl.pack(side="right")

        canvas = tk.Canvas(rahmen, height=180, bg=ui.FARBE_KARTE, highlightthickness=0)
        canvas.pack(fill="x", padx=16, pady=(6, 14))
        punkte = engine.einrm_zeitreihe(self._gewaehlte_uebung_id, workouts, tage)
        rahmen.after(10, lambda: charts.linienchart_zeichnen(canvas, punkte, einheit="kg", **ui.diagramm_farben()))
        return rahmen

    def _uebung_fuer_1rm_gewaehlt(self, name: str, namen: dict) -> None:
        for uid, n in namen.items():
            if n == name:
                self._gewaehlte_uebung_id = uid
                break
        self.aktualisieren()

    def _muskelgruppen_bereich(self, master, workouts: list[Workout]) -> ctk.CTkFrame:
        rahmen = ui.karte(master)
        ctk.CTkLabel(rahmen, text="Muskelgruppen-Analyse", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(fill="x", padx=16, pady=(12, 4))
        volumen = engine.volumen_pro_muskelgruppe(workouts)
        werte = sorted(((m, volumen.get(m, 0.0)) for m in MUSKELGRUPPEN),
                        key=lambda paar: paar[1], reverse=True)
        hoehe = max(160, len(werte) * 26)
        canvas = tk.Canvas(rahmen, height=hoehe, bg=ui.FARBE_KARTE, highlightthickness=0)
        canvas.pack(fill="x", padx=16, pady=(4, 8))
        rahmen.after(10, lambda: charts.balkenchart_zeichnen(canvas, werte, **ui.balken_farben()))

        letzte = engine.letzte_belastung_pro_muskelgruppe(workouts)
        am_wenigsten_trainiert = [m for m, v in werte if v == 0]
        if am_wenigsten_trainiert:
            text = "Noch nicht trainiert: " + ", ".join(am_wenigsten_trainiert)
            ui.leerer_hinweis(rahmen, text).pack(anchor="w", padx=16, pady=(0, 14))
        else:
            aeltestes = min(letzte.items(), key=lambda paar: paar[1], default=None)
            if aeltestes:
                ctk.CTkLabel(rahmen, text=f"Am längsten her: {aeltestes[0]} ({aeltestes[1]})",
                             font=ui.SCHRIFT_KLEIN, text_color=ui.FARBE_TEXT_GEDAEMPFT,
                             anchor="w").pack(fill="x", padx=16, pady=(0, 14))
        return rahmen

    def _rekorde_bereich(self, master) -> ctk.CTkFrame:
        rahmen = ui.karte(master)
        ctk.CTkLabel(rahmen, text="Neueste Rekorde", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(fill="x", padx=16, pady=(12, 4))
        verlauf = sorted(self.rekord_verlauf_lieferant(), key=lambda r: r.datum, reverse=True)[:8]
        if not verlauf:
            ui.leerer_hinweis(rahmen, "Noch keine persönlichen Rekorde erzielt.").pack(
                anchor="w", padx=16, pady=(0, 14))
            return rahmen
        for r in verlauf:
            zeile = ctk.CTkFrame(rahmen, fg_color="transparent")
            zeile.pack(fill="x", padx=16, pady=3)
            ctk.CTkLabel(zeile, text=f"🏆 {r.uebung_name}", font=ui.SCHRIFT_TEXT,
                         text_color=ui.farbe("text"), anchor="w").pack(anchor="w")
            ctk.CTkLabel(zeile, text=f"{r.kontext}  ·  {r.datum}", font=ui.SCHRIFT_KLEIN,
                         text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(rahmen, text="", height=10).pack()
        return rahmen
