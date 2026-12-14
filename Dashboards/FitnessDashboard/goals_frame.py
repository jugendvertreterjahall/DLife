"""
Fitnessziele (Punkt 12) und Achievements (Punkt 13) in einer Ansicht.

Ziele werden vom Nutzer angelegt (Zieltyp, Zielwert, ggf. Übung/Zeitraum),
der Fortschritt wird automatisch aus den echten Workout-Daten berechnet
(fitness_engine.ziel_fortschritt) - kein manuelles Nachtragen. Achievements
sind ein fester Katalog, der beim Abschluss eines Trainings automatisch
geprüft wird (siehe workout_tracker_frame.py); diese Ansicht zeigt nur den
aktuellen, gespeicherten Stand an.
"""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from . import fitness_engine as engine
from . import ui_kit as ui
from .data_store import FitnessDataStore
from .exercise_database import uebung_nach_id
from .models import ZIEL_TYPEN, Fitnessziel, jetzt_iso, neue_id

ZIEL_TYP_LABELS = {
    "uebung_gewicht": "Übungsgewicht steigern",
    "uebung_wiederholungen": "Wiederholungen steigern",
    "trainingsfrequenz": "Trainingsfrequenz (pro Woche)",
    "trainingsanzahl": "Trainingsanzahl in Zeitraum",
    "volumen": "Trainingsvolumen erreichen",
}
ZIEL_TYP_BRAUCHT_UEBUNG = {"uebung_gewicht", "uebung_wiederholungen"}


class GoalsFrame(ctk.CTkFrame):
    def __init__(self, master, store: FitnessDataStore, farbe_hintergrund: str,
                 eigene_uebungen_lieferant: Callable, **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.store = store
        self.eigene_uebungen_lieferant = eigene_uebungen_lieferant

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 6))
        kopf.grid_columnconfigure(0, weight=1)
        ui.abschnittstitel(kopf, "Ziele & Erfolge").grid(row=0, column=0, sticky="w")
        ui.primaerer_button(kopf, "+ Neues Ziel", self._neues_ziel_dialog,
                             width=150).grid(row=0, column=1, sticky="e")

        self._koerper = ui.scrollbarer_bereich(self)
        self._koerper.grid(row=1, column=0, sticky="nsew", padx=20, pady=(6, 16))
        self._koerper.grid_columnconfigure(0, weight=1)
        self.aktualisieren()

    def aktualisieren(self) -> None:
        for kind in self._koerper.winfo_children():
            kind.destroy()
        self._ziele_zeichnen(self._koerper).grid(row=0, column=0, sticky="ew", pady=(0, 20))
        self._achievements_zeichnen(self._koerper).grid(row=1, column=0, sticky="ew")

    # --------------------------------------------------------------- Ziele
    def _ziele_zeichnen(self, master) -> ctk.CTkFrame:
        bereich = ctk.CTkFrame(master, fg_color="transparent")
        bereich.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(bereich, text="Deine Ziele", font=ui.SCHRIFT_ABSCHNITT,
                     text_color=ui.farbe("text"), anchor="w").grid(row=0, column=0, sticky="w", pady=(0, 8))

        ziele = self.store.alle_ziele()
        if not ziele:
            ui.leerer_hinweis(bereich, "Noch keine Ziele gesetzt.").grid(
                row=1, column=0, sticky="w", pady=6)
            return bereich

        rekorde = self.store.rekorde_laden()
        bestwerte = rekorde.get("bestwerte", {})
        workouts = self.store.alle_workouts()
        aktualisiert = False
        for i, ziel in enumerate(ziele):
            fortschritt = engine.ziel_fortschritt(ziel, workouts, bestwerte)
            if fortschritt >= 1.0 and not ziel.erreicht:
                ziel.erreicht = True
                ziel.erreicht_am = jetzt_iso()
                self.store.ziel_speichern(ziel)
                aktualisiert = True
            self._ziel_karte(bereich, ziel, fortschritt, workouts, bestwerte).grid(
                row=1 + i, column=0, sticky="ew", pady=5)
        return bereich

    def _ziel_karte(self, master, ziel: Fitnessziel, fortschritt: float, workouts, bestwerte) -> ctk.CTkFrame:
        aktuell = engine.ziel_aktueller_wert(ziel, workouts, bestwerte)
        einheit = f" {ziel.einheit}" if ziel.einheit else ""
        unterzeile = f"{aktuell:.0f}{einheit} von {ziel.zielwert:.0f}{einheit}"
        if ziel.erreicht:
            unterzeile += "  ·  ✅ erreicht"
        rahmen = ui.Fortschrittskarte(master, ziel.titel, unterzeile, fortschritt)
        ctk.CTkButton(rahmen, text="Löschen", width=80, height=26, font=ui.SCHRIFT_KLEIN,
                      fg_color=ui.FARBE_GEFAHR, hover_color=ui.FARBE_GEFAHR_HOVER,
                      command=lambda: self._ziel_loeschen(ziel)).place(relx=1.0, rely=0, x=-10, y=10, anchor="ne")
        return rahmen

    def _ziel_loeschen(self, ziel: Fitnessziel) -> None:
        self.store.ziel_loeschen(ziel.id)
        self.aktualisieren()

    def _neues_ziel_dialog(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Neues Ziel")
        dialog.geometry("400x480")
        dialog.grab_set()
        bereich = ui.scrollbarer_bereich(dialog)
        bereich.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(bereich, text="Titel", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        titel_feld = ctk.CTkEntry(bereich, height=36, placeholder_text="z.B. Bankdrücken: 100 kg")
        titel_feld.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Zieltyp", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        typ_menu = ctk.CTkOptionMenu(bereich, values=[ZIEL_TYP_LABELS[t] for t in ZIEL_TYPEN])
        typ_menu.pack(fill="x", pady=(2, 10))

        uebungs_bereich = ctk.CTkFrame(bereich, fg_color="transparent")
        eigene = self.eigene_uebungen_lieferant()
        from .exercise_database import alle_uebungen
        alle = alle_uebungen(eigene)
        uebung_menu = ctk.CTkOptionMenu(uebungs_bereich, values=[u.name for u in alle])

        def typ_geaendert(_label=None):
            typ = self._label_zu_typ(typ_menu.get())
            if typ in ZIEL_TYP_BRAUCHT_UEBUNG:
                ctk.CTkLabel(uebungs_bereich, text="Übung", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
                uebung_menu.pack(fill="x", pady=(2, 0))
                uebungs_bereich.pack(fill="x", pady=(0, 10))
            else:
                uebungs_bereich.pack_forget()

        typ_menu.configure(command=typ_geaendert)
        typ_geaendert()

        ctk.CTkLabel(bereich, text="Zielwert", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        zielwert_feld = ctk.CTkEntry(bereich, height=36, placeholder_text="z.B. 100")
        zielwert_feld.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Zeitraum in Tagen (nur für Frequenz-/Anzahl-Ziele)",
                     font=ui.SCHRIFT_TEXT, anchor="w", wraplength=360).pack(fill="x")
        zeitraum_feld = ctk.CTkEntry(bereich, height=36, placeholder_text="z.B. 7 oder 30")
        zeitraum_feld.pack(fill="x", pady=(2, 10))

        fehler_label = ui.leerer_hinweis(bereich, "")
        fehler_label.pack(fill="x")

        def speichern():
            titel = titel_feld.get().strip()
            typ = self._label_zu_typ(typ_menu.get())
            try:
                zielwert = float(zielwert_feld.get().replace(",", "."))
            except ValueError:
                fehler_label.configure(text="Bitte einen gültigen Zielwert eingeben.",
                                        text_color=ui.FARBE_GEFAHR)
                return
            if not titel:
                fehler_label.configure(text="Bitte einen Titel eingeben.", text_color=ui.FARBE_GEFAHR)
                return
            uebung_id = uebung_name = None
            if typ in ZIEL_TYP_BRAUCHT_UEBUNG:
                gewaehlte = uebung_menu.get()
                treffer = next((u for u in alle if u.name == gewaehlte), None)
                if treffer:
                    uebung_id, uebung_name = treffer.id, treffer.name
            zeitraum_text = zeitraum_feld.get().strip()
            zeitraum_tage = int(zeitraum_text) if zeitraum_text.isdigit() else None
            einheit = "kg" if typ == "uebung_gewicht" else (
                "Wdh." if typ == "uebung_wiederholungen" else (
                    "kg" if typ == "volumen" else "Trainings"))

            ziel = Fitnessziel(
                id=neue_id(), titel=titel, typ=typ, zielwert=zielwert, einheit=einheit,
                uebung_id=uebung_id, uebung_name=uebung_name, zeitraum_tage=zeitraum_tage,
                erstellt_am=jetzt_iso(),
            )
            self.store.ziel_speichern(ziel)
            dialog.destroy()
            self.aktualisieren()

        ui.primaerer_button(bereich, "Ziel speichern", speichern).pack(fill="x", pady=(6, 0))

    @staticmethod
    def _label_zu_typ(label: str) -> str:
        for typ, l in ZIEL_TYP_LABELS.items():
            if l == label:
                return typ
        return "volumen"

    # --------------------------------------------------------- Achievements
    def _achievements_zeichnen(self, master) -> ctk.CTkFrame:
        bereich = ctk.CTkFrame(master, fg_color="transparent")
        bereich.grid_columnconfigure((0, 1), weight=1, uniform="ach")
        ctk.CTkLabel(bereich, text="Achievements", font=ui.SCHRIFT_ABSCHNITT,
                     text_color=ui.farbe("text"), anchor="w").grid(row=0, column=0, columnspan=2,
                                                            sticky="w", pady=(0, 8))
        achievements = self.store.achievements_laden()
        if not achievements:
            achievements = engine.pruefe_achievements(self.store.alle_workouts(),
                                                        self.store.rekord_verlauf(), [])
            self.store.achievements_speichern(achievements)
        for i, a in enumerate(achievements):
            self._achievement_karte(bereich, a).grid(
                row=1 + i // 2, column=i % 2, sticky="ew", padx=4, pady=4)
        return bereich

    def _achievement_karte(self, master, a) -> ctk.CTkFrame:
        farbe = ui.farbe("karte") if a.freigeschaltet else ui.farbe("feld")
        rahmen = ui.karte(master, fg_color=farbe, corner_radius=12)
        symbol = "🏅" if a.freigeschaltet else "🔒"
        ctk.CTkLabel(rahmen, text=f"{symbol} {a.titel}", font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text") if a.freigeschaltet else ui.farbe("text_gedaempft"),
                     anchor="w").pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(rahmen, text=a.beschreibung, font=ui.SCHRIFT_KLEIN,
                     text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w", wraplength=240,
                     justify="left").pack(fill="x", padx=14, pady=(0, 6))
        if not a.freigeschaltet:
            balken = ctk.CTkProgressBar(rahmen, progress_color=ui.akzent_grafik(ui.farbe("kontur")),
                                         fg_color=ui.farbe("kontur"), height=8, corner_radius=4)
            balken.set(a.fortschritt)
            balken.pack(fill="x", padx=14, pady=(0, 12))
        else:
            ctk.CTkLabel(rahmen, text=f"freigeschaltet am {a.freigeschaltet_am}",
                         font=ui.SCHRIFT_KLEIN, text_color=ui.akzent_text(), anchor="w").pack(
                fill="x", padx=14, pady=(0, 12))
        return rahmen
