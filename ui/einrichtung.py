"""Sichtbarer Einrichtungsstatus (E41): Statuskarten für KI, Schule und Mail und die Seite „Einrichtung“.

Jede Karte beantwortet auf einen Blick: Wofür ist das? Ist es eingerichtet, funktioniert es? Was geht auch ohne?
Was ist der nächste Schritt? Die Knöpfe führen direkt dorthin (Einrichten, Verbindung testen, KI einrichten).
Die Seite trennt klar zwischen notwendigen Voraussetzungen (keine außer Windows) und optionalen Erweiterungen.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import customtkinter as ctk

from src.application.services import einrichtung as ein
from src.application.services.produkt import produkt
from ui import theme

_AMPEL_SYMBOL = {"ok": "●  ", "warnung": "▲  ", "fehler": "✖  ", "neutral": "○  "}
_AMPEL_TEXT = {"ok": "Funktioniert", "warnung": "Achtung", "fehler": "Problem", "neutral": "Optional"}


def ampel_farbe(ampel: str, grund: str) -> str:
    """Signalfarbe, die auf ``grund`` lesbar ist (für das Symbol; der Text bleibt in Textfarbe)."""
    signal = {"ok": theme.FARBE_OK, "warnung": theme.FARBE_WARNUNG, "fehler": theme.FARBE_FEHLER}.get(ampel)
    return theme.signal_lesbar(signal, grund) if signal else theme.rolle("text_gedaempft", "#bbbbbb")


@dataclass(frozen=True)
class Aktion:
    text: str
    befehl: Callable[[], None]


def bei_bedarf(status: ein.BereichStatus) -> bool:
    """Soll die Karte in ihrem Bereich (Jarvis, Schule, Kommunikation) erscheinen? Nur wenn etwas gebraucht wird:
    KI, wenn Jarvis nicht arbeiten kann; Schule/Mail nur bei einer Störung (fehlgeschlagen, offline). Was nicht
    eingerichtet ist, bietet der Bereich selbst an; die volle Übersicht steht unter Einstellungen → Einrichtung."""
    if status.bereich == "ki":
        return status.zustand not in (ein.BEREIT, ein.EINGERICHTET)
    return status.zustand in (ein.FEHLGESCHLAGEN, ein.OFFLINE)


class StatusKarte(ctk.CTkFrame):
    """Eine Karte je Bereich. ``aktualisieren(status, aktionen)`` baut den Inhalt neu (Farben der aktuellen Welt).
    Mit ``nur_bei_bedarf`` zeigt sie sich nur, wenn ``bei_bedarf`` zutrifft (Platz über ``platzieren``)."""

    def __init__(self, master, *, kompakt: bool = False, nur_bei_bedarf: bool = False):
        super().__init__(master, fg_color=theme.rolle("sidebar", "#326237"), corner_radius=theme.RADIUS_KARTE)
        self._kompakt, self._nur_bei_bedarf = kompakt, nur_bei_bedarf
        self._platz: dict | None = None
        self.grid_columnconfigure(1, weight=1)
        self.status: ein.BereichStatus | None = None
        self.knoepfe: dict[str, ctk.CTkButton] = {}
        self.meldung = theme.StatusZeile(self)

    def platzieren(self, **optionen) -> StatusKarte:
        self._platz = optionen
        self._sichtbarkeit()
        return self

    @property
    def gebraucht(self) -> bool:
        return not self._nur_bei_bedarf or (self.status is not None and bei_bedarf(self.status))

    def _sichtbarkeit(self) -> None:
        if self._platz is None:
            return
        if self.gebraucht:
            self.grid(**self._platz)
        else:
            self.grid_remove()

    def aktualisieren(self, status: ein.BereichStatus, aktionen: list[Aktion], meldung: str = "") -> None:
        self.status = status
        for kind in self.winfo_children():
            if kind is not self.meldung:
                kind.destroy()
        self.knoepfe.clear()
        grund = theme.rolle("sidebar", "#326237")
        text = theme.rolle("text", "white")
        ctk.CTkLabel(self, text=_AMPEL_SYMBOL[status.ampel], text_color=ampel_farbe(status.ampel, grund),
                     font=theme.schrift(theme.GROESSE_KARTENTITEL, True)).grid(
            row=0, column=0, sticky="nw", padx=(theme.ABSTAND_INNEN, 0), pady=(12, 0))
        kopf = f"{status.titel}  ·  {status.kurz}"
        ctk.CTkLabel(self, text=kopf, text_color=text, font=theme.schrift(theme.GROESSE_TEXT, True), anchor="w",
                     justify="left", wraplength=820).grid(row=0, column=1, sticky="w", pady=(12, 2))
        zeile = 1
        if not self._kompakt:
            for inhalt in (status.wofuer, status.erklaerung, status.ohne_verbindung):
                theme.hinweis(self, inhalt, wraplength=820).grid(row=zeile, column=1, sticky="w", pady=1)
                zeile += 1
        else:
            theme.hinweis(self, status.erklaerung, wraplength=820).grid(row=zeile, column=1, sticky="w", pady=1)
            zeile += 1
        leiste = ctk.CTkFrame(self, fg_color="transparent")
        leiste.grid(row=zeile, column=1, sticky="w", pady=(6, 4))
        for spalte, aktion in enumerate(aktionen):
            knopf = theme.knopf(leiste, aktion.text, aktion.befehl, breite=max(120, 9 * len(aktion.text)))
            knopf.grid(row=0, column=spalte, padx=(0, 8))
            self.knoepfe[aktion.text] = knopf
        self.meldung.grid(row=zeile + 1, column=1, sticky="w", pady=(0, 10))
        self.meldung.configure(text_color=text)
        self.meldung.zeige(meldung)
        self._sichtbarkeit()


class EinrichtungsSteuerung:
    """Hält den Stand (KI-Laufzeit, letzte Prüfungen) und füllt alle registrierten Statuskarten.

    Netzwerkprüfungen für Schule und Mail laufen nur auf Klick; die KI wird lokal (``localhost``) abgefragt."""

    def __init__(self, fenster, *, daten_pfad, schule_token_holen: Callable[[], str | None],
                 mail_config_holen: Callable[[], object], schule_oeffnen: Callable[[], None],
                 mail_oeffnen: Callable[[], None], ki_fenster_oeffnen: Callable[[], None],
                 ki_client=None, programm_suchen=None, bei_ki_status: Callable[[object], None] | None = None):
        from src.infrastructure.ai import ollama_einrichtung as oe
        from src.infrastructure.ai.ollama_client import OllamaClient
        from ui.hintergrund import Hintergrund

        self._fenster = fenster
        self._speicher = ein.PruefungsSpeicher(daten_pfad)
        self._schule_token_holen, self._mail_config_holen = schule_token_holen, mail_config_holen
        self._schule_oeffnen, self._mail_oeffnen, self._ki_fenster_oeffnen = schule_oeffnen, mail_oeffnen, ki_fenster_oeffnen
        self._client = ki_client or OllamaClient(timeout=2.0)
        self._programm_suchen = programm_suchen or oe.programm_finden
        self._arbeiter = Hintergrund(fenster)
        self._bei_ki_status = bei_ki_status
        self.laufzeit = None
        self._karten: dict[str, list[StatusKarte]] = {"ki": [], "schule": [], "mail": []}
        self._meldung: dict[str, str] = {}

    # ------------------------------------------------------------------ Status
    def status(self, bereich: str) -> ein.BereichStatus:
        if bereich == "ki":
            return ein.ki_status(self.laufzeit)
        if bereich == "schule":
            return ein.schule_status(bool(self._schule_token_holen()), self._speicher.holen("schule"))
        return ein.mail_status(self._mail_config_holen(), self._speicher.holen("mail"))

    def aktionen(self, bereich: str) -> list[Aktion]:
        if bereich == "ki":
            return [Aktion("KI einrichten …", self._ki_fenster_oeffnen), Aktion("Status prüfen", self.ki_pruefen)]
        zustand = self.status(bereich).zustand
        if bereich == "schule":
            if zustand == ein.NICHT_EINGERICHTET:
                return [Aktion("Schule einrichten …", self._schule_oeffnen)]
            return [Aktion("Verbindung testen", self.schule_testen), Aktion("Zur Schulseite", self._schule_oeffnen)]
        if zustand == ein.NICHT_EINGERICHTET:
            return [Aktion("Mail einrichten …", self._mail_oeffnen)]
        return [Aktion("Verbindung testen", self.mail_testen), Aktion("Zugangsdaten ändern …", self._mail_oeffnen)]

    def registrieren(self, bereich: str, karte: StatusKarte) -> StatusKarte:
        self._karten[bereich].append(karte)
        self._fuellen(bereich, karte)
        return karte

    def _fuellen(self, bereich: str, karte: StatusKarte) -> None:
        try:
            if karte.winfo_exists():
                karte.aktualisieren(self.status(bereich), self.aktionen(bereich), self._meldung.get(bereich, ""))
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Statuskarte %s nicht aktualisierbar", bereich)

    def aktualisieren(self, *bereiche: str) -> None:
        for bereich in bereiche or tuple(self._karten):
            for karte in list(self._karten[bereich]):
                self._fuellen(bereich, karte)

    # ------------------------------------------------------------------ Prüfungen
    def ki_pruefen(self) -> None:
        from src.infrastructure.ai import ollama_einrichtung as oe

        self._meldung["ki"] = "Prüfe die lokale KI-Laufzeit …"
        self.aktualisieren("ki")

        def fertig(laufzeit) -> None:
            self.laufzeit = laufzeit
            self._meldung["ki"] = ""
            self.aktualisieren("ki")
            if self._bei_ki_status is not None:
                self._bei_ki_status(laufzeit)

        def fehler(exc: Exception) -> None:
            self._meldung["ki"] = f"Prüfung fehlgeschlagen: {type(exc).__name__}"
            self.aktualisieren("ki")

        self._arbeiter.starten(lambda: oe.status_pruefen(self._client, self._programm_suchen), fertig, fehler,
                               name="einrichtung-ki")

    def _testen(self, bereich: str, arbeit: Callable[[], ein.Pruefung],
                rueckmeldung: Callable[[ein.Pruefung], None] | None = None) -> None:
        self._meldung[bereich] = "Teste die Verbindung …"
        self.aktualisieren(bereich)

        def fertig(pruefung: ein.Pruefung) -> None:
            self._speicher.merken(bereich, pruefung)
            self._meldung[bereich] = ""
            self.aktualisieren(bereich)
            if rueckmeldung is not None:
                rueckmeldung(pruefung)

        def fehler(exc: Exception) -> None:
            self._meldung[bereich] = f"Test fehlgeschlagen: {type(exc).__name__}: {exc}"[:240]
            self.aktualisieren(bereich)
            if rueckmeldung is not None:
                rueckmeldung(ein.Pruefung.jetzt(False, False, self._meldung[bereich]))

        self._arbeiter.starten(arbeit, fertig, fehler, name=f"einrichtung-{bereich}")

    def schule_testen(self, rueckmeldung: Callable[[ein.Pruefung], None] | None = None) -> None:
        token = self._schule_token_holen()
        if not token:
            self.aktualisieren("schule")
            return
        self._testen("schule", lambda: ein.schule_testen(token), rueckmeldung)

    def mail_testen(self, rueckmeldung: Callable[[ein.Pruefung], None] | None = None) -> None:
        config = self._mail_config_holen()
        if not getattr(config, "ist_konfiguriert", False):
            self.aktualisieren("mail")
            return
        self._testen("mail", lambda: ein.mail_testen(config), rueckmeldung)

    def zugang_geaendert(self, bereich: str) -> None:
        """Nach Speichern/Entfernen von Zugangsdaten: alte Prüfung verwerfen (sie galt den alten Daten)."""
        self._speicher.merken(bereich, None)
        self._meldung.pop(bereich, None)
        self.aktualisieren(bereich)


class EinrichtungsSeite(ctk.CTkFrame):
    """Seite „Einrichtung“: Voraussetzungen und alle optionalen Verbindungen auf einen Blick."""

    def __init__(self, master, *, farbe_hintergrund: str, steuerung: EinrichtungsSteuerung,
                 weitere: list[Aktion] | None = None):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        rolle = ctk.CTkScrollableFrame(self, fg_color=farbe_hintergrund, corner_radius=0)
        rolle.grid(row=0, column=0, sticky="nsew")
        rolle.grid_columnconfigure(0, weight=1)
        self._steuerung = steuerung
        theme.seitentitel(rolle, "Einrichtung").grid(row=0, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(15, 4))
        hinweis = ctk.CTkLabel(rolle, text=ein.NOTWENDIG, text_color=theme.rolle("text_hintergrund", "black"),
                               font=theme.schrift(theme.GROESSE_TEXT), justify="left", anchor="w", wraplength=950)
        hinweis.grid(row=1, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(0, 10))
        theme.umbruch_folgt_breite(hinweis, 1100, bezug=rolle)
        self.karten: dict[str, StatusKarte] = {}
        for zeile, bereich in enumerate(("ki", "schule", "mail"), start=2):
            karte = StatusKarte(rolle)
            karte.grid(row=zeile, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
            self.karten[bereich] = steuerung.registrieren(bereich, karte)
        self._leiste = ctk.CTkFrame(rolle, fg_color="transparent")
        self._leiste.grid(row=10, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(10, 4))
        self.aktionen: list[Aktion] = []
        for aktion in weitere or ():
            self.aktion_hinzufuegen(aktion)
        support = ctk.CTkLabel(rolle, text=produkt().support_text(), text_color=theme.rolle("text_hintergrund", "black"),
                               font=theme.schrift(theme.GROESSE_HINWEIS), justify="left", anchor="w", wraplength=950)
        support.grid(row=11, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(6, 16))

    def aktion_hinzufuegen(self, aktion: Aktion) -> None:
        theme.knopf(self._leiste, aktion.text, aktion.befehl, breite=max(140, 9 * len(aktion.text))).grid(
            row=0, column=len(self.aktionen), padx=(0, 8))
        self.aktionen.append(aktion)

    def aktualisieren(self) -> None:
        self._steuerung.aktualisieren()
