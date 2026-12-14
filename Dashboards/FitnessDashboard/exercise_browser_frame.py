"""
Übungsdatenbank-Browser (Punkt 6): durchsuchbar, filterbar (Muskelgruppe,
Equipment, Schwierigkeitsgrad), mit Detailansicht (Anleitung, Tipps,
häufige Fehler, Alternativen) und der Möglichkeit, eigene Übungen
anzulegen. Wird sowohl als eigenständiger Screen genutzt als auch (über
`on_auswahl`) im Auswahlmodus vom Trainingsplan-Editor wiederverwendet.
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from . import ui_kit as ui
from .exercise_database import suche_uebungen
from .models import EQUIPMENT_TYPEN, MUSKELGRUPPEN, SCHWIERIGKEITSGRADE, Uebung, neue_id


class ExerciseBrowserFrame(ctk.CTkFrame):
    def __init__(self, master, farbe_hintergrund: str,
                 eigene_uebungen_lieferant: Callable[[], list[Uebung]],
                 on_eigene_uebung_speichern: Callable[[Uebung], None],
                 on_auswahl: Optional[Callable[[Uebung], None]] = None, **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self.eigene_uebungen_lieferant = eigene_uebungen_lieferant
        self.on_eigene_uebung_speichern = on_eigene_uebung_speichern
        self.on_auswahl = on_auswahl

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._kopf_bauen()
        self._filter_bauen()
        self._liste = ui.scrollbarer_bereich(self)
        self._liste.grid(row=2, column=0, sticky="nsew", padx=20, pady=(6, 16))
        self._liste.grid_columnconfigure(0, weight=1)
        self.aktualisieren()

    def _kopf_bauen(self) -> None:
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 6))
        kopf.grid_columnconfigure(0, weight=1)
        titel = "Übung auswählen" if self.on_auswahl else "Übungen"
        ui.abschnittstitel(kopf, titel).grid(row=0, column=0, sticky="w")
        if not self.on_auswahl:
            ui.sekundaerer_button(kopf, "+ Eigene Übung", self._eigene_uebung_dialog,
                                   width=160).grid(row=0, column=1, sticky="e")

    def _filter_bauen(self) -> None:
        leiste = ctk.CTkFrame(self, fg_color="transparent")
        leiste.grid(row=1, column=0, sticky="ew", padx=20, pady=6)
        leiste.grid_columnconfigure(0, weight=1)

        self._suchfeld = ctk.CTkEntry(leiste, placeholder_text="Übung suchen…", height=36)
        self._suchfeld.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._suchfeld.bind("<KeyRelease>", lambda e: self.aktualisieren())

        self._muskel_filter = ctk.CTkOptionMenu(
            leiste, values=["Alle Muskelgruppen"] + MUSKELGRUPPEN, width=170,
            command=lambda _v: self.aktualisieren())
        self._muskel_filter.grid(row=0, column=1, padx=4)

        self._equipment_filter = ctk.CTkOptionMenu(
            leiste, values=["Alles Equipment"] + EQUIPMENT_TYPEN, width=160,
            command=lambda _v: self.aktualisieren())
        self._equipment_filter.grid(row=0, column=2, padx=4)

        self._stufe_filter = ctk.CTkOptionMenu(
            leiste, values=["Alle Stufen"] + SCHWIERIGKEITSGRADE, width=140,
            command=lambda _v: self.aktualisieren())
        self._stufe_filter.grid(row=0, column=3, padx=(4, 0))

    def aktualisieren(self) -> None:
        for kind in self._liste.winfo_children():
            kind.destroy()

        muskelgruppe = self._muskel_filter.get()
        equipment = self._equipment_filter.get()
        stufe = self._stufe_filter.get()
        treffer = suche_uebungen(
            suchtext=self._suchfeld.get(),
            muskelgruppe=None if muskelgruppe == "Alle Muskelgruppen" else muskelgruppe,
            equipment=None if equipment == "Alles Equipment" else equipment,
            schwierigkeitsgrad=None if stufe == "Alle Stufen" else stufe,
            eigene=self.eigene_uebungen_lieferant(),
        )
        if not treffer:
            ui.leerer_hinweis(self._liste, "Keine Übung gefunden. Filter anpassen oder "
                                            "eine eigene Übung anlegen.").grid(
                row=0, column=0, sticky="w", pady=20)
            return

        for i, u in enumerate(treffer):
            self._uebung_zeile(self._liste, u).grid(row=i, column=0, sticky="ew", pady=4)

    def _uebung_zeile(self, master, u: Uebung) -> ctk.CTkFrame:
        zeile = ui.karte(master, corner_radius=10)
        zeile.grid_columnconfigure(0, weight=1)
        info = ctk.CTkFrame(zeile, fg_color="transparent")
        info.grid(row=0, column=0, sticky="w", padx=14, pady=10)
        ctk.CTkLabel(info, text=u.name, font=ui.SCHRIFT_KARTE_TITEL,
                     text_color=ui.farbe("text"), anchor="w").pack(anchor="w")
        unterzeile = f"{u.muskelgruppe} · {u.equipment} · {u.schwierigkeitsgrad}"
        ctk.CTkLabel(info, text=unterzeile, font=ui.SCHRIFT_KLEIN,
                     text_color=ui.FARBE_TEXT_GEDAEMPFT, anchor="w").pack(anchor="w")

        if self.on_auswahl:
            ui.primaerer_button(zeile, "Hinzufügen", lambda: self.on_auswahl(u),
                                 width=110, height=32).grid(row=0, column=1, padx=14)
        else:
            ui.sekundaerer_button(zeile, "Details", lambda: self._detail_dialog(u),
                                   width=90, height=32).grid(row=0, column=1, padx=14)
        return zeile

    # --------------------------------------------------------- Details
    def _detail_dialog(self, u: Uebung) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title(u.name)
        dialog.geometry("460x560")
        dialog.grab_set()
        bereich = ui.scrollbarer_bereich(dialog)
        bereich.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(bereich, text=u.name, font=ui.SCHRIFT_TITEL, anchor="w").pack(fill="x")
        muskeln = u.muskelgruppe + (f" (+ {', '.join(u.sekundaere_muskelgruppen)})"
                                     if u.sekundaere_muskelgruppen else "")
        ctk.CTkLabel(bereich, text=f"{muskeln}  ·  {u.equipment}  ·  {u.bewegungstyp}  ·  "
                                    f"{u.schwierigkeitsgrad}",
                     font=ui.SCHRIFT_KLEIN, anchor="w", justify="left", wraplength=400).pack(
            fill="x", pady=(2, 12))

        if u.beschreibung:
            ctk.CTkLabel(bereich, text=u.beschreibung, font=ui.SCHRIFT_TEXT, anchor="w",
                         justify="left", wraplength=400).pack(fill="x", pady=(0, 12))

        self._abschnitt(bereich, "Anleitung", u.anleitung, nummeriert=True)
        self._abschnitt(bereich, "Tipps", u.tipps)
        self._abschnitt(bereich, "Häufige Fehler", u.haeufige_fehler)
        if u.alternativen:
            self._abschnitt(bereich, "Alternativen", u.alternativen)

        ui.primaerer_button(dialog, "Schließen", dialog.destroy).pack(fill="x", padx=16, pady=(0, 16))

    def _abschnitt(self, master, titel: str, eintraege: list[str], nummeriert: bool = False) -> None:
        if not eintraege:
            return
        ctk.CTkLabel(master, text=titel, font=ui.SCHRIFT_KARTE_TITEL, anchor="w").pack(
            fill="x", pady=(4, 2))
        for i, eintrag in enumerate(eintraege, start=1):
            praefix = f"{i}. " if nummeriert else "• "
            ctk.CTkLabel(master, text=praefix + eintrag, font=ui.SCHRIFT_TEXT, anchor="w",
                         justify="left", wraplength=400).pack(fill="x", pady=1)
        ctk.CTkLabel(master, text="", height=6).pack()

    # ----------------------------------------------------- Eigene Übung
    def _eigene_uebung_dialog(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Eigene Übung anlegen")
        dialog.geometry("420x560")
        dialog.grab_set()
        bereich = ui.scrollbarer_bereich(dialog)
        bereich.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(bereich, text="Name", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        name_feld = ctk.CTkEntry(bereich, height=36)
        name_feld.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Muskelgruppe", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        muskel_menu = ctk.CTkOptionMenu(bereich, values=MUSKELGRUPPEN)
        muskel_menu.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Equipment", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        equipment_menu = ctk.CTkOptionMenu(bereich, values=EQUIPMENT_TYPEN)
        equipment_menu.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Schwierigkeitsgrad", font=ui.SCHRIFT_TEXT, anchor="w").pack(fill="x")
        stufe_menu = ctk.CTkOptionMenu(bereich, values=SCHWIERIGKEITSGRADE)
        stufe_menu.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(bereich, text="Beschreibung (optional)", font=ui.SCHRIFT_TEXT,
                     anchor="w").pack(fill="x")
        beschreibung_feld = ctk.CTkTextbox(bereich, height=80)
        beschreibung_feld.pack(fill="x", pady=(2, 10))

        fehler_label = ui.leerer_hinweis(bereich, "")
        fehler_label.pack(fill="x")

        def speichern():
            name = name_feld.get().strip()
            if not name:
                fehler_label.configure(text="Bitte einen Namen eingeben.", text_color=ui.FARBE_GEFAHR)
                return
            neue_uebung = Uebung(
                id=neue_id(), name=name, muskelgruppe=muskel_menu.get(),
                equipment=equipment_menu.get(), schwierigkeitsgrad=stufe_menu.get(),
                beschreibung=beschreibung_feld.get("1.0", "end").strip(), ist_eigene=True,
            )
            self.on_eigene_uebung_speichern(neue_uebung)
            dialog.destroy()
            self.aktualisieren()

        ui.primaerer_button(bereich, "Übung speichern", speichern).pack(fill="x", pady=(6, 0))
