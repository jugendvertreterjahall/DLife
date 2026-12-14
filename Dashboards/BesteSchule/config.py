"""
Persistente Speicherung des beste.schule Personal-Access-Tokens.

Ziel (siehe Anforderung): Der Token muss nur EIN einziges Mal im Connect-
Bildschirm des BesteSchule-Tabs eingegeben werden. DLive findet ihn danach
bei jedem weiteren Start automatisch wieder, ohne erneute Eingabe.

Speicherung (geändert): ausschließlich im geschützten Speicher des jeweiligen
DLive-Kontos (``SecretStore`` – Windows DPAPI bzw. Schlüsselbund). Der Token
gibt vollen Lesezugriff auf Noten und Stundenplan und lag vorher

* ohne das Paket ``keyring`` als Klartext in ``beste_schule_zugang.json``,
* mit ``keyring`` unter einem installationsweiten Namen – mehrere DLive-Konten
  hätten sich denselben Token geteilt.

Altbestände werden beim ersten Laden übernommen: die Klartextdatei wird nach
erfolgreicher Übernahme gelöscht; ein alter Schlüsselbund-Eintrag wird nur für
den ursprünglichen Datenbestand (erstes Konto / Einzelnutzer) übernommen.

Ohne sicheren Speicher (Linux/macOS ohne ``keyring``) gilt der Token nur bis
zum Beenden von DLive; die Klartextdatei wird dann nicht mehr geschrieben.
"""

from pathlib import Path
from typing import Optional
import json
import logging

from src.core import paths
from src.infrastructure.security.secret_store import SecretStoreFehler, secret_store

log = logging.getLogger(__name__)

DIENST_NAME = "DLive-BesteSchule"      # nur noch für die Übernahme alter Schlüsselbund-Einträge
SCHLUESSEL_NAME = "api_token"
SPEICHER_SCHLUESSEL = "beste_schule/token"
UNTERORDNER_NAME = "BesteSchule_Ordner"
DATEI_NAME = "beste_schule_zugang.json"


def _konfig_ordner(data_pfad) -> Path:
    ordner = Path(data_pfad) / UNTERORDNER_NAME
    ordner.mkdir(parents=True, exist_ok=True)
    return ordner


def _konfig_datei(data_pfad) -> Path:
    return _konfig_ordner(data_pfad) / DATEI_NAME


def token_bereinigen(token: str) -> str:
    """Entfernt Leerraum und ein optional vorangestelltes 'Bearer '."""
    token = (token or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def speicher_ist_dauerhaft(data_pfad) -> bool:
    """False = kein sicherer Speicher vorhanden, der Token gilt nur für diese Sitzung."""
    return secret_store(Path(data_pfad)).dauerhaft


def _altbestand_uebernehmen(data_pfad) -> Optional[str]:
    """Liest Token aus den früheren Speicherorten und zieht ihn in den geschützten Speicher um."""
    store = secret_store(Path(data_pfad))
    token = None

    datei = _konfig_datei(data_pfad)
    if datei.exists():
        try:
            token = token_bereinigen(json.loads(datei.read_text(encoding="utf-8")).get("api_token") or "") or None
        except (json.JSONDecodeError, OSError, AttributeError):
            token = None

    ist_ursprungsbestand = Path(data_pfad).resolve() == paths.base_data_dir().resolve()
    keyring_modul = None
    if token is None and ist_ursprungsbestand:
        try:
            import keyring as keyring_modul  # optionales Paket
            token = token_bereinigen(keyring_modul.get_password(DIENST_NAME, SCHLUESSEL_NAME) or "") or None
        except Exception:      # kein Paket / kein Schlüsselbund-Dienst
            keyring_modul = None

    if token is None:
        return None
    try:
        store.set(SPEICHER_SCHLUESSEL, token)
        gesichert = store.get(SPEICHER_SCHLUESSEL) == token      # zurücklesen, bevor etwas gelöscht wird
    except (SecretStoreFehler, OSError):
        log.exception("beste.schule-Token konnte nicht in den geschützten Speicher übernommen werden")
        return token           # Altbestand bleibt unangetastet, bis die Übernahme gelingt
    if store.dauerhaft and gesichert:
        # Erst löschen, wenn der Token nachweislich sicher gespeichert ist.
        try:
            datei.unlink(missing_ok=True)
        except OSError:
            log.warning("Klartextdatei mit dem beste.schule-Token konnte nicht gelöscht werden: %s", datei)
        if keyring_modul is not None:
            try:
                keyring_modul.delete_password(DIENST_NAME, SCHLUESSEL_NAME)
            except Exception:
                pass
    return token


def token_laden(data_pfad) -> Optional[str]:
    """Liest den gespeicherten Token. Gibt None zurück, wenn noch keiner
    gespeichert wurde."""
    try:
        token = secret_store(Path(data_pfad)).get(SPEICHER_SCHLUESSEL)
    except SecretStoreFehler:
        token = ""
    return token or _altbestand_uebernehmen(data_pfad)


def token_speichern(data_pfad, token: str) -> None:
    """Speichert den Token im geschützten Speicher des Kontos."""
    secret_store(Path(data_pfad)).set(SPEICHER_SCHLUESSEL, token_bereinigen(token))
    datei = _konfig_datei(data_pfad)
    if datei.exists():          # alte Klartextkopie nicht neben dem neuen Eintrag liegen lassen
        try:
            datei.unlink()
        except OSError:
            log.warning("Alte Klartextdatei konnte nicht gelöscht werden: %s", datei)


def token_loeschen(data_pfad) -> None:
    """Entfernt den gespeicherten Token wieder (Button 'Verbindung trennen')."""
    try:
        secret_store(Path(data_pfad)).delete(SPEICHER_SCHLUESSEL)
    except SecretStoreFehler:
        pass
    datei = _konfig_datei(data_pfad)
    if datei.exists():
        try:
            datei.unlink()
        except OSError:
            pass
