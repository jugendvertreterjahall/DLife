"""KI-Laufzeit (Ollama) erkennen, starten und Modelle auf Wunsch installieren (E41).

Grundsätze:
* Nichts geschieht von selbst: kein Download beim Programmstart, keine Installation ohne ausdrückliche Zustimmung.
  DLife lädt keine Programme herunter – fehlt Ollama, öffnet DLife auf Klick die offizielle Downloadseite.
* Bereits installierte Modelle werden nie neu geladen oder überschrieben (ein erneutes „pull“ könnte sie verändern).
* Ein Abbruch ist jederzeit möglich; Ollama behält bereits geladene Teile und setzt beim nächsten Mal fort.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from src.infrastructure.ai.modellkatalog import KatalogModell, ist_installiert
from src.infrastructure.ai.ollama_client import (
    OllamaCancelled,
    OllamaClient,
    OllamaError,
)

DOWNLOAD_SEITE = "https://ollama.com/download"
_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)


@dataclass(frozen=True, slots=True)
class LaufzeitStatus:
    installiert: bool
    laeuft: bool
    version: str = ""
    programm: str = ""
    modelle: tuple[str, ...] = ()
    fehler: str = ""

    @property
    def bereit(self) -> bool:
        return self.laeuft and bool(self.modelle)

    def kurztext(self) -> str:
        if self.laeuft and self.modelle:
            return f"Ollama {self.version} läuft · {len(self.modelle)} Modell(e) installiert"
        if self.laeuft:
            return f"Ollama {self.version} läuft – aber noch kein Modell installiert"
        if self.installiert:
            return "Ollama ist installiert, läuft aber gerade nicht"
        return "Ollama ist nicht installiert"


def programm_finden() -> Path | None:
    """Pfad zu ``ollama.exe`` (bzw. ``ollama``), falls installiert."""
    kandidaten: list[Path] = []
    gefunden = shutil.which("ollama")
    if gefunden:
        kandidaten.append(Path(gefunden))
    if sys.platform == "win32":
        for basis, teil in ((os.environ.get("LOCALAPPDATA"), ("Programs", "Ollama")),
                            (os.environ.get("ProgramFiles"), ("Ollama",))):
            if basis:
                kandidaten.append(Path(basis).joinpath(*teil, "ollama.exe"))
    return next((k for k in kandidaten if k.is_file()), None)


def status_pruefen(client: OllamaClient, programm_suchen: Callable[[], Path | None] = programm_finden) -> LaufzeitStatus:
    """Fragt die laufende Ollama-Laufzeit (nur lokal, kurzer Zeitrahmen)."""
    programm = programm_suchen()
    try:
        version = client.version()
    except OllamaError as exc:
        return LaufzeitStatus(installiert=programm is not None, laeuft=False, programm=str(programm or ""),
                              fehler=str(exc))
    try:
        modelle = tuple(str(m.get("name") or m.get("model") or "") for m in client.list_models())
    except OllamaError as exc:
        return LaufzeitStatus(installiert=True, laeuft=True, version=version, programm=str(programm or ""),
                              fehler=str(exc))
    return LaufzeitStatus(installiert=True, laeuft=True, version=version, programm=str(programm or ""),
                          modelle=tuple(m for m in modelle if m))


def starten(programm: Path) -> None:
    """Startet eine installierte Ollama-Laufzeit im Hintergrund (nur auf Klick des Nutzers).

    Unter Windows bevorzugt die Ollama-App (Symbol im Infobereich), sonst ``ollama serve`` ohne Konsolenfenster."""
    app = programm.with_name("ollama app.exe")
    befehl = [str(app)] if app.is_file() else [str(programm), "serve"]
    subprocess.Popen(befehl, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, creationflags=_KEIN_FENSTER if sys.platform == "win32" else 0)


def warten_bis_erreichbar(client: OllamaClient, sekunden: float = 20.0, abbruch: threading.Event | None = None) -> bool:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        if abbruch is not None and abbruch.is_set():
            return False
        try:
            client.version(timeout=1.0)
            return True
        except OllamaError:
            time.sleep(0.5)
    return False


# --------------------------------------------------------------------------- Fehler verständlich machen
def fehler_erklaeren(text: str) -> str:
    """Übersetzt einen Fehler aus Ollama oder dem Netz in eine Meldung mit Lösungsvorschlag."""
    roh = (text or "").lower()
    if any(s in roh for s in ("no space left", "not enough space", "disk full", "insufficient")):
        return ("Auf dem Laufwerk ist nicht genug Platz. Lösung: Speicherplatz freigeben oder ein kleineres Modell "
                "wählen. Bereits geladene Teile bleiben erhalten.")
    if any(s in roh for s in ("connection refused", "actively refused", "failed to establish", "max retries",
                              "verbindung verweigert", "zielcomputer")) and ("localhost" in roh or "127.0.0.1" in roh
                                                                             or "11434" in roh):
        return ("Ollama läuft nicht (mehr). Lösung: Ollama starten („Ollama starten“) und erneut versuchen.")
    if any(s in roh for s in ("dial tcp", "lookup ", "no such host", "i/o timeout", "tls handshake", "network is",
                              "timeout", "timed out", "connection reset", "temporary failure")):
        return ("Keine Verbindung zum Ollama-Modellverzeichnis. Lösung: Internetverbindung prüfen und später erneut "
                "versuchen – der Download setzt dort fort, wo er aufgehört hat.")
    if "newer version" in roh or "requires a newer" in roh:
        return "Dieses Modell braucht eine neuere Ollama-Version. Lösung: Ollama über ollama.com/download aktualisieren."
    if any(s in roh for s in ("file does not exist", "manifest unknown", "not found", "pull model manifest")):
        return ("Dieses Modell gibt es im Ollama-Verzeichnis unter diesem Namen nicht (mehr). Lösung: ein anderes "
                "Modell aus der Liste wählen oder DLife aktualisieren.")
    kurz = (text or "unbekannter Fehler").strip().splitlines()[0][:200]
    return f"Die Installation ist fehlgeschlagen ({kurz}). Lösung: erneut versuchen; bleibt der Fehler, hilft der DLife-Support."


# --------------------------------------------------------------------------- Installation mit Fortschritt
@dataclass
class Fortschritt:
    modell: str
    status: str = "Vorbereiten …"
    geladen: int = 0
    gesamt: int = 0
    _teile: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False)

    @property
    def anteil(self) -> float:
        return min(1.0, self.geladen / self.gesamt) if self.gesamt else 0.0

    def zeile_verarbeiten(self, zeile: dict) -> None:
        status = str(zeile.get("status") or "")
        digest = str(zeile.get("digest") or "")
        if digest and zeile.get("total"):
            self._teile[digest] = (int(zeile.get("completed") or 0), int(zeile["total"]))
            self.geladen = sum(fertig for fertig, _ in self._teile.values())
            self.gesamt = sum(gesamt for _, gesamt in self._teile.values())
        if status.startswith("pulling manifest"):
            self.status = "Modellbeschreibung wird geladen …"
        elif status.startswith("pulling"):
            self.status = "Modell wird heruntergeladen …"
        elif status.startswith("verifying"):
            self.status = "Download wird geprüft …"
        elif status.startswith("writing"):
            self.status = "Modell wird eingerichtet …"
        elif status == "success":
            self.status = "Fertig installiert."
            if self.gesamt:
                self.geladen = self.gesamt


class ModellInstallation:
    """Ein Download-Auftrag in einem eigenen Thread. Rückmeldungen über Funktionen (aus dem Arbeits-Thread –
    die Oberfläche muss sie mit ``after`` in den Tk-Hauptthread holen)."""

    def __init__(self, client: OllamaClient, modell: KatalogModell | str, installierte: tuple[str, ...], *,
                 bei_fortschritt: Callable[[Fortschritt], None], bei_ende: Callable[[str, str], None]):
        self.name = modell.name if isinstance(modell, KatalogModell) else str(modell)
        if ist_installiert(self.name, installierte):
            raise ValueError(f"„{self.name}“ ist bereits installiert – es wird nichts neu geladen.")
        self._client = client
        self._bei_fortschritt, self._bei_ende = bei_fortschritt, bei_ende
        self._abbruch = threading.Event()
        self.fortschritt = Fortschritt(self.name)
        self.laeuft_oder_wartet = False      # für Oberflächen: von Start bis zur angezeigten Rückmeldung
        self._thread = threading.Thread(target=self.ausfuehren, daemon=True, name=f"ollama-pull-{self.name}")

    def starten(self) -> None:
        """Im eigenen Thread ausführen (Alternative: ``ausfuehren`` in einem vorhandenen Arbeits-Thread)."""
        self._thread.start()

    def abbrechen(self) -> None:
        self._abbruch.set()
        self._client.cancel_current_request()

    @property
    def laeuft(self) -> bool:
        return self._thread.is_alive()

    def ausfuehren(self) -> None:
        """Blockiert bis zum Ende; meldet Fortschritt und Ergebnis über die Rückruffunktionen."""
        def zeile(daten: dict) -> None:
            self.fortschritt.zeile_verarbeiten(daten)
            self._bei_fortschritt(self.fortschritt)

        try:
            self._client.pull(self.name, on_progress=zeile, cancel_event=self._abbruch)
        except OllamaCancelled:
            self._bei_ende("abgebrochen", "Download abgebrochen. Bereits geladene Teile behält Ollama; ein neuer "
                                          "Versuch setzt dort fort.")
        except (OllamaError, ValueError) as exc:
            self._bei_ende("fehler", fehler_erklaeren(str(exc)))
        except Exception as exc:                 # noqa: BLE001 – nie ohne Rückmeldung enden
            self._bei_ende("fehler", fehler_erklaeren(f"{type(exc).__name__}: {exc}"))
        else:
            self._bei_ende("fertig", f"„{self.name}“ ist installiert und kann jetzt verwendet werden.")
