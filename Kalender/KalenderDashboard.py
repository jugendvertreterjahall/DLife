"""KalenderDashboard - das Kalender-Hauptfenster: Monats-, Wochen-, Tages-
und Agenda-Ansicht, Event-Editor mit Wiederholung, Suche, Filter,
Schnellaktionen und eine Jarvis-Anbindung (lokale Modelle)."""

from datetime import date, datetime, timedelta
from tkinter import messagebox

import customtkinter as ctk

from Kalender.kalender_utils import (
    monatsraster, naechster_monat, vorheriger_monat, wochenstart,
    ist_gueltiges_datum, ist_gueltige_uhrzeit, KATEGORIE_FARBEN, STANDARD_FARBE,
    WOCHENTAGE_KURZ, naechstes_datum_fuer_wochentag,
)

FARBE_HINTERGRUND = "#56c15f"
FARBE_SIDEBAR = "#326237"
FARBE_HEUTE = "#1f4d24"
FARBE_TAG_NORMAL = "#3f7a46"
FARBE_TAG_ANDERER_MONAT = "#2b5330"


def _farbe_abstufen(hex_farbe, faktor=0.74):
    wert = str(hex_farbe).strip().lstrip("#")
    if len(wert) != 6:
        return hex_farbe
    try:
        rgb = tuple(int(wert[index:index + 2], 16) for index in (0, 2, 4))
        dunkel = tuple(round(kanal * faktor) for kanal in rgb)
        return "#{:02x}{:02x}{:02x}".format(*dunkel)
    except ValueError:
        return hex_farbe

WOCHENTAGE_LANG = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONATSNAMEN = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
               "August", "September", "Oktober", "November", "Dezember"]


class KalenderDashboard(ctk.CTkFrame):
    def __init__(self, master, manager, frage_ki_funktion,
                 on_todo_oeffnen=None, on_hobby_oeffnen=None,
                 on_lernplan_oeffnen=None, on_notiz_oeffnen=None,
                 on_notiz_auswaehlen=None, on_todo_erstellen=None,
                 on_hobby_session_hinzufuegen=None, on_lernblock_hinzufuegen=None,
                 **kwargs):
        super().__init__(master, **kwargs)

        self.manager = manager
        self.frage_ki = frage_ki_funktion
        self.on_todo_oeffnen = on_todo_oeffnen
        self.on_hobby_oeffnen = on_hobby_oeffnen
        self.on_lernplan_oeffnen = on_lernplan_oeffnen
        self.on_notiz_oeffnen = on_notiz_oeffnen
        self.on_notiz_auswaehlen = on_notiz_auswaehlen
        self.on_todo_erstellen = on_todo_erstellen
        self.on_hobby_session_hinzufuegen = on_hobby_session_hinzufuegen
        self.on_lernblock_hinzufuegen = on_lernblock_hinzufuegen

        self.heute = date.today()
        self.aktuelles_datum = self.heute
        self.aktive_ansicht = "monat"
        self.aktive_filter = set(KATEGORIE_FARBEN.keys())
        self.suchbegriff = ""
        self._jarvis_vorschlaege = []
        self._notiz_verknuepfung = {"pfad": None, "titel": ""}
        self._erinnerung_job = None
        self._theme_palette = {
            "background": FARBE_HINTERGRUND,
            "sidebar": FARBE_SIDEBAR,
            "today": FARBE_HEUTE,
            "normal_day": FARBE_TAG_NORMAL,
            "other_month": FARBE_TAG_ANDERER_MONAT,
        }

        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._kopf_erstellen()
        self._filter_und_aktionen_erstellen()
        self._inhaltsbereich_erstellen()

        self._ansicht_aktualisieren()
        self._erinnerungen_pruefen()

    def set_theme(self, background, sidebar, panel, panel_alt, accent, field, outline, hover, text):
        """Recolors calendar chrome while retaining category colors on events."""
        global FARBE_HINTERGRUND, FARBE_SIDEBAR, FARBE_HEUTE
        global FARBE_TAG_NORMAL, FARBE_TAG_ANDERER_MONAT

        FARBE_HINTERGRUND = background
        FARBE_SIDEBAR = sidebar
        FARBE_HEUTE = accent
        FARBE_TAG_NORMAL = panel
        FARBE_TAG_ANDERER_MONAT = panel_alt
        self._theme_palette = {
            "background": background,
            "sidebar": sidebar,
            "today": accent,
            "normal_day": panel,
            "other_month": panel_alt,
        }

        self.configure(fg_color=background)
        self.header_frame.configure(fg_color=sidebar)
        self.titel_label.configure(text_color=text)
        self.suche_entry.configure(fg_color=field, text_color=text, border_color=outline)

        for button in self.navigation_frame.winfo_children():
            button.configure(
                fg_color=panel, hover_color=hover, border_width=1,
                border_color=outline, text_color=text,
            )
        for schluessel, button in self.ansicht_buttons.items():
            aktiv = schluessel == self.aktive_ansicht
            button.configure(
                fg_color=accent if aktiv else panel,
                hover_color=hover,
                border_width=1,
                border_color=outline,
                text_color=text,
            )

        self.filter_bar.configure(fg_color=background)
        for kategorie, checkbox in self.filter_checkboxes.items():
            farbe = KATEGORIE_FARBEN[kategorie]
            checkbox.configure(
                fg_color=farbe,
                hover_color=_farbe_abstufen(farbe, 0.86),
                border_color=farbe,
                text_color=text,
            )
        for button in self.aktionen_frame.winfo_children():
            button.configure(
                fg_color=panel,
                hover_color=hover,
                border_width=1,
                border_color=outline,
                text_color=text,
            )

        self.inhalt_frame.configure(fg_color=background)
        self._ansicht_aktualisieren()

    # ------------------------------------------------------------------
    # Kopfbereich
    # ------------------------------------------------------------------
    def _kopf_erstellen(self):
        kopf = ctk.CTkFrame(self, fg_color=FARBE_SIDEBAR, corner_radius=0)
        self.header_frame = kopf
        kopf.grid(row=0, column=0, sticky="ew")
        kopf.grid_columnconfigure(2, weight=1)

        self.titel_label = ctk.CTkLabel(
            kopf, text="", text_color="white", font=ctk.CTkFont("Candara", size=24, weight="bold"))
        self.titel_label.grid(row=0, column=0, padx=(20, 20), pady=15, sticky="w")

        nav_frame = ctk.CTkFrame(kopf, fg_color="transparent")
        self.navigation_frame = nav_frame
        nav_frame.grid(row=0, column=1, padx=10)
        ctk.CTkButton(nav_frame, text="←", width=36, command=self._zurueck).pack(side="left", padx=2)
        ctk.CTkButton(nav_frame, text="Heute", width=70, command=self._heute).pack(side="left", padx=2)
        ctk.CTkButton(nav_frame, text="→", width=36, command=self._weiter).pack(side="left", padx=2)

        self.suche_entry = ctk.CTkEntry(kopf, placeholder_text="Kalender durchsuchen...", width=220)
        self.suche_entry.grid(row=0, column=2, padx=10, sticky="e")
        self.suche_entry.bind("<KeyRelease>", self._suche_aktualisieren)

        ansicht_frame = ctk.CTkFrame(kopf, fg_color="transparent")
        ansicht_frame.grid(row=0, column=3, padx=(10, 20))
        self.ansicht_buttons = {}
        for schluessel, beschriftung in (("monat", "Monat"), ("woche", "Woche"), ("tag", "Tag"), ("agenda", "Agenda")):
            b = ctk.CTkButton(ansicht_frame, text=beschriftung, width=70,
                               command=lambda s=schluessel: self._ansicht_wechseln(s))
            b.pack(side="left", padx=2)
            self.ansicht_buttons[schluessel] = b

    def _ansicht_wechseln(self, schluessel):
        self.aktive_ansicht = schluessel
        self._ansicht_aktualisieren()

    def _zurueck(self):
        if self.aktive_ansicht == "monat":
            jahr, monat = vorheriger_monat(self.aktuelles_datum.year, self.aktuelles_datum.month)
            self.aktuelles_datum = self.aktuelles_datum.replace(year=jahr, month=monat, day=1)
        elif self.aktive_ansicht == "woche":
            self.aktuelles_datum -= timedelta(days=7)
        else:
            self.aktuelles_datum -= timedelta(days=1)
        self._ansicht_aktualisieren()

    def _weiter(self):
        if self.aktive_ansicht == "monat":
            jahr, monat = naechster_monat(self.aktuelles_datum.year, self.aktuelles_datum.month)
            self.aktuelles_datum = self.aktuelles_datum.replace(year=jahr, month=monat, day=1)
        elif self.aktive_ansicht == "woche":
            self.aktuelles_datum += timedelta(days=7)
        else:
            self.aktuelles_datum += timedelta(days=1)
        self._ansicht_aktualisieren()

    def _heute(self):
        self.aktuelles_datum = date.today()
        self._ansicht_aktualisieren()

    def _suche_aktualisieren(self, event=None):
        self.suchbegriff = self.suche_entry.get().strip().lower()
        if self.suchbegriff:
            self.aktive_ansicht = "agenda"
        self._ansicht_aktualisieren()

    # ------------------------------------------------------------------
    # Filter + Schnellaktionen
    # ------------------------------------------------------------------
    def _filter_und_aktionen_erstellen(self):
        leiste = ctk.CTkFrame(self, fg_color=FARBE_HINTERGRUND, corner_radius=0)
        self.filter_bar = leiste
        leiste.grid(row=1, column=0, sticky="ew", padx=10, pady=(8, 0))

        filter_frame = ctk.CTkFrame(leiste, fg_color="transparent")
        filter_frame.pack(side="left")
        self.filter_vars = {}
        self.filter_checkboxes = {}
        for kategorie, farbe in KATEGORIE_FARBEN.items():
            var = ctk.BooleanVar(value=True)
            cb = ctk.CTkCheckBox(
                filter_frame, text=kategorie, variable=var, fg_color=farbe, hover_color=farbe,
                command=self._filter_aktualisieren, width=20
            )
            cb.pack(side="left", padx=4)
            self.filter_vars[kategorie] = var
            self.filter_checkboxes[kategorie] = cb

        aktionen_frame = ctk.CTkFrame(leiste, fg_color="transparent")
        self.aktionen_frame = aktionen_frame
        aktionen_frame.pack(side="right")
        ctk.CTkButton(aktionen_frame, text="+ Termin", width=85, command=self._popup_neuer_termin).pack(side="left", padx=2)
        if self.on_todo_erstellen:
            ctk.CTkButton(aktionen_frame, text="+ ToDo", width=75, command=self._popup_neues_todo).pack(side="left", padx=2)
        if self.on_lernblock_hinzufuegen:
            ctk.CTkButton(aktionen_frame, text="+ Lernblock", width=95, command=self._popup_neuer_lernblock).pack(side="left", padx=2)
        if self.on_hobby_session_hinzufuegen:
            ctk.CTkButton(aktionen_frame, text="+ Hobby-Session", width=125, command=self._popup_neue_hobby_session).pack(side="left", padx=2)
        ctk.CTkButton(aktionen_frame, text="Mit Jarvis planen", width=130, fg_color="#326237",
                      command=self._popup_jarvis_planen).pack(side="left", padx=2)

    def _filter_aktualisieren(self):
        self.aktive_filter = {k for k, v in self.filter_vars.items() if v.get()}
        self._ansicht_aktualisieren()

    def _referenzdatum_fuer_schnellaktion(self):
        return self.aktuelles_datum if self.aktive_ansicht in ("tag", "woche") else date.today()

    def _popup_neues_todo(self):
        popup = ctk.CTkToplevel(self)
        popup.title("Neues ToDo")
        popup.geometry("340x260")
        ctk.CTkLabel(popup, text="Titel").pack(pady=(15, 0))
        titel_entry = ctk.CTkEntry(popup, width=280)
        titel_entry.pack(pady=5)
        ctk.CTkLabel(popup, text="Datum (JJJJ-MM-TT)").pack(pady=(10, 0))
        datum_entry = ctk.CTkEntry(popup, width=280)
        datum_entry.insert(0, self._referenzdatum_fuer_schnellaktion().isoformat())
        datum_entry.pack(pady=5)
        ctk.CTkLabel(popup, text="Uhrzeit (HH:MM, optional)").pack(pady=(10, 0))
        uhrzeit_entry = ctk.CTkEntry(popup, width=280)
        uhrzeit_entry.pack(pady=5)

        def anlegen():
            titel = titel_entry.get().strip()
            if not titel:
                messagebox.showwarning("Eingabe", "Bitte einen Titel eingeben.")
                return
            datum_text = datum_entry.get().strip()
            if not ist_gueltiges_datum(datum_text):
                messagebox.showwarning("Eingabe", "Bitte ein gültiges Datum angeben.")
                return
            uhrzeit_text = uhrzeit_entry.get().strip()
            if not ist_gueltige_uhrzeit(uhrzeit_text):
                messagebox.showwarning("Eingabe", "Bitte eine gültige Uhrzeit angeben (oder leer lassen).")
                return
            self.on_todo_erstellen(titel, datum_text, uhrzeit_text)
            popup.destroy()
            self._ansicht_aktualisieren()

        ctk.CTkButton(popup, text="Anlegen", fg_color="green", command=anlegen).pack(pady=15)

    def _popup_neuer_lernblock(self):
        plaene = self.on_lernblock_hinzufuegen("__liste__")
        if not plaene:
            messagebox.showinfo("Info", "Du hast noch keinen Lernplan angelegt. Lege zuerst einen im Lernplaner an.")
            return

        popup = ctk.CTkToplevel(self)
        popup.title("Neuer Lernblock")
        popup.geometry("340x300")
        ctk.CTkLabel(popup, text="Lernplan").pack(pady=(15, 0))
        plan_box = ctk.CTkComboBox(popup, values=[name for _, name in plaene], width=280)
        plan_box.pack(pady=5)
        plan_box.set(plaene[0][1])
        ctk.CTkLabel(popup, text="Lernschritt").pack(pady=(10, 0))
        schritt_entry = ctk.CTkEntry(popup, width=280)
        schritt_entry.pack(pady=5)
        ctk.CTkLabel(popup, text="Fällig am (JJJJ-MM-TT)").pack(pady=(10, 0))
        datum_entry = ctk.CTkEntry(popup, width=280)
        datum_entry.insert(0, self._referenzdatum_fuer_schnellaktion().isoformat())
        datum_entry.pack(pady=5)

        def anlegen():
            text = schritt_entry.get().strip()
            if not text:
                messagebox.showwarning("Eingabe", "Bitte einen Lernschritt eingeben.")
                return
            datum_text = datum_entry.get().strip()
            if not ist_gueltiges_datum(datum_text):
                messagebox.showwarning("Eingabe", "Bitte ein gültiges Datum angeben.")
                return
            gewaehlter_name = plan_box.get()
            plan_id = next((pid for pid, name in plaene if name == gewaehlter_name), None)
            if plan_id is None:
                return
            self.on_lernblock_hinzufuegen(plan_id, text, datum_text)
            popup.destroy()
            self._ansicht_aktualisieren()

        ctk.CTkButton(popup, text="Anlegen", fg_color="green", command=anlegen).pack(pady=15)

    def _popup_neue_hobby_session(self):
        hobbys = self.on_hobby_session_hinzufuegen("__liste__")
        if not hobbys:
            messagebox.showinfo("Info", "Du hast noch kein Hobby angelegt. Lege zuerst eins im HobbyTracker an.")
            return

        popup = ctk.CTkToplevel(self)
        popup.title("Neue Hobby-Session")
        popup.geometry("340x300")
        ctk.CTkLabel(popup, text="Hobby").pack(pady=(15, 0))
        hobby_box = ctk.CTkComboBox(popup, values=[name for _, name in hobbys], width=280)
        hobby_box.pack(pady=5)
        hobby_box.set(hobbys[0][1])
        ctk.CTkLabel(popup, text="Datum (JJJJ-MM-TT)").pack(pady=(10, 0))
        datum_entry = ctk.CTkEntry(popup, width=280)
        datum_entry.insert(0, self._referenzdatum_fuer_schnellaktion().isoformat())
        datum_entry.pack(pady=5)
        ctk.CTkLabel(popup, text="Dauer (Minuten)").pack(pady=(10, 0))
        dauer_entry = ctk.CTkEntry(popup, width=280)
        dauer_entry.pack(pady=5)

        def anlegen():
            datum_text = datum_entry.get().strip()
            if not ist_gueltiges_datum(datum_text):
                messagebox.showwarning("Eingabe", "Bitte ein gültiges Datum angeben.")
                return
            try:
                dauer = int(dauer_entry.get().strip() or 0)
            except ValueError:
                messagebox.showwarning("Eingabe", "Dauer muss eine Zahl (Minuten) sein.")
                return
            gewaehlter_name = hobby_box.get()
            hobby_id = next((hid for hid, name in hobbys if name == gewaehlter_name), None)
            if hobby_id is None:
                return
            self.on_hobby_session_hinzufuegen(hobby_id, datum_text, dauer)
            popup.destroy()
            self._ansicht_aktualisieren()

        ctk.CTkButton(popup, text="Anlegen", fg_color="green", command=anlegen).pack(pady=15)

    # ------------------------------------------------------------------
    # Inhaltsbereich (Views)
    # ------------------------------------------------------------------
    def _inhaltsbereich_erstellen(self):
        self.inhalt_frame = ctk.CTkFrame(self, fg_color=FARBE_HINTERGRUND, corner_radius=0)
        self.inhalt_frame.grid(row=2, column=0, sticky="nsew", padx=10, pady=10)
        self.inhalt_frame.grid_rowconfigure(0, weight=1)
        self.inhalt_frame.grid_columnconfigure(0, weight=1)

    def _inhalt_leeren(self):
        for widget in self.inhalt_frame.winfo_children():
            widget.destroy()

    def _termin_passt_filter(self, eintrag):
        if eintrag.get("kategorie", "Sonstiges") not in self.aktive_filter:
            return False
        if self.suchbegriff and self.suchbegriff not in eintrag.get("titel", "").lower():
            return False
        return True

    def _ansicht_aktualisieren(self):
        self._inhalt_leeren()
        for schluessel, button in self.ansicht_buttons.items():
            button.configure(fg_color=FARBE_HEUTE if schluessel == self.aktive_ansicht else FARBE_SIDEBAR)   # Akzent statt festem Grün (E37 F1)

        if self.aktive_ansicht == "monat":
            self.titel_label.configure(text=f"{MONATSNAMEN[self.aktuelles_datum.month - 1]} {self.aktuelles_datum.year}")
            self._monatsansicht_zeichnen()
        elif self.aktive_ansicht == "woche":
            start = wochenstart(self.aktuelles_datum)
            ende = start + timedelta(days=6)
            self.titel_label.configure(text=f"{start.strftime('%d.%m.')} \u2013 {ende.strftime('%d.%m.%Y')}")
            self._wochenansicht_zeichnen()
        elif self.aktive_ansicht == "tag":
            self.titel_label.configure(text=f"{WOCHENTAGE_LANG[self.aktuelles_datum.weekday()]}, {self.aktuelles_datum.strftime('%d.%m.%Y')}")
            self._tagesansicht_zeichnen()
        else:
            self.titel_label.configure(text="Agenda" + (f" \u2013 Suche: '{self.suchbegriff}'" if self.suchbegriff else ""))
            self._agendaansicht_zeichnen()

    # ------------------------------------------------------------------
    # Monatsansicht
    # ------------------------------------------------------------------
    def _monatsansicht_zeichnen(self):
        wochen = monatsraster(self.aktuelles_datum.year, self.aktuelles_datum.month)
        von, bis = wochen[0][0], wochen[-1][-1]
        termine = self.manager.termine_im_zeitraum(von, bis)

        raster = ctk.CTkFrame(self.inhalt_frame, fg_color="transparent")
        raster.grid(row=0, column=0, sticky="nsew")
        for spalte in range(7):
            raster.grid_columnconfigure(spalte, weight=1, uniform="tag_spalte")
        for zeile in range(len(wochen) + 1):
            raster.grid_rowconfigure(zeile, weight=0 if zeile == 0 else 1)

        for spalte, name in enumerate(WOCHENTAGE_KURZ):
            ctk.CTkLabel(raster, text=name, text_color="white", font=ctk.CTkFont("Candara", size=12, weight="bold")
                         ).grid(row=0, column=spalte, pady=(0, 4))

        for zeile, woche in enumerate(wochen, start=1):
            for spalte, tag in enumerate(woche):
                self._tageskachel_erstellen(raster, tag, zeile, spalte, termine.get(tag, []))

    def _tageskachel_erstellen(self, eltern, tag, zeile, spalte, termine_am_tag):
        gehoert_zu_monat = tag.month == self.aktuelles_datum.month
        ist_heute = tag == self.heute
        farbe = FARBE_HEUTE if ist_heute else (FARBE_TAG_NORMAL if gehoert_zu_monat else FARBE_TAG_ANDERER_MONAT)

        kachel = ctk.CTkFrame(eltern, fg_color=farbe, corner_radius=8)
        kachel.grid(row=zeile, column=spalte, sticky="nsew", padx=3, pady=3)
        kachel.bind("<Button-1>", lambda e, t=tag: self._tag_anklicken(t))

        textfarbe = "white" if gehoert_zu_monat else "#94a892"
        tag_label = ctk.CTkLabel(kachel, text=str(tag.day), text_color=textfarbe,
                                  font=ctk.CTkFont("Candara", size=13, weight="bold" if ist_heute else "normal"))
        tag_label.pack(anchor="w", padx=6, pady=(4, 2))
        tag_label.bind("<Button-1>", lambda e, t=tag: self._tag_anklicken(t))

        sichtbare = [t for t in termine_am_tag if self._termin_passt_filter(t)]
        for eintrag in sichtbare[:3]:
            punkt = ctk.CTkLabel(
                kachel, text=self._kurztitel(eintrag), text_color="white", anchor="w",
                fg_color=_farbe_abstufen(eintrag["farbe"]),
                border_width=2, border_color=eintrag["farbe"],
                corner_radius=4, font=ctk.CTkFont(size=10)
            )
            punkt.pack(fill="x", padx=4, pady=1)
            punkt.bind("<Button-1>", lambda e, t=tag: self._tag_anklicken(t))
        if len(sichtbare) > 3:
            ctk.CTkLabel(kachel, text=f"+{len(sichtbare) - 3} mehr", text_color="white",
                         font=ctk.CTkFont(size=10)).pack(anchor="w", padx=4)

    @staticmethod
    def _kurztitel(eintrag, laenge=18):
        text = eintrag.get("titel", "")
        return text if len(text) <= laenge else text[:laenge - 1] + "\u2026"

    def _tag_anklicken(self, tag):
        self.aktuelles_datum = tag
        self.aktive_ansicht = "tag"
        self._ansicht_aktualisieren()

    # ------------------------------------------------------------------
    # Wochenansicht (7 Spalten, je Spalte eine Mini-Agenda des Tages)
    # ------------------------------------------------------------------
    def _wochenansicht_zeichnen(self):
        start = wochenstart(self.aktuelles_datum)
        tage = [start + timedelta(days=i) for i in range(7)]
        termine = self.manager.termine_im_zeitraum(tage[0], tage[-1])

        raster = ctk.CTkScrollableFrame(self.inhalt_frame, fg_color="transparent")
        raster.grid(row=0, column=0, sticky="nsew")
        for spalte in range(7):
            raster.grid_columnconfigure(spalte, weight=1, uniform="wochen_spalte")

        for spalte, tag in enumerate(tage):
            ist_heute = tag == self.heute
            spalten_frame = ctk.CTkFrame(raster, fg_color=FARBE_HEUTE if ist_heute else FARBE_TAG_NORMAL, corner_radius=8)
            spalten_frame.grid(row=0, column=spalte, sticky="new", padx=4, pady=4)

            ctk.CTkLabel(
                spalten_frame, text=f"{WOCHENTAGE_KURZ[spalte]} {tag.day}.{tag.month}.",
                text_color="white", font=ctk.CTkFont("Candara", size=12, weight="bold")
            ).pack(anchor="w", padx=8, pady=(8, 4))

            sichtbare = [e for e in termine.get(tag, []) if self._termin_passt_filter(e)]
            if not sichtbare:
                ctk.CTkLabel(spalten_frame, text="\u2013", text_color="#d5e8d4", font=ctk.CTkFont(size=11)).pack(
                    anchor="w", padx=8, pady=(0, 8))
            for eintrag in sichtbare:
                zeile = ctk.CTkLabel(
                    spalten_frame, text=self._langtitel(eintrag), text_color="white", anchor="w",
                    justify="left", fg_color=_farbe_abstufen(eintrag["farbe"]),
                    border_width=2, border_color=eintrag["farbe"],
                    corner_radius=4, font=ctk.CTkFont(size=11),
                    wraplength=140
                )
                zeile.pack(fill="x", padx=6, pady=2)
                zeile.bind("<Button-1>", lambda e, en=eintrag: self._termin_anklicken(en))

            ctk.CTkButton(spalten_frame, text="+", width=24, height=20, fg_color=FARBE_HEUTE,
                          command=lambda t=tag: self._popup_neuer_termin(datum=t)).pack(pady=(2, 8))

    @staticmethod
    def _langtitel(eintrag):
        zeit = f"{eintrag['uhrzeit']} " if eintrag.get("uhrzeit") else ""
        return f"{zeit}{eintrag.get('titel', '')}"

    # ------------------------------------------------------------------
    # Tagesansicht (inkl. Tages-Dashboard, wenn es "heute" ist)
    # ------------------------------------------------------------------
    def _tagesansicht_zeichnen(self):
        aussen = ctk.CTkScrollableFrame(self.inhalt_frame, fg_color="transparent")
        aussen.grid(row=0, column=0, sticky="nsew")
        aussen.grid_columnconfigure(0, weight=1)

        if self.aktuelles_datum == self.heute:
            self._tages_dashboard_zeichnen(aussen)

        termine = self.manager.termine_im_zeitraum(self.aktuelles_datum, self.aktuelles_datum)
        sichtbare = [e for e in termine.get(self.aktuelles_datum, []) if self._termin_passt_filter(e)]

        kopf_zeile = ctk.CTkFrame(aussen, fg_color="transparent")
        kopf_zeile.grid(sticky="ew", pady=(10, 5))
        ctk.CTkButton(kopf_zeile, text="+ Termin für diesen Tag",
                      command=lambda: self._popup_neuer_termin(datum=self.aktuelles_datum)).pack(side="left")

        if not sichtbare:
            ctk.CTkLabel(aussen, text="Keine Termine an diesem Tag.").grid(sticky="w", pady=10)

        for eintrag in sichtbare:
            zeile = ctk.CTkFrame(
                aussen,
                fg_color=_farbe_abstufen(eintrag["farbe"]),
                border_width=1,
                border_color=eintrag["farbe"],
                corner_radius=8,
            )
            zeile.grid(sticky="ew", pady=4)
            zeile.grid_columnconfigure(1, weight=1)

            ctk.CTkFrame(zeile, fg_color=eintrag["farbe"], width=8, corner_radius=4).grid(
                row=0, column=0, sticky="ns", padx=(8, 8), pady=8)

            zeit_text = eintrag.get("uhrzeit") or "--:--"
            ctk.CTkLabel(zeile, text=f"{zeit_text}   {eintrag.get('titel', '')}", text_color="white", anchor="w",
                         font=ctk.CTkFont("Candara", size=14)).grid(row=0, column=1, sticky="w", pady=10)

            ctk.CTkButton(zeile, text="Öffnen", width=90,
                          command=lambda en=eintrag: self._termin_anklicken(en)).grid(row=0, column=2, padx=10)

    def _tages_dashboard_zeichnen(self, eltern):
        von = self.heute - timedelta(days=7)
        woche_termine = self.manager.termine_im_zeitraum(von, self.heute)
        heute_termine = self.manager.termine_im_zeitraum(self.heute, self.heute).get(self.heute, [])

        lern_anzahl = sum(1 for tage in woche_termine.values() for e in tage if e["quelle"] == "lernplan")
        hobby_anzahl = sum(1 for tage in woche_termine.values() for e in tage if e["quelle"] == "hobby")

        kachel = ctk.CTkFrame(eltern, fg_color=FARBE_SIDEBAR, corner_radius=12)
        kachel.grid(sticky="ew", pady=(0, 10))
        ctk.CTkLabel(
            kachel, text=f"HEUTE \u2013 {WOCHENTAGE_LANG[self.heute.weekday()]}, {self.heute.strftime('%d. %B')}",
            text_color="white", font=ctk.CTkFont("Candara", size=18, weight="bold")
        ).pack(anchor="w", padx=15, pady=(12, 5))

        mit_uhrzeit = [e for e in heute_termine if e.get("uhrzeit")]
        naechster = min(mit_uhrzeit, key=lambda e: e["uhrzeit"]) if mit_uhrzeit else None
        naechster_text = f"{naechster['titel']} \u2013 {naechster['uhrzeit']}" if naechster else "Kein weiterer Termin heute"

        zeilen_frame = ctk.CTkFrame(kachel, fg_color="transparent")
        zeilen_frame.pack(anchor="w", padx=15, pady=(0, 12))
        ctk.CTkLabel(zeilen_frame, text=f"\U0001F4C5  {len(heute_termine)} Termine heute", text_color="white").pack(anchor="w")
        ctk.CTkLabel(zeilen_frame, text=f"\U0001F9E0  {lern_anzahl} Lern-Termine diese Woche", text_color="white").pack(anchor="w")
        ctk.CTkLabel(zeilen_frame, text=f"\U0001F3C5  {hobby_anzahl} Hobby-Einheiten diese Woche", text_color="white").pack(anchor="w")
        ctk.CTkLabel(zeilen_frame, text=f"\u27A1\uFE0F  N\u00e4chstes: {naechster_text}", text_color="white").pack(anchor="w", pady=(5, 0))

    # ------------------------------------------------------------------
    # Agenda (chronologische Liste, Basis für die Suche)
    # ------------------------------------------------------------------
    def _agendaansicht_zeichnen(self):
        von = self.heute if not self.suchbegriff else date(2000, 1, 1)
        bis = self.heute + timedelta(days=60) if not self.suchbegriff else self.heute + timedelta(days=730)
        termine = self.manager.termine_im_zeitraum(von, bis)

        liste_frame = ctk.CTkScrollableFrame(self.inhalt_frame, fg_color="transparent")
        liste_frame.grid(row=0, column=0, sticky="nsew")
        liste_frame.grid_columnconfigure(0, weight=1)

        tage_sortiert = sorted(t for t in termine if termine[t])
        gefunden = False
        for tag in tage_sortiert:
            sichtbare = [e for e in termine[tag] if self._termin_passt_filter(e)]
            if not sichtbare:
                continue
            gefunden = True
            ctk.CTkLabel(
                liste_frame, text=f"{WOCHENTAGE_LANG[tag.weekday()]}, {tag.strftime('%d.%m.%Y')}",
                text_color="black", font=ctk.CTkFont("Candara", size=14, weight="bold")
            ).grid(sticky="w", pady=(10, 2))
            for eintrag in sichtbare:
                zeile = ctk.CTkFrame(
                    liste_frame,
                    fg_color=_farbe_abstufen(eintrag["farbe"]),
                    border_width=1,
                    border_color=eintrag["farbe"],
                    corner_radius=6,
                )
                zeile.grid(sticky="ew", pady=2)
                zeile.grid_columnconfigure(1, weight=1)
                ctk.CTkFrame(zeile, fg_color=eintrag["farbe"], width=6, corner_radius=3).grid(
                    row=0, column=0, sticky="ns", padx=(6, 8), pady=6)
                lbl = ctk.CTkLabel(zeile, text=self._langtitel(eintrag), text_color="white", anchor="w")
                lbl.grid(row=0, column=1, sticky="w", pady=8)
                lbl.bind("<Button-1>", lambda e, en=eintrag: self._termin_anklicken(en))

        if not gefunden:
            ctk.CTkLabel(liste_frame, text="Nichts gefunden." if self.suchbegriff else "Keine anstehenden Termine.").grid(pady=10)

    # ------------------------------------------------------------------
    # Termin anklicken -> je nach Quelle den richtigen Bereich öffnen
    # ------------------------------------------------------------------
    def _termin_anklicken(self, eintrag):
        quelle = eintrag["quelle"]
        if quelle == "kalender":
            self._popup_termin_bearbeiten(eintrag["roh"])
        elif quelle == "todo" and self.on_todo_oeffnen:
            self.on_todo_oeffnen(eintrag["roh"])
        elif quelle == "hobby" and self.on_hobby_oeffnen:
            self.on_hobby_oeffnen(eintrag["roh"])
        elif quelle == "lernplan" and self.on_lernplan_oeffnen:
            self.on_lernplan_oeffnen(eintrag["roh"]["plan"])

    # ------------------------------------------------------------------
    # Event-Editor (neu anlegen / bearbeiten)
    # ------------------------------------------------------------------
    def _popup_neuer_termin(self, datum=None):
        self._event_editor_oeffnen(event=None, vorausgefuelltes_datum=datum)

    def _popup_termin_bearbeiten(self, event):
        self._event_editor_oeffnen(event=event)

    def _event_editor_oeffnen(self, event=None, vorausgefuelltes_datum=None):
        bearbeiten = event is not None
        event = event or {}

        popup = ctk.CTkToplevel(self)
        popup.title("Termin bearbeiten" if bearbeiten else "Neuer Termin")
        popup.geometry("440x860" if bearbeiten else "440x820")
        popup.grid_columnconfigure(0, weight=1)

        def feld(label, zeile, breite=None):
            ctk.CTkLabel(popup, text=label, anchor="w").grid(row=zeile, column=0, sticky="w", padx=20, pady=(10, 0))
            entry = ctk.CTkEntry(popup, width=breite or 360)
            entry.grid(row=zeile + 1, column=0, sticky="ew", padx=20)
            return entry

        titel_entry = feld("Titel", 0)
        titel_entry.insert(0, event.get("titel", ""))

        beschreibung_entry = feld("Beschreibung", 2)
        beschreibung_entry.insert(0, event.get("beschreibung", ""))

        zeitzeile = ctk.CTkFrame(popup, fg_color="transparent")
        zeitzeile.grid(row=4, column=0, sticky="ew", padx=20, pady=(10, 0))
        ctk.CTkLabel(zeitzeile, text="Datum").grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(zeitzeile, text="Start").grid(row=0, column=1, sticky="w", padx=(10, 0))
        ctk.CTkLabel(zeitzeile, text="Ende").grid(row=0, column=2, sticky="w", padx=(10, 0))
        datum_entry = ctk.CTkEntry(zeitzeile, width=110, placeholder_text="JJJJ-MM-TT")
        datum_entry.grid(row=1, column=0)
        start_entry = ctk.CTkEntry(zeitzeile, width=70, placeholder_text="HH:MM")
        start_entry.grid(row=1, column=1, padx=(10, 0))
        ende_entry = ctk.CTkEntry(zeitzeile, width=70, placeholder_text="HH:MM")
        ende_entry.grid(row=1, column=2, padx=(10, 0))
        datum_entry.insert(0, event.get("datum") or (vorausgefuelltes_datum.isoformat() if vorausgefuelltes_datum else date.today().isoformat()))
        start_entry.insert(0, event.get("startzeit", ""))
        ende_entry.insert(0, event.get("endzeit", ""))

        ctk.CTkLabel(popup, text="Kategorie").grid(row=6, column=0, sticky="w", padx=20, pady=(10, 0))
        kategorie_box = ctk.CTkComboBox(popup, values=list(KATEGORIE_FARBEN.keys()), width=360)
        kategorie_box.grid(row=7, column=0, padx=20, sticky="ew")
        kategorie_box.set(event.get("kategorie", "Termine"))

        ctk.CTkLabel(popup, text="Priorität").grid(row=8, column=0, sticky="w", padx=20, pady=(10, 0))
        prioritaet_box = ctk.CTkComboBox(popup, values=["", "Niedrig", "Mittel", "Hoch"], width=360)
        prioritaet_box.grid(row=9, column=0, padx=20, sticky="ew")
        prioritaet_box.set(event.get("prioritaet", ""))

        ort_entry = feld("Ort", 10)
        ort_entry.insert(0, event.get("ort", ""))

        vorhandene_wiederholung = event.get("wiederholung") or {"typ": "keine"}
        ctk.CTkLabel(popup, text="Wiederholung").grid(row=12, column=0, sticky="w", padx=20, pady=(10, 0))
        wiederholung_box = ctk.CTkComboBox(
            popup, width=360,
            values=["keine", "taeglich", "woechentlich", "monatlich", "jaehrlich"])
        wiederholung_box.grid(row=13, column=0, padx=20, sticky="ew")
        wiederholung_box.set(vorhandene_wiederholung.get("typ", "keine"))

        wochentage_frame = ctk.CTkFrame(popup, fg_color="transparent")
        wochentage_frame.grid(row=14, column=0, sticky="w", padx=20, pady=(6, 0))
        ctk.CTkLabel(wochentage_frame, text="Wochentage (nur für 'woechentlich'):").pack(anchor="w")
        tage_zeile = ctk.CTkFrame(wochentage_frame, fg_color="transparent")
        tage_zeile.pack(anchor="w", pady=(4, 0))
        vorhandene_wochentage = set(vorhandene_wiederholung.get("wochentage", []))
        wochentag_vars = []
        for index, kurzname in enumerate(WOCHENTAGE_KURZ):
            var = ctk.BooleanVar(value=index in vorhandene_wochentage)
            cb = ctk.CTkCheckBox(tage_zeile, text=kurzname, variable=var, width=20)
            cb.pack(side="left", padx=3)
            wochentag_vars.append(var)

        enddatum_entry = feld("Enddatum der Wiederholung (JJJJ-MM-TT, leer = unbegrenzt)", 17)
        enddatum_entry.insert(0, vorhandene_wiederholung.get("enddatum", ""))

        ctk.CTkLabel(popup, text="Erinnerung (Minuten vorher, leer = keine)").grid(row=19, column=0, sticky="w", padx=20, pady=(10, 0))
        erinnerung_entry = ctk.CTkEntry(popup, width=360)
        erinnerung_entry.grid(row=20, column=0, padx=20, sticky="ew")
        if event.get("erinnerung_minuten_vorher"):
            erinnerung_entry.insert(0, str(event["erinnerung_minuten_vorher"]))

        ctk.CTkLabel(popup, text="Verknüpfte Notiz").grid(row=21, column=0, sticky="w", padx=20, pady=(10, 0))
        notiz_zeile = ctk.CTkFrame(popup, fg_color="transparent")
        notiz_zeile.grid(row=22, column=0, sticky="ew", padx=20)
        self._notiz_verknuepfung = {"pfad": event.get("notiz_pfad"), "titel": event.get("notiz_titel", "")}
        notiz_status_label = ctk.CTkLabel(
            notiz_zeile, text=self._notiz_verknuepfung["titel"] or "Keine Notiz verknüpft", anchor="w")
        notiz_status_label.pack(side="left", fill="x", expand=True)

        # Phase 0 (10.12.2026): Termine können als erledigt markiert werden (auch per Jarvis); hier wieder aufheben.
        erledigt_var = ctk.BooleanVar(value=bool(event.get("erledigt")))
        if bearbeiten:
            ctk.CTkCheckBox(popup, text="Erledigt", variable=erledigt_var).grid(
                row=23, column=0, sticky="w", padx=20, pady=(12, 0))

        def notiz_waehlen():
            if not self.on_notiz_auswaehlen:
                messagebox.showinfo("Info", "Notizen-Verknüpfung ist in dieser Version nicht angebunden.")
                return
            ausgewaehlt = self.on_notiz_auswaehlen()
            if ausgewaehlt:
                pfad, titel = ausgewaehlt
                self._notiz_verknuepfung = {"pfad": str(pfad), "titel": titel}
                notiz_status_label.configure(text=titel)

        def notiz_oeffnen_im_editor():
            pfad = self._notiz_verknuepfung.get("pfad")
            if pfad and self.on_notiz_oeffnen:
                self.on_notiz_oeffnen(pfad)
            elif not pfad:
                messagebox.showinfo("Info", "Keine Notiz verknüpft.")

        ctk.CTkButton(notiz_zeile, text="Wählen...", width=80, command=notiz_waehlen).pack(side="left", padx=(5, 0))
        ctk.CTkButton(notiz_zeile, text="Öffnen", width=70, command=notiz_oeffnen_im_editor).pack(side="left", padx=(5, 0))

        def speichern():
            titel = titel_entry.get().strip()
            if not titel:
                messagebox.showwarning("Eingabe", "Bitte gib einen Titel ein.")
                return
            datum_text = datum_entry.get().strip()
            if not ist_gueltiges_datum(datum_text):
                messagebox.showwarning("Eingabe", "Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")
                return
            start_text = start_entry.get().strip()
            ende_text = ende_entry.get().strip()
            if not (ist_gueltige_uhrzeit(start_text) and ist_gueltige_uhrzeit(ende_text)):
                messagebox.showwarning("Eingabe", "Uhrzeiten bitte als HH:MM angeben.")
                return
            if start_text and ende_text and ende_text < start_text:
                messagebox.showwarning("Eingabe", "Die Endzeit darf nicht vor der Startzeit liegen.")
                return

            erinnerung_text = erinnerung_entry.get().strip()
            try:
                erinnerung_minuten = int(erinnerung_text) if erinnerung_text else 0
            except ValueError:
                messagebox.showwarning("Eingabe", "Erinnerung muss eine Zahl (Minuten) sein.")
                return

            neues_event = dict(event)
            gewaehlte_wochentage = [i for i, var in enumerate(wochentag_vars) if var.get()]
            enddatum_text = enddatum_entry.get().strip()
            if enddatum_text and not ist_gueltiges_datum(enddatum_text):
                messagebox.showwarning("Eingabe", "Enddatum bitte als JJJJ-MM-TT angeben (oder leer lassen).")
                return
            neues_event.update({
                "titel": titel,
                "beschreibung": beschreibung_entry.get().strip(),
                "datum": datum_text,
                "startzeit": start_text,
                "endzeit": ende_text,
                "kategorie": kategorie_box.get(),
                "farbe": KATEGORIE_FARBEN.get(kategorie_box.get(), STANDARD_FARBE),
                "prioritaet": prioritaet_box.get(),
                "ort": ort_entry.get().strip(),
                "wiederholung": {
                    "typ": wiederholung_box.get(),
                    "wochentage": gewaehlte_wochentage,
                    "enddatum": enddatum_text,
                },
                "erinnerung_minuten_vorher": erinnerung_minuten,
                "erinnerung_gezeigt_am": event.get("erinnerung_gezeigt_am", []),
                "notiz_pfad": self._notiz_verknuepfung.get("pfad"),
                "notiz_titel": self._notiz_verknuepfung.get("titel", ""),
            })
            if bearbeiten and erledigt_var.get():
                neues_event["erledigt"] = True
                neues_event.setdefault("erledigt_am", datetime.now().strftime("%Y-%m-%d %H:%M"))
            else:
                neues_event.pop("erledigt", None)
                neues_event.pop("erledigt_am", None)
            self.manager.event_speichern(neues_event)
            popup.destroy()
            self._ansicht_aktualisieren()

        knopf_frame = ctk.CTkFrame(popup, fg_color="transparent")
        knopf_frame.grid(row=24, column=0, pady=20)
        ctk.CTkButton(knopf_frame, text="Speichern", fg_color="green", command=speichern).pack(side="left", padx=5)
        ctk.CTkButton(knopf_frame, text="Abbrechen", fg_color="grey", command=popup.destroy).pack(side="left", padx=5)
        if bearbeiten:
            def loeschen():
                if not messagebox.askyesno("Löschen", f"'{event.get('titel')}' wirklich löschen?"):
                    return
                self.manager.event_loeschen(event)
                popup.destroy()
                self._ansicht_aktualisieren()
            ctk.CTkButton(knopf_frame, text="Löschen", fg_color="red", command=loeschen).pack(side="left", padx=5)

    # ------------------------------------------------------------------
    # Jarvis: Terminvorschläge aus Freitext (mit Vorschau, nie automatisch)
    # ------------------------------------------------------------------
    def _popup_jarvis_planen(self):
        popup = ctk.CTkToplevel(self)
        popup.title("Mit Jarvis planen")
        popup.geometry("520x500")
        popup.grid_rowconfigure(3, weight=1)
        popup.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            popup, text="Beschreibe, was du planen willst (z. B. 'Drei Python-Lerneinheiten "
                        "diese Woche, je 45 Minuten abends'). Jarvis ist ein lokales Modell - "
                        "prüfe die Vorschläge, bevor du sie übernimmst.",
            wraplength=440, justify="left"
        ).grid(row=0, column=0, sticky="w", padx=15, pady=(15, 5))

        eingabe = ctk.CTkEntry(popup, width=440)
        eingabe.grid(row=1, column=0, padx=15, pady=5)

        kategorie_frame = ctk.CTkFrame(popup, fg_color="transparent")
        kategorie_frame.grid(row=2, column=0, sticky="w", padx=15, pady=5)
        ctk.CTkLabel(kategorie_frame, text="Kategorie für diese Termine").pack(side="left", padx=(0, 8))
        kategorie_box = ctk.CTkComboBox(kategorie_frame, values=list(KATEGORIE_FARBEN), width=180, state="readonly")
        kategorie_box.set("Termine")
        kategorie_box.pack(side="left")

        ergebnis_frame = ctk.CTkScrollableFrame(popup)
        ergebnis_frame.grid(row=3, column=0, sticky="nsew", padx=15, pady=10)
        ergebnis_frame.grid_columnconfigure(0, weight=1)

        def generieren():
            text = eingabe.get().strip()
            if not text:
                return
            heute_text = date.today().isoformat()
            festes_datum = naechstes_datum_fuer_wochentag(text)
            datums_hinweis = (
                f" Verwende für den angefragten Wochentag verbindlich {festes_datum.isoformat()}."
                if festes_datum else ""
            )
            prompt = (
                f"Heute ist {heute_text}. Erstelle konkrete Terminvorschläge für folgenden "
                f"Wunsch: '{text}'.{datums_hinweis} Antworte NUR mit einer Zeile pro Termin "
                "in genau diesem Format: JJJJ-MM-TT | HH:MM | Titel. Keine Einleitung, keine Erklärung."
            )
            antwort = self.frage_ki(prompt)
            vorschlaege = self._antwort_in_termine_zerlegen(
                antwort,
                standard_datum=festes_datum.isoformat() if festes_datum else "",
            )
            if festes_datum and len(vorschlaege) == 1:
                vorschlaege[0]["datum"] = festes_datum.isoformat()

            for widget in ergebnis_frame.winfo_children():
                widget.destroy()

            if not vorschlaege:
                ctk.CTkLabel(ergebnis_frame, text="Konnte keine Termine erkennen. Rohantwort:").grid(sticky="w")
                ctk.CTkLabel(ergebnis_frame, text=antwort, wraplength=420, justify="left").grid(sticky="w")
                self._jarvis_vorschlaege = []
                return

            self._jarvis_vorschlaege = vorschlaege
            for i, vorschlag in enumerate(vorschlaege):
                ctk.CTkLabel(
                    ergebnis_frame,
                    text=f"{vorschlag['datum']}  {vorschlag['uhrzeit'] or ''}  {vorschlag['titel']}"
                ).grid(row=i, column=0, sticky="w", pady=2)

            def alle_uebernehmen():
                gespeichert = 0
                try:
                    for vorschlag in self._jarvis_vorschlaege:
                        event = {
                        "titel": vorschlag["titel"], "datum": vorschlag["datum"],
                        "startzeit": vorschlag["uhrzeit"], "kategorie": kategorie_box.get(),
                        "farbe": KATEGORIE_FARBEN[kategorie_box.get()],
                        "wiederholung": {"typ": "keine"},
                        }
                        self.manager.event_speichern(event)
                        bestaetigt = next((
                            gespeichertes for _, gespeichertes in self.manager.alle_events_roh()
                            if gespeichertes.get("id") == event.get("id")
                        ), None)
                        if bestaetigt is None or bestaetigt.get("datum") != event["datum"] or bestaetigt.get("kategorie") != event["kategorie"]:
                            raise RuntimeError(f"Termin '{event['titel']}' konnte nicht verifiziert werden")
                        gespeichert += 1
                except Exception as exc:
                    messagebox.showerror("Speichern fehlgeschlagen", f"{gespeichert} von {len(self._jarvis_vorschlaege)} Terminen wurden verifiziert.\n{exc}")
                    return
                messagebox.showinfo("Übernommen", f"{gespeichert} Termine wurden angelegt.")
                popup.destroy()
                self._ansicht_aktualisieren()

            ctk.CTkButton(ergebnis_frame, text="Alle übernehmen", fg_color="green",
                          command=alle_uebernehmen).grid(pady=10)

        ctk.CTkButton(popup, text="Vorschläge generieren", command=generieren).grid(row=4, column=0, pady=(0, 15))

    @staticmethod
    def _antwort_in_termine_zerlegen(antwort: str, standard_datum: str = "") -> list:
        """Erwartet 'JJJJ-MM-TT | HH:MM | Titel' pro Zeile, ignoriert Zeilen,
        die nicht passen (lokale Modelle halten Formate nicht immer exakt ein)."""
        vorschlaege = []
        for zeile in antwort.splitlines():
            teile = [t.strip() for t in zeile.split("|")]
            if len(teile) != 3:
                continue
            datum_text, uhrzeit_text, titel = teile
            if not ist_gueltiges_datum(datum_text):
                if not standard_datum:
                    continue
                datum_text = standard_datum
            if uhrzeit_text and not ist_gueltige_uhrzeit(uhrzeit_text):
                uhrzeit_text = ""
            if titel:
                vorschlaege.append({"datum": datum_text, "uhrzeit": uhrzeit_text, "titel": titel})
        return vorschlaege

    # ------------------------------------------------------------------
    # Erinnerungen (nur für eigene Kalender-Events - ToDo hat sein eigenes System)
    # ------------------------------------------------------------------
    def _erinnerungen_pruefen(self):
        jetzt = datetime.now()
        heute_str = jetzt.date().isoformat()

        for _, event in self.manager.alle_events_roh():
            minuten_vorher = event.get("erinnerung_minuten_vorher") or 0
            if not minuten_vorher or event.get("erledigt"):      # erledigte Termine erinnern nicht mehr
                continue
            startzeit = event.get("startzeit", "")
            if not startzeit or not ist_gueltige_uhrzeit(startzeit):
                continue
            if heute_str in (event.get("erinnerung_gezeigt_am") or []):
                continue
            if event.get("datum") != heute_str and (event.get("wiederholung") or {}).get("typ", "keine") == "keine":
                continue

            try:
                termin_zeit = datetime.strptime(f"{heute_str} {startzeit}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue

            faellig_ab = termin_zeit - timedelta(minutes=minuten_vorher)
            if faellig_ab <= jetzt <= termin_zeit:
                messagebox.showinfo("\U0001F514 Erinnerung", f"In {minuten_vorher} Minuten:\n{event.get('titel')}")
                event.setdefault("erinnerung_gezeigt_am", []).append(heute_str)
                self.manager.event_speichern(event)

        self._erinnerung_job = self.after(60000, self._erinnerungen_pruefen)

    # ------------------------------------------------------------------
    # Öffentliche Schnittstelle für andere Bereiche
    # ------------------------------------------------------------------
    def aktualisieren(self):
        """Von außen aufrufbar, damit der Kalender bei erneutem Öffnen
        aktuelle Daten zeigt."""
        self._ansicht_aktualisieren()