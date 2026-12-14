"""Fassade für Microsoft 365 je Nutzer: verdrahtet Konfiguration, Anmeldung und Dienste
und verbindet das Postfach mit der Mail-Auswertung.

Die Oberfläche spricht nur mit dieser Klasse. Sie enthält keine Tk-Abhängigkeit
und ist dadurch ohne Fenster testbar.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import requests

from src.application.services import mail_intelligenz as mi
from src.infrastructure.microsoft.auth import (
    KONFIG_ORDNER,
    GeraeteCode,
    MicrosoftAuth,
    MicrosoftKonfig,
    konfig_laden,
    konfig_speichern,
)
from src.infrastructure.microsoft.graph_client import GraphClient, GraphFehler
from src.infrastructure.microsoft.mail import Mail, OutlookMail
from src.infrastructure.microsoft.organizer import OutlookKalender, OutlookKontakte
from src.infrastructure.microsoft.teams import TeamsDienst
from src.infrastructure.security.secret_store import SecretStore, atomar_schreiben, secret_store

log = logging.getLogger(__name__)


def zu_maildaten(mail: Mail) -> mi.MailDaten:
    return mi.MailDaten(
        id=mail.id, betreff=mail.betreff, von_name=mail.von_name, von_adresse=mail.von_adresse,
        text=mail.text or mail.vorschau, empfangen=mail.empfangen, gelesen=mail.gelesen, wichtig=mail.wichtig,
        an=mail.an, cc=mail.cc, anhang_namen=tuple(a.name for a in mail.anhaenge), unterhaltung=mail.unterhaltung,
    )


@dataclass(slots=True)
class Postfachstand:
    mails: list[Mail]
    analysen: dict[str, mi.MailAnalyse]
    uebersicht: mi.PostfachUebersicht
    offene_antworten: list[mi.MailDaten]
    regel_aktionen: list[str]


class MicrosoftDienst:
    def __init__(self, datenordner: Path, *, store: SecretStore | None = None, session: requests.Session | None = None):
        self._ordner = Path(datenordner)
        self._store = store or secret_store(self._ordner)
        self._session = session
        self._lock = threading.RLock()
        self._kontakt_adressen: frozenset[str] | None = None
        self._profil: dict[str, str] | None = None
        self.regeln = mi.RegelSpeicher(self._ordner / KONFIG_ORDNER / "mail_regeln.json")
        self._aufbauen(konfig_laden(self._ordner))

    def _aufbauen(self, konfig: MicrosoftKonfig) -> None:
        self.konfig = konfig
        self.auth = MicrosoftAuth(konfig, self._store, session=self._session)
        client = GraphClient(self.auth, session=self._session)
        self.mail = OutlookMail(client)
        self.kalender = OutlookKalender(client)
        self.kontakte = OutlookKontakte(client)
        self.teams = TeamsDienst(client)
        self._kontakt_adressen = None
        self._profil = None

    # ------------------------------------------------------------------ Einrichtung
    @property
    def geheimnisse_dauerhaft(self) -> bool:
        return self._store.dauerhaft

    def konfig_setzen(self, konfig: MicrosoftKonfig) -> None:
        with self._lock:
            konfig_speichern(self._ordner, konfig)
            self._aufbauen(konfig)

    def anmeldung_starten(self) -> GeraeteCode:
        return self.auth.device_code_starten()

    def anmeldung_abschliessen(self, code: GeraeteCode, cancel_event: threading.Event | None = None) -> dict[str, str]:
        self.auth.device_code_abschliessen(code, cancel_event)
        return self.profil()

    def abmelden(self) -> None:
        with self._lock:
            self.auth.abmelden()
            self._profil = None
            self._kontakt_adressen = None

    def profil(self) -> dict[str, str]:
        if self._profil is None:
            self._profil = self.mail.profil()
        return self._profil

    def _bekannte_absender(self) -> frozenset[str]:
        if self._kontakt_adressen is None:
            try:
                self._kontakt_adressen = frozenset(a for k in self.kontakte.kontakte() for a in k.adressen)
            except GraphFehler as exc:
                log.warning("Kontakte nicht ladbar: %s", exc)
                self._kontakt_adressen = frozenset()
        return self._kontakt_adressen

    # ------------------------------------------------------------------ Postfach
    def postfach_laden(
        self,
        ordner: str = "inbox",
        *,
        suche: str = "",
        nur_ungelesen: bool = False,
        anzahl: int = 40,
        regeln_ausfuehren: bool = False,
        heute: date | None = None,
        jetzt: datetime | None = None,
    ) -> Postfachstand:
        heute = heute or date.today()
        jetzt = jetzt or datetime.now(timezone.utc)
        mails = self.mail.nachrichten(ordner, anzahl=anzahl, suche=suche, nur_ungelesen=nur_ungelesen)
        eigene = self.profil().get("adresse", "")
        bekannte = self._bekannte_absender()
        regeln = self.regeln.laden()
        analysen: dict[str, mi.MailAnalyse] = {}
        aktionen: list[str] = []
        verbleibend: list[Mail] = []
        for mail in mails:
            daten = zu_maildaten(mail)
            analyse, treffer = mi.regeln_anwenden(
                daten, mi.analysiere(daten, heute=heute, eigene_adresse=eigene, bekannte_absender=bekannte), regeln)
            verschoben = False
            if regeln_ausfuehren and ordner == "inbox" and not suche:
                for regel in treffer:
                    verschoben = self._regel_ausfuehren(regel, mail, aktionen) or verschoben
            if not verschoben:
                verbleibend.append(mail)
                analysen[mail.id] = analyse
        daten_liste = [zu_maildaten(mail) for mail in verbleibend]
        offen: list[mi.MailDaten] = []
        if ordner == "inbox" and not suche:
            try:
                gesendet = [zu_maildaten(m) for m in self.mail.nachrichten("sentitems", anzahl=50)]
                offen = mi.unbeantwortet(daten_liste, analysen, gesendet, jetzt=jetzt)
            except GraphFehler as exc:
                log.warning("Gesendete Nachrichten nicht ladbar: %s", exc)
        return Postfachstand(verbleibend, analysen, mi.uebersicht(daten_liste, analysen, heute), offen, aktionen)

    def _regel_ausfuehren(self, regel: mi.MailRegel, mail: Mail, aktionen: list[str]) -> bool:
        """Führt die Aktionen einer Regel aus; True, wenn die Mail den Ordner verlassen hat."""
        try:
            if regel.als_gelesen and not mail.gelesen:
                self.mail.als_gelesen(mail.id, True)
                mail.gelesen = True
                aktionen.append(f"„{mail.betreff}“ als gelesen markiert (Regel {regel.name}).")
            if regel.verschieben_nach:
                ziel = self._ordner_id(regel.verschieben_nach)
                if ziel is None:
                    aktionen.append(f"Regel {regel.name}: Ordner „{regel.verschieben_nach}“ nicht gefunden – nichts verschoben.")
                    return False
                self.mail.verschieben(mail.id, ziel)
                aktionen.append(f"„{mail.betreff}“ nach {regel.verschieben_nach} verschoben (Regel {regel.name}).")
                return True
        except GraphFehler as exc:
            aktionen.append(f"Regel {regel.name} fehlgeschlagen: {exc}")
        return False

    def _ordner_id(self, name: str) -> str | None:
        gesucht = name.casefold().strip()
        for ordner in self.mail.ordner():
            if ordner.name.casefold() == gesucht or ordner.id == name:
                return ordner.id
        return None

    def mail_oeffnen(self, mail_id: str, *, heute: date | None = None) -> tuple[Mail, mi.MailAnalyse]:
        """Lädt den vollständigen Text und bewertet ihn neu (Fristen/Aufgaben stehen oft nicht in der Vorschau)."""
        mail = self.mail.nachricht(mail_id)
        daten = zu_maildaten(mail)
        analyse, _ = mi.regeln_anwenden(
            daten,
            mi.analysiere(daten, heute=heute or date.today(), eigene_adresse=self.profil().get("adresse", ""),
                          bekannte_absender=self._bekannte_absender()),
            self.regeln.laden(),
        )
        return mail, analyse

    # ------------------------------------------------------------------ Synchronisationsstand
    def _sync_pfad(self) -> Path:
        return self._ordner / KONFIG_ORDNER / "sync.json"

    def neue_mails_seit_letztem_abgleich(self, ordner: str = "inbox") -> tuple[int, int]:
        """Delta-Abgleich: (Anzahl neuer/geänderter, Anzahl entfernter) seit dem letzten Aufruf."""
        try:
            stand: dict[str, Any] = json.loads(self._sync_pfad().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stand = {}
        schluessel = f"{self.konfig.client_id}:{ordner}"
        erster_lauf = schluessel not in stand
        geaendert, entfernt, link = self.mail.synchronisieren(ordner, stand.get(schluessel, ""))
        stand[schluessel] = link
        atomar_schreiben(self._sync_pfad(), json.dumps(stand, indent=2))
        return (0, 0) if erster_lauf else (len(geaendert), len(entfernt))
