"""Einstellungsbereich „KI & Jarvis“: Anbieter, Modellwahl, Verbrauch, Berechtigungen, Protokoll.

Reine Oberfläche: Alle Entscheidungen und Daten kommen aus ``ModelManager`` und
``ToolRegistry``. Netzwerkzugriffe laufen in Hintergrund-Threads; die Oberfläche
wird ausschließlich über ``after`` im Tk-Hauptthread aktualisiert.
"""
from __future__ import annotations

import logging
import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk

from src.infrastructure.ai.model_manager import EigenerEndpunkt
from src.infrastructure.ai.routing import (
    MODUS_CLOUD_BEVORZUGT,
    MODUS_LOKAL_BEVORZUGT,
    MODUS_NUR_LOKAL,
    RoutingRichtlinie,
)
from src.infrastructure.ai.tool_registry import ERLAUBT, FRAGEN, GESPERRT
from ui import theme
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)

_MODUS_TEXT = {MODUS_NUR_LOKAL: "Nur lokal", MODUS_LOKAL_BEVORZUGT: "Lokal bevorzugt", MODUS_CLOUD_BEVORZUGT: "Cloud bevorzugt"}
_TEXT_MODUS = {text: modus for modus, text in _MODUS_TEXT.items()}
_KEIN_MODELL = "– keines –"
_STUFEN_TEXT = {ERLAUBT: "Erlaubt", FRAGEN: "Nachfragen", GESPERRT: "Gesperrt"}
_TEXT_STUFE = {text: stufe for stufe, text in _STUFEN_TEXT.items()}
_RISIKO_TEXT = {"lesen": "liest", "schreiben": "ändert DLive-Daten", "kritisch": "wirkt nach außen"}


class KIEinstellungen(ctk.CTkFrame):
    def __init__(
        self,
        master,
        *,
        laufzeit: Any,                 # LocalAIManager
        werkzeug_register: Any,        # ToolRegistry
        farbe_karte: str,
        bei_katalog_aenderung: Callable[[], None] | None = None,
        cloud_erlaubt: bool = True,     # Rollenrecht des Kontos; die Sperre selbst sitzt in der KI-Laufzeit
        ki_einrichten: Callable[[], None] | None = None,   # E41: Fenster „KI einrichten“ (Modelle installieren/wählen)
    ):
        super().__init__(master, fg_color="transparent")
        self._laufzeit = laufzeit
        self._manager = laufzeit.model_manager
        self._werkzeuge = werkzeug_register
        self._farbe = farbe_karte
        self._bei_katalog_aenderung = bei_katalog_aenderung
        self._cloud_erlaubt = cloud_erlaubt
        self._ki_einrichten = ki_einrichten
        self._arbeiter = Hintergrund(self)
        self._anbieter_status: dict[str, theme.StatusZeile] = {}
        self._schluessel_felder: dict[str, ctk.CTkEntry] = {}
        self.grid_columnconfigure(0, weight=1)

        self._anbieter_karte = theme.Karte(
            self, "KI-Anbieter",
            ("Lokale Modelle laufen über Ollama auf diesem Gerät. Cloud-Anbieter sind optional: Ein Schlüssel "
             "wird vom Betriebssystem geschützt gespeichert und nie im Klartext abgelegt.") if cloud_erlaubt else
            ("Dieses Konto ist auf lokale Modelle beschränkt: Jarvis antwortet ausschließlich über Ollama auf diesem "
             "Gerät. Cloud-Anbieter kann die Verwaltung (Besitzer) über die Rolle des Kontos freigeben."),
            farbe=farbe_karte)
        self._anbieter_karte.grid(row=0, column=0, sticky="ew", pady=(0, theme.ABSTAND_KARTEN))
        self._anbieter_aufbauen()

        if cloud_erlaubt:
            self._routing_karte = theme.Karte(
                self, "Modellwahl",
                "Legt fest, wann Jarvis ein Cloud-Modell verwenden darf. Ohne Änderung verlässt keine Anfrage dieses Gerät. "
                "Jede Entscheidung wird im Jarvis-Protokoll begründet.",
                farbe=farbe_karte)
            self._routing_karte.grid(row=1, column=0, sticky="ew", pady=theme.ABSTAND_KARTEN)
            self._routing_aufbauen()

        self._verbrauch_karte = theme.Karte(
            self, "KI-Verbrauch (30 Tage)",
            "Gezählt werden nur Aufrufe, Tokens und Dauer – keine Inhalte. Kosten erscheinen nur, wenn du für ein "
            "Modell einen Preis hinterlegt hast; sonst steht dort „unbekannt“.",
            farbe=farbe_karte)
        self._verbrauch_karte.grid(row=2, column=0, sticky="ew", pady=theme.ABSTAND_KARTEN)
        self._verbrauch_aufbauen()

        self._rechte_karte = theme.Karte(
            self, "Jarvis-Berechtigungen",
            "Was Jarvis selbstständig tun darf. „Nachfragen“ zeigt vor jeder Ausführung einen Bestätigungsdialog.",
            farbe=farbe_karte)
        self._rechte_karte.grid(row=3, column=0, sticky="ew", pady=theme.ABSTAND_KARTEN)
        self._rechte_aufbauen()

        self._protokoll_karte = theme.Karte(
            self, "Aktionsprotokoll",
            "Die letzten Werkzeugaufrufe von Jarvis mit Entscheidung und Ergebnis. Inhalte werden nicht protokolliert.",
            farbe=farbe_karte)
        self._protokoll_karte.grid(row=4, column=0, sticky="ew", pady=(theme.ABSTAND_KARTEN, 0))
        self._protokoll_aufbauen()

    # ================================================================== Anbieter
    def _anbieter_aufbauen(self) -> None:
        rahmen = self._anbieter_karte.inhalt
        for kind in rahmen.winfo_children():
            kind.destroy()
        self._anbieter_status.clear()
        self._schluessel_felder.clear()
        rahmen.grid_columnconfigure(1, weight=1)

        keys = self._manager._keys
        speicher = getattr(keys, "speicherort", "geschützter Speicher")
        dauerhaft = getattr(keys, "dauerhaft", True)
        theme.hinweis(
            rahmen,
            f"Schlüsselspeicher: {speicher}" if dauerhaft else
            "⚠ Kein sicherer Schlüsselspeicher gefunden – Schlüssel gelten nur bis zum Beenden von DLive. "
            "Unter Linux/macOS hilft: pip install keyring",
            wraplength=900,
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        zeile = 1
        for provider in self._manager.anbieter():
            if not provider.lokal and not self._cloud_erlaubt:
                continue
            theme.text(rahmen, provider.bezeichnung, fett=True).grid(row=zeile, column=0, sticky="w", pady=(6, 0))
            status = theme.StatusZeile(rahmen)
            status.grid(row=zeile + 1, column=0, columnspan=4, sticky="w", pady=(0, 4))
            self._anbieter_status[provider.id] = status
            if provider.lokal:
                status.zeige("Keine Zugangsdaten nötig. Modelle installieren und auswählen: „KI einrichten …“.")
                if self._ki_einrichten is not None:
                    theme.knopf(rahmen, "KI einrichten …", self._ki_einrichten, breite=140).grid(
                        row=zeile, column=2, padx=(0, 6), pady=(6, 0))
            else:
                feld = ctk.CTkEntry(rahmen, show="*", placeholder_text=(
                    "Schlüssel gespeichert – zum Ändern neu eingeben" if provider.konfiguriert() else "API-Schlüssel eingeben"))
                feld.grid(row=zeile, column=1, sticky="ew", padx=10, pady=(6, 0))
                self._schluessel_felder[provider.id] = feld
                theme.knopf(rahmen, "Speichern", lambda p=provider.id: self._schluessel_speichern(p), breite=90).grid(
                    row=zeile, column=2, padx=(0, 6), pady=(6, 0))
                status.zeige("Eingerichtet." if provider.konfiguriert() else "Nicht eingerichtet.")
            theme.knopf(rahmen, "Verbindung prüfen", lambda p=provider.id: self._verbindung_pruefen(p), breite=140).grid(
                row=zeile, column=3, pady=(6, 0))
            zeile += 2

        if not self._cloud_erlaubt:
            theme.nachfaerben(rahmen)
            return
        from src.infrastructure.ai.providers.anthropic_provider import AnthropicProvider
        if not AnthropicProvider.sdk_installiert():
            theme.hinweis(rahmen, "Für Anthropic fehlt das optionale Paket: pip install anthropic").grid(
                row=zeile, column=0, columnspan=4, sticky="w")
            zeile += 1

        # --- eigener OpenAI-kompatibler Endpunkt ---
        theme.text(rahmen, "Eigener Endpunkt (OpenAI-kompatibel)", fett=True).grid(
            row=zeile, column=0, columnspan=4, sticky="w", pady=(14, 2))
        eingabe = ctk.CTkFrame(rahmen, fg_color="transparent")
        eingabe.grid(row=zeile + 1, column=0, columnspan=4, sticky="ew")
        eingabe.grid_columnconfigure(2, weight=1)
        self._endpunkt_id = ctk.CTkEntry(eingabe, width=130, placeholder_text="kennung")
        self._endpunkt_id.grid(row=0, column=0, padx=(0, 6))
        self._endpunkt_name = ctk.CTkEntry(eingabe, width=160, placeholder_text="Anzeigename")
        self._endpunkt_name.grid(row=0, column=1, padx=(0, 6))
        self._endpunkt_url = ctk.CTkEntry(eingabe, placeholder_text="https://…/v1")
        self._endpunkt_url.grid(row=0, column=2, sticky="ew", padx=(0, 6))
        theme.knopf(eingabe, "Hinzufügen", self._endpunkt_hinzufuegen, breite=100).grid(row=0, column=3)
        for index, endpunkt in enumerate(self._manager.eigene_endpunkte()):
            theme.hinweis(eingabe, f"{endpunkt.name} ({endpunkt.id}) – {endpunkt.basis_url}").grid(
                row=index + 1, column=0, columnspan=3, sticky="w", pady=(6, 0))
            theme.gefahr_knopf(eingabe, "Entfernen", lambda e=endpunkt.id: self._endpunkt_entfernen(e), breite=100).grid(
                row=index + 1, column=3, pady=(6, 0))
        theme.nachfaerben(rahmen)          # wird nach Änderungen neu aufgebaut

    def _schluessel_speichern(self, anbieter_id: str) -> None:
        feld = self._schluessel_felder[anbieter_id]
        wert = feld.get().strip()
        try:
            self._manager.schluessel_setzen(anbieter_id, wert)
        except Exception as exc:
            log.exception("Schlüssel konnte nicht gespeichert werden")
            self._anbieter_status[anbieter_id].zeige(f"Nicht gespeichert: {exc}", "fehler")
            return
        feld.delete(0, tk.END)
        feld.configure(placeholder_text="Schlüssel gespeichert – zum Ändern neu eingeben" if wert else "API-Schlüssel eingeben")
        self._anbieter_status[anbieter_id].zeige(
            "Schlüssel gespeichert. „Verbindung prüfen“ testet ihn." if wert else "Schlüssel entfernt.", "ok")
        self._katalog_geaendert()

    def _verbindung_pruefen(self, anbieter_id: str) -> None:
        status = self._anbieter_status[anbieter_id]
        status.zeige("Prüfe Verbindung …", "laedt")

        def fertig(ergebnis) -> None:
            status.zeige(ergebnis.meldung, "ok" if ergebnis.ok else "fehler")
            self._katalog_geaendert()

        def fehlgeschlagen(exc: Exception) -> None:      # nie ohne Rückmeldung enden
            log.error("Verbindungstest fehlgeschlagen: %s", exc)
            status.zeige(f"Unerwarteter Fehler: {type(exc).__name__}", "fehler")

        self._arbeiter.starten(lambda: self._manager.verbindung_pruefen(anbieter_id), fertig, fehlgeschlagen,
                               name=f"ki-test-{anbieter_id}")

    def _endpunkt_hinzufuegen(self) -> None:
        endpunkt = EigenerEndpunkt(
            id=self._endpunkt_id.get().strip().lower(),
            name=self._endpunkt_name.get().strip() or self._endpunkt_id.get().strip(),
            basis_url=self._endpunkt_url.get().strip(),
        )
        try:
            self._manager.eigenen_endpunkt_speichern(endpunkt)
        except ValueError as exc:
            messagebox.showerror("Endpunkt nicht gespeichert", str(exc))
            return
        self._anbieter_aufbauen()
        self._katalog_geaendert()

    def _endpunkt_entfernen(self, endpunkt_id: str) -> None:
        if not messagebox.askyesno("Endpunkt entfernen", f"„{endpunkt_id}“ samt gespeichertem Schlüssel entfernen?"):
            return
        self._manager.eigenen_endpunkt_entfernen(endpunkt_id)
        self._anbieter_aufbauen()
        self._katalog_geaendert()

    # ================================================================== Routing
    def _routing_aufbauen(self) -> None:
        rahmen = self._routing_karte.inhalt
        rahmen.grid_columnconfigure(1, weight=1)
        richtlinie = self._manager.richtlinie

        self._modus = ctk.CTkSegmentedButton(rahmen, values=list(_TEXT_MODUS), command=lambda _: self._routing_speichern())
        self._modus.set(_MODUS_TEXT[richtlinie.modus])
        self._modus.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        theme.text(rahmen, "Schnelles Modell (einfache Aufgaben)").grid(row=1, column=0, sticky="w", pady=3)
        self._schnell = ctk.CTkOptionMenu(rahmen, values=[_KEIN_MODELL], width=320, command=lambda _: self._routing_speichern())
        self._schnell.grid(row=1, column=1, sticky="w", padx=10, pady=3)
        theme.text(rahmen, "Starkes Modell (Code, Analyse, Planung)").grid(row=2, column=0, sticky="w", pady=3)
        self._stark = ctk.CTkOptionMenu(rahmen, values=[_KEIN_MODELL], width=320, command=lambda _: self._routing_speichern())
        self._stark.grid(row=2, column=1, sticky="w", padx=10, pady=3)

        self._vertraulich = ctk.CTkSwitch(
            rahmen, text="Vertrauliche Inhalte (Passwörter, Bankdaten, Gesundheit, E-Mails) nie an Cloud-Modelle senden",
            text_color=theme.TEXT_AUF_KARTE, command=self._routing_speichern)
        self._vertraulich.grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 4))
        if richtlinie.vertrauliches_nur_lokal:
            self._vertraulich.select()
        self._routing_status = theme.StatusZeile(rahmen)
        self._routing_status.grid(row=4, column=0, columnspan=2, sticky="w")
        self._modellmenues_fuellen()

    def _modellmenues_fuellen(self) -> None:
        if not self._cloud_erlaubt:
            return
        richtlinie = self._manager.richtlinie
        referenzen = sorted(modell.referenz for modell in self._manager.katalog(nur_cloud=True))
        for menue, aktuell in ((self._schnell, richtlinie.schnell_modell), (self._stark, richtlinie.stark_modell)):
            werte = [_KEIN_MODELL, *referenzen]
            if aktuell and aktuell not in werte:
                werte.append(aktuell)   # gespeicherte Wahl bleibt sichtbar, auch wenn der Katalog noch leer ist
            menue.configure(values=werte)
            menue.set(aktuell or _KEIN_MODELL)
        if not referenzen:
            self._routing_status.zeige(
                "Noch keine Cloud-Modelle geladen. Schlüssel speichern und „Verbindung prüfen“ füllt die Auswahl.")
        else:
            self._routing_status.zeige(f"{len(referenzen)} Cloud-Modell(e) wählbar.")

    def _routing_speichern(self) -> None:
        def wahl(menue) -> str:
            wert = menue.get()
            return "" if wert == _KEIN_MODELL else wert

        richtlinie = RoutingRichtlinie(
            modus=_TEXT_MODUS.get(self._modus.get(), MODUS_NUR_LOKAL),
            schnell_modell=wahl(self._schnell), stark_modell=wahl(self._stark),
            vertrauliches_nur_lokal=bool(self._vertraulich.get()),
        )
        self._manager.richtlinie_setzen(richtlinie)
        if richtlinie.modus != MODUS_NUR_LOKAL and not (richtlinie.schnell_modell or richtlinie.stark_modell):
            self._routing_status.zeige("Gespeichert – solange kein Cloud-Modell gewählt ist, antwortet weiter das lokale Modell.", "warnung")
        else:
            self._routing_status.zeige("Gespeichert.", "ok")

    # ================================================================== Verbrauch
    def _verbrauch_aufbauen(self) -> None:
        rahmen = self._verbrauch_karte.inhalt
        self._verbrauch_tabelle = theme.Tabelle(rahmen, ["Anbieter", "Modell", "Aufrufe", "Fehler", "Tokens ein / aus", "Ø Dauer", "Kosten"])
        self._verbrauch_tabelle.grid(row=0, column=0, sticky="ew")
        leiste = ctk.CTkFrame(rahmen, fg_color="transparent")
        leiste.grid(row=1, column=0, sticky="w", pady=(10, 0))
        theme.knopf(leiste, "Aktualisieren", self.verbrauch_aktualisieren, breite=110).grid(row=0, column=0, padx=(0, 12))
        self._preis_modell = ctk.CTkEntry(leiste, width=240, placeholder_text="Modell, z. B. anthropic:claude-…")
        self._preis_modell.grid(row=0, column=1, padx=(0, 6))
        self._preis_ein = ctk.CTkEntry(leiste, width=110, placeholder_text="$ / 1 Mio. ein")
        self._preis_ein.grid(row=0, column=2, padx=(0, 6))
        self._preis_aus = ctk.CTkEntry(leiste, width=110, placeholder_text="$ / 1 Mio. aus")
        self._preis_aus.grid(row=0, column=3, padx=(0, 6))
        theme.knopf(leiste, "Preis speichern", self._preis_speichern, breite=120).grid(row=0, column=4)
        self._verbrauch_status = theme.StatusZeile(rahmen)
        self._verbrauch_status.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.verbrauch_aktualisieren()

    def verbrauch_aktualisieren(self) -> None:
        zeilen = []
        for z in self._manager.verbrauch.zusammenfassung(30):
            kosten = "unbekannt" if z.kosten_usd is None else ("lokal" if z.anbieter == "ollama" else f"{z.kosten_usd:.4f} $")
            zeilen.append([z.anbieter, z.modell, z.aufrufe, z.fehler,
                           f"{z.eingabe_tokens:,} / {z.ausgabe_tokens:,}".replace(",", "."),
                           f"{z.mittlere_dauer_ms / 1000:.1f} s", kosten])
        self._verbrauch_tabelle.setze(zeilen, "Noch keine KI-Aufrufe in den letzten 30 Tagen.")

    def _preis_speichern(self) -> None:
        referenz = self._preis_modell.get().strip()
        try:
            ein = float(self._preis_ein.get().replace(",", "."))
            aus = float(self._preis_aus.get().replace(",", "."))
            if not referenz:
                raise ValueError
            self._manager.preis_setzen(referenz, ein, aus)
        except ValueError:
            self._verbrauch_status.zeige("Bitte Modell und zwei nicht-negative Zahlen eingeben.", "fehler")
            return
        self._verbrauch_status.zeige(f"Preis für {referenz} gespeichert (gilt für künftige Aufrufe).", "ok")

    # ================================================================== Berechtigungen
    def _rechte_aufbauen(self) -> None:
        rahmen = self._rechte_karte.inhalt
        rahmen.grid_columnconfigure(1, weight=1)
        for zeile, spec in enumerate(self._werkzeuge.alle()):
            theme.text(rahmen, spec.name, fett=True).grid(row=zeile, column=0, sticky="w", pady=2)
            theme.hinweis(rahmen, f"{spec.modul} · {_RISIKO_TEXT.get(spec.risiko.value, spec.risiko.value)} · {spec.beschreibung}",
                          wraplength=560).grid(row=zeile, column=1, sticky="w", padx=10)
            menue = ctk.CTkOptionMenu(rahmen, values=list(_TEXT_STUFE), width=130,
                                      command=lambda wert, n=spec.name: self._werkzeuge.berechtigungen.setzen(n, _TEXT_STUFE[wert]))
            menue.set(_STUFEN_TEXT[self._werkzeuge.berechtigungen.stufe(spec)])
            menue.grid(row=zeile, column=2, pady=2)

    # ================================================================== Protokoll
    def _protokoll_aufbauen(self) -> None:
        rahmen = self._protokoll_karte.inhalt
        self._protokoll_tabelle = theme.Tabelle(rahmen, ["Zeit (UTC)", "Werkzeug", "Bereich", "Entscheidung", "Ergebnis"])
        self._protokoll_tabelle.grid(row=0, column=0, sticky="ew")
        theme.knopf(rahmen, "Aktualisieren", self.protokoll_aktualisieren, breite=110).grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.protokoll_aktualisieren()

    def protokoll_aktualisieren(self) -> None:
        zeilen = [
            [e.get("zeit", "")[:19].replace("T", " "), e.get("werkzeug", ""), e.get("modul", ""), e.get("entscheidung", ""),
             "ausgeführt" if e.get("erfolg") else f"nicht ausgeführt ({e.get('fehlerart') or 'Fehler'})"]
            for e in self._werkzeuge.protokoll.lesen(25)
        ]
        self._protokoll_tabelle.setze(zeilen, "Jarvis hat noch kein Werkzeug verwendet.")

    # ================================================================== Hilfen
    def aktualisieren(self) -> None:
        """Beim Öffnen der Einstellungsseite aufrufen."""
        self.verbrauch_aktualisieren()
        self.protokoll_aktualisieren()

    def _katalog_geaendert(self) -> None:
        self._modellmenues_fuellen()
        if self._bei_katalog_aenderung is not None:
            self._bei_katalog_aenderung()
