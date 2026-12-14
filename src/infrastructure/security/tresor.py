"""Passwortmanager-Tresor (Arbeitsauftrag E34, Paket E, 11.12.2026).

Eine verschlüsselte Datei je DLive-Konto: ``<Datenordner>/Passwortmanager/tresor.json``.

Kryptografie – nur etablierte Verfahren aus ``cryptography``, nichts selbst erfunden:

* Schlüsselableitung aus dem Master-Passwort mit **Argon2id** (128 MiB, 3 Durchläufe, 4 Spuren; die Werte stehen in
  der Datei und lassen sich später erhöhen). Fehlt Argon2id in der mitgelieferten OpenSSL, **scrypt** (N=2^17, r=8).
* Der abgeleitete Schlüssel verpackt nur einen zufälligen 256-Bit-Datenschlüssel (AES-256-GCM); der verschlüsselt den
  Inhalt (AES-256-GCM, neue Zufalls-Nonce bei jedem Speichern). Kopfdaten (Format, Version, Verfahren und Werte) sind
  als zusätzliche authentifizierte Daten gebunden – wer sie verändert, macht die Datei unlesbar, statt den Schutz zu
  schwächen. Master-Passwort ändern erzeugt neues Salz UND neuen Datenschlüssel (alte Kopien helfen nicht weiter).
* Speichern atomar (temporäre Datei, fsync, ersetzen), erst nach erfolgreicher Probe-Entschlüsselung; die vorige
  Fassung bleibt als ``tresor.json.bak``. Schlägt das Speichern fehl, bleibt auch der Stand im Speicher unverändert.

Grenzen, ehrlich benannt: Python kann Speicher nicht gezielt überschreiben – „Sperren“ verwirft Schlüssel und
Einträge, Kopien können aber bis zur Speicherbereinigung im Arbeitsspeicher liegen. Ohne Master-Passwort gibt es
keine Wiederherstellung. Inhalte und Passwörter erscheinen nie in Protokollen, Fehlermeldungen oder ``repr``.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
import shutil
import string
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FORMAT = "DLive-Tresor"
VERSION = 1
DATEINAME = "tresor.json"
MIN_MASTER = 10
AUTO_SPERRE_SEKUNDEN = 300
ARGON2_STANDARD = {"name": "argon2id", "iterationen": 3, "speicher_kib": 128 * 1024, "spuren": 4}
SCRYPT_STANDARD = {"name": "scrypt", "n": 2 ** 17, "r": 8, "p": 1}
_GRENZEN = {"titel": 200, "benutzer": 300, "passwort": 1000, "url": 2000, "notiz": 20000}
_SONDERZEICHEN = "!#$%&()*+,-.:;<=>?@[]^_{}~"


class TresorFehler(Exception):
    """Für Menschen formulierte Meldung – nie mit Inhalten oder Passwörtern."""


class FalschesMasterPasswort(TresorFehler):
    pass


@dataclass(frozen=True)
class Eintrag:
    id: str
    titel: str
    benutzer: str = ""
    passwort: str = ""
    url: str = ""
    notiz: str = ""
    erstellt: str = ""
    geaendert: str = ""

    def __repr__(self) -> str:                       # nie das Passwort in Ausgaben oder Protokollen
        return f"Eintrag(id={self.id!r}, titel={self.titel!r}, benutzer={self.benutzer!r}, passwort=***)"


_FELDER = {f.name for f in fields(Eintrag)}


def _b64(daten: bytes) -> str:
    return base64.b64encode(daten).decode("ascii")


def _b64d(text: Any) -> bytes:
    try:
        return base64.b64decode(str(text), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise TresorFehler("Die Tresor-Datei ist beschädigt.") from exc


def _aad(kopf: dict[str, Any]) -> bytes:
    """Kopfdaten, die mit verschlüsselt geprüft werden (Format, Version, Verfahren samt Werten und Salz)."""
    return json.dumps({"format": kopf["format"], "version": kopf["version"], "kdf": kopf["kdf"]},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def argon2_verfuegbar() -> bool:
    try:
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
        Argon2id(salt=b"0" * 16, length=32, iterations=1, lanes=1, memory_cost=8).derive(b"probe")
        return True
    except (ImportError, UnsupportedAlgorithm):
        return False


def _ableiten(passwort: str, kdf: dict[str, Any]) -> bytes:
    salz = _b64d(kdf.get("salz", ""))
    daten = passwort.encode("utf-8")
    try:
        if kdf.get("name") == "argon2id":
            werte = int(kdf["iterationen"]), int(kdf["speicher_kib"]), int(kdf["spuren"])
            if not (1 <= werte[0] <= 100 and 8 <= werte[1] <= 4 * 1024 * 1024 and 1 <= werte[2] <= 64):
                raise TresorFehler("Die Tresor-Datei ist beschädigt (ungültige Werte).")
            from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
            return Argon2id(salt=salz, length=32, iterations=werte[0], memory_cost=werte[1], lanes=werte[2]).derive(daten)
        if kdf.get("name") == "scrypt":
            n, r, p = int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
            if not (2 ** 10 <= n <= 2 ** 22 and 1 <= r <= 32 and 1 <= p <= 16):
                raise TresorFehler("Die Tresor-Datei ist beschädigt (ungültige Werte).")
            from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
            return Scrypt(salt=salz, length=32, n=n, r=r, p=p).derive(daten)
    except (KeyError, TypeError, ValueError) as exc:
        raise TresorFehler("Die Tresor-Datei ist beschädigt (Schlüsselableitung).") from exc
    except UnsupportedAlgorithm as exc:
        raise TresorFehler("Diese Tresor-Datei braucht ein Verfahren, das diese Installation nicht kann.") from exc
    raise TresorFehler("Unbekanntes Verfahren in der Tresor-Datei – mit dieser DLive-Version nicht lesbar.")


def master_pruefen(master: str) -> None:
    if len(master) < MIN_MASTER:
        raise TresorFehler(f"Das Master-Passwort braucht mindestens {MIN_MASTER} Zeichen.")
    if len(set(master)) < 4:
        raise TresorFehler("Das Master-Passwort ist zu einfach (zu wenige verschiedene Zeichen).")


def staerke(master: str) -> str:
    """Grobe, ehrliche Einschätzung für die Oberfläche (keine Garantie)."""
    klassen = sum(any(c in g for c in master) for g in (string.ascii_lowercase, string.ascii_uppercase, string.digits))
    klassen += any(not c.isalnum() for c in master)
    if len(master) < MIN_MASTER:
        return f"zu kurz (mindestens {MIN_MASTER} Zeichen)"
    if (len(master) >= 16 and klassen >= 3) or len(master) >= 22:
        return "stark"
    return "mittel – länger ist besser (z. B. ein Satz aus mehreren Wörtern)"


def passwort_erzeugen(laenge: int = 20, *, sonderzeichen: bool = True) -> str:
    """Zufallspasswort (``secrets``) mit Klein-, Großbuchstaben, Ziffern und – auf Wunsch – Sonderzeichen."""
    laenge = max(12, min(int(laenge), 128))
    gruppen = [string.ascii_lowercase, string.ascii_uppercase, string.digits] + ([_SONDERZEICHEN] if sonderzeichen else [])
    alle = "".join(gruppen)
    while True:
        kandidat = "".join(secrets.choice(alle) for _ in range(laenge))
        if all(any(c in gruppe for c in kandidat) for gruppe in gruppen):
            return kandidat


def _jetzt() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomar_schreiben(pfad: Path, roh: bytes, *, sicherung: bool = True) -> None:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    temporaer = pfad.with_name(pfad.name + ".tmp")
    with open(temporaer, "wb") as datei:
        datei.write(roh)
        datei.flush()
        os.fsync(datei.fileno())
    if sicherung and pfad.exists():
        shutil.copy2(pfad, pfad.with_name(pfad.name + ".bak"))
    os.replace(temporaer, pfad)


class Tresor:
    def __init__(self, ordner: Path, *, uhr: Callable[[], float] = time.monotonic, kdf: dict[str, Any] | None = None):
        self.ordner = Path(ordner)
        self.pfad = self.ordner / DATEINAME
        self._uhr = uhr
        self._kdf_vorgabe = kdf                     # nur für Tests (schnellere Werte); sonst Argon2id-Standard
        self.auto_sperre = AUTO_SPERRE_SEKUNDEN
        self._schluessel: bytes | None = None       # Datenschlüssel (nur entsperrt)
        self._kopf: dict[str, Any] | None = None
        self._huelle: dict[str, str] | None = None  # verpackter Datenschlüssel
        self._eintraege: dict[str, Eintrag] = {}
        self._zuletzt_aktiv = 0.0
        self._fehlversuche = 0
        self._warten_bis = 0.0

    # ------------------------------------------------------------------ Zustand
    @property
    def vorhanden(self) -> bool:
        return self.pfad.exists()

    @property
    def entsperrt(self) -> bool:
        if self._schluessel is not None and self._uhr() - self._zuletzt_aktiv > self.auto_sperre:
            self.sperren()                          # Auto-Sperre nach Untätigkeit
        return self._schluessel is not None

    @property
    def anzahl(self) -> int | None:
        """Zahl der Einträge, wenn entsperrt (sonst None) – zählt NICHT als Tätigkeit (Anzeige auf der Startseite)."""
        return len(self._eintraege) if self.entsperrt else None

    def aktiv(self) -> None:
        """Vom Nutzer ausgelöste Tätigkeit – schiebt die Auto-Sperre hinaus."""
        if self._schluessel is not None:
            self._zuletzt_aktiv = self._uhr()

    def sperren(self) -> None:
        self._schluessel = self._huelle = None
        self._eintraege = {}

    def _pruefen(self) -> None:
        if not self.entsperrt:
            raise TresorFehler("Der Tresor ist gesperrt.")
        self.aktiv()

    def _neue_kdf(self) -> dict[str, Any]:
        vorlage = self._kdf_vorgabe or (ARGON2_STANDARD if argon2_verfuegbar() else SCRYPT_STANDARD)
        return {**vorlage, "salz": _b64(os.urandom(16))}

    # ------------------------------------------------------------------ Anlegen, Entsperren
    def anlegen(self, master: str) -> None:
        if self.vorhanden:
            raise TresorFehler("Es gibt schon einen Tresor – bitte mit dem Master-Passwort entsperren.")
        master_pruefen(master)
        self._neu_verschluesseln(master, {})

    def _neu_verschluesseln(self, master: str, eintraege: dict[str, Eintrag]) -> None:
        """Neues Salz, neuer Datenschlüssel; schreibt die Datei und lässt den Tresor entsperrt."""
        kopf = {"format": FORMAT, "version": VERSION, "kdf": self._neue_kdf()}
        schluessel = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        huelle = {"nonce": _b64(nonce),
                  "daten": _b64(AESGCM(_ableiten(master, kopf["kdf"])).encrypt(nonce, schluessel, _aad(kopf)))}
        self._speichern_als(kopf, huelle, schluessel, eintraege, sicherung=False)
        self._kopf, self._huelle, self._schluessel, self._eintraege = kopf, huelle, schluessel, dict(eintraege)
        self._zuletzt_aktiv = self._uhr()

    def _datei_lesen(self, pfad: Path | None = None) -> dict[str, Any]:
        pfad = pfad or self.pfad
        try:
            daten = json.loads(Path(pfad).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TresorFehler("Es gibt noch keinen Tresor.") from exc
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise TresorFehler("Die Tresor-Datei ist unlesbar. Die vorige Fassung liegt in „tresor.json.bak“.") from exc
        if not isinstance(daten, dict) or daten.get("format") != FORMAT:
            raise TresorFehler("Das ist keine DLive-Tresor-Datei.")
        if daten.get("version") != VERSION:
            raise TresorFehler("Diese Tresor-Datei stammt aus einer anderen DLive-Version und ist hier nicht lesbar.")
        return daten

    @staticmethod
    def _entschluesseln(daten: dict[str, Any], master: str) -> tuple[dict, dict, bytes, dict[str, Eintrag]]:
        kopf = {"format": daten["format"], "version": daten["version"], "kdf": daten.get("kdf") or {}}
        huelle, inhalt = daten.get("schluessel") or {}, daten.get("inhalt") or {}
        aad = _aad(kopf)
        try:
            schluessel = AESGCM(_ableiten(master, kopf["kdf"])).decrypt(_b64d(huelle.get("nonce")),
                                                                        _b64d(huelle.get("daten")), aad)
        except InvalidTag:
            raise FalschesMasterPasswort("Das Master-Passwort stimmt nicht.") from None
        try:
            klartext = AESGCM(schluessel).decrypt(_b64d(inhalt.get("nonce")), _b64d(inhalt.get("daten")), aad)
            roh = json.loads(klartext.decode("utf-8"))
            eintraege = {}
            for e in roh.get("eintraege", []):
                eintrag = Eintrag(**{k: str(v) for k, v in e.items() if k in _FELDER})
                eintraege[eintrag.id] = eintrag
        except (InvalidTag, ValueError, TypeError, AttributeError):
            raise TresorFehler("Der Inhalt der Tresor-Datei ist beschädigt. Die vorige Fassung liegt in "
                               "„tresor.json.bak“.") from None
        return kopf, {"nonce": huelle["nonce"], "daten": huelle["daten"]}, schluessel, eintraege

    def entsperren(self, master: str) -> None:
        jetzt = self._uhr()
        if jetzt < self._warten_bis:
            raise TresorFehler(f"Zu viele Fehlversuche – bitte noch {int(self._warten_bis - jetzt) + 1} Sekunden warten.")
        daten = self._datei_lesen()
        try:
            kopf, huelle, schluessel, eintraege = self._entschluesseln(daten, master)
        except FalschesMasterPasswort:
            self._fehlversuche += 1
            if self._fehlversuche >= 3:             # ab dem 3. Fehlversuch wachsende Wartezeit (2, 4, 8 … höchstens 60 s)
                self._warten_bis = self._uhr() + min(60, 2 ** (self._fehlversuche - 2))
            raise
        self._fehlversuche, self._warten_bis = 0, 0.0
        self._kopf, self._huelle, self._schluessel, self._eintraege = kopf, huelle, schluessel, eintraege
        self._zuletzt_aktiv = self._uhr()

    # ------------------------------------------------------------------ Speichern
    def _speichern_als(self, kopf: dict, huelle: dict, schluessel: bytes, eintraege: dict[str, Eintrag], *,
                       sicherung: bool = True) -> None:
        nonce = os.urandom(12)
        klartext = json.dumps({"eintraege": [asdict(e) for e in sorted(eintraege.values(), key=lambda e: e.id)]},
                              ensure_ascii=False).encode("utf-8")
        datei = {**kopf, "schluessel": huelle,
                 "inhalt": {"nonce": _b64(nonce), "daten": _b64(AESGCM(schluessel).encrypt(nonce, klartext, _aad(kopf)))}}
        roh = json.dumps(datei, indent=1, ensure_ascii=True).encode("ascii")
        probe = json.loads(roh)                     # Probe: lässt sich genau das Geschriebene wieder lesen?
        if AESGCM(schluessel).decrypt(_b64d(probe["inhalt"]["nonce"]), _b64d(probe["inhalt"]["daten"]),
                                      _aad(probe)) != klartext:
            raise TresorFehler("Interner Fehler beim Verschlüsseln – nichts gespeichert.")
        try:
            _atomar_schreiben(self.pfad, roh, sicherung=sicherung)
        except OSError as exc:
            raise TresorFehler(f"Speichern fehlgeschlagen ({type(exc).__name__}) – nichts geändert.") from exc

    def _uebernehmen(self, neu: dict[str, Eintrag]) -> None:
        """Erst speichern, dann übernehmen – scheitert das Speichern, bleibt alles wie es war."""
        self._speichern_als(self._kopf, self._huelle, self._schluessel, neu)
        self._eintraege = neu

    # ------------------------------------------------------------------ Einträge
    def eintraege(self, suche: str = "") -> list[Eintrag]:
        self._pruefen()
        woerter = suche.casefold().split()
        treffer = [e for e in self._eintraege.values()
                   if all(w in f"{e.titel} {e.benutzer} {e.url}".casefold() for w in woerter)]
        return sorted(treffer, key=lambda e: (e.titel.casefold(), e.benutzer.casefold()))

    def eintrag(self, eintrag_id: str) -> Eintrag:
        self._pruefen()
        try:
            return self._eintraege[eintrag_id]
        except KeyError:
            raise TresorFehler("Diesen Eintrag gibt es nicht mehr.") from None

    @staticmethod
    def _bereinigt(felder: dict[str, Any]) -> dict[str, str]:
        sauber = {}
        for name, wert in felder.items():
            if name not in _GRENZEN:
                raise TresorFehler(f"Unbekanntes Feld „{name}“.")
            text = str(wert or "")
            text = text.strip() if name in ("titel", "benutzer", "url") else text
            if name != "notiz" and any(c in text for c in "\r\n\x00"):
                raise TresorFehler("Zeilenumbrüche sind nur in der Notiz erlaubt.")
            if len(text) > _GRENZEN[name]:
                raise TresorFehler(f"„{name.capitalize()}“ ist zu lang (höchstens {_GRENZEN[name]} Zeichen).")
            sauber[name] = text
        return sauber

    def hinzufuegen(self, titel: str, benutzer: str = "", passwort: str = "", url: str = "", notiz: str = "") -> Eintrag:
        self._pruefen()
        felder = self._bereinigt({"titel": titel, "benutzer": benutzer, "passwort": passwort, "url": url, "notiz": notiz})
        if not felder["titel"]:
            raise TresorFehler("Bitte einen Titel eingeben (z. B. „web.de“).")
        jetzt = _jetzt()
        eintrag = Eintrag(id=uuid.uuid4().hex, erstellt=jetzt, geaendert=jetzt, **felder)
        self._uebernehmen({**self._eintraege, eintrag.id: eintrag})
        return eintrag

    def aendern(self, eintrag_id: str, **felder: Any) -> Eintrag:
        alt = self.eintrag(eintrag_id)
        sauber = self._bereinigt(felder)
        if "titel" in sauber and not sauber["titel"]:
            raise TresorFehler("Der Titel darf nicht leer sein.")
        neu = replace(alt, **sauber, geaendert=_jetzt())
        self._uebernehmen({**self._eintraege, eintrag_id: neu})
        return neu

    def loeschen(self, eintrag_id: str) -> None:
        self.eintrag(eintrag_id)
        self._uebernehmen({k: v for k, v in self._eintraege.items() if k != eintrag_id})

    # ------------------------------------------------------------------ Master-Passwort, Sicherung
    def master_aendern(self, alt: str, neu: str) -> None:
        """Prüft das alte Passwort an der Datei, verschlüsselt alles mit neuem Salz und neuem Datenschlüssel und
        ersetzt die Sicherungskopie (damit keine Fassung mit dem alten Passwort zurückbleibt)."""
        self._pruefen()
        master_pruefen(neu)
        self._entschluesseln(self._datei_lesen(), alt)            # falsches altes Passwort → Fehler, nichts geändert
        self._neu_verschluesseln(neu, self._eintraege)
        shutil.copy2(self.pfad, self.pfad.with_name(self.pfad.name + ".bak"))

    def exportieren(self, ziel: Path) -> Path:
        """Kopie der verschlüsselten Datei (bleibt mit dem Master-Passwort geschützt)."""
        self._pruefen()
        ziel = Path(ziel)
        if ziel.resolve() == self.pfad.resolve():
            raise TresorFehler("Bitte einen anderen Speicherort als den Tresor selbst wählen.")
        try:
            _atomar_schreiben(ziel, self.pfad.read_bytes(), sicherung=False)
        except OSError as exc:
            raise TresorFehler(f"Sicherung nicht möglich ({type(exc).__name__}).") from exc
        return ziel

    def importieren(self, quelle: Path, master: str) -> int:
        """Stellt eine Sicherung wieder her (ersetzt den aktuellen Tresor; der bisherige bleibt als .bak).
        ``master`` ist das Passwort der Sicherung; danach gilt es auch für den Tresor. → Anzahl der Einträge."""
        if self.vorhanden and not self.entsperrt:
            raise TresorFehler("Zum Wiederherstellen bitte zuerst den aktuellen Tresor entsperren.")
        daten = self._datei_lesen(Path(quelle))
        kopf, huelle, schluessel, eintraege = self._entschluesseln(daten, master)
        try:
            _atomar_schreiben(self.pfad, json.dumps(daten, indent=1, ensure_ascii=True).encode("ascii"))
        except OSError as exc:
            raise TresorFehler(f"Wiederherstellen fehlgeschlagen ({type(exc).__name__}) – nichts geändert.") from exc
        self._kopf, self._huelle, self._schluessel, self._eintraege = kopf, huelle, schluessel, eintraege
        self._zuletzt_aktiv = self._uhr()
        return len(eintraege)
