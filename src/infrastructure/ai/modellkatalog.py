"""Ausgewählte lokale KI-Modelle für DLife und ihre Eignung für den jeweiligen Rechner (E41).

Die Auswahl deckt vier Hardwareklassen ab – von wenig Arbeitsspeicher ohne Grafikkarte bis zur eigenen Grafikkarte
mit viel Speicher. Größen sind ungefähre Downloadgrößen der Standardfassung im Ollama-Verzeichnis (Stand 12/2026;
die tatsächliche Größe zeigt der Download selbst). Lizenzangaben sind Kurzbezeichnungen – maßgeblich ist der
Lizenztext auf der Modellseite. Große Modelle werden nie mit DLife ausgeliefert, sondern nur auf Wunsch geladen.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.infrastructure.ai.rechner_profil import RechnerProfil

RESERVE_SYSTEM_GB = 4.0        # Windows, DLife und Browser brauchen auch Arbeitsspeicher
RESERVE_PLATTE_GB = 1.0        # Puffer beim Download
CPU_FLUESSIG_BIS_GB = 2.6      # bis zu dieser Downloadgröße antworten Modelle auch ohne Grafikkarte zügig


@dataclass(frozen=True, slots=True)
class KatalogModell:
    name: str                    # Ollama-Name zum Installieren
    titel: str
    beschreibung: str
    download_gb: float
    speicher_gb: float           # Arbeits- bzw. Grafikspeicher für den Betrieb (ungefähr)
    lizenz: str
    klasse: str                  # einstieg | alltag | leistung | stark
    werkzeuge: bool | None       # kann Jarvis-Aktionen ausführen (None: wird nach der Installation geprüft)
    erprobt: bool = False        # in DLife-Praxistests mit Jarvis verwendet (Handoff §9)

    @property
    def seite(self) -> str:
        return "https://ollama.com/library/" + self.name.split(":", 1)[0]

    @property
    def platz_gb(self) -> float:
        return round(self.download_gb + RESERVE_PLATTE_GB, 1)


KATALOG: tuple[KatalogModell, ...] = (
    KatalogModell("qwen2.5:0.5b", "Qwen 2.5 – 0,5 B", "Winzig und schnell, auch auf sehr schwachen Rechnern. Nur für "
                  "kurze Antworten und einfache Aufträge – die Qualität ist begrenzt.", 0.4, 1.5, "Apache 2.0",
                  "einstieg", True),
    KatalogModell("llama3.2:1b", "Llama 3.2 – 1 B", "Klein und sparsam für Rechner mit wenig Arbeitsspeicher. Gut für "
                  "Zusammenfassungen und einfache Jarvis-Aufträge.", 1.3, 3.0, "Llama 3.2 Community License",
                  "einstieg", True),
    KatalogModell("llama3.2:3b", "Llama 3.2 – 3 B", "Guter Allrounder für Laptops ohne eigene Grafikkarte. Versteht "
                  "Jarvis-Aufträge zuverlässig.", 2.0, 4.0, "Llama 3.2 Community License", "alltag", True, erprobt=True),
    KatalogModell("phi4-mini", "Phi-4 mini – 3,8 B", "Kompakt, stark bei Erklärungen und Logik. Läuft auf den meisten "
                  "aktuellen Laptops.", 2.5, 5.0, "MIT", "alltag", True),
    KatalogModell("qwen3.5:4b", "Qwen 3.5 – 4 B", "Neuere Generation mit gründlicherem Nachdenken bei schweren "
                  "Fragen. Braucht etwas mehr Speicher.", 3.4, 6.0, "Apache 2.0", "alltag", True),
    KatalogModell("qwen2.5:7b", "Qwen 2.5 – 7 B", "Deutlich bessere Antworten. Mit eigener Grafikkarte (ab 6 GB) "
                  "flüssig, ohne Grafikkarte eher langsam.", 4.7, 8.0, "Apache 2.0", "leistung", True, erprobt=True),
    KatalogModell("qwen3.5:9b", "Qwen 3.5 – 9 B", "Sehr gute Qualität für Lernen, Planen und Schreiben. Flüssig ab "
                  "etwa 10 GB Grafikspeicher, mit 8 GB etwas langsamer.", 6.6, 9.0, "Apache 2.0", "leistung", True, erprobt=True),
    KatalogModell("gemma4:12b", "Gemma 4 – 12 B", "Groß und vielseitig. Nur mit starker Grafikkarte (ab 10 GB) "
                  "sinnvoll.", 7.6, 12.0, "Gemma-Nutzungsbedingungen (Google)", "stark", None),
)

KLASSEN = {
    "einstieg": "Einstieg – wenig Arbeitsspeicher, keine eigene Grafikkarte",
    "alltag": "Alltag – normaler Laptop oder PC, integrierte Grafik",
    "leistung": "Leistung – eigene Grafikkarte mit 6–8 GB oder viel Arbeitsspeicher",
    "stark": "Stark – eigene Grafikkarte mit 10 GB oder mehr",
}

# Eignungsstufen, sortiert von gut nach schlecht
EMPFOHLEN, GUT, LANGSAM, ZU_GROSS, KEIN_PLATZ, UNBEKANNT = "empfohlen", "gut", "langsam", "zu_gross", "kein_platz", "unbekannt"
STUFEN_TEXT = {EMPFOHLEN: "Empfohlen", GUT: "Passt gut", LANGSAM: "Möglich, aber langsam", ZU_GROSS: "Zu groß",
               KEIN_PLATZ: "Zu wenig Speicherplatz", UNBEKANNT: "Nicht sicher einschätzbar"}


@dataclass(frozen=True, slots=True)
class Eignung:
    stufe: str
    text: str

    @property
    def installierbar(self) -> bool:
        return self.stufe != KEIN_PLATZ


def rechnerklasse(profil: RechnerProfil) -> str:
    if profil.vram_gb >= 10:
        return "stark"
    if profil.vram_gb >= 6 or (profil.ram_gb or 0) >= 32:
        return "leistung"
    if (profil.ram_gb or 0) >= 8:
        return "alltag"
    return "einstieg"


def bewerten(modell: KatalogModell, profil: RechnerProfil) -> Eignung:
    if profil.speicher_frei_gb is not None and profil.speicher_frei_gb < modell.platz_gb:
        return Eignung(KEIN_PLATZ, f"Nur {profil.speicher_frei_gb:g} GB frei – nötig sind etwa {modell.platz_gb:g} GB.")
    if profil.vram_gb and modell.speicher_gb <= profil.vram_gb:
        return Eignung(GUT, "Läuft flüssig auf deiner Grafikkarte.")
    if profil.ram_gb is None:
        return Eignung(UNBEKANNT, "Arbeitsspeicher nicht ermittelbar – im Zweifel ein kleines Modell wählen.")
    nutzbar = profil.ram_gb - min(RESERVE_SYSTEM_GB, profil.ram_gb / 2)
    if modell.speicher_gb > nutzbar:
        return Eignung(ZU_GROSS, f"Braucht etwa {modell.speicher_gb:g} GB Arbeitsspeicher – dein Rechner hat "
                                 f"{profil.ram_gb:g} GB, davon braucht Windows selbst einen Teil.")
    if modell.download_gb <= CPU_FLUESSIG_BIS_GB:
        return Eignung(GUT, "Läuft auch ohne Grafikkarte zügig.")
    return Eignung(LANGSAM, "Passt in den Arbeitsspeicher, antwortet ohne passende Grafikkarte aber spürbar langsamer.")


def empfehlung(profil: RechnerProfil, katalog: tuple[KatalogModell, ...] = KATALOG) -> KatalogModell | None:
    """Das beste Modell, das auf diesem Rechner gut läuft – sonst das kleinste, das überhaupt läuft."""
    gute = [m for m in katalog if bewerten(m, profil).stufe == GUT]
    if gute:
        return max(gute, key=lambda m: (m.erprobt, m.speicher_gb, m.werkzeuge is True))
    moegliche = [m for m in katalog if bewerten(m, profil).stufe in (LANGSAM, UNBEKANNT)]
    return min(moegliche, key=lambda m: m.speicher_gb) if moegliche else None


def eignung_mit_empfehlung(modell: KatalogModell, profil: RechnerProfil,
                           empfohlen: KatalogModell | None) -> Eignung:
    eignung = bewerten(modell, profil)
    if empfohlen is not None and modell.name == empfohlen.name and eignung.stufe in (GUT, LANGSAM, UNBEKANNT):
        return Eignung(EMPFOHLEN, eignung.text)
    return eignung


def ist_installiert(name: str, installierte: list[str] | tuple[str, ...]) -> bool:
    """``llama3.2:3b`` gilt als installiert, wenn Ollama es unter diesem Namen führt (``:latest`` ergänzt)."""
    gesucht = name if ":" in name else f"{name}:latest"
    vorhanden = {(n if ":" in n else f"{n}:latest").lower() for n in installierte}
    return gesucht.lower() in vorhanden
