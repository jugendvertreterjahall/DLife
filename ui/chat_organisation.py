"""Fenster der Chat-Organisation auf der Jarvis-Seite (F16 Elemente 2, 6–9; Logik: ``chat_organisation``).

* ``ChatListe``: EIN Fenster für Favoriten, Angepinnte, Suchtreffer und – im Papierkorb-Modus – gelöschte Chats mit
  „Wiederherstellen“, „Endgültig löschen“ und „Papierkorb leeren“ (wie der Papierkorb der Notizen).
* ``ToDoAusChat``: ToDo aus markiertem Text bzw. der letzten eigenen Nachricht – Titel bearbeitbar, Fälligkeit
  optional („morgen“, „Freitag“, „14.12.2026“), gespeichert erst nach „Anlegen“, ohne KI.
"""
from __future__ import annotations

import contextlib
import logging
import tkinter as tk
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

from src.application.services import chat_organisation as co
from ui import theme

log = logging.getLogger(__name__)
Bestaetiger = Callable[[str, str], bool]
ROT, ROT_DUNKEL = "#b71c1c", "#7f0000"


def _zeit(wert: str) -> str:
    try:
        return datetime.strptime(wert, "%Y-%m-%d %H:%M:%S").strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return wert or "–"


class ChatListe(ctk.CTkToplevel):
    """Liste gespeicherter Chats; Klick öffnet den Chat. Im Papierkorb-Modus mit Wiederherstellen/Endgültig löschen."""

    def __init__(self, master, titel: str, eintraege: Callable[[], list[co.ChatEintrag]], *,
                 oeffnen: Callable[[Path], bool | None], wurzel: Path | None = None, papierkorb: bool = False,
                 hinweis: str = "", bestaetigen: Bestaetiger | None = None,
                 nach_aenderung: Callable[[], None] | None = None):
        super().__init__(master)
        self.title(titel)
        self.geometry("560x520")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._eintraege, self._oeffnen, self._wurzel = eintraege, oeffnen, wurzel
        self._papierkorb = papierkorb
        self._bestaetigen = bestaetigen or (lambda t, text: messagebox.askyesno(t, text, parent=self))
        self._nach_aenderung = nach_aenderung or (lambda: None)
        self._grundhinweis = hinweis or ("Gelöschte Chats bleiben hier, bis du sie wiederherstellst oder endgültig "
                                         "löschst." if papierkorb else "")
        self.hinweis = theme.hinweis(self, "")
        self.hinweis.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 0))
        self.liste = ctk.CTkScrollableFrame(self)
        self.liste.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)
        self.liste.grid_columnconfigure(0, weight=1)
        self.leeren_knopf = None
        if papierkorb:
            self.leeren_knopf = ctk.CTkButton(self, text="Papierkorb leeren …", fg_color=ROT, hover_color=ROT_DUNKEL,
                                              command=self.leeren)
            self.leeren_knopf.grid(row=2, column=0, sticky="e", padx=12, pady=(0, 12))
        self.aktualisieren()
        self.after(120, self._nach_vorne)

    def _nach_vorne(self) -> None:
        with contextlib.suppress(tk.TclError):         # Fenster inzwischen geschlossen
            self.lift()
            self.focus_force()

    def aktualisieren(self) -> None:
        for kind in self.liste.winfo_children():
            kind.destroy()
        eintraege = self._eintraege()
        self.hinweis.configure(text=self._grundhinweis)
        if self.leeren_knopf is not None:
            self.leeren_knopf.configure(state="normal" if eintraege else "disabled")
        if not eintraege:
            ctk.CTkLabel(self.liste, text="Der Papierkorb ist leer." if self._papierkorb else "Keine Chats gefunden.").grid(
                row=0, column=0, padx=10, pady=10)
            theme.nachfaerben(self.liste)
            return
        for zeile, eintrag in enumerate(eintraege):
            rahmen = ctk.CTkFrame(self.liste, corner_radius=8)
            rahmen.grid(row=zeile, column=0, sticky="ew", padx=4, pady=4)
            rahmen.grid_columnconfigure(0, weight=1)
            marken = ("📌 " if eintrag.angepinnt else "") + ("★ " if eintrag.favorit else "")
            ctk.CTkLabel(rahmen, text=marken + eintrag.titel, anchor="w", font=ctk.CTkFont(weight="bold")).grid(
                row=0, column=0, sticky="w", padx=10, pady=(6, 0))
            if self._papierkorb:
                unterzeile = f"aus „{eintrag.herkunft or '–'}“ · gelöscht {_zeit(eintrag.geloescht_am)}"
            else:
                unterzeile = f"Ordner „{eintrag.ordner}“ · {eintrag.nachrichten} Nachrichten"
            if eintrag.auszug:
                unterzeile += f"\n{eintrag.auszug}"
            ctk.CTkLabel(rahmen, text=unterzeile, anchor="w", justify="left", wraplength=330,
                         font=ctk.CTkFont(size=11)).grid(row=1, column=0, sticky="w", padx=10, pady=(0, 6))
            if self._papierkorb:
                ctk.CTkButton(rahmen, text="Wiederherstellen", width=120,
                              command=lambda p=eintrag.pfad: self.wiederherstellen(p)).grid(
                    row=0, column=1, rowspan=2, padx=4)
                ctk.CTkButton(rahmen, text="Endgültig löschen", width=130, fg_color=ROT, hover_color=ROT_DUNKEL,
                              command=lambda p=eintrag.pfad, t=eintrag.titel: self.endgueltig_loeschen(p, t)).grid(
                    row=0, column=2, rowspan=2, padx=(4, 8))
            else:
                ctk.CTkButton(rahmen, text="Öffnen", width=90,
                              command=lambda p=eintrag.pfad: self.oeffnen(p)).grid(row=0, column=1, rowspan=2, padx=8)
        theme.nachfaerben(self.liste)

    def oeffnen(self, pfad: Path) -> None:
        if self._oeffnen(pfad) is not False:          # False = Öffnen abgebrochen (z. B. ungespeicherte Änderungen)
            self.destroy()

    def wiederherstellen(self, pfad: Path) -> Path | None:
        try:
            ziel = co.wiederherstellen(pfad, self._wurzel)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Wiederherstellen", f"Der Chat konnte nicht wiederhergestellt werden: {exc}", parent=self)
            return None
        self._nach_aenderung()
        self.aktualisieren()
        self.hinweis.configure(text=f"„{ziel.stem}“ liegt wieder im Ordner „{ziel.parent.name}“.")
        return ziel

    def endgueltig_loeschen(self, pfad: Path, titel: str = "") -> bool:
        if not self._bestaetigen("Endgültig löschen",
                                 f"„{titel or Path(pfad).stem}“ endgültig löschen?\n\nDas kann nicht rückgängig gemacht werden."):
            return False
        try:
            co.endgueltig_loeschen(pfad, self._wurzel)
        except (OSError, PermissionError) as exc:
            messagebox.showerror("Endgültig löschen", f"Nicht gelöscht: {exc}", parent=self)
            return False
        self._nach_aenderung()
        self.aktualisieren()
        return True

    def leeren(self) -> int:
        eintraege = self._eintraege()
        if not eintraege or not self._bestaetigen(
                "Papierkorb leeren", f"{len(eintraege)} Chat(s) endgültig löschen?\n\nDas kann nicht rückgängig gemacht werden."):
            return 0
        geloescht = 0
        for eintrag in eintraege:
            try:
                co.endgueltig_loeschen(eintrag.pfad, self._wurzel)
                geloescht += 1
            except (OSError, PermissionError):
                log.exception("Chat im Papierkorb konnte nicht gelöscht werden")
        self._nach_aenderung()
        self.aktualisieren()
        return geloescht


class ToDoAusChat(ctk.CTkToplevel):
    """ToDo aus dem Chat anlegen – nichts wird gespeichert, bevor du „Anlegen“ drückst."""

    def __init__(self, master, vorschlag: str, beschreibung: str,
                 anlegen: Callable[[str, str, str], str | None], datum_lesen: Callable[[str], date | None],
                 titel: str = "ToDo aus dem Chat"):
        super().__init__(master)
        self.title(titel)
        self.geometry("420x330")
        self.grid_columnconfigure(0, weight=1)
        self._anlegen, self._datum_lesen = anlegen, datum_lesen
        theme.text(self, "Titel").grid(row=0, column=0, sticky="w", padx=16, pady=(14, 0))
        self.titel = ctk.CTkEntry(self)
        self.titel.grid(row=1, column=0, sticky="ew", padx=16)
        self.titel.insert(0, vorschlag)
        theme.text(self, "Fällig (optional) – z. B. morgen, Freitag, 14.12.2026").grid(
            row=2, column=0, sticky="w", padx=16, pady=(10, 0))
        self.faellig = ctk.CTkEntry(self)
        self.faellig.grid(row=3, column=0, sticky="ew", padx=16)
        theme.text(self, "Beschreibung").grid(row=4, column=0, sticky="w", padx=16, pady=(10, 0))
        self.beschreibung = ctk.CTkEntry(self)
        self.beschreibung.grid(row=5, column=0, sticky="ew", padx=16)
        self.beschreibung.insert(0, beschreibung)
        self.fehler = ctk.CTkLabel(self, text="", text_color="#ff6b6b", wraplength=380, justify="left")
        self.fehler.grid(row=6, column=0, sticky="w", padx=16, pady=(8, 0))
        knoepfe = ctk.CTkFrame(self, fg_color="transparent")
        knoepfe.grid(row=7, column=0, pady=12)
        ctk.CTkButton(knoepfe, text="Anlegen", width=110, fg_color="green", command=self.speichern).pack(side="left", padx=4)
        ctk.CTkButton(knoepfe, text="Abbrechen", width=110, fg_color="grey", command=self.destroy).pack(side="left", padx=4)
        theme.nachfaerben(self)
        self.after(120, self._nach_vorne)

    def _nach_vorne(self) -> None:
        with contextlib.suppress(tk.TclError):         # Fenster inzwischen geschlossen
            self.lift()
            self.focus_force()
            self.titel.focus_set()

    def speichern(self) -> bool:
        titel = " ".join(self.titel.get().split())
        if not titel:
            self.fehler.configure(text="Bitte einen Titel eingeben.")
            return False
        eingabe = self.faellig.get().strip()
        tag = self._datum_lesen(eingabe) if eingabe else None
        if eingabe and tag is None:
            self.fehler.configure(text="Das Datum habe ich nicht verstanden – z. B. „morgen“, „Freitag“ oder „14.12.2026“.")
            return False
        fehler = self._anlegen(titel, tag.isoformat() if tag else "", self.beschreibung.get().strip())
        if fehler:
            self.fehler.configure(text=fehler)
            return False
        self.destroy()
        return True
