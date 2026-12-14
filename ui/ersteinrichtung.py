"""Kurze Einrichtungsprüfung für ganz neue Nutzer (E41, überarbeitet nach dem Praxistest 13.12.).

Keine Tour mehr – die Vorstellung übernimmt das Einführungsvideo. Dieses eine Fenster prüft, was wirklich noch fehlt,
und zeigt nur das: KI, Schule oder Mail, die noch nicht eingerichtet sind (Bereites erscheint als ✓), dazu optional
Name und Passwortschutz. Alles ist freiwillig; „Fertig“ schließt. Ein schon benutztes Konto sieht dieses Fenster nie.
Später jederzeit unter „Einstellungen → Einrichtung“.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import customtkinter as ctk

from src.application.services import einrichtung as ein
from src.application.services.ersteinrichtung import Ersteinrichtung
from src.application.services.produkt import produkt
from ui import theme

NAMEN = {"ki": "KI (Jarvis)", "schule": "Schule (beste.schule)", "mail": "E-Mail"}
BEREIT = {ein.BEREIT, ein.VERBUNDEN, ein.EINGERICHTET}


@dataclass
class Aktionen:
    """Verbindung zum Hauptprogramm – Funktionen liefern bei Fehlern einen Text, sonst ``None``."""
    status: Callable[[str], ein.BereichStatus]
    einrichten: dict[str, Callable[[], None]]
    profil_gesetzt: Callable[[str], None] = lambda _name: None
    besitzerkonto_anlegen: Callable[[str, str], str | None] | None = None
    erledigt: list[str] = field(default_factory=list)


def fehlende_bereiche(status: Callable[[str], ein.BereichStatus]) -> list[str]:
    """Was noch nicht bereit ist (KI läuft nicht/kein Modell, Schule/Mail nicht eingerichtet oder gestört)."""
    return [b for b in ("ki", "schule", "mail") if status(b).zustand not in BEREIT]


class EinrichtungsCheck(ctk.CTkToplevel):
    def __init__(self, master, *, stand: Ersteinrichtung, aktionen: Aktionen, mehrbenutzer: bool = False):
        super().__init__(master)
        self.stand, self.aktionen, self._mehrbenutzer = stand, aktionen, mehrbenutzer
        self.meldungen: list[str] = []
        self.title(f"{produkt().name} – kurz einrichten (optional)")
        self.geometry("760x620")
        self.minsize(640, 480)
        self.protocol("WM_DELETE_WINDOW", self.fertig)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self, text="Fast geschafft!", font=theme.schrift(24, True),
                     text_color=theme.rolle("text_hintergrund", "black")).grid(row=0, column=0, sticky="w", padx=24,
                                                                              pady=(18, 4))
        inhalt = ctk.CTkScrollableFrame(self, fg_color="transparent")
        inhalt.grid(row=1, column=0, sticky="nsew", padx=18)
        inhalt.grid_columnconfigure(0, weight=1)
        self.inhalt = inhalt
        self.fehlend = fehlende_bereiche(aktionen.status)
        bereit = [NAMEN[b] for b in ("ki", "schule", "mail") if b not in self.fehlend]
        self._text("DLife ist startklar. Optional kannst du jetzt noch einrichten, was du nutzen möchtest – oder "
                   "einfach „Fertig“ wählen. Alles geht auch später unter „Einstellungen → Einrichtung“.")
        if bereit:
            self._text("✓ Schon bereit: " + ", ".join(bereit), fett=True)
        for bereich in self.fehlend:
            status = aktionen.status(bereich)
            zeile = ctk.CTkFrame(inhalt, fg_color=theme.rolle("sidebar", "#326237"), corner_radius=theme.RADIUS_KARTE)
            zeile.grid(row=self._zeile(), column=0, sticky="ew", pady=5)
            zeile.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(zeile, text=f"{NAMEN[bereich]} · {status.kurz}", font=theme.schrift(theme.GROESSE_TEXT, True),
                         text_color=theme.rolle("text", "white"), anchor="w", wraplength=520, justify="left").grid(
                row=0, column=0, sticky="w", padx=14, pady=(10, 0))
            ctk.CTkLabel(zeile, text=status.wofuer, font=theme.schrift(theme.GROESSE_HINWEIS),
                         text_color=theme.rolle("text", "white"), anchor="w", wraplength=520, justify="left").grid(
                row=1, column=0, sticky="w", padx=14, pady=(2, 10))
            theme.knopf(zeile, "Einrichten …", aktionen.einrichten[bereich], breite=130).grid(
                row=0, column=1, rowspan=2, padx=12)
        self._text("Dein Vorname (optional, für die Begrüßung):")
        self.name_feld = ctk.CTkEntry(inhalt, width=300, placeholder_text="Vorname")
        self.name_feld.grid(row=self._zeile(), column=0, sticky="w", pady=(0, 6))
        if stand.profilname:
            self.name_feld.insert(0, stand.profilname)
        self.schuetzen = ctk.BooleanVar(value=False)
        if aktionen.besitzerkonto_anlegen is not None and not mehrbenutzer:
            ctk.CTkCheckBox(inhalt, text="DLife mit Passwort schützen (empfohlen, wenn andere diesen PC nutzen)",
                            variable=self.schuetzen, command=self._passwort_felder).grid(
                row=self._zeile(), column=0, sticky="w", pady=(6, 2))
            self.passwort1 = ctk.CTkEntry(inhalt, width=300, show="•", placeholder_text="Passwort (mind. 10 Zeichen)")
            self.passwort2 = ctk.CTkEntry(inhalt, width=300, show="•", placeholder_text="Passwort wiederholen")
            self._passwort_zeilen = (self._zeile(), self._zeile() + 1)
        self.status = ctk.CTkLabel(inhalt, text="", font=theme.schrift(theme.GROESSE_HINWEIS), anchor="w",
                                   text_color=theme.rolle("text_hintergrund", "black"), wraplength=640, justify="left")
        self.status.grid(row=self._zeile() + 2, column=0, sticky="w")
        ctk.CTkLabel(inhalt, text=produkt().support_text(), font=theme.schrift(theme.GROESSE_HINWEIS), anchor="w",
                     text_color=theme.rolle("text_hintergrund", "black"), wraplength=640, justify="left").grid(
            row=self._zeile() + 3, column=0, sticky="w", pady=(10, 0))
        theme.knopf(self, "Fertig", self.fertig, breite=180).grid(row=2, column=0, sticky="e", padx=24, pady=16)
        self.after(150, lambda: (self.lift(), self.focus_force()))

    def _zeile(self) -> int:
        return len(self.inhalt.winfo_children())

    def _text(self, text: str, *, fett: bool = False) -> None:
        ctk.CTkLabel(self.inhalt, text=text, font=theme.schrift(theme.GROESSE_TEXT, fett), anchor="w", justify="left",
                     wraplength=660, text_color=theme.rolle("text_hintergrund", "black")).grid(
            row=self._zeile(), column=0, sticky="w", pady=(4, 6))

    def _passwort_felder(self) -> None:
        for feld, zeile in zip((self.passwort1, self.passwort2), self._passwort_zeilen):
            if self.schuetzen.get():
                feld.grid(row=zeile, column=0, sticky="w", pady=2)
            else:
                feld.grid_remove()

    def _meldung(self, text: str) -> None:
        self.meldungen.append(text)
        self.status.configure(text=text)

    def fertig(self) -> None:
        name = self.name_feld.get().strip()
        if name:
            self.stand.profilname_setzen(name)
            self.aktionen.profil_gesetzt(name)
        if self.schuetzen.get() and self.aktionen.besitzerkonto_anlegen is not None:
            if not name:
                self._meldung("Für den Passwortschutz braucht es einen Namen (mind. 3 Zeichen).")
                return
            if self.passwort1.get() != self.passwort2.get():
                self._meldung("Die beiden Passwörter stimmen nicht überein.")
                return
            fehler = self.aktionen.besitzerkonto_anlegen(name, self.passwort1.get())
            if fehler:
                self._meldung(fehler)
                return
            self.aktionen.erledigt.append("besitzerkonto")
        self.stand.abschliessen([b for b in self.fehlend])
        self.destroy()


def oeffnen(master, datenordner: Path, aktionen: Aktionen, *, mehrbenutzer: bool = False) -> EinrichtungsCheck:
    return EinrichtungsCheck(master, stand=Ersteinrichtung(datenordner), aktionen=aktionen, mehrbenutzer=mehrbenutzer)
