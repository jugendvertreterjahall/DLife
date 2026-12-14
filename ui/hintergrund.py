"""Hintergrundarbeit für die Oberfläche: Arbeit im Thread, Ergebnis im Tk-Hauptthread.

Tk-Widgets dürfen nur vom Hauptthread angefasst werden. Statt aus dem
Arbeits-Thread heraus ``widget.after(...)`` aufzurufen (funktioniert nur, solange
``mainloop`` läuft, und scheitert sonst still), legt der Thread sein Ergebnis in
eine Warteschlange. Der Hauptthread holt sie in kurzen Abständen ab – aber nur,
solange tatsächlich Arbeit unterwegs ist.

Jede Ausnahme der Arbeit landet bei ``bei_fehler``: Ein Hintergrundauftrag endet
nie ohne Rückmeldung an die Oberfläche.
"""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from typing import Any, Callable

log = logging.getLogger(__name__)

_ABHOL_INTERVALL_MS = 30


class Hintergrund:
    def __init__(self, widget: tk.Misc):
        self._widget = widget
        self._ergebnisse: "queue.SimpleQueue[tuple[Callable[..., None], tuple[Any, ...], bool]]" = queue.SimpleQueue()
        self._offen = 0            # nur vom Hauptthread verändert
        self._abholen_geplant = False

    @property
    def beschaeftigt(self) -> bool:
        return self._offen > 0

    def starten(
        self,
        arbeit: Callable[[], Any],
        danach: Callable[[Any], None],
        bei_fehler: Callable[[Exception], None],
        name: str = "dlive-hintergrund",
    ) -> None:
        """Im Hauptthread aufrufen. ``danach(ergebnis)`` bzw. ``bei_fehler(exc)`` laufen im Hauptthread."""
        self._offen += 1

        def lauf() -> None:
            try:
                ergebnis = arbeit()
            except Exception as exc:  # bewusst breit: der Nutzer bekommt immer eine Rückmeldung
                self._ergebnisse.put((bei_fehler, (exc,), True))
            else:
                self._ergebnisse.put((danach, (ergebnis,), True))

        threading.Thread(target=lauf, daemon=True, name=name).start()
        self._abholen_planen()

    def melden(self, funktion: Callable[..., None], *argumente: Any) -> None:
        """Aus dem Arbeits-Thread: Zwischenstand im Hauptthread anzeigen (z. B. einen Anmeldecode)."""
        self._ergebnisse.put((funktion, argumente, False))

    def _abholen_planen(self) -> None:
        if self._abholen_geplant:
            return
        try:
            self._widget.after(_ABHOL_INTERVALL_MS, self._abholen)
            self._abholen_geplant = True
        except (tk.TclError, RuntimeError):
            pass  # Fenster existiert nicht mehr

    def _fenster_existiert(self) -> bool:
        try:
            return bool(self._widget.winfo_exists())
        except (tk.TclError, RuntimeError):
            return False

    def _abholen(self) -> None:
        self._abholen_geplant = False
        while True:
            try:
                funktion, argumente, abschluss = self._ergebnisse.get_nowait()
            except queue.Empty:
                break
            if abschluss:
                self._offen -= 1
            try:
                funktion(*argumente)
            except tk.TclError:
                if self._fenster_existiert():         # sonst: Ansicht wurde inzwischen geschlossen – nichts zu tun
                    log.exception("Tk-Fehler beim Anzeigen eines Hintergrundergebnisses")
            except Exception:
                log.exception("Fehler beim Anzeigen eines Hintergrundergebnisses")
        if self._offen > 0:
            self._abholen_planen()
