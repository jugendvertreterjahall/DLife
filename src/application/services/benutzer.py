"""Benutzerkonten, Rollen, Anmeldung, Sitzungsübergabe und Admin-Audit.

Speicherort: ``Daten/System/dlive_system.db`` (installationsweit, nie Teil eines
Nutzer-Backups). Enthält ausschließlich Verwaltungsdaten – keine Inhalte.

Betriebsarten:
* **Einzelnutzer** (Auslieferungszustand): Es gibt kein Konto, DLife startet ohne
  Anmeldung. Wer DLife benutzt, verwaltet seine eigenen Daten – es gibt keine
  Administrator-Registrierung und kein Standardkonto/-passwort.
* **Mit Passwort geschützt**: Das erste Konto ist das **Besitzerkonto** (intern
  Rolle ``admin``, ``primaer``) und behält den bisherigen Datenbestand
  (``Daten/``). Danach verlangt jeder Start eine Anmeldung. Weitere Konten legt nur
  die Verwaltung an – immer ohne Verwaltungsrechte (``ROLLEN_BEIM_ANLEGEN``) und mit
  eigenem Ordner ``Daten/Benutzer/<id>/``.

Rechtekonzept (E41): Verwaltungsrechte („Mitverwaltung“) vergibt ausschließlich der
Besitzer, und nur nach erneuter Eingabe seines Passworts; jede Vergabe steht im Audit.
Die Rolle des Besitzers selbst lässt sich nicht ändern. Bereits bestehende
Verwaltungskonten behalten ihre Rechte.

Sicherheitsgrenze (siehe docs/SECURITY.md): Die Trennung wirkt innerhalb von
DLive. Wer am selben Betriebssystem-Konto Dateizugriff hat, kann fremde
DLive-Ordner im Dateisystem öffnen – dagegen hilft nur Verschlüsselung je Konto
(Roadmap) oder getrennte Betriebssystem-Konten.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import shutil
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from src.core import paths
from src.infrastructure.security import passwords

log = logging.getLogger(__name__)

DB_NAME = "dlive_system.db"

# --------------------------------------------------------------------------- Rollen & Rechte
RECHT_NUTZER_VERWALTEN = "admin.nutzer_verwalten"
RECHT_SYSTEM_EINSEHEN = "admin.system_einsehen"
RECHT_KI_CLOUD = "ki.cloud"
RECHT_KOMMUNIKATION = "modul.kommunikation"
RECHT_JARVIS = "modul.jarvis"
RECHT_DATEN_VERWALTEN = "daten.verwalten"          # Backup, Wiederherstellung, eigene Daten löschen

ROLLEN: dict[str, dict[str, object]] = {
    "admin": {
        "titel": "Mitverwaltung (alle Rechte)",
        "rechte": frozenset({RECHT_NUTZER_VERWALTEN, RECHT_SYSTEM_EINSEHEN, RECHT_KI_CLOUD,
                             RECHT_KOMMUNIKATION, RECHT_JARVIS, RECHT_DATEN_VERWALTEN}),
    },
    "standard": {
        "titel": "Standardnutzer",
        "rechte": frozenset({RECHT_KI_CLOUD, RECHT_KOMMUNIKATION, RECHT_JARVIS, RECHT_DATEN_VERWALTEN}),
    },
    # Für betreute Konten (z. B. jüngere Familienmitglieder, spätere Organisationsversion):
    "eingeschraenkt": {
        "titel": "Eingeschränkt (nur lokale KI, keine Kommunikation)",
        "rechte": frozenset({RECHT_JARVIS}),
    },
}
#: Rollen, die ein neues Konto bekommen darf – Verwaltungsrechte nie beim Anlegen (E41).
ROLLEN_BEIM_ANLEGEN = ("standard", "eingeschraenkt")
BESITZER_TITEL = "Besitzer"
#: Seiten der Seitenleiste, die ein Recht voraussetzen. Alles andere steht jedem Konto offen.
SEITEN_RECHTE = {"Kommunikation": RECHT_KOMMUNIKATION, "Jarvis": RECHT_JARVIS}

MAX_FEHLVERSUCHE = 5
SPERRDAUER = timedelta(minutes=5)
SITZUNG_GUELTIG = timedelta(seconds=90)
_NAME = re.compile(r"^[A-Za-z0-9ÄÖÜäöüß][A-Za-z0-9ÄÖÜäöüß ._-]{1,30}[A-Za-z0-9ÄÖÜäöüß]$")
# Wird verifiziert, wenn es den Nutzer nicht gibt – damit die Antwortzeit nichts verrät.
_ATTRAPPEN_HASH = passwords.passwort_hashen(secrets.token_urlsafe(16))


class BenutzerFehler(ValueError):
    """Eingabe oder Vorgang ist nicht zulässig (Text ist für den Nutzer bestimmt)."""


class AnmeldungFehlgeschlagen(BenutzerFehler):
    pass


@dataclass(frozen=True, slots=True)
class Benutzer:
    id: str
    name: str
    rolle: str
    aktiv: bool = True
    primaer: bool = False
    erstellt: str = ""
    letzte_anmeldung: str = ""

    def darf(self, recht: str) -> bool:
        return self.aktiv and recht in ROLLEN.get(self.rolle, {}).get("rechte", frozenset())

    @property
    def ist_admin(self) -> bool:
        return self.darf(RECHT_NUTZER_VERWALTEN)

    @property
    def ist_besitzer(self) -> bool:
        return self.primaer and self.rolle == "admin"

    @property
    def rollen_titel(self) -> str:
        if self.ist_besitzer:
            return BESITZER_TITEL
        return str(ROLLEN.get(self.rolle, {}).get("titel", self.rolle))

    @property
    def datenordner(self) -> Path:
        return paths.data_dir_for_user(self.id, is_primary=self.primaer)


#: Einzelnutzer-Betrieb: kein Konto vorhanden, ohne Anmeldung – verwaltet nur die eigenen Daten dieses Rechners.
LOKALER_NUTZER = Benutzer(id="lokal", name="Lokaler Nutzer", rolle="admin", primaer=True)


def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


class BenutzerVerwaltung:
    def __init__(self, db_pfad: Path | None = None, uhr: Callable[[], datetime] = _jetzt):
        self._pfad = Path(db_pfad) if db_pfad else paths.system_dir() / DB_NAME
        self._pfad.parent.mkdir(parents=True, exist_ok=True)
        self._uhr = uhr
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._pfad, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS benutzer (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    passwort_hash TEXT NOT NULL,
                    rolle TEXT NOT NULL,
                    aktiv INTEGER NOT NULL DEFAULT 1,
                    primaer INTEGER NOT NULL DEFAULT 0,
                    erstellt TEXT NOT NULL,
                    letzte_anmeldung TEXT NOT NULL DEFAULT '',
                    fehlversuche INTEGER NOT NULL DEFAULT 0,
                    gesperrt_bis TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS sitzungen (
                    token_hash TEXT PRIMARY KEY,
                    benutzer_id TEXT NOT NULL,
                    laeuft_ab TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    zeit TEXT NOT NULL,
                    akteur TEXT NOT NULL,
                    aktion TEXT NOT NULL,
                    ziel TEXT NOT NULL DEFAULT '',
                    details TEXT NOT NULL DEFAULT ''
                );
            """)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ Hilfen
    @staticmethod
    def _aus_zeile(zeile: sqlite3.Row) -> Benutzer:
        return Benutzer(
            id=zeile["id"], name=zeile["name"], rolle=zeile["rolle"], aktiv=bool(zeile["aktiv"]),
            primaer=bool(zeile["primaer"]), erstellt=zeile["erstellt"], letzte_anmeldung=zeile["letzte_anmeldung"],
        )

    def _audit(self, akteur: str, aktion: str, ziel: str = "", details: str = "") -> None:
        self._conn.execute(
            "INSERT INTO audit (zeit, akteur, aktion, ziel, details) VALUES (?,?,?,?,?)",
            (self._uhr().isoformat(timespec="seconds"), akteur, aktion, ziel, details),
        )

    @staticmethod
    def _name_pruefen(name: str) -> str:
        name = " ".join((name or "").split())
        if not _NAME.match(name):
            raise BenutzerFehler("Der Benutzername braucht 3–32 Zeichen (Buchstaben, Ziffern, Leerzeichen, . _ -).")
        return name

    @staticmethod
    def _recht(akteur: Benutzer, recht: str) -> None:
        if not akteur.darf(recht):
            raise PermissionError("Dafür fehlt diesem Konto die Berechtigung.")

    def _zeile(self, benutzer_id: str) -> sqlite3.Row:
        zeile = self._conn.execute("SELECT * FROM benutzer WHERE id = ?", (benutzer_id,)).fetchone()
        if zeile is None:
            raise BenutzerFehler("Dieses Konto gibt es nicht (mehr).")
        return zeile

    def _aktive_admins(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM benutzer WHERE rolle = 'admin' AND aktiv = 1").fetchone()[0]

    # ------------------------------------------------------------------ Abfragen
    def hat_konten(self) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM benutzer LIMIT 1").fetchone() is not None

    def anzahl(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM benutzer").fetchone()[0]

    def namen(self) -> list[str]:
        """Nur für den Anmeldebildschirm: aktive Kontonamen."""
        with self._lock:
            return [z["name"] for z in self._conn.execute("SELECT name FROM benutzer WHERE aktiv = 1 ORDER BY name")]

    def liste(self, akteur: Benutzer) -> list[Benutzer]:
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        with self._lock:
            return [self._aus_zeile(z) for z in self._conn.execute("SELECT * FROM benutzer ORDER BY primaer DESC, name")]

    def holen(self, benutzer_id: str) -> Benutzer:
        with self._lock:
            return self._aus_zeile(self._zeile(benutzer_id))

    # ------------------------------------------------------------------ Konten anlegen
    def ersteinrichtung(self, name: str, passwort: str) -> Benutzer:
        """Erstes Konto = Besitzerkonto: verwaltet DLife und übernimmt den bisherigen Datenbestand."""
        with self._lock:
            if self.hat_konten():
                raise BenutzerFehler("Die Ersteinrichtung ist bereits abgeschlossen.")
            return self._anlegen(name, passwort, "admin", primaer=True, akteur="ersteinrichtung")

    def konto_anlegen(self, akteur: Benutzer, name: str, passwort: str, rolle: str = "standard") -> Benutzer:
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        if rolle in ROLLEN and rolle not in ROLLEN_BEIM_ANLEGEN:
            raise BenutzerFehler("Neue Konten bekommen keine Verwaltungsrechte. Bei Bedarf kann der Besitzer ein "
                                 "bestehendes Konto später mit seinem Passwort hochstufen.")
        with self._lock:
            return self._anlegen(name, passwort, rolle, primaer=False, akteur=akteur.name)

    def _anlegen(self, name: str, passwort: str, rolle: str, *, primaer: bool, akteur: str) -> Benutzer:
        name = self._name_pruefen(name)
        if rolle not in ROLLEN:
            raise BenutzerFehler("Unbekannte Rolle.")
        passwords.passwort_pruefen(passwort, name)
        benutzer_id = uuid.uuid4().hex
        try:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO benutzer (id, name, passwort_hash, rolle, primaer, erstellt) VALUES (?,?,?,?,?,?)",
                    (benutzer_id, name, passwords.passwort_hashen(passwort), rolle, int(primaer),
                     self._uhr().isoformat(timespec="seconds")),
                )
                self._audit(akteur, "konto_angelegt", name, f"rolle={rolle}")
        except sqlite3.IntegrityError as exc:
            raise BenutzerFehler("Diesen Benutzernamen gibt es schon.") from exc
        benutzer = self.holen(benutzer_id)
        benutzer.datenordner.mkdir(parents=True, exist_ok=True)
        return benutzer

    # ------------------------------------------------------------------ Anmeldung
    def anmelden(self, name: str, passwort: str) -> Benutzer:
        """Prüft Name/Passwort. Fehlermeldungen verraten nicht, ob es das Konto gibt."""
        fehler = AnmeldungFehlgeschlagen("Benutzername oder Passwort stimmt nicht.")
        with self._lock:
            zeile = self._conn.execute("SELECT * FROM benutzer WHERE name = ?", (" ".join((name or "").split()),)).fetchone()
            if zeile is None:
                passwords.passwort_verifizieren(passwort or "", _ATTRAPPEN_HASH)
                raise fehler
            jetzt = self._uhr()
            if zeile["gesperrt_bis"] and datetime.fromisoformat(zeile["gesperrt_bis"]) > jetzt:
                rest = int((datetime.fromisoformat(zeile["gesperrt_bis"]) - jetzt).total_seconds() // 60) + 1
                raise AnmeldungFehlgeschlagen(f"Zu viele Fehlversuche. Bitte in etwa {rest} Minute(n) erneut versuchen.")
            if not passwords.passwort_verifizieren(passwort or "", zeile["passwort_hash"]):
                versuche = zeile["fehlversuche"] + 1
                gesperrt = (jetzt + SPERRDAUER).isoformat() if versuche >= MAX_FEHLVERSUCHE else ""
                with self._conn:
                    self._conn.execute("UPDATE benutzer SET fehlversuche = ?, gesperrt_bis = ? WHERE id = ?",
                                       (0 if gesperrt else versuche, gesperrt, zeile["id"]))
                    if gesperrt:
                        self._audit(zeile["name"], "anmeldung_gesperrt", zeile["name"], f"{MAX_FEHLVERSUCHE} Fehlversuche")
                raise fehler
            if not zeile["aktiv"]:
                raise AnmeldungFehlgeschlagen("Dieses Konto ist deaktiviert. Bitte an den Administrator wenden.")
            with self._conn:
                neuer_hash = passwords.passwort_hashen(passwort) if passwords.braucht_neuen_hash(zeile["passwort_hash"]) else zeile["passwort_hash"]
                self._conn.execute(
                    "UPDATE benutzer SET fehlversuche = 0, gesperrt_bis = '', letzte_anmeldung = ?, passwort_hash = ? WHERE id = ?",
                    (jetzt.isoformat(timespec="seconds"), neuer_hash, zeile["id"]),
                )
            return self.holen(zeile["id"])

    # ------------------------------------------------------------------ Sitzungsübergabe Launcher → App
    def sitzung_ausstellen(self, benutzer: Benutzer) -> str:
        """Einmal-Token für den Start der Anwendung. Gespeichert wird nur sein Hash."""
        token = secrets.token_urlsafe(32)
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sitzungen WHERE laeuft_ab < ?", (self._uhr().isoformat(),))
            self._conn.execute(
                "INSERT INTO sitzungen (token_hash, benutzer_id, laeuft_ab) VALUES (?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), benutzer.id, (self._uhr() + SITZUNG_GUELTIG).isoformat()),
            )
        return token

    def sitzung_einloesen(self, token: str) -> Benutzer | None:
        """Gibt den Nutzer zurück und entwertet das Token. ``None`` bei ungültig/abgelaufen/benutzt."""
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self._lock, self._conn:
            zeile = self._conn.execute("SELECT * FROM sitzungen WHERE token_hash = ?", (token_hash,)).fetchone()
            self._conn.execute("DELETE FROM sitzungen WHERE token_hash = ?", (token_hash,))
            if zeile is None or datetime.fromisoformat(zeile["laeuft_ab"]) < self._uhr():
                return None
            nutzer = self._conn.execute("SELECT * FROM benutzer WHERE id = ? AND aktiv = 1", (zeile["benutzer_id"],)).fetchone()
            return self._aus_zeile(nutzer) if nutzer else None

    # ------------------------------------------------------------------ Verwaltung
    def passwort_aendern(self, benutzer: Benutzer, altes: str, neues: str) -> None:
        with self._lock:
            zeile = self._zeile(benutzer.id)
            if not passwords.passwort_verifizieren(altes or "", zeile["passwort_hash"]):
                raise BenutzerFehler("Das bisherige Passwort stimmt nicht.")
            passwords.passwort_pruefen(neues, zeile["name"])
            with self._conn:
                self._conn.execute("UPDATE benutzer SET passwort_hash = ? WHERE id = ?", (passwords.passwort_hashen(neues), benutzer.id))
                self._audit(zeile["name"], "passwort_geaendert", zeile["name"])

    def passwort_zuruecksetzen(self, akteur: Benutzer, benutzer_id: str, neues: str) -> None:
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        with self._lock:
            zeile = self._zeile(benutzer_id)
            passwords.passwort_pruefen(neues, zeile["name"])
            with self._conn:
                self._conn.execute("UPDATE benutzer SET passwort_hash = ?, fehlversuche = 0, gesperrt_bis = '' WHERE id = ?",
                                   (passwords.passwort_hashen(neues), benutzer_id))
                self._audit(akteur.name, "passwort_zurueckgesetzt", zeile["name"])

    def rolle_setzen(self, akteur: Benutzer, benutzer_id: str, rolle: str, *, besitzer_passwort: str = "") -> None:
        """Rolle ändern. Verwaltungsrechte vergibt nur der Besitzer, und nur mit seinem Passwort (E41)."""
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        if rolle not in ROLLEN:
            raise BenutzerFehler("Unbekannte Rolle.")
        with self._lock:
            zeile = self._zeile(benutzer_id)
            if zeile["primaer"]:
                raise BenutzerFehler("Der Besitzer behält seine Rechte – seine Rolle lässt sich nicht ändern.")
            if zeile["rolle"] == "admin" and rolle != "admin" and zeile["aktiv"] and self._aktive_admins() <= 1:
                raise BenutzerFehler("Der letzte Administrator kann nicht herabgestuft werden.")
            if rolle == "admin" and zeile["rolle"] != "admin":
                if not akteur.ist_besitzer:
                    raise PermissionError("Verwaltungsrechte kann nur der Besitzer vergeben.")
                eigene = self._zeile(akteur.id)
                if not passwords.passwort_verifizieren(besitzer_passwort or "", eigene["passwort_hash"]):
                    with self._conn:                          # Abnahmetest B14: auch Abweisungen sind nachvollziehbar
                        self._audit(akteur.name, "verwaltungsrecht_verweigert", zeile["name"],
                                    "falsches Besitzer-Passwort")
                    raise BenutzerFehler("Das Passwort des Besitzers stimmt nicht – es wurde nichts geändert.")
            with self._conn:
                self._conn.execute("UPDATE benutzer SET rolle = ? WHERE id = ?", (rolle, benutzer_id))
                aktion = "verwaltungsrecht_vergeben" if rolle == "admin" else "rolle_geaendert"
                self._audit(akteur.name, aktion, zeile["name"], f"{zeile['rolle']} → {rolle}")

    def aktiv_setzen(self, akteur: Benutzer, benutzer_id: str, aktiv: bool) -> None:
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        with self._lock:
            zeile = self._zeile(benutzer_id)
            if not aktiv and benutzer_id == akteur.id:
                raise BenutzerFehler("Das eigene Konto kann nicht deaktiviert werden.")
            if not aktiv and zeile["rolle"] == "admin" and self._aktive_admins() <= 1:
                raise BenutzerFehler("Der letzte Administrator kann nicht deaktiviert werden.")
            with self._conn:
                self._conn.execute("UPDATE benutzer SET aktiv = ? WHERE id = ?", (int(aktiv), benutzer_id))
                self._conn.execute("DELETE FROM sitzungen WHERE benutzer_id = ?", (benutzer_id,))
                self._audit(akteur.name, "konto_aktiviert" if aktiv else "konto_deaktiviert", zeile["name"])

    def konto_loeschen(self, akteur: Benutzer, benutzer_id: str, *, daten_loeschen: bool) -> None:
        """Entfernt ein Konto. Mit ``daten_loeschen`` auch seinen Datenordner (DSGVO: Recht auf Löschung)."""
        self._recht(akteur, RECHT_NUTZER_VERWALTEN)
        with self._lock:
            zeile = self._zeile(benutzer_id)
            if benutzer_id == akteur.id:
                raise BenutzerFehler("Das eigene Konto kann nicht gelöscht werden.")
            if zeile["primaer"]:
                raise BenutzerFehler("Das erste Konto besitzt den ursprünglichen Datenbestand und kann nicht gelöscht werden.")
            ordner = self._aus_zeile(zeile).datenordner
            with self._conn:
                self._conn.execute("DELETE FROM benutzer WHERE id = ?", (benutzer_id,))
                self._conn.execute("DELETE FROM sitzungen WHERE benutzer_id = ?", (benutzer_id,))
                self._audit(akteur.name, "konto_geloescht", zeile["name"], "mit Daten" if daten_loeschen else "Daten behalten")
        if daten_loeschen:
            basis = (paths.base_data_dir() / "Benutzer").resolve()
            if ordner.resolve().parent == basis and ordner.exists():   # nie außerhalb von Daten/Benutzer löschen
                shutil.rmtree(ordner)

    # ------------------------------------------------------------------ Audit
    def audit_lesen(self, akteur: Benutzer, anzahl: int = 100) -> list[dict[str, str]]:
        self._recht(akteur, RECHT_SYSTEM_EINSEHEN)
        with self._lock:
            return [dict(z) for z in self._conn.execute(
                "SELECT zeit, akteur, aktion, ziel, details FROM audit ORDER BY id DESC LIMIT ?", (anzahl,))]

    def audit_eintragen(self, akteur: Benutzer, aktion: str, ziel: str = "", details: str = "") -> None:
        """Für Admin-Aktionen außerhalb dieses Moduls (z. B. Einsicht ins Fehlerprotokoll)."""
        with self._lock, self._conn:
            self._audit(akteur.name, aktion, ziel, details)
