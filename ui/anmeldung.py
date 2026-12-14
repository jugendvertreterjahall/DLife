"""Anmelde- und Einrichtungsfenster des Starters (eigener Prozess, eigenes Tk-Fenster)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from src.application.services.benutzer import Benutzer, BenutzerFehler, BenutzerVerwaltung
from src.core import paths
from src.core.version import __version__
from src.infrastructure.security.passwords import MIN_LAENGE
from ui import theme

_STANDARD_FLAECHE, _STANDARD_KARTE = "#568bc1", "#324a62"     # F32: Blau wie DLife für neue Nutzer


def _farben() -> tuple[str, str]:
    """Übernimmt die zuletzt gewählten DLive-Farben, damit der Starter zur App passt."""
    try:
        daten = json.loads((paths.base_data_dir() / "app_einstellungen.json").read_text(encoding="utf-8"))
        flaeche, karte = daten.get("background_color"), daten.get("sidebar_color")
        if isinstance(flaeche, str) and isinstance(karte, str) and flaeche.startswith("#") and karte.startswith("#"):
            return flaeche, karte
    except (OSError, json.JSONDecodeError):
        pass
    return _STANDARD_FLAECHE, _STANDARD_KARTE


class AnmeldeFenster(ctk.CTk):
    """Meldet einen Nutzer an oder richtet das erste Konto ein. Ergebnis: ``self.benutzer``."""

    def __init__(self, verwaltung: BenutzerVerwaltung, *, einrichten: bool = False, logo: Path | None = None):
        super().__init__()
        self._verwaltung = verwaltung
        self._einrichten = einrichten
        self.benutzer: Benutzer | None = None
        flaeche, karte = _farben()
        self.title("DLife – Besitzerkonto einrichten" if einrichten else "DLife – Anmelden")
        self.geometry("460x630" if einrichten else "460x520")
        self.resizable(False, False)
        self.configure(fg_color=flaeche)
        symbol = Path(__file__).resolve().parents[1] / "Assets" / "DLife.ico"     # E41: Programmsymbol
        if symbol.exists():
            try:
                self.iconbitmap(str(symbol))
            except Exception:
                pass

        if logo is not None and logo.exists():
            try:
                from PIL import Image
                with Image.open(logo) as bild:
                    bild = bild.copy()
                bild.thumbnail((120, 120))
                self._logo = ctk.CTkImage(light_image=bild, dark_image=bild, size=bild.size)
                ctk.CTkLabel(self, image=self._logo, text="").pack(pady=(18, 0))
            except Exception:
                pass
        ctk.CTkLabel(self, text="DLife", text_color="black", font=theme.schrift(theme.GROESSE_SEITENTITEL, True)).pack(pady=(8, 0))
        ctk.CTkLabel(self, text="Dive in your Life", text_color="black", font=theme.schrift(theme.GROESSE_TEXT)).pack()

        feld = ctk.CTkFrame(self, fg_color=karte, corner_radius=theme.RADIUS_KARTE)
        feld.pack(fill="x", padx=30, pady=18)
        if einrichten:
            theme.hinweis(
                feld,
                "Lege dein Besitzerkonto an. Es verwaltet DLife auf diesem Rechner und behält alle bisherigen "
                "Daten. Ab dann fragt DLife bei jedem Start nach der Anmeldung.", wraplength=360,
            ).pack(anchor="w", padx=theme.ABSTAND_INNEN, pady=(12, 6))
            self._namensfeld = ctk.CTkEntry(feld, placeholder_text="Benutzername")
        else:
            namen = verwaltung.namen()
            self._namensfeld = ctk.CTkComboBox(feld, values=namen) if namen else ctk.CTkEntry(feld, placeholder_text="Benutzername")
            if namen:
                self._namensfeld.set(namen[0])
        _beschriften(feld, "Benutzername", 12 if not einrichten else 4)
        self._namensfeld.pack(fill="x", padx=theme.ABSTAND_INNEN, pady=(2, 6))
        self._passwort = ctk.CTkEntry(feld, show="•", placeholder_text="Passwort")
        _beschriften(feld, "Passwort")
        self._passwort.pack(fill="x", padx=theme.ABSTAND_INNEN, pady=(2, 6))
        self._wiederholung = None
        if einrichten:
            self._wiederholung = ctk.CTkEntry(feld, show="•", placeholder_text="Passwort wiederholen")
            _beschriften(feld, "Passwort wiederholen")
            self._wiederholung.pack(fill="x", padx=theme.ABSTAND_INNEN, pady=(2, 6))
            theme.hinweis(feld, f"Mindestens {MIN_LAENGE} Zeichen. Es gibt keine Passwort-Wiederherstellung per E-Mail – "
                                "ein vergessenes Besitzer-Passwort lässt sich nicht zurückholen.", wraplength=360).pack(
                anchor="w", padx=theme.ABSTAND_INNEN, pady=(0, 4))
        self._status = theme.StatusZeile(feld)
        self._status.configure(wraplength=360)
        self._status.pack(anchor="w", padx=theme.ABSTAND_INNEN, pady=(2, 4))
        self._knopf = theme.knopf(feld, "Konto anlegen" if einrichten else "Anmelden", self._bestaetigen, breite=200)
        self._knopf.pack(pady=(4, 14))

        ctk.CTkLabel(self, text=f"Version {__version__}", text_color="black", font=theme.schrift(theme.GROESSE_HINWEIS)).pack(side="bottom", pady=8)
        self.bind("<Return>", lambda _e: self._bestaetigen())
        self.after(100, self._passwort.focus_set if not einrichten else self._namensfeld.focus_set)

    def _bestaetigen(self) -> None:
        name, passwort = self._namensfeld.get().strip(), self._passwort.get()
        self._knopf.configure(state="disabled")
        self._status.zeige("Prüfe …", "laedt")
        self.update_idletasks()
        try:
            if self._einrichten:
                if passwort != self._wiederholung.get():
                    raise BenutzerFehler("Die beiden Passwörter stimmen nicht überein.")
                self.benutzer = self._verwaltung.ersteinrichtung(name, passwort)
            else:
                self.benutzer = self._verwaltung.anmelden(name, passwort)
        except ValueError as exc:                 # BenutzerFehler und PasswortRegelFehler
            self._status.zeige(str(exc), "fehler")
            self._passwort.delete(0, "end")
            if self._wiederholung is not None:
                self._wiederholung.delete(0, "end")
            self._knopf.configure(state="normal")
            return
        self.destroy()


def _beschriften(feld, text: str, oben: int = 4, *, abstand: int | None = None) -> None:
    """Sichtbare Beschriftung über einem Eingabefeld: Der Platzhalter verschwindet, sobald das Feld den Fokus hat
    (Abnahmetest B8 – Konto- und Passwortfeld wirkten unbeschriftet)."""
    theme.hinweis(feld, text).pack(anchor="w", padx=theme.ABSTAND_INNEN if abstand is None else abstand, pady=(oben, 0))


def passwort_dialog(eltern, titel: str, felder: list[str], pruefen: Callable[[list[str]], None], *,
                    knopf: str = "Speichern") -> bool:
    """Kleiner modaler Dialog mit verdeckten Feldern. ``pruefen`` wirft ValueError mit Nutzertext."""
    fenster = ctk.CTkToplevel(eltern)
    fenster.title(titel)
    theme.ueber_fenster(fenster, eltern, 420, 150 + 70 * len(felder))   # Abnahmetest B6: mittig über DLife
    fenster.resizable(False, False)
    fenster.transient(eltern)
    eingaben = []
    for beschriftung in felder:
        _beschriften(fenster, beschriftung, 14 if not eingaben else 8, abstand=20)
        eingabe = ctk.CTkEntry(fenster, show="•", placeholder_text=beschriftung)
        eingabe.pack(fill="x", padx=20, pady=(2, 0))
        eingaben.append(eingabe)
    status = ctk.CTkLabel(fenster, text="", wraplength=380, justify="left", font=theme.schrift(theme.GROESSE_HINWEIS))
    status.pack(anchor="w", padx=20, pady=6)
    ergebnis = {"ok": False}

    def bestaetigen() -> None:
        try:
            pruefen([eingabe.get() for eingabe in eingaben])
        except (ValueError, PermissionError) as exc:
            status.configure(text=f"✗ {exc}")
            return
        ergebnis["ok"] = True
        fenster.destroy()

    theme.knopf(fenster, knopf, bestaetigen, breite=140).pack(pady=(0, 14))
    fenster.bind("<Return>", lambda _e: bestaetigen())
    fenster.after(150, lambda: (fenster.grab_set(), eingaben[0].focus_set()))
    eltern.wait_window(fenster)
    return ergebnis["ok"]
