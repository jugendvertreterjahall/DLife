"""Outlook-Postfach über Microsoft Graph (delegiert, Postfach des angemeldeten Nutzers).

Alle Endpunkte entsprechen der dokumentierten Graph-API v1.0. „Löschen“ verschiebt
in „Gelöschte Elemente“ (rückholbar); endgültiges Löschen bietet DLive bewusst nicht an.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.infrastructure.microsoft.graph_client import GraphClient

_KOPF_FELDER = ("id,subject,from,toRecipients,receivedDateTime,isRead,bodyPreview,importance,"
                "hasAttachments,categories,conversationId,webLink,flag,isDraft,parentFolderId")
_TEXT_KOPF = {"Prefer": 'outlook.body-content-type="text"'}
STANDARDORDNER = {"inbox": "Posteingang", "drafts": "Entwürfe", "sentitems": "Gesendet",
                  "archive": "Archiv", "deleteditems": "Gelöscht", "junkemail": "Junk"}


@dataclass(frozen=True, slots=True)
class MailOrdner:
    id: str
    name: str
    ungelesen: int = 0
    gesamt: int = 0


@dataclass(frozen=True, slots=True)
class Anhang:
    id: str
    name: str
    groesse: int
    typ: str
    inline: bool = False


@dataclass(slots=True)
class Mail:
    id: str
    betreff: str
    von_name: str
    von_adresse: str
    empfangen: datetime | None
    gelesen: bool
    vorschau: str
    wichtig: bool = False
    hat_anhang: bool = False
    kategorien: tuple[str, ...] = ()
    unterhaltung: str = ""
    weblink: str = ""
    markiert: bool = False
    entwurf: bool = False
    an: tuple[str, ...] = ()
    cc: tuple[str, ...] = ()
    text: str = ""              # nur nach nachricht(): vollständiger Text
    anhaenge: tuple[Anhang, ...] = field(default_factory=tuple)


def _adressen(eintraege: Any) -> tuple[str, ...]:
    return tuple(
        e.get("emailAddress", {}).get("address", "") for e in eintraege or []
        if isinstance(e, dict) and e.get("emailAddress", {}).get("address")
    )


def _zeit(wert: Any) -> datetime | None:
    if not isinstance(wert, str) or not wert:
        return None
    try:
        return datetime.fromisoformat(wert.replace("Z", "+00:00"))
    except ValueError:
        return None


def mail_aus_graph(roh: dict[str, Any]) -> Mail:
    absender = (roh.get("from") or {}).get("emailAddress", {}) or {}
    body = roh.get("body") or {}
    return Mail(
        id=roh.get("id", ""),
        betreff=roh.get("subject") or "",
        von_name=absender.get("name") or absender.get("address") or "",
        von_adresse=(absender.get("address") or "").lower(),
        empfangen=_zeit(roh.get("receivedDateTime")),
        gelesen=bool(roh.get("isRead")),
        vorschau=roh.get("bodyPreview") or "",
        wichtig=roh.get("importance") == "high",
        hat_anhang=bool(roh.get("hasAttachments")),
        kategorien=tuple(roh.get("categories") or ()),
        unterhaltung=roh.get("conversationId") or "",
        weblink=roh.get("webLink") or "",
        markiert=(roh.get("flag") or {}).get("flagStatus") == "flagged",
        entwurf=bool(roh.get("isDraft")),
        an=_adressen(roh.get("toRecipients")),
        cc=_adressen(roh.get("ccRecipients")),
        text=body.get("content") or "" if body.get("contentType", "text").lower() == "text" else "",
    )


def _empfaenger(adressen: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
    sauber = [adresse.strip() for adresse in adressen if adresse and adresse.strip()]
    for adresse in sauber:
        if "@" not in adresse or " " in adresse or adresse.count("@") != 1:
            raise ValueError(f"Ungültige E-Mail-Adresse: {adresse}")
    return [{"emailAddress": {"address": adresse}} for adresse in sauber]


class OutlookMail:
    def __init__(self, client: GraphClient):
        self._client = client

    # ------------------------------------------------------------------ Lesen
    def profil(self) -> dict[str, str]:
        daten = self._client.get("me", {"$select": "displayName,mail,userPrincipalName"})
        return {"name": daten.get("displayName") or "", "adresse": (daten.get("mail") or daten.get("userPrincipalName") or "").lower()}

    def ordner(self) -> list[MailOrdner]:
        return [
            MailOrdner(o["id"], o.get("displayName", ""), o.get("unreadItemCount", 0), o.get("totalItemCount", 0))
            for o in self._client.seiten("me/mailFolders", {"$top": 50, "$select": "id,displayName,unreadItemCount,totalItemCount"},
                                         max_eintraege=200)
        ]

    def nachrichten(
        self, ordner: str = "inbox", *, anzahl: int = 30, suche: str = "", nur_ungelesen: bool = False,
    ) -> list[Mail]:
        """Neueste Nachrichten eines Ordners. ``suche`` nutzt die Volltextsuche des Postfachs."""
        params: dict[str, Any] = {"$top": min(max(anzahl, 1), 100), "$select": _KOPF_FELDER}
        if suche.strip():
            # $search lässt sich in Graph nicht mit $orderby/$filter kombinieren; Ergebnis ist nach Relevanz sortiert.
            params["$search"] = '"' + suche.replace("\\", " ").replace('"', " ").strip() + '"'
        else:
            params["$orderby"] = "receivedDateTime desc"
            if nur_ungelesen:
                params["$filter"] = "isRead eq false"
        mails = [mail_aus_graph(roh) for roh in self._client.seiten(f"me/mailFolders/{ordner}/messages", params, max_eintraege=anzahl)]
        if suche.strip() and nur_ungelesen:
            mails = [mail for mail in mails if not mail.gelesen]
        return mails

    def nachricht(self, mail_id: str) -> Mail:
        roh = self._client.get(
            f"me/messages/{mail_id}",
            {"$select": _KOPF_FELDER + ",ccRecipients,body"}, kopf=_TEXT_KOPF,
        )
        mail = mail_aus_graph(roh)
        if mail.hat_anhang:
            mail.anhaenge = tuple(self.anhaenge(mail_id))
        return mail

    def unterhaltung(self, unterhaltung_id: str, anzahl: int = 25) -> list[Mail]:
        """Alle Nachrichten eines Verlaufs (älteste zuerst), mit Text."""
        sicher = unterhaltung_id.replace("'", "''")
        rohe = list(self._client.seiten(
            "me/messages", {"$filter": f"conversationId eq '{sicher}'", "$top": anzahl,
                            "$select": _KOPF_FELDER + ",ccRecipients,body"},
            kopf=_TEXT_KOPF, max_eintraege=anzahl,
        ))
        mails = [mail_aus_graph(roh) for roh in rohe]
        return sorted(mails, key=lambda m: m.empfangen.timestamp() if m.empfangen else 0.0)

    def anhaenge(self, mail_id: str) -> list[Anhang]:
        return [
            Anhang(a["id"], a.get("name", ""), a.get("size", 0), a.get("contentType") or "", bool(a.get("isInline")))
            for a in self._client.seiten(f"me/messages/{mail_id}/attachments",
                                         {"$select": "id,name,size,contentType,isInline"}, max_eintraege=50)
        ]

    def anhang_herunterladen(self, mail_id: str, anhang_id: str) -> bytes:
        return self._client.get_bytes(f"me/messages/{mail_id}/attachments/{anhang_id}/$value")

    def kategorien(self) -> list[str]:
        return [k.get("displayName", "") for k in self._client.get("me/outlook/masterCategories").get("value", [])]

    # ------------------------------------------------------------------ Ändern
    def als_gelesen(self, mail_id: str, gelesen: bool = True) -> None:
        self._client.patch(f"me/messages/{mail_id}", {"isRead": gelesen})

    def markieren(self, mail_id: str, markiert: bool = True) -> None:
        self._client.patch(f"me/messages/{mail_id}", {"flag": {"flagStatus": "flagged" if markiert else "notFlagged"}})

    def kategorien_setzen(self, mail_id: str, kategorien: list[str]) -> None:
        self._client.patch(f"me/messages/{mail_id}", {"categories": list(kategorien)})

    def verschieben(self, mail_id: str, ziel_ordner: str) -> str:
        """Verschiebt und gibt die NEUE Nachrichten-ID zurück (Graph vergibt beim Verschieben eine neue)."""
        return self._client.post(f"me/messages/{mail_id}/move", {"destinationId": ziel_ordner}).get("id", "")

    def archivieren(self, mail_id: str) -> str:
        return self.verschieben(mail_id, "archive")

    def in_papierkorb(self, mail_id: str) -> str:
        return self.verschieben(mail_id, "deleteditems")

    def ordner_erstellen(self, name: str) -> MailOrdner:
        roh = self._client.post("me/mailFolders", {"displayName": name.strip()})
        return MailOrdner(roh.get("id", ""), roh.get("displayName", name))

    # ------------------------------------------------------------------ Schreiben
    def entwurf_erstellen(self, an: list[str], betreff: str, text: str, cc: list[str] | None = None) -> str:
        roh = self._client.post("me/messages", {
            "subject": betreff, "body": {"contentType": "Text", "content": text},
            "toRecipients": _empfaenger(an), "ccRecipients": _empfaenger(cc or []),
        })
        return roh.get("id", "")

    def antwort_entwurf(self, mail_id: str, text: str, *, allen: bool = False) -> str:
        """Legt einen Antwortentwurf an (zitiert die Ursprungsnachricht). Sendet NICHT."""
        aktion = "createReplyAll" if allen else "createReply"
        return self._client.post(f"me/messages/{mail_id}/{aktion}", {"comment": text}).get("id", "")

    def weiterleitung_entwurf(self, mail_id: str, an: list[str], kommentar: str = "") -> str:
        return self._client.post(f"me/messages/{mail_id}/createForward",
                                 {"comment": kommentar, "toRecipients": _empfaenger(an)}).get("id", "")

    def entwurf_senden(self, entwurf_id: str) -> None:
        self._client.post(f"me/messages/{entwurf_id}/send")

    def senden(self, an: list[str], betreff: str, text: str, cc: list[str] | None = None) -> None:
        empfaenger = _empfaenger(an)
        if not empfaenger:
            raise ValueError("Mindestens ein Empfänger ist erforderlich.")
        self._client.post("me/sendMail", {
            "message": {"subject": betreff, "body": {"contentType": "Text", "content": text},
                        "toRecipients": empfaenger, "ccRecipients": _empfaenger(cc or [])},
            "saveToSentItems": True,
        })

    # ------------------------------------------------------------------ Synchronisation
    def synchronisieren(self, ordner: str = "inbox", delta_link: str = "", max_eintraege: int = 500) -> tuple[list[Mail], list[str], str]:
        """Delta-Abgleich eines Ordners.

        Rückgabe: (neue/geänderte Mails, IDs entfernter Mails, neuer Delta-Link).
        Ohne ``delta_link`` beginnt ein vollständiger Abgleich; den zurückgegebenen
        Link speichert der Aufrufer und übergibt ihn beim nächsten Mal.
        """
        naechste = delta_link or f"me/mailFolders/{ordner}/messages/delta"
        params: dict[str, Any] | None = None if delta_link else {"$select": _KOPF_FELDER}
        geaendert: list[Mail] = []
        entfernt: list[str] = []
        neuer_link = delta_link
        while naechste:
            daten = self._client.get(naechste, params=params)
            params = None
            for roh in daten.get("value", []):
                if "@removed" in roh:
                    entfernt.append(roh.get("id", ""))
                else:
                    geaendert.append(mail_aus_graph(roh))
            if daten.get("@odata.deltaLink"):
                neuer_link = daten["@odata.deltaLink"]
                break
            naechste = daten.get("@odata.nextLink")
            if len(geaendert) + len(entfernt) >= max_eintraege:
                neuer_link = naechste or neuer_link   # später an derselben Stelle fortsetzen
                break
        return geaendert, entfernt, neuer_link
