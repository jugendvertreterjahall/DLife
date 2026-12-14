"""Microsoft Teams über Microsoft Graph – nur lesend.

Was die Graph-API für eine Desktop-App mit delegierten Rechten hergibt, ist
begrenzt. ``FUNKTIONSUMFANG`` beschreibt das ehrlich und wird so auch in der
Oberfläche angezeigt.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from src.infrastructure.microsoft.graph_client import GraphClient, GraphFehler
from src.infrastructure.microsoft.organizer import OutlookKalender, Termin

#: (Funktion, Status, Erläuterung) – Status: vollständig | teilweise | nicht verfügbar
FUNKTIONSUMFANG: tuple[tuple[str, str, str], ...] = (
    ("Teams und Kanäle auflisten", "vollständig", "Berechtigungen Team.ReadBasic.All und Channel.ReadBasic.All."),
    ("Eigene Chats lesen", "vollständig", "Berechtigung Chat.Read (1:1-, Gruppen- und Besprechungschats)."),
    ("Kanalnachrichten lesen", "teilweise",
     "Braucht ChannelMessage.Read.All; in den meisten Organisationen muss ein Administrator zustimmen. "
     "Ohne Zustimmung meldet DLive das im Kanal, statt etwas vorzutäuschen."),
    ("Besprechungen (Online-Termine)", "teilweise",
     "Über den Outlook-Kalender: Titel, Zeit, Beitritts-Link. Aufzeichnungen und Transkripte sind nicht eingebunden."),
    ("KI-Zusammenfassung von Chats/Kanälen", "teilweise",
     "Möglich für alles, was gelesen werden darf. Inhalte gelten als vertraulich und bleiben nach Richtlinie lokal."),
    ("Benachrichtigungen in Echtzeit", "nicht verfügbar",
     "Graph-Änderungsbenachrichtigungen brauchen einen öffentlich erreichbaren Webhook – eine reine Desktop-App "
     "hat keinen. DLive aktualisiert auf Knopfdruck."),
    ("Nachrichten senden", "nicht verfügbar",
     "Bewusst nicht umgesetzt: Senden im Namen des Nutzers (ChatMessage.Send/ChannelMessage.Send) ist für die "
     "erste Fassung zu riskant."),
    ("Aufgaben (Planner/To Do)", "nicht verfügbar", "Noch nicht eingebunden; technisch über Tasks.Read möglich."),
    ("Konten ohne Teams-Lizenz", "nicht verfügbar",
     "Private Microsoft-Konten und Mandanten ohne Teams liefern keine Teams-Daten."),
)

_TAG = re.compile(r"<[^>]+>")


def html_zu_text(inhalt: str) -> str:
    """Teams liefert Nachrichten als HTML. Für Anzeige/KI genügt der reine Text."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", inhalt or "")
    text = html.unescape(_TAG.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@dataclass(frozen=True, slots=True)
class Team:
    id: str
    name: str
    beschreibung: str = ""


@dataclass(frozen=True, slots=True)
class Kanal:
    id: str
    name: str
    art: str = "standard"


@dataclass(frozen=True, slots=True)
class Chat:
    id: str
    titel: str
    art: str
    letzte_nachricht: str = ""
    zuletzt: datetime | None = None


@dataclass(frozen=True, slots=True)
class TeamsNachricht:
    id: str
    von: str
    zeit: datetime | None
    text: str


def _zeit(wert: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(wert).replace("Z", "+00:00")) if wert else None
    except ValueError:
        return None


def _nachricht(roh: dict[str, Any]) -> TeamsNachricht | None:
    if roh.get("messageType", "message") != "message" or roh.get("deletedDateTime"):
        return None   # Systemereignisse (Beitritte usw.) und gelöschte Nachrichten auslassen
    absender = ((roh.get("from") or {}).get("user") or {}).get("displayName") or \
               ((roh.get("from") or {}).get("application") or {}).get("displayName") or "Unbekannt"
    body = roh.get("body") or {}
    inhalt = body.get("content") or ""
    text = html_zu_text(inhalt) if (body.get("contentType") or "html").lower() == "html" else inhalt.strip()
    return TeamsNachricht(roh.get("id", ""), absender, _zeit(roh.get("createdDateTime")), text) if text else None


class TeamsDienst:
    def __init__(self, client: GraphClient):
        self._client = client

    def teams(self) -> list[Team]:
        return [Team(t["id"], t.get("displayName", ""), t.get("description") or "")
                for t in self._client.seiten("me/joinedTeams", {"$select": "id,displayName,description"}, max_eintraege=200)]

    def kanaele(self, team_id: str) -> list[Kanal]:
        return [Kanal(k["id"], k.get("displayName", ""), k.get("membershipType") or "standard")
                for k in self._client.seiten(f"teams/{team_id}/channels", {"$select": "id,displayName,membershipType"},
                                             max_eintraege=200)]

    def kanal_nachrichten(self, team_id: str, kanal_id: str, anzahl: int = 30) -> list[TeamsNachricht]:
        """Neueste Beiträge eines Kanals (älteste zuerst). Wirft GraphFehler mit
        ``berechtigung_fehlt``, wenn die Administrator-Zustimmung fehlt."""
        rohe = self._client.seiten(f"teams/{team_id}/channels/{kanal_id}/messages", {"$top": min(anzahl, 50)},
                                   max_eintraege=anzahl)
        return sorted(filter(None, map(_nachricht, rohe)), key=lambda n: n.zeit.timestamp() if n.zeit else 0.0)

    def chats(self, anzahl: int = 30) -> list[Chat]:
        ergebnis = []
        for roh in self._client.seiten("me/chats", {"$top": min(anzahl, 50), "$expand": "lastMessagePreview",
                                                    "$orderby": "lastMessagePreview/createdDateTime desc"},
                                       max_eintraege=anzahl):
            vorschau = roh.get("lastMessagePreview") or {}
            art = {"oneOnOne": "Einzelchat", "group": "Gruppenchat", "meeting": "Besprechungschat"}.get(
                roh.get("chatType", ""), roh.get("chatType", ""))
            ergebnis.append(Chat(
                id=roh.get("id", ""), titel=roh.get("topic") or art, art=art,
                letzte_nachricht=html_zu_text((vorschau.get("body") or {}).get("content") or "")[:200],
                zuletzt=_zeit(vorschau.get("createdDateTime")),
            ))
        return ergebnis

    def chat_nachrichten(self, chat_id: str, anzahl: int = 30) -> list[TeamsNachricht]:
        rohe = self._client.seiten(f"chats/{chat_id}/messages", {"$top": min(anzahl, 50)}, max_eintraege=anzahl)
        return sorted(filter(None, map(_nachricht, rohe)), key=lambda n: n.zeit.timestamp() if n.zeit else 0.0)

    def besprechungen(self, von: date, bis: date) -> list[Termin]:
        return [t for t in OutlookKalender(self._client).termine(von, bis) if t.online]

    def verfuegbarkeit(self) -> tuple[bool, str]:
        """Prüft mit einem echten Aufruf, ob dieses Konto Teams-Daten liefert."""
        try:
            anzahl = len(self.teams())
        except GraphFehler as exc:
            if exc.berechtigung_fehlt:
                return False, "Teams-Berechtigungen wurden nicht erteilt oder das Konto hat keine Teams-Lizenz."
            return False, str(exc)
        return True, f"{anzahl} Team(s) gefunden."


def als_gespraechstext(nachrichten: list[TeamsNachricht], max_zeichen: int = 12000) -> str:
    """Kompakte Textform für die KI-Zusammenfassung (neueste Beiträge haben Vorrang)."""
    zeilen = [f"{n.zeit:%d.%m. %H:%M} {n.von}: {n.text}" if n.zeit else f"{n.von}: {n.text}" for n in nachrichten]
    text = "\n".join(zeilen)
    return text[-max_zeichen:]
