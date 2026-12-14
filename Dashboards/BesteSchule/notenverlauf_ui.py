"""Notenverlauf-Ansicht im Schulmodul (E30 Phase 1.1, 10.12.2026).

Filter (Ansicht, Schuljahr, Halbjahr, Art, Notensystem) in einer Zeile über dem Diagramm; links die Fächer zum Ein-
und Ausblenden – E41: ohne Obergrenze, jedes vorhandene Fach ist wählbar. Bis zu 8 gewählte Fächer zeigt „Verlauf je
Fach“ als farbige Linien (Farbfeld links = Legende, die Farbe bleibt am Fach); bei mehr Fächern wird daraus je Fach ein
eigenes Feld mit gleicher Skala. „Fächervergleich“ zeigt alle gewählten Fächer als Balken auf einer Skala. Wird es
länger als die Fläche, scrollt sie. Darunter die Notenliste als Tabellenansicht. Noten eintragen/korrigieren/ausblenden – gespeichert
wird nur angehängt (siehe ``notenverlauf``). Läuft auch ohne beste.schule-Verbindung.
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from datetime import date, datetime

import customtkinter as ctk

from ui import theme as ui_theme

from . import noten_logik
from . import notenverlauf as nv
from .notenverlauf_diagramm import (
    MAX_REIHEN,
    PALETTE,
    Reihe,
    Tooltip,
    balken_zeichnen,
    datum_kurz,
    kleine_vielfache_zeichnen,
    linien_zeichnen,
    modus_fuer,
    waagerechte_balken_zeichnen,
    wert_text,
)

ANSICHTEN = ("Verlauf je Fach", "Fächervergleich", "Alle Fächer", "Gesamtverlauf", "Schuljahresvergleich")
ALLE_JAHRE = "Alle Schuljahre"
HALBJAHRE = {"Beide Halbjahre": None, "1. Halbjahr": 1, "2. Halbjahr": 2}
ARTEN_FILTER = {"Alle Arten": None, "Nur Klassenarbeiten": "ka", "Ohne Klassenarbeiten": "so"}
SYSTEM_NAMEN = {"noten": "Noten 1–6", "punkte": "Punkte 0–15"}
ART_AUSWAHL = {"Klassenarbeit": "KA", "Sonstige": "SO", "Test": "Test", "Mündlich": "Mündlich", "Referat": "Referat"}
HALBJAHR_AUSWAHL = {"Automatisch (nach Datum)": None, "1. Halbjahr": 1, "2. Halbjahr": 2}
FLAECHE, ZEILE_HELL, ZEILE_DUNKEL, AKZENT = "#e9ede8", "#e9ede8", "#d2d9d0", "#4CAF50"
MAX_ZEILEN = 60
_MENUE = {"fg_color": FLAECHE, "button_color": "#b7c4b4", "button_hover_color": "#a5b5a2", "text_color": "black",
          "dropdown_fg_color": FLAECHE, "dropdown_text_color": "black", "dropdown_hover_color": "#c9d3c7",
          "width": 150}


def datum_lesen(text: str) -> date:
    for muster in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), muster).date()
        except ValueError:
            pass
    raise ValueError("Datum bitte als TT.MM.JJJJ angeben (z. B. 03.11.2026).")


class NotenverlaufFrame(ctk.CTkFrame):
    """Eigenständiger Bereich „Notenverlauf“ – braucht nur den Datenordner."""

    def __init__(self, master, data_pfad, **kwargs):
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(master, **kwargs)
        self.verlauf = nv.Notenverlauf(data_pfad)
        self._auswahl: set[str] = set()               # gewählte Fächer – beliebig viele (E41)
        self._slots: dict[str, int] = {}              # Farbplatz je gewähltem Fach, solange höchstens 8 gewählt sind
        self._bekannt: set[str] = set()
        self._fach_vars: dict[str, tk.BooleanVar] = {}
        self._felder: dict[str, tk.Canvas] = {}
        self._leistungen: list[nv.Leistung] = []
        self._neu_zeichnen_geplant = None
        self.letzte_uebernahme: dict[str, int] | None = None

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=3, minsize=240)     # Diagramm bleibt lesbar (Oberfläche 11.12.)
        self.grid_rowconfigure(2, weight=1, minsize=120)
        self._steuerleiste_bauen()
        self._faecher_bauen()
        self._diagramm_bauen()
        self._liste_bauen()
        self.aktualisieren()

    # ------------------------------------------------------------------ Aufbau
    def _steuerleiste_bauen(self) -> None:
        # Zwei Zeilen (Oberflächenprüfung 11.12.: in einer Zeile waren „+ Note eintragen“ und das Notensystem bei
        # normaler Fenstergröße abgeschnitten): oben Ansicht und Eintragen, darunter alle Filter.
        leiste = ctk.CTkFrame(self, fg_color="transparent")
        leiste.grid(row=0, column=0, columnspan=2, sticky="we", padx=4, pady=(4, 6))
        oben = ctk.CTkFrame(leiste, fg_color="transparent")
        oben.pack(fill="x")
        unten = ctk.CTkFrame(leiste, fg_color="transparent")
        unten.pack(fill="x", pady=(6, 0))
        self._ansicht = ctk.CTkSegmentedButton(
            oben, values=list(ANSICHTEN), command=lambda _wert: self._ansicht_gewechselt(), selected_color=AKZENT,
            selected_hover_color="#45a049", text_color="black", unselected_color=FLAECHE,
            unselected_hover_color="#c9d3c7", fg_color=FLAECHE)
        self._ansicht.set(ANSICHTEN[0])
        self._ansicht.pack(side="left", padx=(0, 10))
        ctk.CTkButton(oben, text="+ Note eintragen", command=self._neu, fg_color=AKZENT, hover_color="#45a049",
                      text_color="black", font=ctk.CTkFont("Candara", 14, "bold"), width=150).pack(side="left")
        self._jahr = ctk.CTkOptionMenu(unten, values=[ALLE_JAHRE], command=lambda _w: self._filter_geaendert(),
                                       **_MENUE)
        self._jahr.pack(side="left", padx=(0, 3))
        self._halbjahr = ctk.CTkOptionMenu(unten, values=list(HALBJAHRE), command=lambda _w: self._filter_geaendert(),
                                           **_MENUE)
        self._halbjahr.pack(side="left", padx=3)
        self._art = ctk.CTkOptionMenu(unten, values=list(ARTEN_FILTER), command=lambda _w: self._filter_geaendert(),
                                      **_MENUE)
        self._art.pack(side="left", padx=3)
        self._system = ctk.CTkOptionMenu(unten, values=list(SYSTEM_NAMEN.values()), command=self._system_gewaehlt,
                                         **_MENUE)
        self._system.pack(side="left", padx=(12, 3))

    def _faecher_bauen(self) -> None:
        rahmen = ctk.CTkFrame(self, fg_color=FLAECHE, corner_radius=10, width=190)
        rahmen.grid(row=1, column=0, rowspan=2, sticky="nsw", padx=(4, 8), pady=(0, 4))
        rahmen.grid_rowconfigure(2, weight=1)
        self._faecher_titel = ctk.CTkLabel(rahmen, text="Fächer", text_color="black",
                                           font=ctk.CTkFont("Candara", 14, "bold"))
        self._faecher_titel.grid(row=0, column=0, columnspan=2, padx=10, pady=(8, 2), sticky="w")
        ctk.CTkButton(rahmen, text="Alle", width=70, command=self._alle_faecher, fg_color="#b7c4b4",
                      hover_color="#a5b5a2", text_color="black").grid(row=1, column=0, padx=(10, 4), pady=4)
        ctk.CTkButton(rahmen, text="Keine", width=70, command=self._keine_faecher, fg_color="#b7c4b4",
                      hover_color="#a5b5a2", text_color="black").grid(row=1, column=1, padx=(4, 10), pady=4)
        self._faecher_liste = ctk.CTkScrollableFrame(rahmen, fg_color=FLAECHE, width=170)
        self._faecher_liste.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=4, pady=4)
        self._hinweis = ctk.CTkLabel(rahmen, text="", text_color="#7f0000", wraplength=170, justify="left",
                                     font=ctk.CTkFont("Candara", 12))
        self._hinweis.grid(row=3, column=0, columnspan=2, padx=10, pady=(0, 8), sticky="w")

    def _diagramm_bauen(self) -> None:
        rahmen = ctk.CTkFrame(self, fg_color=FLAECHE, corner_radius=10)
        rahmen.grid(row=1, column=1, sticky="nsew", pady=(0, 6))
        rahmen.grid_rowconfigure(0, weight=1)
        rahmen.grid_columnconfigure(0, weight=1)
        self._diagramm_rahmen = rahmen
        self._modus = modus_fuer(FLAECHE, self)
        self._canvas = tk.Canvas(rahmen, height=300, width=700, highlightthickness=0,
                                 bg=PALETTE[self._modus]["flaeche"])
        self._canvas.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)
        self._canvas.bind("<Configure>", lambda _e: self._neu_zeichnen_planen(), add="+")
        # E41: viele Fächer → die Zeichnung wird länger als die Fläche und scrollt (Leiste nur bei Bedarf)
        self._bildlauf = ctk.CTkScrollbar(rahmen, orientation="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._bildlauf.set)
        self._canvas.bind("<MouseWheel>", self._rad, add="+")
        self._tooltip = Tooltip(self._canvas)

    def _liste_bauen(self) -> None:
        rahmen = ctk.CTkFrame(self, fg_color=FLAECHE, corner_radius=10)
        rahmen.grid(row=2, column=1, sticky="nsew", pady=(0, 4))
        rahmen.grid_rowconfigure(1, weight=1)
        rahmen.grid_columnconfigure(0, weight=1)
        kopf = ctk.CTkFrame(rahmen, fg_color="transparent")
        kopf.grid(row=0, column=0, sticky="we", padx=8, pady=(6, 0))
        ctk.CTkLabel(kopf, text="Einzelne Noten (Auswahl wie oben)", text_color="black",
                     font=ctk.CTkFont("Candara", 14, "bold")).pack(side="left")
        self._ausgeblendete = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(kopf, text="Ausgeblendete zeigen", variable=self._ausgeblendete, text_color="black",
                        command=self._liste_fuellen, fg_color=AKZENT).pack(side="right")
        self._status = ctk.CTkLabel(kopf, text="", text_color="#37474f", font=ctk.CTkFont("Candara", 12))
        self._status.pack(side="right", padx=12)
        self._liste = ctk.CTkScrollableFrame(rahmen, fg_color=FLAECHE, height=150)
        self._liste.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        for spalte, gewicht in enumerate((0, 2, 0, 2, 3, 1, 0)):
            self._liste.grid_columnconfigure(spalte, weight=gewicht)

    # ------------------------------------------------------------------ Daten
    def aktualisieren(self) -> None:
        """Bestand neu lesen und alles neu zeichnen (nach Eintrag, Korrektur oder Übernahme)."""
        self._leistungen = self.verlauf.aktuell(mit_ausgeblendeten=True)
        sichtbare = [l for l in self._leistungen if not l.ausgeblendet]
        jahre = [ALLE_JAHRE] + nv.schuljahre(sichtbare)
        self._jahr.configure(values=jahre)
        if self._jahr.get() not in jahre:
            self._jahr.set(ALLE_JAHRE)
        self._system.set(SYSTEM_NAMEN[self.verlauf.notensystem()])
        self._faecher_aktualisieren(sorted({l.fach for l in sichtbare}, key=str.casefold))
        self._zeichnen()
        self._liste_fuellen()

    def uebernehmen(self, noten_roh) -> dict[str, int]:
        """Von beste.schule geladene Noten in die Historie übernehmen (nur anhängen) und neu zeichnen."""
        self.letzte_uebernahme = self.verlauf.aus_beste_schule_uebernehmen(noten_roh)
        self.aktualisieren()
        return self.letzte_uebernahme

    @property
    def system(self) -> str:
        return {name: kurz for kurz, name in SYSTEM_NAMEN.items()}.get(self._system.get(), "noten")

    def _system_gewaehlt(self, _wert: str) -> None:
        self.verlauf.notensystem_setzen(self.system)
        self._zeichnen()
        self._liste_fuellen()

    def _filter(self, *, mit_jahr: bool = True, alle_faecher: bool = False) -> nv.Filter:
        jahr = self._jahr.get()
        return nv.Filter(schuljahr=jahr if mit_jahr and jahr != ALLE_JAHRE else None,
                         halbjahr=HALBJAHRE.get(self._halbjahr.get()), art=ARTEN_FILTER.get(self._art.get()),
                         faecher=None if alle_faecher else frozenset(self._auswahl))

    def _filter_geaendert(self) -> None:
        self._zeichnen()
        self._liste_fuellen()

    # ------------------------------------------------------------------ Fächer ein-/ausblenden
    def _faecher_aktualisieren(self, faecher: list[str]) -> None:
        for fach in faecher:                          # neue Fächer sind gewählt – ohne Obergrenze (E41)
            if fach not in self._bekannt:
                self._bekannt.add(fach)
                self._auswahl.add(fach)
        self._auswahl &= set(faecher)                 # Fach ohne sichtbare Noten fällt aus der Auswahl
        self._farbplaetze_vergeben()
        for kind in self._faecher_liste.winfo_children():
            kind.destroy()
        self._fach_vars.clear()
        self._felder.clear()
        for zeile, fach in enumerate(faecher):
            # Farbfeld als tk.Canvas: Das DLive-Farbschema färbt beim Start und bei jedem Wechsel alle CTkFrames um
            # (Oberflächenprüfung 10./11.12.: die Felder wurden grau) – Canvas-Inhalte lässt es unberührt.
            feld = tk.Canvas(self._faecher_liste, width=14, height=14, highlightthickness=0, borderwidth=0)
            feld.create_rectangle(0, 0, 15, 15, outline="", tags="farbe")
            feld.grid(row=zeile, column=0, padx=(4, 6), pady=3)
            self._felder[fach] = feld
            var = tk.BooleanVar(value=fach in self._auswahl)
            self._fach_vars[fach] = var
            ctk.CTkCheckBox(self._faecher_liste, text=fach, variable=var, text_color="black", fg_color=AKZENT,
                            command=lambda f=fach: self._fach_umgeschaltet(f)).grid(row=zeile, column=1, sticky="w")
        if not faecher:
            ctk.CTkLabel(self._faecher_liste, text="Noch keine Fächer", text_color="#37474f").grid(row=0, column=0)
        ui_theme.nachfaerben(self._faecher_liste)      # wie der Rest von DLive (Farbfelder sind Canvas: bleiben)
        self._felder_faerben()

    @property
    def farbig(self) -> bool:
        """Linien mit Fachfarben nur bis 8 gewählte Fächer; darüber je Fach ein eigenes Feld (keine erfundenen Farben)."""
        return len(self._auswahl) <= MAX_REIHEN

    def _farbplaetze_vergeben(self) -> None:
        """Bis 8 gewählte Fächer: jedes behält seinen Farbplatz, neue bekommen freie Plätze (alphabetisch)."""
        for fach in list(self._slots):
            if fach not in self._auswahl:
                del self._slots[fach]
        if not self.farbig:
            return
        belegt = set(self._slots.values())
        frei = (i for i in range(MAX_REIHEN) if i not in belegt)
        for fach in sorted(self._auswahl - set(self._slots), key=str.casefold):
            self._slots[fach] = next(frei)

    def _felder_faerben(self) -> None:
        reihen = PALETTE[self._modus]["reihen"]
        for fach, feld in self._felder.items():
            farbig = self.farbig and fach in self._slots
            feld.itemconfigure("farbe", fill=reihen[self._slots[fach]] if farbig else
                               ("#8c8c8c" if fach in self._auswahl else "#c2c2c2"))
        gesamt = len(self._fach_vars)
        self._faecher_titel.configure(text=f"Fächer ({len(self._auswahl)} von {gesamt} gewählt)" if gesamt else "Fächer")
        self._hinweis.configure(text="" if self.farbig else
                                f"Mehr als {MAX_REIHEN} Fächer gewählt: „Verlauf je Fach“ zeigt jedes Fach als "
                                "eigenes Feld (gleiche Skala), „Fächervergleich“ alle als Balken.")

    def _auswahl_geaendert(self) -> None:
        self._farbplaetze_vergeben()
        self._felder_faerben()
        self._filter_geaendert()

    def _fach_umgeschaltet(self, fach: str) -> None:
        if self._fach_vars[fach].get():
            self._auswahl.add(fach)
        else:
            self._auswahl.discard(fach)
        self._auswahl_geaendert()

    def _alle_faecher(self) -> None:
        self._auswahl = set(self._fach_vars)
        for var in self._fach_vars.values():
            var.set(True)
        self._auswahl_geaendert()

    def _keine_faecher(self) -> None:
        self._auswahl.clear()
        for var in self._fach_vars.values():
            var.set(False)
        self._auswahl_geaendert()

    def faecher_waehlen(self, faecher) -> None:
        """Für Tests und den Demo-Ablauf: genau diese Fächer wählen."""
        self._auswahl = set(faecher) & set(self._fach_vars)
        for fach, var in self._fach_vars.items():
            var.set(fach in self._auswahl)
        self._auswahl_geaendert()

    def _zu_hoch(self) -> bool:
        sichtbar = self._canvas.winfo_height()
        if sichtbar <= 1:                                  # noch nicht angezeigt: geplante Höhe zählt
            sichtbar = int(self._canvas.cget("height"))
        return getattr(self._canvas, "inhalt_hoehe", 0) > sichtbar + 2

    def _rad(self, ereignis) -> None:
        if self._zu_hoch():
            self._canvas.yview_scroll(int(-ereignis.delta / 120) or (-1 if ereignis.delta > 0 else 1), "units")

    def _bildlauf_anpassen(self) -> None:
        if self._zu_hoch():
            self._bildlauf.grid(row=0, column=1, sticky="ns", padx=(2, 6), pady=8)
        else:
            self._bildlauf.grid_remove()

    # ------------------------------------------------------------------ Diagramm
    def _neu_zeichnen_planen(self) -> None:
        if self._neu_zeichnen_geplant is not None:
            self.after_cancel(self._neu_zeichnen_geplant)
        self._neu_zeichnen_geplant = self.after(80, self._zeichnen)

    def _umfang(self, *, mit_jahr: bool = True) -> str:
        teile = [self._jahr.get()] if mit_jahr and self._jahr.get() != ALLE_JAHRE else []
        teile += [w for w in (self._halbjahr.get(), self._art.get()) if w not in ("Beide Halbjahre", "Alle Arten")]
        return (" · " + " · ".join(teile)) if teile else ""

    def _aktuelle_kartenfarbe(self) -> str:
        """Farbe der Diagrammkarte, wie das DLive-Farbschema sie gerade gesetzt hat (hell/dunkel je Modus)."""
        farbe = self._diagramm_rahmen.cget("fg_color")
        if isinstance(farbe, (tuple, list)):
            farbe = farbe[1] if ctk.get_appearance_mode() == "Dark" else farbe[0]
        return farbe if isinstance(farbe, str) and farbe != "transparent" else FLAECHE

    def _zeichnen(self) -> None:
        self._neu_zeichnen_geplant = None
        modus = modus_fuer(self._aktuelle_kartenfarbe(), self)
        if modus != self._modus:              # Farbschema gewechselt → eigene Stufen (hell/dunkel) verwenden
            self._modus = modus
            self._felder_faerben()
        treffer = self._diagramm()
        self._tooltip.setzen(treffer, self._modus)
        self._bildlauf_anpassen()

    def _diagramm(self) -> list:
        farben = PALETTE[self._modus]
        sichtbar = [l for l in self._leistungen if not l.ausgeblendet]
        leer = ("Noch keine Noten für diese Auswahl.\nTrage eine Note ein („+ Note eintragen“) oder verbinde "
                "beste.schule – geladene Noten landen automatisch hier.")
        ansicht = self._ansicht.get()
        if not self._auswahl and sichtbar and ansicht != "Alle Fächer":
            leer = "Alle Fächer sind ausgeblendet – wähle links mindestens ein Fach."
        gewaehlt = sorted(self._auswahl, key=str.casefold)
        if ansicht == "Schuljahresvergleich":
            alle_jahre = sorted(nv.schuljahre(sichtbar))[-4:]               # die letzten vier, älteste zuerst
            vergleich = nv.schuljahresvergleich(nv.filtern(sichtbar, self._filter(mit_jahr=False)))
            reihen = [(jahr, farben["reihen"][i], vergleich[jahr]) for i, jahr in enumerate(alle_jahre)
                      if jahr in vergleich]
            faecher = [f for f in gewaehlt if any(f in w for _, _, w in reihen)]
            titel = "Schnitt je Fach und Schuljahr" + self._umfang(mit_jahr=False)
            if len(faecher) <= MAX_REIHEN:                     # wenige Fächer: Säulen wie bisher
                return balken_zeichnen(self._canvas, faecher + ["Gesamt"] if faecher else [], reihen,
                                       system=self.system, modus=self._modus, titel=titel, leer_text=leer)
            return waagerechte_balken_zeichnen(self._canvas, faecher + ["Gesamt"], reihen, system=self.system,
                                               modus=self._modus, titel=f"{titel} – {len(faecher)} Fächer",
                                               leer_text=leer)
        gefiltert = nv.filtern(sichtbar, self._filter())
        verlauf = nv.verlauf_je_fach(gefiltert)
        if ansicht == "Fächervergleich":                       # E41: alle gewählten Fächer auf einer Skala
            schnitt = {f: verlauf[f][-1][-1][1] for f in gewaehlt if verlauf.get(f)}
            anzahl: dict[str, int] = {}
            for leistung in gefiltert:
                anzahl[leistung.fach] = anzahl.get(leistung.fach, 0) + 1
            reihenfolge = sorted(schnitt, key=lambda f: (schnitt[f], f.casefold()))    # bestes Fach oben
            return waagerechte_balken_zeichnen(
                self._canvas, reihenfolge, [("Schnitt", farben["reihen"][0], schnitt)], system=self.system,
                modus=self._modus, leer_text=leer, anzahl=anzahl,
                titel=f"Fächervergleich ({len(reihenfolge)} Fächer, aktueller Schnitt)" + self._umfang())
        if ansicht == "Alle Fächer":                          # E37 F6: jedes Fach, unabhängig von der Auswahl links
            alle = nv.verlauf_je_fach(nv.filtern(sichtbar, self._filter(alle_faecher=True)))
            reihen = [Reihe(f, "", alle[f]) for f in sorted(alle, key=str.casefold)]
            return kleine_vielfache_zeichnen(self._canvas, reihen, system=self.system, modus=self._modus,
                                             leer_text=leer,
                                             titel=f"Alle Fächer ({len(reihen)}) – laufender Schnitt" + self._umfang())
        if ansicht == "Gesamtverlauf":
            abschnitte = nv.gesamtverlauf(verlauf)
            reihen = [Reihe("Gesamt (sichtbare Fächer)", farben["gesamt"], abschnitte)] if abschnitte else []
            return linien_zeichnen(self._canvas, reihen, system=self.system, modus=self._modus,
                                   titel="Gesamtschnitt der sichtbaren Fächer über die Zeit" + self._umfang(),
                                   leer_text=leer)
        if not self.farbig:                                    # mehr als 8 Fächer: je Fach ein Feld, gleiche Skala
            reihen = [Reihe(f, "", verlauf[f]) for f in gewaehlt if f in verlauf]
            return kleine_vielfache_zeichnen(
                self._canvas, reihen, system=self.system, modus=self._modus, leer_text=leer,
                titel=f"Verlauf je Fach ({len(reihen)} Fächer, je ein Feld)" + self._umfang())
        reihen = [Reihe(f, farben["reihen"][self._slots[f]], verlauf[f])
                  for f in sorted(self._slots, key=self._slots.get) if f in verlauf]
        return linien_zeichnen(self._canvas, reihen, system=self.system, modus=self._modus,
                               titel="Laufender Schnitt je Fach über die Zeit" + self._umfang(), leer_text=leer)

    # ------------------------------------------------------------------ Tabellenansicht
    def _ansicht_gewechselt(self) -> None:
        self._zeichnen()
        self._liste_fuellen()                 # „Alle Fächer“ zeigt auch in der Liste alle Fächer

    def _liste_fuellen(self) -> None:
        for kind in self._liste.winfo_children():
            kind.destroy()
        filter_ = self._filter(alle_faecher=self._ansicht.get() == "Alle Fächer")
        auswahl = [l for l in self._leistungen
                   if (self._ausgeblendete.get() or not l.ausgeblendet)
                   and nv.filtern([l if not l.ausgeblendet else _eingeblendet(l)], filter_)]
        auswahl.sort(key=lambda l: (l.datum or date.min), reverse=True)
        schnitt = noten_logik.gesamtschnitt(noten_logik.fach_uebersicht(
            [l.als_note() for l in auswahl if not l.ausgeblendet]))
        text = f"{len(auswahl)} Noten" + (f" · Schnitt der Fächer {wert_text(schnitt, self.system)}" if schnitt else "")
        if self.verlauf.defekte_zeilen:
            text += f" · {self.verlauf.defekte_zeilen} unlesbare Zeile(n) übersprungen"
        self._status.configure(text=text)
        schrift = ctk.CTkFont("Candara", 13)
        for zeile, l in enumerate(auswahl[:MAX_ZEILEN]):
            farbe = ZEILE_HELL if zeile % 2 == 0 else ZEILE_DUNKEL
            werte = (datum_kurz(l.datum) if l.datum else "ohne Datum", l.fach,
                     f"{l.wert_text}  ({wert_text(l.wert, self.system)})", l.art_name if l.art else "–",
                     (l.bezeichnung or "–") + (" (ausgeblendet)" if l.ausgeblendet else ""),
                     f"{l.halbjahr}. Hj." if l.halbjahr else "–")
            for spalte, wert in enumerate(werte):
                ctk.CTkLabel(self._liste, text=wert, text_color="#78909c" if l.ausgeblendet else "black",
                             fg_color=farbe, font=schrift, anchor="w").grid(row=zeile, column=spalte, sticky="we",
                                                                              ipadx=6, pady=1)
            knopf = "Bearbeiten" if l.quelle == nv.QUELLE_MANUELL else ("Einblenden" if l.ausgeblendet else "Ausblenden")
            ctk.CTkButton(self._liste, text=knopf, width=96, height=24, fg_color="#b7c4b4", hover_color="#a5b5a2",
                          text_color="black", command=lambda x=l: self._zeile_gewaehlt(x)).grid(
                row=zeile, column=6, padx=(6, 2), pady=1)
        if len(auswahl) > MAX_ZEILEN:
            ctk.CTkLabel(self._liste, text=f"… und {len(auswahl) - MAX_ZEILEN} ältere – mit den Filtern eingrenzen.",
                         text_color="#37474f").grid(row=MAX_ZEILEN, column=0, columnspan=7, pady=4)
        if not auswahl:
            ctk.CTkLabel(self._liste, text="Keine Noten für diese Auswahl.", text_color="#37474f").grid(
                row=0, column=0, columnspan=7, pady=8)
        ui_theme.nachfaerben(self._liste)

    def _zeile_gewaehlt(self, leistung: nv.Leistung) -> None:
        if leistung.quelle == nv.QUELLE_MANUELL:
            NotenDialog(self, self.verlauf, self.verlauf.faecher(), self.system, leistung, self.aktualisieren)
            return
        self.verlauf.ausblenden(leistung.schluessel, not leistung.ausgeblendet)
        self.aktualisieren()

    def _neu(self) -> None:
        NotenDialog(self, self.verlauf, self.verlauf.faecher(), self.system, None, self.aktualisieren)


def _eingeblendet(leistung: nv.Leistung) -> nv.Leistung:
    """Für die Liste mit „Ausgeblendete zeigen“: die übrigen Filter gelten trotzdem."""
    return replace(leistung, ausgeblendet=False)


class NotenDialog(ctk.CTkToplevel):
    """Note eintragen oder (selbst eingetragene) Note korrigieren/ausblenden; zeigt alle Fassungen."""

    def __init__(self, master, verlauf: nv.Notenverlauf, faecher: list[str], system: str,
                 leistung: nv.Leistung | None, gespeichert):
        super().__init__(master)
        self.verlauf, self.system, self.leistung, self.gespeichert = verlauf, system, leistung, gespeichert
        self.title("Note bearbeiten" if leistung else "Note eintragen")
        self.geometry("400x620" if leistung else "400x520")
        self.grid_columnconfigure(0, weight=1)
        zeile = 0

        def feld(beschriftung: str, widget):
            nonlocal zeile
            ctk.CTkLabel(self, text=beschriftung, anchor="w").grid(row=zeile, column=0, sticky="w", padx=20,
                                                                    pady=(8, 0))
            widget.grid(row=zeile + 1, column=0, sticky="we", padx=20)
            zeile += 2
            return widget

        self._fach = feld("Fach", ctk.CTkComboBox(self, values=faecher or [""]))
        self._fach.set(leistung.fach if leistung else "")
        hinweis = "z. B. 11 (Punkte 0–15)" if system == "punkte" else "z. B. 2+ oder 2,5 (Noten 1–6)"
        self._wert = feld(f"Note – {hinweis}", ctk.CTkEntry(self))
        self._datum = feld("Datum (TT.MM.JJJJ)", ctk.CTkEntry(self))
        self._art = feld("Art", ctk.CTkOptionMenu(self, values=list(ART_AUSWAHL)))
        self._bezeichnung = feld("Bezeichnung (optional)", ctk.CTkEntry(self))
        self._gewicht = feld("Gewicht", ctk.CTkEntry(self))
        self._halbjahr = feld("Halbjahr", ctk.CTkOptionMenu(self, values=list(HALBJAHR_AUSWAHL)))
        self._wert.insert(0, leistung.wert_text if leistung else "")
        self._datum.insert(0, (leistung.datum if leistung and leistung.datum else date.today()).strftime("%d.%m.%Y"))
        art_name = next((n for n, k in ART_AUSWAHL.items() if leistung and k.casefold() == leistung.art.casefold()),
                        "Klassenarbeit")
        self._art.set(art_name)
        self._bezeichnung.insert(0, leistung.bezeichnung if leistung else "")
        self._gewicht.insert(0, f"{leistung.gewicht:g}".replace(".", ",") if leistung else "1")
        self._halbjahr.set(f"{leistung.halbjahr}. Halbjahr" if leistung and leistung.halbjahr
                           else "Automatisch (nach Datum)")
        if leistung:
            fassungen = verlauf.historie(leistung.schluessel)
            text = "\n".join(
                f"Fassung {f.version} ({f.erfasst_am}): {f.wert_text} · {f.fach} · "
                f"{datum_kurz(f.datum) if f.datum else '–'}" + (" · ausgeblendet" if f.ausgeblendet else "")
                for f in fassungen)
            box = feld("Bisherige Fassungen (bleiben immer erhalten)", ctk.CTkTextbox(self, height=70))
            box.insert("1.0", text)
            box.configure(state="disabled")
        self._fehler = ctk.CTkLabel(self, text="", text_color="#ff6b6b", wraplength=350, justify="left")
        self._fehler.grid(row=zeile, column=0, sticky="w", padx=20, pady=(8, 0))
        knoepfe = ctk.CTkFrame(self, fg_color="transparent")
        knoepfe.grid(row=zeile + 1, column=0, pady=14)
        ctk.CTkButton(knoepfe, text="Speichern", fg_color="green", width=110, command=self._speichern).pack(
            side="left", padx=4)
        if leistung:
            ctk.CTkButton(knoepfe, text="Einblenden" if leistung.ausgeblendet else "Ausblenden", fg_color="#455a64",
                          width=110, command=self._ausblenden).pack(side="left", padx=4)
        ctk.CTkButton(knoepfe, text="Abbrechen", fg_color="grey", width=110, command=self.destroy).pack(
            side="left", padx=4)
        self.transient(master.winfo_toplevel())
        self.after(120, self._nach_vorne)

    def _nach_vorne(self) -> None:
        try:
            self.lift()
            self.focus_force()
            self._fach.focus_set()
        except tk.TclError:
            pass

    def _speichern(self) -> None:
        try:
            datum = datum_lesen(self._datum.get())
            try:
                gewicht = float(self._gewicht.get().strip().replace(",", "."))
            except ValueError as exc:
                raise ValueError("Gewicht bitte als Zahl angeben (z. B. 1 oder 0,5).") from exc
            halbjahr = HALBJAHR_AUSWAHL[self._halbjahr.get()]
            werte = {"fach": self._fach.get(), "wert_text": self._wert.get(), "datum": datum,
                     "art": ART_AUSWAHL[self._art.get()], "bezeichnung": self._bezeichnung.get(), "gewicht": gewicht}
            if self.leistung is None:
                self.verlauf.eintragen(**werte, halbjahr=halbjahr, system=self.system)
            else:
                self.verlauf.korrigieren(self.leistung.schluessel, system=self.system, **werte,
                                         halbjahr=halbjahr or nv.halbjahr_von(datum))
        except (ValueError, PermissionError, KeyError) as exc:
            self._fehler.configure(text=str(exc).strip("'\""))
            return
        self.gespeichert()
        self.destroy()

    def _ausblenden(self) -> None:
        self.verlauf.ausblenden(self.leistung.schluessel, not self.leistung.ausgeblendet)
        self.gespeichert()
        self.destroy()
