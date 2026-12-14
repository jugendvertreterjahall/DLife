"""
Haupt-Frame des Human Development Dashboards.

THEMING (neu)
-------------
Früher wurden beim Theme-Wechsel nur Widgets umgefärbt, deren Farbe zufällig
noch exakt dem ursprünglichen Grün entsprach - ab dem zweiten Wechsel griff
das nicht mehr, und die Eingabeformulare wurden gar nicht angefasst.

Jetzt hat jedes Widget eine Rolle (``tag(widget, "panel")`` usw.), und
``set_theme`` färbt Übersicht, Kacheln UND alle Eingabeformulare anhand dieser
Rollen um - beliebig oft. Alle Textfarben werden dabei automatisch auf
ausreichenden Kontrast geprüft (siehe ``build_theme`` in entry_forms.py).
"""

import tkinter as tk
import customtkinter as ctk

from . import data_store
from .radar_chart import RadarChart
from .entry_forms import (
    SleepEntryView,
    AcademicEntryView,
    DevelopmentEntryView,
    SocialEntryView,
    FinanceEntryView,
    apply_role,
    apply_theme_to_tree,
    bind_wraplength,
    build_theme,
    mix_hex,
    skip_theming,
    tag,
)
from .score_engine import (
    PILLAR_ORDER,
    PILLAR_LABELS,
    PILLAR_ICONS,
    overall_has_enough_data,
)

# Start-Palette (grün). Sobald die App set_theme() aufruft, gilt deren Theme.
BG_DASHBOARD = "#0d1a10"
BG_PANEL = "#122517"
BG_PANEL_ALT = "#152c1a"
TEXT_PRIMARY = "#f2fff4"
TEXT_SECONDARY = "#9fc7a6"
TEXT_MUTED = "#6d8874"
DEMO_COLOR = "#f4d35e"

# Wie stark der Hintergrund der Übersicht aufgehellt wird:
# 0.10 = leicht heller, 0.15 = sichtbar heller, 0.20 = deutlich heller
SCROLL_BACKGROUND_LIGHTEN = 0.15

_ENTRY_VIEW_KLASSEN = {
    "sleep": SleepEntryView,
    "academic": AcademicEntryView,
    "development": DevelopmentEntryView,
    "social": SocialEntryView,
    "finance": FinanceEntryView,
}


def lighten_hex_color(
    hex_color: str,
    factor: float = SCROLL_BACKGROUND_LIGHTEN,
) -> str:
    """Mischt eine Hex-Farbe anteilig mit Weiß."""
    return mix_hex(hex_color, "#FFFFFF", factor)


class PillarPanel(ctk.CTkFrame):
    """Eine Kachel für eine der 5 Säulen."""

    def __init__(
        self,
        master,
        icon,
        label,
        accent_color,
        on_add_entry=None,
        theme=None,
        **kwargs,
    ):
        if theme is None:
            theme = build_theme(
                background=BG_DASHBOARD,
                panel=BG_PANEL,
                panel_alt=BG_PANEL_ALT,
                accent=accent_color,
                text=TEXT_PRIMARY,
                muted_text=TEXT_SECONDARY,
            )

        kwargs.setdefault("fg_color", theme["panel"])
        super().__init__(
            master,
            corner_radius=16,
            **kwargs,
        )
        tag(self, "panel")

        self.theme = dict(theme)
        self.accent_color = self.theme["accent"]
        self.label = label
        self.icon = icon
        self.on_add_entry = on_add_entry

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 0))

        self.heading_label = tag(
            ctk.CTkLabel(
                head,
                text=f"{icon}  {label.upper()}",
                anchor="w",
                font=ctk.CTkFont("Candara", size=13, weight="bold"),
            ),
            "secondary",
        )
        self.heading_label.pack(side="left")

        self.tag_label = tag(
            ctk.CTkLabel(
                head,
                text="",
                font=ctk.CTkFont("Candara", size=10, weight="bold"),
            ),
            "demo",
        )
        self.tag_label.pack(side="right")

        self.score_label = tag(
            ctk.CTkLabel(
                self,
                text="—",
                anchor="w",
                font=ctk.CTkFont("Candara", size=32, weight="bold"),
            ),
            "text",
        )
        self.score_label.pack(fill="x", padx=16, pady=(2, 0))

        # Umbruchbreite folgt der Kachelbreite (vorher fest 220 px).
        self.subtitle_label = tag(
            ctk.CTkLabel(
                self,
                text="",
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=12),
                wraplength=220,
            ),
            "secondary",
        )
        self.subtitle_label.pack(fill="x", padx=16, pady=(0, 8))
        bind_wraplength(self.subtitle_label, self, padding=32, minimum=100)

        self.bars_frame = ctk.CTkFrame(
            self,
            fg_color="transparent",
        )
        self.bars_frame.pack(fill="x", padx=16, pady=(0, 6))

        self.add_button = None
        if on_add_entry:
            self.add_button = tag(
                ctk.CTkButton(
                    self,
                    text="+ Add entry",
                    height=28,
                    font=ctk.CTkFont("Candara", size=11, weight="bold"),
                    command=on_add_entry,
                ),
                "accent",
            )
            self.add_button.pack(
                fill="x",
                padx=16,
                pady=(0, 14),
            )

        apply_theme_to_tree(self, self.theme)

    def set_theme(self, theme):
        """Aktualisiert die Farben der Kachel und aller ihrer Inhalte."""
        self.theme = dict(theme)
        self.accent_color = self.theme["accent"]
        apply_theme_to_tree(self, self.theme)

    def set_empty(self, message: str):
        self.score_label.configure(text="—")
        apply_role(self.score_label, "muted", self.theme)
        self.subtitle_label.configure(text=message)
        self.tag_label.configure(text="")

        for widget in self.bars_frame.winfo_children():
            widget.destroy()

    def set_value(
        self,
        value: float,
        subtitle: str,
        is_mock: bool,
        bars=None,
    ):
        self.score_label.configure(text=f"{value:.0f}")
        apply_role(self.score_label, "text", self.theme)
        self.subtitle_label.configure(text=subtitle)
        self.tag_label.configure(
            text="DEMO DATA" if is_mock else ""
        )

        for widget in self.bars_frame.winfo_children():
            widget.destroy()

        for bar_label, bar_value in (bars or []):
            if bar_value is None:
                continue

            row = ctk.CTkFrame(
                self.bars_frame,
                fg_color="transparent",
            )
            row.pack(fill="x", pady=3)

            # Beschriftung breit genug für "Financial literacy" & Co.
            tag(
                ctk.CTkLabel(
                    row,
                    text=bar_label,
                    anchor="w",
                    width=124,
                    font=ctk.CTkFont("Candara", size=11),
                ),
                "secondary",
            ).pack(side="left")

            # Kleine Wunschbreite, damit der Balken schrumpfen kann und die
            # Prozentzahl rechts nie aus der Kachel geschoben wird.
            bar = tag(
                ctk.CTkProgressBar(row, height=8, width=20),
                "bar",
            )
            bar.pack(
                side="left",
                fill="x",
                expand=True,
                padx=(6, 6),
            )
            bar.set(max(0.0, min(100.0, bar_value)) / 100)

            tag(
                ctk.CTkLabel(
                    row,
                    text=f"{bar_value:.0f}%",
                    width=42,
                    anchor="e",
                    font=ctk.CTkFont("Candara", size=11),
                ),
                "text",
            ).pack(side="left")

        apply_theme_to_tree(self.bars_frame, self.theme)


class HumanDevelopmentDashboard(ctk.CTkFrame):
    def __init__(
        self,
        master,
        data_pfad,
        farbe_hintergrund,
        farbe_sidebar,
        **kwargs,
    ):
        kwargs.setdefault("fg_color", BG_DASHBOARD)
        kwargs.setdefault("corner_radius", 0)
        super().__init__(master, **kwargs)

        self.data_pfad = data_pfad

        self.scroll_bg = lighten_hex_color(
            farbe_hintergrund,
            SCROLL_BACKGROUND_LIGHTEN,
        )

        self.theme = build_theme(
            background=self.scroll_bg,
            panel=BG_PANEL,
            panel_alt=BG_PANEL_ALT,
            accent=farbe_sidebar,
            text=TEXT_PRIMARY,
            muted_text=TEXT_SECONDARY,
        )
        self.accent = self.theme["accent"]

        self._loaded_once = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.overview_frame = tag(
            ctk.CTkScrollableFrame(
                self,
                fg_color=self.scroll_bg,
                corner_radius=0,
            ),
            "background",
        )
        self.overview_frame.grid_columnconfigure(
            0,
            weight=3,
            uniform="hd_top",
        )
        self.overview_frame.grid_columnconfigure(
            1,
            weight=2,
            uniform="hd_top",
        )
        self.overview_frame.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_top_row()
        self._build_pillar_row()
        self._build_progress_row()
        self._build_badges_row()
        self._build_insights_row()

        apply_theme_to_tree(self.overview_frame, self.theme)

        self.overview_frame.grid(
            row=0,
            column=0,
            sticky="nsew",
        )

        self.entry_views = {}
        hd_ordner_getter = (
            lambda: self.data_pfad / "HumanDevelopment_Ordner"
        )

        for key, klasse in _ENTRY_VIEW_KLASSEN.items():
            view = klasse(
                self,
                accent_color=self.accent,
                on_back=self._show_overview,
                on_saved=self.refresh,
                hd_ordner_getter=hd_ordner_getter,
                theme=self.theme,
            )
            self.entry_views[key] = view

    # ------------------------------------------------------------------
    # Theme
    # ------------------------------------------------------------------

    def set_theme(
        self,
        background,
        panel,
        panel_alt,
        accent,
        text,
        muted_text,
        field,
        outline,
        hover,
    ):
        """
        Aktualisiert das Theme der Übersicht, aller Kacheln und aller
        Eingabeformulare. Darf beliebig oft aufgerufen werden.
        """

        # Die Übersicht bleibt dezent heller als der App-Hintergrund.
        new_scroll_bg = lighten_hex_color(
            background,
            SCROLL_BACKGROUND_LIGHTEN,
        )

        self.scroll_bg = new_scroll_bg
        self.theme = build_theme(
            background=new_scroll_bg,
            panel=panel,
            panel_alt=panel_alt,
            accent=accent,
            text=text,
            muted_text=muted_text,
            field=field,
            outline=outline,
            hover=hover,
        )
        theme = self.theme
        self.accent = theme["accent"]

        self.configure(fg_color=background)

        # Übersicht inkl. Header, Panels, Badges, Insights, Sparkline-Canvas.
        apply_theme_to_tree(self.overview_frame, theme)

        # Kacheln haben eigene Logik (dynamische Balken) - mit umfärben.
        for pillar_panel in self.pillar_panels.values():
            pillar_panel.set_theme(theme)

        # Das Radar-Diagramm zeichnet sich selbst (Reihenfolge der
        # Argumente unverändert), bekommt aber kontrastgeprüfte Farben.
        self.radar.set_theme(
            theme["accent"],
            theme["panel"],
            theme["text"],
            theme["muted_text"],
            theme["panel_alt"],
        )

        # Alle Eingabeformulare - auch die gerade nicht sichtbaren.
        for view in self.entry_views.values():
            view.set_theme(theme)

        self._draw_sparkline(self._last_verlauf)

    # ------------------------------------------------------------------
    # Navigation zwischen Übersicht und Eingabeformularen
    # ------------------------------------------------------------------

    def _show_pillar_entry(self, pillar_key):
        self.overview_frame.grid_forget()

        for key, view in self.entry_views.items():
            if key == pillar_key:
                view.refresh_recent_entries()
                view.grid(
                    row=0,
                    column=0,
                    sticky="nsew",
                )
            else:
                view.grid_forget()

    def _show_overview(self):
        for view in self.entry_views.values():
            view.grid_forget()

        self.overview_frame.grid(
            row=0,
            column=0,
            sticky="nsew",
        )
        self.refresh()

    # ------------------------------------------------------------------
    # Layout-Aufbau (Übersicht)
    # ------------------------------------------------------------------

    def _build_header(self):
        header = ctk.CTkFrame(
            self.overview_frame,
            fg_color="transparent",
        )
        header.grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=24,
            pady=(22, 6),
        )

        tag(
            ctk.CTkLabel(
                header,
                text="HUMAN DEVELOPMENT",
                anchor="w",
                font=ctk.CTkFont(
                    "Candara",
                    size=30,
                    weight="bold",
                ),
            ),
            "title",
        ).pack(anchor="w")

        tag(
            ctk.CTkLabel(
                header,
                text="Your personal command center",
                anchor="w",
                font=ctk.CTkFont("Candara", size=14),
            ),
            "subtitle",
        ).pack(anchor="w")

    def _build_top_row(self):
        self.radar_holder = tag(
            ctk.CTkFrame(
                self.overview_frame,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )

        self.radar = RadarChart(
            self.radar_holder,
            pillar_labels=PILLAR_LABELS,
            pillar_icons=PILLAR_ICONS,
            accent_color=self.accent,
            bg_color=self.theme["panel"],
            size=420,
        )
        # Das Radar färbt sich selbst um (siehe set_theme).
        skip_theming(self.radar)

        # Zentriert in seiner Kachel, statt auf die Kachelgröße gestreckt zu
        # werden - ein gestrecktes Canvas verschiebt sonst das Sechseck aus
        # der Mitte.
        self.radar.pack(
            expand=True,
            padx=18,
            pady=18,
        )

        self.today_panel = tag(
            ctk.CTkFrame(
                self.overview_frame,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )

        tag(
            ctk.CTkLabel(
                self.today_panel,
                text="TODAY",
                anchor="w",
                font=ctk.CTkFont(
                    "Candara",
                    size=14,
                    weight="bold",
                ),
            ),
            "secondary",
        ).pack(
            anchor="w",
            padx=18,
            pady=(18, 10),
        )

        self.today_lines_frame = ctk.CTkFrame(
            self.today_panel,
            fg_color="transparent",
        )
        self.today_lines_frame.pack(
            fill="x",
            padx=18,
        )

        self.today_note_label = tag(
            ctk.CTkLabel(
                self.today_panel,
                text="",
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=11),
                wraplength=260,
            ),
            "muted",
        )
        self.today_note_label.pack(
            anchor="w",
            padx=18,
            pady=(10, 18),
        )
        bind_wraplength(
            self.today_note_label,
            self.today_panel,
            padding=36,
            minimum=120,
        )

    def _build_pillar_row(self):
        self.pillar_section = ctk.CTkFrame(
            self.overview_frame,
            fg_color="transparent",
        )

        for col in range(6):
            self.pillar_section.grid_columnconfigure(
                col,
                weight=1,
                uniform="hd_pillar",
            )

        self.pillar_panels = {}
        top_keys = PILLAR_ORDER[:3]
        bottom_keys = PILLAR_ORDER[3:]

        for i, key in enumerate(top_keys):
            panel_widget = PillarPanel(
                self.pillar_section,
                PILLAR_ICONS[key],
                PILLAR_LABELS[key],
                self.accent,
                on_add_entry=lambda k=key: self._show_pillar_entry(k),
                theme=self.theme,
            )
            panel_widget.grid(
                row=0,
                column=i * 2,
                columnspan=2,
                sticky="nsew",
                padx=8,
                pady=(0, 12),
            )
            self.pillar_panels[key] = panel_widget

        for i, key in enumerate(bottom_keys):
            panel_widget = PillarPanel(
                self.pillar_section,
                PILLAR_ICONS[key],
                PILLAR_LABELS[key],
                self.accent,
                on_add_entry=lambda k=key: self._show_pillar_entry(k),
                theme=self.theme,
            )
            panel_widget.grid(
                row=1,
                column=i * 3,
                columnspan=3,
                sticky="nsew",
                padx=8,
                pady=(0, 4),
            )
            self.pillar_panels[key] = panel_widget

    def _build_progress_row(self):
        self._last_verlauf = []

        self.progress_panel = tag(
            ctk.CTkFrame(
                self.overview_frame,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )

        head = ctk.CTkFrame(
            self.progress_panel,
            fg_color="transparent",
        )
        head.pack(
            fill="x",
            padx=20,
            pady=(18, 6),
        )

        tag(
            ctk.CTkLabel(
                head,
                text="YOUR PROGRESS",
                anchor="w",
                font=ctk.CTkFont(
                    "Candara",
                    size=14,
                    weight="bold",
                ),
            ),
            "secondary",
        ).pack(side="left")

        body = ctk.CTkFrame(
            self.progress_panel,
            fg_color="transparent",
        )
        body.pack(
            fill="x",
            padx=20,
            pady=(0, 18),
        )
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=2)

        self.progress_deltas_label = tag(
            ctk.CTkLabel(
                body,
                text="",
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont("Candara", size=13),
            ),
            "text",
        )
        self.progress_deltas_label.grid(
            row=0,
            column=0,
            sticky="w",
        )

        self.sparkline_canvas = tag(
            tk.Canvas(
                body,
                height=64,
                bg=self.theme["panel"],
                highlightthickness=0,
                bd=0,
            ),
            "panel",
        )
        self.sparkline_canvas.grid(
            row=0,
            column=1,
            sticky="ew",
            padx=(20, 0),
        )
        self.sparkline_canvas.bind(
            "<Configure>",
            lambda e: self._draw_sparkline(self._last_verlauf),
        )

    def _build_badges_row(self):
        self.badges_row = ctk.CTkFrame(
            self.overview_frame,
            fg_color="transparent",
        )
        self.badges_row.grid_columnconfigure(
            0,
            weight=1,
            uniform="hd_badges",
        )
        self.badges_row.grid_columnconfigure(
            1,
            weight=1,
            uniform="hd_badges",
        )

        self.strongest_panel = self._build_badge_panel(
            "🔥",
            "STRONGEST",
        )
        self.strongest_panel.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=(0, 8),
        )

        self.potential_panel = self._build_badge_panel(
            "⚡",
            "BIGGEST POTENTIAL",
        )
        self.potential_panel.grid(
            row=0,
            column=1,
            sticky="nsew",
            padx=(8, 0),
        )

    def _build_badge_panel(self, icon, title):
        panel_widget = tag(
            ctk.CTkFrame(
                self.badges_row,
                corner_radius=16,
                fg_color=self.theme["panel_alt"],
            ),
            "panel_alt",
        )

        tag(
            ctk.CTkLabel(
                panel_widget,
                text=f"{icon}  {title}",
                anchor="w",
                font=ctk.CTkFont(
                    "Candara",
                    size=12,
                    weight="bold",
                ),
            ),
            "secondary",
        ).pack(
            anchor="w",
            padx=18,
            pady=(14, 2),
        )

        value_label = tag(
            ctk.CTkLabel(
                panel_widget,
                text="—",
                anchor="w",
                justify="left",
                height=0,
                font=ctk.CTkFont(
                    "Candara",
                    size=20,
                    weight="bold",
                ),
                wraplength=300,
            ),
            "text",
        )
        value_label.pack(
            anchor="w",
            padx=18,
            pady=(0, 14),
        )
        bind_wraplength(value_label, panel_widget, padding=36, minimum=120)
        panel_widget.value_label = value_label

        return panel_widget

    def _build_insights_row(self):
        self.insights_panel = tag(
            ctk.CTkFrame(
                self.overview_frame,
                corner_radius=20,
                fg_color=self.theme["panel"],
            ),
            "panel",
        )

        tag(
            ctk.CTkLabel(
                self.insights_panel,
                text="INSIGHTS",
                anchor="w",
                font=ctk.CTkFont(
                    "Candara",
                    size=14,
                    weight="bold",
                ),
            ),
            "secondary",
        ).pack(
            anchor="w",
            padx=20,
            pady=(18, 8),
        )

        self.insights_list_frame = ctk.CTkFrame(
            self.insights_panel,
            fg_color="transparent",
        )
        self.insights_list_frame.pack(
            fill="x",
            padx=20,
            pady=(0, 18),
        )

        # Genau EIN Handler für alle (laufend neu erzeugten) Insight-Labels.
        self.insights_list_frame.bind(
            "<Configure>",
            lambda e: self._update_insight_wrap(),
            add="+",
        )

    # ------------------------------------------------------------------
    # Daten laden + anzeigen
    # ------------------------------------------------------------------

    def refresh(self):
        data = data_store.load_dashboard_data(self.data_pfad)
        overall = data.overall
        confident = overall_has_enough_data(overall)

        self._update_today(data)
        self._update_pillars(data.pillars)
        self._update_progress(data)
        self._update_badges(overall)
        self._update_insights(data, overall)

        self.radar.animate_to(
            {
                key: pillar.value
                for key, pillar in data.pillars.items()
            },
            is_mock={
                key: pillar.is_mock
                for key, pillar in data.pillars.items()
            },
            has_data={
                key: pillar.has_data
                for key, pillar in data.pillars.items()
            },
            overall_value=overall.value if confident else None,
            overall_includes_mock=(
                overall.includes_mock if confident else False
            ),
            change_month=(
                data.change_month if confident else None
            ),
        )

        self._reveal_staggered()

    def _update_today(self, data):
        for widget in self.today_lines_frame.winfo_children():
            widget.destroy()

        zeilen = [
            (f"{data.today['faellig_heute']}", "tasks due today"),
            (f"{data.today['aktive_gesamt']}", "active tasks total"),
            (
                f"{data.today['erledigt_gesamt']}",
                "tasks completed (all-time)",
            ),
        ]

        for wert, label in zeilen:
            row = ctk.CTkFrame(
                self.today_lines_frame,
                fg_color="transparent",
            )
            row.pack(fill="x", pady=4)

            # Breit genug für drei- bis vierstellige Zahlen (vorher 32 px).
            tag(
                ctk.CTkLabel(
                    row,
                    text=wert,
                    width=52,
                    anchor="w",
                    font=ctk.CTkFont(
                        "Candara",
                        size=18,
                        weight="bold",
                    ),
                ),
                "text",
            ).pack(side="left")

            tag(
                ctk.CTkLabel(
                    row,
                    text=label,
                    anchor="w",
                    font=ctk.CTkFont("Candara", size=12),
                ),
                "secondary",
            ).pack(side="left", padx=(6, 0))

        apply_theme_to_tree(self.today_lines_frame, self.theme)

        self.today_note_label.configure(
            text=(
                "Training, habits and learning will show up here too, "
                "once those areas are connected to the dashboard."
            )
        )

    def _update_pillars(self, pillars):
        sleep = pillars["sleep"]

        if sleep.has_data:
            n = sleep.detail.get("anzahl_eintraege", 0)
            subtitle = (
                f"{sleep.detail.get('duration_label', '')} avg · "
                f"{n} entries (14 days)"
            ).strip()

            self.pillar_panels["sleep"].set_value(
                sleep.value,
                subtitle=subtitle,
                is_mock=False,
                bars=[
                    ("Duration", sleep.detail.get("duration_pct")),
                    ("Quality", sleep.detail.get("quality_pct")),
                    (
                        "Consistency",
                        sleep.detail.get("consistency_pct"),
                    ),
                ],
            )
        else:
            self.pillar_panels["sleep"].set_empty(
                "Not enough data yet — log your sleep to get started."
            )

        academic = pillars["academic"]

        if academic.has_data:
            n = academic.detail.get("anzahl_lernplaene", 0)
            n_noten = academic.detail.get("anzahl_noten", 0)
            coverage_pct = round(academic.confidence * 100)
            bildungsstufe = academic.detail.get("bildungsstufe")

            teile = [
                f"{n_noten} grade(s)",
                f"{n} learning plan(s)",
            ]
            if bildungsstufe:
                teile.append(bildungsstufe)
            teile.append(f"Coverage: {coverage_pct}%")

            self.pillar_panels["academic"].set_value(
                academic.value,
                subtitle=" · ".join(teile),
                is_mock=False,
                bars=[
                    ("Grades", academic.detail.get("grade_score")),
                    (
                        "Understanding",
                        academic.detail.get("verstaendnis_score"),
                    ),
                    (
                        "Learning plans",
                        academic.detail.get("lernplan_score"),
                    ),
                ],
            )
        else:
            self.pillar_panels["academic"].set_empty(
                "Not enough data yet — log a grade or add a learning plan."
            )

        development = pillars["development"]

        if development.has_data:
            n_hobbys = development.detail.get("anzahl_hobbys", 0)
            n_manuell = development.detail.get("manuelle_eintraege", 0)
            coverage_pct = round(development.confidence * 100)

            subtitle = (
                f"{n_hobbys} hobby/ies · {n_manuell} logged activities · "
                f"Coverage: {coverage_pct}%"
            )

            self.pillar_panels["development"].set_value(
                development.value,
                subtitle=subtitle,
                is_mock=False,
                bars=[
                    (
                        self._trend_label(
                            "Physical",
                            development.detail.get("physical_trend"),
                        ),
                        development.detail.get("physical_score"),
                    ),
                    (
                        self._trend_label(
                            "Mental",
                            development.detail.get("mental_trend"),
                        ),
                        development.detail.get("mental_score"),
                    ),
                    (
                        self._trend_label(
                            "Personal",
                            development.detail.get("personal_trend"),
                        ),
                        development.detail.get("personal_score"),
                    ),
                ],
            )
        else:
            self.pillar_panels["development"].set_empty(
                "Not enough data yet — log an activity to get started."
            )

        social = pillars["social"]

        if social.has_data:
            n = social.detail.get("anzahl_eintraege", 0)
            anzahl_freunde = social.detail.get("anzahl_freunde")
            teile = [f"{n} entries (30 days)"]

            if anzahl_freunde is not None:
                teile.append(f"{anzahl_freunde} close friends")

            faehigkeiten = social.detail.get("geuebte_faehigkeiten") or []
            if faehigkeiten:
                teile.append(
                    "practiced: "
                    + ", ".join(faehigkeiten[:2])
                    + ("…" if len(faehigkeiten) > 2 else "")
                )

            self.pillar_panels["social"].set_value(
                social.value,
                subtitle=" · ".join(teile),
                is_mock=False,
                bars=[
                    ("Family", social.detail.get("family")),
                    (
                        "Friends",
                        social.detail.get("friends_quality"),
                    ),
                    (
                        "Social skills",
                        social.detail.get("social_skills"),
                    ),
                ],
            )
        else:
            self.pillar_panels["social"].set_empty(
                "Not enough data yet — log some social time."
            )

        finance = pillars["finance"]

        if finance.has_data:
            n = finance.detail.get("anzahl_eintraege", 0)
            kontostand = finance.detail.get("letzter_kontostand")
            teile = [f"{n} entries tracked"]

            if kontostand is not None:
                teile.append(f"last balance: {kontostand} €")

            self.pillar_panels["finance"].set_value(
                finance.value,
                subtitle=" · ".join(teile),
                is_mock=False,
                bars=[
                    (
                        "Tracking",
                        finance.detail.get("tracking_score"),
                    ),
                    (
                        "Income quality",
                        finance.detail.get("income_quality_score"),
                    ),
                    (
                        "Financial literacy",
                        finance.detail.get("literacy_score"),
                    ),
                ],
            )
        else:
            self.pillar_panels["finance"].set_empty(
                "Not tracked yet — add your first entry."
            )

    def _update_progress(self, data):
        teile = []

        if data.change_week is not None:
            teile.append(f"This week: {data.change_week:+.1f}")

        if data.change_month is not None:
            teile.append(f"This month: {data.change_month:+.1f}")

        if not teile:
            teile.append(
                "Come back tomorrow to start seeing your trend."
            )

        self.progress_deltas_label.configure(
            text="\n".join(teile)
        )

        self._last_verlauf = data.verlauf
        self._draw_sparkline(data.verlauf)

    def _draw_sparkline(self, verlauf):
        canvas = self.sparkline_canvas
        canvas.delete("all")

        werte = [
            eintrag["wert"]
            for eintrag in verlauf
            if isinstance(eintrag.get("wert"), (int, float))
        ]

        canvas.update_idletasks()
        width = max(200, canvas.winfo_width())
        height = 64

        if len(werte) < 2:
            # width= lässt den Hinweistext umbrechen statt abzuschneiden.
            canvas.create_text(
                10,
                height // 2,
                anchor="w",
                width=width - 20,
                fill=self.theme["muted_text"],
                font=("Candara", 11),
                text=(
                    "Your trend line will appear after a few days of data."
                ),
            )
            return

        lo, hi = min(werte), max(werte)
        spanne = (hi - lo) or 1
        n = len(werte)
        punkte = []

        for i, wert in enumerate(werte):
            x = 8 + (width - 16) * (i / (n - 1))
            y = height - 8 - (height - 16) * (
                (wert - lo) / spanne
            )
            punkte.extend([x, y])

        canvas.create_line(
            *punkte,
            fill=self.accent,
            width=2,
            smooth=True,
        )

        for i in range(0, len(punkte), 2):
            canvas.create_oval(
                punkte[i] - 2,
                punkte[i + 1] - 2,
                punkte[i] + 2,
                punkte[i + 1] + 2,
                fill=self.accent,
                outline="",
            )

    def _update_badges(self, overall):
        if overall.strongest:
            pillar = overall.pillars[overall.strongest]
            self.strongest_panel.value_label.configure(
                text=(
                    f"{PILLAR_LABELS[overall.strongest]} — "
                    f"{pillar.value:.0f}/100"
                )
            )
        else:
            self.strongest_panel.value_label.configure(
                text="Add more data to see this"
            )

        if overall.most_potential:
            pillar = overall.pillars[overall.most_potential]
            self.potential_panel.value_label.configure(
                text=(
                    f"{PILLAR_LABELS[overall.most_potential]} — "
                    f"{pillar.value:.0f}/100"
                )
            )
        else:
            self.potential_panel.value_label.configure(
                text="Add more data to see this"
            )

    @staticmethod
    def _trend_label(basis_label, trend_wert):
        """Hängt einen kleinen Trend-Pfeil an ein Bar-Label an."""
        if trend_wert is None:
            return basis_label

        if trend_wert > 2:
            return f"{basis_label} ↑"

        if trend_wert < -2:
            return f"{basis_label} ↓"

        return basis_label

    def _insight_wrap_width(self):
        return max(200, self.insights_list_frame.winfo_width() - 24)

    def _update_insight_wrap(self):
        """Passt den Zeilenumbruch aller Insight-Labels an die Breite an."""
        wrap = self._insight_wrap_width()

        for widget in self.insights_list_frame.winfo_children():
            if isinstance(widget, ctk.CTkLabel):
                if getattr(widget, "_dl_wrap", None) != wrap:
                    widget._dl_wrap = wrap
                    try:
                        widget.configure(wraplength=wrap)
                    except tk.TclError:
                        pass

    def _update_insights(self, data, overall):
        for widget in self.insights_list_frame.winfo_children():
            widget.destroy()

        for insight in self._generate_insights(data, overall):
            tag(
                ctk.CTkLabel(
                    self.insights_list_frame,
                    text=f"•  {insight}",
                    anchor="w",
                    justify="left",
                    height=0,
                    font=ctk.CTkFont("Candara", size=13),
                    wraplength=self._insight_wrap_width(),
                ),
                "text",
            ).pack(anchor="w", pady=4)

        apply_theme_to_tree(self.insights_list_frame, self.theme)

    @staticmethod
    def _generate_insights(data, overall):
        insights = []

        if data.change_month is not None:
            richtung = (
                "increased"
                if data.change_month >= 0
                else "decreased"
            )
            insights.append(
                f"Your overall score {richtung} by "
                f"{abs(data.change_month):.1f} points this month."
            )

        academic = data.pillars.get("academic")
        if academic and academic.has_data:
            n = academic.detail.get("anzahl_noten", 0)
            if n:
                insights.append(
                    f"Academic is based on {n} logged grade(s) so far."
                )

        development = data.pillars.get("development")
        if development and development.has_data:
            sub = {
                "Physical": development.detail.get("physical_score"),
                "Mental": development.detail.get("mental_score"),
                "Personal": development.detail.get("personal_score"),
            }
            vorhanden = {
                key: value
                for key, value in sub.items()
                if value is not None
            }

            if len(vorhanden) >= 2:
                bester = max(
                    vorhanden,
                    key=vorhanden.get,
                )
                insights.append(
                    f"Within Development, {bester} is currently "
                    "your strongest sub-area."
                )
            elif len(vorhanden) == 1:
                (nur,) = vorhanden
                insights.append(
                    f"Development so far is entirely from {nur} "
                    "activities — try mixing in others."
                )

        social = data.pillars.get("social")
        if (
            social
            and social.has_data
            and social.detail.get("anzahl_freunde") is None
        ):
            insights.append(
                "Add your close-friends count on the Social page "
                "for a fuller picture (totally optional)."
            )

        finance = data.pillars.get("finance")
        if finance and not finance.has_data:
            insights.append(
                "Finance isn't tracked yet — add your first entry "
                "to include it."
            )
        elif (
            finance
            and finance.has_data
            and finance.detail.get("literacy_score") is None
        ):
            insights.append(
                "Set your financial literacy self-check on the "
                "Finance page to sharpen that score."
            )

        if not insights:
            insights.append(
                "Keep using DLive — insights get sharper as more data comes in."
            )

        return insights

    # ------------------------------------------------------------------
    # Entrance-Animation
    # ------------------------------------------------------------------

    def _reveal_staggered(self):
        sections = [
            (
                self.radar_holder,
                dict(
                    row=1,
                    column=0,
                    sticky="nsew",
                    padx=(24, 12),
                    pady=12,
                ),
            ),
            (
                self.today_panel,
                dict(
                    row=1,
                    column=1,
                    sticky="nsew",
                    padx=(12, 24),
                    pady=12,
                ),
            ),
            (
                self.pillar_section,
                dict(
                    row=2,
                    column=0,
                    columnspan=2,
                    sticky="ew",
                    padx=24,
                    pady=(0, 4),
                ),
            ),
            (
                self.progress_panel,
                dict(
                    row=3,
                    column=0,
                    columnspan=2,
                    sticky="ew",
                    padx=24,
                    pady=12,
                ),
            ),
            (
                self.badges_row,
                dict(
                    row=4,
                    column=0,
                    columnspan=2,
                    sticky="ew",
                    padx=24,
                    pady=(0, 12),
                ),
            ),
            (
                self.insights_panel,
                dict(
                    row=5,
                    column=0,
                    columnspan=2,
                    sticky="ew",
                    padx=24,
                    pady=(0, 22),
                ),
            ),
        ]

        if self._loaded_once:
            for widget, grid_kwargs in sections:
                widget.grid(**grid_kwargs)
            return

        def zeige(index=0):
            if index >= len(sections):
                self._loaded_once = True
                return

            widget, grid_kwargs = sections[index]
            widget.grid(**grid_kwargs)
            self.after(90, lambda: zeige(index + 1))

        zeige()