"""Reiter „Postfach“ im Kommunikationszentrum (Arbeitsauftrag E34, Paket D, 11.12.2026).

Das eigene IMAP-/SMTP-Konto (z. B. web.de) als Mail-Client – vorher gab es dafür nur die „[DLive]“-Befehlsmails.
Aufbau: oben Konto, Statuszeile, „Abrufen“, „Neue E-Mail“, „Konto …“ · links die Ordner · Mitte Suche, Filter,
Sortierung und die Liste (● ungelesen, ★ markiert) · rechts die geöffnete Nachricht mit Antworten, Allen antworten,
Weiterleiten, Gelesen/Ungelesen, Markieren, Archivieren, Löschen und den Anhängen (nur speichern, nie automatisch
öffnen). Netzwerkarbeit läuft im Hintergrund; gesendet, endgültig gelöscht und ein Archivordner angelegt wird nur
nach Rückfrage. Logik: ``mail.postfach``.
"""
from __future__ import annotations

import contextlib
import logging
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from mail.postfach import (
    ARCHIV_NAME,
    Abruf,
    Entwurf,
    Kopf,
    Nachricht,
    Postfach,
    PostfachFehler,
)
from ui import theme
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)
SORTIERUNGEN = ("Neueste zuerst", "Älteste zuerst", "Absender A–Z")
FILTER = ("Alle", "Ungelesen", "Markiert")
SCHRITT = 50                                  # Nachrichten je „Abrufen“ bzw. „Ältere laden“
HOECHSTENS = 200
MAX_ZEILEN = 100                              # mehr Zeilen machen die Liste träge – dann hilft die Suche
GROSSE_ANHAENGE = 20 * 1024 * 1024
EINRICHTUNG = (
    "So richtest du dein Postfach ein:\n\n"
    "1. Oben rechts „Konto …“ wählen.\n"
    "2. E-Mail-Adresse und Passwort (bei Zwei-Faktor-Anmeldung ein Anwendungspasswort) eintragen und "
    "„Geschützt speichern“ – das Passwort liegt verschlüsselt im geschützten Speicher deines Kontos.\n"
    "3. Bei web.de und GMX in den Web-Einstellungen „POP3/IMAP-Abruf“ erlauben.\n"
    "4. Hier „Abrufen“.\n\n"
    "DLive speichert keine Nachrichten auf dem Rechner und lädt keine Bilder aus dem Internet nach."
)


def _zeit(k: Kopf) -> float:
    return k.datum.timestamp() if k.datum else 0.0


def _lokal(datum: datetime) -> datetime:
    return datum.astimezone() if datum.tzinfo else datum


def datum_kurz(datum: datetime | None, jetzt: datetime | None = None) -> str:
    """Heute „14:05“, in diesem Jahr „07.12.“, sonst „07.12.25“."""
    if datum is None:
        return "–"
    lokal, jetzt = _lokal(datum), jetzt or datetime.now()
    if lokal.date() == jetzt.date():
        return lokal.strftime("%H:%M")
    return lokal.strftime("%d.%m." if lokal.year == jetzt.year else "%d.%m.%y")


def datum_lang(datum: datetime | None) -> str:
    return _lokal(datum).strftime("%d.%m.%Y %H:%M") if datum else "–"


def _kuerzen(text: str, laenge: int) -> str:
    return text if len(text) <= laenge else text[: laenge - 1] + "…"


def sortiert_gefiltert(koepfe: list[Kopf], *, suche: str = "", filter_: str = "Alle",
                       sortierung: str = "Neueste zuerst") -> list[Kopf]:
    """Listenlogik ohne GUI: alle Suchwörter in Betreff, Absender oder Empfänger; Filter; Sortierung."""
    woerter = suche.casefold().split()
    auswahl = [k for k in koepfe if all(w in f"{k.betreff} {k.absender} {k.an}".casefold() for w in woerter)
               and (filter_ != "Ungelesen" or not k.gelesen) and (filter_ != "Markiert" or k.markiert)]
    if sortierung == "Älteste zuerst":
        auswahl.sort(key=lambda k: (k.datum is None, _zeit(k)))
    elif sortierung == "Absender A–Z":
        auswahl.sort(key=lambda k: (k.absender_kurz.casefold(), -_zeit(k)))
    else:
        auswahl.sort(key=lambda k: (k.datum is None, -_zeit(k)))
    return auswahl


def zeilentext(k: Kopf) -> str:
    zeichen = ("● " if not k.gelesen else "") + ("★ " if k.markiert else "")
    anhang = "   · Anhang" if k.anhang_vermutet else ""
    return f"{zeichen}{_kuerzen(k.absender_kurz, 40)}{anhang}\n{_kuerzen(k.betreff, 60)}   ·   {datum_kurz(k.datum)}"


def _groesse_text(anzahl_bytes: int) -> str:
    if anzahl_bytes >= 1024 * 1024:
        return f"{anzahl_bytes / 1024 / 1024:.1f} MB".replace(".", ",")
    return f"{max(1, anzahl_bytes // 1024)} KB"


class PostfachAnsicht(ctk.CTkFrame):
    def __init__(self, master, *, config_laden: Callable[[], Any], farbe_karte: str,
                 postfach_fabrik: Callable[[Any], Postfach] | None = None,
                 einrichten: Callable[[], None] | None = None):
        super().__init__(master, fg_color="transparent")
        self._config_laden = config_laden
        self._postfach_fabrik = postfach_fabrik or (lambda config: Postfach(config))
        self.einrichten = einrichten                  # öffnet die Kontoeinrichtung (vom Kommunikationszentrum gesetzt)
        self._postfach: Postfach | None = None
        self._ordner: list = []
        self._ordner_name, self._ordner_rolle = "INBOX", "inbox"
        self._koepfe: list[Kopf] = []
        self._gesamt, self._anzahl = 0, SCHRITT
        self._offen: Nachricht | None = None
        self._zeilen: dict[str, ctk.CTkButton] = {}
        self._suche_auftrag: str | None = None
        self.schon_abgerufen = False
        self._arbeiter = Hintergrund(self)
        self.grid_columnconfigure(1, weight=2, uniform="postfach")
        self.grid_columnconfigure(2, weight=3, uniform="postfach")
        self.grid_rowconfigure(1, weight=1)

        leiste = ctk.CTkFrame(self, fg_color=farbe_karte, corner_radius=theme.RADIUS_KARTE)
        leiste.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        leiste.grid_columnconfigure(1, weight=1)
        self.konto_label = theme.text(leiste, "", fett=True)
        self.konto_label.grid(row=0, column=0, sticky="w", padx=12, pady=10)
        self.status = theme.StatusZeile(leiste)
        self.status.grid(row=0, column=1, sticky="ew", padx=6)
        self.abrufen_knopf = theme.knopf(leiste, "Abrufen", self.abrufen, breite=95)
        self.abrufen_knopf.grid(row=0, column=2, padx=4)
        theme.knopf(leiste, "Neue E-Mail", self.neue_mail, breite=110).grid(row=0, column=3, padx=4)
        theme.knopf(leiste, "Konto …", self._einrichten_klick, breite=85).grid(row=0, column=4, padx=(4, 12))

        self.ordner_liste = ctk.CTkScrollableFrame(self, fg_color=farbe_karte, width=165, corner_radius=theme.RADIUS_KARTE)
        self.ordner_liste.grid(row=1, column=0, sticky="nsew", padx=(0, 8))

        mitte = ctk.CTkFrame(self, fg_color=farbe_karte, corner_radius=theme.RADIUS_KARTE)
        mitte.grid(row=1, column=1, sticky="nsew", padx=(0, 8))
        mitte.grid_columnconfigure(0, weight=1)
        mitte.grid_rowconfigure(2, weight=1)
        self.suche = ctk.CTkEntry(mitte, placeholder_text="Suchen: Betreff, Absender, Empfänger …")
        self.suche.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        self.suche.bind("<KeyRelease>", self._suche_geaendert)
        steuer = ctk.CTkFrame(mitte, fg_color="transparent")
        steuer.grid(row=1, column=0, sticky="ew", padx=8)
        self.filter = ctk.CTkSegmentedButton(steuer, values=list(FILTER), command=lambda _w: self._liste_zeichnen())
        self.filter.set("Alle")
        self.filter.pack(side="left")
        self.sortierung = ctk.CTkOptionMenu(steuer, values=list(SORTIERUNGEN), width=150,
                                            command=lambda _w: self._liste_zeichnen())
        self.sortierung.pack(side="left", padx=8)
        self.liste = ctk.CTkScrollableFrame(mitte, fg_color="transparent")
        self.liste.grid(row=2, column=0, sticky="nsew", padx=4, pady=6)
        self.liste.grid_columnconfigure(0, weight=1)
        fuss = ctk.CTkFrame(mitte, fg_color="transparent")
        fuss.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 8))
        self.fuss_label = theme.hinweis(fuss, "")
        self.fuss_label.pack(side="left")
        self.aeltere_knopf = theme.knopf(fuss, "Ältere laden", self.aeltere_laden, breite=110)

        self.lesen = ctk.CTkFrame(self, fg_color=farbe_karte, corner_radius=theme.RADIUS_KARTE)
        self.lesen.grid(row=1, column=2, sticky="nsew")
        self.lesen.grid_columnconfigure(0, weight=1)
        self.lesen.grid_rowconfigure(4, weight=1)
        self.betreff_label = theme.text(self.lesen, "", fett=True, wraplength=560, justify="left")
        self.betreff_label.grid(row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        self.kopf_label = theme.hinweis(self.lesen, "")
        self.kopf_label.grid(row=1, column=0, sticky="w", padx=12)
        aktionen = ctk.CTkFrame(self.lesen, fg_color="transparent")
        aktionen.grid(row=2, column=0, sticky="w", padx=8, pady=6)
        self.knoepfe: dict[str, ctk.CTkButton] = {}
        for reihe, belegung in enumerate((
            (("antworten", "Antworten", lambda: self.antworten(False)),
             ("allen", "Allen antworten", lambda: self.antworten(True)), ("weiterleiten", "Weiterleiten", self.weiterleiten)),
            (("gelesen", "Als ungelesen", self.gelesen_umschalten), ("markieren", "☆ Markieren", self.markieren_umschalten),
             ("archivieren", "Archivieren", self.archivieren)),
        )):
            for spalte, (schluessel, beschriftung, befehl) in enumerate(belegung):
                knopf = theme.knopf(aktionen, beschriftung, befehl, breite=140)
                knopf.grid(row=reihe, column=spalte, padx=2, pady=2, sticky="w")
                self.knoepfe[schluessel] = knopf
        self.knoepfe["loeschen"] = theme.gefahr_knopf(aktionen, "Löschen", self.loeschen, breite=140)
        self.knoepfe["loeschen"].grid(row=1, column=3, padx=2, pady=2, sticky="w")
        self.anhaenge = ctk.CTkFrame(self.lesen, fg_color="transparent")
        self.anhaenge.grid(row=3, column=0, sticky="ew", padx=8)
        self.text = ctk.CTkTextbox(self.lesen, wrap="word")
        self.text.grid(row=4, column=0, sticky="nsew", padx=10, pady=(4, 10))
        self._lesebereich_leeren()
        self._liste_zeichnen()
        if self._konto_pruefen():
            self.status.zeige("Bereit – „Abrufen“ lädt Ordner und Nachrichten.")

    # ------------------------------------------------------------------ Konto, Abruf
    @property
    def konto_eingerichtet(self) -> bool:
        return bool(self._config_laden().ist_konfiguriert)

    def _konto_pruefen(self) -> bool:
        config = self._config_laden()
        if not config.ist_konfiguriert:
            self._postfach = None
            self.konto_label.configure(text="Kein Mailkonto")
            self.status.zeige("Noch kein Konto eingerichtet – „Konto …“ öffnet die Einrichtung.", "warnung")
            if self._offen is None:
                self._text_setzen(EINRICHTUNG)
            return False
        if self._postfach is None or self._postfach.config != config:
            self._postfach = self._postfach_fabrik(config)
        self.konto_label.configure(text=config.adresse)
        return True

    def _einrichten_klick(self) -> None:
        if self.einrichten is not None:
            self.einrichten()
        else:
            self.status.zeige("Das Konto richtest du im Reiter „DLive-Befehle“ unter „Mailkonto …“ ein.", "warnung")

    def beim_zeigen(self) -> None:
        """Vom Kommunikationszentrum aufgerufen, wenn der Nutzer den Reiter öffnet: Konto neu prüfen und beim ersten
        Mal gleich abrufen."""
        if self._konto_pruefen() and not self.schon_abgerufen and not self._arbeiter.beschaeftigt:
            self.abrufen()

    def _bereit(self) -> bool:
        if self._arbeiter.beschaeftigt:
            self.status.zeige("Einen Moment – die vorige Aktion läuft noch.", "warnung")
            return False
        return True

    def _starten(self, arbeit: Callable[[], Any], danach: Callable[[Any], None], text: str) -> None:
        self.status.zeige(text, "laedt")
        self._arbeiter.starten(arbeit, danach, self._fehler)

    def _fehler(self, exc: Exception) -> None:
        if isinstance(exc, PostfachFehler):
            self.status.zeige(str(exc), "fehler")
        else:                                   # nur der Typ ins Protokoll – nie Inhalte oder Zugangsdaten
            log.error("Unerwarteter Fehler im Postfach: %s", type(exc).__name__)
            self.status.zeige(f"Unerwarteter Fehler ({type(exc).__name__}) – bitte erneut versuchen.", "fehler")

    def abrufen(self, *, mehr: bool = False) -> None:
        if not self._konto_pruefen() or not self._bereit():
            return
        if not mehr:
            self._anzahl = SCHRITT
        postfach, ordner, anzahl = self._postfach, self._ordner_name, self._anzahl
        self._starten(lambda: postfach.abrufen(ordner, anzahl), self._abgerufen, "Rufe Nachrichten ab …")

    def aeltere_laden(self) -> None:
        self._anzahl = min(self._anzahl + SCHRITT, HOECHSTENS)
        self.abrufen(mehr=True)

    def _abgerufen(self, abruf: Abruf) -> None:
        self.schon_abgerufen = True
        self._ordner, self._koepfe, self._gesamt = abruf.ordner, abruf.koepfe, abruf.gesamt
        self._ordner_zeichnen()
        self._liste_zeichnen()
        if self._offen is not None and self._offen.kopf.uid not in {k.uid for k in self._koepfe}:
            self._lesebereich_leeren()
        self._ordner_status()

    def _ordner_anzeige(self) -> str:
        return next((o.anzeige for o in self._ordner if o.name == self._ordner_name), self._ordner_name)

    def _ordner_status(self, meldung: str = "") -> None:
        ungelesen = sum(1 for k in self._koepfe if not k.gelesen)
        umfang = (f"neueste {len(self._koepfe)} von {self._gesamt}" if self._gesamt > len(self._koepfe)
                  else f"{self._gesamt} Nachricht{'' if self._gesamt == 1 else 'en'}")
        self.status.zeige(f"{meldung + '  ·  ' if meldung else ''}{self._ordner_anzeige()}: {umfang}, "
                          f"{ungelesen} ungelesen", "ok")

    def _ordner_zeichnen(self) -> None:
        for kind in self.ordner_liste.winfo_children():
            kind.destroy()
        for ordner in self._ordner:
            gewaehlt = ordner.name == self._ordner_name
            knopf = theme.knopf(self.ordner_liste, ("▸ " if gewaehlt else "   ") + ordner.anzeige,
                                lambda o=ordner: self.ordner_waehlen(o.name, o.rolle), breite=150, anchor="w")
            knopf.pack(fill="x", padx=4, pady=2)
        theme.nachfaerben(self.ordner_liste)

    def ordner_waehlen(self, name: str, rolle: str = "") -> None:
        if not self._bereit():
            return
        self._ordner_name, self._ordner_rolle = name, rolle
        self._koepfe, self._gesamt = [], 0
        self._lesebereich_leeren()
        self._ordner_zeichnen()
        self._liste_zeichnen()
        self.abrufen()

    # ------------------------------------------------------------------ Liste
    def _suche_geaendert(self, _ereignis: Any = None) -> None:
        if self._suche_auftrag is not None:
            self.after_cancel(self._suche_auftrag)
        self._suche_auftrag = self.after(250, self._liste_zeichnen)       # nicht bei jedem Tastendruck neu zeichnen

    def _liste_zeichnen(self) -> None:
        self._suche_auftrag = None
        for kind in self.liste.winfo_children():
            kind.destroy()
        self._zeilen = {}
        eintraege = sortiert_gefiltert(self._koepfe, suche=self.suche.get(), filter_=self.filter.get(),
                                       sortierung=self.sortierung.get())
        if not eintraege:
            leer = "Nichts gefunden." if self._koepfe else ("Keine Nachrichten in diesem Ordner." if self.schon_abgerufen
                                                            else "Noch nichts abgerufen.")
            theme.hinweis(self.liste, leer).grid(row=0, column=0, sticky="w", padx=8, pady=8)
        hover = theme.palette.feld if theme.palette.gesetzt else None
        for zeile, kopf in enumerate(eintraege[:MAX_ZEILEN]):
            knopf = ctk.CTkButton(self.liste, text=zeilentext(kopf), anchor="w", height=46, corner_radius=8,
                                  fg_color="transparent", font=theme.schrift(theme.GROESSE_TEXT, not kopf.gelesen),
                                  command=lambda k=kopf: self.oeffnen(k), **({"hover_color": hover} if hover else {}))
            knopf.grid(row=zeile, column=0, sticky="ew", padx=2, pady=1)
            self._zeilen[kopf.uid] = knopf
        if len(eintraege) > MAX_ZEILEN:
            theme.hinweis(self.liste, f"… und {len(eintraege) - MAX_ZEILEN} weitere – die Suche grenzt ein.").grid(
                row=MAX_ZEILEN, column=0, sticky="w", padx=8, pady=4)
        theme.nachfaerben(self.liste)
        self._auswahl_markieren()
        mehr = self._gesamt > len(self._koepfe) and self._anzahl < HOECHSTENS
        self.fuss_label.configure(text=f"{len(eintraege)} angezeigt" + (f" · {self._gesamt} im Ordner" if mehr else ""))
        if mehr:
            self.aeltere_knopf.pack(side="right")
        else:
            self.aeltere_knopf.pack_forget()

    def _auswahl_markieren(self) -> None:
        offen = self._offen.kopf.uid if self._offen is not None else None
        gewaehlt = theme.palette.knopf if theme.palette.gesetzt else ("gray75", "gray30")
        for uid, knopf in self._zeilen.items():
            knopf.configure(fg_color=gewaehlt if uid == offen else "transparent")

    def _kopf_ersetzen(self, neu: Kopf) -> None:
        self._koepfe = [neu if k.uid == neu.uid else k for k in self._koepfe]
        knopf = self._zeilen.get(neu.uid)
        if knopf is not None:
            knopf.configure(text=zeilentext(neu), font=theme.schrift(theme.GROESSE_TEXT, not neu.gelesen))

    # ------------------------------------------------------------------ Lesen
    def _lesebereich_leeren(self) -> None:
        self._offen = None
        self.betreff_label.configure(text="Keine Nachricht geöffnet")
        self.kopf_label.configure(text="Wähle in der Liste eine Nachricht.")
        for kind in self.anhaenge.winfo_children():
            kind.destroy()
        self._text_setzen("")
        for knopf in self.knoepfe.values():
            knopf.configure(state="disabled")
        self._auswahl_markieren()

    def _text_setzen(self, inhalt: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", inhalt)
        self.text.configure(state="disabled")

    def oeffnen(self, kopf: Kopf) -> None:
        if self._postfach is None or not self._bereit():
            return
        postfach = self._postfach
        self._starten(lambda: postfach.nachricht(kopf.ordner, kopf.uid, als_gelesen=True), self._geoeffnet,
                      "Öffne Nachricht …")

    def _geoeffnet(self, nachricht: Nachricht) -> None:
        self._offen = nachricht
        k = nachricht.kopf
        self._kopf_ersetzen(k)
        self.betreff_label.configure(text=k.betreff)
        zeilen = [f"Von: {k.absender}", f"An: {k.an or '–'}"] + ([f"Cc: {nachricht.cc}"] if nachricht.cc else [])
        self.kopf_label.configure(text="\n".join([*zeilen, f"Datum: {datum_lang(k.datum)}"]))
        for kind in self.anhaenge.winfo_children():
            kind.destroy()
        for anhang in nachricht.anhaenge:
            zeile = ctk.CTkFrame(self.anhaenge, fg_color="transparent")
            zeile.pack(fill="x", pady=1)
            theme.text(zeile, f"Anhang: {anhang.name} ({_groesse_text(anhang.groesse)})").pack(side="left", padx=(4, 8))
            theme.knopf(zeile, "Speichern …", lambda i=anhang.index: self.anhang_speichern(i), breite=100).pack(side="left")
        theme.nachfaerben(self.anhaenge)
        self._text_setzen(nachricht.text or "(Diese Nachricht enthält keinen Text.)")
        for knopf in self.knoepfe.values():
            knopf.configure(state="normal")
        self._aktionen_beschriften()
        self._auswahl_markieren()
        self._ordner_status()

    def _aktionen_beschriften(self) -> None:
        if self._offen is None:
            return
        k = self._offen.kopf
        self.knoepfe["gelesen"].configure(text="Als ungelesen" if k.gelesen else "Als gelesen")
        self.knoepfe["markieren"].configure(text="★ Markierung weg" if k.markiert else "☆ Markieren")
        self.knoepfe["loeschen"].configure(text="Endgültig löschen" if self._ordner_rolle == "trash" else "Löschen")
        self.knoepfe["archivieren"].configure(state="disabled" if self._ordner_rolle == "archive" else "normal")

    # ------------------------------------------------------------------ Aktionen
    def _geoeffnet_und_bereit(self) -> bool:
        return self._offen is not None and self._postfach is not None and self._bereit()

    def gelesen_umschalten(self) -> None:
        if not self._geoeffnet_und_bereit():
            return
        k, postfach = self._offen.kopf, self._postfach
        self._starten(lambda: postfach.gelesen_setzen(k.ordner, k.uid, not k.gelesen),
                      lambda _e: self._kennzeichen_geaendert(replace(k, gelesen=not k.gelesen),
                                                             "Als ungelesen markiert." if k.gelesen else "Als gelesen markiert."),
                      "Markiere …")

    def markieren_umschalten(self) -> None:
        if not self._geoeffnet_und_bereit():
            return
        k, postfach = self._offen.kopf, self._postfach
        self._starten(lambda: postfach.markieren(k.ordner, k.uid, not k.markiert),
                      lambda _e: self._kennzeichen_geaendert(replace(k, markiert=not k.markiert),
                                                             "Markierung entfernt." if k.markiert else "Markiert."),
                      "Markiere …")

    def _kennzeichen_geaendert(self, neu: Kopf, meldung: str) -> None:
        if self._offen is not None and self._offen.kopf.uid == neu.uid:
            self._offen.kopf = neu
        self._kopf_ersetzen(neu)
        self._aktionen_beschriften()
        self._ordner_status(meldung)

    def archivieren(self) -> None:
        if not self._geoeffnet_und_bereit():
            return
        k, postfach = self._offen.kopf, self._postfach
        anlegen = not any(o.rolle == "archive" for o in self._ordner)
        if anlegen and not messagebox.askyesno(
                "Archiv anlegen", f"Dein Postfach hat noch keinen Ordner „{ARCHIV_NAME}“.\n\n"
                                  "Jetzt anlegen und die Nachricht dorthin verschieben?"):
            return

        def arbeit() -> str:
            if anlegen:
                postfach.archiv_anlegen()
            return postfach.archivieren(k.ordner, k.uid)
        self._starten(arbeit, lambda ziel: self._entfernt(k.uid, f"Nach „{ziel}“ verschoben.", ordner_neu=anlegen),
                      "Archiviere …")

    def loeschen(self) -> None:
        if not self._geoeffnet_und_bereit():
            return
        k, postfach = self._offen.kopf, self._postfach
        if self._ordner_rolle == "trash" and not messagebox.askyesno(
                "Endgültig löschen", f"„{k.betreff}“ endgültig löschen?\n\nDas lässt sich nicht rückgängig machen."):
            return
        self._starten(lambda: postfach.loeschen(k.ordner, k.uid),
                      lambda art: self._entfernt(k.uid, "Endgültig gelöscht." if art == "endgueltig"
                                                 else "In den Papierkorb verschoben."), "Lösche …")

    def _entfernt(self, uid: str, meldung: str, *, ordner_neu: bool = False) -> None:
        self._koepfe = [k for k in self._koepfe if k.uid != uid]
        self._gesamt = max(0, self._gesamt - 1)
        if ordner_neu and self._postfach is not None:
            self._ordner = self._postfach.bekannte_ordner
            self._ordner_zeichnen()
        self._lesebereich_leeren()
        self._liste_zeichnen()
        self._ordner_status(meldung)

    def anhang_speichern(self, index: int) -> None:
        if self._offen is None or self._postfach is None:
            return
        ziel = filedialog.askdirectory(title="Anhang speichern in …", mustexist=True)
        if not ziel or not self._bereit():
            return
        k, postfach = self._offen.kopf, self._postfach
        self._starten(lambda: postfach.anhang_speichern(k.ordner, k.uid, index, Path(ziel)),
                      lambda pfad: self.status.zeige(f"Gespeichert: {pfad}", "ok"), "Speichere Anhang …")

    # ------------------------------------------------------------------ Schreiben
    def neue_mail(self) -> VerfassenFenster | None:
        if not self._konto_pruefen():
            return None
        return VerfassenFenster(self, Entwurf(an="", betreff="", text=""), self._senden)

    def antworten(self, an_alle: bool) -> VerfassenFenster | None:
        if self._offen is None or self._postfach is None:
            return None
        return VerfassenFenster(self, self._postfach.antwort_entwurf(self._offen, an_alle=an_alle), self._senden)

    def weiterleiten(self) -> VerfassenFenster | None:
        if self._offen is None or self._postfach is None:
            return None
        return VerfassenFenster(self, self._postfach.weiterleiten_entwurf(self._offen), self._senden)

    def _senden(self, entwurf: Entwurf, fertig: Callable[[str | None], None]) -> None:
        """Vom Verfassen-Fenster nach der Bestätigung aufgerufen; ``fertig(fehler)`` meldet das Ergebnis zurück."""
        if not self._konto_pruefen():
            fertig("Kein Mailkonto eingerichtet.")
            return
        postfach = self._postfach

        def bei_fehler(exc: Exception) -> None:
            self._fehler(exc)
            fertig(str(exc) if isinstance(exc, PostfachFehler) else "Senden fehlgeschlagen – bitte erneut versuchen.")

        def gesendet(hinweis: str) -> None:
            self.status.zeige(hinweis, "ok" if hinweis == "Gesendet." else "warnung")
            fertig(None)

        self.status.zeige("Sende …", "laedt")
        self._arbeiter.starten(lambda: postfach.senden(entwurf), gesendet, bei_fehler)


class VerfassenFenster(ctk.CTkToplevel):
    """Neue E-Mail, Antwort oder Weiterleitung. Gesendet wird erst nach „Senden“ und einer Rückfrage; wer ungesendet
    schließt, wird gefragt, ob der Text verworfen werden soll."""

    def __init__(self, master, entwurf: Entwurf, senden: Callable[[Entwurf, Callable[[str | None], None]], None]):
        super().__init__(master)
        self.title(entwurf.betreff or "Neue E-Mail")
        self.geometry("700x620")
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(4, weight=1)
        self._entwurf, self._senden = entwurf, senden
        self.felder: dict[str, ctk.CTkEntry] = {}
        for zeile, (schluessel, titel) in enumerate((("an", "An"), ("cc", "Cc"), ("bcc", "Bcc"), ("betreff", "Betreff"))):
            theme.text(self, titel).grid(row=zeile, column=0, sticky="w", padx=(14, 6), pady=3)
            feld = ctk.CTkEntry(self, placeholder_text="Mehrere Adressen mit Komma trennen" if schluessel != "betreff" else "")
            feld.grid(row=zeile, column=1, sticky="ew", padx=(0, 14), pady=3)
            if getattr(entwurf, schluessel):
                feld.insert(0, getattr(entwurf, schluessel))
            self.felder[schluessel] = feld
        self.text = ctk.CTkTextbox(self, wrap="word")
        self.text.grid(row=4, column=0, columnspan=2, sticky="nsew", padx=14, pady=6)
        self.text.insert("1.0", entwurf.text)
        self.anhang_label = theme.hinweis(self, "")
        self.anhang_label.grid(row=5, column=0, columnspan=2, sticky="w", padx=14)
        self.fehler = ctk.CTkLabel(self, text="", text_color=theme.FARBE_FEHLER, wraplength=640, justify="left")
        self.fehler.grid(row=6, column=0, columnspan=2, sticky="w", padx=14)
        knoepfe = ctk.CTkFrame(self, fg_color="transparent")
        knoepfe.grid(row=7, column=0, columnspan=2, sticky="ew", padx=14, pady=10)
        theme.knopf(knoepfe, "Datei anhängen …", self.anhaengen, breite=140).pack(side="left", padx=(0, 4))
        theme.knopf(knoepfe, "Anhänge entfernen", self.anhaenge_entfernen, breite=140).pack(side="left", padx=4)
        theme.knopf(knoepfe, "Verwerfen", self.schliessen, breite=100).pack(side="right", padx=(4, 0))
        self.senden_knopf = theme.knopf(knoepfe, "Senden", self.senden, breite=100)
        self.senden_knopf.pack(side="right", padx=4)
        self._anhaenge_zeigen()
        self._anfang = self._inhalt()
        self.protocol("WM_DELETE_WINDOW", self.schliessen)
        theme.nachfaerben(self)
        self.fehler.configure(text_color=theme.FARBE_FEHLER)
        self.after(150, self._nach_vorne)

    def _nach_vorne(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.lift()
            (self.felder["an"] if not self.felder["an"].get() else self.text).focus_set()
            if self.felder["an"].get():
                self.text.mark_set("insert", "1.0")

    def _inhalt(self) -> tuple:
        return (*(f.get() for f in self.felder.values()), self.text.get("1.0", "end"), len(self._entwurf.anhaenge))

    def _anhaenge_zeigen(self) -> None:
        namen = [Path(p).name for p in self._entwurf.anhaenge]
        if self._entwurf.weiterleiten_von is not None:
            namen.append("Anhänge der weitergeleiteten Nachricht")
        self.anhang_label.configure(text=("Anhänge: " + ", ".join(namen)) if namen else "Keine Anhänge.")

    def anhaengen(self) -> None:
        dateien = filedialog.askopenfilenames(title="Dateien anhängen", parent=self)
        self._entwurf.anhaenge.extend(Path(d) for d in dateien)
        self._anhaenge_zeigen()

    def anhaenge_entfernen(self) -> None:
        self._entwurf.anhaenge.clear()
        self._entwurf.weiterleiten_von = None
        self._anhaenge_zeigen()

    def entwurf(self) -> Entwurf:
        for schluessel, feld in self.felder.items():
            setattr(self._entwurf, schluessel, feld.get().strip())
        self._entwurf.text = self.text.get("1.0", "end").rstrip("\n")
        return self._entwurf

    def senden(self) -> bool:
        entwurf = self.entwurf()
        if not entwurf.an:
            self.fehler.configure(text="Bitte mindestens einen Empfänger unter „An“ eingeben.")
            return False
        zeilen = [f"An: {entwurf.an}"] + [f"{t}: {w}" for t, w in (("Cc", entwurf.cc), ("Bcc", entwurf.bcc)) if w]
        zeilen.append(f"Betreff: {entwurf.betreff or '(kein Betreff)'}")
        groesse = sum(p.stat().st_size for p in map(Path, entwurf.anhaenge) if p.is_file())
        if entwurf.anhaenge:
            zeilen.append(f"Anhänge: {len(entwurf.anhaenge)} ({_groesse_text(groesse)})")
        if groesse > GROSSE_ANHAENGE:
            zeilen.append("\nHinweis: Viele Anbieter nehmen nur Nachrichten bis etwa 20 MB an.")
        if not messagebox.askyesno("E-Mail senden", "\n".join(zeilen) + "\n\nJetzt senden?", parent=self):
            return False
        self.senden_knopf.configure(state="disabled", text="Sendet …")
        self.fehler.configure(text="")
        self._senden(entwurf, self._gesendet)
        return True

    def _gesendet(self, fehler: str | None) -> None:
        if not self.winfo_exists():
            return
        if fehler:
            self.senden_knopf.configure(state="normal", text="Senden")
            self.fehler.configure(text=fehler)          # der Text bleibt erhalten – nichts geht verloren
        else:
            self.destroy()

    def schliessen(self) -> None:
        if self._inhalt() != self._anfang and not messagebox.askyesno(
                "E-Mail verwerfen", "Diese E-Mail wurde nicht gesendet. Verwerfen?", parent=self):
            return
        self.destroy()
