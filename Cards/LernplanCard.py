"""LernplanCard zeigt Lernplanname, aktuelles Fach, Thema und Fortschritt (%)."""

import customtkinter as ctk
from Cards.WidgetCard import WidgetCard


class LernplanCard(WidgetCard):
    def __init__(self, master, lernplanname: str, aktuelles_fach: str = "",
                 aktuelles_thema: str = "", fortschritt_prozent: float = 0, **kwargs):
        self.lernplanname = lernplanname
        self.aktuelles_fach = aktuelles_fach
        self.aktuelles_thema = aktuelles_thema
        self.fortschritt_prozent = fortschritt_prozent
        self.schritte = []
        self.notizen = ""   # 11.12.2026: fehlte - Oeffnen brach ab, Notizen gingen beim Neustart verloren
        self.module = []    # 12.12.2026 (E37 F3): Gliederung importierter Pläne (Ziele, Voraussetzungen, Zeitraum)
        super().__init__(master, **kwargs)

    @property
    def titel(self) -> str:
        return self.lernplanname

    @property
    def beschreibung(self) -> str:
        return self.aktuelles_fach

    def fortschritt_neu_berechnen(self) -> None:
        anzahl = len(self.schritte)
        erledigt = sum(bool(schritt.get("erledigt")) for schritt in self.schritte)
        self.fortschritt_prozent = round(erledigt * 100 / anzahl) if anzahl else 0

    def _zusatzinhalt_erstellen(self, content_frame):
        thema_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Thema: {self.aktuelles_thema}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        thema_label.grid(row=0, column=0, sticky="ew", pady=(2, 8))

        fortschritt_frame = ctk.CTkFrame(content_frame, fg_color="transparent")
        fortschritt_frame.grid(row=1, column=0, sticky="ew")
        fortschritt_frame.grid_columnconfigure(0, weight=1)

        anteil = max(0, min(100, self.fortschritt_prozent)) / 100
        balken = ctk.CTkProgressBar(fortschritt_frame)
        balken.set(anteil)
        balken.grid(row=0, column=0, sticky="ew")

        prozent_label = ctk.CTkLabel(
            fortschritt_frame, text=f"{self.fortschritt_prozent:.0f}%",
            font=ctk.CTkFont("Candara", size=12, weight="bold"), text_color=self.FARBE_TEXT,
        )
        prozent_label.grid(row=0, column=1, padx=(8, 0))

    def to_dict(self) -> dict:
        return {
            "typ": "lernplan",
            "id": self.id,
            "lernplanname": self.lernplanname,
            "aktuelles_fach": self.aktuelles_fach,
            "aktuelles_thema": self.aktuelles_thema,
            "fortschritt_prozent": self.fortschritt_prozent,
            "schritte": self.schritte,
            "notizen": getattr(self, "notizen", "") or "",
            "module": getattr(self, "module", []) or [],
        }

    @classmethod
    def from_dict(cls, master, daten: dict, **kwargs):
        card = cls(
            master,
            lernplanname=daten.get("lernplanname", "Ohne Namen"),
            aktuelles_fach=daten.get("aktuelles_fach", ""),
            aktuelles_thema=daten.get("aktuelles_thema", ""),
            fortschritt_prozent=daten.get("fortschritt_prozent", 0),
            karten_id=daten.get("id"),
            **kwargs,
        )
        card.schritte = daten.get("schritte", [])
        card.notizen = daten.get("notizen", "") or ""
        card.module = daten.get("module", []) or []
        return card