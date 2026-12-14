"""Reiter „Ziele“ im Schulbereich (E37 F7, 12.12.2026): eigene Schulziele anlegen und ehrlich bewertet sehen.

Regeln der Bewertung: ``schulziele``. Gespeichert wird erst nach „Ziel speichern“, gelöscht nur nach Rückfrage.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from tkinter import messagebox

import customtkinter as ctk

from ui import theme

from . import notenverlauf as nv
from . import schulziele as sz

ERKLAERUNG = ("Bis zum Zieldatum steht ein Ziel auf „in Bearbeitung“ – mit dem aktuellen Stand. Erst danach wird bewertet: "
              f"„erreicht“ oder „nicht erreicht“ mit mindestens {sz.MINDEST_NOTEN} Noten im Zeitraum, sonst „nicht "
              "bewertbar“. Eine einzelne gute Note macht ein Ziel nicht erreicht, eine schlechte es nicht verfehlt.")


def halbjahresende(heute: date) -> date:
    """Vorschlag fürs Zieldatum: Ende des laufenden Halbjahres (31.01. bzw. 31.07.)."""
    if heute.month >= 8:
        return date(heute.year + 1, 1, 31)
    if heute.month == 1:
        return date(heute.year, 1, 31)
    return date(heute.year, 7, 31)


class SchulzieleFrame(ctk.CTkFrame):
    def __init__(self, master, data_pfad, *, heute: Callable[[], date] = date.today, farbe_karte: str = "#e9ede8",
                 **kwargs):
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(master, **kwargs)
        self.speicher, self.verlauf, self._heute, self._farbe = sz.ZielSpeicher(data_pfad), nv.Notenverlauf(data_pfad), \
            heute, farbe_karte
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 2))
        kopf.grid_columnconfigure(0, weight=1)
        theme.text(kopf, "Meine Schulziele", fett=True).grid(row=0, column=0, sticky="w")
        self.neu_knopf = theme.knopf(kopf, "+ Ziel", self.formular_zeigen, breite=100)
        self.neu_knopf.grid(row=0, column=1, sticky="e")
        theme.hinweis(self, ERKLAERUNG, wraplength=900).grid(row=1, column=0, sticky="w", padx=8)

        self.formular = theme.Karte(self, "Neues Ziel", farbe=farbe_karte)
        f = self.formular.inhalt
        theme.text(f, "Fach").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.fach = ctk.CTkOptionMenu(f, values=[sz.GESAMT], width=180)
        self.fach.grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.ziel_label = theme.text(f, "Schnitt (oder besser)")
        self.ziel_label.grid(row=0, column=1, sticky="w", padx=8)
        self.zielwert = ctk.CTkEntry(f, width=110, placeholder_text="z. B. 2,0")
        self.zielwert.grid(row=1, column=1, sticky="w", padx=8)
        theme.text(f, "bis (Datum)").grid(row=0, column=2, sticky="w", padx=8)
        self.bis = ctk.CTkEntry(f, width=120, placeholder_text="TT.MM.JJJJ")
        self.bis.grid(row=1, column=2, sticky="w", padx=8)
        theme.text(f, "ab (optional)").grid(row=0, column=3, sticky="w", padx=8)
        self.seit = ctk.CTkEntry(f, width=120, placeholder_text="Schuljahresbeginn")
        self.seit.grid(row=1, column=3, sticky="w", padx=8)
        knoepfe = ctk.CTkFrame(f, fg_color="transparent")
        knoepfe.grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))
        theme.knopf(knoepfe, "Ziel speichern", self.speichern, breite=130).pack(side="left")
        theme.knopf(knoepfe, "Abbrechen", self.formular_verbergen, breite=100).pack(side="left", padx=8)
        self.fehler = theme.hinweis(f, "")
        self.fehler.grid(row=3, column=0, columnspan=4, sticky="w")

        self.liste = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.liste.grid(row=3, column=0, sticky="nsew", padx=4, pady=4)
        self.liste.grid_columnconfigure(0, weight=1)
        self.aktualisieren()

    # ------------------------------------------------------------------ Formular
    def formular_zeigen(self) -> None:
        faecher = sorted({l.fach for l in self.verlauf.aktuell() if not l.ausgeblendet}, key=str.casefold)
        self.fach.configure(values=[sz.GESAMT, *faecher])
        self.fach.set(sz.GESAMT)
        punkte = self.verlauf.notensystem() == "punkte"
        self.ziel_label.configure(text="Punkte (oder mehr)" if punkte else "Schnitt (oder besser)")
        self.zielwert.configure(placeholder_text="z. B. 11" if punkte else "z. B. 2,0")
        for feld in (self.zielwert, self.bis, self.seit):
            feld.delete(0, "end")
        self.bis.insert(0, f"{halbjahresende(self._heute()):%d.%m.%Y}")
        self.fehler.configure(text="")
        self.formular.grid(row=2, column=0, sticky="ew", padx=8, pady=6)
        theme.nachfaerben(self.formular)

    def formular_verbergen(self) -> None:
        self.formular.grid_forget()

    def speichern(self) -> bool:
        try:
            ziel = sz.ziel_anlegen(self.fach.get(), self.zielwert.get(), self.bis.get(), seit_text=self.seit.get(),
                                   system=self.verlauf.notensystem(), heute=self._heute())
            self.speicher.hinzufuegen(ziel)
        except sz.ZielFehler as exc:
            self.fehler.configure(text=f"✗ {exc}")
            return False
        self.formular_verbergen()
        self.aktualisieren()
        return True

    def loeschen(self, ziel: sz.Ziel) -> None:
        if not messagebox.askyesno("Ziel löschen", f"Ziel „{ziel.beschreibung(self.verlauf.notensystem())}“ "
                                                    "wirklich löschen?", parent=self):
            return
        try:
            self.speicher.entfernen(ziel.id)
        except sz.ZielFehler as exc:
            messagebox.showerror("Ziel löschen", str(exc), parent=self)
        self.aktualisieren()

    # ------------------------------------------------------------------ Liste
    def aktualisieren(self) -> None:
        for kind in self.liste.winfo_children():
            kind.destroy()
        system, heute = self.verlauf.notensystem(), self._heute()
        leistungen = self.verlauf.aktuell()
        ziele = self.speicher.alle()
        if not ziele:
            theme.hinweis(self.liste, "Noch keine Ziele – mit „+ Ziel“ legst du eins an (z. B. Mathe: Schnitt 2,0 oder "
                                      "besser bis zum Halbjahr).").grid(row=0, column=0, sticky="w", padx=6, pady=6)
        for zeile, ziel in enumerate(ziele):
            bewertung = sz.bewerten(ziel, leistungen, heute, system)
            karte = ctk.CTkFrame(self.liste, corner_radius=10,       # Kartenrolle des Schemas (sonst Grundfarbe)
                                 fg_color=theme.palette.karte if theme.palette.gesetzt else self._farbe)
            karte.grid(row=zeile, column=0, sticky="ew", padx=4, pady=4)
            karte.grid_columnconfigure(0, weight=1)
            theme.text(karte, ziel.beschreibung(system), fett=True).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 0))
            theme.text(karte, f"{sz.SYMBOL[bewertung.status]} {bewertung.status}").grid(row=1, column=0, sticky="w",
                                                                                         padx=10)
            theme.hinweis(karte, bewertung.text, wraplength=700).grid(row=2, column=0, sticky="w", padx=10, pady=(0, 8))
            theme.knopf(karte, "Löschen", lambda z=ziel: self.loeschen(z), breite=90).grid(row=0, column=1, rowspan=3,
                                                                                         padx=10)
        theme.nachfaerben(self.liste)
