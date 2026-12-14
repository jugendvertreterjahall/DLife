"""Fenster „KI einrichten“ (E41): Laufzeit prüfen, Rechner einstufen, passende Modelle installieren und auswählen.

Geführt in drei Schritten: 1 · Ollama (die KI-Laufzeit), 2 · dein Rechner, 3 · Modell wählen. Nichts wird ohne
Zustimmung geladen: Vor jedem Download nennt DLife Größe, Speicherbedarf, freien Platz und Lizenz und fragt nach.
Der Download läuft im Hintergrund, zeigt Fortschritt und lässt sich jederzeit abbrechen. Das Fenster kann jederzeit
wieder geöffnet werden (Jarvis, Einstellungen, Einrichtung, Ersteinrichtung).
"""
from __future__ import annotations

import logging
import time
import webbrowser
from collections.abc import Callable
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from src.application.services.produkt import produkt
from src.infrastructure.ai import modellkatalog as kat
from src.infrastructure.ai import ollama_einrichtung as oe
from src.infrastructure.ai import rechner_profil
from src.infrastructure.ai.ollama_client import OllamaClient, OllamaError
from ui import theme
from ui.hintergrund import Hintergrund

log = logging.getLogger(__name__)

_SYMBOL = {kat.EMPFOHLEN: "★", kat.GUT: "✓", kat.LANGSAM: "◐", kat.ZU_GROSS: "✗", kat.KEIN_PLATZ: "✗",
           kat.UNBEKANNT: "?"}
_GIB = 1024 ** 3


def _z(wert: float) -> str:
    """Zahl in deutscher Schreibweise (Komma), ohne überflüssige Nachkommastellen."""
    return f"{wert:g}".replace(".", ",")


def _gb(anzahl_bytes: int) -> str:
    return f"{anzahl_bytes / _GIB:.1f}".replace(".", ",") + " GB"


def _seitentext(master, text: str) -> ctk.CTkLabel:
    """Hinweistext direkt auf der Seitenfläche (nicht auf einer Karte): Schriftfarbe für den Hintergrund."""
    label = ctk.CTkLabel(master, text=text, text_color=theme.rolle("text_hintergrund", "black"),
                         font=theme.schrift(theme.GROESSE_HINWEIS), justify="left", anchor="w", wraplength=900)
    theme.umbruch_folgt_breite(label, 900, rand=theme.ABSTAND_INNEN)
    return label


def _dauer(sekunden: float) -> str:
    if sekunden < 90:
        return f"{max(1, round(sekunden))} s"
    return f"{round(sekunden / 60)} min"


class KIModellverwaltung(ctk.CTkToplevel):
    """Nicht modal: DLife bleibt während eines Downloads bedienbar."""

    def __init__(self, master, *, basis_url: str = "", bevorzugt_holen: Callable[[], str] = lambda: "",
                 bei_auswahl: Callable[[str], None] | None = None,
                 bei_aenderung: Callable[[], None] | None = None,
                 profil_ermitteln: Callable[[], rechner_profil.RechnerProfil] = rechner_profil.ermitteln,
                 programm_suchen: Callable[[], Any] = oe.programm_finden, browser_oeffnen: Callable[[str], Any] =
                 webbrowser.open):
        super().__init__(master)
        self.title(f"{produkt().name} – KI einrichten")
        theme.ueber_fenster(self, master, 1000, 780)          # Abnahmetest B6: über DLife statt dahinter
        theme.nach_vorne(self)
        self.minsize(760, 560)
        self._client = OllamaClient(base_url=basis_url or None, timeout=5.0, inference_timeout=3600.0)
        self._bevorzugt_holen, self._bei_auswahl, self._bei_aenderung = bevorzugt_holen, bei_auswahl, bei_aenderung
        self._profil_ermitteln, self._programm_suchen, self._browser = profil_ermitteln, programm_suchen, browser_oeffnen
        self._arbeiter = Hintergrund(self)
        self.laufzeit: oe.LaufzeitStatus | None = None
        self.profil: rechner_profil.RechnerProfil | None = None
        self._installierte_roh: list[dict] = []
        self._auftrag: oe.ModellInstallation | None = None
        self._letzte_anzeige = 0.0
        self._messung: tuple[float, int] | None = None
        self.letzte_meldung = ""
        self.protocol("WM_DELETE_WINDOW", self.schliessen)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        rolle = ctk.CTkScrollableFrame(self, fg_color=theme.rolle("hintergrund", "#56c15f"), corner_radius=0)
        rolle.grid(row=0, column=0, sticky="nsew")
        rolle.grid_columnconfigure(0, weight=1)
        self._rolle = rolle
        farbe = theme.rolle("sidebar", "#326237")

        theme.seitentitel(rolle, "KI einrichten").grid(row=0, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(14, 2))
        _seitentext(rolle, "DLife funktioniert vollständig ohne KI. Mit einem lokalen Modell beantwortet Jarvis "
                           "Fragen und erledigt Aufträge – alles bleibt auf diesem Rechner. Nichts wird ohne deine "
                           "Zustimmung heruntergeladen.").grid(row=1, column=0, sticky="w", padx=theme.RAND_SEITE,
                                                              pady=(0, 8))

        # 1 · Laufzeit
        self._laufzeit_karte = theme.Karte(rolle, "1 · KI-Laufzeit (Ollama)",
                                           "Ollama ist ein kostenloses Programm, das KI-Modelle auf deinem Rechner "
                                           "ausführt. DLife lädt keine Programme selbst herunter: „Downloadseite öffnen“ "
                                           "führt zur offiziellen Seite ollama.com. Nach der Installation hier „Erneut "
                                           "prüfen“ wählen.", farbe=farbe)
        self._laufzeit_karte.grid(row=2, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        inhalt = self._laufzeit_karte.inhalt
        self.laufzeit_status = theme.StatusZeile(inhalt)
        self.laufzeit_status.grid(row=0, column=0, sticky="w")
        knoepfe = ctk.CTkFrame(inhalt, fg_color="transparent")
        knoepfe.grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.knopf_download = theme.knopf(knoepfe, "Downloadseite öffnen", self._downloadseite, breite=180)
        self.knopf_download.grid(row=0, column=0, padx=(0, 8))
        self.knopf_starten = theme.knopf(knoepfe, "Ollama starten", self._ollama_starten, breite=140)
        self.knopf_starten.grid(row=0, column=1, padx=(0, 8))
        theme.knopf(knoepfe, "Erneut prüfen", self.pruefen, breite=130).grid(row=0, column=2)

        # 2 · Rechner
        self._rechner_karte = theme.Karte(rolle, "2 · Dein Rechner",
                                          "Nicht jeder Rechner kann große Modelle ausführen. Entscheidend sind "
                                          "Arbeitsspeicher, eine eigene Grafikkarte und freier Speicherplatz.",
                                          farbe=farbe)
        self._rechner_karte.grid(row=3, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        self.rechner_text = theme.text(self._rechner_karte.inhalt, "Wird ermittelt …", justify="left", wraplength=900)
        self.rechner_text.grid(row=0, column=0, sticky="w")

        # Fortschritt (nur während eines Downloads sichtbar)
        self._fortschritt_karte = theme.Karte(rolle, "Installation", "", farbe=farbe)
        inhalt = self._fortschritt_karte.inhalt
        self.fortschritt_titel = theme.text(inhalt, "", fett=True)
        self.fortschritt_titel.grid(row=0, column=0, sticky="w")
        self.fortschritt_balken = ctk.CTkProgressBar(inhalt, height=14)
        self.fortschritt_balken.grid(row=1, column=0, sticky="ew", pady=6)
        self.fortschritt_balken.set(0)
        self.fortschritt_text = theme.hinweis(inhalt, "")
        self.fortschritt_text.grid(row=2, column=0, sticky="w")
        self.knopf_abbrechen = theme.gefahr_knopf(inhalt, "Abbrechen", self.abbrechen, breite=120)
        self.knopf_abbrechen.grid(row=3, column=0, sticky="w", pady=(8, 0))

        # 3 · Modelle
        self._modell_karte = theme.Karte(rolle, "3 · Modell auswählen",
                                         "★ = Empfehlung für deinen Rechner. Größen sind ungefähre Werte; die genaue "
                                         "Größe zeigt der Download. Maßgeblich für die Nutzung ist die Lizenz auf der "
                                         "Modellseite.", farbe=farbe)
        self._modell_karte.grid(row=5, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        self._modell_rahmen = self._modell_karte.inhalt
        self.meldung = theme.StatusZeile(self._modell_karte.inhalt)

        # Installierte Modelle
        self._installiert_karte = theme.Karte(rolle, "Installierte Modelle",
                                              "Alle Modelle, die Ollama auf diesem Rechner kennt – auch selbst "
                                              "installierte. „Für Jarvis verwenden“ legt das Standardmodell fest; "
                                              "„Automatisch“ lässt DLife je nach Aufgabe wählen.", farbe=farbe)
        self._installiert_karte.grid(row=6, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)

        _seitentext(rolle, produkt().support_text()).grid(row=7, column=0, sticky="w", padx=theme.RAND_SEITE,
                                                          pady=(4, 16))
        self.pruefen()

    # ------------------------------------------------------------------ Prüfen
    def pruefen(self) -> None:
        self.laufzeit_status.zeige("Prüfe Ollama und diesen Rechner …", "laedt")

        def arbeit():
            laufzeit = oe.status_pruefen(self._client, self._programm_suchen)
            roh = []
            if laufzeit.laeuft:
                try:
                    roh = self._client.list_models()
                except OllamaError:
                    roh = []
            return laufzeit, self._profil_ermitteln(), roh

        self._arbeiter.starten(arbeit, self._geprueft, self._pruefung_fehlgeschlagen, name="ki-einrichten-pruefen")

    def _pruefung_fehlgeschlagen(self, exc: Exception) -> None:
        log.error("KI-Einrichtung: Prüfung fehlgeschlagen: %s", exc)
        self.laufzeit_status.zeige(f"Prüfung fehlgeschlagen ({type(exc).__name__}). {produkt().support_text()}", "fehler")

    def _geprueft(self, ergebnis) -> None:
        self.laufzeit, self.profil, self._installierte_roh = ergebnis
        laufzeit = self.laufzeit
        art = "ok" if laufzeit.bereit else "warnung" if laufzeit.installiert else "neutral"
        zusatz = ""
        if not laufzeit.installiert:
            zusatz = " – Schritt: „Downloadseite öffnen“, Ollama installieren, dann „Erneut prüfen“."
        elif not laufzeit.laeuft:
            zusatz = " – Schritt: „Ollama starten“."
        self.laufzeit_status.zeige(laufzeit.kurztext() + zusatz, art)
        self.knopf_starten.configure(state="normal" if laufzeit.installiert and not laufzeit.laeuft else "disabled")
        self._rechner_zeigen()
        self._modelle_zeigen()
        self._installierte_zeigen()

    def _rechner_zeigen(self) -> None:
        p = self.profil
        if p is None:
            return
        ram = f"{_z(p.ram_gb)} GB" if p.ram_gb else "nicht ermittelbar"
        platz = f"{_z(p.speicher_frei_gb)} GB frei" if p.speicher_frei_gb is not None else "nicht ermittelbar"
        klasse = kat.rechnerklasse(p)
        empfohlen = kat.empfehlung(p)
        self.rechner_text.configure(text=(
            f"Arbeitsspeicher: {ram}\nGrafik: {p.grafik_text()}\nSpeicherplatz für Modelle: {platz} ({p.modellordner})\n"
            f"Einstufung: {kat.KLASSEN[klasse]}\n"
            + (f"Empfehlung: {empfohlen.titel} ({empfohlen.name}) – {kat.bewerten(empfohlen, p).text}" if empfohlen else
               "Empfehlung: Für lokale Modelle reicht der Speicher dieses Rechners nicht. DLife funktioniert trotzdem "
               "vollständig – nur ohne freie Fragen an Jarvis.")))

    def _installiert(self) -> tuple[str, ...]:
        return self.laufzeit.modelle if self.laufzeit else ()

    def _modelle_zeigen(self) -> None:
        for kind in self._modell_rahmen.winfo_children():
            if kind is not self.meldung:
                kind.destroy()
        if self.profil is None:
            return
        empfohlen = kat.empfehlung(self.profil)
        self.modell_zeilen: dict[str, dict[str, Any]] = {}
        zeile = 0
        for modell in kat.KATALOG:
            eignung = kat.eignung_mit_empfehlung(modell, self.profil, empfohlen)
            installiert = kat.ist_installiert(modell.name, self._installiert())
            rahmen = ctk.CTkFrame(self._modell_rahmen, fg_color=theme.rolle("knopf", "#2f8f45"), corner_radius=10)
            rahmen.grid(row=zeile, column=0, sticky="ew", pady=4)
            rahmen.grid_columnconfigure(0, weight=1)
            text_farbe = theme.rolle("text_knopf", "white")
            ctk.CTkLabel(rahmen, text=f"{modell.titel}   ·   {_SYMBOL[eignung.stufe]} {kat.STUFEN_TEXT[eignung.stufe]}",
                         text_color=text_farbe, font=theme.schrift(theme.GROESSE_TEXT, True), anchor="w").grid(
                row=0, column=0, sticky="w", padx=12, pady=(8, 0))
            werkzeuge = "ja" if modell.werkzeuge else "wird nach der Installation geprüft"
            ctk.CTkLabel(rahmen, text=(f"{modell.beschreibung}\n{eignung.text}\nDownload ca. {_z(modell.download_gb)} GB · "
                                       f"Speicherplatz ca. {_z(modell.platz_gb)} GB · Arbeitsspeicher ca. "
                                       f"{_z(modell.speicher_gb)} GB · Lizenz: {modell.lizenz} · Jarvis-Aktionen: "
                                       f"{werkzeuge}"),
                         text_color=text_farbe, font=theme.schrift(theme.GROESSE_HINWEIS), justify="left",
                         anchor="w", wraplength=640).grid(row=1, column=0, sticky="w", padx=12, pady=(2, 8))
            knoepfe = ctk.CTkFrame(rahmen, fg_color="transparent")
            knoepfe.grid(row=0, column=1, rowspan=2, sticky="e", padx=10)
            if installiert:
                aktion = theme.knopf(knoepfe, "Für Jarvis verwenden", lambda n=modell.name: self.verwenden(n), breite=170)
                zustand = "✓ installiert"
            else:
                aktion = theme.knopf(knoepfe, "Installieren …", lambda m=modell: self.installieren(m), breite=170)
                laufend = self._auftrag is not None and self._auftrag.laeuft_oder_wartet
                aktion.configure(state="normal" if (eignung.installierbar and self.laufzeit and self.laufzeit.laeuft
                                                    and not laufend) else "disabled")
                zustand = "nicht installiert"
            aktion.grid(row=0, column=0, pady=(8, 2))
            ctk.CTkLabel(knoepfe, text=zustand, text_color=text_farbe, font=theme.schrift(theme.GROESSE_HINWEIS)).grid(
                row=1, column=0)
            ctk.CTkButton(knoepfe, text="Modellseite", width=170, fg_color="transparent", text_color=text_farbe,
                          hover_color=theme.rolle("knopf_hover", "#26502c"), font=theme.schrift(theme.GROESSE_HINWEIS),
                          command=lambda s=modell.seite: self._browser(s)).grid(row=2, column=0, pady=(0, 6))
            self.modell_zeilen[modell.name] = {"knopf": aktion, "eignung": eignung, "installiert": installiert}
            zeile += 1
        if self.laufzeit is not None and not self.laufzeit.laeuft:
            self.meldung.zeige("Zum Installieren muss Ollama laufen (Schritt 1).", "warnung")
        self.meldung.grid(row=zeile, column=0, sticky="w", pady=(6, 0))

    def _installierte_zeigen(self) -> None:
        rahmen = self._installiert_karte.inhalt
        for kind in rahmen.winfo_children():
            kind.destroy()
        bevorzugt = self._bevorzugt_holen()
        if not self._installierte_roh:
            theme.hinweis(rahmen, "Noch keine Modelle installiert." if self.laufzeit and self.laufzeit.laeuft else
                          "Ollama läuft nicht – installierte Modelle sind erst sichtbar, wenn Ollama läuft.").grid(
                row=0, column=0, sticky="w")
            return
        zeile = 0
        for eintrag in sorted(self._installierte_roh, key=lambda m: str(m.get("name", "")).lower()):
            name = str(eintrag.get("name") or eintrag.get("model") or "")
            groesse = _gb(int(eintrag.get("size") or 0))
            markierung = "   ← Standard für Jarvis" if name == bevorzugt else ""
            theme.text(rahmen, f"{name}   ·   {groesse}{markierung}").grid(row=zeile, column=0, sticky="w", pady=2)
            theme.knopf(rahmen, "Für Jarvis verwenden", lambda n=name: self.verwenden(n), breite=170).grid(
                row=zeile, column=1, sticky="e", pady=2)
            zeile += 1
        theme.knopf(rahmen, "Automatisch wählen lassen", lambda: self.verwenden(""), breite=200).grid(
            row=zeile, column=0, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------------ Aktionen
    def _downloadseite(self) -> None:
        self._browser(oe.DOWNLOAD_SEITE)
        self.laufzeit_status.zeige("Die Downloadseite ist im Browser geöffnet. Nach der Installation von Ollama hier "
                                   "„Erneut prüfen“ wählen.", "neutral")

    def _ollama_starten(self) -> None:
        programm = self._programm_suchen()
        if programm is None:
            self.laufzeit_status.zeige("Ollama wurde nicht gefunden. Bitte zuerst installieren.", "fehler")
            return
        self.laufzeit_status.zeige("Starte Ollama …", "laedt")

        def arbeit():
            oe.starten(programm)
            return oe.warten_bis_erreichbar(self._client, 25.0)

        def danach(erreichbar: bool) -> None:
            if erreichbar:
                self.pruefen()
            else:
                self.laufzeit_status.zeige("Ollama antwortet noch nicht. Bitte einen Moment warten und „Erneut prüfen“ "
                                           "wählen – oder Ollama über das Startmenü öffnen.", "warnung")

        self._arbeiter.starten(arbeit, danach, self._pruefung_fehlgeschlagen, name="ollama-starten")

    def verwenden(self, name: str) -> None:
        if self._bei_auswahl is not None:
            self._bei_auswahl(name)
        self.letzte_meldung = (f"Jarvis verwendet jetzt „{name}“." if name else
                               "Jarvis wählt das Modell jetzt automatisch je nach Aufgabe.")
        self.meldung.zeige(self.letzte_meldung, "ok")
        self._installierte_zeigen()

    def zustimmungstext(self, modell: kat.KatalogModell) -> str:
        p = self.profil
        frei = f"{_z(p.speicher_frei_gb)} GB frei" if p and p.speicher_frei_gb is not None else "freier Platz unbekannt"
        return (f"„{modell.titel}“ ({modell.name}) installieren?\n\n"
                f"• Download: ca. {_z(modell.download_gb)} GB aus dem Ollama-Modellverzeichnis (Internet)\n"
                f"• Speicherplatz: ca. {_z(modell.platz_gb)} GB im Ollama-Modellordner ({frei})\n"
                f"• Arbeitsspeicher beim Antworten: ca. {_z(modell.speicher_gb)} GB\n"
                f"• Lizenz: {modell.lizenz} – Bedingungen auf {modell.seite}\n\n"
                "Bestehende Modelle und Einstellungen werden nicht verändert. Du kannst den Download jederzeit "
                "abbrechen.")

    def installieren(self, modell: kat.KatalogModell, *, frage: Callable[[str, str], bool] | None = None) -> bool:
        """Fragt nach Zustimmung und startet den Download. Rückgabe: ob gestartet wurde."""
        if self._auftrag is not None and self._auftrag.laeuft_oder_wartet:
            self.meldung.zeige("Es läuft bereits eine Installation.", "warnung")
            return False
        frage = frage or (lambda titel, text: messagebox.askyesno(titel, text, parent=self))
        if not frage("Modell installieren", self.zustimmungstext(modell)):
            self.meldung.zeige("Nicht installiert – es wurde nichts geladen.", "neutral")
            return False
        try:
            auftrag = oe.ModellInstallation(self._client, modell, self._installiert(),
                                            bei_fortschritt=self._fortschritt_melden, bei_ende=self._ende_melden)
        except ValueError as exc:
            self.meldung.zeige(str(exc), "warnung")
            return False
        auftrag.laeuft_oder_wartet = True               # bis das Ergebnis im Hauptthread angezeigt ist
        self._auftrag = auftrag
        self._messung = None
        self.fortschritt_titel.configure(text=f"Installiere {modell.titel} ({modell.name})")
        self.fortschritt_balken.set(0)
        self.fortschritt_text.configure(text="Verbinde mit dem Ollama-Modellverzeichnis …")
        self.knopf_abbrechen.configure(state="normal")
        self._fortschritt_karte.grid(row=4, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        self._modelle_zeigen()
        self._arbeiter.starten(auftrag.ausfuehren, lambda _e: None, lambda exc: self._ende_anzeigen("fehler", str(exc)),
                               name=f"ki-installieren-{modell.name}")
        return True

    def abbrechen(self) -> None:
        if self._auftrag is not None:
            self.knopf_abbrechen.configure(state="disabled")
            self.fortschritt_text.configure(text="Breche ab …")
            self._auftrag.abbrechen()

    # Rückmeldungen aus dem Arbeits-Thread → Hauptthread
    def _fortschritt_melden(self, fortschritt: oe.Fortschritt) -> None:
        jetzt = time.monotonic()
        if jetzt - self._letzte_anzeige < 0.15 and fortschritt.anteil < 1.0:
            return
        self._letzte_anzeige = jetzt
        self._arbeiter.melden(self._fortschritt_zeigen, fortschritt.status, fortschritt.geladen, fortschritt.gesamt)

    def _ende_melden(self, art: str, text: str) -> None:
        self._arbeiter.melden(self._ende_anzeigen, art, text)

    def _fortschritt_zeigen(self, status: str, geladen: int, gesamt: int) -> None:
        jetzt = time.monotonic()
        if gesamt:
            self.fortschritt_balken.set(min(1.0, geladen / gesamt))
            rest = ""
            if self._messung is None:
                self._messung = (jetzt, geladen)
            else:
                start_zeit, start_bytes = self._messung
                if jetzt - start_zeit > 1.0 and geladen > start_bytes:
                    rate = (geladen - start_bytes) / (jetzt - start_zeit)
                    rest = f" · {rate / 1024 ** 2:.0f} MB/s · noch etwa {_dauer((gesamt - geladen) / rate)}"
            self.fortschritt_text.configure(text=f"{status} {_gb(geladen)} von {_gb(gesamt)}{rest}")
        else:
            self.fortschritt_text.configure(text=status)

    def _ende_anzeigen(self, art: str, text: str) -> None:
        if self._auftrag is not None:
            self._auftrag.laeuft_oder_wartet = False
        self.letzte_meldung = text
        self.knopf_abbrechen.configure(state="disabled")
        self.fortschritt_text.configure(text=text)
        if art == "fertig":
            self.fortschritt_balken.set(1.0)
            self.meldung.zeige(text, "ok")
            if self._bei_aenderung is not None:
                self._bei_aenderung()
        else:
            self.meldung.zeige(text, "warnung" if art == "abgebrochen" else "fehler")
        self.pruefen()

    def schliessen(self) -> None:
        if self._auftrag is not None and self._auftrag.laeuft_oder_wartet:
            if not messagebox.askyesno("Download läuft", "Der Download läuft noch. Abbrechen und das Fenster schließen?",
                                       parent=self):
                return
            self._auftrag.abbrechen()
        self.destroy()
