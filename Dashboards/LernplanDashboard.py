"""LernplanDashboard - Detailansicht für einen einzelnen Lernplan mit
Übersicht, Schritte-Checkliste, YouTube-Videos, Notizen und KI-gestützter
Planerstellung über Jarvis (lokale Modelle - siehe Hinweis in
_jarvis_plan_erstellen)."""

import io
import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from Dashboards.LernplanVideoImportPopup import LernplanVideoImportPopup
from KI_Module.ki_manager import frage_ki
from Lernvideo_Modul import video_store, youtube_metadata
from src.application.services import lernplan_import
from ui import theme as ui_theme

# Grundfarben vor dem ersten Farbschema. Danach gilt das Schema: jede Fläche/Schrift bekommt beim ERZEUGEN die Farbe
# ihrer Rolle (``LernplanDashboard._farbe``) – 13.12.2026: vorher festes Grün, das erst später (Schritte) oder gar
# nicht (Videos) nachgefärbt wurde: Videozeilen blieben grün, Schrittzeilen blitzten beim Laden grün auf.
FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"
_ERSATZ = {"text": "white", "text_gedaempft": "#d5e8d5", "text_hintergrund": "black", "knopf_hover": "#1f4d24"}

# Cache für bereits geladene Thumbnails (video_id -> CTkImage), damit ein
# erneutes Rendern derselben Videoliste (z. B. nach jedem Abhaken) nicht
# jedes Mal neu über's Netzwerk nachladen muss. Modul-Ebene, weil die
# Thumbnails plan-übergreifend dieselben bleiben.
_THUMBNAIL_CACHE: dict[str, "ctk.CTkImage"] = {}


class LernplanDashboard(ctk.CTkFrame):
    """
    Detailseite für einen Lernplan. Wird EINMAL erzeugt und über .laden(plan)
    jeweils mit einem neuen Plan befüllt - gleiches Muster wie HobbyDashboard.
    """

    BEREICHE = (
        ("uebersicht", "Übersicht"),
        ("schritte", "Schritte"),
        ("videos", "YouTube-Videos"),
        ("notizen", "Notizen"),
        ("jarvis_plan", "Mit Jarvis planen"),
        ("einstellungen", "Einstellungen"),
    )

    def __init__(self, master, on_speichern, on_loeschen, zurueck_callback, fg_color_bg="#56c15f", fg_color_sb="#326237", **kwargs):
        super().__init__(master, **kwargs)
        self.fg_color_bg = fg_color_bg
        self.fg_color_sb = fg_color_sb
        self.on_speichern = on_speichern
        self.on_loeschen = on_loeschen
        self.zurueck_callback = zurueck_callback

        self.aktueller_plan = None
        self.aktueller_bereich = None
        self._jarvis_vorschlaege = []
        self._aktuelle_videodaten = None  # zuletzt geladene video_store.LernplanVideoDaten

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self._header_erstellen()
        self._navigation_erstellen()
        self._inhaltsbereiche_erstellen()
        self._bereich_anzeigen("uebersicht")

    def _farbe(self, rolle: str):
        """Farbe einer Rolle im aktuellen Farbschema (Karten = ``sidebar``, Schrift darauf = ``text``, Listen =
        ``hintergrund`` …), vor dem ersten Schema die Grundfarben dieser Ansicht."""
        ersatz = {"sidebar": self.fg_color_sb, "hintergrund": self.fg_color_bg, "karte": self.fg_color_bg,
                  "knopf": getattr(self, "_standard_button_farbe", None)}.get(rolle)
        return ui_theme.rolle(rolle, ersatz or _ERSATZ.get(rolle, self.fg_color_sb))

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------
    def _header_erstellen(self):
        self.header_frame = ctk.CTkFrame(self, fg_color=self.fg_color_sb, corner_radius=0, height=80)
        self.header_frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.header_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(
            self.header_frame, text="← Zurück", width=100,
            command=lambda: self.zurueck_callback()
        ).grid(row=0, column=0, padx=15, pady=15, sticky="w")

        text_frame = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        text_frame.grid(row=0, column=1, sticky="w", padx=10)

        self.header_name_label = ctk.CTkLabel(
            text_frame, text="", text_color=self._farbe("text"), font=ctk.CTkFont("Candara", size=26, weight="bold"))
        self.header_name_label.pack(anchor="w")

        self.header_fach_label = ctk.CTkLabel(
            text_frame, text="", text_color=self._farbe("text"), font=ctk.CTkFont("Candara", size=14))
        self.header_fach_label.pack(anchor="w")

    def _navigation_erstellen(self):
        self.nav_frame = ctk.CTkFrame(self, fg_color=self.fg_color_sb, width=180, corner_radius=0)
        self.nav_frame.grid(row=1, column=0, sticky="nsw")

        self.nav_buttons = {}
        self._standard_button_farbe = None
        for schluessel, beschriftung in self.BEREICHE:
            button = ctk.CTkButton(
                self.nav_frame, text=beschriftung, anchor="w",
                command=lambda s=schluessel: self._bereich_anzeigen(s)
            )
            button.pack(fill="x", padx=10, pady=6)
            self.nav_buttons[schluessel] = button
            if self._standard_button_farbe is None:
                self._standard_button_farbe = button.cget("fg_color")

    def _inhaltsbereiche_erstellen(self):
        self.inhalt_frame = ctk.CTkFrame(self, fg_color=self.fg_color_bg, corner_radius=0)
        self.inhalt_frame.grid(row=1, column=1, sticky="nsew", padx=10, pady=10)
        self.inhalt_frame.grid_rowconfigure(0, weight=1)
        self.inhalt_frame.grid_columnconfigure(0, weight=1)

        self.bereich_frames = {
            "uebersicht": self._uebersicht_erstellen(),
            "schritte": self._schritte_erstellen(),
            "videos": self._videos_erstellen(),
            "notizen": self._notizen_erstellen(),
            "jarvis_plan": self._jarvis_plan_erstellen(),
            "einstellungen": self._einstellungen_erstellen(),
        }

    def _bereich_anzeigen(self, schluessel: str):
        if self.aktueller_bereich is not None:
            self.bereich_frames[self.aktueller_bereich].grid_forget()
        self.bereich_frames[schluessel].grid(row=0, column=0, sticky="nsew")
        self.aktueller_bereich = schluessel
        for s, button in self.nav_buttons.items():
            # vorher: gewählt fest „#1f4d24“, die übrigen in der beim Start gemerkten Grundfarbe (grün) – bei jedem Wechsel
            button.configure(fg_color=self._farbe("knopf_hover") if s == schluessel else self._farbe("knopf"))

    # ------------------------------------------------------------------
    # Öffentliche Schnittstelle
    # ------------------------------------------------------------------
    def laden(self, plan):
        self.aktueller_plan = plan
        self._jarvis_vorschlaege = []
        for widget in self.jarvis_ergebnis_frame.winfo_children():
            widget.destroy()
        self._header_aktualisieren()
        self._alle_bereiche_aktualisieren()
        self._bereich_anzeigen("uebersicht")

    def _header_aktualisieren(self):
        self.header_name_label.configure(text=self.aktueller_plan.lernplanname)
        self.header_fach_label.configure(text=self.aktueller_plan.aktuelles_fach or "Kein Fach angegeben")

    def _alle_bereiche_aktualisieren(self):
        self._uebersicht_aktualisieren()
        self._schritte_aktualisieren()
        self._videos_aktualisieren()
        self._notizen_aktualisieren()
        self._einstellungen_aktualisieren()

    def _speichern_und_aktualisieren(self):
        """Zentrale Stelle: Fortschritt aus Schritten neu berechnen, speichern,
        alle Bereiche neu anzeigen. Wird nach jeder Schritt-Änderung aufgerufen."""
        self.aktueller_plan.fortschritt_neu_berechnen()
        self.on_speichern(self.aktueller_plan)
        self._alle_bereiche_aktualisieren()

    # ------------------------------------------------------------------
    # Übersicht
    # ------------------------------------------------------------------
    def _uebersicht_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)

        self.uebersicht_thema_label = self._textblock(frame, 0, "Aktuelles Thema")

        fortschritt_container = ctk.CTkFrame(frame, fg_color=self._farbe("sidebar"), corner_radius=10)
        fortschritt_container.grid(row=1, column=0, sticky="ew", padx=20, pady=10)
        fortschritt_container.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            fortschritt_container, text="Fortschritt", text_color=self._farbe("text"), anchor="w",
            font=ctk.CTkFont("Candara", size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w", padx=15, pady=(10, 5))

        self.uebersicht_fortschrittsbalken = ctk.CTkProgressBar(fortschritt_container)
        self.uebersicht_fortschrittsbalken.grid(row=1, column=0, sticky="ew", padx=15, pady=(0, 5))

        self.uebersicht_fortschritt_text = ctk.CTkLabel(fortschritt_container, text="", text_color=self._farbe("text"))
        self.uebersicht_fortschritt_text.grid(row=2, column=0, sticky="w", padx=15, pady=(0, 10))

        return frame

    def _textblock(self, parent, zeile, ueberschrift):
        container = ctk.CTkFrame(parent, fg_color=self._farbe("sidebar"), corner_radius=10)
        container.grid(row=zeile, column=0, sticky="ew", padx=20, pady=10)
        container.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            container, text=ueberschrift, text_color=self._farbe("text"), anchor="w",
            font=ctk.CTkFont("Candara", size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w", padx=15, pady=(10, 0))

        inhalt = ctk.CTkLabel(
            container, text="", text_color=self._farbe("text"), anchor="w", justify="left",
            wraplength=700, font=ctk.CTkFont("Candara", size=13)
        )
        inhalt.grid(row=1, column=0, sticky="w", padx=15, pady=(0, 10))
        return inhalt

    def _uebersicht_aktualisieren(self):
        plan = self.aktueller_plan
        self.uebersicht_thema_label.configure(text=plan.aktuelles_thema or "–")

        anteil = max(0, min(100, plan.fortschritt_prozent)) / 100
        self.uebersicht_fortschrittsbalken.set(anteil)

        anzahl_schritte = len(plan.schritte)
        erledigt = sum(1 for s in plan.schritte if s.get("erledigt"))
        if anzahl_schritte:
            text = f"{plan.fortschritt_prozent:.0f}% ({erledigt} von {anzahl_schritte} Schritten erledigt)"
        else:
            text = f"{plan.fortschritt_prozent:.0f}% (noch keine Schritte angelegt)"
        self.uebersicht_fortschritt_text.configure(text=text)

    # ------------------------------------------------------------------
    # Schritte
    # ------------------------------------------------------------------
    def _schritte_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        formular = ctk.CTkFrame(frame, fg_color="transparent")
        formular.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))
        formular.grid_columnconfigure(0, weight=1)
        self.schritt_neu_entry = ctk.CTkEntry(formular, placeholder_text="Nächste konkrete Lernaktion...")
        self.schritt_neu_entry.grid(row=0, column=0, sticky="ew", padx=5)
        self.schritt_faellig_entry = ctk.CTkEntry(formular, placeholder_text="Fällig am (JJJJ-MM-TT)", width=145)
        self.schritt_faellig_entry.grid(row=0, column=1, padx=5)
        ctk.CTkButton(formular, text="+ Hinzufügen", command=self._schritt_hinzufuegen, width=110).grid(row=0, column=2, padx=5)

        self.schritte_liste_frame = ctk.CTkScrollableFrame(frame, fg_color=self._farbe("karte"))
        self.schritte_liste_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        self.schritte_liste_frame.grid_columnconfigure(0, weight=1)
        return frame

    def _schritt_hinzufuegen(self):
        text = self.schritt_neu_entry.get().strip()
        if not text:
            return
        faellig_am = self.schritt_faellig_entry.get().strip()
        if faellig_am and not self._ist_gueltiges_datum(faellig_am):
            messagebox.showwarning("Eingabe", "Bitte 'Fällig am' als JJJJ-MM-TT angeben (oder leer lassen).")
            return
        self.aktueller_plan.schritte.append({"text": text, "erledigt": False, "faellig_am": faellig_am})
        self.schritt_neu_entry.delete(0, "end")
        self.schritt_faellig_entry.delete(0, "end")
        self._speichern_und_aktualisieren()

    @staticmethod
    def _ist_gueltiges_datum(text: str) -> bool:
        try:
            from datetime import datetime as _dt
            _dt.strptime(text, "%Y-%m-%d")
            return True
        except ValueError:
            return False
    def _schritt_umschalten(self, schritt: dict):
        schritt["erledigt"] = not schritt.get("erledigt", False)
        self._speichern_und_aktualisieren()

    def _schritt_entfernen(self, schritt: dict):
        if schritt in self.aktueller_plan.schritte:
            self.aktueller_plan.schritte.remove(schritt)
            self._speichern_und_aktualisieren()

    def _schritte_aktualisieren(self):
        for widget in self.schritte_liste_frame.winfo_children():
            widget.destroy()

        if not self.aktueller_plan.schritte:
            ctk.CTkLabel(self.schritte_liste_frame, text="Noch keine Schritte angelegt.").grid(
                row=0, column=0, sticky="w", padx=10, pady=10)
        elif getattr(self.aktueller_plan, "module", None):
            self._schritte_nach_modulen_zeichnen(self.aktueller_plan.module)
        else:
            for zeile, schritt in enumerate(self.aktueller_plan.schritte):
                self._schritt_zeile(zeile, schritt)
        ui_theme.nachfaerben(self.schritte_liste_frame)       # nachträglich gezeichnet: aktuelles Farbschema (E37 F1)

    def _schritte_nach_modulen_zeichnen(self, module):
        """Gegliederte Pläne (E37 F3): je Modul ein Kopf mit Stand, Zeitraum, Zielen und Voraussetzungen; die
        Schritte stehen nur bei aufgeklappten Modulen (sonst würde jede Änderung hunderte Zeilen neu zeichnen)."""
        gruppen = lernplan_import.module_gliedern(module, self.aktueller_plan.schritte)
        if not hasattr(self, "_offene_module") or getattr(self, "_offene_module_plan", None) is not self.aktueller_plan:
            aktuell = next((g["modul"].get("id") for g in gruppen if g["status"] in ("läuft", "bereit")), None)
            self._offene_module, self._offene_module_plan = {aktuell}, self.aktueller_plan
        zeile = 0
        for gruppe in gruppen:
            modul = gruppe["modul"]
            modul_id = modul.get("id")
            offen = modul_id in self._offene_module
            kopf = ctk.CTkFrame(self.schritte_liste_frame, fg_color=self._farbe("sidebar"), corner_radius=10)
            kopf.grid(row=zeile, column=0, sticky="ew", padx=5, pady=(10, 2))
            kopf.grid_columnconfigure(1, weight=1)
            zeile += 1
            ctk.CTkButton(kopf, text="▾" if offen else "▸", width=30,
                          command=lambda m=modul_id: self._modul_umschalten(m)).grid(row=0, column=0, padx=(8, 4), pady=6)
            titel = f"{modul['id']} · {modul['titel']}" if modul.get("id") else modul.get("titel", "")
            ctk.CTkLabel(kopf, text=f"{titel}   {gruppe['erledigt']}/{gruppe['gesamt']}", anchor="w",
                         text_color=self._farbe("text"),
                         font=ctk.CTkFont("Candara", size=15, weight="bold")).grid(row=0, column=1, sticky="w", pady=6)
            stand = gruppe["status"] + (f" ({', '.join(gruppe['voraussetzungen_offen'])})" if gruppe["voraussetzungen_offen"] else "")
            ctk.CTkLabel(kopf, text=stand, anchor="e", text_color=self._farbe("text")).grid(row=0, column=2, sticky="e", padx=10)
            if offen:
                ziele = modul.get("ziele", [])
                zusatz = [modul.get("zeitraum", ""), ("Ziele: " + "; ".join(ziele)) if ziele else "",
                          ("Warum: " + modul["warum"]) if modul.get("warum") else ""]
                text = "\n".join(t for t in zusatz if t)
                if text:
                    ctk.CTkLabel(kopf, text=text, anchor="w", justify="left", wraplength=640, text_color=self._farbe("text"),
                                 font=ctk.CTkFont("Candara", size=12)).grid(row=1, column=1, columnspan=2, sticky="w",
                                                                           padx=(0, 10), pady=(0, 8))
                for schritt in gruppe["schritte"]:
                    self._schritt_zeile(zeile, schritt)
                    zeile += 1

    def _modul_umschalten(self, modul_id):
        if modul_id in self._offene_module:
            self._offene_module.discard(modul_id)
        else:
            self._offene_module.add(modul_id)
        self._schritte_aktualisieren()

    def _schritt_zeile(self, zeile, schritt):
        zeilen_frame = ctk.CTkFrame(self.schritte_liste_frame, fg_color=self._farbe("sidebar"), corner_radius=8)
        zeilen_frame.grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)
        zeilen_frame.grid_columnconfigure(1, weight=1)

        erledigt = schritt.get("erledigt", False)
        var = ctk.BooleanVar(value=erledigt)
        checkbox = ctk.CTkCheckBox(
            zeilen_frame, text="", variable=var, width=20,
            command=lambda s=schritt: self._schritt_umschalten(s)
        )
        checkbox.grid(row=0, column=0, padx=(10, 5), pady=8)

        schrift = ctk.CTkFont("Candara", size=13, overstrike=erledigt)
        text = lernplan_import.ART_TEXT.get(schritt.get("art", ""), "") + schritt.get("text", "")
        if schritt.get("hinweis"):
            text += f"\n{schritt['hinweis']}"
        ctk.CTkLabel(
            zeilen_frame, text=text, text_color=self._farbe("text"), anchor="w",
            font=schrift, justify="left", wraplength=480
        ).grid(row=0, column=1, sticky="w", padx=5, pady=8)

        if schritt.get("url", "").startswith(("https://", "http://")):
            ctk.CTkButton(zeilen_frame, text="Öffnen", width=80,
                          command=lambda u=schritt["url"]: webbrowser.open(u)).grid(row=0, column=2, padx=(5, 0), pady=8)
        ctk.CTkButton(
            zeilen_frame, text="Entfernen", width=90, fg_color="red",
            command=lambda s=schritt: self._schritt_entfernen(s)
        ).grid(row=0, column=3, padx=10, pady=8)

    # ------------------------------------------------------------------
    # YouTube-Videos (Import aus Lernplan-Dokumenten - siehe Lernvideo_Modul)
    # ------------------------------------------------------------------
    def _videos_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(3, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        kopf_frame = ctk.CTkFrame(frame, fg_color="transparent")
        kopf_frame.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))
        ctk.CTkButton(
            kopf_frame, text="+ Lernmaterial importieren", command=self._video_import_oeffnen
        ).pack(side="left")
        # Paket C (11.12.2026): eigene, rechtmäßige Dateien offline – DLive lädt nichts von YouTube herunter.
        ctk.CTkButton(
            kopf_frame, text="+ Eigene Datei (offline)", command=self._lokale_datei_hinzufuegen
        ).pack(side="left", padx=(8, 0))

        self.video_speicherort_label = ctk.CTkLabel(
            frame, text="", text_color=self._farbe("text_hintergrund"), font=ctk.CTkFont("Candara", size=11)
        )
        self.video_speicherort_label.grid(row=1, column=0, sticky="w", padx=20, pady=(0, 5))

        fortschritt_container = ctk.CTkFrame(frame, fg_color=self._farbe("sidebar"), corner_radius=10)
        fortschritt_container.grid(row=2, column=0, sticky="ew", padx=20, pady=5)
        fortschritt_container.grid_columnconfigure(0, weight=1)

        self.video_fortschrittsbalken = ctk.CTkProgressBar(fortschritt_container)
        self.video_fortschrittsbalken.grid(row=0, column=0, sticky="ew", padx=15, pady=(12, 5))
        self.video_fortschritt_text = ctk.CTkLabel(fortschritt_container, text="", text_color=self._farbe("text"))
        self.video_fortschritt_text.grid(row=1, column=0, sticky="w", padx=15, pady=(0, 10))

        self.videos_liste_frame = ctk.CTkScrollableFrame(frame, fg_color=self._farbe("karte"))
        self.videos_liste_frame.grid(row=3, column=0, sticky="nsew", padx=20, pady=10)
        self.videos_liste_frame.grid_columnconfigure(0, weight=1)

        return frame

    def _video_import_oeffnen(self):
        if self.aktueller_plan is None:
            return
        # Erst die ID absichern (siehe video_store.stelle_stabile_plan_id_sicher),
        # BEVOR das Popup geöffnet wird - das Popup liest self.plan.id
        # mehrfach selbst und braucht dafür bereits die stabile ID.
        _, warnung = video_store.stelle_stabile_plan_id_sicher(self.aktueller_plan, self.on_speichern)
        if warnung:
            messagebox.showwarning("Video-Isolation", warnung)
        LernplanVideoImportPopup(self, self.aktueller_plan, nach_import_callback=self._videos_aktualisieren)

    def _videos_aktualisieren(self):
        self._videos_zeichnen()
        ui_theme.nachfaerben(self.videos_liste_frame)    # Ecken/Lesbarkeit; die Farben stimmen schon beim Erzeugen

    def _videos_zeichnen(self):
        if self.aktueller_plan is None:
            return
        for widget in self.videos_liste_frame.winfo_children():
            widget.destroy()

        archivierte_datei = video_store.archiviere_verwaiste_geteilte_datei()
        if archivierte_datei is not None:
            messagebox.showwarning(
                "Alte, gemeinsam genutzte Video-Datei gefunden",
                "Frühere Lernpläne ohne eigene ID haben sich eine gemeinsame "
                "Videos-Datei geteilt (der gemeldete Fehler). Diese Datei "
                f"wurde archiviert unter:\n{archivierte_datei.name}\n\n"
                "Die Videos darin lassen sich im Nachhinein nicht mehr "
                "sicher einzelnen Lernplänen zuordnen - bitte betroffene "
                "Lernpläne bei Bedarf einmal neu importieren. Ab jetzt "
                "bekommt jeder Lernplan eine eigene, stabile ID und damit "
                "eigene, isolierte Videos.",
            )

        plan_id, warnung = video_store.stelle_stabile_plan_id_sicher(self.aktueller_plan, self.on_speichern)
        if warnung:
            messagebox.showwarning("Video-Isolation", warnung)
        daten = video_store.lade_videodaten(plan_id)
        self._aktuelle_videodaten = daten

        # Nur informativ mitgeführt (NICHT der Speicher-Schlüssel!), damit
        # man beim Blick in den Ordner auf Anhieb sieht, welche Datei zu
        # welchem Lernplan gehört, statt nur einer nichtssagenden ID.
        if daten.learning_plan_name != self.aktueller_plan.lernplanname:
            daten.learning_plan_name = self.aktueller_plan.lernplanname
            video_store.speichere_videodaten(daten)

        anzahl_offline, bytes_offline = video_store.speicherbelegung()
        self.video_speicherort_label.configure(
            text=f"📁 Videos dieses Lernplans liegen in: {video_store.projektrelativer_pfad_fuer_plan(plan_id)}"
                 f"   ·   Offline-Dateien (alle Lernpläne): {anzahl_offline} · {video_store.groesse_text(bytes_offline)}"
        )

        prozent = daten.fortschritt_prozent
        self.video_fortschrittsbalken.set(prozent / 100)
        erledigt = sum(1 for v in daten.videos if v.completed)
        if daten.videos:
            self.video_fortschritt_text.configure(
                text=f"{erledigt} / {len(daten.videos)} Videos abgeschlossen ({prozent:.0f} %)")
        else:
            self.video_fortschritt_text.configure(text="Noch keine Videos importiert.")

        if not daten.videos:
            ctk.CTkLabel(
                self.videos_liste_frame,
                text="Noch keine Videos. Nutze oben „+ Lernmaterial importieren“ (YouTube-Links) oder "
                     "„+ Eigene Datei (offline)“.",
            ).grid(row=0, column=0, sticky="w", padx=10, pady=10)
            return

        zeile = 0
        # --- Bereich 1: Offene Videos (nach Abschnitten gruppiert) ---
        hat_offene = False
        for abschnitt in daten.abschnitte_sortiert():
            offene_hier = [v for v in daten.videos_in_abschnitt(abschnitt.id) if not v.completed]
            if not offene_hier:
                continue

            hat_offene = True
            # Abschnitts-Überschrift für offene Videos
            ctk.CTkLabel(
                self.videos_liste_frame,
                text=f"{abschnitt.name}",
                text_color=self._farbe("text_hintergrund"), anchor="w",
                font=ctk.CTkFont("Candara", size=15, weight="bold"),
            ).grid(row=zeile, column=0, sticky="w", padx=5, pady=(12, 4))
            zeile += 1

            for video in offene_hier:
                self._video_zeile_erstellen(video, zeile)
                zeile += 1

        if not hat_offene and not any(v.completed for v in daten.videos):
            # Fall: Videos existieren, aber sind alle entweder leer (unwahrscheinlich) oder keiner ist offen
            # wird durch den Check unten (geschaute_videos) abgefangen.
            pass

        # --- Bereich 2: Geschaute Videos ---
        geschaute_videos = [v for v in daten.videos if v.completed]
        if geschaute_videos:
            # Optische Trennung / Header für geschaute Videos
            ctk.CTkLabel(
                self.videos_liste_frame,
                text="✅ Geschaute Videos",
                text_color=self._farbe("text_hintergrund"), anchor="w",
                font=ctk.CTkFont("Candara", size=16, weight="bold"),
            ).grid(row=zeile, column=0, sticky="w", padx=5, pady=(20, 8))
            zeile += 1

            for video in geschaute_videos:
                self._video_zeile_erstellen(video, zeile)
                zeile += 1
        elif not hat_offene:
            # Falls absolut gar keine Videos da sind (Sicherheits-Fallback)
            ctk.CTkLabel(
                self.videos_liste_frame,
                text="Keine Videos verfügbar.",
                text_color=self._farbe("text_hintergrund"), anchor="w",
            ).grid(row=zeile, column=0, sticky="w", padx=10, pady=10)


    def _video_zeile_erstellen(self, video, zeile):
        zeilen_frame = ctk.CTkFrame(self.videos_liste_frame, fg_color=self._farbe("sidebar"), corner_radius=8)
        zeilen_frame.grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)
        zeilen_frame.grid_columnconfigure(2, weight=1)

        # Rolle „karte“: von der Zeile abgesetzt und beim Nachfärben unverändert (keine abgeleitete Farbe, die sonst
        # umspringt); Schrift nach derselben Regel wie ui.theme (lesbarer Wunschton auf dieser Fläche)
        platzhalter = self._farbe("karte")
        thumb_label = ctk.CTkLabel(zeilen_frame, text="🎬", width=160, height=90, fg_color=platzhalter, corner_radius=6,
                                   text_color=ui_theme.lesbar(ui_theme.rolle("text_wunsch", "white"), platzhalter))
        thumb_label.grid(row=0, column=0, rowspan=2, padx=10, pady=10)
        _thumbnail_asynchron_laden(video.youtube_video_id, video.thumbnail_url, thumb_label)

        var = ctk.BooleanVar(value=video.completed)
        checkbox = ctk.CTkCheckBox(
            zeilen_frame, text="", variable=var, width=20,
            command=lambda v=video: self._video_status_umschalten(v)
        )
        checkbox.grid(row=0, column=1, padx=(5, 10), pady=8, sticky="n")

        schrift = ctk.CTkFont("Candara", size=13, overstrike=video.completed)
        ctk.CTkLabel(
            zeilen_frame, text=video.title, text_color=self._farbe("text"), anchor="w",
            font=schrift, justify="left", wraplength=420,
        ).grid(row=0, column=2, sticky="sw", padx=5, pady=(8, 0))

        lokal = video_store.lokale_datei_pfad(video)
        if video.quelle == "datei":
            zusatz_teile = [f"Eigene Datei · offline · {video_store.groesse_text(video.lokale_groesse)}"
                            if lokal else "Eigene Datei · Datei fehlt"]
        elif video.lokale_datei:
            zusatz_teile = [f"YouTube · mit Offline-Kopie ({video_store.groesse_text(video.lokale_groesse)})"
                            if lokal else "YouTube · Offline-Kopie fehlt"]
        else:
            zusatz_teile = ["YouTube · online"]
        if video.channel_name:
            zusatz_teile.append(video.channel_name)
        if video.duration_seconds:
            zusatz_teile.append(f"{video.duration_seconds // 60} min")
        if zusatz_teile:      # mindestens die Quelle (online/offline) steht immer da
            ctk.CTkLabel(
                zeilen_frame, text=" · ".join(zusatz_teile), text_color=self._farbe("text_gedaempft"), anchor="w",
                font=ctk.CTkFont("Candara", size=11),
            ).grid(row=1, column=2, sticky="nw", padx=5, pady=(0, 8))

        aktionen_frame = ctk.CTkFrame(zeilen_frame, fg_color="transparent")
        aktionen_frame.grid(row=0, column=3, rowspan=2, padx=10, pady=8)
        if video.quelle != "datei":
            ctk.CTkButton(
                aktionen_frame, text="▶ Online", width=120,
                command=lambda url=video.youtube_url: webbrowser.open(url)
            ).pack(pady=(0, 4))
        if lokal is not None:
            ctk.CTkButton(
                aktionen_frame, text="▶ Offline", width=120, command=lambda v=video: self._lokal_abspielen(v)
            ).pack(pady=(0, 4))
            if video.quelle != "datei":
                ctk.CTkButton(
                    aktionen_frame, text="Kopie entfernen", width=120,
                    command=lambda v=video: self._lokale_kopie_entfernen(v)
                ).pack(pady=(0, 4))
        elif video.quelle != "datei":
            ctk.CTkButton(
                aktionen_frame, text="Eigene Kopie …", width=120,
                command=lambda v=video: self._lokale_datei_hinzufuegen(v)
            ).pack(pady=(0, 4))
        ctk.CTkButton(
            aktionen_frame, text="Entfernen", width=120, fg_color="red",
            command=lambda v=video: self._video_loeschen(v)
        ).pack()

    def _video_status_umschalten(self, video):
        if self._aktuelle_videodaten is None:
            return
        video_store.video_status_umschalten(self._aktuelle_videodaten, video.id)
        self._videos_aktualisieren()

    def _video_loeschen(self, video):
        if self._aktuelle_videodaten is None:
            return
        zusatz = ("\n\nDie Offline-Kopie in DLive wird gelöscht, sobald kein Lernplan sie mehr nutzt; deine "
                  "Originaldatei bleibt unberührt." if video.lokale_datei else "")
        if not messagebox.askyesno(
            "Video entfernen", f"„{video.title}“ wirklich aus diesem Lernplan entfernen?{zusatz}"
        ):
            return
        video_store.video_entfernen(self._aktuelle_videodaten, video.id)
        self._videos_aktualisieren()

    # Paket C (11.12.2026): Offline nur mit eigenen, rechtmäßigen Dateien – Verlinkung (YouTube, online im Browser) und
    # lokale Datei (offline, im Datenordner) sind getrennt; eine Einbettung des YouTube-Players gibt es nicht.
    _RECHTE_HINWEIS = (
        "Offline speichern darfst du nur Dateien, an denen du die Rechte hast – z. B. eigene Aufnahmen, frei "
        "lizenzierte oder von der Schule bereitgestellte Videos. Videos von YouTube lädt DLive nicht herunter; "
        "YouTube-Einträge öffnen online im Browser.\n\nDie Datei wird in deinen DLive-Datenordner kopiert, das Original "
        "bleibt unverändert.\n\nDarfst du diese Datei offline nutzen?"
    )

    def _lokale_datei_hinzufuegen(self, zu_video=None):
        if self.aktueller_plan is None or self._aktuelle_videodaten is None:
            return
        pfad = filedialog.askopenfilename(
            title="Eigene Video- oder Audiodatei wählen",
            filetypes=[("Video/Audio", " ".join(f"*{e}" for e in video_store.VIDEO_ENDUNGEN)), ("Alle Dateien", "*.*")],
        )
        if not pfad:
            return
        if not messagebox.askyesno("Offline verfügbar machen", self._RECHTE_HINWEIS):
            return
        try:
            video_store.lokale_datei_hinzufuegen(
                self._aktuelle_videodaten, Path(pfad), zu_video_id=zu_video.id if zu_video is not None else None)
        except video_store.DuplikatFehler as e:
            messagebox.showinfo("Schon vorhanden", str(e))
            return
        except (OSError, ValueError, KeyError) as e:
            messagebox.showerror("Offline verfügbar machen", f"Nicht übernommen: {e}")
            return
        self._videos_aktualisieren()

    def _lokal_abspielen(self, video):
        pfad = video_store.lokale_datei_pfad(video)
        if pfad is None:
            messagebox.showwarning("Offline abspielen", "Die Offline-Datei fehlt. Entferne den Eintrag oder füge die Datei neu hinzu.")
            return
        fehler = video_store.abspielen(pfad)
        if fehler:
            messagebox.showerror("Offline abspielen", fehler)

    def _lokale_kopie_entfernen(self, video):
        if self._aktuelle_videodaten is None:
            return
        if not messagebox.askyesno(
            "Offline-Kopie entfernen",
            f"Die Offline-Kopie von „{video.title}“ entfernen? Der YouTube-Eintrag bleibt; deine Originaldatei bleibt unberührt.",
        ):
            return
        video_store.lokale_kopie_entfernen(self._aktuelle_videodaten, video.id)
        self._videos_aktualisieren()

    # ------------------------------------------------------------------
    # Notizen
    # ------------------------------------------------------------------
    def _notizen_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame, text="Notizen zu diesem Lernplan", anchor="w",
            font=ctk.CTkFont("Candara", size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(15, 5))

        self.notizen_textbox = ctk.CTkTextbox(frame)
        self.notizen_textbox.grid(row=1, column=0, sticky="nsew", padx=20, pady=5)

        ctk.CTkButton(frame, text="Speichern", command=self._notizen_speichern).grid(
            row=2, column=0, sticky="e", padx=20, pady=10)
        return frame

    def _notizen_aktualisieren(self):
        self.notizen_textbox.delete("1.0", "end")
        self.notizen_textbox.insert("1.0", self.aktueller_plan.notizen or "")

    def _notizen_speichern(self):
        self.aktueller_plan.notizen = self.notizen_textbox.get("1.0", "end").strip()
        self.on_speichern(self.aktueller_plan)
        messagebox.showinfo("Gespeichert", "Notizen wurden gespeichert.")

    # ------------------------------------------------------------------
    # Mit Jarvis planen
    # ------------------------------------------------------------------
    def _jarvis_plan_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(2, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame,
            text=(
                "Jarvis schlägt dir Lernschritte für ein Thema vor.\n"
                "Jarvis besteht aus lokalen KI-Modellen - ein kurzes, klares "
                "Thema führt zu deutlich besseren Ergebnissen als eine lange,\n"
                "komplizierte Anfrage."
            ),
            anchor="w", justify="left", font=ctk.CTkFont("Candara", size=12)
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(15, 5))

        eingabe_frame = ctk.CTkFrame(frame, fg_color="transparent")
        eingabe_frame.grid(row=1, column=0, sticky="ew", padx=20, pady=5)
        self.jarvis_thema_entry = ctk.CTkEntry(
            eingabe_frame, placeholder_text="z. B. Photosynthese, Bruchrechnung, Python-Listen", width=420)
        self.jarvis_thema_entry.grid(row=0, column=0, padx=5)
        ctk.CTkButton(eingabe_frame, text="Plan generieren", command=self._jarvis_plan_generieren).grid(row=0, column=1, padx=5)

        self.jarvis_ergebnis_frame = ctk.CTkScrollableFrame(frame, fg_color=self._farbe("karte"))
        self.jarvis_ergebnis_frame.grid(row=2, column=0, sticky="nsew", padx=20, pady=10)
        self.jarvis_ergebnis_frame.grid_columnconfigure(0, weight=1)

        return frame

    def _jarvis_plan_generieren(self):
        thema = self.jarvis_thema_entry.get().strip()
        if not thema:
            messagebox.showwarning("Eingabe", "Bitte gib ein Thema ein.")
            return

        prompt = (
            f"Erstelle einen umsetzbaren Lernpfad mit 6 bis 8 aufeinander aufbauenden "
            f"Schritten zum Thema '{thema}'. Nutze eine sinnvolle Mischung aus "
            "Grundlagen, einem nachvollzogenen Beispiel, aktivem Abruf ohne Unterlagen, "
            "einer gezielten Übung, einer Anwendung und einer kurzen Wiederholung. "
            "Jeder Schritt muss eine konkrete Handlung und ein überprüfbares Erfolgskriterium "
            "enthalten; nenne außerdem eine realistische Dauer in Minuten. Eine Aufgabe pro "
            "Zeile, keine Einleitung und keine zusätzlichen Absätze."
        )
        antwort = frage_ki(prompt)
        schritte = self._antwort_in_schritte_zerlegen(antwort)

        for widget in self.jarvis_ergebnis_frame.winfo_children():
            widget.destroy()

        if not schritte:
            ctk.CTkLabel(
                self.jarvis_ergebnis_frame,
                text="Jarvis' Antwort konnte nicht in einzelne Schritte zerlegt werden. Rohantwort:",
                anchor="w", justify="left", wraplength=600
            ).grid(row=0, column=0, sticky="w", padx=10, pady=5)
            ctk.CTkLabel(self.jarvis_ergebnis_frame, text=antwort, wraplength=600, justify="left").grid(
                row=1, column=0, sticky="w", padx=10, pady=5)
            self._jarvis_vorschlaege = []
            return

        self._jarvis_vorschlaege = schritte
        for zeile, text in enumerate(schritte):
            ctk.CTkLabel(
                self.jarvis_ergebnis_frame, text=f"{zeile + 1}. {text}", anchor="w",
                justify="left", wraplength=600
            ).grid(row=zeile, column=0, sticky="w", padx=10, pady=3)

        knopf_frame = ctk.CTkFrame(self.jarvis_ergebnis_frame, fg_color="transparent")
        knopf_frame.grid(row=len(schritte), column=0, sticky="w", pady=10)
        ctk.CTkButton(
            knopf_frame, text="Zu Schritten hinzufügen", command=self._jarvis_vorschlaege_uebernehmen
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            knopf_frame, text="Bestehende Schritte ersetzen", fg_color="#a83232",
            command=lambda: self._jarvis_vorschlaege_uebernehmen(ersetzen=True)
        ).pack(side="left", padx=5)

    @staticmethod
    def _antwort_in_schritte_zerlegen(antwort: str) -> list:
        """
        Zerlegt die Textantwort eines lokalen KI-Modells in einzelne Schritte.
        Erwartet KEINE strikte Formatierung (lokale Modelle liefern selten
        sauberes JSON) - erkennt nummerierte Zeilen ('1.', '2)', ...) oder
        mit '-'/'*'/'•' eingeleitete Zeilen und entfernt dieses Präfix.
        Zeilen ohne erkennbares Präfix werden unverändert als Schritt
        übernommen (Fallback, damit auch eine einfache Liste ohne Nummern
        funktioniert).
        """
        zeilen = [z.strip() for z in antwort.splitlines() if z.strip()]
        schritte = []
        for zeile in zeilen:
            bereinigt = zeile
            ziffern = ""
            rest_index = 0
            for zeichen in zeile:
                if zeichen.isdigit():
                    ziffern += zeichen
                    rest_index += 1
                else:
                    break
            if ziffern and zeile[rest_index:rest_index + 1] in (".", ")"):
                bereinigt = zeile[rest_index + 1:].strip()
            elif zeile[:1] in ("-", "*", "•"):
                bereinigt = zeile[1:].strip()
            if bereinigt:
                schritte.append(bereinigt)
        return schritte

    def _jarvis_vorschlaege_uebernehmen(self, ersetzen: bool = False):
        if not self._jarvis_vorschlaege:
            return
        neue_schritte = [{"text": t, "erledigt": False} for t in self._jarvis_vorschlaege]
        if ersetzen:
            self.aktueller_plan.schritte = neue_schritte
        else:
            self.aktueller_plan.schritte.extend(neue_schritte)
        self._speichern_und_aktualisieren()
        self._bereich_anzeigen("schritte")
        messagebox.showinfo("Übernommen", "Die Schritte wurden übernommen.")

    # ------------------------------------------------------------------
    # Einstellungen
    # ------------------------------------------------------------------
    def _einstellungen_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(frame, text="Name", anchor="w").grid(row=0, column=0, sticky="w", padx=20, pady=(15, 0))
        self.einst_name_entry = ctk.CTkEntry(frame)
        self.einst_name_entry.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(frame, text="Fach", anchor="w").grid(row=2, column=0, sticky="w", padx=20)
        self.einst_fach_entry = ctk.CTkEntry(frame)
        self.einst_fach_entry.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(frame, text="Aktuelles Thema", anchor="w").grid(row=4, column=0, sticky="w", padx=20)
        self.einst_thema_entry = ctk.CTkEntry(frame)
        self.einst_thema_entry.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkButton(
            frame, text="Änderungen speichern", command=self._einstellungen_speichern
        ).grid(row=6, column=0, sticky="w", padx=20, pady=(10, 30))

        gefahrenzone = ctk.CTkFrame(frame, fg_color=self._farbe("sidebar"), corner_radius=10)
        gefahrenzone.grid(row=7, column=0, sticky="ew", padx=20, pady=10)
        ctk.CTkLabel(
            gefahrenzone, text="Gefahrenzone", text_color=self._farbe("text"),
            font=ctk.CTkFont("Candara", size=14, weight="bold")
        ).pack(anchor="w", padx=15, pady=(10, 5))
        ctk.CTkButton(
            gefahrenzone, text="Lernplan löschen", fg_color="red", command=self._plan_loeschen_bestaetigen
        ).pack(anchor="w", padx=15, pady=(0, 15))

        return frame

    def _einstellungen_aktualisieren(self):
        plan = self.aktueller_plan
        self.einst_name_entry.delete(0, "end")
        self.einst_name_entry.insert(0, plan.lernplanname)
        self.einst_fach_entry.delete(0, "end")
        self.einst_fach_entry.insert(0, plan.aktuelles_fach)
        self.einst_thema_entry.delete(0, "end")
        self.einst_thema_entry.insert(0, plan.aktuelles_thema)

    def _einstellungen_speichern(self):
        neuer_name = self.einst_name_entry.get().strip()
        if not neuer_name:
            messagebox.showwarning("Eingabe", "Der Name darf nicht leer sein.")
            return

        self.aktueller_plan.lernplanname = neuer_name
        self.aktueller_plan.aktuelles_fach = self.einst_fach_entry.get().strip()
        self.aktueller_plan.aktuelles_thema = self.einst_thema_entry.get().strip()

        self.on_speichern(self.aktueller_plan)
        self._header_aktualisieren()
        messagebox.showinfo("Gespeichert", "Deine Änderungen wurden gespeichert.")

    def _plan_loeschen_bestaetigen(self):
        if not messagebox.askyesno(
            "Lernplan löschen", f"'{self.aktueller_plan.lernplanname}' wirklich endgültig löschen?"
        ):
            return
        vorhandene_id = getattr(self.aktueller_plan, "id", None)
        if vorhandene_id:
            # Nur löschen, wenn der Plan tatsächlich schon eine eigene,
            # stabile ID hatte - sonst würde hier ggf. die noch nicht
            # aufgeräumte GETEILTE Videos-Datei anderer Pläne mitgelöscht
            # (siehe stelle_stabile_plan_id_sicher / archiviere_verwaiste_geteilte_datei).
            video_store.loesche_videodaten(vorhandene_id)
        self.on_loeschen(self.aktueller_plan)


# ---------------------------------------------------------------------
# Thumbnail-Hilfsfunktion (Modul-Ebene, damit sie auch vom Import-Popup
# genutzt werden könnte, falls dort später auch Thumbnails gezeigt werden)
# ---------------------------------------------------------------------
def _thumbnail_asynchron_laden(video_id: str, thumbnail_url, ziel_label: "ctk.CTkLabel"):
    """Lädt ein Thumbnail im Hintergrund-Thread (blockiert die UI nicht,
    Punkt 13) und cached das Ergebnis. Scheitert das Laden oder existiert
    das Label inzwischen nicht mehr (z. B. weil der Benutzer weitergeklickt
    hat), passiert einfach nichts - niemals ein Absturz wegen eines
    fehlenden Thumbnails (Punkt 13)."""
    if not thumbnail_url:
        return

    cache_treffer = _THUMBNAIL_CACHE.get(video_id)
    if cache_treffer is not None:
        try:
            ziel_label.configure(image=cache_treffer, text="")
        except Exception:
            pass
        return

    def laden():
        rohbild = youtube_metadata.lade_thumbnail_bytes(thumbnail_url)
        if rohbild is None:
            return
        try:
            pil_bild = Image.open(io.BytesIO(rohbild)).convert("RGB")
        except Exception:
            return
        ctk_bild = ctk.CTkImage(light_image=pil_bild, dark_image=pil_bild, size=(160, 90))
        _THUMBNAIL_CACHE[video_id] = ctk_bild

        def anwenden():
            try:
                ziel_label.configure(image=ctk_bild, text="")
            except Exception:
                pass  # Label existiert evtl. nicht mehr (z. B. nach Tab-Wechsel)

        try:
            ziel_label.after(0, anwenden)
        except Exception:
            pass

    threading.Thread(target=laden, daemon=True).start()
