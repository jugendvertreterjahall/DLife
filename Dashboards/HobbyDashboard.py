"""HobbyDashboard - Detailansicht für ein einzelnes Hobby mit Übersicht,
Zielen, Statistik, Trainingslog, Notizen, Datei- und Bilderverwaltung sowie
Einstellungen."""

import os
import platform
import shutil
import subprocess
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"


class HobbyDashboard(ctk.CTkFrame):
    """
    Eigene Detailseite für ein Hobby. Wird EINMAL erzeugt und über
    .laden(hobby) jeweils mit einem neuen Hobby befüllt - genau wie die
    restliche App über app.show_frame zwischen Seiten wechselt, tauscht
    dieses Dashboard nur seinen Inhalt aus, statt neu gebaut zu werden.
    """

    BEREICHE = (
        ("uebersicht", "Übersicht"),
        ("ziele", "Ziele"),
        ("statistik", "Statistik"),
        ("training", "Training"),
        ("notizen", "Notizen"),
        ("dateien", "Dateien"),
        ("bilder", "Bilder"),
        ("einstellungen", "Einstellungen"),
    )
    BILD_ENDUNGEN = (".png", ".jpg", ".jpeg", ".gif", ".webp")

    def __init__(self, master, hobby_ordner: Path, on_speichern,
                 on_loeschen, zurueck_callback, fg_color_bg="#56c15f", fg_color_sb="#326237", **kwargs):
        super().__init__(master, **kwargs)
        self.fg_color_bg = fg_color_bg
        self.fg_color_sb = fg_color_sb
        self.hobby_ordner = hobby_ordner
        self.on_speichern = on_speichern
        self.on_loeschen = on_loeschen
        self.zurueck_callback = zurueck_callback

        self.aktuelles_hobby = None
        self.aktueller_bereich = None
        self._bild_referenzen = []  # hält CTkImage-Referenzen, sonst räumt der GC sie weg

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self._header_erstellen()
        self._navigation_erstellen()
        self._inhaltsbereiche_erstellen()
        self._bereich_anzeigen("uebersicht")

    # ------------------------------------------------------------------
    # Aufbau: Header, Navigation, Bereichs-Container
    # ------------------------------------------------------------------
    def _header_erstellen(self):
        self.header_frame = ctk.CTkFrame(self, fg_color=self.fg_color_sb, corner_radius=0, height=80)
        self.header_frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.header_frame.grid_columnconfigure(1, weight=1)

        zurueck_button = ctk.CTkButton(
            self.header_frame, text="← Zurück", width=100, fg_color="grey",
            command=lambda: self.zurueck_callback()
        )
        zurueck_button.grid(row=0, column=0, padx=15, pady=15, sticky="w")

        text_frame = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        text_frame.grid(row=0, column=1, sticky="w", padx=10)

        self.header_name_label = ctk.CTkLabel(
            text_frame, text="", text_color="white",
            font=ctk.CTkFont("Candara", size=26, weight="bold")
        )
        self.header_name_label.pack(anchor="w")

        self.header_definition_label = ctk.CTkLabel(
            text_frame, text="", text_color="white",
            font=ctk.CTkFont("Candara", size=14), wraplength=800, justify="left"
        )
        self.header_definition_label.pack(anchor="w")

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
            "ziele": self._ziele_erstellen(),
            "statistik": self._statistik_erstellen(),
            "training": self._training_erstellen(),
            "notizen": self._notizen_erstellen(),
            "dateien": self._dateien_erstellen(),
            "bilder": self._bilder_erstellen(),
            "einstellungen": self._einstellungen_erstellen(),
        }

    def _bereich_anzeigen(self, schluessel: str):
        if self.aktueller_bereich is not None:
            self.bereich_frames[self.aktueller_bereich].grid_forget()
        self.bereich_frames[schluessel].grid(row=0, column=0, sticky="nsew")
        self.aktueller_bereich = schluessel

        for s, button in self.nav_buttons.items():
            button.configure(fg_color="#1f4d24" if s == schluessel else self._standard_button_farbe)

    # ------------------------------------------------------------------
    # Öffentliche Schnittstelle
    # ------------------------------------------------------------------
    def laden(self, hobby):
        """Befüllt das Dashboard mit den Daten eines Hobbys."""
        self.aktuelles_hobby = hobby
        self._header_aktualisieren()
        self._alle_bereiche_aktualisieren()
        self._bereich_anzeigen("uebersicht")

    def _header_aktualisieren(self):
        self.header_name_label.configure(text=self.aktuelles_hobby.hobbyname)
        self.header_definition_label.configure(
            text=self.aktuelles_hobby.definition or "Keine Definition hinterlegt."
        )

    def _alle_bereiche_aktualisieren(self):
        self._uebersicht_aktualisieren()
        self._ziele_aktualisieren()
        self._statistik_aktualisieren()
        self._training_aktualisieren()
        self._notizen_aktualisieren()
        self._dateien_aktualisieren()
        self._bilder_aktualisieren()
        self._einstellungen_aktualisieren()

    # ------------------------------------------------------------------
    # Übersicht
    # ------------------------------------------------------------------
    def _uebersicht_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)

        self.uebersicht_definition_label = self._textblock(frame, 0, "Definition")
        self.uebersicht_ziele_label = self._textblock(frame, 1, "Ziele")
        self.uebersicht_warum_label = self._textblock(frame, 2, "Warum begonnen")
        self.uebersicht_kurzstatistik_label = self._textblock(frame, 3, "Kurzstatistik")
        return frame

    def _textblock(self, parent, zeile, ueberschrift):
        """Wiederverwendbarer Baustein für eine beschriftete Textkachel in der Übersicht."""
        container = ctk.CTkFrame(parent, fg_color=FARBE_SIDEBAR, corner_radius=10)
        container.grid(row=zeile, column=0, sticky="ew", padx=20, pady=10)
        container.grid_columnconfigure(0, weight=1)

        titel = ctk.CTkLabel(
            container, text=ueberschrift, text_color="white", anchor="w",
            font=ctk.CTkFont("Candara", size=16, weight="bold")
        )
        titel.grid(row=0, column=0, sticky="w", padx=15, pady=(10, 0))

        inhalt = ctk.CTkLabel(
            container, text="", text_color="white", anchor="w", justify="left",
            wraplength=700, font=ctk.CTkFont("Candara", size=13)
        )
        inhalt.grid(row=1, column=0, sticky="w", padx=15, pady=(0, 10))
        return inhalt

    def _uebersicht_aktualisieren(self):
        hobby = self.aktuelles_hobby
        self.uebersicht_definition_label.configure(text=hobby.definition or "–")
        self.uebersicht_ziele_label.configure(text=hobby.ziele or "–")
        self.uebersicht_warum_label.configure(text=hobby.warum_begonnen or "–")

        anzahl = len(hobby.training_log)
        if anzahl:
            letzte = max(e.get("datum", "") for e in hobby.training_log)
            text = f"{anzahl} Trainingseinheit(en) geloggt. Letzte Einheit: {letzte}"
        else:
            text = "Noch keine Trainingseinheiten geloggt."
        self.uebersicht_kurzstatistik_label.configure(text=text)

    # ------------------------------------------------------------------
    # Ziele
    # ------------------------------------------------------------------
    def _ziele_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        label = ctk.CTkLabel(frame, text="Deine Ziele für dieses Hobby", anchor="w",
                              font=ctk.CTkFont("Candara", size=16, weight="bold"))
        label.grid(row=0, column=0, sticky="w", padx=20, pady=(15, 5))

        self.ziele_textbox = ctk.CTkTextbox(frame)
        self.ziele_textbox.grid(row=1, column=0, sticky="nsew", padx=20, pady=5)

        speichern_button = ctk.CTkButton(frame, text="Speichern", fg_color="green",
                                          command=self._ziele_speichern)
        speichern_button.grid(row=2, column=0, sticky="e", padx=20, pady=10)
        return frame

    def _ziele_aktualisieren(self):
        self.ziele_textbox.delete("1.0", "end")
        self.ziele_textbox.insert("1.0", self.aktuelles_hobby.ziele or "")

    def _ziele_speichern(self):
        self.aktuelles_hobby.ziele = self.ziele_textbox.get("1.0", "end").strip()
        self.on_speichern(self.aktuelles_hobby)
        self._alle_bereiche_aktualisieren()
        messagebox.showinfo("Gespeichert", "Deine Ziele wurden gespeichert.")

    # ------------------------------------------------------------------
    # Statistik
    # ------------------------------------------------------------------
    def _statistik_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_columnconfigure((0, 1), weight=1)

        self.statistik_werte = {}
        beschriftungen = [
            ("anzahl", "Trainingseinheiten"),
            ("gesamtdauer", "Gesamtdauer"),
            ("durchschnitt", "Ø Dauer pro Einheit"),
            ("letzte", "Letzte Einheit"),
        ]
        for index, (schluessel, beschriftung) in enumerate(beschriftungen):
            kachel = ctk.CTkFrame(frame, fg_color=FARBE_SIDEBAR, corner_radius=10)
            kachel.grid(row=index // 2, column=index % 2, sticky="nsew", padx=20, pady=10)

            ctk.CTkLabel(kachel, text=beschriftung, text_color="white",
                         font=ctk.CTkFont("Candara", size=14)).pack(anchor="w", padx=15, pady=(10, 0))

            wert_label = ctk.CTkLabel(kachel, text="–", text_color="white",
                                       font=ctk.CTkFont("Candara", size=22, weight="bold"))
            wert_label.pack(anchor="w", padx=15, pady=(0, 10))
            self.statistik_werte[schluessel] = wert_label

        return frame

    def _statistik_aktualisieren(self):
        log = self.aktuelles_hobby.training_log
        anzahl = len(log)
        gesamt_minuten = sum(e.get("dauer_minuten", 0) for e in log)

        self.statistik_werte["anzahl"].configure(text=str(anzahl))
        self.statistik_werte["gesamtdauer"].configure(
            text=f"{gesamt_minuten // 60} h {gesamt_minuten % 60} min" if anzahl else "–"
        )
        self.statistik_werte["durchschnitt"].configure(
            text=f"{gesamt_minuten / anzahl:.0f} min" if anzahl else "–"
        )
        self.statistik_werte["letzte"].configure(
            text=max((e.get("datum", "") for e in log), default="–")
        )

    # ------------------------------------------------------------------
    # Training
    # ------------------------------------------------------------------
    def _training_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        formular = ctk.CTkFrame(frame, fg_color="transparent")
        formular.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))

        self.training_datum_entry = ctk.CTkEntry(formular, placeholder_text="Datum (JJJJ-MM-TT)", width=150)
        self.training_datum_entry.grid(row=0, column=0, padx=5)

        self.training_dauer_entry = ctk.CTkEntry(formular, placeholder_text="Dauer (Minuten)", width=130)
        self.training_dauer_entry.grid(row=0, column=1, padx=5)

        self.training_notiz_entry = ctk.CTkEntry(formular, placeholder_text="Notiz (optional)", width=250)
        self.training_notiz_entry.grid(row=0, column=2, padx=5)

        hinzufuegen_button = ctk.CTkButton(formular, text="+ Eintrag hinzufügen",
                                            command=self._training_eintrag_hinzufuegen)
        hinzufuegen_button.grid(row=0, column=3, padx=5)

        self.training_liste_frame = ctk.CTkScrollableFrame(frame, fg_color="#94a892")
        self.training_liste_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        self.training_liste_frame.grid_columnconfigure(0, weight=1)
        return frame

    def _training_eintrag_hinzufuegen(self):
        datum = self.training_datum_entry.get().strip() or date.today().isoformat()
        dauer_text = self.training_dauer_entry.get().strip()

        try:
            dauer = int(dauer_text) if dauer_text else 0
        except ValueError:
            messagebox.showwarning("Eingabe", "Die Dauer muss eine Zahl (Minuten) sein.")
            return

        eintrag = {
            "datum": datum,
            "dauer_minuten": dauer,
            "notiz": self.training_notiz_entry.get().strip(),
        }
        self.aktuelles_hobby.training_log.append(eintrag)
        self.on_speichern(self.aktuelles_hobby)

        self.training_datum_entry.delete(0, "end")
        self.training_dauer_entry.delete(0, "end")
        self.training_notiz_entry.delete(0, "end")
        self._alle_bereiche_aktualisieren()

    def _training_eintrag_entfernen(self, eintrag):
        if eintrag in self.aktuelles_hobby.training_log:
            self.aktuelles_hobby.training_log.remove(eintrag)
            self.on_speichern(self.aktuelles_hobby)
            self._alle_bereiche_aktualisieren()

    def _training_aktualisieren(self):
        for widget in self.training_liste_frame.winfo_children():
            widget.destroy()

        log_absteigend = sorted(self.aktuelles_hobby.training_log,
                                 key=lambda e: e.get("datum", ""), reverse=True)

        if not log_absteigend:
            ctk.CTkLabel(self.training_liste_frame, text="Noch keine Einträge vorhanden.").grid(
                row=0, column=0, sticky="w", padx=10, pady=10)
            return

        for zeile, eintrag in enumerate(log_absteigend):
            zeilen_frame = ctk.CTkFrame(self.training_liste_frame, fg_color=FARBE_SIDEBAR, corner_radius=8)
            zeilen_frame.grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)
            zeilen_frame.grid_columnconfigure(0, weight=1)

            text = f"{eintrag.get('datum', '?')} – {eintrag.get('dauer_minuten', 0)} min"
            if eintrag.get("notiz"):
                text += f" – {eintrag['notiz']}"

            ctk.CTkLabel(zeilen_frame, text=text, text_color="white", anchor="w").grid(
                row=0, column=0, sticky="w", padx=10, pady=8)
            ctk.CTkButton(
                zeilen_frame, text="Entfernen", width=90, fg_color="red",
                command=lambda e=eintrag: self._training_eintrag_entfernen(e)
            ).grid(row=0, column=1, padx=10, pady=8)

    # ------------------------------------------------------------------
    # Notizen
    # ------------------------------------------------------------------
    def _notizen_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        label = ctk.CTkLabel(frame, text="Deine Notizen zu diesem Hobby", anchor="w",
                              font=ctk.CTkFont("Candara", size=16, weight="bold"))
        label.grid(row=0, column=0, sticky="w", padx=20, pady=(15, 5))

        self.notizen_textbox = ctk.CTkTextbox(frame)
        self.notizen_textbox.grid(row=1, column=0, sticky="nsew", padx=20, pady=5)

        speichern_button = ctk.CTkButton(frame, text="Speichern", fg_color="green",
                                          command=self._notizen_speichern)
        speichern_button.grid(row=2, column=0, sticky="e", padx=20, pady=10)
        return frame

    def _notizen_aktualisieren(self):
        self.notizen_textbox.delete("1.0", "end")
        self.notizen_textbox.insert("1.0", self.aktuelles_hobby.notizen or "")

    def _notizen_speichern(self):
        self.aktuelles_hobby.notizen = self.notizen_textbox.get("1.0", "end").strip()
        self.on_speichern(self.aktuelles_hobby)
        messagebox.showinfo("Gespeichert", "Deine Notizen wurden gespeichert.")

    # ------------------------------------------------------------------
    # Anhänge (gemeinsame Basis für Dateien & Bilder)
    # ------------------------------------------------------------------
    def _anhang_ordner(self, unterordner: str) -> Path:
        ordner = self.hobby_ordner / "_anhaenge" / self.aktuelles_hobby.id / unterordner
        ordner.mkdir(parents=True, exist_ok=True)
        return ordner

    def _datei_oeffnen(self, pfad: Path):
        try:
            if platform.system() == "Windows":
                os.startfile(pfad)
            elif platform.system() == "Darwin":
                subprocess.run(["open", str(pfad)])
            else:
                subprocess.run(["xdg-open", str(pfad)])
        except Exception as e:
            messagebox.showerror("Fehler beim Öffnen", str(e))

    # ------------------------------------------------------------------
    # Dateien
    # ------------------------------------------------------------------
    def _dateien_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        kopf = ctk.CTkFrame(frame, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))
        ctk.CTkButton(kopf, text="+ Datei hinzufügen", command=self._datei_hinzufuegen).pack(side="left")

        self.dateien_liste_frame = ctk.CTkScrollableFrame(frame, fg_color="#94a892")
        self.dateien_liste_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        self.dateien_liste_frame.grid_columnconfigure(0, weight=1)
        return frame

    def _datei_hinzufuegen(self):
        quelle = filedialog.askopenfilename(title="Datei auswählen")
        if not quelle:
            return
        ziel_ordner = self._anhang_ordner("dateien")
        ziel_pfad = ziel_ordner / Path(quelle).name
        try:
            shutil.copy(quelle, ziel_pfad)
        except Exception as e:
            messagebox.showerror("Fehler beim Hinzufügen", str(e))
            return
        self._dateien_aktualisieren()

    def _datei_entfernen(self, pfad: Path):
        if not messagebox.askyesno("Entfernen", f"Diese Datei wirklich entfernen?\n{pfad.name}"):
            return
        try:
            pfad.unlink()
        except Exception as e:
            messagebox.showerror("Fehler beim Entfernen", str(e))
        self._dateien_aktualisieren()

    def _dateien_aktualisieren(self):
        for widget in self.dateien_liste_frame.winfo_children():
            widget.destroy()

        ordner = self._anhang_ordner("dateien")
        dateien = sorted(ordner.iterdir())

        if not dateien:
            ctk.CTkLabel(self.dateien_liste_frame, text="Noch keine Dateien vorhanden.").grid(
                row=0, column=0, sticky="w", padx=10, pady=10)
            return

        for zeile, pfad in enumerate(dateien):
            zeilen_frame = ctk.CTkFrame(self.dateien_liste_frame, fg_color=FARBE_SIDEBAR, corner_radius=8)
            zeilen_frame.grid(row=zeile, column=0, sticky="ew", padx=5, pady=4)
            zeilen_frame.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(zeilen_frame, text=pfad.name, text_color="white", anchor="w").grid(
                row=0, column=0, sticky="w", padx=10, pady=8)
            ctk.CTkButton(zeilen_frame, text="Öffnen", width=80,
                          command=lambda p=pfad: self._datei_oeffnen(p)).grid(row=0, column=1, padx=5, pady=8)
            ctk.CTkButton(zeilen_frame, text="Entfernen", width=90, fg_color="red",
                          command=lambda p=pfad: self._datei_entfernen(p)).grid(row=0, column=2, padx=10, pady=8)

    # ------------------------------------------------------------------
    # Bilder
    # ------------------------------------------------------------------
    def _bilder_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        kopf = ctk.CTkFrame(frame, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))
        ctk.CTkButton(kopf, text="+ Bild hinzufügen", command=self._bild_hinzufuegen).pack(side="left")

        self.bilder_liste_frame = ctk.CTkScrollableFrame(frame, fg_color="#94a892")
        self.bilder_liste_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        for spalte in range(3):
            self.bilder_liste_frame.grid_columnconfigure(spalte, weight=1)
        return frame

    def _bild_hinzufuegen(self):
        quelle = filedialog.askopenfilename(
            title="Bild auswählen",
            filetypes=[("Bilder", " ".join(f"*{e}" for e in self.BILD_ENDUNGEN))]
        )
        if not quelle:
            return
        ziel_ordner = self._anhang_ordner("bilder")
        ziel_pfad = ziel_ordner / Path(quelle).name
        try:
            shutil.copy(quelle, ziel_pfad)
        except Exception as e:
            messagebox.showerror("Fehler beim Hinzufügen", str(e))
            return
        self._bilder_aktualisieren()

    def _bild_entfernen(self, pfad: Path):
        if not messagebox.askyesno("Entfernen", f"Dieses Bild wirklich entfernen?\n{pfad.name}"):
            return
        try:
            pfad.unlink()
        except Exception as e:
            messagebox.showerror("Fehler beim Entfernen", str(e))
        self._bilder_aktualisieren()

    def _bilder_aktualisieren(self):
        for widget in self.bilder_liste_frame.winfo_children():
            widget.destroy()
        self._bild_referenzen.clear()

        ordner = self._anhang_ordner("bilder")
        bilder = sorted(p for p in ordner.iterdir() if p.suffix.lower() in self.BILD_ENDUNGEN)

        if not bilder:
            ctk.CTkLabel(self.bilder_liste_frame, text="Noch keine Bilder vorhanden.").grid(
                row=0, column=0, sticky="w", padx=10, pady=10)
            return

        spalten = 3
        for index, pfad in enumerate(bilder):
            zeile, spalte = index // spalten, index % spalten
            kachel = ctk.CTkFrame(self.bilder_liste_frame, fg_color=FARBE_SIDEBAR, corner_radius=8)
            kachel.grid(row=zeile, column=spalte, padx=8, pady=8, sticky="nsew")

            try:
                bild = ctk.CTkImage(light_image=Image.open(pfad), size=(140, 140))
                self._bild_referenzen.append(bild)
                ctk.CTkLabel(kachel, text="", image=bild).pack(padx=8, pady=8)
            except Exception:
                ctk.CTkLabel(kachel, text="(Vorschau nicht möglich)").pack(padx=8, pady=8)

            ctk.CTkLabel(kachel, text=pfad.name, text_color="white").pack(padx=8)
            ctk.CTkButton(kachel, text="Entfernen", fg_color="red", width=90,
                          command=lambda p=pfad: self._bild_entfernen(p)).pack(pady=8)

    # ------------------------------------------------------------------
    # Einstellungen
    # ------------------------------------------------------------------
    def _einstellungen_erstellen(self):
        frame = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(frame, text="Hobbyname", anchor="w").grid(row=0, column=0, sticky="w", padx=20, pady=(15, 0))
        self.einst_name_entry = ctk.CTkEntry(frame)
        self.einst_name_entry.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(frame, text="Definition", anchor="w").grid(row=2, column=0, sticky="w", padx=20)
        self.einst_definition_entry = ctk.CTkEntry(frame)
        self.einst_definition_entry.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(frame, text="Warum begonnen", anchor="w").grid(row=4, column=0, sticky="w", padx=20)
        self.einst_warum_entry = ctk.CTkEntry(frame)
        self.einst_warum_entry.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkButton(frame, text="Änderungen speichern", fg_color="green",
                      command=self._einstellungen_speichern).grid(row=6, column=0, sticky="w", padx=20, pady=(10, 30))

        gefahrenzone = ctk.CTkFrame(frame, fg_color=FARBE_SIDEBAR, corner_radius=10)
        gefahrenzone.grid(row=7, column=0, sticky="ew", padx=20, pady=10)
        ctk.CTkLabel(gefahrenzone, text="Gefahrenzone", text_color="white",
                     font=ctk.CTkFont("Candara", size=14, weight="bold")).pack(anchor="w", padx=15, pady=(10, 5))
        ctk.CTkButton(gefahrenzone, text="Hobby löschen", fg_color="red",
                      command=self._hobby_loeschen_bestaetigen).pack(anchor="w", padx=15, pady=(0, 15))
        return frame

    def _einstellungen_aktualisieren(self):
        hobby = self.aktuelles_hobby
        self.einst_name_entry.delete(0, "end")
        self.einst_name_entry.insert(0, hobby.hobbyname)
        self.einst_definition_entry.delete(0, "end")
        self.einst_definition_entry.insert(0, hobby.definition)
        self.einst_warum_entry.delete(0, "end")
        self.einst_warum_entry.insert(0, hobby.warum_begonnen)

    def _einstellungen_speichern(self):
        neuer_name = self.einst_name_entry.get().strip()
        if not neuer_name:
            messagebox.showwarning("Eingabe", "Der Hobbyname darf nicht leer sein.")
            return

        self.aktuelles_hobby.hobbyname = neuer_name
        self.aktuelles_hobby.definition = self.einst_definition_entry.get().strip()
        self.aktuelles_hobby.warum_begonnen = self.einst_warum_entry.get().strip()

        self.on_speichern(self.aktuelles_hobby)
        self._header_aktualisieren()
        messagebox.showinfo("Gespeichert", "Deine Änderungen wurden gespeichert.")

    def _hobby_loeschen_bestaetigen(self):
        if not messagebox.askyesno(
            "Hobby löschen",
            f"'{self.aktuelles_hobby.hobbyname}' wirklich endgültig löschen?"
        ):
            return
        self.on_loeschen(self.aktuelles_hobby)