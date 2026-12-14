"""Bereich „Passwörter“ – Passwortmanager (Arbeitsauftrag E34, Paket E, 11.12.2026).

Drei Zustände: einrichten (Master-Passwort festlegen; Hinweis: keine Wiederherstellung) · gesperrt (Master-Passwort
eingeben; ab dem 3. Fehlversuch wachsende Wartezeit) · entsperrt (Suche, Liste, Eintrag mit Titel, Benutzername,
Passwort, Webseite, Notiz; Passwort anzeigen, kopieren, erzeugen). Kopierte Passwörter verschwinden nach 30 Sekunden
aus der Zwischenablage (nur wenn dort noch dasselbe steht) und beim Sperren. Auto-Sperre nach 5 Minuten ohne
Tätigkeit. Master-Passwort ändern, verschlüsselte Sicherung speichern und wiederherstellen.

``TresorAuswahl`` lässt andere Bereiche (z. B. das Mailkonto) einen Eintrag übernehmen – nur nachdem der Nutzer
selbst entsperrt hat. Jarvis hat keinen Zugriff. Logik und Kryptografie: ``src.infrastructure.security.tresor``.
"""
from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from src.infrastructure.security.tresor import (
    Eintrag,
    Tresor,
    TresorFehler,
    master_pruefen,
    passwort_erzeugen,
    staerke,
)
from ui import theme
from ui.hintergrund import Hintergrund

KOPIE_SEKUNDEN = 30
PRUEF_INTERVALL_MS = 10_000
_FELDER = (("titel", "Titel"), ("benutzer", "Benutzername"), ("passwort", "Passwort"), ("url", "Webseite"))


def _fehlertext(exc: Exception) -> str:
    return str(exc) if isinstance(exc, TresorFehler) else f"Unerwarteter Fehler ({type(exc).__name__})."


class Zwischenablage:
    """Kopiert Geheimnisse und löscht sie wieder – aber nur, wenn noch genau dasselbe in der Zwischenablage steht."""

    def __init__(self, widget: tk.Misc, sekunden: int = KOPIE_SEKUNDEN):
        self._widget, self._sekunden = widget, sekunden
        self._wert: str | None = None
        self._auftrag: str | None = None

    def kopieren(self, wert: str) -> None:
        self._widget.clipboard_clear()
        self._widget.clipboard_append(wert)
        self._wert = wert
        if self._auftrag is not None:
            with contextlib.suppress(tk.TclError):
                self._widget.after_cancel(self._auftrag)
        self._auftrag = self._widget.after(self._sekunden * 1000, self.leeren)

    def leeren(self) -> None:
        self._auftrag = None
        if self._wert is None:
            return
        with contextlib.suppress(tk.TclError):
            if self._widget.clipboard_get() == self._wert:
                self._widget.clipboard_clear()
        self._wert = None


def _passwortfeld(rahmen, zeile: int, titel: str, breite: int = 320) -> ctk.CTkEntry:
    theme.text(rahmen, titel).grid(row=zeile, column=0, sticky="w", pady=3)
    feld = ctk.CTkEntry(rahmen, show="•", width=breite)
    feld.grid(row=zeile, column=1, sticky="w", padx=10, pady=3)
    return feld


def _fehlerzeile(rahmen, zeile: int) -> ctk.CTkLabel:
    label = ctk.CTkLabel(rahmen, text="", text_color=theme.FARBE_FEHLER, justify="left", anchor="w", wraplength=520)
    label.grid(row=zeile, column=0, columnspan=3, sticky="w", pady=(2, 0))
    return label


class PasswortManagerAnsicht(ctk.CTkFrame):
    def __init__(self, master, *, tresor: Tresor, farbe_karte: str, farbe_hintergrund: str = "transparent"):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0)
        self.tresor = tresor
        self._farbe_karte = farbe_karte
        self._arbeiter = Hintergrund(self)
        self.zwischenablage = Zwischenablage(self)
        self.passwort_abfragen: Callable[[str], str | None] = self._passwort_dialog     # in Tests austauschbar
        self._auswahl: str | None = None
        self._zeilen: dict[str, ctk.CTkButton] = {}
        self._war_entsperrt = False
        self.fehler: ctk.CTkLabel | None = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=(15, 4))
        kopf.grid_columnconfigure(1, weight=1)
        theme.seitentitel(kopf, "Passwörter").grid(row=0, column=0, sticky="w", padx=(0, 20))
        self.status = theme.StatusZeile(kopf)
        self.status.grid(row=0, column=1, sticky="w")
        self.inhalt = ctk.CTkFrame(self, fg_color="transparent")
        self.inhalt.grid(row=1, column=0, sticky="nsew", padx=theme.RAND_SEITE, pady=(4, 15))
        self.inhalt.grid_columnconfigure(0, weight=1)
        self.inhalt.grid_rowconfigure(0, weight=1)
        self.neu_aufbauen()
        self.after(PRUEF_INTERVALL_MS, self._sperre_pruefen)

    # ------------------------------------------------------------------ Zustände
    def neu_aufbauen(self) -> None:
        for kind in self.inhalt.winfo_children():
            kind.destroy()
        self.fehler = None
        self._zeilen = {}
        self._war_entsperrt = self.tresor.entsperrt
        rahmen = ctk.CTkFrame(self.inhalt, fg_color="transparent")
        rahmen.grid(row=0, column=0, sticky="nsew")
        if not self.tresor.vorhanden:
            self._einrichten_bauen(rahmen)
        elif not self._war_entsperrt:
            self._entsperren_bauen(rahmen)
        else:
            self._tresor_bauen(rahmen)
        theme.nachfaerben(self.inhalt)
        if self.fehler is not None:
            self.fehler.configure(text_color=theme.FARBE_FEHLER)

    def _fehler_zeigen(self, text: str) -> None:
        if self.fehler is not None and self.fehler.winfo_exists():
            self.fehler.configure(text=text)
        self.status.zeige(text, "fehler")

    def _im_hintergrund(self, arbeit: Callable[[], Any], danach: Callable[[Any], None], text: str,
                        bei_fehler: Callable[[Exception], None] | None = None) -> None:
        if self._arbeiter.beschaeftigt:
            return
        self.status.zeige(text, "laedt")
        self._arbeiter.starten(arbeit, danach, bei_fehler or (lambda exc: self._fehler_zeigen(_fehlertext(exc))))

    def _karte(self, rahmen, titel: str, text: str) -> ctk.CTkFrame:
        karte = theme.Karte(rahmen, titel, text, farbe=self._farbe_karte)
        karte.grid(row=0, column=0, sticky="new")
        rahmen.grid_columnconfigure(0, weight=1)
        karte.inhalt.grid_columnconfigure(2, weight=1)
        return karte.inhalt

    def _einrichten_bauen(self, rahmen) -> None:
        r = self._karte(rahmen, "Passwortmanager einrichten",
                        "Ein Master-Passwort schützt alle Einträge (AES-256-GCM, Schlüssel per Argon2id). Es gibt keine "
                        "Wiederherstellung: Wer das Master-Passwort vergisst, kann den Tresor nicht mehr öffnen – am besten "
                        "ein langer Satz aus mehreren Wörtern, den du dir gut merken kannst.")
        self.master_feld = _passwortfeld(r, 0, "Master-Passwort")
        self.wiederholen_feld = _passwortfeld(r, 1, "Wiederholen")
        self.staerke_label = theme.hinweis(r, "Stärke: " + staerke(""))
        self.staerke_label.grid(row=2, column=1, sticky="w", padx=10)
        self.master_feld.bind("<KeyRelease>", lambda _e: self.staerke_label.configure(
            text="Stärke: " + staerke(self.master_feld.get())))
        self.wiederholen_feld.bind("<Return>", lambda _e: self.anlegen())
        self.fehler = _fehlerzeile(r, 3)
        knoepfe = ctk.CTkFrame(r, fg_color="transparent")
        knoepfe.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        theme.knopf(knoepfe, "Tresor anlegen", self.anlegen, breite=150).pack(side="left")
        theme.knopf(knoepfe, "Sicherung wiederherstellen …", self.sicherung_wiederherstellen, breite=220).pack(side="left", padx=8)
        self.status.zeige("Noch kein Tresor – lege ein Master-Passwort fest.")
        self.after(150, lambda: self._fokus(self.master_feld))

    def _entsperren_bauen(self, rahmen) -> None:
        r = self._karte(rahmen, "Tresor gesperrt",
                        "Gib dein Master-Passwort ein. Nach 5 Minuten ohne Tätigkeit sperrt sich der Tresor von selbst.")
        self.master_feld = _passwortfeld(r, 0, "Master-Passwort")
        self.master_feld.bind("<Return>", lambda _e: self.entsperren())
        self.fehler = _fehlerzeile(r, 1)
        theme.knopf(r, "Entsperren", self.entsperren, breite=150).grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.after(150, lambda: self._fokus(self.master_feld))

    @staticmethod
    def _fokus(feld) -> None:
        with contextlib.suppress(tk.TclError):
            feld.focus_set()

    # ------------------------------------------------------------------ Anlegen, Entsperren, Sperren
    def anlegen(self) -> None:
        master, wiederholt = self.master_feld.get(), self.wiederholen_feld.get()
        if master != wiederholt:
            self._fehler_zeigen("Die beiden Eingaben stimmen nicht überein.")
            return
        try:
            master_pruefen(master)
        except TresorFehler as exc:
            self._fehler_zeigen(str(exc))
            return
        self._im_hintergrund(lambda: self.tresor.anlegen(master),
                             lambda _e: self._fertig("Tresor angelegt und entsperrt."), "Lege den Tresor an …")

    def entsperren(self) -> None:
        master = self.master_feld.get()
        if not master:
            self._fehler_zeigen("Bitte das Master-Passwort eingeben.")
            return

        def fehlgeschlagen(exc: Exception) -> None:
            with contextlib.suppress(tk.TclError):
                self.master_feld.delete(0, "end")
            self._fehler_zeigen(_fehlertext(exc))
        self._im_hintergrund(lambda: self.tresor.entsperren(master), lambda _e: self._fertig("Entsperrt."),
                             "Entsperre …", fehlgeschlagen)

    def _fertig(self, meldung: str) -> None:
        self.neu_aufbauen()
        self.status.zeige(meldung, "ok")

    def sperren(self, meldung: str = "Gesperrt.") -> None:
        self.tresor.sperren()
        self.zwischenablage.leeren()
        self._auswahl = None
        self.neu_aufbauen()
        self.status.zeige(meldung, "ok")

    def _sperre_pruefen(self) -> None:
        try:
            if self._war_entsperrt and not self.tresor.entsperrt:
                self.sperren("Automatisch gesperrt – 5 Minuten ohne Tätigkeit.")
            elif not self._war_entsperrt and self.tresor.entsperrt and not self._arbeiter.beschaeftigt:
                self._fertig("Entsperrt (im Dialog „Aus Passwortmanager …“).")      # anderswo entsperrt
        finally:
            with contextlib.suppress(tk.TclError):
                self.after(PRUEF_INTERVALL_MS, self._sperre_pruefen)

    # ------------------------------------------------------------------ Tresor-Ansicht
    def _tresor_bauen(self, rahmen) -> None:
        rahmen.grid_columnconfigure(0, weight=2, uniform="tresor")
        rahmen.grid_columnconfigure(1, weight=3, uniform="tresor")
        rahmen.grid_rowconfigure(1, weight=1)
        leiste = ctk.CTkFrame(rahmen, fg_color=self._farbe_karte, corner_radius=theme.RADIUS_KARTE)
        leiste.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        leiste.grid_columnconfigure(0, weight=1)
        self.suche = ctk.CTkEntry(leiste, placeholder_text="Suchen: Titel, Benutzername, Webseite …")
        self.suche.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        self.suche.bind("<KeyRelease>", lambda _e: (self.tresor.aktiv(), self._liste_zeichnen()))
        theme.knopf(leiste, "+ Neuer Eintrag", self.neuer_eintrag, breite=130).grid(row=0, column=1, padx=4)
        theme.knopf(leiste, "Sperren", self.sperren, breite=90).grid(row=0, column=2, padx=(4, 10))

        links = ctk.CTkFrame(rahmen, fg_color=self._farbe_karte, corner_radius=theme.RADIUS_KARTE)
        links.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        links.grid_columnconfigure(0, weight=1)
        links.grid_rowconfigure(0, weight=1)
        self.liste = ctk.CTkScrollableFrame(links, fg_color="transparent")
        self.liste.grid(row=0, column=0, sticky="nsew", padx=4, pady=6)
        self.liste.grid_columnconfigure(0, weight=1)
        verwaltung = ctk.CTkFrame(links, fg_color="transparent")
        verwaltung.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        for text, befehl in (("Master-Passwort ändern …", self.master_aendern), ("Sicherung speichern …", self.sicherung_speichern),
                             ("Sicherung wiederherstellen …", self.sicherung_wiederherstellen)):
            theme.knopf(verwaltung, text, befehl, breite=220).pack(anchor="w", pady=2)

        d = ctk.CTkFrame(rahmen, fg_color=self._farbe_karte, corner_radius=theme.RADIUS_KARTE)
        d.grid(row=1, column=1, sticky="nsew")
        d.grid_columnconfigure(1, weight=1)
        d.grid_rowconfigure(6, weight=1)
        self.felder: dict[str, ctk.CTkEntry] = {}
        for zeile, (name, titel) in zip((0, 1, 2, 4), _FELDER):
            theme.text(d, titel).grid(row=zeile, column=0, sticky="w", padx=(12, 6), pady=4)
            feld = ctk.CTkEntry(d, show="•" if name == "passwort" else "")
            feld.grid(row=zeile, column=1, sticky="ew", padx=(0, 6), pady=4)
            feld.bind("<KeyRelease>", lambda _e: self.tresor.aktiv())
            self.felder[name] = feld
        theme.knopf(d, "Kopieren", self.benutzer_kopieren, breite=90).grid(row=1, column=2, padx=(0, 12))
        pw = ctk.CTkFrame(d, fg_color="transparent")
        pw.grid(row=3, column=1, columnspan=2, sticky="w")
        self.anzeigen_knopf = theme.knopf(pw, "Anzeigen", self.anzeigen_umschalten, breite=90)
        self.anzeigen_knopf.pack(side="left", padx=(0, 4))
        theme.knopf(pw, "Kopieren", self.passwort_kopieren, breite=90).pack(side="left", padx=4)
        theme.knopf(pw, "Erzeugen", self.erzeugen, breite=90).pack(side="left", padx=4)
        theme.text(d, "Notiz").grid(row=5, column=0, sticky="nw", padx=(12, 6), pady=4)
        self.notiz = ctk.CTkTextbox(d, height=120, wrap="word")
        self.notiz.grid(row=6, column=0, columnspan=3, sticky="nsew", padx=12, pady=(0, 6))
        self.notiz.bind("<KeyRelease>", lambda _e: self.tresor.aktiv())
        self.fehler = _fehlerzeile(d, 7)
        self.fehler.grid_configure(padx=12)
        knoepfe = ctk.CTkFrame(d, fg_color="transparent")
        knoepfe.grid(row=8, column=0, columnspan=3, sticky="ew", padx=12, pady=(4, 6))
        theme.knopf(knoepfe, "Speichern", self.speichern, breite=110).pack(side="left")
        self.loeschen_knopf = theme.gefahr_knopf(knoepfe, "Löschen", self.loeschen, breite=100)
        self.loeschen_knopf.pack(side="right")
        self.meta = theme.hinweis(d, "")
        self.meta.grid(row=9, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 10))
        self._liste_zeichnen()
        if self._auswahl and self._auswahl in {e.id for e in self.tresor.eintraege()}:
            self._eintrag_zeigen(self.tresor.eintrag(self._auswahl))
        else:
            self._formular_leeren()

    def _liste_zeichnen(self) -> None:
        for kind in self.liste.winfo_children():
            kind.destroy()
        self._zeilen = {}
        eintraege = self.tresor.eintraege(self.suche.get())
        if not eintraege:
            leer = "Nichts gefunden." if self.suche.get().strip() else "Noch keine Einträge – „+ Neuer Eintrag“."
            theme.hinweis(self.liste, leer).grid(row=0, column=0, sticky="w", padx=8, pady=8)
        hover = theme.palette.feld if theme.palette.gesetzt else None
        for zeile, e in enumerate(eintraege):
            knopf = ctk.CTkButton(self.liste, text=f"{e.titel}\n{e.benutzer or '–'}", anchor="w", height=44, corner_radius=8,
                                  fg_color="transparent", command=lambda i=e.id: self.auswaehlen(i),
                                  **({"hover_color": hover} if hover else {}))
            knopf.grid(row=zeile, column=0, sticky="ew", padx=2, pady=1)
            self._zeilen[e.id] = knopf
        theme.nachfaerben(self.liste)
        self._auswahl_markieren()

    def _auswahl_markieren(self) -> None:
        gewaehlt = theme.palette.knopf if theme.palette.gesetzt else ("gray75", "gray30")
        for eintrag_id, knopf in self._zeilen.items():
            knopf.configure(fg_color=gewaehlt if eintrag_id == self._auswahl else "transparent")

    # ------------------------------------------------------------------ Formular
    def _formular_werte(self) -> dict[str, str]:
        werte = {name: feld.get() for name, feld in self.felder.items()}
        werte["notiz"] = self.notiz.get("1.0", "end").rstrip("\n")
        return werte

    def _vorlage(self) -> dict[str, str]:
        if self._auswahl is None:
            return {"titel": "", "benutzer": "", "passwort": "", "url": "", "notiz": ""}
        e = self.tresor.eintrag(self._auswahl)
        return {"titel": e.titel, "benutzer": e.benutzer, "passwort": e.passwort, "url": e.url, "notiz": e.notiz}

    def ungespeichert(self) -> bool:
        try:
            return self._formular_werte() != self._vorlage()
        except TresorFehler:
            return False

    def _verwerfen_ok(self) -> bool:
        return not self.ungespeichert() or messagebox.askyesno(
            "Änderungen verwerfen", "Der Eintrag hat ungespeicherte Änderungen. Verwerfen?", parent=self)

    def _formular_setzen(self, werte: dict[str, str]) -> None:
        for name, feld in self.felder.items():
            feld.delete(0, "end")
            feld.insert(0, werte.get(name, ""))
        self.notiz.delete("1.0", "end")
        self.notiz.insert("1.0", werte.get("notiz", ""))
        self.felder["passwort"].configure(show="•")
        self.anzeigen_knopf.configure(text="Anzeigen")
        if self.fehler is not None:
            self.fehler.configure(text="")

    def _formular_leeren(self) -> None:
        self._auswahl = None
        self._formular_setzen({})
        self.loeschen_knopf.configure(state="disabled")
        self.meta.configure(text="Neuer Eintrag – Titel ist Pflicht, alles andere freiwillig.")
        self._auswahl_markieren()

    def _eintrag_zeigen(self, e: Eintrag) -> None:
        self._auswahl = e.id
        self._formular_setzen({"titel": e.titel, "benutzer": e.benutzer, "passwort": e.passwort, "url": e.url,
                               "notiz": e.notiz})
        self.loeschen_knopf.configure(state="normal")
        self.meta.configure(text=f"Angelegt {e.erstellt[:16].replace('T', ' ')} · geändert {e.geaendert[:16].replace('T', ' ')}")
        self._auswahl_markieren()

    def auswaehlen(self, eintrag_id: str) -> None:
        self.tresor.aktiv()
        if eintrag_id == self._auswahl or not self._verwerfen_ok():
            return
        try:
            self._eintrag_zeigen(self.tresor.eintrag(eintrag_id))
        except TresorFehler as exc:
            self._gesperrt_oder_fehler(exc)

    def neuer_eintrag(self) -> None:
        self.tresor.aktiv()
        if self._verwerfen_ok():
            self._formular_leeren()
            self._fokus(self.felder["titel"])

    def _gesperrt_oder_fehler(self, exc: TresorFehler) -> None:
        if not self.tresor.entsperrt:
            self.sperren("Automatisch gesperrt – bitte neu entsperren.")
        else:
            self._fehler_zeigen(str(exc))

    def speichern(self) -> bool:
        werte = self._formular_werte()
        try:
            if self._auswahl is None:
                e = self.tresor.hinzufuegen(**werte)
            else:
                e = self.tresor.aendern(self._auswahl, **werte)
        except TresorFehler as exc:
            self._gesperrt_oder_fehler(exc)
            return False
        self._auswahl = e.id
        self._liste_zeichnen()
        self._eintrag_zeigen(e)
        self.status.zeige(f"„{e.titel}“ gespeichert.", "ok")
        return True

    def loeschen(self) -> None:
        if self._auswahl is None:
            return
        try:
            titel = self.tresor.eintrag(self._auswahl).titel
            if not messagebox.askyesno("Eintrag löschen", f"„{titel}“ endgültig löschen?\n\nDas lässt sich nicht "
                                       "rückgängig machen (nur über eine gespeicherte Sicherung).", parent=self):
                return
            self.tresor.loeschen(self._auswahl)
        except TresorFehler as exc:
            self._gesperrt_oder_fehler(exc)
            return
        self._formular_leeren()
        self._liste_zeichnen()
        self.status.zeige(f"„{titel}“ gelöscht.", "ok")

    def anzeigen_umschalten(self) -> None:
        self.tresor.aktiv()
        sichtbar = self.felder["passwort"].cget("show") == ""
        self.felder["passwort"].configure(show="•" if sichtbar else "")
        self.anzeigen_knopf.configure(text="Anzeigen" if sichtbar else "Verbergen")

    def passwort_kopieren(self) -> None:
        self.tresor.aktiv()
        wert = self.felder["passwort"].get()
        if not wert:
            self.status.zeige("Kein Passwort zum Kopieren.", "warnung")
            return
        self.zwischenablage.kopieren(wert)
        self.status.zeige(f"Passwort kopiert – in {KOPIE_SEKUNDEN} Sekunden wird es aus der Zwischenablage gelöscht.", "ok")

    def benutzer_kopieren(self) -> None:
        self.tresor.aktiv()
        wert = self.felder["benutzer"].get()
        if wert:
            self.zwischenablage.kopieren(wert)
            self.status.zeige("Benutzername kopiert.", "ok")

    def erzeugen(self) -> None:
        self.tresor.aktiv()
        feld = self.felder["passwort"]
        if feld.get() and not messagebox.askyesno("Passwort erzeugen", "Das vorhandene Passwort ersetzen?", parent=self):
            return
        feld.delete(0, "end")
        feld.insert(0, passwort_erzeugen(20))
        feld.configure(show="")
        self.anzeigen_knopf.configure(text="Verbergen")
        self.status.zeige("Neues Passwort (20 Zeichen) erzeugt – „Speichern“ nicht vergessen.", "ok")

    # ------------------------------------------------------------------ Verwaltung
    def master_aendern(self) -> MasterAendernFenster:
        self.tresor.aktiv()
        return MasterAendernFenster(self)

    def sicherung_speichern(self) -> None:
        self.tresor.aktiv()
        ziel = filedialog.asksaveasfilename(
            parent=self, title="Verschlüsselte Sicherung speichern", defaultextension=".json",
            initialfile=f"DLive-Tresor-Sicherung-{date.today():%Y-%m-%d}.json", filetypes=[("DLive-Tresor", "*.json")])
        if not ziel:
            return
        try:
            pfad = self.tresor.exportieren(Path(ziel))
        except TresorFehler as exc:
            self._gesperrt_oder_fehler(exc)
            return
        self.status.zeige(f"Sicherung gespeichert: {pfad} (verschlüsselt – zum Öffnen braucht es das Master-Passwort).", "ok")

    def sicherung_wiederherstellen(self) -> None:
        quelle = filedialog.askopenfilename(parent=self, title="Sicherung wiederherstellen",
                                            filetypes=[("DLive-Tresor", "*.json"), ("Alle Dateien", "*.*")])
        if not quelle:
            return
        master = self.passwort_abfragen("Master-Passwort der Sicherung")
        if not master:
            return
        if self.tresor.vorhanden and not messagebox.askyesno(
                "Sicherung wiederherstellen", "Der aktuelle Tresor wird durch die Sicherung ersetzt. Die bisherige Fassung "
                "bleibt als „tresor.json.bak“ – aber nur bis zur nächsten Änderung.\n\nFortfahren?", parent=self):
            return
        self._im_hintergrund(lambda: self.tresor.importieren(Path(quelle), master),
                             lambda anzahl: self._fertig(f"Sicherung wiederhergestellt: {anzahl} Einträge."),
                             "Stelle die Sicherung wieder her …")

    def _passwort_dialog(self, titel: str) -> str | None:
        fenster = ctk.CTkToplevel(self)
        fenster.title(titel)
        fenster.geometry("400x150")
        ergebnis: dict[str, str | None] = {"wert": None}
        theme.text(fenster, titel).pack(anchor="w", padx=14, pady=(14, 4))
        feld = ctk.CTkEntry(fenster, show="•", width=360)
        feld.pack(padx=14)

        def ok(_e: Any = None) -> None:
            ergebnis["wert"] = feld.get()
            fenster.destroy()
        knoepfe = ctk.CTkFrame(fenster, fg_color="transparent")
        knoepfe.pack(anchor="e", padx=14, pady=12)
        theme.knopf(knoepfe, "OK", ok, breite=90).pack(side="left", padx=4)
        theme.knopf(knoepfe, "Abbrechen", fenster.destroy, breite=90).pack(side="left")
        feld.bind("<Return>", ok)
        theme.nachfaerben(fenster)
        fenster.after(150, lambda: (fenster.lift(), self._fokus(feld)))
        self.wait_window(fenster)
        return ergebnis["wert"]


class MasterAendernFenster(ctk.CTkToplevel):
    def __init__(self, ansicht: PasswortManagerAnsicht):
        super().__init__(ansicht)
        self.title("Master-Passwort ändern")
        self.geometry("560x260")
        self._ansicht = ansicht
        rahmen = ctk.CTkFrame(self, fg_color="transparent")
        rahmen.pack(fill="both", expand=True, padx=14, pady=14)
        self.alt = _passwortfeld(rahmen, 0, "Bisheriges Master-Passwort")
        self.neu = _passwortfeld(rahmen, 1, "Neues Master-Passwort")
        self.wiederholen = _passwortfeld(rahmen, 2, "Neues wiederholen")
        self.staerke_label = theme.hinweis(rahmen, "Stärke: " + staerke(""))
        self.staerke_label.grid(row=3, column=1, sticky="w", padx=10)
        self.neu.bind("<KeyRelease>", lambda _e: self.staerke_label.configure(text="Stärke: " + staerke(self.neu.get())))
        self.fehler = _fehlerzeile(rahmen, 4)
        knoepfe = ctk.CTkFrame(rahmen, fg_color="transparent")
        knoepfe.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.aendern_knopf = theme.knopf(knoepfe, "Ändern", self.aendern, breite=110)
        self.aendern_knopf.pack(side="left")
        theme.knopf(knoepfe, "Abbrechen", self.destroy, breite=100).pack(side="left", padx=8)
        theme.nachfaerben(self)
        self.fehler.configure(text_color=theme.FARBE_FEHLER)
        self.after(150, lambda: (self.lift(), PasswortManagerAnsicht._fokus(self.alt)))

    def aendern(self) -> bool:
        alt, neu = self.alt.get(), self.neu.get()
        if neu != self.wiederholen.get():
            self.fehler.configure(text="Die beiden neuen Eingaben stimmen nicht überein.")
            return False
        try:
            master_pruefen(neu)
        except TresorFehler as exc:
            self.fehler.configure(text=str(exc))
            return False
        self.aendern_knopf.configure(state="disabled")

        def fertig(_e: Any) -> None:
            self._ansicht.status.zeige("Master-Passwort geändert – neu verschlüsselt, alte Kopien helfen nicht weiter.", "ok")
            with contextlib.suppress(tk.TclError):
                self.destroy()

        def fehlgeschlagen(exc: Exception) -> None:
            with contextlib.suppress(tk.TclError):
                self.aendern_knopf.configure(state="normal")
                self.fehler.configure(text=_fehlertext(exc))
        self._ansicht._im_hintergrund(lambda: self._ansicht.tresor.master_aendern(alt, neu), fertig,
                                      "Verschlüssle neu …", fehlgeschlagen)
        return True


class TresorAuswahl(ctk.CTkToplevel):
    """Eintrag für einen anderen Bereich übernehmen (z. B. das Mailkonto). Ist der Tresor gesperrt, entsperrt ihn
    zuerst der Nutzer selbst; übergeben wird nur der gewählte Eintrag."""

    def __init__(self, master, tresor: Tresor, uebernehmen: Callable[[Eintrag], None], *, zweck: str = ""):
        super().__init__(master)
        self.title("Aus dem Passwortmanager")
        self.geometry("480x500")
        self.tresor, self._uebernehmen = tresor, uebernehmen
        self._arbeiter = Hintergrund(self)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        theme.hinweis(self, zweck or "Eintrag wählen – Benutzername und Passwort werden übernommen.").grid(
            row=0, column=0, sticky="w", padx=14, pady=(14, 4))
        self.status = theme.StatusZeile(self)
        self.status.grid(row=1, column=0, sticky="w", padx=14)
        self.rahmen = ctk.CTkFrame(self, fg_color="transparent")
        self.rahmen.grid(row=2, column=0, sticky="nsew", padx=10, pady=10)
        self.rahmen.grid_columnconfigure(0, weight=1)
        self.rahmen.grid_rowconfigure(1, weight=1)
        self.zeilen: dict[str, ctk.CTkButton] = {}
        self._aufbauen()
        self.after(150, self.lift)

    def _aufbauen(self) -> None:
        for kind in self.rahmen.winfo_children():
            kind.destroy()
        self.zeilen = {}
        if not self.tresor.vorhanden:
            self.status.zeige("Noch kein Passwortmanager eingerichtet – Bereich „Passwörter“ in der Seitenleiste.", "warnung")
        elif not self.tresor.entsperrt:
            self.status.zeige("Der Tresor ist gesperrt.", "neutral")
            zeile = ctk.CTkFrame(self.rahmen, fg_color="transparent")
            zeile.grid(row=0, column=0, sticky="w")
            self.master_feld = _passwortfeld(zeile, 0, "Master-Passwort", breite=240)
            self.master_feld.bind("<Return>", lambda _e: self.entsperren())
            theme.knopf(zeile, "Entsperren", self.entsperren, breite=100).grid(row=0, column=2)
            self.after(200, lambda: PasswortManagerAnsicht._fokus(self.master_feld))
        else:
            self.status.zeige("Eintrag anklicken, um ihn zu übernehmen.", "neutral")
            self.suche = ctk.CTkEntry(self.rahmen, placeholder_text="Suchen …")
            self.suche.grid(row=0, column=0, sticky="ew", pady=(0, 6))
            self.suche.bind("<KeyRelease>", lambda _e: self._liste())
            self.liste = ctk.CTkScrollableFrame(self.rahmen, fg_color="transparent")
            self.liste.grid(row=1, column=0, sticky="nsew")
            self.liste.grid_columnconfigure(0, weight=1)
            self._liste()
        theme.nachfaerben(self)

    def _liste(self) -> None:
        for kind in self.liste.winfo_children():
            kind.destroy()
        self.zeilen = {}
        for zeile, e in enumerate(self.tresor.eintraege(self.suche.get())):
            knopf = theme.knopf(self.liste, f"{e.titel}  ·  {e.benutzer or '–'}", lambda i=e.id: self.waehlen(i),
                                breite=400, anchor="w")
            knopf.grid(row=zeile, column=0, sticky="ew", pady=2)
            self.zeilen[e.id] = knopf
        if not self.zeilen:
            theme.hinweis(self.liste, "Keine passenden Einträge.").grid(row=0, column=0, sticky="w", pady=6)
        theme.nachfaerben(self.liste)

    def entsperren(self) -> None:
        master = self.master_feld.get()
        if not master or self._arbeiter.beschaeftigt:
            return
        self.status.zeige("Entsperre …", "laedt")
        self._arbeiter.starten(lambda: self.tresor.entsperren(master), lambda _e: self._aufbauen(),
                               lambda exc: self.status.zeige(_fehlertext(exc), "fehler"))

    def waehlen(self, eintrag_id: str) -> None:
        try:
            eintrag = self.tresor.eintrag(eintrag_id)
        except TresorFehler as exc:
            self.status.zeige(str(exc), "fehler")
            self._aufbauen()
            return
        self._uebernehmen(eintrag)
        self.destroy()
