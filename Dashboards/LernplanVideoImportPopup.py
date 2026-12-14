"""
Popup zum Importieren von YouTube-Lernvideos aus eingefügtem Text oder aus
einer Datei (TXT/MD/PDF/DOCX) - siehe Punkte 16 und 17 der Anforderung.

Zwei Seiten in einem Fenster (gleiches Muster wie z. B.
popup_auswahl_ordner_notiz in der Hauptdatei): erst Eingabe, dann Vorschau.
Der Ziel-Lernplan ist implizit der gerade geöffnete Plan (kein zusätzlicher
Dropdown nötig, da man den Import immer aus dessen Dashboard heraus startet).

Die Analyse (inkl. optionalem Netzwerk-Abruf echter Videotitel) läuft in
einem Hintergrund-Thread, damit die App währenddessen nicht einfriert.
"""
from __future__ import annotations

import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from Lernvideo_Modul import dokument_import, import_vorschau, video_store
from ui import theme as ui_theme

# Grundfarben vor dem ersten Farbschema. Danach bekommt jede Fläche/Schrift beim ERZEUGEN die Farbe ihrer Rolle
# (13.12.2026: vorher festes Grün, erst nach dem Öffnen nachgefärbt – Vorschauzeilen blieben grün).
FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"
_ERSATZ = {"sidebar": FARBE_SIDEBAR, "hintergrund": FARBE_HINTERGRUND, "text": "white", "text_hintergrund": "black"}


def _farbe(rolle: str) -> str:
    return ui_theme.rolle(rolle, _ERSATZ.get(rolle, FARBE_SIDEBAR))


class LernplanVideoImportPopup(ctk.CTkToplevel):
    def __init__(self, master, plan, nach_import_callback):
        super().__init__(master)
        self.plan = plan
        self.nach_import_callback = nach_import_callback
        self._vorschau: import_vorschau.ImportVorschau | None = None
        self._ausgewaehlte_datei: Path | None = None

        self.title(f"Lernmaterial importieren – {plan.lernplanname}")
        self.geometry("680x600")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.eingabe_seite = self._eingabe_seite_erstellen()
        self.vorschau_seite = self._vorschau_seite_erstellen()

        self.eingabe_seite.grid(row=0, column=0, sticky="nsew")
        self.vorschau_seite.grid(row=0, column=0, sticky="nsew")
        self.vorschau_seite.grid_forget()

        ui_theme.nachfaerben(self)       # gleich beim Aufbau (Ecken/Lesbarkeit) – nicht erst nach dem Öffnen
        self.grab_set()  # modal, wie die übrigen Popups in DLive (z. B. ToDo bearbeiten)

    # ------------------------------------------------------------------
    # Seite 1: Eingabe
    # ------------------------------------------------------------------
    def _eingabe_seite_erstellen(self):
        frame = ctk.CTkFrame(self, fg_color=_farbe("hintergrund"), corner_radius=0)
        frame.grid_rowconfigure(2, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame, text=f"Ziel-Lernplan: {self.plan.lernplanname}",
            text_color=_farbe("text_hintergrund"), font=ctk.CTkFont("Candara", size=16, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(20, 5))

        datei_frame = ctk.CTkFrame(frame, fg_color="transparent")
        datei_frame.grid(row=1, column=0, sticky="ew", padx=20, pady=5)
        ctk.CTkButton(
            datei_frame, text="Datei auswählen (.txt, .md, .pdf, .docx)",
            command=self._datei_auswaehlen
        ).pack(side="left")
        ctk.CTkButton(
            datei_frame, text="Datei entfernen", width=110,
            command=self._datei_entfernen
        ).pack(side="left", padx=8)
        self.datei_label = ctk.CTkLabel(datei_frame, text="Keine Datei ausgewählt", text_color=_farbe("text_hintergrund"))
        self.datei_label.pack(side="left", padx=10)

        self.text_eingabe = ctk.CTkTextbox(frame)
        self.text_eingabe.grid(row=2, column=0, sticky="nsew", padx=20, pady=10)
        self.text_eingabe.insert("1.0", "Oder Lernplan-Text hier einfügen ...")

        self.status_label = ctk.CTkLabel(frame, text="", text_color=_farbe("text_hintergrund"))
        self.status_label.grid(row=3, column=0, sticky="w", padx=20)

        knopf_frame = ctk.CTkFrame(frame, fg_color="transparent")
        knopf_frame.grid(row=4, column=0, sticky="e", padx=20, pady=15)
        ctk.CTkButton(knopf_frame, text="Abbrechen", command=self.destroy).pack(side="left", padx=5)
        self.analysieren_button = ctk.CTkButton(
            knopf_frame, text="Videos analysieren", command=self._analysieren_gestartet
        )
        self.analysieren_button.pack(side="left", padx=5)

        return frame

    def _datei_auswaehlen(self):
        pfad = filedialog.askopenfilename(
            title="Lernplan-Dokument auswählen",
            filetypes=[
                ("Unterstützte Dokumente", "*.txt *.md *.markdown *.pdf *.docx"),
                ("Alle Dateien", "*.*"),
            ],
        )
        if not pfad:
            return
        self._ausgewaehlte_datei = Path(pfad)
        self.datei_label.configure(text=self._ausgewaehlte_datei.name)

    def _datei_entfernen(self):
        self._ausgewaehlte_datei = None
        self.datei_label.configure(text="Keine Datei ausgewählt")

    def _analysieren_gestartet(self):
        self.analysieren_button.configure(state="disabled", text="Analysiere ...")
        self.status_label.configure(text="", text_color=_farbe("text_hintergrund"))
        threading.Thread(target=self._analysieren_hintergrund, daemon=True).start()

    def _analysieren_hintergrund(self):
        try:
            if self._ausgewaehlte_datei is not None:
                analyse = dokument_import.analysiere_datei(self._ausgewaehlte_datei)
            else:
                roh_text = self.text_eingabe.get("1.0", "end").strip()
                analyse = dokument_import.analysiere_text(roh_text)

            bestehende_daten = video_store.lade_videodaten(self.plan.id)
            bestehende_ids = {v.youtube_video_id for v in bestehende_daten.videos}
            vorschau = import_vorschau.erstelle_vorschau(analyse, bestehende_ids)
        except Exception as fehler:  # Punkt 21: verständliche Fehlermeldung statt Absturz
            self.after(0, lambda f=fehler: self._analyse_fehlgeschlagen(f))
            return

        self.after(0, lambda: self._analyse_fertig(vorschau))

    def _analyse_fehlgeschlagen(self, fehler: Exception):
        self.analysieren_button.configure(state="normal", text="Videos analysieren")
        self.status_label.configure(text=f"Fehler: {fehler}", text_color=ui_theme.signal_lesbar("#a83232", _farbe("hintergrund")))

    def _analyse_fertig(self, vorschau: import_vorschau.ImportVorschau):
        self.analysieren_button.configure(state="normal", text="Videos analysieren")
        if not vorschau.videos:
            hinweis = "Keine YouTube-Links gefunden."
            if self._ausgewaehlte_datei is None:
                hinweis += (
                    " Falls die Links in einem Word-Dokument als Hyperlink mit eigenem "
                    "Linktext stehen (z. B. „Video 1“ statt der URL): beim Einfügen als "
                    "reiner Text geht die eigentliche Adresse verloren – bitte stattdessen "
                    "„Datei auswählen“ und die .docx direkt hochladen."
                )
            self.status_label.configure(text=hinweis, text_color=ui_theme.signal_lesbar("#a83232", _farbe("hintergrund")))
            return
        self._vorschau = vorschau
        self._vorschau_seite_befuellen()
        self.eingabe_seite.grid_forget()
        self.vorschau_seite.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------------
    # Seite 2: Vorschau (Punkt 17: abwählen, Titel/Abschnitt ändern,
    # Reihenfolge ändern, entfernen)
    # ------------------------------------------------------------------
    def _vorschau_seite_erstellen(self):
        frame = ctk.CTkFrame(self, fg_color=_farbe("hintergrund"), corner_radius=0)
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        self.vorschau_kopf_label = ctk.CTkLabel(
            frame, text="", text_color=_farbe("text_hintergrund"), font=ctk.CTkFont("Candara", size=15, weight="bold")
        )
        self.vorschau_kopf_label.grid(row=0, column=0, sticky="w", padx=20, pady=(15, 5))

        self.vorschau_liste_frame = ctk.CTkScrollableFrame(frame, fg_color=_farbe("hintergrund"))
        self.vorschau_liste_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        self.vorschau_liste_frame.grid_columnconfigure(0, weight=1)

        knopf_frame = ctk.CTkFrame(frame, fg_color="transparent")
        knopf_frame.grid(row=2, column=0, sticky="e", padx=20, pady=15)
        ctk.CTkButton(
            knopf_frame, text="Zurück", command=self._zurueck_zur_eingabe
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            knopf_frame, text="Importieren", command=self._import_bestaetigt
        ).pack(side="left", padx=5)

        return frame

    def _zurueck_zur_eingabe(self):
        self.vorschau_seite.grid_forget()
        self.eingabe_seite.grid(row=0, column=0, sticky="nsew")

    def _vorschau_seite_befuellen(self):
        for widget in self.vorschau_liste_frame.winfo_children():
            widget.destroy()

        v = self._vorschau
        self.vorschau_kopf_label.configure(
            text=f"{v.anzahl_gefunden} Videos gefunden – {v.anzahl_neu} neu, {v.anzahl_duplikate} bereits vorhanden"
        )

        for index, eintrag in enumerate(v.videos):
            self._vorschau_zeile_erstellen(index, eintrag)
        ui_theme.nachfaerben(self.vorschau_liste_frame)    # Ecken/Lesbarkeit; Farben stimmen schon beim Erzeugen

    def _vorschau_zeile_erstellen(self, index, eintrag):
        zeilen_frame = ctk.CTkFrame(self.vorschau_liste_frame, fg_color=_farbe("sidebar"), corner_radius=8)
        zeilen_frame.grid(row=index, column=0, sticky="ew", padx=5, pady=4)
        zeilen_frame.grid_columnconfigure(2, weight=1)

        var = ctk.BooleanVar(value=eintrag.ausgewaehlt)

        def auswahl_geaendert(e=eintrag, v=var):
            e.ausgewaehlt = v.get()

        ctk.CTkCheckBox(zeilen_frame, text="", variable=var, width=20, command=auswahl_geaendert).grid(
            row=0, column=0, rowspan=2, padx=(10, 5), pady=8)

        pfeil_frame = ctk.CTkFrame(zeilen_frame, fg_color="transparent")
        pfeil_frame.grid(row=0, column=1, rowspan=2, padx=(0, 5))
        ctk.CTkButton(
            pfeil_frame, text="↑", width=26, height=22,
            command=lambda i=index: self._vorschau_verschieben(i, -1)
        ).pack()
        ctk.CTkButton(
            pfeil_frame, text="↓", width=26, height=22,
            command=lambda i=index: self._vorschau_verschieben(i, 1)
        ).pack(pady=(2, 0))

        titel_entry = ctk.CTkEntry(zeilen_frame)
        titel_entry.insert(0, eintrag.title)
        titel_entry.grid(row=0, column=2, sticky="ew", padx=5, pady=(8, 2))

        def titel_geaendert(_event=None, e=eintrag, entry=titel_entry):
            e.title = entry.get().strip() or e.title

        titel_entry.bind("<FocusOut>", titel_geaendert)

        abschnitt_box = ctk.CTkComboBox(zeilen_frame, values=self._vorschau.erkannte_abschnittsnamen or [eintrag.abschnitt_name])
        abschnitt_box.set(eintrag.abschnitt_name)
        abschnitt_box.grid(row=1, column=2, sticky="ew", padx=5, pady=(2, 8))

        def abschnitt_geaendert(_wert=None, e=eintrag, box=abschnitt_box):
            e.abschnitt_name = box.get().strip() or e.abschnitt_name

        abschnitt_box.configure(command=abschnitt_geaendert)
        abschnitt_box.bind("<FocusOut>", abschnitt_geaendert)

        if eintrag.ist_duplikat:
            ctk.CTkLabel(zeilen_frame, text="bereits vorhanden",
                         text_color=ui_theme.signal_lesbar("#f5d76e", _farbe("sidebar"))).grid(
                row=0, column=3, padx=5, pady=8)

        ctk.CTkButton(
            zeilen_frame, text="Entfernen", width=90, fg_color="red",
            command=lambda e=eintrag: self._vorschau_eintrag_entfernen(e)
        ).grid(row=0, column=4, rowspan=2, padx=10, pady=8)

    def _vorschau_verschieben(self, index, richtung):
        videos = self._vorschau.videos
        neuer_index = index + richtung
        if 0 <= neuer_index < len(videos):
            videos[index], videos[neuer_index] = videos[neuer_index], videos[index]
            self._vorschau_seite_befuellen()

    def _vorschau_eintrag_entfernen(self, eintrag):
        self._vorschau.videos.remove(eintrag)
        self._vorschau_seite_befuellen()

    def _import_bestaetigt(self):
        anzahl = sum(1 for v in self._vorschau.videos if v.ausgewaehlt)
        if anzahl == 0:
            messagebox.showinfo("Hinweis", "Es ist kein Video zum Importieren ausgewählt.")
            return

        daten = video_store.lade_videodaten(self.plan.id)
        import_vorschau.uebernehme_vorschau(daten, self._vorschau)
        messagebox.showinfo("Import abgeschlossen", f"{anzahl} Videos wurden importiert.")
        self.nach_import_callback()
        self.destroy()
