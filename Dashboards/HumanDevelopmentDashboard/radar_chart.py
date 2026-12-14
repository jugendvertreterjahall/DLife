"""
Radar-/Pentagon-Chart für das Human Development Dashboard (Abschnitt 5+6).

Reines Anzeige-Widget: bekommt fertige 0-100-Werte übergeben und berechnet
inhaltlich nichts selbst (Abschnitt 32 - UI und Berechnung sind getrennt).

Tkinter kennt kein echtes Alpha auf dem Canvas, deshalb wird für die
"Glow"-Optik weiter unten mit `_blend()` manuell zwischen Akzent- und
Hintergrundfarbe gemischt, statt mit echter Transparenz zu arbeiten.
"""

import math
import tkinter as tk

import customtkinter as ctk

from ui import theme as ui_theme


class RadarChart(ctk.CTkFrame):
    ACHSEN = ["sleep", "academic", "development", "finance", "social"]
    WINKEL_OFFSET = -90  # 0° würde nach rechts zeigen, wir starten oben

    def __init__(
        self,
        master,
        pillar_labels: dict,
        pillar_icons: dict,
        accent_color: str = "#56c15f",
        bg_color: str = "#0e1a10",
        size: int = 460,
        **kwargs,
    ):
        super().__init__(master, fg_color="transparent", **kwargs)

        self.pillar_labels = pillar_labels
        self.pillar_icons = pillar_icons
        self.accent_color = accent_color
        self.bg_color = bg_color
        self.text_color = "#f2fff4"
        self.muted_text_color = "#b7d9bb"
        self.axis_text_color = "#dff5e2"
        self.size = size
        self.center = size / 2
        self.max_radius = size * 0.34

        self._current_values = {a: 0.0 for a in self.ACHSEN}
        self._target_values = {a: 0.0 for a in self.ACHSEN}
        self._is_mock = {a: False for a in self.ACHSEN}
        self._has_data = {a: True for a in self.ACHSEN}
        self._anim_start = dict(self._current_values)
        self._anim_step = 0
        self._anim_steps = 1
        self._animation_job = None
        self._final_overall = None
        self._final_change_month = None

        self.canvas = tk.Canvas(
            self, width=size, height=size,
            bg=bg_color, highlightthickness=0, bd=0,
        )
        self.canvas.pack(expand=True, fill="both")
        self.canvas.bind("<Configure>", self._on_resize)

        self.score_sub_label = ctk.CTkLabel(
            self, text="HUMAN DEVELOPMENT",
            font=ctk.CTkFont("Candara", size=12, weight="bold"),
            text_color=self.accent_color, fg_color="transparent",
        )
        self.score_label = ctk.CTkLabel(
            self, text="—",
            font=ctk.CTkFont("Candara", size=46, weight="bold"),
            text_color=self.text_color, fg_color="transparent",
        )
        self.score_mock_label = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont("Candara", size=10),
            text_color="#f4d35e", fg_color="transparent",
        )
        self.trend_label = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont("Candara", size=13),
            text_color=self.muted_text_color, fg_color="transparent",
        )

        self.tooltip = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont("Candara", size=12),
            fg_color="#132a17", text_color=self.text_color, corner_radius=8,
            justify="left",
        )

        self._draw_static()
        self._draw_data_shape()
        self._place_center_labels()

    # ------------------------------------------------------------------
    # Geometrie
    # ------------------------------------------------------------------

    def _vertex(self, achse_index: int, radius: float):
        winkel_grad = self.WINKEL_OFFSET + achse_index * (360 / len(self.ACHSEN))
        winkel_rad = math.radians(winkel_grad)
        x = self.center + radius * math.cos(winkel_rad)
        y = self.center + radius * math.sin(winkel_rad)
        return x, y

    @staticmethod
    def _label_anchor(index: int) -> str:
        return {0: "s", 1: "w", 2: "w", 3: "e", 4: "e"}.get(index, "center")

    # ------------------------------------------------------------------
    # Farben (manuelles Alpha-Blending, siehe Modul-Docstring)
    # ------------------------------------------------------------------

    @staticmethod
    def _hex_to_rgb(hex_color: str):
        hex_color = hex_color.lstrip("#")
        return tuple(int(hex_color[i:i + 2], 16) for i in (0, 2, 4))

    @staticmethod
    def _blend(fg_hex: str, bg_hex: str, alpha: float) -> str:
        fg = RadarChart._hex_to_rgb(fg_hex)
        bg = RadarChart._hex_to_rgb(bg_hex)
        mixed = tuple(round(bg[i] + (fg[i] - bg[i]) * alpha) for i in range(3))
        return "#%02x%02x%02x" % mixed

    # ------------------------------------------------------------------
    # Zeichnen
    # ------------------------------------------------------------------

    def _draw_static(self):
        c = self.canvas
        c.delete("static")

        ring_anzahl = 4
        for i in range(1, ring_anzahl + 1):
            radius = self.max_radius * (i / ring_anzahl)
            punkte = []
            for a in range(len(self.ACHSEN)):
                x, y = self._vertex(a, radius)
                punkte.extend([x, y])
            farbe = self._blend(self.accent_color, self.bg_color, 0.10 + 0.03 * i)
            c.create_polygon(*punkte, outline=farbe, fill="", width=1, tags="static")

        for a, achse in enumerate(self.ACHSEN):
            x, y = self._vertex(a, self.max_radius)
            c.create_line(
                self.center, self.center, x, y,
                fill=self._blend(self.accent_color, self.bg_color, 0.22),
                width=1, tags="static",
            )

            lx, ly = self._vertex(a, self.max_radius * 1.24)
            label = f"{self.pillar_icons.get(achse, '')}  {self.pillar_labels.get(achse, achse).upper()}"
            c.create_text(
                lx, ly, text=label, fill=self.axis_text_color,
                font=("Candara", 13, "bold"),
                anchor=self._label_anchor(a),
                tags=("static", f"label_{achse}"),
            )

    def _draw_data_shape(self):
        c = self.canvas
        c.delete("data")

        punkte = []
        for a, achse in enumerate(self.ACHSEN):
            wert = max(0.0, min(100.0, self._current_values[achse]))
            radius = self.max_radius * (wert / 100)
            x, y = self._vertex(a, radius)
            punkte.extend([x, y])

        for breite, alpha in ((9, 0.10), (6, 0.18), (3, 0.32)):
            farbe = self._blend(self.accent_color, self.bg_color, alpha)
            c.create_polygon(*punkte, outline=farbe, fill="", width=breite,
                              joinstyle="round", tags="data")

        fuellfarbe = self._blend(self.accent_color, self.bg_color, 0.22)
        c.create_polygon(*punkte, outline=self.accent_color, fill=fuellfarbe,
                          width=2, joinstyle="round", tags="data")

        for a, achse in enumerate(self.ACHSEN):
            wert = max(0.0, min(100.0, self._current_values[achse]))
            radius = self.max_radius * (wert / 100)
            x, y = self._vertex(a, radius)

            if not self._has_data[achse]:
                farbe = "#7b9880"
            elif self._is_mock[achse]:
                farbe = "#f4d35e"
            else:
                farbe = self.accent_color

            dot = c.create_oval(
                x - 5, y - 5, x + 5, y + 5,
                fill=farbe, outline=self.bg_color, width=1,
                tags=("data", f"punkt_{achse}"),
            )
            c.tag_bind(dot, "<Enter>", lambda e, a=achse: self._show_tooltip(a, e))
            c.tag_bind(dot, "<Leave>", lambda e: self._hide_tooltip())

    def _place_center_labels(self):
        self.score_sub_label.place(relx=0.5, rely=0.5, anchor="center", x=0, y=-38)
        self.score_label.place(relx=0.5, rely=0.5, anchor="center", x=0, y=2)
        self.score_mock_label.place(relx=0.5, rely=0.5, anchor="center", x=0, y=34)
        self.trend_label.place(relx=0.5, rely=0.5, anchor="center", x=0, y=54)

    # ------------------------------------------------------------------
    # Tooltip
    # ------------------------------------------------------------------

    def _show_tooltip(self, achse, event):
        label = self.pillar_labels.get(achse, achse)
        if not self._has_data.get(achse, True):
            text = f"{label}\nNot enough data yet"
        else:
            wert = self._target_values.get(achse, 0.0)
            suffix = "  (demo data)" if self._is_mock.get(achse) else ""
            text = f"{label}\n{wert:.0f} / 100{suffix}"
        self.tooltip.configure(text=text)
        self.tooltip.place(x=event.x + 16, y=event.y - 10)
        self.tooltip.lift()

    def _hide_tooltip(self):
        self.tooltip.place_forget()

    # ------------------------------------------------------------------
    # Resize (Abschnitt 29 - Responsive Design)
    # ------------------------------------------------------------------

    def _on_resize(self, event):
        new_size = min(event.width, event.height)
        if new_size < 220 or abs(new_size - self.size) < 12:
            return
        self.size = new_size
        self.center = new_size / 2
        self.max_radius = new_size * 0.34
        self._draw_static()
        self._draw_data_shape()

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------

    def set_theme(self, accent_color, bg_color, text_color, muted_text_color, tooltip_color):
        self.accent_color = accent_color
        self.bg_color = bg_color
        self.text_color = text_color
        self.muted_text_color = muted_text_color
        self.axis_text_color = muted_text_color

        self.canvas.configure(bg=bg_color)
        # Akzent als Schrift nur, wenn lesbar (E37 F1: vorher z. B. 4,4:1 auf hellem Lila)
        # Die Beschriftung liegt über der Zeichenfläche, ihr Kasten zeigt aber die Fläche des Rahmens – auf beiden lesbar.
        grund_rahmen = ui_theme.effektiver_hintergrund(self) or bg_color
        self.score_sub_label.configure(text_color=ui_theme.lesbar_auf(accent_color, bg_color, grund_rahmen))
        self.score_label.configure(text_color=text_color)
        self.trend_label.configure(text_color=muted_text_color)
        self.tooltip.configure(fg_color=tooltip_color, text_color=text_color)
        self._draw_static()
        self._draw_data_shape()

    def animate_to(
        self,
        values,
        is_mock=None,
        has_data=None,
        overall_value=None,
        overall_includes_mock=False,
        change_month=None,
        steps=26,
    ):
        for achse in self.ACHSEN:
            wert = values.get(achse)
            if has_data is not None:
                self._has_data[achse] = has_data.get(achse, wert is not None)
            else:
                self._has_data[achse] = wert is not None
            self._target_values[achse] = wert if wert is not None else 0.0
            if is_mock:
                self._is_mock[achse] = is_mock.get(achse, False)

        if self._animation_job is not None:
            self.after_cancel(self._animation_job)

        self._anim_start = dict(self._current_values)
        self._anim_step = 0
        self._anim_steps = max(1, steps)
        self._final_overall = overall_value
        self._final_change_month = change_month
        self.score_mock_label.configure(
            text="includes demo data" if overall_includes_mock else ""
        )
        self._animate_step()

    @staticmethod
    def _ease_out_cubic(t: float) -> float:
        return 1 - (1 - t) ** 3

    def _animate_step(self):
        self._anim_step += 1
        t = min(1.0, self._anim_step / self._anim_steps)
        eased = self._ease_out_cubic(t)

        for achse in self.ACHSEN:
            start = self._anim_start[achse]
            ziel = self._target_values[achse]
            self._current_values[achse] = start + (ziel - start) * eased

        self._draw_data_shape()

        if self._final_overall is not None:
            self.score_label.configure(text=f"{eased * self._final_overall:.1f}")

        if t < 1.0:
            self._animation_job = self.after(16, self._animate_step)
            return

        self._animation_job = None
        if self._final_overall is not None:
            self.score_label.configure(text=f"{self._final_overall:.1f}")
            if self._final_change_month is not None:
                zeichen = "↑" if self._final_change_month >= 0 else "↓"
                self.trend_label.configure(
                    text=f"{zeichen} {abs(self._final_change_month):.1f} this month"
                )
            else:
                self.trend_label.configure(text="")
        else:
            self.score_label.configure(text="—")
            self.trend_label.configure(text="Not enough data yet")
