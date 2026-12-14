"""Startanzeige (Abnahmetest 13.12.2026, B4): sofort ein kleines Fenster „DLife wird gestartet …“.

Zwischen Doppelklick und Hauptfenster vergehen je nach Rechner 10–30 Sekunden (Systemprüfung, Python, Oberfläche).
Ohne Rückmeldung klicken Nutzer mehrfach. Die Anzeige erscheint, bevor irgendetwas Schweres geladen wird (nur
Standardbibliothek), und verschwindet, sobald das DLife-Hauptfenster sichtbar ist – spätestens nach dem Zeitlimit oder
wenn der Programmstart fehlschlägt.
"""
from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable
from pathlib import Path

HINTERGRUND, AKZENT, SCHRIFT = "#070e15", "#ffd54a", "#ffffff"


class Startanzeige:
    def __init__(self, symbol: Path | None = None, text: str = "DLife wird gestartet …"):
        import tkinter as tk

        self._tk = tk
        self.wurzel = tk.Tk()
        self.wurzel.overrideredirect(True)
        self.wurzel.configure(bg=HINTERGRUND)
        rahmen = tk.Frame(self.wurzel, bg=HINTERGRUND, highlightthickness=1, highlightbackground=AKZENT)
        rahmen.pack(fill="both", expand=True)
        self._bild = None
        if symbol is not None and Path(symbol).is_file():
            try:
                bild = tk.PhotoImage(file=str(symbol))
                faktor = max(1, bild.width() // 96)
                self._bild = bild.subsample(faktor, faktor)
                tk.Label(rahmen, image=self._bild, bg=HINTERGRUND).pack(pady=(22, 6))
            except tk.TclError:
                self._bild = None
        tk.Label(rahmen, text="DLife", fg=SCHRIFT, bg=HINTERGRUND, font=("Segoe UI", 18, "bold")).pack()
        self._text = tk.Label(rahmen, text=text, fg=AKZENT, bg=HINTERGRUND, font=("Segoe UI", 10))
        self._text.pack(pady=(4, 18))
        self.wurzel.update_idletasks()
        breite, hoehe = max(300, self.wurzel.winfo_reqwidth()), max(140, self.wurzel.winfo_reqheight())
        x = (self.wurzel.winfo_screenwidth() - breite) // 2
        y = (self.wurzel.winfo_screenheight() - hoehe) // 3
        self.wurzel.geometry(f"{breite}x{hoehe}+{x}+{y}")
        self.wurzel.attributes("-topmost", True)
        self.aktualisieren()

    def aktualisieren(self, text: str | None = None) -> None:
        try:
            if text:
                self._text.configure(text=text)
            self.wurzel.update()
        except self._tk.TclError:
            pass

    def schliessen(self) -> None:
        try:
            self.wurzel.destroy()
        except self._tk.TclError:
            pass

    def warten_auf_fenster(self, pid: int, *, laeuft: Callable[[], bool] = lambda: True,
                           zeitlimit: float = 90.0, titel_beginn: str = "DLife") -> bool:
        """Wartet mit lebendiger Anzeige, bis Prozess *pid* ein sichtbares Fenster „DLife…“ zeigt."""
        ende = time.monotonic() + zeitlimit
        while time.monotonic() < ende and laeuft():
            self.aktualisieren()
            if fenster_sichtbar(pid, titel_beginn):
                return True
            time.sleep(0.15)
        return False


def oeffnen(symbol: Path | None = None) -> Startanzeige | None:
    """Startanzeige öffnen – scheitert das (kein Tk, keine Anzeige), startet DLife einfach ohne sie."""
    try:
        return Startanzeige(symbol)
    except Exception:  # noqa: BLE001 – die Anzeige ist Komfort, nie ein Startfehler
        return None


def fenster_sichtbar(pid: int, titel_beginn: str = "DLife") -> bool:
    """True, wenn der Prozess *pid* ein sichtbares Hauptfenster hat, dessen Titel mit *titel_beginn* beginnt."""
    if sys.platform != "win32":
        return True
    user32 = ctypes.windll.user32
    gefunden: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def pruefen(fenster, _parameter):
        if not user32.IsWindowVisible(fenster):
            return True
        prozess = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(fenster, ctypes.byref(prozess))
        if prozess.value != pid:
            return True
        laenge = user32.GetWindowTextLengthW(fenster)
        puffer = ctypes.create_unicode_buffer(laenge + 1)
        user32.GetWindowTextW(fenster, puffer, laenge + 1)
        if puffer.value.startswith(titel_beginn):
            gefunden.append(1)
            return False
        return True

    user32.EnumWindows(pruefen, 0)
    return bool(gefunden)
