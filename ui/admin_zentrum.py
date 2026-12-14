"""Administrationszentrum: Kennzahlen, Konten, Systemstatus, Protokolle.

Sichtbar nur für Konten mit Verwaltungsrechten; jede Datenabfrage prüft das Recht
zusätzlich im Service. Angezeigt werden ausschließlich Verwaltungs- und
Zähldaten – Inhalte anderer Konten sind von hier aus nicht erreichbar.

E41: Ohne Konten (Einzelnutzer) heißt die Seite „System & Diagnose“ – es gibt dort
keine Administrator-Registrierung, nur den Weg „DLife mit Passwort schützen“
(Besitzerkonto). Neue Konten bekommen nie Verwaltungsrechte; „Mitverwaltung“ vergibt
nur der Besitzer mit seinem Passwort.
"""
from __future__ import annotations

import logging
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk

from src.application.services import telemetrie
from src.application.services.benutzer import (
    BESITZER_TITEL,
    RECHT_NUTZER_VERWALTEN,
    RECHT_SYSTEM_EINSEHEN,
    ROLLEN,
    ROLLEN_BEIM_ANLEGEN,
    Benutzer,
    BenutzerVerwaltung,
)
from src.core.logging_setup import letzte_logzeilen
from src.infrastructure.ai.usage_store import UsageStore
from ui import theme
from ui.anmeldung import passwort_dialog
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)

_ROLLEN_TITEL = {schluessel: str(daten["titel"]) for schluessel, daten in ROLLEN.items()}
_TITEL_ROLLE = {titel: schluessel for schluessel, titel in _ROLLEN_TITEL.items()}


def _balken(wert: int, maximum: int, breite: int = 24) -> str:
    return "█" * max(1 if wert else 0, round(breite * wert / maximum)) if maximum else ""


class AdminZentrum(ctk.CTkFrame):
    def __init__(
        self, master, *, akteur: Benutzer, mehrbenutzer: bool, verwaltung: BenutzerVerwaltung,
        zaehler: telemetrie.Nutzungszaehler, farbe_hintergrund: str, farbe_karte: str,
        api_status: Callable[[], list[tuple[str, bool, str]]], konto_einrichten: Callable[[], None],
    ):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0)
        self._akteur, self._mehrbenutzer = akteur, mehrbenutzer
        self._verwaltung, self._zaehler = verwaltung, zaehler
        self._api_status, self._konto_einrichten = api_status, konto_einrichten
        self._farbe = farbe_karte
        self._arbeiter = Hintergrund(self)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        rolle = ctk.CTkScrollableFrame(self, fg_color=farbe_hintergrund, corner_radius=0)
        rolle.grid(row=0, column=0, sticky="nsew")
        rolle.grid_columnconfigure(0, weight=1)
        self._rolle = rolle

        kopf = ctk.CTkFrame(rolle, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=(15, 10))
        self.titel = "Administration" if mehrbenutzer else "System & Diagnose"
        theme.seitentitel(kopf, self.titel).grid(row=0, column=0, sticky="w", padx=(0, 20))
        theme.knopf(kopf, "Aktualisieren", self.aktualisieren, breite=120).grid(row=0, column=1)

        self._kennzahlen = self._karte(1, "Nutzung", "Summen über alle Konten der letzten 30 Tage. Gezählt wird nur, dass ein Bereich "
                                       "geöffnet wurde – keine Inhalte, keine Uhrzeiten. Bei wenigen Konten lassen Summen "
                                       "Rückschlüsse auf Einzelne zu.")
        self._kennzahl_text = theme.text(self._kennzahlen.inhalt, "", justify="left")
        self._kennzahl_text.grid(row=0, column=0, sticky="w")
        self._modul_tabelle = theme.Tabelle(self._kennzahlen.inhalt, ["Bereich", "Aufrufe (30 Tage)", "Anteil"])
        self._modul_tabelle.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self._verlauf = theme.hinweis(self._kennzahlen.inhalt, "", wraplength=1000)
        self._verlauf.grid(row=2, column=0, sticky="w", pady=(10, 0))

        self._konten = self._karte(2, "Benutzerkonten", "Rollen bestimmen, was ein Konto darf. Passwörter sind nur als Hash gespeichert und "
                                   "nicht einsehbar; ein Administrator kann sie zurücksetzen, aber nicht lesen.")
        self._konten_rahmen = ctk.CTkFrame(self._konten.inhalt, fg_color="transparent")
        self._konten_rahmen.grid(row=0, column=0, sticky="ew")
        self._konten_status = theme.StatusZeile(self._konten.inhalt)
        self._konten_status.grid(row=1, column=0, sticky="w", pady=(8, 0))

        self._ki = self._karte(3, "KI-Nutzung aller Konten (30 Tage)", "Aus den Verbrauchszählern der Konten: nur Aufrufe, Tokens, Fehler und Kosten.")
        self._ki_tabelle = theme.Tabelle(self._ki.inhalt, ["Anbieter", "Modell", "Aufrufe", "Fehler", "Tokens ein / aus", "Kosten"])
        self._ki_tabelle.grid(row=0, column=0, sticky="ew")

        self._system = self._karte(4, "System", "")
        self._system_text = theme.text(self._system.inhalt, "", justify="left", wraplength=1000)
        self._system_text.grid(row=0, column=0, sticky="w")
        self._api_tabelle = theme.Tabelle(self._system.inhalt, ["Schnittstelle", "Status", "Hinweis"])
        self._api_tabelle.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        theme.knopf(self._system.inhalt, "Schnittstellen jetzt prüfen", self._api_pruefen, breite=200).grid(row=2, column=0, sticky="w", pady=(8, 0))
        self._api_meldung = theme.StatusZeile(self._system.inhalt)
        self._api_meldung.grid(row=3, column=0, sticky="w")

        self._fehler = self._karte(5, "Fehlerprotokoll", "Warnungen und Fehler aus Daten/System/logs/dlive.log. Zugangsdaten werden beim "
                                   "Schreiben des Protokolls entfernt. Die Einsicht wird im Audit vermerkt.")
        self._fehler_box = ctk.CTkTextbox(self._fehler.inhalt, height=180, wrap="none")
        self._fehler_box.grid(row=0, column=0, sticky="ew")
        theme.knopf(self._fehler.inhalt, "Protokoll anzeigen", self._fehler_laden, breite=160).grid(row=1, column=0, sticky="w", pady=(8, 0))

        self._audit = self._karte(6, "Audit: Administratoraktionen", "Wer hat wann welches Konto verändert. Nicht löschbar aus der Oberfläche.")
        self._audit_tabelle = theme.Tabelle(self._audit.inhalt, ["Zeit (UTC)", "Akteur", "Aktion", "Ziel", "Details"])
        self._audit_tabelle.grid(row=0, column=0, sticky="ew")

    def _karte(self, zeile: int, titel: str, untertitel: str) -> theme.Karte:
        karte = theme.Karte(self._rolle, titel, untertitel, farbe=self._farbe)
        karte.grid(row=zeile, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        return karte

    # ------------------------------------------------------------------ Laden
    def aktualisieren(self) -> None:
        if not self._akteur.darf(RECHT_SYSTEM_EINSEHEN):
            return
        self._kennzahlen_laden()
        self._konten_laden()
        self._ki_laden()
        self._system_laden()
        self._audit_laden()

    def _konten_liste(self) -> list[Benutzer]:
        return self._verwaltung.liste(self._akteur) if self._mehrbenutzer else []

    def _kennzahlen_laden(self) -> None:
        konten = self._konten_liste()
        k = self._zaehler.kennzahlen(registriert=len(konten) if self._mehrbenutzer else 1)
        zeilen = self._logzeilen()
        fehler, warnungen = telemetrie.fehler_im_protokoll(zeilen)
        self._kennzahl_text.configure(text=(
            f"Registrierte Konten: {k.registriert}      Aktiv (7 Tage): {k.aktiv_7_tage}      Aktiv (30 Tage): {k.aktiv_30_tage}\n"
            f"Programmstarts (30 Tage): {k.starts_30_tage}      Fehler / Warnungen im Protokoll (24 h): {fehler} / {warnungen}"
        ))
        gesamt = sum(anzahl for _, anzahl in k.modul_aufrufe_30_tage)
        self._modul_tabelle.setze(
            [[modul, anzahl, f"{_balken(anzahl, gesamt)} {100 * anzahl // gesamt} %"] for modul, anzahl in k.modul_aufrufe_30_tage],
            "Noch keine Nutzungsdaten.")
        hoechst = max((anzahl for _, anzahl in k.aufrufe_je_tag), default=0)
        self._verlauf.configure(text="Aufrufe je Tag (14 Tage):  " + "  ".join(
            f"{tag[8:10]}.{tag[5:7]}. {anzahl}" for tag, anzahl in k.aufrufe_je_tag if anzahl) if hoechst else "Aufrufe je Tag: noch keine.")
        self._aktive_tage = k.aktive_tage_je_konto

    def _konten_laden(self) -> None:
        for kind in self._konten_rahmen.winfo_children():
            kind.destroy()
        rahmen = self._konten_rahmen
        if not self._mehrbenutzer:
            theme.hinweis(rahmen, "DLife ist nicht mit einem Passwort geschützt: Es gibt kein Konto, keine Anmeldung und "
                                  "keinen Administrator – wer DLife an diesem Rechner öffnet, sieht diese Daten. Mit "
                                  "„DLife mit Passwort schützen“ legst du dein Besitzerkonto an: Es behält alle bisherigen "
                                  "Daten, danach fragt DLife bei jedem Start nach dem Passwort. Weitere Konten (z. B. für "
                                  "Familienmitglieder) bekommen eigene, getrennte Datenordner und nie Verwaltungsrechte.",
                          wraplength=1000).grid(row=0, column=0, sticky="w")
            theme.knopf(rahmen, "DLife mit Passwort schützen …", self._konto_einrichten, breite=240).grid(
                row=1, column=0, sticky="w", pady=(10, 0))
            theme.nachfaerben(rahmen)
            return
        for spalte, titel in enumerate(["Name", "Rolle", "Status", "Letzte Anmeldung", "Aktive Tage (30)", "Speicher", ""]):
            theme.text(rahmen, titel, fett=True).grid(row=0, column=spalte, sticky="w", padx=(0, 14), pady=(0, 4))
        for zeile, konto in enumerate(self._konten_liste(), start=1):
            theme.text(rahmen, konto.name + ("  (du)" if konto.id == self._akteur.id else "")).grid(row=zeile, column=0, sticky="w", padx=(0, 14))
            if konto.ist_besitzer:                     # der Besitzer behält seine Rolle (E41)
                theme.text(rahmen, BESITZER_TITEL).grid(row=zeile, column=1, sticky="w", padx=(0, 14), pady=2)
            else:
                menue = ctk.CTkOptionMenu(rahmen, values=self._rollen_auswahl(konto), width=250,
                                          command=lambda titel, k=konto: self._rolle_waehlen(k, _TITEL_ROLLE[titel]))
                menue.set(_ROLLEN_TITEL.get(konto.rolle, konto.rolle))
                menue.grid(row=zeile, column=1, sticky="w", padx=(0, 14), pady=2)
            theme.text(rahmen, "aktiv" if konto.aktiv else "deaktiviert").grid(row=zeile, column=2, sticky="w", padx=(0, 14))
            theme.text(rahmen, ortszeit(konto.letzte_anmeldung) or "nie").grid(row=zeile, column=3, sticky="w", padx=(0, 14))
            theme.text(rahmen, str(getattr(self, "_aktive_tage", {}).get(konto.id, 0))).grid(row=zeile, column=4, sticky="w", padx=(0, 14))
            groesse = telemetrie.ordnergroesse_mb(konto.datenordner, ausser=("System", "Benutzer") if konto.primaer else ())
            theme.text(rahmen, f"{groesse} MB").grid(row=zeile, column=5, sticky="w", padx=(0, 14))
            knoepfe = ctk.CTkFrame(rahmen, fg_color="transparent")
            knoepfe.grid(row=zeile, column=6, sticky="w")
            theme.knopf(knoepfe, "Passwort …", lambda k=konto: self._passwort_zuruecksetzen(k), breite=95).grid(row=0, column=0, padx=2)
            theme.knopf(knoepfe, "Deaktivieren" if konto.aktiv else "Aktivieren",
                        lambda k=konto: self._ausfuehren(lambda: self._verwaltung.aktiv_setzen(self._akteur, k.id, not k.aktiv),
                                                         f"{k.name} {'deaktiviert' if k.aktiv else 'aktiviert'}."), breite=105).grid(row=0, column=1, padx=2)
            if not konto.primaer and konto.id != self._akteur.id:
                theme.gefahr_knopf(knoepfe, "Löschen …", lambda k=konto: self._konto_loeschen(k), breite=90).grid(row=0, column=2, padx=2)

        neu = ctk.CTkFrame(rahmen, fg_color="transparent")
        neu.grid(row=99, column=0, columnspan=7, sticky="w", pady=(14, 0))
        self._neu_name = ctk.CTkEntry(neu, width=170, placeholder_text="Benutzername")
        self._neu_name.grid(row=0, column=0, padx=(0, 6))
        self._neu_passwort = ctk.CTkEntry(neu, width=190, show="•", placeholder_text="Startpasswort")
        self._neu_passwort.grid(row=0, column=1, padx=(0, 6))
        self._neu_rolle = ctk.CTkOptionMenu(neu, values=[_ROLLEN_TITEL[r] for r in ROLLEN_BEIM_ANLEGEN], width=250)
        self._neu_rolle.set(_ROLLEN_TITEL["standard"])
        self._neu_rolle.grid(row=0, column=2, padx=(0, 6))
        theme.knopf(neu, "Konto anlegen", self._konto_anlegen, breite=130).grid(row=0, column=3)
        theme.nachfaerben(rahmen)          # Zeilen entstehen nach dem Start: aktuelle Farbwelt übernehmen

    def _ki_laden(self) -> None:
        """Summiert die KI-Zähler aller Konten (reine Zähler, keine Inhalte)."""
        summen: dict[tuple[str, str], list[Any]] = {}
        konten = self._konten_liste() or [self._akteur]
        for konto in konten:
            datei = konto.datenordner / "Jarvis_Ordner" / "ki_nutzung.db"
            if not datei.exists():
                continue
            try:
                store = UsageStore(datei)
                try:
                    for z in store.zusammenfassung(30):
                        eintrag = summen.setdefault((z.anbieter, z.modell), [0, 0, 0, 0, 0.0, False])
                        eintrag[0] += z.aufrufe
                        eintrag[1] += z.fehler
                        eintrag[2] += z.eingabe_tokens
                        eintrag[3] += z.ausgabe_tokens
                        if z.kosten_usd is None:
                            eintrag[5] = True
                        else:
                            eintrag[4] += z.kosten_usd
                finally:
                    store.close()
            except Exception:
                log.exception("KI-Zähler eines Kontos nicht lesbar")
        zeilen = []
        for (anbieter, modell), (aufrufe, fehler, ein, aus, kosten, unbekannt) in sorted(summen.items(), key=lambda e: -e[1][0]):
            preis = "lokal" if anbieter == "ollama" else "unbekannt" if unbekannt else f"{kosten:.4f} $"
            zeilen.append([anbieter, modell, aufrufe, f"{fehler} ({100 * fehler // aufrufe} %)", f"{ein:,} / {aus:,}".replace(",", "."), preis])
        self._ki_tabelle.setze(zeilen, "Noch keine KI-Aufrufe.")

    def _system_laden(self) -> None:
        s = telemetrie.systemstatus()
        ram = f"{s.ram_frei_mb} MB frei von {s.ram_gesamt_mb} MB" if s.ram_gesamt_mb and s.ram_frei_mb is not None else \
              f"{s.ram_gesamt_mb} MB gesamt" if s.ram_gesamt_mb else "nicht ermittelbar"
        info = telemetrie.laufzeit_info()
        self._system_text.configure(text=(
            f"DLive {s.version}   ·   {s.python}   ·   {s.betriebssystem}\n"
            f"Prozessorkerne: {s.cpu_kerne}   ·   Arbeitsspeicher: {ram}\n"
            f"Datenträger: {s.platte_frei_gb} GB frei von {s.platte_gesamt_gb} GB\n"
            f"Datenordner: {s.datenstamm}   ({'portabel – liegt im Programmordner' if s.portabel else 'außerhalb des Programmordners'})\n"
            f"Programmordner: {info['Programmordner']}\nProtokolle: {info['Protokolle']}"
        ))

    def _api_pruefen(self) -> None:
        self._api_meldung.zeige("Prüfe Schnittstellen …", "laedt")

        def fertig(ergebnis) -> None:
            self._api_tabelle.setze([[name, "erreichbar" if ok else "nicht verfügbar", hinweis] for name, ok, hinweis in ergebnis])
            self._api_meldung.zeige("Prüfung abgeschlossen.", "ok")

        def fehlgeschlagen(exc: Exception) -> None:
            log.error("Schnittstellenprüfung fehlgeschlagen: %s", exc)
            self._api_meldung.zeige(f"Prüfung fehlgeschlagen: {type(exc).__name__}: {exc}", "fehler")

        self._arbeiter.starten(self._api_status, fertig, fehlgeschlagen, name="dlive-api-status")

    def _logzeilen(self) -> list[str]:
        return letzte_logzeilen(400)

    def _fehler_laden(self) -> None:
        zeilen = letzte_logzeilen(200, nur_fehler=True)
        self._verwaltung.audit_eintragen(self._akteur, "fehlerprotokoll_eingesehen")
        self._fehler_box.configure(state="normal")
        self._fehler_box.delete("1.0", "end")
        self._fehler_box.insert("1.0", "\n".join(zeilen) or "Keine Warnungen oder Fehler protokolliert.")
        self._fehler_box.configure(state="disabled")
        self._audit_laden()

    def _audit_laden(self) -> None:
        self._audit_tabelle.setze(
            [[ortszeit(e["zeit"], mit_sekunden=True), e["akteur"], e["aktion"], e["ziel"], e["details"]]
             for e in self._verwaltung.audit_lesen(self._akteur, 40)],
            "Noch keine Administratoraktionen.")

    # ------------------------------------------------------------------ Aktionen
    def _rollen_auswahl(self, konto: Benutzer) -> list[str]:
        """Wählbare Rollen: Verwaltungsrechte nur, wenn der Besitzer selbst angemeldet ist (oder das Konto sie hat)."""
        rollen = list(ROLLEN_BEIM_ANLEGEN)
        if self._akteur.ist_besitzer or konto.rolle == "admin":
            rollen.append("admin")
        return [_ROLLEN_TITEL[r] for r in rollen]

    def _rolle_waehlen(self, konto: Benutzer, rolle: str) -> None:
        if rolle == "admin" and konto.rolle != "admin":
            if not messagebox.askyesno(
                    "Verwaltungsrechte vergeben",
                    f"„{konto.name}“ bekommt damit alle Rechte: Konten anlegen und verwalten, Protokolle einsehen.\n\n"
                    "Das ist nur nötig, wenn eine zweite Person DLife mitverwalten soll. Fortfahren?"):
                self._konten_laden()
                return
            if not passwort_dialog(self.winfo_toplevel(), "Zur Bestätigung: dein Passwort (Besitzer)", ["Dein Passwort"],
                                   lambda werte: self._verwaltung.rolle_setzen(self._akteur, konto.id, "admin",
                                                                               besitzer_passwort=werte[0]),
                                   knopf="Bestätigen"):
                self._konten_laden()
                return
            self._konten_status.zeige(f"{konto.name} hat jetzt Verwaltungsrechte (im Audit vermerkt).", "ok")
            self._konten_laden()
            self._audit_laden()
            return
        self._ausfuehren(lambda: self._verwaltung.rolle_setzen(self._akteur, konto.id, rolle),
                         f"Rolle von {konto.name} geändert.")

    def _ausfuehren(self, aktion: Callable[[], None], erfolg: str) -> None:
        try:
            aktion()
        except (ValueError, PermissionError) as exc:
            self._konten_status.zeige(str(exc), "fehler")
        else:
            self._konten_status.zeige(erfolg, "ok")
        self._konten_laden()
        self._audit_laden()

    def _konto_anlegen(self) -> None:
        if not self._akteur.darf(RECHT_NUTZER_VERWALTEN):
            return
        name, passwort, rolle = self._neu_name.get(), self._neu_passwort.get(), _TITEL_ROLLE[self._neu_rolle.get()]
        self._ausfuehren(lambda: self._verwaltung.konto_anlegen(self._akteur, name, passwort, rolle),
                         f"Konto „{name.strip()}“ angelegt. Das Startpasswort bitte persönlich weitergeben.")

    def _passwort_zuruecksetzen(self, konto: Benutzer) -> None:
        if passwort_dialog(self.winfo_toplevel(), f"Neues Passwort für {konto.name}", ["Neues Passwort"],
                           lambda werte: self._verwaltung.passwort_zuruecksetzen(self._akteur, konto.id, werte[0])):
            self._konten_status.zeige(f"Passwort von {konto.name} zurückgesetzt.", "ok")
            self._audit_laden()

    def _konto_loeschen(self, konto: Benutzer) -> None:
        if not messagebox.askyesno("Konto löschen", f"Konto „{konto.name}“ wirklich löschen?"):
            return
        mit_daten = messagebox.askyesno(
            "Daten löschen?",
            f"Sollen auch alle Daten von „{konto.name}“ unwiderruflich gelöscht werden?\n\n"
            "Ja = Konto und Daten löschen\nNein = nur das Konto löschen, der Datenordner bleibt liegen")

        def aktion() -> None:
            self._verwaltung.konto_loeschen(self._akteur, konto.id, daten_loeschen=mit_daten)
            self._zaehler.konto_entfernen(konto.id)

        self._ausfuehren(aktion, f"Konto „{konto.name}“ gelöscht" + (" (inklusive Daten)." if mit_daten else "."))


def ortszeit(wert: str, *, mit_sekunden: bool = False) -> str:
    """Gespeicherte Zeit (ISO, meist UTC) → Ortszeit „13.12.2026 22:39“ (Abnahmetest B14)."""
    from datetime import UTC, datetime
    if not wert:
        return ""
    try:
        zeit = datetime.fromisoformat(str(wert))
    except ValueError:
        return str(wert)[:19].replace("T", " ")
    if zeit.tzinfo is None:
        zeit = zeit.replace(tzinfo=UTC)
    return zeit.astimezone().strftime("%d.%m.%Y %H:%M:%S" if mit_sekunden else "%d.%m.%Y %H:%M")
