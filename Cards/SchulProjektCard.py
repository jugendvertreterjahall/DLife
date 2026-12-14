import customtkinter as ctk
from Cards.WidgetCard import WidgetCard

class SchulProjektCard(WidgetCard):
    def __init__(self, master, projektname: str, fach: str = "",
                 deadline: str = "", status: str = "To Do",
                 ziele: str = "", **kwargs):
        self.projektname = projektname
        self.fach = fach
        self.deadline = deadline
        self.status = status  # "To Do", "In Progress", "Done"
        self.ziele = ziele
        self.milestones = [] # List of {"task": str, "done": bool}
        super().__init__(master, **kwargs)

    @property
    def titel(self) -> str:
        return self.projektname

    @property
    def beschreibung(self) -> str:
        return f"{self.fach} | {self.status}"

    def _zusatzinhalt_erstellen(self, content_frame):
        deadline_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=f"Deadline: {self.deadline if self.deadline else 'Keine'}",
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        deadline_label.grid(row=0, column=0, sticky="ew", pady=(2, 8))

        ziele_label = ctk.CTkLabel(
            content_frame, anchor="w", justify="left",
            text=self._text_kuerzen(f"Ziele: {self.ziele}"),
            font=ctk.CTkFont("Candara", size=12), text_color=self.FARBE_TEXT,
        )
        ziele_label.grid(row=1, column=0, sticky="ew", pady=(0, 8))

    def to_dict(self) -> dict:
        return {
            "typ": "schulprojekt",
            "id": self.id,
            "projektname": self.projektname,
            "fach": self.fach,
            "deadline": self.deadline,
            "status": self.status,
            "ziele": self.ziele,
            "milestones": self.milestones,
        }

    @classmethod
    def from_dict(cls, master, daten: dict, **kwargs):
        card = cls(
            master,
            projektname=daten.get("projektname", "Ohne Namen"),
            fach=daten.get("fach", ""),
            deadline=daten.get("deadline", ""),
            status=daten.get("status", "To Do"),
            ziele=daten.get("ziele", ""),
            karten_id=daten.get("id"),
            **kwargs,
        )
        card.milestones = daten.get("milestones", [])
        return card
