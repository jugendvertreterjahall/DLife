"""DLive-Starter: Systemprüfung → (Anmeldung) → Anwendung.

Aufrufe:
    python launcher.py                    normaler Start
    python launcher.py --pruefen          nur Systemprüfung ausgeben (Exit-Code 0 = startbereit)
    python launcher.py --konto-einrichten erstes Konto anlegen (schaltet den Mehrbenutzerbetrieb ein)
    python launcher.py --ja               fehlende Pflichtpakete ohne Rückfrage installieren (für Skripte)

Grundsätze:
* Es wird nichts ohne Zustimmung installiert und nichts außerhalb der verwendeten
  Python-Umgebung verändert. Kein Autostart, keine Registry, keine Admin-Rechte.
* Daten liegen neben dem Programm (``Daten/``) – der Ordner ist damit auf einem
  USB-Stick vollständig mitnehmbar.
* Die Anmeldung findet HIER statt. Die Anwendung bekommt nur ein Einmal-Token.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROGRAMM = Path(__file__).resolve().parent
if str(PROGRAMM) not in sys.path:
    sys.path.insert(0, str(PROGRAMM))

from src.core import paths, startanzeige, systempruefung  # noqa: E402  (nur Standardbibliothek)

HAUPTSKRIPT = PROGRAMM / "DLive bis zum Ende.py"
SYMBOL = PROGRAMM / "Assets" / "DLife_Symbol.png"
_ANZEIGE: startanzeige.Startanzeige | None = None          # Abnahmetest B4: „DLife wird gestartet …“
_ANZEIGE_ERLAUBT = False


def _anzeige_schliessen() -> None:
    global _ANZEIGE
    if _ANZEIGE is not None:
        _ANZEIGE.schliessen()
        _ANZEIGE = None
ANFORDERUNGEN = PROGRAMM / "requirements.txt"


def _melden(titel: str, text: str, *, fehler: bool = False) -> None:
    _anzeige_schliessen()
    print(f"\n{titel}\n{text}\n", file=sys.stderr if fehler else sys.stdout)
    try:
        import tkinter
        from tkinter import messagebox

        wurzel = tkinter.Tk()
        wurzel.withdraw()
        (messagebox.showerror if fehler else messagebox.showinfo)(titel, text)
        wurzel.destroy()
    except Exception:
        pass  # ohne Tk bleibt die Konsolenausgabe


def _fragen(titel: str, text: str) -> bool:
    _anzeige_schliessen()
    try:
        import tkinter
        from tkinter import messagebox

        wurzel = tkinter.Tk()
        wurzel.withdraw()
        antwort = messagebox.askyesno(titel, text)
        wurzel.destroy()
        return bool(antwort)
    except Exception:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        return input(f"{titel}\n{text}\n[j/N] ").strip().lower() in {"j", "ja", "y", "yes"}


def _pakete_installieren(automatisch: bool, bericht: systempruefung.Pruefbericht) -> bool:
    """Installiert fehlende Pflichtpakete – nur nach Zustimmung, nur in diese Python-Umgebung."""
    befehl = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *bericht.fehlende_pflichtpakete]
    text = (
        "Für DLive fehlen diese Pakete: " + ", ".join(bericht.fehlende_pflichtpakete) + ".\n\n"
        f"Sie würden aus dem Internet (PyPI) in diese Python-Umgebung installiert:\n{sys.prefix}\n\n"
        "Am Betriebssystem wird nichts verändert. Jetzt installieren?"
    )
    if not automatisch and not _fragen("DLive einrichten", text):
        return False
    print("Installiere:", " ".join(befehl[3:]))
    try:
        ergebnis = subprocess.run(befehl, cwd=str(PROGRAMM))
    except OSError as exc:
        _melden("Installation fehlgeschlagen", f"pip konnte nicht gestartet werden: {exc}", fehler=True)
        return False
    if ergebnis.returncode != 0:
        _melden("Installation fehlgeschlagen",
                "pip meldet einen Fehler (keine Internetverbindung oder fehlende Schreibrechte?).\n"
                f"Manuell: \"{sys.executable}\" -m pip install -r requirements.txt", fehler=True)
        return False
    return True


def _anwendung_starten(token: str = "") -> int:
    umgebung = dict(os.environ)
    umgebung["DLIVE_BASE_DIR"] = str(paths.base_data_dir())
    umgebung.pop("DLIVE_DATA_DIR", None)          # bestimmt die Anwendung selbst aus dem Token
    if token:
        umgebung["DLIVE_SESSION_TOKEN"] = token
    interpreter = Path(sys.executable)
    if os.name == "nt" and interpreter.name.lower() == "python.exe" and interpreter.with_name("pythonw.exe").exists() \
            and not os.environ.get("DLIVE_KONSOLE"):
        interpreter = interpreter.with_name("pythonw.exe")     # ohne Konsolenfenster
    prozess = subprocess.Popen([str(interpreter), str(HAUPTSKRIPT)], cwd=str(PROGRAMM), env=umgebung, close_fds=True)
    global _ANZEIGE
    if _ANZEIGE is None and _ANZEIGE_ERLAUBT:
        _ANZEIGE = startanzeige.oeffnen(SYMBOL)                # z. B. nach der Anmeldung
    if _ANZEIGE is not None:
        _ANZEIGE.warten_auf_fenster(prozess.pid, laeuft=lambda: prozess.poll() is None)
        _anzeige_schliessen()
    return 0


def main(argumente: list[str] | None = None) -> int:
    argumente = sys.argv[1:] if argumente is None else argumente
    for strom in (sys.stdout, sys.stderr):          # E41: Konsole ohne UTF-8 (z. B. cp1252) darf nie zum Absturz führen
        if strom is not None and hasattr(strom, "reconfigure"):
            strom.reconfigure(errors="replace")
    global _ANZEIGE, _ANZEIGE_ERLAUBT
    _ANZEIGE_ERLAUBT = ("--pruefen" not in argumente and os.environ.get("DLIVE_SMOKE_TEST") != "1"
                        and os.environ.get("DLIVE_KEINE_STARTANZEIGE") != "1")
    if _ANZEIGE_ERLAUBT:
        _ANZEIGE = startanzeige.oeffnen(SYMBOL)
    bericht = systempruefung.pruefen(paths.base_data_dir(), PROGRAMM)
    if "--pruefen" in argumente:
        print(bericht.als_text())
        print("\nErgebnis:", "startbereit" if bericht.startbereit else "NICHT startbereit")
        return 0 if bericht.startbereit else 1

    if bericht.fehlende_pflichtpakete:
        if not _pakete_installieren("--ja" in argumente, bericht):
            _melden("DLive kann noch nicht starten", bericht.als_text(), fehler=True)
            return 1
        bericht = systempruefung.pruefen(paths.base_data_dir(), PROGRAMM)
    if not bericht.startbereit:
        _melden("DLive kann nicht starten", bericht.als_text(), fehler=True)
        return 1

    # Ab hier sind die Pflichtpakete vorhanden.
    from src.application.services.benutzer import BenutzerVerwaltung
    from src.core.logging_setup import logging_einrichten

    logging_einrichten()
    verwaltung = BenutzerVerwaltung()
    try:
        einrichten = "--konto-einrichten" in argumente
        if not verwaltung.hat_konten() and not einrichten:
            return _anwendung_starten()                       # Einzelnutzer-Betrieb wie bisher
        if verwaltung.hat_konten() and einrichten:
            einrichten = False                                # schon eingerichtet → normale Anmeldung

        _anzeige_schliessen()                                  # das Anmeldefenster übernimmt
        from ui.anmeldung import AnmeldeFenster

        fenster = AnmeldeFenster(verwaltung, einrichten=einrichten, logo=PROGRAMM / "Assets" / "Logo.png")
        if os.environ.get("DLIVE_SMOKE_TEST") == "1":
            # Start-Test: Fenster aufbauen und OHNE Anmeldung wieder schließen. Stellt kein Token aus.
            fenster.after(1500, fenster.destroy)
        fenster.mainloop()
        if fenster.benutzer is None:
            return 0                                          # Fenster geschlossen = abgebrochen
        return _anwendung_starten(verwaltung.sitzung_ausstellen(fenster.benutzer))
    finally:
        verwaltung.close()


if __name__ == "__main__":
    sys.exit(main())
