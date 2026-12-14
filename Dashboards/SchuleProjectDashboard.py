import customtkinter as ctk
from tkinter import messagebox

class SchuleProjectDashboard(ctk.CTkFrame):
    def __init__(self, master, projekt_card, on_speichern, on_loeschen, zurueck_callback,
                 fg_color_bg, fg_color_sb, corner_radius=0, height=800, width=1200):
        super().__init__(master, fg_color=fg_color_bg, corner_radius=corner_radius, height=height, width=width)

        self.projekt = projekt_card
        self.on_speichern = on_speichern
        self.on_loeschen = on_loeschen
        self.zurueck_callback = zurueck_callback
        self.fg_color_sb = fg_color_sb

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # --- Header ---
        self.head_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.head_frame.grid(row=0, column=0, sticky="ew", padx=20, pady=20)

        self.titel_label = ctk.CTkLabel(
            self.head_frame, text=self.projekt.projektname if self.projekt else "Projekt auswählen",
            font=ctk.CTkFont("Candara", size=28, weight="bold"), text_color="black"
        )
        self.titel_label.pack(side="left")

        self.btn_zurueck = ctk.CTkButton(self.head_frame, text="← Zurück", width=100, command=self.zurueck_callback)
        self.btn_zurueck.pack(side="right")

        # --- Main Content ---
        self.main_content = ctk.CTkFrame(self, fg_color="transparent")
        self.main_content.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)
        self.main_content.grid_columnconfigure(1, weight=1)

        # Left Side: Details
        self.details_frame = ctk.CTkFrame(self.main_content, fg_color=self.fg_color_sb, corner_radius=15)
        self.details_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 20))

        ctk.CTkLabel(self.details_frame, text="Projekt-Details", text_color="white",
                    font=ctk.CTkFont("Candara", size=18, weight="bold")).pack(pady=15, padx=20)

        self.entry_fach = self.create_detail_field("Fach:", self.projekt.fach if self.projekt else "")
        self.entry_deadline = self.create_detail_field("Deadline:", self.projekt.deadline if self.projekt else "")
        self.entry_ziele = self.create_detail_field("Ziele:", self.projekt.ziele if self.projekt else "", is_textbox=True)

        ctk.CTkLabel(self.details_frame, text="Status:", text_color="white").pack(pady=(15, 0), padx=20, anchor="w")
        self.status_box = ctk.CTkComboBox(self.details_frame, values=["To Do", "In Progress", "Done"], width=200)
        self.status_box.set(self.projekt.status if self.projekt else "To Do")
        self.status_box.pack(pady=5, padx=20, anchor="w")

        self.btn_save = ctk.CTkButton(self.details_frame, text="Details speichern",
                                      command=self.speichern, fg_color="green", text_color="black")
        self.btn_save.pack(pady=20, padx=20)

        self.btn_delete = ctk.CTkButton(self.details_frame, text="Projekt löschen",
                                        command=self.loeschen, fg_color="red", text_color="white")
        self.btn_delete.pack(pady=5, padx=20)

        # Right Side: Milestones
        self.milestones_frame = ctk.CTkFrame(self.main_content, fg_color="transparent")
        self.milestones_frame.grid(row=0, column=1, sticky="nsew")

        ctk.CTkLabel(self.milestones_frame, text="Meilensteine / Aufgaben",
                    font=ctk.CTkFont("Candara", size=22, weight="bold"), text_color="black").pack(pady=(0, 15))

        self.milestone_input_frame = ctk.CTkFrame(self.milestones_frame, fg_color="transparent")
        self.milestone_input_frame.pack(fill="x", pady=(0, 10))

        self.milestone_entry = ctk.CTkEntry(self.milestone_input_frame, placeholder_text="Neuer Meilenstein...", width=400)
        self.milestone_entry.pack(side="left", padx=5, expand=True, fill="x")

        self.btn_add_milestone = ctk.CTkButton(self.milestone_input_frame, text="+ Hinzufügen",
                                               command=self.add_milestone)
        self.btn_add_milestone.pack(side="right", padx=5)

        self.milestones_list = ctk.CTkScrollableFrame(self.milestones_frame, fg_color=self.fg_color_sb, corner_radius=15)
        self.milestones_list.pack(fill="both", expand=True)

        self.refresh_milestones()

        # --- Jarvis Help ---
        self.btn_jarvis = ctk.CTkButton(
            self.main_content, text="Jarvis nach Projekt-Hilfe fragen",
            command=self.ask_jarvis, fg_color="grey", text_color="white"
        )
        self.btn_jarvis.grid(row=2, column=0, columnspan=2, pady=20)

    def create_detail_field(self, label, value, is_textbox=False):
        ctk.CTkLabel(self.details_frame, text=label, text_color="white").pack(pady=(10, 0), padx=20, anchor="w")
        if is_textbox:
            widget = ctk.CTkTextbox(self.details_frame, width=200, height=80)
            widget.insert("1.0", value)
        else:
            widget = ctk.CTkEntry(self.details_frame, width=200)
            widget.insert(0, value)
        widget.pack(pady=5, padx=20, anchor="w")
        return widget

    def add_milestone(self):
        text = self.milestone_entry.get().strip()
        if text:
            self.projekt.milestones.append({"task": text, "done": False})
            self.milestone_entry.delete(0, "end")
            self.refresh_milestones()
            self.on_speichern(self.projekt)

    def toggle_milestone(self, index):
        self.projekt.milestones[index]["done"] = not self.projekt.milestones[index]["done"]
        self.refresh_milestones()
        self.on_speichern(self.projekt)

    def remove_milestone(self, index):
        self.projekt.milestones.pop(index)
        self.refresh_milestones()
        self.on_speichern(self.projekt)

    def refresh_milestones(self):
        for widget in self.milestones_list.winfo_children():
            widget.destroy()

        if not self.projekt:
            return

        for i, m in enumerate(self.projekt.milestones):
            frame = ctk.CTkFrame(self.milestones_list, fg_color="transparent")
            frame.pack(fill="x", pady=5, padx=5)

            cb = ctk.CTkCheckBox(frame, text=m["task"],
                                 command=lambda idx=i: self.toggle_milestone(idx))
            cb.pack(side="left", padx=10)
            if m["done"]: cb.select()

            btn_del = ctk.CTkButton(frame, text="X", width=30, fg_color="red",
                                    command=lambda idx=i: self.remove_milestone(idx))
            btn_del.pack(side="right", padx=10)

    def speichern(self):
        self.projekt.fach = self.entry_fach.get().strip()
        self.projekt.deadline = self.entry_deadline.get().strip()
        self.projekt.ziele = self.entry_ziele.get("1.0", "end-1c").strip()
        self.projekt.status = self.status_box.get()
        self.on_speichern(self.projekt)
        messagebox.showinfo("Gespeichert", "Projekt-Details wurden aktualisiert.")

    def loeschen(self):
        if messagebox.askyesno("Löschen", f"Projekt '{self.projekt.projektname}' wirklich löschen?"):
            self.on_loeschen(self.projekt)
            self.zurueck_callback()

    def ask_jarvis(self):
        # Import frage_ki from main or manager
        from KI_Module.ki_manager import frage_ki

        context = (
            f"Ich arbeite an folgendem Schulprojekt: {self.projekt.projektname}. "
            f"Fach: {self.projekt.fach}, Ziele: {self.projekt.ziele}, Status: {self.projekt.status}. "
            f"Aktuelle Meilensteine: {[m['task'] for m in self.projekt.milestones if not m['done']]}. "
            f"Kannst du mir Tipps geben, wie ich dieses Projekt am besten voranbringe?"
        )
        antwort = frage_ki(context)

        popup = ctk.CTkToplevel(self)
        popup.title("Jarvis Projekt-Hilfe")
        popup.geometry("500x400")

        txt = ctk.CTkTextbox(popup, width=480, height=380)
        txt.pack(padx=10, pady=10, fill="both", expand=True)
        txt.insert("1.0", antwort)
        txt.configure(state="disabled")
