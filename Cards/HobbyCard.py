import customtkinter as ctk
from .WidgetCard import WidgetCard


class HobbyCard(WidgetCard):
    def __init__(self, master, hobbyname: str, definition: str = "",
                 ziele: str = "", warum_begonnen: str = "",
                 notizen: str = "", training_log: list = None, **kwargs):
        # Eigene Attribute VOR super().__init__(), da die Basisklasse beim
        # Aufbau bereits _zusatzinhalt_erstellen() aufruft und dafür diese
        # Werte schon braucht.
        self.hobbyname = hobbyname
        self.definition = definition
        self.ziele = ziele
        self.warum_begonnen = warum_begonnen
        self.notizen = notizen
        self.training_log = training_log if training_log is not None else []
        super().__init__(master, **kwargs)

    @property
    def titel(self) -> str:
        return self.hobbyname

    @property
    def beschreibung(self) -> str:
        return self.definition

    def _zusatzinhalt_erstellen(self, content_frame):
        ziel_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Ziel: {self.ziele}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        ziel_label.grid(row=0, column=0, sticky="ew", pady=2)

        warum_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Warum: {self.warum_begonnen}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        warum_label.grid(row=1, column=0, sticky="ew", pady=2)

    def to_dict(self) -> dict:
        return {
            "typ": "hobby",
            "id": self.id,
            "hobbyname": self.hobbyname,
            "definition": self.definition,
            "ziele": self.ziele,
            "warum_begonnen": self.warum_begonnen,
            "training_log": self.training_log,
            "notizen": self.notizen,
        }

    @classmethod
    def from_dict(cls, master, daten: dict, **kwargs):
        return cls(
            master,
            hobbyname=daten.get("hobbyname", "Ohne Namen"),
            definition=daten.get("definition", ""),
            ziele=daten.get("ziele", ""),
            warum_begonnen=daten.get("warum_begonnen", ""),
            notizen=daten.get("notizen", ""),
            training_log=daten.get("training_log", []),
            karten_id=daten.get("id"),
            **kwargs,
        )