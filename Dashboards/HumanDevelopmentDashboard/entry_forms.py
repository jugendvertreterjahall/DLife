"""
Eingabeformulare für die 5 Säulen des Human Development Dashboards.

Jede Säule bekommt ihr eigenes, maßgeschneidertes Formular. Zusätzlich zum
täglichen/anlassbezogenen Log-Formular hat jede View optional einen kleinen,
visuell abgesetzten "Profil-Streifen" oben für Einstellungen, die sich
selten ändern (Bildungsstufe, Schlafziel, Anzahl enger Freunde, Financial-
Literacy-Selbsteinschätzung) - siehe profile_settings.py. Diese beiden
Ebenen bewusst getrennt: Log-Einträge sammeln sich täglich an, Profil-
Einstellungen werden gelegentlich überschrieben.

Speicherung läuft über entries_store.py (Log-Einträge) bzw.
profile_settings.py (seltene Einstellungen) - hier steht nur UI-Code und
leichte Validierung.

THEMING (neu)
-------------
Früher waren die Farben als feste Grüntöne in jedes Widget geschrieben und
wurden beim Theme-Wechsel nie aktualisiert. Jetzt gilt:

* ``build_theme(...)`` erzeugt aus den Farben der App ein vollständiges Theme
  und korrigiert dabei automatisch alle Textfarben so, dass sie auf ihren
  Flächen gut lesbar sind (WCAG-Kontrastverhältnis).
* Jedes Widget bekommt über ``tag(widget, rolle)`` eine Rolle
  ("panel", "text", "accent", ...). ``apply_theme_to_tree`` färbt anhand
  dieser Rollen um - beliebig oft, ohne sich Ausgangsfarben merken zu müssen.
* ``BaseEntryView.set_theme(theme)`` färbt das ganze Formular um, inklusive
  der Liste "Recent entries".

Die Helfer unten werden auch vom Dashboard-Modul benutzt.
"""

from datetime import date
import tkinter as tk

import customtkinter as ctk

from . import entries_store
from . import profile_settings

ERROR_COLOR = "#ff8577"

# Zum Debuggen auf True setzen: Fehler beim Umfärben werden dann nicht
# mehr still verschluckt, sondern ausgelöst.
THEME_DEBUG = False


# ======================================================================
# Farbhelfer
# ======================================================================

# Leuchtdichte, ab der Weiß bzw. Schwarz als Textfarbe gleich gut wäre.
_LUMA_CROSSOVER = 0.179


def normalize_hex(color) -> str:
    """Wandelt '#RGB', '#RRGGBB' oder 'RRGGBB' in '#RRGGBB' um."""
    if isinstance(color, (tuple, list)) and color:
        color = color[-1]  # CTk-Farbpaare: (hell, dunkel) -> dunkel

    if not isinstance(color, str):
        raise ValueError(f"Ungültiger Farbwert: {color!r}")

    value = color.strip().lstrip("#")

    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)

    if len(value) != 6:
        raise ValueError(f"Ungültiger Hex-Farbwert: {color!r}")

    try:
        int(value, 16)
    except ValueError:
        raise ValueError(f"Ungültiger Hex-Farbwert: {color!r}") from None

    return f"#{value.upper()}"


def _safe_hex(color, fallback):
    """Wie normalize_hex, liefert bei Fehlern aber ``fallback``."""
    try:
        return normalize_hex(color)
    except ValueError:
        return fallback


def _to_rgb(color):
    value = normalize_hex(color).lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def mix_hex(color_a: str, color_b: str, amount: float) -> str:
    """Mischt ``amount`` (0..1) von color_b in color_a."""
    amount = max(0.0, min(1.0, amount))
    ra, ga, ba = _to_rgb(color_a)
    rb, gb, bb = _to_rgb(color_b)

    return "#{:02X}{:02X}{:02X}".format(
        round(ra + (rb - ra) * amount),
        round(ga + (gb - ga) * amount),
        round(ba + (bb - ba) * amount),
    )


def relative_luminance(color: str) -> float:
    """Relative Leuchtdichte nach WCAG (0 = schwarz, 1 = weiß)."""

    def channel(value):
        value /= 255
        if value <= 0.03928:
            return value / 12.92
        return ((value + 0.055) / 1.055) ** 2.4

    r, g, b = _to_rgb(color)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(color_a: str, color_b: str) -> float:
    """Kontrastverhältnis nach WCAG (1.0 bis 21.0)."""
    la = relative_luminance(color_a)
    lb = relative_luminance(color_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def ensure_contrast(color: str, *backgrounds: str, minimum: float = 4.5) -> str:
    """
    Verschiebt ``color`` so wenig wie nötig in Richtung Weiß oder Schwarz,
    bis das Kontrastverhältnis auf ALLEN ``backgrounds`` mindestens
    ``minimum`` beträgt. Ist die Farbe schon gut genug, bleibt sie unverändert.
    """
    color = normalize_hex(color)
    surfaces = [normalize_hex(b) for b in backgrounds]

    if not surfaces:
        return color

    def passes(candidate):
        return all(contrast_ratio(candidate, s) >= minimum for s in surfaces)

    if passes(color):
        return color

    average = sum(relative_luminance(s) for s in surfaces) / len(surfaces)
    target = "#FFFFFF" if average < _LUMA_CROSSOVER else "#000000"

    for step in range(1, 21):
        candidate = mix_hex(color, target, step / 20)
        if passes(candidate):
            return candidate

    return target


def readable_text_on(*backgrounds: str) -> str:
    """Wählt dunkle oder helle Schrift - je nachdem, was lesbarer ist."""
    best, best_score = "#0B140D", -1.0

    for candidate in ("#0B140D", "#FFFFFF"):
        score = min(contrast_ratio(candidate, b) for b in backgrounds)
        if score > best_score:
            best, best_score = candidate, score

    return best


# ======================================================================
# Theme
# ======================================================================

DEFAULT_ACCENT = "#4CAF50"
DEFAULT_BACKGROUND = "#0D1A10"
DEFAULT_PANEL = "#122517"
DEFAULT_PANEL_ALT = "#152C1A"
DEFAULT_TEXT = "#F2FFF4"
DEFAULT_MUTED_TEXT = "#9FC7A6"


def build_theme(
    background,
    panel,
    panel_alt,
    accent,
    text,
    muted_text,
    field=None,
    outline=None,
    hover=None,
) -> dict:
    """
    Baut aus den App-Farben ein vollständiges, kontrastgeprüftes Theme.

    Alle Textfarben werden gegen die Flächen geprüft, auf denen sie wirklich
    stehen (Panel, Panel-Alt, Eingabefeld, Hover-Fläche bzw. Hintergrund) und
    bei Bedarf automatisch aufgehellt oder abgedunkelt.
    """
    background = _safe_hex(background, DEFAULT_BACKGROUND)
    panel = _safe_hex(panel, DEFAULT_PANEL)
    panel_alt = _safe_hex(panel_alt, DEFAULT_PANEL_ALT)
    text_raw = _safe_hex(text, DEFAULT_TEXT)
    muted_raw = _safe_hex(muted_text, DEFAULT_MUTED_TEXT)

    # Akzentfarbe muss sich vom Panel abheben, sonst sind Buttons/Balken unsichtbar.
    accent = ensure_contrast(
        _safe_hex(accent, DEFAULT_ACCENT),
        panel,
        minimum=3.0,
    )

    dark_ui = relative_luminance(panel) < _LUMA_CROSSOVER

    field = _safe_hex(field, None) or (
        mix_hex(panel, "#000000", 0.30)
        if dark_ui
        else mix_hex(panel, "#FFFFFF", 0.65)
    )
    outline = _safe_hex(outline, None) or mix_hex(panel, text_raw, 0.30)
    hover = _safe_hex(hover, None) or mix_hex(accent, "#000000", 0.18)

    # Sanfte Hover-Fläche für neutrale Buttons und Dropdown-Einträge.
    soft_hover = mix_hex(panel_alt, accent, 0.28)

    surfaces = (panel, panel_alt, field, soft_hover)

    text_color = ensure_contrast(text_raw, *surfaces, minimum=7.0)
    muted_color = ensure_contrast(muted_raw, *surfaces, minimum=4.8)
    subtle_color = ensure_contrast(
        mix_hex(muted_color, panel, 0.30),
        panel,
        panel_alt,
        minimum=4.5,
    )

    return {
        # Flächen
        "background": background,
        "panel": panel,
        "panel_alt": panel_alt,
        "field": field,
        "outline": outline,
        "trough": mix_hex(panel, text_color, 0.22),
        "soft_hover": soft_hover,
        # Akzent
        "accent": accent,
        "hover": hover,
        "on_accent": readable_text_on(accent, hover),
        # Text auf Panels
        "text": text_color,
        "muted_text": muted_color,
        "subtle": subtle_color,
        # Text direkt auf dem Seitenhintergrund (Überschriften)
        "bg_text": ensure_contrast(text_raw, background, minimum=7.0),
        "bg_muted": ensure_contrast(muted_raw, background, minimum=4.5),
        # Signalfarben
        "demo": ensure_contrast("#F4D35E", panel, panel_alt, minimum=4.5),
        "error": ensure_contrast(ERROR_COLOR, panel, panel_alt, minimum=4.5),
        "danger": "#B03A2E",
        "danger_hover": "#8C2E24",
        "danger_text": "#FFFFFF",
    }


def default_theme(accent=DEFAULT_ACCENT, background=DEFAULT_BACKGROUND) -> dict:
    """Das ursprüngliche grüne Theme - Startwert, bis die App ein Theme setzt."""
    return build_theme(
        background=background,
        panel=DEFAULT_PANEL,
        panel_alt=DEFAULT_PANEL_ALT,
        accent=accent,
        text=DEFAULT_TEXT,
        muted_text=DEFAULT_MUTED_TEXT,
    )


# ======================================================================
# Rollenbasiertes Umfärben
# ======================================================================

_FRAME_ROLES = {
    "background": "background",
    "panel": "panel",
    "panel_alt": "panel_alt",
}

_LABEL_ROLES = {
    "text": "text",
    "secondary": "muted_text",
    "muted": "subtle",
    "title": "bg_text",
    "subtitle": "bg_muted",
    "demo": "demo",
    "error": "error",
}

_CONTAINER_TYPES = (ctk.CTkFrame, ctk.CTkScrollableFrame)


def tag(widget, role):
    """Hängt eine Theme-Rolle an ein Widget und gibt das Widget zurück."""
    widget._dl_role = role
    return widget


def skip_theming(widget):
    """Markiert ein Widget (samt Kindern) als 'färbt sich selbst um'."""
    widget._dl_skip = True
    return widget


def apply_role(widget, role, theme):
    """Setzt die Rolle neu und färbt das Widget sofort um."""
    tag(widget, role)
    apply_theme_to_widget(widget, theme)


def _button_style(role, theme):
    if role == "accent":
        return dict(
            fg_color=theme["accent"],
            hover_color=theme["hover"],
            text_color=theme["on_accent"],
        )
    if role == "neutral":
        return dict(
            fg_color=theme["panel_alt"],
            hover_color=theme["soft_hover"],
            text_color=theme["text"],
            border_width=1,
            border_color=theme["outline"],
        )
    if role == "neutral_alt":
        return dict(
            fg_color=theme["panel"],
            hover_color=theme["soft_hover"],
            text_color=theme["text"],
            border_width=1,
            border_color=theme["outline"],
        )
    if role == "danger":
        return dict(
            fg_color=theme["danger"],
            hover_color=theme["danger_hover"],
            text_color=theme["danger_text"],
        )
    return None


def apply_theme_to_widget(widget, theme):
    """Färbt EIN Widget anhand seiner Rolle und seines Typs um."""
    role = getattr(widget, "_dl_role", None)

    try:
        if isinstance(widget, ctk.CTkScrollableFrame):
            options = dict(
                scrollbar_button_color=theme["outline"],
                scrollbar_button_hover_color=theme["muted_text"],
            )
            if role in _FRAME_ROLES:
                options["fg_color"] = theme[_FRAME_ROLES[role]]
            widget.configure(**options)

        elif isinstance(widget, ctk.CTkFrame):
            if role in _FRAME_ROLES:
                widget.configure(fg_color=theme[_FRAME_ROLES[role]])

        elif isinstance(widget, ctk.CTkLabel):
            widget.configure(
                text_color=theme[_LABEL_ROLES.get(role, "text")]
            )

        elif isinstance(widget, ctk.CTkButton):
            style = _button_style(role, theme)
            if style:
                widget.configure(**style)

        elif isinstance(widget, ctk.CTkEntry):
            widget.configure(
                fg_color=theme["field"],
                text_color=theme["text"],
                border_color=theme["outline"],
                placeholder_text_color=theme["subtle"],
            )

        elif isinstance(widget, ctk.CTkComboBox):
            widget.configure(
                fg_color=theme["field"],
                text_color=theme["text"],
                border_color=theme["outline"],
                button_color=theme["outline"],
                button_hover_color=theme["hover"],
                dropdown_fg_color=theme["panel_alt"],
                dropdown_text_color=theme["text"],
                dropdown_hover_color=theme["soft_hover"],
            )

        elif isinstance(widget, ctk.CTkTextbox):
            widget.configure(
                fg_color=theme["field"],
                text_color=theme["text"],
                border_color=theme["outline"],
                scrollbar_button_color=theme["outline"],
                scrollbar_button_hover_color=theme["muted_text"],
            )

        elif isinstance(widget, ctk.CTkProgressBar):
            widget.configure(
                fg_color=theme["trough"],
                progress_color=theme["accent"],
            )

        elif isinstance(widget, ctk.CTkSlider):
            widget.configure(
                fg_color=theme["trough"],
                progress_color=theme["accent"],
                button_color=theme["accent"],
                button_hover_color=theme["hover"],
            )

        elif isinstance(widget, ctk.CTkSwitch):
            widget.configure(
                fg_color=theme["trough"],
                progress_color=theme["accent"],
                button_color=theme["text"],
                button_hover_color=theme["muted_text"],
                text_color=theme["text"],
            )

        elif isinstance(widget, ctk.CTkCheckBox):
            widget.configure(
                fg_color=theme["accent"],
                hover_color=theme["hover"],
                border_color=theme["muted_text"],
                checkmark_color=theme["on_accent"],
                text_color=theme["text"],
            )

        elif isinstance(widget, ctk.CTkRadioButton):
            widget.configure(
                fg_color=theme["accent"],
                hover_color=theme["hover"],
                border_color=theme["muted_text"],
                text_color=theme["text"],
            )

        elif isinstance(widget, tk.Canvas):
            # Nur Canvas-Widgets mit Rolle anfassen - die internen
            # Zeichenflächen der CTk-Widgets bleiben unberührt.
            if role in _FRAME_ROLES:
                widget.configure(bg=theme[_FRAME_ROLES[role]])

    except (tk.TclError, ValueError, AttributeError, TypeError):
        if THEME_DEBUG:
            raise


def apply_theme_to_tree(root, theme):
    """Färbt ``root`` und alle darin liegenden Widgets um."""
    if getattr(root, "_dl_skip", False):
        return

    apply_theme_to_widget(root, theme)

    if isinstance(root, _CONTAINER_TYPES):
        for child in root.winfo_children():
            apply_theme_to_tree(child, theme)


def bind_wraplength(label, container, padding=0, minimum=120):
    """
    Lässt den Zeilenumbruch eines Labels mit der Breite seines Containers
    mitwachsen, damit Text weder abgeschnitten wird noch zu früh umbricht.
    """

    def update(_event=None):
        try:
            width = container.winfo_width()
        except tk.TclError:
            return

        if width <= 1:
            return

        wrap = max(minimum, width - padding)

        if getattr(label, "_dl_wrap", None) == wrap:
            return

        label._dl_wrap = wrap

        try:
            label.configure(wraplength=wrap)
        except (tk.TclError, ValueError):
            pass

    container.bind("<Configure>", update, add="+")
    return label


# ======================================================================
# Basis-View
# ======================================================================

# Breite der Beschriftungsspalte in den Formularzeilen (Pixel).
_LABEL_COLUMN = 210


class BaseEntryView(ctk.CTkFrame):
    pillar_key = None  # von Subklassen gesetzt
    icon = ""
    title = ""

    def __init__(
        self,
        master,
        accent_color,
        on_back,
        on_saved,
        hd_ordner_getter,
        theme=None,
        **kwargs,
    ):
        self.theme = dict(theme) if theme else default_theme(accent_color)

        super().__init__(
            master,
            fg_color=self.theme["background"],
            corner_radius=0,
            **kwargs,
        )
        tag(self, "background")

        self.accent_color = self.theme["accent"]
        self.on_back = on_back
        self.on_saved = on_saved
        self._hd_ordner_getter = hd_ordner_getter

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_form_container()
        self._build_recent_container()
        self._build_form()

        apply_theme_to_tree(self, self.theme)

    @property
    def ordner(self):
        return entries_store.eintraege_ordner(
            self._hd_ordner_getter(),
            self.pillar_key,
        )

    # -- Theme --

    def set_theme(self, theme):
        """Färbt das komplette Formular (inkl. Eintragsliste) um."""
        self.theme = dict(theme)
        self.accent_color = self.theme["accent"]
        self.configure(fg_color=self.theme["background"])
        apply_theme_to_tree(self, self.theme)

    # -- Aufbau --

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(22, 10))

        tag(
            ctk.CTkButton(
                header,
                text="← Back to Dashboard",
                width=170,
                height=32,
                font=ctk.CTkFont("Candara", size=12, weight="bold"),
                command=lambda: self.on_back(),
            ),
            "neutral",
        ).pack(anchor="w", pady=(0, 10))

        tag(
            ctk.CTkLabel(
                header,
                text=f"{self.icon}  {self.title}",
                anchor="w",
                font=ctk.CTkFont("Candara", size=26, weight="bold"),
            ),
            "title",
        ).pack(anchor="w")

    def _build_form_container(self):
        self.form_panel = tag(
            ctk.CTkFrame(
                self,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )
        self.form_panel.grid(
            row=1,
            column=0,
            sticky="ew",
            padx=24,
            pady=(0, 12),
        )

        self._build_profile_strip()  # No-Op per Default, Subklassen überschreiben

        self.form_frame = ctk.CTkFrame(
            self.form_panel,
            fg_color="transparent",
        )
        self.form_frame.pack(fill="x", padx=20, pady=(0, 20))

        self.status_label = tag(
            ctk.CTkLabel(
                self.form_panel,
                text="",
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=12),
            ),
            "secondary",
        )
        self.status_label.pack(anchor="w", padx=20, pady=(0, 16))
        bind_wraplength(self.status_label, self.form_panel, padding=40)

    def _build_recent_container(self):
        wrapper = tag(
            ctk.CTkFrame(
                self,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )
        wrapper.grid(
            row=2,
            column=0,
            sticky="nsew",
            padx=24,
            pady=(0, 22),
        )

        tag(
            ctk.CTkLabel(
                wrapper,
                text="RECENT ENTRIES",
                anchor="w",
                font=ctk.CTkFont("Candara", size=13, weight="bold"),
            ),
            "secondary",
        ).pack(anchor="w", padx=20, pady=(16, 6))

        self.recent_scroll = tag(
            ctk.CTkScrollableFrame(
                wrapper,
                fg_color=self.theme["panel"],
                height=180,
            ),
            "panel",
        )
        self.recent_scroll.pack(
            fill="both",
            expand=True,
            padx=12,
            pady=(0, 16),
        )

    # -- von Subklassen zu überschreiben --

    def _build_profile_strip(self):
        pass  # nur Subklassen mit Profil-Einstellungen überschreiben das

    def _build_form(self):
        raise NotImplementedError

    def _sammle_formulardaten(self) -> dict:
        raise NotImplementedError

    def _eintrag_beschriften(self, daten: dict) -> str:
        raise NotImplementedError

    # -- gemeinsame Logik: Log-Einträge --

    def _zeige_status(self, text, ist_fehler=False):
        self.status_label.configure(text=text)
        apply_role(
            self.status_label,
            "error" if ist_fehler else "secondary",
            self.theme,
        )

    def _speichern(self):
        try:
            daten = self._sammle_formulardaten()
        except ValueError as fehler:
            self._zeige_status(str(fehler), ist_fehler=True)
            return

        entries_store.eintrag_speichern(self.ordner, daten)
        self._zeige_status("Gespeichert.")
        self.refresh_recent_entries()

        if self.on_saved:
            self.on_saved()

    def refresh_recent_entries(self):
        for widget in self.recent_scroll.winfo_children():
            widget.destroy()

        eintraege = entries_store.alle_eintraege(self.ordner)[:15]

        if not eintraege:
            tag(
                ctk.CTkLabel(
                    self.recent_scroll,
                    text="Noch keine Einträge.",
                    anchor="w",
                    font=ctk.CTkFont("Candara", size=12),
                ),
                "muted",
            ).pack(anchor="w", padx=8, pady=8)
            apply_theme_to_tree(self.recent_scroll, self.theme)
            return

        for pfad, daten in eintraege:
            zeile = tag(
                ctk.CTkFrame(
                    self.recent_scroll,
                    corner_radius=10,
                    fg_color=self.theme["panel_alt"],
                ),
                "panel_alt",
            )
            zeile.pack(fill="x", padx=4, pady=4)

            # Löschen-Button ZUERST packen, damit er bei schmalem Fenster
            # nicht aus dem Bild geschoben wird.
            tag(
                ctk.CTkButton(
                    zeile,
                    text="Delete",
                    width=70,
                    height=26,
                    font=ctk.CTkFont("Candara", size=11),
                    command=lambda p=pfad: self._loeschen(p),
                ),
                "danger",
            ).pack(side="right", padx=8, pady=6)

            beschriftung = tag(
                ctk.CTkLabel(
                    zeile,
                    text=self._eintrag_beschriftet(daten),
                    anchor="w",
                    justify="left",
                    height=0,
                    font=ctk.CTkFont("Candara", size=12),
                ),
                "text",
            )
            beschriftung.pack(
                side="left",
                padx=12,
                pady=8,
                fill="x",
                expand=True,
            )
            bind_wraplength(beschriftung, zeile, padding=120, minimum=160)

        apply_theme_to_tree(self.recent_scroll, self.theme)

    def _eintrag_beschriftet(self, daten: dict) -> str:
        """Fängt Fehler in alten/unvollständigen Einträgen ab."""
        try:
            return self._eintrag_beschriften(daten)
        except (KeyError, TypeError, ValueError):
            return str(daten.get("datum", "?"))

    def _loeschen(self, pfad):
        entries_store.eintrag_loeschen(pfad)
        self.refresh_recent_entries()

        if self.on_saved:
            self.on_saved()

    # -- kleine wiederverwendbare Formular-Bausteine (Log-Einträge) --

    def _zeilen_label(self, row, label_text):
        """Beschriftung in fester Spalte; lange Texte brechen um statt abzuschneiden."""
        row.grid_columnconfigure(0, minsize=_LABEL_COLUMN)
        label = tag(
            ctk.CTkLabel(
                row,
                text=label_text,
                anchor="w",
                justify="left",
                width=0,
                height=0,
                wraplength=_LABEL_COLUMN - 10,
                font=ctk.CTkFont("Candara", size=13),
            ),
            "text",
        )
        label.grid(row=0, column=0, sticky="w", padx=(0, 10))
        return label

    def _neue_zeile(self):
        row = ctk.CTkFrame(self.form_frame, fg_color="transparent")
        row.pack(fill="x", pady=6)
        row.grid_columnconfigure(1, weight=1)
        return row

    def _feld_zeile(self, label_text, platzhalter="", initial=""):
        row = self._neue_zeile()
        self._zeilen_label(row, label_text)
        entry = ctk.CTkEntry(row, placeholder_text=platzhalter)
        entry.grid(row=0, column=1, sticky="ew")
        if initial:
            entry.insert(0, initial)
        return entry

    def _dropdown_zeile(self, label_text, optionen):
        row = self._neue_zeile()
        self._zeilen_label(row, label_text)
        box = ctk.CTkComboBox(row, values=optionen)
        box.set(optionen[0])
        box.grid(row=0, column=1, sticky="ew")
        return box

    def _slider_zeile(self, label_text, initial=60):
        row = self._neue_zeile()
        self._zeilen_label(row, label_text)

        slider_box = ctk.CTkFrame(row, fg_color="transparent")
        slider_box.grid(row=0, column=1, sticky="ew")
        slider_box.grid_columnconfigure(0, weight=1)

        wert_label = tag(
            ctk.CTkLabel(
                slider_box,
                text=str(initial),
                width=38,
                font=ctk.CTkFont("Candara", size=12, weight="bold"),
            ),
            "text",
        )
        slider = ctk.CTkSlider(
            slider_box,
            from_=0,
            to=100,
            number_of_steps=100,
            command=lambda v: wert_label.configure(text=str(int(v))),
        )
        slider.set(initial)
        slider.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        wert_label.grid(row=0, column=1)
        return slider

    def _checkbox_zeile(self, label_text):
        row = ctk.CTkFrame(self.form_frame, fg_color="transparent")
        row.pack(fill="x", pady=6)
        checkbox = ctk.CTkCheckBox(
            row,
            text=label_text,
            font=ctk.CTkFont("Candara", size=13),
        )
        checkbox.pack(anchor="w")
        return checkbox

    def _speichern_button(self):
        tag(
            ctk.CTkButton(
                self.form_frame,
                text="Save entry",
                height=36,
                font=ctk.CTkFont("Candara", size=13, weight="bold"),
                command=self._speichern,
            ),
            "accent",
        ).pack(fill="x", pady=(10, 0))

    # -- gemeinsamer Baustein: Profil-Streifen (seltene Einstellungen) --

    def _profil_streifen(self, titel):
        strip = tag(
            ctk.CTkFrame(
                self.form_panel,
                corner_radius=12,
                fg_color=self.theme["panel_alt"],
            ),
            "panel_alt",
        )
        strip.pack(fill="x", padx=20, pady=(20, 0))

        titel_label = tag(
            ctk.CTkLabel(
                strip,
                text=titel,
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=11, weight="bold"),
            ),
            "secondary",
        )
        titel_label.pack(anchor="w", padx=14, pady=(10, 2))
        bind_wraplength(titel_label, strip, padding=28)

        row = ctk.CTkFrame(strip, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 12))
        return row

    def _profil_label(self, row, text, padx=(8, 0)):
        label = tag(
            ctk.CTkLabel(
                row,
                text=text,
                font=ctk.CTkFont("Candara", size=12),
            ),
            "secondary",
        )
        label.pack(side="left", padx=padx)
        return label

    def _profil_speichern_button(self, row, command):
        tag(
            ctk.CTkButton(
                row,
                text="Save",
                width=80,
                height=28,
                font=ctk.CTkFont("Candara", size=11, weight="bold"),
                command=command,
            ),
            "neutral_alt",
        ).pack(side="left", padx=(8, 0))


# ======================================================================
# Schlaf
# ======================================================================

class SleepEntryView(BaseEntryView):
    pillar_key = "sleep"
    icon = "😴"
    title = "Log Sleep"

    def _build_profile_strip(self):
        aktuell = profile_settings.laden(
            self._hd_ordner_getter()
        )["sleep"].get("ziel_stunden", 8.0)

        row = self._profil_streifen("SLEEP GOAL")
        self.ziel_entry = ctk.CTkEntry(row, width=70, placeholder_text="8.0")
        self.ziel_entry.insert(0, str(aktuell))
        self.ziel_entry.pack(side="left")
        self._profil_label(row, "hours per night")
        self._profil_speichern_button(row, self._ziel_speichern)

    def _ziel_speichern(self):
        text = self.ziel_entry.get().strip().replace(",", ".")

        try:
            wert = float(text)
            if not (3.0 <= wert <= 12.0):
                raise ValueError
        except ValueError:
            self._zeige_status(
                "Bitte ein Schlafziel zwischen 3 und 12 Stunden angeben.",
                ist_fehler=True,
            )
            return

        profile_settings.teil_speichern(
            self._hd_ordner_getter(),
            "sleep",
            {"ziel_stunden": wert},
        )
        self._zeige_status(f"Schlafziel auf {wert}h gesetzt.")

        if self.on_saved:
            self.on_saved()

    def _build_form(self):
        self.datum_entry = self._feld_zeile(
            "Date",
            "JJJJ-MM-TT",
            initial=date.today().isoformat(),
        )
        self.bettzeit_entry = self._feld_zeile("Bedtime", "HH:MM")
        self.aufwachzeit_entry = self._feld_zeile("Wake time", "HH:MM")
        self.qualitaet_slider = self._slider_zeile("Sleep quality", initial=70)
        self.notiz_entry = self._feld_zeile(
            "Note (optional)",
            "z. B. unruhig geschlafen",
        )
        self._speichern_button()

    def _sammle_formulardaten(self) -> dict:
        datum = self.datum_entry.get().strip()
        bettzeit = self.bettzeit_entry.get().strip()
        aufwachzeit = self.aufwachzeit_entry.get().strip()

        if not entries_store.ist_gueltiges_datum(datum):
            raise ValueError("Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")

        dauer_stunden = None

        if bettzeit or aufwachzeit:
            if not (
                entries_store.ist_gueltige_uhrzeit(bettzeit)
                and entries_store.ist_gueltige_uhrzeit(aufwachzeit)
            ):
                raise ValueError(
                    "Bitte Bettzeit UND Aufwachzeit als HH:MM angeben "
                    "(oder beide leer lassen)."
                )

            b_std, b_min = map(int, bettzeit.split(":"))
            a_std, a_min = map(int, aufwachzeit.split(":"))
            b_gesamt = b_std * 60 + b_min
            a_gesamt = a_std * 60 + a_min

            if a_gesamt <= b_gesamt:
                a_gesamt += 24 * 60

            dauer_stunden = round((a_gesamt - b_gesamt) / 60, 2)

        return {
            "datum": datum,
            "bettzeit": bettzeit or None,
            "aufwachzeit": aufwachzeit or None,
            "dauer_stunden": dauer_stunden,
            "qualitaet_pct": int(self.qualitaet_slider.get()),
            "notiz": self.notiz_entry.get().strip(),
        }

    def _eintrag_beschriften(self, daten: dict) -> str:
        teile = [daten.get("datum", "?")]

        if daten.get("dauer_stunden") is not None:
            teile.append(f"{daten['dauer_stunden']}h")
        if daten.get("qualitaet_pct") is not None:
            teile.append(f"Qualität {daten['qualitaet_pct']}%")
        if daten.get("notiz"):
            teile.append(f"– {daten['notiz']}")

        return "  ·  ".join(teile)


# ======================================================================
# Schule / Studium
# ======================================================================

class AcademicEntryView(BaseEntryView):
    pillar_key = "academic"
    icon = "🎓"
    title = "Log a Grade"

    _BILDUNGSSTUFEN = [
        "Not set", "Klasse 9", "Klasse 10", "Klasse 11", "Klasse 12",
        "Klasse 13", "Abitur", "Ausbildung", "Studium (Bachelor)",
        "Studium (Master)", "Sonstiges",
    ]

    def _build_profile_strip(self):
        einstellungen = profile_settings.laden(
            self._hd_ordner_getter()
        )["academic"]

        row = self._profil_streifen("EDUCATION LEVEL")

        self.stufe_box = ctk.CTkComboBox(
            row,
            values=self._BILDUNGSSTUFEN,
            width=200,
        )
        self.stufe_box.set(einstellungen.get("bildungsstufe") or "Not set")
        self.stufe_box.pack(side="left")

        self._profil_label(row, "Birth year (optional)", padx=(16, 6))

        self.geburtsjahr_entry = ctk.CTkEntry(
            row,
            width=70,
            placeholder_text="z. B. 2009",
        )
        geburtsjahr = einstellungen.get("geburtsjahr")
        if geburtsjahr is not None:
            self.geburtsjahr_entry.insert(0, str(geburtsjahr))
        self.geburtsjahr_entry.pack(side="left")

        self._profil_speichern_button(row, self._stufe_speichern)

    def _stufe_speichern(self):
        wert = self.stufe_box.get().strip()
        if wert == "Not set":
            wert = ""

        jahr_text = self.geburtsjahr_entry.get().strip()
        jahr = None

        if jahr_text:
            try:
                jahr = int(jahr_text)
                if not (1950 <= jahr <= date.today().year):
                    raise ValueError
            except ValueError:
                self._zeige_status(
                    "Bitte ein plausibles Geburtsjahr angeben (oder leer lassen).",
                    ist_fehler=True,
                )
                return

        profile_settings.teil_speichern(
            self._hd_ordner_getter(),
            "academic",
            {"bildungsstufe": wert, "geburtsjahr": jahr},
        )
        self._zeige_status("Gespeichert.")

        if self.on_saved:
            self.on_saved()

    def _build_form(self):
        self.datum_entry = self._feld_zeile(
            "Date",
            "JJJJ-MM-TT",
            initial=date.today().isoformat(),
        )
        self.fach_entry = self._feld_zeile("Subject", "z. B. Mathe")
        self.art_box = self._dropdown_zeile(
            "Type",
            ["Klausur", "Test", "Mündlich", "Sonstiges"],
        )
        self.note_entry = self._feld_zeile("Grade (1.0–6.0)", "z. B. 1.7")
        self.verstaendnis_slider = self._slider_zeile(
            "Understanding (not just the grade)",
            initial=70,
        )
        self.notiz_entry = self._feld_zeile("Note (optional)", "")
        self._speichern_button()

    def _sammle_formulardaten(self) -> dict:
        datum = self.datum_entry.get().strip()

        if not entries_store.ist_gueltiges_datum(datum):
            raise ValueError("Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")

        note_text = self.note_entry.get().strip().replace(",", ".")

        try:
            note = float(note_text)
        except ValueError:
            raise ValueError("Bitte eine Note zwischen 1.0 und 6.0 angeben.")

        if not (1.0 <= note <= 6.0):
            raise ValueError("Die Note muss zwischen 1.0 und 6.0 liegen.")

        return {
            "datum": datum,
            "fach": self.fach_entry.get().strip(),
            "art": self.art_box.get(),
            "note": round(note, 2),
            "verstaendnis_pct": int(self.verstaendnis_slider.get()),
            "notiz": self.notiz_entry.get().strip(),
        }

    def _eintrag_beschriften(self, daten: dict) -> str:
        teile = [
            daten.get("datum", "?"),
            daten.get("fach", "") or "–",
            f"Note {daten.get('note')}",
        ]

        if daten.get("verstaendnis_pct") is not None:
            teile.append(f"Verständnis {daten['verstaendnis_pct']}%")

        return "  ·  ".join(t for t in teile if t)


# ======================================================================
# Entwicklung
# ======================================================================

class DevelopmentEntryView(BaseEntryView):
    pillar_key = "development"
    icon = "🏋️"
    title = "Log an Activity"

    def _build_form(self):
        hinweis = tag(
            ctk.CTkLabel(
                self.form_frame,
                text=(
                    "Category decides which of Physical / Mental / Personal "
                    "this counts toward."
                ),
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=11),
            ),
            "muted",
        )
        hinweis.pack(fill="x", pady=(0, 8))
        bind_wraplength(hinweis, self.form_frame, padding=4)

        self.datum_entry = self._feld_zeile(
            "Date",
            "JJJJ-MM-TT",
            initial=date.today().isoformat(),
        )
        self.kategorie_box = self._dropdown_zeile(
            "Category",
            ["Physical", "Mental", "Personal"],
        )
        self.aktivitaet_entry = self._feld_zeile(
            "Activity",
            "z. B. Laufen, Schach, Zeichnen",
        )
        self.dauer_entry = self._feld_zeile("Duration (minutes)", "z. B. 45")
        self.engagement_slider = self._slider_zeile(
            "Engagement / enjoyment",
            initial=70,
        )
        self.notiz_entry = self._feld_zeile("Note (optional)", "")
        self._speichern_button()

    def _sammle_formulardaten(self) -> dict:
        datum = self.datum_entry.get().strip()

        if not entries_store.ist_gueltiges_datum(datum):
            raise ValueError("Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")

        dauer_text = self.dauer_entry.get().strip()
        dauer_minuten = None

        if dauer_text:
            try:
                dauer_minuten = int(dauer_text)
            except ValueError:
                raise ValueError("Dauer bitte als Zahl (Minuten) angeben.")

            if dauer_minuten < 0:
                raise ValueError("Dauer darf nicht negativ sein.")

        return {
            "datum": datum,
            "kategorie": self.kategorie_box.get().lower(),
            "aktivitaet": self.aktivitaet_entry.get().strip(),
            "dauer_minuten": dauer_minuten,
            "engagement_pct": int(self.engagement_slider.get()),
            "notiz": self.notiz_entry.get().strip(),
        }

    def _eintrag_beschriften(self, daten: dict) -> str:
        teile = [
            daten.get("datum", "?"),
            (daten.get("kategorie", "") or "").capitalize(),
            daten.get("aktivitaet", ""),
        ]

        if daten.get("dauer_minuten") is not None:
            teile.append(f"{daten['dauer_minuten']} min")

        return "  ·  ".join(t for t in teile if t)


# ======================================================================
# Soziales
# ======================================================================

class SocialEntryView(BaseEntryView):
    pillar_key = "social"
    icon = "👥"
    title = "Log Social Time"

    _KATEGORIE_MAP = {
        "Family": "family",
        "Friends": "friends",
        "Social skills": "skills",
    }
    _FAEHIGKEITEN = [
        "—", "Starting conversations", "Meeting new people", "Empathy",
        "Humor", "Conflict resolution", "Reading body language",
        "Situational awareness", "Adaptability",
    ]

    def _build_profile_strip(self):
        aktuell = profile_settings.laden(
            self._hd_ordner_getter()
        )["social"].get("anzahl_freunde")

        row = self._profil_streifen(
            "CLOSE FRIENDS (optional, just for context — never scored harshly)"
        )
        self.freunde_entry = ctk.CTkEntry(
            row,
            width=60,
            placeholder_text="z. B. 4",
        )
        if aktuell is not None:
            self.freunde_entry.insert(0, str(aktuell))
        self.freunde_entry.pack(side="left")

        self._profil_speichern_button(row, self._freunde_speichern)

    def _freunde_speichern(self):
        text = self.freunde_entry.get().strip()

        if not text:
            profile_settings.teil_speichern(
                self._hd_ordner_getter(),
                "social",
                {"anzahl_freunde": None},
            )
            self._zeige_status("Entfernt.")

            if self.on_saved:
                self.on_saved()
            return

        try:
            wert = int(text)
            if wert < 0:
                raise ValueError
        except ValueError:
            self._zeige_status("Bitte eine Zahl >= 0 angeben.", ist_fehler=True)
            return

        profile_settings.teil_speichern(
            self._hd_ordner_getter(),
            "social",
            {"anzahl_freunde": wert},
        )
        self._zeige_status("Gespeichert.")

        if self.on_saved:
            self.on_saved()

    def _build_form(self):
        self.datum_entry = self._feld_zeile(
            "Date",
            "JJJJ-MM-TT",
            initial=date.today().isoformat(),
        )
        self.kategorie_box = self._dropdown_zeile(
            "Category",
            ["Family", "Friends", "Social skills"],
        )
        self.faehigkeit_box = self._dropdown_zeile(
            "Skill focus (mainly for 'Social skills')",
            self._FAEHIGKEITEN,
        )
        self.verbindung_slider = self._slider_zeile(
            "How connected did it feel?",
            initial=70,
        )
        self.notiz_entry = self._feld_zeile(
            "Note (optional)",
            "z. B. mit wem, was gemacht",
        )
        self._speichern_button()

    def _sammle_formulardaten(self) -> dict:
        datum = self.datum_entry.get().strip()

        if not entries_store.ist_gueltiges_datum(datum):
            raise ValueError("Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")

        faehigkeit = self.faehigkeit_box.get().strip()

        return {
            "datum": datum,
            "kategorie": self._KATEGORIE_MAP.get(
                self.kategorie_box.get(),
                "friends",
            ),
            "verbindung_pct": int(self.verbindung_slider.get()),
            "faehigkeit": faehigkeit if faehigkeit != "—" else "",
            "notiz": self.notiz_entry.get().strip(),
        }

    def _eintrag_beschriften(self, daten: dict) -> str:
        teile = [daten.get("datum", "?"), daten.get("kategorie", "")]

        if daten.get("faehigkeit"):
            teile.append(daten["faehigkeit"])
        if daten.get("verbindung_pct") is not None:
            teile.append(f"{daten['verbindung_pct']}%")
        if daten.get("notiz"):
            teile.append(f"– {daten['notiz']}")

        return "  ·  ".join(t for t in teile if t)


# ======================================================================
# Finanzen
# ======================================================================

class FinanceEntryView(BaseEntryView):
    pillar_key = "finance"
    icon = "💰"
    title = "Log Finance"

    def _build_profile_strip(self):
        aktuell = profile_settings.laden(
            self._hd_ordner_getter()
        )["finance"].get("finanzwissen_pct")
        start = aktuell if aktuell is not None else 50

        row = self._profil_streifen("FINANCIAL LITERACY SELF-CHECK")

        self.literacy_wert_label = tag(
            ctk.CTkLabel(
                row,
                text=str(start),
                width=38,
                font=ctk.CTkFont("Candara", size=12, weight="bold"),
            ),
            "text",
        )
        self.literacy_slider = ctk.CTkSlider(
            row,
            from_=0,
            to=100,
            number_of_steps=100,
            command=lambda v: self.literacy_wert_label.configure(
                text=str(int(v))
            ),
        )
        self.literacy_slider.set(start)
        self.literacy_slider.pack(
            side="left",
            fill="x",
            expand=True,
            padx=(0, 10),
        )
        self.literacy_wert_label.pack(side="left")
        self._profil_speichern_button(row, self._literacy_speichern)

    def _literacy_speichern(self):
        wert = int(self.literacy_slider.get())

        profile_settings.teil_speichern(
            self._hd_ordner_getter(),
            "finance",
            {"finanzwissen_pct": wert},
        )
        self._zeige_status(
            f"Financial literacy self-check gespeichert ({wert}%)."
        )

        if self.on_saved:
            self.on_saved()

    def _build_form(self):
        self.datum_entry = self._feld_zeile(
            "Date",
            "JJJJ-MM-TT",
            initial=date.today().isoformat(),
        )
        self.art_box = self._dropdown_zeile(
            "Type",
            ["Verfügbares Geld", "Einkommen"],
        )
        self.betrag_entry = self._feld_zeile("Amount (€)", "z. B. 120")
        self.nachhaltigkeit_slider = self._slider_zeile(
            "Sustainability / scalability (only for income)",
            initial=60,
        )
        self.selbst_verdient_box = self._checkbox_zeile(
            "Selbst verdient (nur bei Einkommen relevant)"
        )
        self.notiz_entry = self._feld_zeile("Note (optional)", "")
        self._speichern_button()

    def _sammle_formulardaten(self) -> dict:
        datum = self.datum_entry.get().strip()

        if not entries_store.ist_gueltiges_datum(datum):
            raise ValueError("Bitte ein gültiges Datum als JJJJ-MM-TT angeben.")

        betrag_text = self.betrag_entry.get().strip().replace(",", ".")

        try:
            betrag = float(betrag_text)
        except ValueError:
            raise ValueError("Bitte einen gültigen Betrag angeben.")

        art_anzeige = self.art_box.get()
        art = (
            "verfuegbares_geld"
            if art_anzeige == "Verfügbares Geld"
            else "einkommen"
        )

        daten = {
            "datum": datum,
            "art": art,
            "betrag": round(betrag, 2),
            "selbst_verdient": bool(self.selbst_verdient_box.get()),
            "notiz": self.notiz_entry.get().strip(),
        }

        if art == "einkommen":
            daten["nachhaltigkeit_pct"] = int(
                self.nachhaltigkeit_slider.get()
            )

        return daten

    def _eintrag_beschriften(self, daten: dict) -> str:
        art_label = (
            "Verfügbares Geld"
            if daten.get("art") == "verfuegbares_geld"
            else "Einkommen"
        )
        teile = [daten.get("datum", "?"), art_label, f"{daten.get('betrag')} €"]

        if daten.get("selbst_verdient"):
            teile.append("selbst verdient")
        if daten.get("nachhaltigkeit_pct") is not None:
            teile.append(f"Nachhaltigkeit {daten['nachhaltigkeit_pct']}%")

        return "  ·  ".join(t for t in teile if t)