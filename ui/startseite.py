"""Startseite „Heute“ (E37 F2, 12.12.2026) – die Zentrale von DLife auf einen Blick.

Aufbau: Kopf (Begrüßung, Datum, Aktualisieren, Schnellzugriff) · drei Spalten: HEUTE (Termine, überfällige und
heutige Aufgaben – direkt abhakbar –, Erinnerungen) | ALS NÄCHSTES (Termine der nächsten 7 Tage, aktive Lernpläne
mit nächstem Schritt) | KOMMUNIKATION & SICHERHEIT (Postfach, Outlook/Teams, Passwörter) · darunter FORTSCHRITT
(Aufgaben, Lernen, Noten, Hobbys). So passt das Wichtigste ohne Scrollen auf den Bildschirm.

Lokale Daten erscheinen sofort. Postfach und Outlook/Teams werden nur abgefragt, wenn das Konto Kommunikation darf
und sie eingerichtet bzw. verbunden sind – im Hintergrund und höchstens alle fünf Minuten (oder über
„Aktualisieren“). Keine Beispieldaten: leere Bereiche sagen, was fehlt, und bieten den passenden Knopf.
Daten: ``src.application.services.tagesuebersicht``.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import customtkinter as ctk

from src.application.services import tagesuebersicht as tu
from ui import theme
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)
QUELLE = {"kalender": "", "hobby": "Hobby · ", "lernplan": "Lernen · ", "outlook": "Outlook · ", "teams": "Teams · "}
EXTERN_ABSTAND = 300                     # Sekunden zwischen zwei automatischen Abrufen von Postfach/Outlook
NICHT_FREIGEGEBEN = "Für dieses Konto nicht freigegeben."
SCHNELLZUGRIFF = (("+ Aufgabe", "aufgabe_neu"), ("+ Termin", "termin_neu"), ("+ Notiz", "notiz_neu"),
                  ("Jarvis fragen", "jarvis"), ("Passwörter", "passwoerter"), ("Postfach", "postfach"))


@dataclass(frozen=True)
class MailStand:
    ungelesen: int
    neueste: list[tuple[str, str]]       # (Absender, Betreff) der neuesten ungelesenen


def _kurz(text: str, laenge: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= laenge else text[: laenge - 1] + "…"


def _anzahl(n: int, einzahl: str, mehrzahl: str) -> str:
    return f"{n} {einzahl if n == 1 else mehrzahl}"


def _termin_ordnung(termin: tu.Termin) -> tuple:
    return termin.tag, termin.uhrzeit or "", termin.titel.casefold()       # ganztägige zuerst (wie im Kalender)


class StartseiteAnsicht(ctk.CTkFrame):
    def __init__(self, master, *, name: str, daten_holen: Callable[[], tu.Tagesuebersicht],
                 aufgabe_erledigen: Callable[[str], None], aktionen: dict[str, Callable[..., Any]],
                 kommunikation_erlaubt: bool = True,
                 mail_eingerichtet: Callable[[], bool] = lambda: False, mail_holen: Callable[[], MailStand] | None = None,
                 extern_verbunden: Callable[[], bool] = lambda: False,
                 termine_extern_holen: Callable[[], list[tu.Termin]] | None = None,
                 passwort_stand: Callable[[], str] = lambda: "", farbe_karte: str = "#326237",
                 farbe_hintergrund: str = "transparent", jetzt: Callable[[], datetime] = datetime.now):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0)
        self._anzeigename, self._daten_holen = name, daten_holen        # nicht „_name“: Tk-intern (Widgetname)
        self._erledigen, self._aktionen = aufgabe_erledigen, aktionen
        self._kommunikation_erlaubt = kommunikation_erlaubt
        self._mail_eingerichtet, self._mail_holen = mail_eingerichtet, mail_holen
        self._extern_verbunden, self._termine_extern_holen = extern_verbunden, termine_extern_holen
        self._passwort_stand, self._farbe_karte, self._jetzt = passwort_stand, farbe_karte, jetzt
        self._arbeiter = Hintergrund(self)
        self.mail: MailStand | None = None
        self.mail_fehler = ""
        self.termine_extern: list[tu.Termin] | None = None
        self.extern_fehler = ""
        self._zuletzt_extern: float | None = None
        self._meldung_text = ""
        self.daten: tu.Tagesuebersicht | None = None
        self.aufgaben_haken: dict[str, ctk.CTkCheckBox] = {}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=(10, 0))
        kopf.grid_columnconfigure(0, weight=1)
        self.gruss = theme.seitentitel(kopf, "")
        self.gruss.grid(row=0, column=0, sticky="w")
        theme.knopf(kopf, "Aktualisieren", lambda: self.aktualisieren(extern_erzwingen=True), breite=120).grid(
            row=0, column=1, sticky="e")
        self.datum_label = theme.text(kopf, "")
        self.datum_label.grid(row=1, column=0, sticky="w")
        self.meldung = theme.hinweis(kopf, "")
        self.meldung.grid(row=1, column=1, sticky="e")
        schnell = ctk.CTkFrame(kopf, fg_color="transparent")
        knoepfe = [(text, schluessel) for text, schluessel in SCHNELLZUGRIFF
                   if schluessel in aktionen and (schluessel != "postfach" or kommunikation_erlaubt)]
        for text, schluessel in knoepfe:
            theme.knopf(schnell, text, aktionen[schluessel], breite=110).pack(side="left", padx=(0, 6))
        if knoepfe:                                # ein leerer Rahmen wäre 200 px hoch
            schnell.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        inhalt = ctk.CTkScrollableFrame(self, fg_color=farbe_hintergrund)       # Farbe folgt dem Schema
        inhalt.grid(row=1, column=0, sticky="nsew", padx=theme.RAND_SEITE - 8, pady=(6, 8))
        for spalte, gewicht in enumerate((5, 4, 3)):
            inhalt.grid_columnconfigure(spalte, weight=gewicht, uniform="start")
        self.inhalt = inhalt
        self.heute_karte = self._karte(inhalt, "Heute", 0, 0)
        self.naechstes_karte = self._karte(inhalt, "Als Nächstes", 0, 1)
        self.kommunikation_karte = self._karte(inhalt, "Kommunikation & Sicherheit", 0, 2)
        self.fortschritt_karte = self._karte(inhalt, "Fortschritt", 1, 0, spalten=3)

    def _karte(self, master, titel: str, zeile: int, spalte: int, spalten: int = 1) -> ctk.CTkFrame:
        karte = theme.Karte(master, titel, farbe=self._farbe_karte)
        karte.grid(row=zeile, column=spalte, columnspan=spalten, sticky="nsew", padx=5, pady=5)
        return karte.inhalt

    def _aktion(self, schluessel: str, *argumente: Any) -> Callable[[], None]:
        def ausfuehren() -> None:
            funktion = self._aktionen.get(schluessel)
            if funktion is not None:
                funktion(*argumente)
        return ausfuehren

    @staticmethod
    def _leeren(rahmen, *, zwei_spalten: bool = False) -> None:
        for kind in rahmen.winfo_children():
            kind.destroy()
        if zwei_spalten:                           # Zeit links schmal, Titel daneben (Karte setzt Spalte 0 breit)
            rahmen.grid_columnconfigure(0, weight=0)
            rahmen.grid_columnconfigure(1, weight=1)

    def _ueberschrift(self, rahmen, text: str, zeile: int) -> int:
        theme.text(rahmen, text, fett=True).grid(row=zeile, column=0, columnspan=2, sticky="w", pady=(6, 1))
        return zeile + 1

    def _leer(self, rahmen, text: str, zeile: int, knopf: tuple[str, str] | None = None) -> int:
        reihe = ctk.CTkFrame(rahmen, fg_color="transparent")
        reihe.grid(row=zeile, column=0, columnspan=2, sticky="w")
        theme.hinweis(reihe, text).pack(side="left")
        if knopf and knopf[1] in self._aktionen:
            theme.knopf(reihe, knopf[0], self._aktion(knopf[1]), breite=100).pack(side="left", padx=8)
        return zeile + 1

    # ------------------------------------------------------------------ Aktualisieren
    def aktualisieren(self, *, extern_erzwingen: bool = False) -> None:
        jetzt = self._jetzt()
        self.gruss.configure(text=tu.begruessung(jetzt) + (f", {self._anzeigename}" if self._anzeigename else ""))
        self.datum_label.configure(text=tu.datum_lang(jetzt.date()))
        try:
            self.daten = self._daten_holen()
        except Exception as exc:  # noqa: BLE001 – die Startseite darf nie leer abbrechen
            log.error("Startseite: Daten nicht lesbar (%s)", type(exc).__name__)
            self.daten = tu.Tagesuebersicht(heute=jetzt.date())
        self._heute_zeichnen()
        self._naechstes_zeichnen()
        self._fortschritt_zeichnen()
        self._kommunikation_zeichnen()
        self.meldung.configure(text=self._meldung_text)
        theme.nachfaerben(self)
        if extern_erzwingen or self._zuletzt_extern is None or time.monotonic() - self._zuletzt_extern > EXTERN_ABSTAND:
            self._extern_laden()

    def _extern_laden(self) -> None:
        self._zuletzt_extern = time.monotonic()
        if not self._kommunikation_erlaubt:
            return
        if self._mail_holen is not None and self._mail_eingerichtet():
            self.mail_fehler = ""
            self._arbeiter.starten(self._mail_holen, self._mail_da, self._mail_fehlgeschlagen, name="start-postfach")
        if self._termine_extern_holen is not None and self._extern_verbunden():
            self.extern_fehler = ""
            self._arbeiter.starten(self._termine_extern_holen, self._extern_da, self._extern_fehlgeschlagen,
                                   name="start-outlook")

    def _mail_da(self, stand: MailStand) -> None:
        self.mail = stand
        self._kommunikation_zeichnen()

    def _mail_fehlgeschlagen(self, exc: Exception) -> None:
        self.mail_fehler = _kurz(str(exc), 160) or "Abruf fehlgeschlagen."
        self._kommunikation_zeichnen()

    def _extern_da(self, termine: list[tu.Termin]) -> None:
        self.termine_extern = list(termine)
        self._heute_zeichnen()
        self._naechstes_zeichnen()
        self._kommunikation_zeichnen()

    def _extern_fehlgeschlagen(self, exc: Exception) -> None:
        self.extern_fehler = _kurz(str(exc), 160) or "Abruf fehlgeschlagen."
        self._kommunikation_zeichnen()

    def _extern(self) -> list[tu.Termin]:
        return list(self.termine_extern or []) if self._kommunikation_erlaubt else []

    # ------------------------------------------------------------------ Bereiche
    def _heute_zeichnen(self) -> None:
        r, d = self.heute_karte, self.daten
        self._leeren(r, zwei_spalten=True)
        zeile = self._ueberschrift(r, "Termine", 0)
        termine = sorted(list(d.termine_heute) + [t for t in self._extern() if t.tag == d.heute], key=_termin_ordnung)
        if not termine:
            zeile = self._leer(r, "Heute keine Termine.", zeile, ("+ Termin", "termin_neu"))
        for termin in termine[:6]:
            theme.text(r, termin.uhrzeit or "ganztägig").grid(row=zeile, column=0, sticky="w", padx=(0, 10))
            theme.text(r, QUELLE.get(termin.quelle, "") + _kurz(termin.titel, 48)).grid(row=zeile, column=1, sticky="w")
            zeile += 1
        if len(termine) > 6:
            zeile = self._leer(r, f"… und {len(termine) - 6} weitere.", zeile, ("Kalender", "kalender"))
        zeile = self._ueberschrift(r, "Aufgaben", zeile)
        aufgaben = list(d.aufgaben_ueberfaellig) + list(d.aufgaben_heute)
        if not aufgaben:
            zeile = self._leer(r, "Nichts überfällig, nichts für heute fällig." if d.aufgaben_offen
                               else "Keine offenen Aufgaben.", zeile, ("+ Aufgabe", "aufgabe_neu"))
        self.aufgaben_haken = {}
        for aufgabe in aufgaben[:8]:
            zusatz = (f"  ⚠ fällig seit {tu.tag_kurz(aufgabe.datum, d.heute)}" if aufgabe.ueberfaellig else
                      (f"  {aufgabe.uhrzeit}" if aufgabe.uhrzeit else ""))
            haken = ctk.CTkCheckBox(r, text=_kurz(aufgabe.titel, 48) + zusatz,
                                    command=lambda i=aufgabe.id: self._aufgabe_abhaken(i))
            haken.grid(row=zeile, column=0, columnspan=2, sticky="w", pady=1)
            self.aufgaben_haken[aufgabe.id] = haken
            zeile += 1
        if len(aufgaben) > 8:
            zeile = self._leer(r, f"… und {len(aufgaben) - 8} weitere.", zeile, ("Alle Aufgaben", "aufgaben"))
        if d.erinnerungen:
            zeile = self._ueberschrift(r, "Erinnerungen", zeile)
            for text in d.erinnerungen[:4]:
                theme.text(r, _kurz(text, 60)).grid(row=zeile, column=0, columnspan=2, sticky="w")
                zeile += 1
        theme.nachfaerben(r)

    def _aufgabe_abhaken(self, aufgabe_id: str) -> None:
        try:
            self._erledigen(aufgabe_id)
            self._meldung_text = ""
        except Exception as exc:  # noqa: BLE001 – Rückmeldung statt Absturz
            log.error("Startseite: Aufgabe nicht erledigt (%s)", type(exc).__name__)
            self._meldung_text = "✗ Die Aufgabe konnte nicht als erledigt gespeichert werden."
        self.after_idle(self.aktualisieren)        # nicht im Klick des Hakens selbst neu zeichnen

    def _naechstes_zeichnen(self) -> None:
        r, d = self.naechstes_karte, self.daten
        self._leeren(r, zwei_spalten=True)
        zeile = self._ueberschrift(r, "Termine der nächsten Tage", 0)
        termine = sorted(list(d.termine_demnaechst) + [t for t in self._extern() if t.tag > d.heute], key=_termin_ordnung)
        if not termine:
            zeile = self._leer(r, "Keine Termine in den nächsten 7 Tagen.", zeile, ("Kalender", "kalender"))
        for termin in termine[:5]:
            zeit = tu.tag_kurz(termin.tag, d.heute) + (f" {termin.uhrzeit}" if termin.uhrzeit else "")
            theme.text(r, zeit).grid(row=zeile, column=0, sticky="w", padx=(0, 10))
            theme.text(r, QUELLE.get(termin.quelle, "") + _kurz(termin.titel, 30)).grid(row=zeile, column=1, sticky="w")
            zeile += 1
        if len(termine) > 5:
            zeile = self._leer(r, f"… und {len(termine) - 5} weitere.", zeile, ("Kalender", "kalender"))
        zeile = self._ueberschrift(r, "Lernen", zeile)
        if not d.lernplaene:
            zeile = self._leer(r, "Kein Lernplan mit offenen Schritten.", zeile, ("Lernplaner", "lernplaner"))
        for stand in d.lernplaene[:2]:
            reihe = ctk.CTkFrame(r, fg_color="transparent")
            reihe.grid(row=zeile, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            reihe.grid_columnconfigure(0, weight=1)
            theme.text(reihe, _kurz(stand.name, 34), fett=True).grid(row=0, column=0, sticky="w")
            if "lernplan_oeffnen" in self._aktionen:
                theme.knopf(reihe, "Öffnen", self._aktion("lernplan_oeffnen", stand.plan), breite=80).grid(row=0, column=1)
            balken = ctk.CTkProgressBar(reihe)
            balken.set(stand.fortschritt / 100)
            balken.grid(row=1, column=0, sticky="ew", pady=2)
            theme.hinweis(reihe, f"{stand.fortschritt} %").grid(row=1, column=1)
            naechster = ("Als Nächstes: " + _kurz(stand.naechster_schritt, 70)
                         + (f"  ({_kurz(stand.modul, 40)})" if stand.modul else ""))
            theme.hinweis(reihe, naechster, wraplength=320).grid(row=2, column=0, columnspan=2, sticky="w")
            zeile += 1
        theme.nachfaerben(r)

    def _kachel(self, rahmen, spalte: int, wert: str, titel: str, zeile2: str, aktion: str) -> None:
        kachel = ctk.CTkFrame(rahmen, fg_color="transparent")
        kachel.grid(row=0, column=spalte, sticky="nsew", padx=6)
        theme.text(kachel, titel, fett=True).pack(anchor="w")
        theme.seitentitel(kachel, wert).pack(anchor="w")
        theme.hinweis(kachel, zeile2, wraplength=240).pack(anchor="w")
        if aktion in self._aktionen:
            theme.knopf(kachel, "Öffnen", self._aktion(aktion), breite=80).pack(anchor="w", pady=(4, 0))

    def _fortschritt_zeichnen(self) -> None:
        r, d = self.fortschritt_karte, self.daten
        self._leeren(r)
        for spalte in range(4):
            r.grid_columnconfigure(spalte, weight=1, uniform="kachel")
        self._kachel(r, 0, str(d.aufgaben_offen), "Aufgaben offen",
                     f"{len(d.aufgaben_ueberfaellig)} überfällig · {d.aufgaben_erledigt} erledigt insgesamt", "aufgaben")
        if d.lernplaene:
            mittel = round(sum(s.fortschritt for s in d.lernplaene) / len(d.lernplaene))
            self._kachel(r, 1, f"{mittel} %", "Lernen",
                         _anzahl(len(d.lernplaene), "aktiver Lernplan", "aktive Lernpläne (Durchschnitt)"), "lernplaner")
        else:
            self._kachel(r, 1, "–", "Lernen", "Kein aktiver Lernplan", "lernplaner")
        if d.noten and d.noten.schnitt is not None:
            self._kachel(r, 2, f"Ø {d.noten.schnitt:.2f}".replace(".", ","), "Noten",
                         (f"Zuletzt: {d.noten.letzte}" if d.noten.letzte else _anzahl(d.noten.anzahl, "Note", "Noten"))
                         + (f" · {d.noten.schuljahr}" if d.noten.schuljahr else ""), "schule")
        else:
            self._kachel(r, 2, "–", "Noten", "Noch keine Noten eingetragen", "schule")
        if d.hobbys:
            trainings = sum(h.trainings_30_tage for h in d.hobbys)
            aktiv = next((h for h in d.hobbys if h.letztes_training), None)
            self._kachel(r, 3, str(trainings), "Trainings · 30 Tage",
                         (f"Zuletzt: {aktiv.name} ({tu.tag_kurz(aktiv.letztes_training, d.heute)})" if aktiv
                          else "Noch kein Training eingetragen"), "hobbys")
        else:
            self._kachel(r, 3, "–", "Hobbys", "Noch keine Hobbys", "hobbys")
        theme.nachfaerben(r)

    def _block(self, rahmen, zeile: int, titel: str, knopf_text: str = "", aktion: str = "") -> ctk.CTkFrame:
        """Abschnitt der Kommunikationsspalte: Titel mit Knopf rechts, darunter die Zeilen."""
        block = ctk.CTkFrame(rahmen, fg_color="transparent")
        block.grid(row=zeile, column=0, sticky="ew", pady=(2, 8))
        block.grid_columnconfigure(0, weight=1)
        theme.text(block, titel, fett=True).grid(row=0, column=0, sticky="w")
        if knopf_text and aktion in self._aktionen:
            theme.knopf(block, knopf_text, self._aktion(aktion), breite=90).grid(row=0, column=1, sticky="e")
        zeilen = ctk.CTkFrame(block, fg_color="transparent")
        zeilen.grid(row=1, column=0, columnspan=2, sticky="ew")
        return zeilen

    def _kommunikation_zeichnen(self) -> None:
        r = self.kommunikation_karte
        self._leeren(r)
        if not self._kommunikation_erlaubt:
            theme.hinweis(self._block(r, 0, "Postfach"), NICHT_FREIGEGEBEN).pack(anchor="w")
            theme.hinweis(self._block(r, 1, "Outlook & Teams"), NICHT_FREIGEGEBEN).pack(anchor="w")
        else:
            if not self._mail_eingerichtet():
                post = self._block(r, 0, "Postfach", "Einrichten", "postfach")
                theme.hinweis(post, "Noch nicht eingerichtet.").pack(anchor="w")
            else:
                post = self._block(r, 0, "Postfach", "Öffnen", "postfach")
                if self.mail_fehler:
                    theme.hinweis(post, "✗ " + self.mail_fehler, wraplength=260).pack(anchor="w")
                elif self.mail is None:
                    theme.hinweis(post, "… wird abgerufen").pack(anchor="w")
                else:
                    theme.text(post, f"{self.mail.ungelesen} ungelesen").pack(anchor="w")
                    for absender, betreff in self.mail.neueste:
                        theme.hinweis(post, f"{_kurz(absender, 20)} – {_kurz(betreff, 40)}", wraplength=260).pack(
                            anchor="w")
            ms = self._block(r, 1, "Outlook & Teams", "Öffnen", "kommunikation")
            if not self._extern_verbunden():
                theme.hinweis(ms, "Nicht verbunden.").pack(anchor="w")
            elif self.extern_fehler:
                theme.hinweis(ms, "✗ " + self.extern_fehler, wraplength=260).pack(anchor="w")
            elif self.termine_extern is None:
                theme.hinweis(ms, "… wird abgerufen").pack(anchor="w")
            else:
                heute = sorted((t for t in self.termine_extern if self.daten and t.tag == self.daten.heute),
                               key=_termin_ordnung)
                theme.text(ms, _anzahl(len(heute), "Termin heute", "Termine heute")).pack(anchor="w")
                for termin in heute[:3]:
                    theme.hinweis(ms, f"{termin.uhrzeit or 'ganztägig'} {QUELLE.get(termin.quelle, '')}"
                                      f"{_kurz(termin.titel, 40)}", wraplength=260).pack(anchor="w")
        tresor = self._block(r, 2, "Passwörter", "Öffnen", "passwoerter")
        theme.hinweis(tresor, self._passwort_stand() or "–").pack(anchor="w")
        theme.nachfaerben(r)
