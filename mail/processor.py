"""Orchestriert den kompletten Ablauf: Mail abrufen -> Duplikat prüfen ->
Sicherheits-/Betreffprüfung -> parsen -> ausführen -> History schreiben
(siehe DLive Mail Feature Spezifikation, Abschnitt 4 + 11 + 13)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .client import ImapMailClient, MailClientFehler
from .config import MailConfig
from .models import RawEmail, VerarbeitungsErgebnis
from .parser import parse_mail
from .router import CommandRouter
from .security import ist_dlive_command_mail
from .storage import MailStorage


@dataclass
class AbrufErgebnis:
    posteingang: List[RawEmail] = field(default_factory=list)
    neue_ergebnisse: List[VerarbeitungsErgebnis] = field(default_factory=list)
    verbindungsfehler: Optional[str] = None


class MailProcessor:
    def __init__(
        self,
        config: MailConfig,
        router: CommandRouter,
        storage: MailStorage,
        client: Optional[ImapMailClient] = None,
    ):
        self._config = config
        self._router = router
        self._storage = storage
        self._client = client or ImapMailClient(config)

    @property
    def config(self) -> MailConfig:
        return self._config

    def konfiguration_setzen(self, config: MailConfig) -> None:
        """Übernimmt neue Zugangsdaten sofort (z. B. nach dem Speichern in der Oberfläche)."""
        self._config = config
        self._client = ImapMailClient(config)

    def einmal_abrufen(self) -> AbrufErgebnis:
        """Ein kompletter Abrufzyklus (manueller '🔄 Aktualisieren'-Klick
        oder automatischer Abruf beim Start, siehe Abschnitt 13)."""
        ergebnis = AbrufErgebnis()

        try:
            mails = self._client.hole_letzte_mails()
        except MailClientFehler as exc:
            ergebnis.verbindungsfehler = str(exc)
            return ergebnis

        ergebnis.posteingang = mails

        for mail in mails:
            if self._storage.ist_verarbeitet(mail.message_id):
                continue
            if not ist_dlive_command_mail(
                mail, self._config.erlaubter_absender, self._config.betreff_praefix
            ):
                # Normale Mail - laut Spezifikation Abschnitt 10 NIEMALS
                # automatisch verarbeiten, auch nicht in der History
                # protokollieren.
                continue

            self._storage.als_verarbeitet_markieren(mail.message_id)

            try:
                command = parse_mail(mail, self._config.betreff_praefix)
            except Exception as exc:
                verarbeitungs_ergebnis = VerarbeitungsErgebnis(
                    erfolgreich=False, typ=None, titel="", fehler=str(exc)
                )
            else:
                verarbeitungs_ergebnis = self._router.ausfuehren(command)

            self._storage.eintrag_hinzufuegen(verarbeitungs_ergebnis)
            ergebnis.neue_ergebnisse.append(verarbeitungs_ergebnis)

        return ergebnis

    def verlauf_laden(self, anzahl: int = 20) -> List[dict]:
        return self._storage.lade_verlauf()[:anzahl]
