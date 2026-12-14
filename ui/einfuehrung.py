"""Willkommensfenster mit dem Einführungsvideo (E41) – ruhig, übersichtlich, ein Hauptknopf.

Beim allerersten Start eines neuen Nutzers öffnet es sich vor allem anderen und startet das Video im Videoplayer.
Das Fenster zeigt Vorschaubild, Titel, Dauer und Kapitel; „Weiter zu DLife“ führt zur Bestätigung der
Nutzungsbedingungen. Später jederzeit über Einstellungen → Hilfe & Support.
"""
from __future__ import annotations

from collections.abc import Callable

import customtkinter as ctk

from src.application.services import einfuehrung as ef
from src.core import paths
from ui import theme

BILD_BREITE, BILD_HOEHE = 576, 324


class EinfuehrungsFenster(ctk.CTkToplevel):
    def __init__(self, master, *, einfuehrung: ef.Einfuehrung, weiter: Callable[[], None] = lambda: None,
                 automatisch_abspielen: bool = False, abspielen: Callable[[ef.Einfuehrung], str | None] = ef.abspielen):
        super().__init__(master)
        self.einfuehrung, self._weiter, self._abspielen = einfuehrung, weiter, abspielen
        self.abgespielt = 0
        self.title(einfuehrung.titel)
        hoehe = min(840, max(560, self.winfo_screenheight() - 120))
        self.geometry(f"720x{hoehe}")
        self.minsize(640, 520)
        self.protocol("WM_DELETE_WINDOW", self.weiter)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        text_seite = theme.rolle("text_hintergrund", "black")
        koerper = ctk.CTkScrollableFrame(self, fg_color="transparent")      # Inhalt scrollt, „Weiter“ bleibt sichtbar
        koerper.grid(row=0, column=0, sticky="nsew", padx=6, pady=(6, 0))
        koerper.grid_columnconfigure(0, weight=1)
        unten = ctk.CTkFrame(self, fg_color="transparent")
        unten.grid(row=1, column=0, sticky="ew", padx=20, pady=(6, 16))
        ctk.CTkLabel(koerper, text=einfuehrung.titel, font=theme.schrift(26, True), text_color=text_seite).grid(
            row=0, column=0, pady=(14, 4))
        if einfuehrung.beschreibung:
            ctk.CTkLabel(koerper, text=einfuehrung.beschreibung, font=theme.schrift(theme.GROESSE_TEXT),
                         wraplength=620, justify="center", text_color=text_seite).grid(row=1, column=0, padx=30)
        self._bild = self._vorschau()
        bild_knopf = ctk.CTkButton(koerper, image=self._bild, text="", width=BILD_BREITE, height=BILD_HOEHE,
                                   fg_color="transparent", hover_color=theme.rolle("knopf_hover", "#26502c"),
                                   command=self.abspielen)
        bild_knopf.grid(row=2, column=0, pady=12)
        dauer = f" ({einfuehrung.dauer})" if einfuehrung.dauer else ""
        self.knopf_abspielen = theme.knopf(koerper, f"▶  Video abspielen{dauer}", self.abspielen, breite=300, height=44)
        self.knopf_abspielen.configure(font=theme.schrift(17, True))
        self.knopf_abspielen.grid(row=3, column=0, pady=(0, 6))
        self.status = ctk.CTkLabel(koerper, text="Das Video öffnet sich in deinem Videoplayer (mit Vollbild und "
                                              "Untertiteln, falls vorhanden).", font=theme.schrift(theme.GROESSE_HINWEIS),
                                   text_color=text_seite)
        self.status.grid(row=4, column=0, pady=(0, 8))
        if einfuehrung.kapitel:
            rahmen = ctk.CTkFrame(koerper, fg_color=theme.rolle("sidebar", "#326237"), corner_radius=theme.RADIUS_KARTE)
            rahmen.grid(row=5, column=0, sticky="ew", padx=40, pady=4)
            ctk.CTkLabel(rahmen, text="Kapitel", font=theme.schrift(theme.GROESSE_TEXT, True),
                         text_color=theme.rolle("text", "white")).pack(anchor="w", padx=14, pady=(8, 2))
            for kapitel in einfuehrung.kapitel:
                ctk.CTkLabel(rahmen, text=f"{kapitel.zeit:>6}   {kapitel.titel}", font=theme.schrift(theme.GROESSE_TEXT),
                             text_color=theme.rolle("text", "white"), anchor="w").pack(anchor="w", padx=14)
            ctk.CTkLabel(rahmen, text="", height=6).pack()
        ctk.CTkLabel(unten, text="Später jederzeit: Einstellungen → Hilfe & Support", anchor="w",
                     font=theme.schrift(theme.GROESSE_HINWEIS), text_color=text_seite).pack(side="left")
        self.knopf_weiter = theme.knopf(unten, "Weiter zu DLife", self.weiter, breite=200)
        self.knopf_weiter.pack(side="right")
        self.after(150, lambda: (self.lift(), self.focus_force()))
        if automatisch_abspielen:
            self.after(700, self.abspielen)

    def _vorschau(self) -> ctk.CTkImage:
        from PIL import Image, ImageDraw
        quelle = self.einfuehrung.vorschaubild or paths.app_root() / "Assets" / "Logo.png"
        with Image.open(quelle) as roh:
            bild = roh.convert("RGB").copy()
        flaeche = Image.new("RGB", (BILD_BREITE, BILD_HOEHE), (7, 14, 21))
        bild.thumbnail((BILD_BREITE, BILD_HOEHE))
        flaeche.paste(bild, ((BILD_BREITE - bild.width) // 2, (BILD_HOEHE - bild.height) // 2))
        zeichnen = ImageDraw.Draw(flaeche, "RGBA")                  # dezentes Abspielzeichen in der Mitte
        mx, my, r = BILD_BREITE // 2, BILD_HOEHE // 2, 46
        zeichnen.ellipse((mx - r, my - r, mx + r, my + r), fill=(0, 0, 0, 150))
        zeichnen.polygon([(mx - 14, my - 22), (mx - 14, my + 22), (mx + 24, my)], fill=(255, 213, 74, 255))
        return ctk.CTkImage(light_image=flaeche, dark_image=flaeche, size=(BILD_BREITE, BILD_HOEHE))

    def abspielen(self) -> None:
        fehler = self._abspielen(self.einfuehrung)
        if fehler:
            self.status.configure(text=fehler)
            return
        self.abgespielt += 1
        self.status.configure(text="Das Video läuft in deinem Videoplayer. Danach geht es hier mit „Weiter zu DLife“ "
                                   "weiter.")

    def weiter(self) -> None:
        if not self.winfo_exists():
            return
        self.destroy()
        self._weiter()
