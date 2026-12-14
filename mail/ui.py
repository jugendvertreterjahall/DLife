"""Reiter „DLive-Befehle“: Aufträge per E-Mail an Jarvis (E37 F5, 12.12.2026).

``MailAuftragsSteuerung`` prüft – solange DLive läuft und wenn eingeschaltet – alle paar Minuten den Posteingang auf
„[DLive]“-Aufträge. Abruf und Antworten laufen im Hintergrund (``ui.hintergrund``: Ergebnis kommt sicher im
Tk-Hauptthread an – vorher rief diese Seite ``after()`` aus dem Arbeits-Thread), das Ausführen im Hauptthread.
``MailDashboard`` zeigt Schalter, Befehlscode, „Wartet auf dich“ und den Verlauf. Die Regeln (Prüfungen, was
automatisch laufen darf) stehen in ``src.application.services.mail_auftraege``.
"""
from __future__ import annotations

import contextlib
import logging
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from typing import Any

import customtkinter as ctk

from src.application.services import mail_auftraege as ma
from ui import theme
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)
ERSTE_PRUEFUNG_MS = 20_000            # nach dem Start erst kurz warten – der Start bleibt schnell


def _kurz(text: Any, laenge: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= laenge else text[: laenge - 1] + "…"


class MailAuftragsSteuerung:
    """Prüft den Posteingang (von Hand oder automatisch) und führt Aufträge nach den Regeln des Dienstes aus."""

    def __init__(self, fenster: tk.Misc, dienst: ma.MailAuftraege, *, config_laden: Callable[[], Any],
                 postfach_fabrik: Callable[[Any], Any], ausfuehrer: ma.Ausfuehrer, code_laden: Callable[[], str],
                 code_speichern: Callable[[str], None], erlaubt: Callable[[], bool] = lambda: True):
        self._fenster, self.dienst = fenster, dienst
        self._config_laden, self._postfach_fabrik, self._ausfuehrer = config_laden, postfach_fabrik, ausfuehrer
        self._code_laden, self._code_speichern, self._erlaubt = code_laden, code_speichern, erlaubt
        self._arbeiter = Hintergrund(fenster)
        self._beobachter: list[Callable[[], None]] = []
        self._plan: str | None = None
        self.zustand = "Noch nicht geprüft."

    # ------------------------------------------------------------------ Beobachter (Ansicht)
    def beobachten(self, rueckruf: Callable[[], None]) -> None:
        self._beobachter.append(rueckruf)

    def abbestellen(self, rueckruf: Callable[[], None]) -> None:
        with contextlib.suppress(ValueError):
            self._beobachter.remove(rueckruf)

    def _melden(self) -> None:
        for rueckruf in list(self._beobachter):
            try:
                rueckruf()
            except Exception:
                log.exception("Ansicht der Mail-Aufträge nicht aktualisiert")

    @property
    def beschaeftigt(self) -> bool:
        return self._arbeiter.beschaeftigt

    @property
    def geplant(self) -> bool:
        return self._plan is not None

    def code(self) -> str:
        return self._code_laden() or ""

    # ------------------------------------------------------------------ Automatik
    def starten(self, erste_ms: int = ERSTE_PRUEFUNG_MS) -> None:
        self._planen(erste_ms)

    def _planen(self, ms: int | None = None) -> None:
        if self._plan is not None:
            with contextlib.suppress(tk.TclError, ValueError):
                self._fenster.after_cancel(self._plan)
            self._plan = None
        if self.dienst.automatisch and self._erlaubt():
            warten = ms if ms is not None else self.dienst.intervall_minuten * 60_000
            with contextlib.suppress(tk.TclError, RuntimeError):
                self._plan = self._fenster.after(warten, self._takt)

    def _takt(self) -> None:
        self._plan = None
        self.jetzt_pruefen()
        self._planen()

    def automatik_setzen(self, an: bool) -> None:
        if an:
            if not self._code_laden():
                self._code_speichern(ma.code_erzeugen())
            self.dienst.einschalten()
            self.zustand = "Automatik an – Aufträge, die ab jetzt eintreffen, werden bearbeitet."
        else:
            self.dienst.ausschalten()
            self.zustand = "Automatik aus – Aufträge werden nur noch beim Klick auf „Jetzt prüfen“ bearbeitet."
        self._planen(2_000 if an else None)
        self._melden()

    def code_neu(self) -> str:
        code = ma.code_erzeugen()
        self._code_speichern(code)
        self._melden()
        return code

    # ------------------------------------------------------------------ Prüfen
    def jetzt_pruefen(self) -> None:
        if self._arbeiter.beschaeftigt:
            return
        if not self._erlaubt():
            self.zustand = "Für dieses Konto nicht freigegeben."
            self._melden()
            return
        config = self._config_laden()
        if not config.ist_konfiguriert:
            self.zustand = "Kein Mailkonto eingerichtet – oben über „Mailkonto …“ einrichten."
            self._melden()
            return
        seit = self.dienst.abruf_seit()
        self.zustand = "Prüfe den Posteingang …"
        self._melden()
        self._arbeiter.starten(lambda: self._postfach_fabrik(config).befehle_abrufen(config.betreff_praefix, seit=seit),
                               lambda mails: self._verarbeiten(mails, config), self._fehler, name="mail-auftraege")

    def _verarbeiten(self, mails: list[Any], config: Any) -> None:
        """Im Hauptthread: prüfen, ausführen, Verlauf schreiben – danach Antworten im Hintergrund."""
        vorgaenge = self.dienst.vorbereiten(mails, erlaubter_absender=config.erlaubter_absender or config.adresse,
                                            vertraut=ma.pruefer(config.imap_host, config.adresse),
                                            code=self._code_laden() or "", praefix=config.betreff_praefix)
        ergebnisse = []
        for vorgang in vorgaenge:
            try:
                ergebnisse.append(self.dienst.bearbeiten(vorgang, self._ausfuehrer))
            except Exception:
                log.exception("Mail-Auftrag nicht bearbeitet")
        self.zustand = f"Zuletzt geprüft {datetime.now():%H:%M}" + (
            f" · {len(ergebnisse)} neue{'r' if len(ergebnisse) == 1 else ''} Auftr{'ag' if len(ergebnisse) == 1 else 'äge'}"
            if ergebnisse else " · keine neuen Aufträge")
        self._antworten(config, ergebnisse)
        self._melden()

    def _antworten(self, config: Any, ergebnisse: list[ma.Ergebnis]) -> None:
        if not ergebnisse or not config.ist_konfiguriert:
            return
        an = config.erlaubter_absender or config.adresse

        def senden() -> list[tuple[ma.Ergebnis, str]]:
            postfach, vermerke = self._postfach_fabrik(config), []
            for ergebnis in ergebnisse:
                try:
                    postfach.senden(self.dienst.antwort(ergebnis, an=an))
                    vermerke.append((ergebnis, "Antwort gesendet"))
                except Exception as exc:  # noqa: BLE001 – Grund vermerken, nie Zugangsdaten
                    grund = _kurz(exc, 120) if exc.__class__.__name__ == "PostfachFehler" else type(exc).__name__
                    vermerke.append((ergebnis, f"Antwort nicht gesendet ({grund})"))
            return vermerke

        self._arbeiter.starten(senden, self._antworten_da, self._fehler, name="mail-antworten")

    def _antworten_da(self, vermerke: list[tuple[ma.Ergebnis, str]]) -> None:
        for ergebnis, vermerk in vermerke:
            self.dienst.antwort_vermerken(ergebnis, vermerk)
        self._melden()

    def _fehler(self, exc: Exception) -> None:
        if exc.__class__.__name__ == "PostfachFehler":
            self.zustand = "✗ " + _kurz(exc)
        else:
            log.error("Mail-Aufträge: %s", type(exc).__name__)
            self.zustand = f"✗ Abruf fehlgeschlagen ({type(exc).__name__}) – später erneut."
        self._melden()

    # ------------------------------------------------------------------ Bestätigungen (Hauptthread)
    def bestaetigen(self, offen_id: str) -> ma.Ergebnis | None:
        ergebnis = self.dienst.bestaetigen(offen_id, self._ausfuehrer)
        if ergebnis is not None:
            self._antworten(self._config_laden(), [ergebnis])
        self._melden()
        return ergebnis

    def verwerfen(self, offen_id: str) -> ma.Ergebnis | None:
        ergebnis = self.dienst.verwerfen(offen_id)
        self._melden()
        return ergebnis

    def jarvis_uebernehmen(self, offen_id: str) -> str | None:
        text = self.dienst.jarvis_uebernehmen(offen_id)
        self._melden()
        return text


class MailDashboard(ctk.CTkFrame):
    """Reiter „DLive-Befehle“ (Klassenname bleibt für die Einbindung im Kommunikationszentrum)."""

    def __init__(self, master, steuerung: MailAuftragsSteuerung, *, jarvis_oeffnen: Callable[[str], None] | None = None,
                 farbe_hintergrund: str = "transparent", farbe_sidebar: str = "#326237", **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0, **kwargs)
        self._steuerung, self._jarvis_oeffnen, self._farbe = steuerung, jarvis_oeffnen, farbe_sidebar
        self._code_sichtbar = False
        self.grid_columnconfigure((0, 1), weight=1, uniform="befehle")
        self.grid_rowconfigure(3, weight=1)

        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 2))
        kopf.grid_columnconfigure(0, weight=1)
        theme.seitentitel(kopf, "Aufträge per E-Mail an Jarvis").grid(row=0, column=0, sticky="w")
        self.pruefen_knopf = theme.knopf(kopf, "Jetzt prüfen", steuerung.jetzt_pruefen, breite=130)
        self.pruefen_knopf.grid(row=0, column=1, sticky="e")
        self.status = theme.hinweis(kopf, "")
        self.status.grid(row=1, column=0, columnspan=2, sticky="w")

        regeln = theme.Karte(self, "So funktioniert es", farbe=farbe_sidebar)
        regeln.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=4)
        self.schalter_wert = ctk.BooleanVar(value=steuerung.dienst.automatisch)
        self.schalter = ctk.CTkSwitch(regeln.inhalt, variable=self.schalter_wert, command=self._schalter,
                                      text=f"Automatisch bearbeiten, solange DLive läuft "
                                           f"(alle {steuerung.dienst.intervall_minuten} Minuten)")
        self.schalter.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 4))
        theme.hinweis(regeln.inhalt, wraplength=980, text=(
            "Schick dir selbst eine Mail mit dem Betreff „[DLive] …“ – z. B. „[DLive] Erinnere mich morgen um 9 Uhr an "
            "den Zahnarzt“, „[DLive] Notiz: Einkaufsliste“ (Inhalt im Text) oder „[DLive] Was steht heute an?“. Die festen "
            "Befehle „[DLive] Todo“, „Termin“, „Notiz“, „Habit“ (Angaben im Text) gelten weiter. Automatisch legt Jarvis "
            "nur an und beantwortet Übersichten; Ändern, Erledigen und Löschen wartet hier auf dich. Er antwortet per "
            "Mail, nur an deine eingetragene Adresse.")).grid(row=1, column=0, columnspan=4, sticky="w")
        code_zeile = ctk.CTkFrame(regeln.inhalt, fg_color="transparent")       # Code und Knöpfe beieinander
        code_zeile.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.code_label = theme.text(code_zeile, "")
        self.code_label.pack(side="left")
        self.code_knopf = theme.knopf(code_zeile, "Zeigen", self._code_umschalten, breite=80)
        self.code_knopf.pack(side="left", padx=(10, 6))
        theme.knopf(code_zeile, "Neu erzeugen", self._code_neu, breite=110).pack(side="left")
        theme.hinweis(regeln.inhalt, wraplength=980, text=(
            "Befehlscode: nur nötig, wenn dein Mailanbieter den Absender nicht bestätigt – dann als erste Zeile "
            "„Code: …“ schreiben. Ohne Bestätigung und ohne Code wartet jeder Auftrag hier auf dich.")).grid(
            row=3, column=0, columnspan=4, sticky="w")

        offen_karte = theme.Karte(self, "Wartet auf dich", farbe=farbe_sidebar)
        offen_karte.grid(row=3, column=0, sticky="nsew", padx=(10, 5), pady=(4, 10))
        self.offen_liste = ctk.CTkScrollableFrame(offen_karte.inhalt, fg_color="transparent", height=240)
        self.offen_liste.pack(fill="both", expand=True)
        verlauf_karte = theme.Karte(self, "Verlauf", farbe=farbe_sidebar)
        verlauf_karte.grid(row=3, column=1, sticky="nsew", padx=(5, 10), pady=(4, 10))
        self.verlauf_liste = ctk.CTkScrollableFrame(verlauf_karte.inhalt, fg_color="transparent", height=240)
        self.verlauf_liste.pack(fill="both", expand=True)

        steuerung.beobachten(self._zeichnen)
        self._zeichnen()

    def aktualisieren(self) -> None:
        """Für das Kommunikationszentrum (nach dem Speichern der Zugangsdaten): gleich prüfen."""
        self._steuerung.jetzt_pruefen()

    # ------------------------------------------------------------------ Bedienung
    def _schalter(self) -> None:
        self._steuerung.automatik_setzen(bool(self.schalter_wert.get()))

    def _code_umschalten(self) -> None:
        self._code_sichtbar = not self._code_sichtbar
        self._zeichnen()

    def _code_neu(self) -> None:
        self._steuerung.code_neu()
        self._code_sichtbar = True
        self._zeichnen()

    def _jarvis(self, offen_id: str) -> None:
        text = self._steuerung.jarvis_uebernehmen(offen_id)
        if text and self._jarvis_oeffnen is not None:
            self._jarvis_oeffnen(text)

    # ------------------------------------------------------------------ Anzeige
    def _zeichnen(self) -> None:
        try:
            if not self.winfo_exists():
                self._steuerung.abbestellen(self._zeichnen)
                return
        except tk.TclError:
            self._steuerung.abbestellen(self._zeichnen)
            return
        dienst = self._steuerung.dienst
        self.status.configure(text=self._steuerung.zustand)
        self.schalter_wert.set(dienst.automatisch)
        self.pruefen_knopf.configure(state="disabled" if self._steuerung.beschaeftigt else "normal")
        code = self._steuerung.code()
        sichtbar = code if self._code_sichtbar else ("••••-••••" if code else "")
        self.code_label.configure(text=f"Befehlscode: {sichtbar or 'noch keiner (wird beim Einschalten erzeugt)'}")
        self.code_knopf.configure(text="Verbergen" if self._code_sichtbar else "Zeigen",
                                  state="normal" if code else "disabled")

        for kind in self.offen_liste.winfo_children():
            kind.destroy()
        offene = dienst.offene()
        if not offene:
            theme.hinweis(self.offen_liste, "Nichts offen.").pack(anchor="w")
        for offen in offene:
            zeile = ctk.CTkFrame(self.offen_liste, fg_color="transparent")
            zeile.pack(fill="x", pady=(0, 8))
            theme.text(zeile, _kurz(offen.betreff, 70), fett=True).pack(anchor="w")
            theme.hinweis(zeile, offen.beschreibung, wraplength=420).pack(anchor="w")
            if offen.text:
                theme.hinweis(zeile, "„" + _kurz(offen.text, 140) + "“", wraplength=420).pack(anchor="w")
            knoepfe = ctk.CTkFrame(zeile, fg_color="transparent")
            knoepfe.pack(anchor="w", pady=(2, 0))
            if offen.art == "jarvis":
                theme.knopf(knoepfe, "In Jarvis öffnen", lambda i=offen.id: self._jarvis(i), breite=130).pack(side="left")
            else:
                theme.knopf(knoepfe, "Ausführen", lambda i=offen.id: self._steuerung.bestaetigen(i),
                            breite=100).pack(side="left")
            theme.knopf(knoepfe, "Verwerfen", lambda i=offen.id: self._steuerung.verwerfen(i), breite=100).pack(
                side="left", padx=6)

        for kind in self.verlauf_liste.winfo_children():
            kind.destroy()
        verlauf = dienst.verlauf(40)
        if not verlauf:
            theme.hinweis(self.verlauf_liste, "Noch keine Aufträge bearbeitet.").pack(anchor="w")
        for eintrag in verlauf:
            try:
                zeit = datetime.fromisoformat(eintrag.zeit).strftime("%d.%m. %H:%M")
            except ValueError:
                zeit = eintrag.zeit
            zeile = ctk.CTkFrame(self.verlauf_liste, fg_color="transparent")
            zeile.pack(fill="x", pady=(0, 6))
            theme.text(zeile, f"{ma.SYMBOL.get(eintrag.status, '')} {zeit} · {_kurz(eintrag.betreff, 60)} – "
                              f"{eintrag.status}").pack(anchor="w")
            theme.hinweis(zeile, _kurz(eintrag.meldung, 300) + (f"  ({eintrag.antwort})" if eintrag.antwort else ""),
                          wraplength=420).pack(anchor="w")
        theme.nachfaerben(self)
