"""Installationsassistent von DLife (E41) – startet aus DLife-Setup.exe (``--quelle <entpacktes Paket>``).

Schritte: Willkommen → Was passiert? → Ordner und Verknüpfungen (optional: Daten aus der tragbaren Fassung
übernehmen) → Installation mit Fortschritt → Fertig (DLife starten). Nichts wird vor dem Klick auf „Installieren“
verändert. Prüfläufe: ``DLIFE_SETUP_TEST_ZIEL=<Ordner>`` installiert alles in diesen Wegwerf-Ordner und schreibt
nichts in die Registry; ``DLIFE_SETUP_AUTOMATISCH=1`` klickt sich ohne Rückfragen durch (ohne DLife zu starten).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox

PROGRAMM = Path(__file__).resolve().parents[2]
if str(PROGRAMM) not in sys.path:
    sys.path.insert(0, str(PROGRAMM))

import customtkinter as ctk

from src.application.services.produkt import produkt
from src.installation import installation as inst
from ui import theme

TEST_ZIEL = "DLIFE_SETUP_TEST_ZIEL"
AUTOMATISCH = "DLIFE_SETUP_AUTOMATISCH"


class Assistent(ctk.CTk):
    def __init__(self, quelle: Path, *, ziel: inst.Zielorte | None = None, registrierung=None,
                 verknuepfung=inst.verknuepfung_powershell, automatisch: bool = False):
        theme.palette_uebernehmen(theme.farbwelt("#568bc1", "#324a62", "white"))   # F32: Blau wie DLife für neue Nutzer
        theme.standards_setzen(theme.palette)
        super().__init__()
        self.quelle = Path(quelle)
        self.ziel = ziel or inst.standard_zielorte()
        self._registrierung, self._verknuepfung = registrierung, verknuepfung
        self.automatisch = automatisch
        self.ergebnis: dict = {"status": "abgebrochen"}
        self.umzug_quelle: Path | None = None
        self.version = inst.paket_version(self.quelle)
        self.vorhanden = inst.bestehende_installation(self.ziel.programm)
        self.title(f"{produkt().name} {self.version} – Installation")
        self.geometry("720x560")
        self.resizable(False, False)
        symbol = self.quelle / "programm" / "Assets" / "DLife.ico"
        try:
            if symbol.is_file():
                self.iconbitmap(str(symbol))
        except Exception:  # noqa: BLE001, S110 – Symbol ist Kosmetik
            pass
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        kopf = ctk.CTkFrame(self, fg_color=theme.palette.sidebar, corner_radius=0)
        kopf.grid(row=0, column=0, sticky="ew")
        self._logo(kopf)
        ctk.CTkLabel(kopf, text=f"{produkt().name}  ·  Installation", font=theme.schrift(22, True),
                     text_color=theme.palette.text).pack(side="left", padx=12, pady=14)
        self.inhalt = ctk.CTkFrame(self, fg_color="transparent")
        self.inhalt.grid(row=1, column=0, sticky="nsew", padx=28, pady=16)
        self.leiste = ctk.CTkFrame(self, fg_color="transparent")
        self.leiste.grid(row=2, column=0, sticky="ew", padx=28, pady=(0, 18))
        self.zurueck = theme.knopf(self.leiste, "Zurück", self._zurueck, breite=110)
        self.weiter = theme.knopf(self.leiste, "Weiter", self._weiter, breite=150)
        self.abbrechen = theme.knopf(self.leiste, "Abbrechen", self._abbrechen, breite=110)
        self.abbrechen.pack(side="left")
        self.weiter.pack(side="right")
        self.zurueck.pack(side="right", padx=8)
        self.protocol("WM_DELETE_WINDOW", self._abbrechen)
        self.seiten = [self._seite_willkommen, self._seite_hinweise, self._seite_optionen, self._seite_installieren,
                       self._seite_fertig]
        self.schritt = 0
        self.desktop = ctk.BooleanVar(value=True)
        self.startmenue = ctk.BooleanVar(value=True)
        self.starten = ctk.BooleanVar(value=not automatisch)
        self._zeigen()
        if automatisch:
            self.after(300, self._automatisch_weiter)

    # ------------------------------------------------------------------ Aufbau
    def _logo(self, master) -> None:
        bild = self.quelle / "programm" / "Assets" / "DLife_Symbol.png"
        try:
            from PIL import Image
            with Image.open(bild) as roh:
                kopie = roh.copy()
            self._logo_bild = ctk.CTkImage(light_image=kopie, dark_image=kopie, size=(44, 44))
            ctk.CTkLabel(master, image=self._logo_bild, text="").pack(side="left", padx=(18, 0), pady=10)
        except Exception:  # noqa: BLE001, S110 – ohne Bild geht es auch
            pass

    def _leeren(self) -> None:
        for kind in self.inhalt.winfo_children():
            kind.destroy()

    def _text(self, text: str, *, fett: bool = False, groesse: int = theme.GROESSE_TEXT) -> ctk.CTkLabel:
        label = ctk.CTkLabel(self.inhalt, text=text, font=theme.schrift(groesse, fett), justify="left", anchor="w",
                             wraplength=640, text_color=theme.palette.text_hintergrund)
        label.pack(anchor="w", pady=(0, 8))
        return label

    def _zeigen(self) -> None:
        self._leeren()
        self.seiten[self.schritt]()
        self.zurueck.configure(state="normal" if 0 < self.schritt < 3 else "disabled")

    # ------------------------------------------------------------------ Seiten
    def _seite_willkommen(self) -> None:
        self._text(f"Willkommen bei {produkt().name}", fett=True, groesse=20)
        self._text(f"{produkt().name} ist deine persönliche Zentrale für Aufgaben, Notizen, Kalender, Lernpläne, "
                   "Noten, Fitness, Passwörter und einen KI-Assistenten (Jarvis). Alles bleibt auf diesem Rechner.")
        if self.vorhanden:
            self._text(f"Gefunden: {produkt().name} {self.vorhanden.get('version', '?')} in {self.ziel.programm}.\n"
                       f"Der Assistent aktualisiert das Programm auf {self.version} – deine Daten bleiben erhalten.")
        else:
            self._text(f"Dieser Assistent installiert {produkt().name} {self.version} in wenigen Schritten.")
        self.weiter.configure(text="Weiter", state="normal")

    def _seite_hinweise(self) -> None:
        self._text("Was passiert bei der Installation?", fett=True, groesse=18)
        self._text(f"• Programm: {self.ziel.programm}\n"
                   f"• Deine Daten: {self.ziel.daten} (getrennt vom Programm – Updates ändern sie nicht)\n"
                   f"• Sicherungen: {self.ziel.sicherungen}\n"
                   "• Keine Administratorrechte, keine Downloads, kein automatischer Start mit Windows.\n"
                   "• Entfernen jederzeit über „Windows-Einstellungen → Apps“ oder „DLife deinstallieren“ im Startmenü.")
        self._text("Beim ersten Start zeigt DLife die Nutzungsbedingungen und Datenschutzhinweise und bittet um deine "
                   "Bestätigung. Danach zeigt eine kurze Prüfung, was du noch einrichten kannst (KI, Schule, Mail) – alles optional.")
        self._text(produkt().support_text(), groesse=theme.GROESSE_HINWEIS)
        self.weiter.configure(text="Weiter")

    def _seite_optionen(self) -> None:
        self._text("Ordner und Verknüpfungen", fett=True, groesse=18)
        zeile = ctk.CTkFrame(self.inhalt, fg_color="transparent")
        zeile.pack(fill="x", pady=(0, 8))
        self.ordner_text = ctk.CTkLabel(zeile, text=f"Programmordner: {self.ziel.programm}", anchor="w",
                                        text_color=theme.palette.text_hintergrund, font=theme.schrift())
        self.ordner_text.pack(side="left")
        if not self.vorhanden:
            theme.knopf(zeile, "Ändern …", self._ordner_waehlen, breite=100).pack(side="right")
        ctk.CTkCheckBox(self.inhalt, text="Verknüpfung auf dem Desktop", variable=self.desktop).pack(anchor="w", pady=4)
        ctk.CTkCheckBox(self.inhalt, text="Einträge im Startmenü (DLife, Fehlerausgabe, Deinstallieren)",
                        variable=self.startmenue).pack(anchor="w", pady=4)
        if not self.vorhanden and not (self.ziel.daten.exists() and any(self.ziel.daten.iterdir())):
            self._text("Du hast DLife bisher vom USB-Stick benutzt? Deine Daten können übernommen werden – vorher "
                       "wird automatisch eine geprüfte Sicherung angelegt; der Stick bleibt unverändert.",
                       groesse=theme.GROESSE_HINWEIS)
            self.umzug_text = self._text("Kein Umzug ausgewählt.", groesse=theme.GROESSE_HINWEIS)
            theme.knopf(self.inhalt, "Daten vom Stick übernehmen …", self._umzug_waehlen, breite=240).pack(anchor="w")
        self.weiter.configure(text="Installieren" if not self.vorhanden else "Aktualisieren")

    def _seite_installieren(self) -> None:
        self._text("Installation läuft …", fett=True, groesse=18)
        self.balken = ctk.CTkProgressBar(self.inhalt)
        self.balken.pack(fill="x", pady=8)
        self.balken.set(0)
        self.status = self._text("Kopiere Dateien …", groesse=theme.GROESSE_HINWEIS)
        self.weiter.configure(state="disabled")
        self.abbrechen.configure(state="disabled")
        threading.Thread(target=self._installieren, daemon=True, name="dlife-installation").start()

    def _seite_fertig(self) -> None:
        ok = self.ergebnis.get("status") == "fertig"
        self._text("Fertig!" if ok else "Installation nicht abgeschlossen", fett=True, groesse=20)
        self._text(self.ergebnis.get("meldung", ""))
        if ok:
            ctk.CTkCheckBox(self.inhalt, text=f"{produkt().name} jetzt starten", variable=self.starten).pack(anchor="w")
        self.weiter.configure(text="Fertig", state="normal")
        self.abbrechen.configure(state="disabled")

    # ------------------------------------------------------------------ Aktionen
    def _ordner_waehlen(self) -> None:
        gewaehlt = filedialog.askdirectory(title="Programmordner wählen", initialdir=str(self.ziel.programm.parent))
        if gewaehlt:
            programm = Path(gewaehlt) / inst.PRODUKT if Path(gewaehlt).name != inst.PRODUKT else Path(gewaehlt)
            self.ziel = inst.Zielorte(programm, self.ziel.daten, self.ziel.sicherungen, self.ziel.startmenue,
                                      self.ziel.desktop)
            self.ordner_text.configure(text=f"Programmordner: {programm}")

    def _umzug_waehlen(self) -> None:
        gewaehlt = filedialog.askdirectory(title="Ordner „DLife“ auf dem Stick wählen")
        if not gewaehlt:
            return
        try:
            self.umzug_quelle = inst.tragbare_daten_finden(Path(gewaehlt))
        except inst.InstallationsFehler as fehler:
            messagebox.showerror("Kein DLife-Paket", str(fehler), parent=self)
            return
        self.umzug_text.configure(text=f"Wird übernommen: {self.umzug_quelle}")

    def _installieren(self) -> None:
        def fortschritt(nummer: int, gesamt: int, datei: str) -> None:
            self.after(0, lambda: (self.balken.set(nummer / gesamt), self.status.configure(text=f"{nummer} / {gesamt}: {datei}")))
        try:
            bericht = inst.installieren(self.quelle, self.ziel, inst.Optionen(self.desktop.get(), self.startmenue.get()),
                                        verknuepfung=self._verknuepfung, registrierung=self._registrierung,
                                        fortschritt=fortschritt)
            umzug = None
            if self.umzug_quelle is not None:
                self.after(0, lambda: self.status.configure(text="Übernehme Daten vom Stick (mit Sicherung) …"))
                umzug = inst.tragbare_daten_uebernehmen(self.umzug_quelle, self.ziel.daten, self.ziel.sicherungen)
            meldung = (f"{produkt().name} {self.version} ist " + ("aktualisiert" if bericht.aktualisiert_von else
                                                                    "installiert") +
                       f" ({bericht.dateien} Dateien, {str(bericht.mib).replace('.', ',')} MB).\n"
                       f"Deine Daten liegen in {self.ziel.daten}." +
                       (f"\nÜbernommen vom Stick: {umzug['dateien']} Dateien (Sicherung: {umzug['sicherung']})."
                        if umzug else ""))
            self.ergebnis = {"status": "fertig", "meldung": meldung, "dateien": bericht.dateien,
                             "verknuepfungen": bericht.verknuepfungen, "aktualisiert_von": bericht.aktualisiert_von,
                             "umzug": umzug}
        except inst.InstallationsFehler as fehler:
            self.ergebnis = {"status": "fehler", "meldung": f"{fehler}\n\n{produkt().support_text()}"}
        except Exception as fehler:  # noqa: BLE001 – der Nutzer bekommt immer eine Meldung
            self.ergebnis = {"status": "fehler", "meldung": f"Unerwarteter Fehler: {type(fehler).__name__}: {fehler}\n\n"
                                                           f"{produkt().support_text()}",
                             "details": traceback.format_exc()[-2000:]}
        self.after(0, self._installation_fertig)

    def _installation_fertig(self) -> None:
        self.schritt = 4
        self._zeigen()
        if self.automatisch:
            self.after(200, self._weiter)

    def _weiter(self) -> None:
        if self.schritt == 4:
            if self.ergebnis.get("status") == "fertig" and self.starten.get():
                exe = self.ziel.programm / "DLife.exe"
                subprocess.Popen([str(exe)], cwd=str(self.ziel.programm), close_fds=True)
            self.destroy()
            return
        self.schritt += 1
        self._zeigen()

    def _zurueck(self) -> None:
        if 0 < self.schritt < 3:
            self.schritt -= 1
            self._zeigen()

    def _automatisch_weiter(self) -> None:
        if self.schritt < 3:
            self._weiter()
            self.after(150, self._automatisch_weiter)

    def _abbrechen(self) -> None:
        if self.schritt == 3:
            return                                   # während des Kopierens nicht abbrechen (halbe Installation)
        if self.automatisch or messagebox.askyesno("Installation abbrechen", "Die Installation abbrechen? Es wurde "
                                                   "noch nichts verändert.", parent=self):
            self.ergebnis = {"status": "abgebrochen", "meldung": "Abgebrochen – nichts verändert."}
            self.destroy()


def main(argumente: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DLife installieren")
    parser.add_argument("--quelle", required=True)
    args = parser.parse_args(argumente)
    test_wurzel = os.environ.get(TEST_ZIEL, "").strip()
    ziel = inst.test_zielorte(Path(test_wurzel)) if test_wurzel else None
    registrierung = inst.ProtokollRegistrierung(Path(test_wurzel) / "registry.json") if test_wurzel else None
    fenster = Assistent(Path(args.quelle), ziel=ziel, registrierung=registrierung,
                        automatisch=os.environ.get(AUTOMATISCH) == "1")
    fenster.mainloop()
    if test_wurzel:
        (Path(test_wurzel) / "setup_ergebnis.json").write_text(json.dumps(fenster.ergebnis, ensure_ascii=False, indent=1),
                                                               encoding="utf-8")
    return 0 if fenster.ergebnis.get("status") == "fertig" else 1


if __name__ == "__main__":
    sys.exit(main())
