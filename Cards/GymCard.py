"""GymCard – zeigt Trainingsplanname, Muskelgruppen, nächstes & letztes Training."""

import customtkinter as ctk
from Cards.WidgetCard import WidgetCard


class GymCard(WidgetCard):
    def __init__(self, master, trainingsplanname: str, muskelgruppen: str = "",
                 naechster_trainingstag: str = "", zuletzt_trainiert: str = "", **kwargs):
        self.trainingsplanname = trainingsplanname
        self.muskelgruppen = muskelgruppen
        self.naechster_trainingstag = naechster_trainingstag
        self.zuletzt_trainiert = zuletzt_trainiert
        super().__init__(master, **kwargs)

    @property
    def titel(self) -> str:
        return self.trainingsplanname

    @property
    def beschreibung(self) -> str:
        return self.muskelgruppen

    def _zusatzinhalt_erstellen(self, content_frame):
        naechstes_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Nächstes Training: {self.naechster_trainingstag or '–'}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        naechstes_label.grid(row=0, column=0, sticky="ew", pady=2)

        zuletzt_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Zuletzt trainiert: {self.zuletzt_trainiert or '–'}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        zuletzt_label.grid(row=1, column=0, sticky="ew", pady=2)

    def to_dict(self) -> dict:
        return {
            "typ": "gym",
            "id": self.id,
            "trainingsplanname": self.trainingsplanname,
            "muskelgruppen": self.muskelgruppen,
            "naechster_trainingstag": self.naechster_trainingstag,
            "zuletzt_trainiert": self.zuletzt_trainiert,
        }

    @classmethod
    def from_dict(cls, master, daten: dict, **kwargs):
        return cls(
            master,
            trainingsplanname=daten.get("trainingsplanname", "Ohne Namen"),
            muskelgruppen=daten.get("muskelgruppen", ""),
            naechster_trainingstag=daten.get("naechster_trainingstag", ""),
            zuletzt_trainiert=daten.get("zuletzt_trainiert", ""),
            karten_id=daten.get("id"),
            **kwargs,
        )
