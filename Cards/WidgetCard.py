"""
WidgetCard – Basisklasse für alle Dashboard-Cards in DLive.

Kennt NICHTS über Hobbys, Gym-Pläne, Lernpläne o.Ä. Diese Klasse ist
ausschließlich für Layout, Styling, Hover-Effekt und die vier
Lifecycle-Methoden (open/delete/update/refresh) zuständig.

Aufbau-Prinzip (Template Method):
    __init__ -> _aufbauen() -> ruft _zusatzinhalt_erstellen() auf,
    die JEDE Kind-Klasse selbst implementiert. Die Basisklasse ruft
    diesen Hook nur auf, weiß aber nicht, was darin passiert.

Kind-Klassen MÜSSEN implementieren:
    - titel                 (Property)   -> Kartentitel
    - _zusatzinhalt_erstellen(frame)      -> eigene Widgets/Felder
    - to_dict()                           -> Daten als dict (für JSON)
    - from_dict(cls, master, daten)       -> Card aus dict erzeugen

Kind-Klassen KÖNNEN überschreiben:
    - beschreibung           (Property)  -> Untertext, Standard: ""
"""

from abc import ABC, abstractmethod
import uuid
import customtkinter as ctk
from tkinter import messagebox

from ui import theme as ui_theme

class WidgetCard(ctk.CTkFrame, ABC):
    # ---- einheitliche Größe & Farben für ALLE Cards ----
    KARTEN_BREITE = 280
    KARTEN_HOEHE = 230

    # Grundfarben, solange noch kein Farbschema gesetzt ist. Danach gilt das Schema (E37 F1): Fläche = Rolle
    # „Seitenleiste“ (wie ``ui.theme.Karte``), Hover daraus berechnet – nie mehr festes Grün.
    FARBE_KARTE = "#326237"          # passt zu FARBE_SIDEBAR aus DLive.py
    FARBE_TITEL = "white"
    FARBE_TEXT = "#d5e8d4"           # dezentes Hell-Grün für Zusatztext
    FARBE_LOESCHEN = "#a83232"
    FARBE_LOESCHEN_HOVER = "#822525"

    def __init__(self, master, karten_id: str = None, on_open=None, on_delete=None, **kwargs):
        super().__init__(
            master,
            width=self.KARTEN_BREITE,
            height=self.KARTEN_HOEHE,
            fg_color=self._ruhefarbe(),
            corner_radius=16,
            **kwargs,
        )
        self.grid_propagate(False)  # Card behält immer ihre feste Größe

        # generische, domänen-unabhängige Daten
        self.id = karten_id or str(uuid.uuid4())

        # Callbacks: die Card kennt ihre Ziel-Frames NICHT selbst.
        # Das Dashboard entscheidet später beim Erzeugen, was "Öffnen"
        # und "Löschen" tatsächlich bedeuten.
        self._on_open = on_open
        self._on_delete = on_delete

        self._aufbauen()
        self._hover_aktivieren()
        ui_theme.nachfaerben(self)       # später erzeugte Karten sofort im aktuellen Schema

    # ------------------------------------------------------------------
    # Von Kind-Klassen zu implementierende Schnittstelle
    # ------------------------------------------------------------------
    @property
    @abstractmethod
    def titel(self) -> str:
        """Kartentitel. Kind-Klasse gibt hier ihr eigenes Namensfeld zurück
        (z.B. `return self.hobbyname`)."""
        raise NotImplementedError

    @property
    def beschreibung(self) -> str:
        """Kurzer Untertext direkt unter dem Titel. Optional überschreibbar."""
        return ""

    @abstractmethod
    def _zusatzinhalt_erstellen(self, content_frame: "ctk.CTkFrame") -> None:
        """Hook-Methode: Kind-Klasse zeichnet hier IHRE eigenen Felder in
        `content_frame`. Wird von _aufbauen() automatisch aufgerufen."""
        raise NotImplementedError

    @abstractmethod
    def to_dict(self) -> dict:
        """Gibt die Card-Daten als dict zurück (für spätere JSON-Speicherung)."""
        raise NotImplementedError

    @classmethod
    @abstractmethod
    def from_dict(cls, master, daten: dict, **kwargs):
        """Erzeugt eine Card-Instanz aus einem dict (z.B. aus JSON geladen)."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Aufbau / Darstellung (gemeinsam für ALLE Cards)
    # ------------------------------------------------------------------
    def _aufbauen(self):
        self.grid_columnconfigure(0, weight=1)

        schrift_titel = ctk.CTkFont("Candara", size=18, weight="bold")
        self.titel_label = ctk.CTkLabel(
            self, text=self._text_kuerzen(self.titel, schrift_titel),
            font=schrift_titel,
            text_color=self.FARBE_TITEL, anchor="w", justify="left",
        )
        self.titel_label.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 2))

        self.beschreibung_label = ctk.CTkLabel(
            self, text=self._text_kuerzen(self.beschreibung),
            font=self._standard_schrift(),
            text_color=self.FARBE_TEXT, anchor="w", justify="left",
        )
        self.beschreibung_label.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))

        # Content-Bereich: wird komplett von der Kind-Klasse befüllt.
        self.content_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.content_frame.grid(row=2, column=0, sticky="nsew", padx=16, pady=2)
        self.content_frame.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._zusatzinhalt_erstellen(self.content_frame)

        # Button-Leiste: identisch für jede Card.
        self.button_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.button_frame.grid(row=3, column=0, sticky="ew", padx=16, pady=(8, 16))
        self.button_frame.grid_columnconfigure((0, 1), weight=1)

        self.oeffnen_button = ctk.CTkButton(
            self.button_frame, text="Öffnen", height=30, command=self.open
        )
        self.oeffnen_button.grid(row=0, column=0, padx=(0, 4), sticky="ew")

        self.loeschen_button = ctk.CTkButton(
            self.button_frame, text="Löschen", height=30,
            fg_color=self.FARBE_LOESCHEN, hover_color=self.FARBE_LOESCHEN_HOVER,
            command=self.delete,
        )
        self.loeschen_button.grid(row=0, column=1, padx=(4, 0), sticky="ew")

    def _hover_aktivieren(self):
        """Bindet den Hover-Effekt an die Card UND an alle Kind-Widgets.
        Grund: <Enter>/<Leave> feuert in Tkinter separat für jedes Widget,
        ohne das würde die Card beim Überfahren von Label/Button flackern."""
        self._hover_binden(self)

    def _hover_binden(self, widget):
        widget.bind("<Enter>", self._on_hover_enter, add="+")
        widget.bind("<Leave>", self._on_hover_leave, add="+")
        for kind in widget.winfo_children():
            self._hover_binden(kind)
    def _ruhefarbe(self) -> str:
        """Kartenfläche im aktuellen Farbschema; vor dem ersten Schema das ursprüngliche Grün."""
        return ui_theme.palette.sidebar if ui_theme.palette.gesetzt else self.FARBE_KARTE

    def _on_hover_enter(self, event=None):
        # Früher fest „#3f7a46“ (grün) und beim Verlassen fest „#326237“ – danach blieb die Karte grün.
        self.configure(fg_color=ui_theme.hover(self._ruhefarbe()))

    def _on_hover_leave(self, event=None):
        self.configure(fg_color=self._ruhefarbe())

    @property
    def _innenbreite(self) -> int:
        """Verfügbare Breite (px) für Text innerhalb der Card, abzüglich
        des linken+rechten Paddings (siehe padx=16 in _aufbauen)."""
        return self.KARTEN_BREITE - 32

    def _standard_schrift(self, fett: bool = False) -> "ctk.CTkFont":
        return ctk.CTkFont("Candara", size=12, weight="bold" if fett else "normal")

    def _text_kuerzen(self, text, schrift: "ctk.CTkFont" = None, breite_px: int = None) -> str:
        """Kürzt Text so, dass er inkl. '…' garantiert in die Card passt.

        Nutzt echte Schriftmessung (font.measure) statt einer Zeichen-Schätzung.
        Eine Zeichenanzahl ist unzuverlässig, weil jede Schriftart (und jeder
        Buchstabe, 'i' vs. 'W') unterschiedlich breit ist - besonders wenn die
        Wunschschrift ("Candara") auf einem System fehlt und Tk automatisch
        auf eine andere, oft breitere Schrift ausweicht.
        """
        text = "" if text is None else str(text)
        schrift = schrift or self._standard_schrift()
        breite_px = self._innenbreite if breite_px is None else breite_px

        if schrift.measure(text) <= breite_px:
            return text

        ellipse = "…"
        verfuegbar = breite_px - schrift.measure(ellipse)
        gekuerzt = text
        while gekuerzt and schrift.measure(gekuerzt) > verfuegbar:
            gekuerzt = gekuerzt[:-1]
        return gekuerzt.rstrip() + ellipse

    # ------------------------------------------------------------------
    # Öffentliche Schnittstelle: open / delete / update / refresh
    # ------------------------------------------------------------------
    def open(self):
        """Wird beim Klick auf 'Öffnen' aufgerufen. Die Card kennt ihren
        Zielbereich nicht selbst - das übernimmt der `on_open`-Callback,
        den das Dashboard beim Erzeugen der Card übergibt (Phase 6/7)."""
        if self._on_open:
            self._on_open(self)
        else:
            print(f"[WidgetCard] open() für '{self.titel}' – noch kein on_open-Callback gesetzt.")

    def delete(self):
    

        if not messagebox.askyesno(
            "Löschen",
            f"'{self.titel}' wirklich löschen?"
        ):
            return

        if self._on_delete:
            self._on_delete(self)
        else:
            self.destroy()

    def update(self, **kwargs):
        """Aktualisiert beliebige Fach-Attribute der Card und zeichnet sie
        neu. Beispiel: karte.update(fortschritt_prozent=80)
        Wichtig: hier die FACH-Attribute übergeben (z.B. hobbyname), nicht
        `titel` selbst - titel ist eine berechnete Property."""
        for schluessel, wert in kwargs.items():
            setattr(self, schluessel, wert)
        self.refresh()

    def refresh(self):
        """Zeichnet die komplette Card auf Basis der aktuellen Attribute neu."""
        for widget in self.winfo_children():
            widget.destroy()
        self._aufbauen()
        self._hover_aktivieren()
        ui_theme.nachfaerben(self)       # neu aufgebaute Inhalte nicht in den Grundfarben lassen

    def __repr__(self):
        return f"<{self.__class__.__name__} id={self.id} titel={self.titel!r}>"
