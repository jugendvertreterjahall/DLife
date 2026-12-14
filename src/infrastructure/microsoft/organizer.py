"""Outlook-Kalender und -Kontakte über Microsoft Graph."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from src.infrastructure.microsoft.graph_client import GraphClient

ZEITZONE = "Europe/Berlin"
_ZEIT_KOPF = {"Prefer": f'outlook.timezone="{ZEITZONE}"'}


@dataclass(frozen=True, slots=True)
class Termin:
    id: str
    betreff: str
    start: datetime | None
    ende: datetime | None
    ganztaegig: bool = False
    ort: str = ""
    organisator: str = ""
    online: bool = False
    beitritts_link: str = ""
    weblink: str = ""


@dataclass(frozen=True, slots=True)
class Kontakt:
    id: str
    name: str
    adressen: tuple[str, ...] = ()
    firma: str = ""
    telefon: str = ""


def _lokale_zeit(wert: Any) -> datetime | None:
    """Graph liefert mit Prefer-Header lokale Zeit ohne Offset (``2026-11-16T09:00:00.0000000``)."""
    text = (wert or {}).get("dateTime") if isinstance(wert, dict) else None
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:19])
    except ValueError:
        return None


def termin_aus_graph(roh: dict[str, Any]) -> Termin:
    online = roh.get("onlineMeeting") or {}
    return Termin(
        id=roh.get("id", ""),
        betreff=roh.get("subject") or "(ohne Titel)",
        start=_lokale_zeit(roh.get("start")), ende=_lokale_zeit(roh.get("end")),
        ganztaegig=bool(roh.get("isAllDay")),
        ort=(roh.get("location") or {}).get("displayName") or "",
        organisator=((roh.get("organizer") or {}).get("emailAddress") or {}).get("name") or "",
        online=bool(roh.get("isOnlineMeeting")),
        beitritts_link=online.get("joinUrl") or "",
        weblink=roh.get("webLink") or "",
    )


class OutlookKalender:
    def __init__(self, client: GraphClient):
        self._client = client

    def termine(self, von: date, bis: date, anzahl: int = 100) -> list[Termin]:
        """Termine im Zeitraum [von, bis] inklusive Serienvorkommen (calendarView)."""
        if bis < von:
            raise ValueError("Das Ende darf nicht vor dem Anfang liegen.")
        params = {
            "startDateTime": datetime.combine(von, time.min).isoformat(),
            "endDateTime": datetime.combine(bis + timedelta(days=1), time.min).isoformat(),
            "$orderby": "start/dateTime", "$top": min(anzahl, 100),
            "$select": "id,subject,start,end,isAllDay,location,organizer,isOnlineMeeting,onlineMeeting,webLink",
        }
        return [termin_aus_graph(roh) for roh in self._client.seiten("me/calendarView", params, kopf=_ZEIT_KOPF, max_eintraege=anzahl)]

    def termin_erstellen(
        self, betreff: str, start: datetime, ende: datetime | None = None, *,
        ort: str = "", text: str = "", teilnehmer: list[str] | None = None,
    ) -> Termin:
        if not betreff.strip():
            raise ValueError("Ein Termin braucht einen Titel.")
        ende = ende or start + timedelta(hours=1)
        if ende <= start:
            raise ValueError("Das Ende muss nach dem Anfang liegen.")
        nutzlast: dict[str, Any] = {
            "subject": betreff.strip(),
            "start": {"dateTime": start.replace(tzinfo=None).isoformat(timespec="seconds"), "timeZone": ZEITZONE},
            "end": {"dateTime": ende.replace(tzinfo=None).isoformat(timespec="seconds"), "timeZone": ZEITZONE},
        }
        if ort:
            nutzlast["location"] = {"displayName": ort}
        if text:
            nutzlast["body"] = {"contentType": "Text", "content": text}
        if teilnehmer:
            nutzlast["attendees"] = [{"emailAddress": {"address": a}, "type": "required"} for a in teilnehmer]
        return termin_aus_graph(self._client.post("me/events", nutzlast, kopf=_ZEIT_KOPF))


class OutlookKontakte:
    def __init__(self, client: GraphClient):
        self._client = client

    def kontakte(self, anzahl: int = 200) -> list[Kontakt]:
        params = {"$top": min(anzahl, 100), "$orderby": "displayName",
                  "$select": "id,displayName,emailAddresses,companyName,mobilePhone,businessPhones"}
        ergebnis = []
        for roh in self._client.seiten("me/contacts", params, max_eintraege=anzahl):
            ergebnis.append(Kontakt(
                id=roh.get("id", ""), name=roh.get("displayName") or "",
                adressen=tuple(e.get("address", "").lower() for e in roh.get("emailAddresses") or [] if e.get("address")),
                firma=roh.get("companyName") or "",
                telefon=roh.get("mobilePhone") or next(iter(roh.get("businessPhones") or []), ""),
            ))
        return ergebnis

    @staticmethod
    def suchen(kontakte: list[Kontakt], begriff: str) -> list[Kontakt]:
        nadel = begriff.casefold().strip()
        return [k for k in kontakte if nadel in k.name.casefold() or nadel in k.firma.casefold()
                or any(nadel in adresse for adresse in k.adressen)] if nadel else list(kontakte)
