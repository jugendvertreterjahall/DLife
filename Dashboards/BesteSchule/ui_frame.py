"""
BesteSchuleDashboard - zeigt Noten, Stundenplan/Klassenbuch und Profil aus
beste.schule direkt in DLive an.

Einbindung in DLive_bis_zum_Ende.py (siehe dortige Kommentare):
    from Dashboards.BesteSchule import BesteSchuleDashboard

    beste_schule_frame = BesteSchuleDashboard(
        window, data_pfad=Data_Pfad,
        farbe_hintergrund=FARBE_HINTERGRUND, farbe_sidebar=FARBE_SIDEBAR,
        corner_radius=0, height=800, width=1200,
    )
    beste_schule_frame.grid(row=2, column=1, sticky="nsew", padx=10)
    beste_schule_frame.grid_forget()

    # und in seitenbuttons = {...}:
    "Noten & Stundenplan": beste_schule_frame,

Design-Entscheidungen:
    - Läuft ausschließlich mit reinen customtkinter-Widgets (kein
      ttk.Treeview), weil der Rest von DLive ebenfalls komplett auf CTk
      aufbaut - so bleibt der Look konsistent (Candara-Schrift, dieselben
      Grün-/Grau-Töne wie beim Schulprojekt-Manager & HobbyTracker).
    - Alle Netzwerkaufrufe laufen in einem Hintergrund-Thread
      (threading.Thread) und melden ihr Ergebnis über self.after(0, ...)
      an den Haupt-Thread zurück. Das behebt das Einfrieren der GUI, das
      die ursprüngliche Version hatte (dort lief sync_all() blockierend
      direkt im Klick-Callback).
    - Der Token wird über Dashboards/BesteSchule/config.py genau EINMAL
      abgefragt und danach automatisch wiedergefunden.
"""

from datetime import datetime
from pathlib import Path
import threading
import webbrowser
from . import noten_logik

import customtkinter as ctk
from tkinter import messagebox

from .api_client import BesteSchuleAPI, BesteSchuleAPIError, feld
from . import config as bs_config
from .notenverlauf_ui import NotenverlaufFrame
from .schulziele_ui import SchulzieleFrame
FARBE_OK = "#1b5e20"
FARBE_KARTE = "#e9ede8"
FARBE_KARTE_TITEL = "#455a64"
 
 
# Farben angelehnt an die bereits in DLive verwendeten Karten-/Tabellenfarben
# (siehe z.B. schule_projekt_frame / schule_karten_frame_dasboard).
FARBE_TABELLE_AUSSEN = "#94a892"
FARBE_TABELLE_INNEN = "grey"
FARBE_ZEILE_HELL = "#e9ede8"
FARBE_ZEILE_DUNKEL = "#d2d9d0"
FARBE_FEHLER = "#7f0000"


class BesteSchuleDashboard(ctk.CTkFrame):
    """Eigenständige DLive-Seite für beste.schule (Noten/Stundenplan/Profil)."""

    def __init__(self, master, data_pfad, farbe_hintergrund, farbe_sidebar, **kwargs):
        super().__init__(master, fg_color=farbe_hintergrund, **kwargs)
        self.data_pfad = Path(data_pfad)
        self.farbe_hintergrund = farbe_hintergrund
        self.farbe_sidebar = farbe_sidebar

        self._api = None
        self._laedt_gerade = False
        self.bei_verbindung_geaendert = None     # E41: Hauptprogramm aktualisiert damit den Einrichtungsstatus
        self.grid_propagate(False)

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._kopfzeile_aufbauen()

        self._inhalt_container = ctk.CTkFrame(self, fg_color=farbe_hintergrund)
        self._inhalt_container.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 15))
        self._inhalt_container.grid_rowconfigure(0, weight=1)
        self._inhalt_container.grid_columnconfigure(0, weight=1)

        gespeicherter_token = bs_config.token_laden(self.data_pfad)
        if gespeicherter_token:
            self._api = BesteSchuleAPI(gespeicherter_token)
            self._tabs_aufbauen()
            # Kurz verzögert, damit der erste Fensteraufbau nicht auf das
            # Netzwerk wartet - läuft ohnehin im Hintergrund-Thread.
            self.after(300, self.aktualisieren)
        else:
            self._verbindungsansicht_aufbauen()

    # ------------------------------------------------------------------
    # Kopfzeile (Titel, Status, Aktualisieren, Verbindung trennen)
    # ------------------------------------------------------------------

    def _kopfzeile_aufbauen(self):
        kopf = ctk.CTkFrame(self, fg_color=self.farbe_hintergrund)
        kopf.grid(row=0, column=0, sticky="we", padx=10, pady=20)
        kopf.grid_columnconfigure(1, weight=1)
        self._kopf = kopf
 
        ctk.CTkLabel(
            kopf, text="beste.schule – Noten & Stundenplan", text_color="black",
            font=ctk.CTkFont("Candara", 28, "bold"),
        ).grid(row=0, column=0, sticky="w")
 
        # GEÄNDERT: Statuszeile steht jetzt UNTER dem Titel (Zeile 1). Neben dem
        # Titel wurde der lange Status bei schmalen Fenstern abgeschnitten.
        self._status_label = ctk.CTkLabel(
            kopf, text="Nicht verbunden", text_color="black",
            font=ctk.CTkFont("Candara", 13),
        )
        self._status_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
 
        self._aktualisieren_button = ctk.CTkButton(
            kopf, text="🔄 Aktualisieren", command=self.aktualisieren,
            fg_color="#4CAF50", hover_color="#45a049", text_color="black",
            font=ctk.CTkFont("Candara", 14, "bold"), width=150,
        )
        self._aktualisieren_button.grid(row=0, column=2, rowspan=2, padx=5)
        self._aktualisieren_button.grid_remove()
 
        self._trennen_button = ctk.CTkButton(
            kopf, text="Verbindung trennen", command=self._verbindung_trennen,
            fg_color="#455a64", hover_color="#263238", text_color="white",
            font=ctk.CTkFont("Candara", 12), width=160,
        )
        self._trennen_button.grid(row=0, column=3, rowspan=2, padx=(5, 0))
        self._trennen_button.grid_remove()
 
    # ------------------------------------------------------------------
    # Ansicht 1: Verbinden (kein Token gespeichert)
    # ------------------------------------------------------------------

    def _verbindungsansicht_aufbauen(self):
        for kind in self._inhalt_container.winfo_children():
            kind.destroy()

        # E30 Phase 1.1: Der Notenverlauf geht auch ohne beste.schule (selbst eingetragene Noten) – deshalb
        # Reiter statt nur des Verbindungsdialogs.
        tabs = ctk.CTkTabview(
            self._inhalt_container, fg_color=FARBE_TABELLE_AUSSEN,
            segmented_button_selected_color=self.farbe_sidebar,
            segmented_button_selected_hover_color=self.farbe_sidebar,
            command=lambda: self._reiter_gewechselt(tabs),
        )
        tabs.grid(row=0, column=0, sticky="nsew")
        self._verbinden_reiter = tabs
        tab_verlauf = tabs.add("Notenverlauf")
        tab_ziele = tabs.add("Ziele")                           # E37 F7: eigene Schulziele
        tab_verbinden = tabs.add("Mit beste.schule verbinden")
        for tab in (tab_verlauf, tab_ziele):
            tab.grid_rowconfigure(0, weight=1)
            tab.grid_columnconfigure(0, weight=1)
        self._notenverlauf = NotenverlaufFrame(tab_verlauf, self.data_pfad)
        self._notenverlauf.grid(row=0, column=0, sticky="nsew")
        self._schulziele = SchulzieleFrame(tab_ziele, self.data_pfad)
        self._schulziele.grid(row=0, column=0, sticky="nsew")

        box = ctk.CTkFrame(tab_verbinden, fg_color=FARBE_TABELLE_AUSSEN, corner_radius=16)
        box.pack(expand=True)

        ctk.CTkLabel(
            box, text="Mit beste.schule verbinden", text_color="black",
            font=ctk.CTkFont("Candara", 22, "bold"),
        ).pack(pady=(30, 8), padx=50)

        ctk.CTkLabel(
            box,
            text=(
                "So verbindest du dein Konto (E41 – Schritt für Schritt):\n"
                "1. beste.schule im Browser öffnen und anmelden (Knopf unten).\n"
                "2. Im Profil „API-Token generieren“ wählen und den Token kopieren.\n"
                "3. Den Token hier einfügen und „Verbinden“ wählen.\n\n"
                "DLife speichert ihn geschützt auf diesem Rechner. Ohne Verbindung kannst du\n"
                "Noten im Reiter „Notenverlauf“ selbst eintragen und Ziele planen."
            ),
            text_color="black", font=ctk.CTkFont("Candara", 13), justify="left",
        ).pack(pady=(0, 10), padx=50)
        ctk.CTkButton(
            box, text="beste.schule im Browser öffnen", width=260,
            command=lambda: webbrowser.open("https://beste.schule"),
        ).pack(pady=(0, 12))

        self._token_eingabe = ctk.CTkEntry(
            box, width=380, show="*", placeholder_text="Personal Access Token einfügen",
        )
        self._token_eingabe.pack(pady=5, padx=50)
        self._token_eingabe.bind("<Return>", lambda ereignis: self._verbinden())
        self._token_eingabe.focus_set()

        self._verbindungsfehler_label = ctk.CTkLabel(
            box, text="", text_color=FARBE_FEHLER, font=ctk.CTkFont("Candara", 12),
            wraplength=380, justify="center",
        )
        self._verbindungsfehler_label.pack(pady=(8, 0), padx=50)

        self._verbinden_button = ctk.CTkButton(
            box, text="Verbinden", command=self._verbinden,
            fg_color="#4CAF50", hover_color="#45a049", text_color="black",
            font=ctk.CTkFont("Candara", 15, "bold"), width=160,
        )
        self._verbinden_button.pack(pady=(15, 30))

    def _verbinden(self):
        token = self._token_eingabe.get().strip()
        if not token:
            self._verbindungsfehler_label.configure(text="Bitte zuerst einen Token eingeben.")
            return

        self._verbinden_button.configure(state="disabled", text="Prüfe Verbindung...")
        self._verbindungsfehler_label.configure(text="")

        def _im_hintergrund_pruefen():
            try:
                test_client = BesteSchuleAPI(token)
                test_client.verbindung_testen()
                self.after(0, self._verbindung_erfolgreich, token)
            except BesteSchuleAPIError as exc:
                self.after(0, self._verbindung_fehlgeschlagen, str(exc))
            except Exception as exc:  # z.B. fehlendes 'requests'-Paket
                self.after(0, self._verbindung_fehlgeschlagen, str(exc))

        threading.Thread(target=_im_hintergrund_pruefen, daemon=True).start()

    def _verbindung_erfolgreich(self, token):
        bs_config.token_speichern(self.data_pfad, token)
        self._api = BesteSchuleAPI(token)
        self._tabs_aufbauen()
        self.aktualisieren()
        self._verbindung_melden()

    def _verbindung_fehlgeschlagen(self, fehlertext):
        self._verbinden_button.configure(state="normal", text="Verbinden")
        self._verbindungsfehler_label.configure(text=f"Verbindung fehlgeschlagen: {fehlertext}")

    def _verbindung_trennen(self):
        if not messagebox.askyesno(
            "Verbindung trennen",
            "Den gespeicherten beste.schule-Token wirklich entfernen?\n"
            "Du müsstest ihn danach erneut eingeben.",
        ):
            return
        bs_config.token_loeschen(self.data_pfad)
        self._api = None
        self._status_label.configure(text="Nicht verbunden")
        self._aktualisieren_button.grid_remove()
        self._trennen_button.grid_remove()
        self._verbindungsansicht_aufbauen()
        self._verbindung_melden()

    # ------------------------------------------------------------------
    # E41: Einrichtungsstatus sichtbar machen
    # ------------------------------------------------------------------

    def _verbindung_melden(self):
        if callable(self.bei_verbindung_geaendert):
            self.bei_verbindung_geaendert()

    def statuskarte_einbauen(self, karte):
        """Statuskarte (fehlgeschlagen / offline) unter Titel und Status – sie zeigt sich nur bei Bedarf."""
        optionen = dict(in_=self._kopf, row=2, column=0, columnspan=4, sticky="we", pady=(10, 0))
        if hasattr(karte, "platzieren"):
            return karte.platzieren(**optionen)
        karte.grid(**optionen)
        return karte

    @property
    def verbunden(self):
        return self._api is not None

    def verbinden_zeigen(self):
        """Zur Einrichtung: ohne Verbindung den Reiter „Mit beste.schule verbinden“ öffnen."""
        reiter = getattr(self, "_verbinden_reiter", None)
        if self._api is None and reiter is not None:
            reiter.set("Mit beste.schule verbinden")
            if hasattr(self, "_token_eingabe"):
                self._token_eingabe.focus_set()

    # ------------------------------------------------------------------
    # Ansicht 2: Tabs mit Noten / Stundenplan & Klassenbuch / Profil
    # ------------------------------------------------------------------

    def _tabs_aufbauen(self):
        for kind in self._inhalt_container.winfo_children():
            kind.destroy()
 
        self._tabview = ctk.CTkTabview(
            self._inhalt_container, fg_color=FARBE_TABELLE_AUSSEN,
            segmented_button_selected_color=self.farbe_sidebar,
            segmented_button_selected_hover_color=self.farbe_sidebar,
            command=lambda: self._reiter_gewechselt(self._tabview),
        )
        self._tabview.grid(row=0, column=0, sticky="nsew")
 
        tab_noten = self._tabview.add("Noten")
        tab_verlauf = self._tabview.add("Notenverlauf")          # E30 Phase 1.1
        tab_ziele = self._tabview.add("Ziele")                   # E37 F7: eigene Schulziele
        tab_plan = self._tabview.add("Stundenplan & Klassenbuch")
        tab_profil = self._tabview.add("Profil")
        tab_details = self._tabview.add("Verbindungsdetails")
 
        for tab in (tab_noten, tab_verlauf, tab_ziele, tab_plan, tab_profil, tab_details):
            tab.grid_rowconfigure(0, weight=1)
            tab.grid_columnconfigure(0, weight=1)
 
        # NEU: Noten-Tab mit Kennzahlen, Fächer-Übersicht und Notenliste
        self._noten_tab_aufbauen(tab_noten)

        # E30 Phase 1.1: Notenverlauf – geladene Noten werden dort dauerhaft gesammelt (nur angehängt, nie überschrieben).
        self._notenverlauf = NotenverlaufFrame(tab_verlauf, self.data_pfad)
        self._notenverlauf.grid(row=0, column=0, sticky="nsew")
        self._schulziele = SchulzieleFrame(tab_ziele, self.data_pfad)
        self._schulziele.grid(row=0, column=0, sticky="nsew")
 
        self._plan_liste = ctk.CTkScrollableFrame(tab_plan, fg_color=FARBE_TABELLE_INNEN)
        self._plan_liste.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
 
        self._profil_frame = ctk.CTkFrame(tab_profil, fg_color=FARBE_TABELLE_INNEN)
        self._profil_frame.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
 
        self._details_text = ctk.CTkTextbox(tab_details, font=ctk.CTkFont("Consolas", 12))
        self._details_text.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
        self._details_text.configure(state="disabled")
 
        self._status_label.configure(text="Verbunden")
        self._aktualisieren_button.grid()
        self._trennen_button.grid()

    # -- generische Tabellen-Darstellung (einheitlich für Noten & Plan) --

    def _tabelle_befuellen(self, container, spalten, zeilen,
                           schriftgroesse=13, spaltengewichte=None, zellen_padx=8):
        # NEU: drei optionale Parameter für kompakte Tabellen. Ohne sie verhält
        # sich die Methode exakt wie vorher (Stundenplan-Tab bleibt unverändert).
        for kind in container.winfo_children():
            kind.destroy()
 
        for spalten_index in range(len(spalten)):
            gewicht = 1 if spaltengewichte is None else spaltengewichte[spalten_index]
            container.grid_columnconfigure(spalten_index, weight=gewicht)
 
        for spalten_index, titel in enumerate(spalten):
            ctk.CTkLabel(
                container, text=titel, font=ctk.CTkFont("Candara", schriftgroesse + 1, "bold"),
                text_color="black", anchor="w",
            ).grid(row=0, column=spalten_index, sticky="we", padx=zellen_padx, pady=(6, 6))
 
        if not zeilen:
            ctk.CTkLabel(
                container, text="Keine Daten gefunden.", text_color="black",
                font=ctk.CTkFont("Candara", 13),
            ).grid(row=1, column=0, columnspan=len(spalten), pady=25)
            return
 
        for zeilen_index, werte in enumerate(zeilen, start=1):
            hintergrund = FARBE_ZEILE_HELL if zeilen_index % 2 else FARBE_ZEILE_DUNKEL
            for spalten_index, wert in enumerate(werte):
                anzeige = str(wert) if wert not in (None, "") else "-"
                ctk.CTkLabel(
                    container, text=anzeige, font=ctk.CTkFont("Candara", schriftgroesse),
                    text_color="black", fg_color=hintergrund, anchor="w",
                ).grid(row=zeilen_index, column=spalten_index, sticky="we", padx=zellen_padx, pady=1, ipady=5)
    # ------------------------------------------------------------------
    # Aktualisieren (Hintergrund-Thread) - Kernstück gegen das Einfrieren
    # ------------------------------------------------------------------

    def aktualisieren(self):
        if self._api is None or self._laedt_gerade:
            return
        self._laedt_gerade = True
        self._aktualisieren_button.configure(state="disabled", text="Lade...")
        self._status_label.configure(text="Aktualisiere Daten...")
        self._log_leeren()

        thread = threading.Thread(target=self._daten_im_hintergrund_laden, daemon=True)
        thread.start()

    def _daten_im_hintergrund_laden(self):
        # WICHTIG: Dieser Methodenkörper läuft in einem Hintergrund-Thread.
        # Hier dürfen ausschließlich Netzwerkaufrufe/reine Python-Objekte
        # verwendet werden - niemals direkt CTk-Widgets anfassen. Die
        # Weitergabe an die GUI erfolgt über self.after(0, ...).
        ergebnis = {"noten": [], "endnoten": [], "plan": [], "profil": None, "fehler": []}
 
        # Normale Einzelnoten - das ist die Hauptquelle für Schnitt & Co.
        try:
            ergebnis["noten"] = self._api.noten_abrufen()
            self._log(f"✅ Noten geladen ({len(ergebnis['noten'])} Einzelnoten)")
        except BesteSchuleAPIError as exc:
            ergebnis["fehler"].append(f"Noten: {exc}")
            self._log(f"❌ Noten: {exc}")
 
        # Endnoten nur als Ergänzung (Spalte "Endnote") - kein Fehler, wenn sie fehlen.
        try:
            ergebnis["endnoten"] = self._api.endnoten_abrufen()
            self._log(f"✅ Endnoten geladen ({len(ergebnis['endnoten'])} Einträge)")
        except BesteSchuleAPIError as exc:
            self._log(f"⚠️ Endnoten nicht verfügbar: {exc}")
 
        try:
            daten, pfad = self._api.stundenplan_abrufen()
            for eintrag in daten:
                if isinstance(eintrag, dict):
                    eintrag.setdefault("_quelle", "Stundenplan")
            ergebnis["plan"].extend(daten)
            self._log(f"✅ Stundenplan geladen über {pfad} ({len(daten)} Einträge)")
        except BesteSchuleAPIError as exc:
            self._log(f"⚠️ Stundenplan nicht verfügbar: {exc}")
 
        try:
            daten, pfad = self._api.klassenbuch_abrufen()
            for eintrag in daten:
                if isinstance(eintrag, dict):
                    eintrag.setdefault("_quelle", "Klassenbuch")
            ergebnis["plan"].extend(daten)
            self._log(f"✅ Klassenbuch geladen über {pfad} ({len(daten)} Einträge)")
        except BesteSchuleAPIError as exc:
            self._log(f"⚠️ Klassenbuch nicht verfügbar: {exc}")
 
        try:
            ergebnis["profil"] = self._api.profil_abrufen()
            self._log("✅ Profil geladen")
        except BesteSchuleAPIError as exc:
            ergebnis["fehler"].append(f"Profil: {exc}")
            self._log(f"⚠️ Profil nicht verfügbar: {exc}")
 
        self.after(0, self._daten_uebernehmen, ergebnis)
    def _daten_uebernehmen(self, ergebnis):
        self._laedt_gerade = False
        self._aktualisieren_button.configure(state="normal", text="🔄 Aktualisieren")
 
        self._noten_anzeigen(ergebnis["noten"], ergebnis["endnoten"])
        if ergebnis["noten"] and getattr(self, "_notenverlauf", None) is not None:
            try:
                zaehler = self._notenverlauf.uebernehmen(ergebnis["noten"])
                self._log_anhaengen(f"📈 Notenverlauf: {zaehler['neu']} neu, {zaehler['geaendert']} geändert, "
                                    f"{zaehler['unveraendert']} unverändert übernommen")
            except OSError as exc:
                self._log_anhaengen(f"⚠️ Notenverlauf konnte nicht gespeichert werden: {exc}")
        self._plan_anzeigen(ergebnis["plan"])
        self._profil_anzeigen(ergebnis["profil"])
 
        zeitstempel = datetime.now().strftime("%H:%M:%S")
        if ergebnis["fehler"]:
            self._status_label.configure(
                text=f"Verbunden - aktualisiert um {zeitstempel} (mit Hinweisen, siehe Verbindungsdetails)"
            )
        else:
            self._status_label.configure(text=f"Verbunden - zuletzt aktualisiert um {zeitstempel}")
    # -- Log im Tab "Verbindungsdetails", thread-sicher über after() --

    def _log(self, zeile):
        self.after(0, self._log_anhaengen, zeile)

    def _log_anhaengen(self, zeile):
        if not hasattr(self, "_details_text"):
            return
        self._details_text.configure(state="normal")
        self._details_text.insert("end", zeile + "\n")
        self._details_text.see("end")
        self._details_text.configure(state="disabled")

    def _log_leeren(self):
        if not hasattr(self, "_details_text"):
            return
        self._details_text.configure(state="normal")
        self._details_text.delete("1.0", "end")
        self._details_text.configure(state="disabled")

    # -- Befüllen der einzelnen Tabs aus den geladenen Rohdaten --

    def _noten_anzeigen(self, noten_roh, endnoten_roh=None):
        """Übernimmt neu geladene Rohdaten und zeichnet den Noten-Tab neu."""
        self._noten_roh = list(noten_roh or [])
        self._endnoten_roh = list(endnoten_roh or [])
 
        faecher = noten_logik.faecher_namen(noten_logik.parse_noten(self._noten_roh))
        werte = ["Alle Fächer"] + faecher
        aktuell = self._fach_filter.get()
        self._fach_filter.configure(values=werte)
        if aktuell not in werte:
            self._fach_filter.set("Alle Fächer")
 
        self._noten_neu_zeichnen()
 
    def _noten_tab_aufbauen(self, tab):
        self._noten_roh = []
        self._endnoten_roh = []
 
        # Der allgemeine Tab-Aufbau gibt Zeile 0 Gewicht 1 - hier soll aber
        # die Listenzeile (2) wachsen, nicht die Kennzahlen-Zeile.
        tab.grid_rowconfigure(0, weight=0)
        tab.grid_rowconfigure(2, weight=1)
        tab.grid_columnconfigure(0, weight=5, uniform="noten_spalten")
        tab.grid_columnconfigure(1, weight=6, uniform="noten_spalten")
 
        self._noten_kopf = ctk.CTkFrame(tab, fg_color="transparent")
        self._noten_kopf.grid(row=0, column=0, columnspan=2, sticky="we", padx=5, pady=(5, 0))
        for spalte in range(5):
            self._noten_kopf.grid_columnconfigure(spalte, weight=1, uniform="noten_karten")
 
        steuerung = ctk.CTkFrame(tab, fg_color="transparent")
        steuerung.grid(row=1, column=0, columnspan=2, sticky="we", padx=5, pady=8)
 
        ctk.CTkLabel(
            steuerung, text="Fach:", text_color="black",
            font=ctk.CTkFont("Candara", 13, "bold"),
        ).pack(side="left", padx=(5, 6))
 
        self._fach_filter = ctk.CTkComboBox(
            steuerung, values=["Alle Fächer"], width=200, state="readonly",
            command=lambda _auswahl: self._noten_neu_zeichnen(),
        )
        self._fach_filter.set("Alle Fächer")
        self._fach_filter.pack(side="left")
 
        self._gewichten_schalter = ctk.CTkSwitch(
            steuerung, text=f"Klassenarbeiten zu {round(noten_logik.KA_ANTEIL * 100)} % gewichten",
            text_color="black", font=ctk.CTkFont("Candara", 13),
            command=self._noten_neu_zeichnen,
        )
        self._gewichten_schalter.select()
        self._gewichten_schalter.pack(side="left", padx=25)
 
        self._noten_hinweis = ctk.CTkLabel(
            steuerung, text="", text_color=FARBE_FEHLER, font=ctk.CTkFont("Candara", 12),
        )
        self._noten_hinweis.pack(side="right", padx=5)
 
        self._faecher_liste = ctk.CTkScrollableFrame(tab, fg_color=FARBE_TABELLE_INNEN)
        self._faecher_liste.grid(row=2, column=0, sticky="nsew", padx=(5, 3), pady=5)
 
        self._noten_liste = ctk.CTkScrollableFrame(tab, fg_color=FARBE_TABELLE_INNEN)
        self._noten_liste.grid(row=2, column=1, sticky="nsew", padx=(3, 5), pady=5)
 
    def _noten_neu_zeichnen(self):
        """Rechnet aus den gespeicherten Rohdaten alles neu (ohne Netzwerk) -
        wird bei neuen Daten, Fach-Filter und Gewichtungs-Schalter aufgerufen."""
        noten = noten_logik.parse_noten(self._noten_roh)
        faecher = noten_logik.fach_uebersicht(noten, bool(self._gewichten_schalter.get()))
        gesamt = noten_logik.gesamtschnitt(faecher)
        endnoten = noten_logik.neueste_endnoten(self._endnoten_roh)
 
        self._karten_zeichnen(noten, faecher, gesamt)
        self._faecher_uebersicht_anzeigen(faecher, endnoten)
 
        ausgewaehlt = self._fach_filter.get()
        sichtbar = noten if ausgewaehlt == "Alle Fächer" else [n for n in noten if n.fach == ausgewaehlt]
        self._notenliste_anzeigen(sichtbar)
 
        if not noten and endnoten:
            self._noten_hinweis.configure(
                text="Keine Einzelnoten gefunden - es gibt nur Endnoten."
            )
        else:
            self._noten_hinweis.configure(text="")
 
    def _reiter_gewechselt(self, tabs):
        """E37 F7: Ziele beim Öffnen neu bewerten (neue Noten, neuer Tag)."""
        if tabs.get() == "Ziele" and getattr(self, "_schulziele", None) is not None:
            self._schulziele.aktualisieren()

    def _karte_bauen(self, spalte, titel, wert, untertitel="", wert_farbe="black"):
        karte = ctk.CTkFrame(self._noten_kopf, fg_color=FARBE_KARTE, corner_radius=12)
        karte.grid(row=0, column=spalte, sticky="nsew", padx=4, pady=2)
 
        ctk.CTkLabel(
            karte, text=titel, text_color=FARBE_KARTE_TITEL, anchor="w",
            font=ctk.CTkFont("Candara", 12, "bold"),
        ).pack(anchor="w", padx=12, pady=(8, 0))
        ctk.CTkLabel(
            karte, text=wert, text_color=wert_farbe, anchor="w", justify="left",
            height=0, wraplength=170, font=ctk.CTkFont("Candara", 22, "bold"),
        ).pack(anchor="w", padx=12)
        ctk.CTkLabel(
            karte, text=untertitel, text_color="black", anchor="w", justify="left",
            height=0, wraplength=170, font=ctk.CTkFont("Candara", 12),
        ).pack(anchor="w", padx=12, pady=(0, 8))
 
    def _karten_zeichnen(self, noten, faecher, gesamt):
        for kind in self._noten_kopf.winfo_children():
            kind.destroy()
 
        if gesamt is None:
            self._karte_bauen(0, "Gesamtschnitt", "-", "Noch keine Einzelnoten")
        else:
            punkte = noten_logik.punkte_aus_note(gesamt)
            self._karte_bauen(
                0, "Gesamtschnitt", noten_logik.note_text(gesamt),
                f"≈ {noten_logik.punkte_text(punkte)} Punkte",
            )
 
        self._karte_bauen(1, "Erfasste Noten", str(len(noten)), f"in {len(faecher)} Fächern")
 
        if faecher:
            bestes = min(faecher, key=lambda f: f.schnitt)
            schwaechstes = max(faecher, key=lambda f: f.schnitt)
            self._karte_bauen(2, "Bestes Fach", bestes.fach, f"Ø {noten_logik.note_text(bestes.schnitt)}")
            self._karte_bauen(
                3, "Schwächstes Fach", schwaechstes.fach,
                f"Ø {noten_logik.note_text(schwaechstes.schnitt)}",
            )
        else:
            self._karte_bauen(2, "Bestes Fach", "-")
            self._karte_bauen(3, "Schwächstes Fach", "-")
 
        ziel = noten_logik.ziel_check(faecher, gesamt)
        if ziel is None:
            self._karte_bauen(4, "Ziel-Check", "-", "Noch keine Einzelnoten")
            return
 
        zeilen = [f"Schnitt unter {noten_logik.ZIEL_SCHNITT_MAX:.1f}: {'✓' if ziel['schnitt_ok'] else '✗'}"]
        if ziel["faecher_unter"]:
            namen = ", ".join(f.fach for f in ziel["faecher_unter"][:3])
            if len(ziel["faecher_unter"]) > 3:
                namen += " …"
            zeilen.append(f"Unter {noten_logik.ZIEL_MIN_PUNKTE} Punkten: {namen}")
        else:
            zeilen.append(f"Kein Fach unter {noten_logik.ZIEL_MIN_PUNKTE} Punkten ✓")
 
        self._karte_bauen(
            4, "Ziel-Check", "✓ auf Kurs" if ziel["erreicht"] else "⚠ noch offen",
            "\n".join(zeilen), FARBE_OK if ziel["erreicht"] else FARBE_FEHLER,
        )
 
    def _faecher_uebersicht_anzeigen(self, faecher, endnoten):
        container = self._faecher_liste
        for kind in container.winfo_children():
            kind.destroy()
 
        spalten = ["Fach", "Ø Note", "Punkte", "Anz.", "Trend", "Endnote"]
        # Kurze Spalten behalten ihre Breite (Gewicht 0), nur "Fach" darf wachsen.
        for spalten_index, gewicht in enumerate((3, 0, 0, 0, 0, 0)):
            container.grid_columnconfigure(spalten_index, weight=gewicht)
 
        for spalten_index, titel in enumerate(spalten):
            ctk.CTkLabel(
                container, text=titel, font=ctk.CTkFont("Candara", 13, "bold"),
                text_color="black", anchor="w",
            ).grid(row=0, column=spalten_index, sticky="we", padx=5, pady=(6, 6))
 
        # (Texte, Farbe für Schnitt/Punkte, Farbe für Trend)
        zeilen = []
        for fach in faecher:
            in_ordnung = noten_logik.punkte_gerundet(fach.punkte) >= noten_logik.ZIEL_MIN_PUNKTE
            trend_farbe = {"↑": FARBE_OK, "↓": FARBE_FEHLER}.get(fach.trend, "black")
            zeilen.append((
                (fach.fach, noten_logik.note_text(fach.schnitt), noten_logik.punkte_text(fach.punkte),
                 str(fach.anzahl), fach.trend, endnoten.get(fach.fach, "-")),
                FARBE_OK if in_ordnung else FARBE_FEHLER, trend_farbe,
            ))
 
        # Fächer, für die es nur eine Endnote gibt (noch keine Einzelnoten)
        bekannt = {fach.fach for fach in faecher}
        for fach_name in sorted(endnoten, key=str.casefold):
            if fach_name not in bekannt:
                zeilen.append(((fach_name, "-", "-", "0", "–", endnoten[fach_name]), "black", "black"))
 
        if not zeilen:
            ctk.CTkLabel(
                container, text="Keine Daten gefunden.", text_color="black",
                font=ctk.CTkFont("Candara", 13),
            ).grid(row=1, column=0, columnspan=len(spalten), pady=25)
            return
 
        for zeilen_index, (werte, farbe, trend_farbe) in enumerate(zeilen, start=1):
            hintergrund = FARBE_ZEILE_HELL if zeilen_index % 2 else FARBE_ZEILE_DUNKEL
            for spalten_index, wert in enumerate(werte):
                if spalten_index in (1, 2):
                    textfarbe = farbe
                elif spalten_index == 4:
                    textfarbe = trend_farbe
                else:
                    textfarbe = "black"
                ctk.CTkLabel(
                    container, text=wert, font=ctk.CTkFont("Candara", 12, "bold" if spalten_index == 1 else "normal"),
                    text_color=textfarbe, fg_color=hintergrund, anchor="w",
                ).grid(row=zeilen_index, column=spalten_index, sticky="we", padx=5, pady=1, ipady=5)
 
    def _notenliste_anzeigen(self, noten):
        zeilen = [
            (n.fach, n.wert_text, noten_logik.gewicht_text(n.gewicht), noten_logik.art_text(n.art),
             noten_logik.datum_text(n.datum), n.bezeichnung)
            for n in noten
        ]
        self._tabelle_befuellen(
            self._noten_liste, ["Fach", "Note", "Gew.", "Art", "Datum", "Bezeichnung"], zeilen,
            schriftgroesse=12, spaltengewichte=(2, 0, 0, 1, 1, 3), zellen_padx=5,
        )

    def _plan_anzeigen(self, eintraege):
        zeilen = []
        for eintrag in eintraege:
            if not isinstance(eintrag, dict):
                continue
            subjekt = eintrag.get("subject", {}) if isinstance(eintrag.get("subject"), dict) else {}
            fach = feld(eintrag, "subject_name", "") or feld(subjekt, "name", "-")
            stunde = feld(eintrag, "period", "") or feld(eintrag, "hour", "-")
            raum = feld(eintrag, "room", "") or feld(eintrag, "room_name", "-")
            info = feld(eintrag, "info", "") or feld(eintrag, "topic", "") or feld(eintrag, "note", "")
            quelle = eintrag.get("_quelle", "-")
            zeilen.append((quelle, stunde, fach, raum, info))
        self._tabelle_befuellen(self._plan_liste, ["Quelle", "Stunde", "Fach", "Raum", "Info"], zeilen)

    def _profil_anzeigen(self, profil):
        for kind in self._profil_frame.winfo_children():
            kind.destroy()

        if not profil:
            ctk.CTkLabel(
                self._profil_frame, text="Profil konnte nicht geladen werden.",
                text_color="black", font=ctk.CTkFont("Candara", 13),
            ).pack(pady=25)
            return

        name = feld(profil, "name", "")
        if not name:
            vorname = feld(profil, "firstname", "")
            nachname = feld(profil, "lastname", "")
            name = f"{vorname} {nachname}".strip()

        zeilen = [
            ("Name", name),
            ("Benutzername", feld(profil, "username", "")),
            ("E-Mail", feld(profil, "email", "")),
            ("Rolle", feld(profil, "role", "") or feld(profil, "type", "")),
        ]
        for zeilen_index, (label, wert) in enumerate(zeilen):
            ctk.CTkLabel(
                self._profil_frame, text=f"{label}:", text_color="black",
                font=ctk.CTkFont("Candara", 14, "bold"),
            ).grid(row=zeilen_index, column=0, sticky="w", padx=18, pady=10)
            ctk.CTkLabel(
                self._profil_frame, text=wert if wert else "-", text_color="black",
                font=ctk.CTkFont("Candara", 14),
            ).grid(row=zeilen_index, column=1, sticky="w", padx=18, pady=10)
