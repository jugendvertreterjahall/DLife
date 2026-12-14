"""„DLife deinstallieren“ (E41) – aus dem Startmenü oder über „Windows-Einstellungen → Apps“.

Entfernt Programm, Verknüpfungen und den Eintrag unter „Apps“. Deine Daten bleiben erhalten, außer du wählst
ausdrücklich „Auch meine Daten löschen“ (mit zweiter Rückfrage). Sicherungen bleiben immer erhalten.
Prüfläufe: ``DLIFE_SETUP_TEST_ZIEL`` (keine Registry), ``DLIFE_DEINSTALL_AUTOMATISCH=1`` ohne Rückfragen
(Daten bleiben dann immer erhalten).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path
from tkinter import messagebox

PROGRAMM = Path(__file__).resolve().parents[2]
if str(PROGRAMM) not in sys.path:
    sys.path.insert(0, str(PROGRAMM))

import customtkinter as ctk

from src.application.services.produkt import produkt
from src.installation import installation as inst
from ui import theme

INSTALLATION = PROGRAMM.parent


def ausfuehren(installation: Path, *, daten_loeschen: bool, registrierung=None, ordner_loeschen=None) -> dict:
    kwargs = {"daten_loeschen": daten_loeschen, "registrierung": registrierung}
    if ordner_loeschen is not None:
        kwargs["ordner_loeschen"] = ordner_loeschen
    return inst.deinstallieren(installation, **kwargs)


def fehler_protokollieren(fehler: BaseException) -> Path:
    """Schreibt den vollständigen Fehler in eine Textdatei im Temp-Ordner (pythonw hat keine Konsole)."""
    datei = Path(tempfile.gettempdir()) / "DLife-Deinstallation.log"
    try:
        with datei.open("a", encoding="utf-8") as ausgabe:
            ausgabe.write(f"--- {datetime.now().isoformat(timespec='seconds')}\n")
            ausgabe.write("".join(traceback.format_exception(fehler)))
    except OSError:
        pass
    return datei


class Deinstallation(ctk.CTk):
    def __init__(self, installation: Path, *, registrierung=None):
        theme.palette_uebernehmen(theme.farbwelt("#568bc1", "#324a62", "white"))   # F32: Blau wie DLife für neue Nutzer
        theme.standards_setzen(theme.palette)
        super().__init__()
        symbol = PROGRAMM / "Assets" / "DLife.ico"            # Abnahmetest B11: DLife-Symbol statt Standard
        if symbol.is_file():
            self.after(260, lambda: self.iconbitmap(str(symbol)))
        self.installation = installation
        self.angaben = inst.bestehende_installation(installation) or {}
        self._registrierung = registrierung
        self.ergebnis: dict = {"status": "abgebrochen"}
        self.title(f"{produkt().name} deinstallieren")
        self.geometry("620x380")
        self.resizable(False, False)
        rahmen = ctk.CTkFrame(self, fg_color="transparent")
        rahmen.pack(fill="both", expand=True, padx=26, pady=20)
        for text, fett in ((f"{produkt().name} {self.angaben.get('version', '')} entfernen?", True),
                           ((f"Programm: {installation}\nDeine Daten: {self.angaben.get('daten', '?')}\n"
                             f"Sicherungen: {self.angaben.get('sicherungen', '?')}"), False),
                           (("Programm, Verknüpfungen und der Eintrag unter „Apps“ werden entfernt. Deine Daten und "
                             "Sicherungen bleiben erhalten – bei einer späteren Installation ist alles wieder da."), False)):
            ctk.CTkLabel(rahmen, text=text, font=theme.schrift(18 if fett else theme.GROESSE_TEXT, fett),
                         justify="left", anchor="w", wraplength=560,
                         text_color=theme.palette.text_hintergrund).pack(anchor="w", pady=(0, 10))
        self.daten_loeschen = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(rahmen, text="Auch meine Daten löschen (unwiderruflich – Sicherungen bleiben)",
                        variable=self.daten_loeschen).pack(anchor="w", pady=(0, 14))
        leiste = ctk.CTkFrame(rahmen, fg_color="transparent")
        leiste.pack(fill="x", side="bottom")
        theme.knopf(leiste, "Abbrechen", self.destroy, breite=120).pack(side="left")
        theme.gefahr_knopf(leiste, "Deinstallieren", self._los, breite=150).pack(side="right")

    def _los(self) -> None:
        loeschen = bool(self.daten_loeschen.get())
        if loeschen and not messagebox.askyesno(
                "Daten wirklich löschen?", "Alle Daten in\n" + str(self.angaben.get("daten", "")) + "\nwerden "
                "unwiderruflich gelöscht. Sicherungen bleiben erhalten.\n\nWirklich löschen?", parent=self):
            return
        try:
            ergebnis = ausfuehren(self.installation, daten_loeschen=loeschen, registrierung=self._registrierung)
        except inst.InstallationsFehler as fehler:
            messagebox.showerror("Deinstallation", f"{fehler}\n\n{produkt().support_text()}", parent=self)
            return
        except Exception as fehler:  # noqa: BLE001 – nie still scheitern (Abnahmetest B2)
            protokoll = fehler_protokollieren(fehler)
            messagebox.showerror("Deinstallation", "Die Deinstallation ist nicht vollständig gelungen:\n"
                                 f"{fehler}\n\nBitte DLife schließen und es über „Windows-Einstellungen → Apps → DLife → "
                                 f"Deinstallieren“ erneut versuchen.\nDetails: {protokoll}\n\n{produkt().support_text()}",
                                 parent=self)
            return
        self.ergebnis = {"status": "fertig", **ergebnis}
        messagebox.showinfo("Deinstalliert", f"{produkt().name} wurde entfernt." +
                            ("" if ergebnis["daten_entfernt"] else f"\nDeine Daten bleiben in {ergebnis['daten']}."),
                            parent=self)
        self.destroy()


def main() -> int:
    test_wurzel = os.environ.get("DLIFE_SETUP_TEST_ZIEL", "").strip()
    registrierung = inst.ProtokollRegistrierung(Path(test_wurzel) / "registry.json") if test_wurzel else None
    if os.environ.get("DLIFE_DEINSTALL_AUTOMATISCH") == "1":
        ergebnis = ausfuehren(INSTALLATION, daten_loeschen=False, registrierung=registrierung)
        if test_wurzel:
            (Path(test_wurzel) / "deinstall_ergebnis.json").write_text(json.dumps(ergebnis, ensure_ascii=False),
                                                                      encoding="utf-8")
        return 0
    fenster = Deinstallation(INSTALLATION, registrierung=registrierung)
    fenster.mainloop()
    return 0 if fenster.ergebnis.get("status") == "fertig" else 1


if __name__ == "__main__":
    sys.exit(main())
