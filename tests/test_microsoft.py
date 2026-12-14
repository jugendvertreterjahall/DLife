"""Microsoft-365-Anbindung gegen nachgestellte HTTP-Antworten.

Geprüft werden Anmeldeablauf, Token-Handhabung, Wiederholungen, Paging sowie die
Übersetzung zwischen Graph-JSON und DLive-Objekten. NICHT geprüft (mangels
Client-ID/Konto): ob Microsoft die Anfragen in der Praxis genau so annimmt.
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime

import pytest

from src.infrastructure.microsoft import teams as teams_modul
from src.infrastructure.microsoft.auth import (
    GeraeteCode,
    MicrosoftAuth,
    MicrosoftAuthFehler,
    MicrosoftKonfig,
    TOKEN_SCHLUESSEL,
    konfig_laden,
    konfig_speichern,
)
from src.infrastructure.microsoft.graph_client import GraphClient, GraphFehler
from src.infrastructure.microsoft.mail import OutlookMail, mail_aus_graph
from src.infrastructure.microsoft.organizer import OutlookKalender, OutlookKontakte
from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend

CLIENT_ID = "11111111-2222-3333-4444-555555555555"


class Antwort:
    def __init__(self, status=200, daten=None, kopf=None, inhalt=None):
        self.status_code, self._daten, self.headers = status, daten, kopf or {}
        self.content = inhalt if inhalt is not None else (json.dumps(daten).encode() if daten is not None else b"")

    def json(self):
        if self._daten is None:
            raise ValueError
        return self._daten


class Session:
    def __init__(self, *antworten):
        self.antworten, self.aufrufe = list(antworten), []

    def post(self, url, data=None, timeout=None):
        self.aufrufe.append(("POST", url, data))
        return self.antworten.pop(0)

    def request(self, methode, url, **kwargs):
        self.aufrufe.append((methode, url, kwargs))
        return self.antworten.pop(0)


def _auth(session, *, uhr=lambda: 1000.0, konfig=None, token=None):
    store = SecretStore(".", backend=SitzungsBackend())
    if token is not None:
        store.set(TOKEN_SCHLUESSEL, json.dumps({"client_id": CLIENT_ID, **token}))
    auth = MicrosoftAuth(konfig or MicrosoftKonfig(client_id=CLIENT_ID), store, session=session, uhr=uhr, schlafen=lambda s: None)
    return auth, store


def _graph(*antworten, token_gueltig=True):
    session = Session(*antworten)
    auth, _ = _auth(Session(), token={"access_token": "zugriff-1", "refresh_token": "erneuern-1",
                                      "expires_at": 99999.0 if token_gueltig else 0.0})
    return GraphClient(auth, session=session, schlafen=lambda s: None), session


# =========================================================================== Konfiguration
def test_konfiguration_validiert_und_bestimmt_scopes(tmp_path):
    assert konfig_laden(tmp_path) == MicrosoftKonfig()
    assert not MicrosoftKonfig(client_id="keine-guid").eingerichtet
    with pytest.raises(ValueError):
        konfig_speichern(tmp_path, MicrosoftKonfig(client_id="keine-guid"))
    with pytest.raises(ValueError):
        konfig_speichern(tmp_path, MicrosoftKonfig(client_id=CLIENT_ID, tenant="../boese"))

    konfig_speichern(tmp_path, MicrosoftKonfig(client_id=CLIENT_ID, tenant="contoso.onmicrosoft.com", teams=True))
    geladen = konfig_laden(tmp_path)
    assert geladen.eingerichtet and geladen.tenant == "contoso.onmicrosoft.com"
    scopes = geladen.scopes()
    assert {"offline_access", "Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite", "Chat.Read"} <= set(scopes)
    assert "ChannelMessage.Read.All" not in scopes                       # braucht Admin-Zustimmung → nur auf Wunsch
    assert "Chat.Read" not in MicrosoftKonfig(client_id=CLIENT_ID).scopes()


# =========================================================================== Anmeldung
def test_device_code_ablauf_wartet_drosselt_und_speichert_token():
    session = Session(
        Antwort(daten={"device_code": "dc", "user_code": "ABCD-1234", "verification_uri": "https://microsoft.com/devicelogin",
                       "interval": 5, "expires_in": 900, "message": "Öffne …"}),
        Antwort(400, {"error": "authorization_pending"}),
        Antwort(400, {"error": "slow_down"}),
        Antwort(daten={"access_token": "zugriff", "refresh_token": "erneuern", "expires_in": 3600, "scope": "Mail.ReadWrite User.Read"}),
    )
    wartezeiten = []
    auth, store = _auth(session)
    auth._schlafen = wartezeiten.append

    code = auth.device_code_starten()
    assert code.user_code == "ABCD-1234" and code.intervall == 5
    assert session.aufrufe[0][1] == "https://login.microsoftonline.com/common/oauth2/v2.0/devicecode"
    assert session.aufrufe[0][2]["client_id"] == CLIENT_ID and "client_secret" not in session.aufrufe[0][2]

    auth.device_code_abschliessen(code)
    assert wartezeiten == [5, 5, 10]                                      # slow_down verlängert das Intervall
    assert auth.angemeldet and auth.erteilte_scopes() == {"Mail.ReadWrite", "User.Read"}
    assert auth.zugriffstoken() == "zugriff"
    gespeichert = json.loads(store.get(TOKEN_SCHLUESSEL))
    assert gespeichert["refresh_token"] == "erneuern" and gespeichert["expires_at"] == 4600.0


@pytest.mark.parametrize("antwort, art", [
    (Antwort(400, {"error": "authorization_declined"}), "abgelehnt"),
    (Antwort(400, {"error": "expired_token"}), "abgelaufen"),
    (Antwort(400, {"error": "invalid_client", "error_description": "AADSTS7000218: …\r\nTrace ID: x"}), "antwort"),
])
def test_device_code_fehlerfaelle(antwort, art):
    auth, _ = _auth(Session(antwort))
    with pytest.raises(MicrosoftAuthFehler) as fehler:
        auth.device_code_abschliessen(GeraeteCode("c", "u", "dc", 1, 900, ""))
    assert fehler.value.art == art and "Trace ID" not in str(fehler.value)
    assert not auth.angemeldet


def test_device_code_abbruch_und_ablauf_ohne_endlosschleife():
    abbruch = threading.Event()
    abbruch.set()
    auth, _ = _auth(Session())
    with pytest.raises(MicrosoftAuthFehler) as fehler:
        auth.device_code_abschliessen(GeraeteCode("c", "u", "dc", 1, 900, ""), cancel_event=abbruch)
    assert fehler.value.art == "abgebrochen"

    zeit = iter(range(0, 10000, 400))
    auth, _ = _auth(Session(*[Antwort(400, {"error": "authorization_pending"}) for _ in range(5)]), uhr=lambda: float(next(zeit)))
    with pytest.raises(MicrosoftAuthFehler) as fehler:
        auth.device_code_abschliessen(GeraeteCode("c", "u", "dc", 1, 900, ""))
    assert fehler.value.art == "abgelaufen"


def test_token_wird_rechtzeitig_erneuert_und_refresh_token_bleibt_erhalten():
    session = Session(Antwort(daten={"access_token": "neu", "expires_in": 3600}))   # ohne neues Refresh-Token
    auth, store = _auth(session, token={"access_token": "alt", "refresh_token": "erneuern", "expires_at": 1060.0})
    assert auth.zugriffstoken() == "neu"                                    # läuft in 60 s ab → erneuern
    assert session.aufrufe[0][2]["grant_type"] == "refresh_token"
    assert json.loads(store.get(TOKEN_SCHLUESSEL))["refresh_token"] == "erneuern"
    assert auth.zugriffstoken() == "neu" and len(session.aufrufe) == 1      # danach aus dem Speicher


def test_widerrufene_sitzung_loescht_token_und_verlangt_neue_anmeldung():
    session = Session(Antwort(400, {"error": "invalid_grant", "error_description": "widerrufen"}))
    auth, store = _auth(session, token={"access_token": "alt", "refresh_token": "erneuern", "expires_at": 0.0})
    with pytest.raises(MicrosoftAuthFehler) as fehler:
        auth.zugriffstoken()
    assert fehler.value.art == "nicht_angemeldet" and store.get(TOKEN_SCHLUESSEL) == ""


def test_token_einer_anderen_client_id_wird_nicht_verwendet_und_abmelden_loescht():
    auth, store = _auth(Session(), token={"access_token": "x", "refresh_token": "y", "expires_at": 9e9})
    assert auth.angemeldet
    fremd = MicrosoftAuth(MicrosoftKonfig(client_id="99999999-2222-3333-4444-555555555555"), store, session=Session())
    assert not fremd.angemeldet
    auth.abmelden()
    assert not auth.angemeldet
    with pytest.raises(MicrosoftAuthFehler):
        MicrosoftAuth(MicrosoftKonfig(), store, session=Session()).device_code_starten()   # nicht eingerichtet → kein Netz


# =========================================================================== Graph-Client
def test_graph_sendet_token_und_folgt_seiten_nur_zu_microsoft():
    client, session = _graph(
        Antwort(daten={"value": [{"id": 1}, {"id": 2}], "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/x?$skip=2"}),
        Antwort(daten={"value": [{"id": 3}]}),
    )
    assert [e["id"] for e in client.seiten("me/x", {"$top": 2})] == [1, 2, 3]
    assert session.aufrufe[0][1] == "https://graph.microsoft.com/v1.0/me/x"
    assert session.aufrufe[0][2]["headers"]["Authorization"] == "Bearer zugriff-1"
    assert session.aufrufe[1][2]["params"] is None                           # nextLink enthält die Parameter

    client, session = _graph(Antwort(daten={"value": [], "@odata.nextLink": "https://boese.example/v1.0/me/x"}))
    with pytest.raises(GraphFehler) as fehler:
        list(client.seiten("me/x"))
    assert fehler.value.code == "UnsichereAdresse" and len(session.aufrufe) == 1   # Token ging nicht an fremden Host


def test_graph_begrenzt_die_zahl_der_eintraege():
    client, session = _graph(Antwort(daten={"value": [{"id": i} for i in range(10)], "@odata.nextLink": "https://graph.microsoft.com/v1.0/n"}))
    assert len(list(client.seiten("me/x", max_eintraege=4))) == 4 and len(session.aufrufe) == 1


def test_graph_wiederholt_bei_drosselung_und_erneuert_token_bei_401():
    client, session = _graph(
        Antwort(429, {"error": {"code": "TooManyRequests", "message": "x"}}, kopf={"Retry-After": "3"}),
        Antwort(503, {"error": {"code": "ServiceUnavailable", "message": "x"}}),
        Antwort(daten={"ok": True}),
    )
    gewartet = []
    client._schlafen = gewartet.append
    assert client.get("me") == {"ok": True} and gewartet == [3.0, 3.0]

    client, session = _graph(Antwort(401, {"error": {"code": "InvalidAuthenticationToken", "message": "abgelaufen"}}), Antwort(daten={"ok": 1}))
    client.auth._session = Session(Antwort(daten={"access_token": "zugriff-2", "expires_in": 3600}))
    assert client.get("me") == {"ok": 1}
    assert session.aufrufe[1][2]["headers"]["Authorization"] == "Bearer zugriff-2"


@pytest.mark.parametrize("status, fehlt, nicht_gefunden", [(403, True, False), (404, False, True), (400, False, False)])
def test_graph_fehler_sind_auswertbar_und_werden_nicht_wiederholt(status, fehlt, nicht_gefunden):
    client, session = _graph(Antwort(status, {"error": {"code": "ErrorX", "message": "Detail"}}))
    with pytest.raises(GraphFehler) as fehler:
        client.get("me/x")
    assert (fehler.value.berechtigung_fehlt, fehler.value.nicht_gefunden) == (fehlt, nicht_gefunden)
    assert fehler.value.status == status and "Detail" in str(fehler.value) and len(session.aufrufe) == 1


def test_graph_gibt_bei_langer_drosselung_sofort_auf():
    client, session = _graph(Antwort(429, {"error": {"code": "x", "message": "y"}}, kopf={"Retry-After": "900"}))
    with pytest.raises(GraphFehler):
        client.get("me")
    assert len(session.aufrufe) == 1


class _Abbruch(Session):
    """Die erste Anfrage bricht mit ``fehler`` ab, danach wie ``Session``."""

    def __init__(self, fehler, *antworten):
        super().__init__(*antworten)
        self.fehler = fehler

    def request(self, methode, url, **kwargs):
        self.aufrufe.append((methode, url, kwargs))
        if self.fehler is not None:
            fehler, self.fehler = self.fehler, None
            raise fehler
        return self.antworten.pop(0)


def _graph_mit(session):
    auth, _ = _auth(Session(), token={"access_token": "zugriff-1", "refresh_token": "erneuern-1", "expires_at": 99999.0})
    return GraphClient(auth, session=session, schlafen=lambda s: None)


def test_graph_sendet_nach_verbindungsabbruch_nicht_doppelt():
    """E34 Paket D: POST (Mail senden, Teams-Nachricht, Termin) wird nach Abbruch oder Gateway-Fehler nicht blind
    wiederholt – nur wenn Microsoft die Anfrage nachweislich nicht ausgeführt hat."""
    import requests
    import urllib3

    session = _Abbruch(requests.ReadTimeout("zu langsam"), Antwort(202))
    with pytest.raises(GraphFehler) as fehler:
        _graph_mit(session).post("me/sendMail", {"message": {}})
    assert fehler.value.code == "Unklar" and "nachsehen" in str(fehler.value) and len(session.aufrufe) == 1

    client, session = _graph(Antwort(504, {"error": {"code": "GatewayTimeout", "message": "x"}}), Antwort(202))
    with pytest.raises(GraphFehler):
        client.post("me/sendMail", {"message": {}})
    assert len(session.aufrufe) == 1

    client, session = _graph(Antwort(429, {"error": {"code": "TooManyRequests", "message": "x"}}, kopf={"Retry-After": "1"}),
                             Antwort(202))
    client.post("me/sendMail", {"message": {}})                                       # gedrosselt = nicht ausgeführt
    assert len(session.aufrufe) == 2

    for kam_nicht_an in (requests.ConnectTimeout("kein Aufbau"),
                         requests.ConnectionError(urllib3.exceptions.MaxRetryError(
                             None, "/", urllib3.exceptions.NewConnectionError(None, "offline")))):
        session = _Abbruch(kam_nicht_an, Antwort(202))
        _graph_mit(session).post("me/sendMail", {"message": {}})                       # Verbindung kam nie zustande
        assert len(session.aufrufe) == 2

    session = _Abbruch(requests.ReadTimeout("zu langsam"), Antwort(daten={"ok": 1}))
    assert _graph_mit(session).get("me") == {"ok": 1}                                  # Lesen darf wiederholt werden


# =========================================================================== Outlook-Mail
ROH_MAIL = {
    "id": "AAA", "subject": "Angebot", "from": {"emailAddress": {"name": "Erika Muster", "address": "Erika@Example.org"}},
    "toRecipients": [{"emailAddress": {"address": "ich@example.org"}}], "ccRecipients": [{"emailAddress": {"address": "cc@example.org"}}],
    "receivedDateTime": "2026-11-14T08:30:00Z", "isRead": False, "bodyPreview": "Hallo …", "importance": "high",
    "hasAttachments": True, "categories": ["Arbeit"], "conversationId": "conv-1", "webLink": "https://outlook.office.com/x",
    "flag": {"flagStatus": "flagged"}, "isDraft": False, "body": {"contentType": "text", "content": "Hallo,\nbitte antworten."},
}


def test_mail_wird_aus_graph_json_uebersetzt():
    mail = mail_aus_graph(ROH_MAIL)
    assert (mail.id, mail.betreff, mail.von_name, mail.von_adresse) == ("AAA", "Angebot", "Erika Muster", "erika@example.org")
    assert mail.empfangen == datetime.fromisoformat("2026-11-14T08:30:00+00:00")
    assert not mail.gelesen and mail.wichtig and mail.hat_anhang and mail.markiert
    assert mail.an == ("ich@example.org",) and mail.cc == ("cc@example.org",) and mail.text.endswith("antworten.")
    leer = mail_aus_graph({"id": "B"})
    assert leer.betreff == "" and leer.von_adresse == "" and leer.empfangen is None
    assert mail_aus_graph({"id": "C", "body": {"contentType": "html", "content": "<b>x</b>"}}).text == ""   # kein HTML als Text ausgeben


def test_nachrichtenliste_suche_und_filter_bilden_gueltige_graph_parameter():
    client, session = _graph(Antwort(daten={"value": [ROH_MAIL]}), Antwort(daten={"value": [ROH_MAIL]}), Antwort(daten={"value": []}))
    post = OutlookMail(client)
    assert post.nachrichten("inbox", anzahl=10)[0].id == "AAA"
    params = session.aufrufe[0][2]["params"]
    assert session.aufrufe[0][1].endswith("/me/mailFolders/inbox/messages")
    assert params["$orderby"] == "receivedDateTime desc" and params["$top"] == 10 and "$search" not in params

    post.nachrichten("inbox", suche='Rechnung "2026"', nur_ungelesen=True)
    params = session.aufrufe[1][2]["params"]
    assert params["$search"] == '"Rechnung  2026"' and "$orderby" not in params and "$filter" not in params   # nicht kombinierbar

    post.nachrichten("inbox", nur_ungelesen=True)
    assert session.aufrufe[2][2]["params"]["$filter"] == "isRead eq false"


def test_nachricht_im_detail_fordert_text_statt_html_und_laedt_anhaenge():
    client, session = _graph(
        Antwort(daten=ROH_MAIL),
        Antwort(daten={"value": [{"id": "att1", "name": "angebot.pdf", "size": 1234, "contentType": "application/pdf", "isInline": False}]}),
        Antwort(inhalt=b"%PDF-1.7"),
    )
    post = OutlookMail(client)
    mail = post.nachricht("AAA")
    assert session.aufrufe[0][2]["headers"]["Prefer"] == 'outlook.body-content-type="text"'
    assert mail.anhaenge[0].name == "angebot.pdf" and mail.anhaenge[0].groesse == 1234
    assert post.anhang_herunterladen("AAA", "att1") == b"%PDF-1.7"
    assert session.aufrufe[2][1].endswith("/me/messages/AAA/attachments/att1/$value")


def test_schreibende_mailaktionen_verwenden_die_dokumentierten_endpunkte():
    client, session = _graph(*[Antwort(daten={"id": f"neu-{i}"}) for i in range(8)], Antwort(204), Antwort(202))
    post = OutlookMail(client)
    post.als_gelesen("A", True)
    post.markieren("A", False)
    post.kategorien_setzen("A", ["Wichtig"])
    assert post.archivieren("A") == "neu-3" and post.in_papierkorb("A") == "neu-4"
    assert post.antwort_entwurf("A", "Danke!", allen=True) == "neu-5"
    assert post.weiterleitung_entwurf("A", ["b@example.org"], "zur Info") == "neu-6"
    assert post.entwurf_erstellen(["b@example.org"], "Betreff", "Text") == "neu-7"
    post.entwurf_senden("neu-7")
    post.senden(["b@example.org", " c@example.org "], "Hallo", "Text", cc=["d@example.org"])

    aufrufe = [(m, url.split("/v1.0/")[1], kw.get("json")) for m, url, kw in session.aufrufe]
    assert aufrufe[0] == ("PATCH", "me/messages/A", {"isRead": True})
    assert aufrufe[1][2] == {"flag": {"flagStatus": "notFlagged"}}
    assert aufrufe[3] == ("POST", "me/messages/A/move", {"destinationId": "archive"})
    assert aufrufe[4][2] == {"destinationId": "deleteditems"}                     # verschieben, nicht endgültig löschen
    assert aufrufe[5] == ("POST", "me/messages/A/createReplyAll", {"comment": "Danke!"})
    assert aufrufe[6][1] == "me/messages/A/createForward" and aufrufe[6][2]["toRecipients"][0]["emailAddress"]["address"] == "b@example.org"
    assert aufrufe[7][2]["body"] == {"contentType": "Text", "content": "Text"}
    assert aufrufe[8][:2] == ("POST", "me/messages/neu-7/send")
    gesendet = aufrufe[9][2]
    assert aufrufe[9][1] == "me/sendMail" and gesendet["saveToSentItems"] is True
    assert [e["emailAddress"]["address"] for e in gesendet["message"]["toRecipients"]] == ["b@example.org", "c@example.org"]
    assert not any(m == "DELETE" for m, _, _ in aufrufe)


@pytest.mark.parametrize("adressen", [[], ["kein-at"], ["a@b@c"], ["mit leer@example.org"]])
def test_senden_lehnt_ungueltige_empfaenger_ab_bevor_etwas_gesendet_wird(adressen):
    client, session = _graph()
    with pytest.raises(ValueError):
        OutlookMail(client).senden(adressen, "x", "y")
    assert session.aufrufe == []


def test_delta_synchronisation_liefert_aenderungen_entfernte_und_neuen_link():
    client, session = _graph(
        Antwort(daten={"value": [ROH_MAIL], "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta?$skiptoken=1"}),
        Antwort(daten={"value": [{"id": "weg", "@removed": {"reason": "deleted"}}], "@odata.deltaLink": "https://graph.microsoft.com/v1.0/delta?token=neu"}),
        Antwort(daten={"value": [], "@odata.deltaLink": "https://graph.microsoft.com/v1.0/delta?token=neuer"}),
    )
    post = OutlookMail(client)
    geaendert, entfernt, link = post.synchronisieren("inbox")
    assert [m.id for m in geaendert] == ["AAA"] and entfernt == ["weg"] and link.endswith("token=neu")
    assert session.aufrufe[0][1].endswith("/me/mailFolders/inbox/messages/delta")

    geaendert, entfernt, link2 = post.synchronisieren("inbox", delta_link=link)
    assert geaendert == [] and entfernt == [] and link2.endswith("token=neuer")
    assert session.aufrufe[2][1] == link                                           # Fortsetzung am gespeicherten Link


def test_unterhaltung_wird_chronologisch_sortiert_und_id_wird_maskiert():
    spaeter = {**ROH_MAIL, "id": "2", "receivedDateTime": "2026-11-15T08:30:00Z"}
    client, session = _graph(Antwort(daten={"value": [spaeter, ROH_MAIL]}))
    verlauf = OutlookMail(client).unterhaltung("conv'1")
    assert [m.id for m in verlauf] == ["AAA", "2"]
    assert session.aufrufe[0][2]["params"]["$filter"] == "conversationId eq 'conv''1'"


# =========================================================================== Kalender & Kontakte
def test_kalender_zeitraum_zeitzone_und_onlinetermine():
    client, session = _graph(Antwort(daten={"value": [{
        "id": "E1", "subject": "Projektrunde", "start": {"dateTime": "2026-11-16T09:00:00.0000000", "timeZone": "Europe/Berlin"},
        "end": {"dateTime": "2026-11-16T10:00:00.0000000"}, "isAllDay": False, "location": {"displayName": "Raum 2"},
        "organizer": {"emailAddress": {"name": "Erika"}}, "isOnlineMeeting": True, "onlineMeeting": {"joinUrl": "https://teams.microsoft.com/l/x"},
    }, {"id": "E2", "subject": None, "start": {}, "end": {}}]}))
    termine = OutlookKalender(client).termine(date(2026, 11, 16), date(2026, 11, 16))
    erster = termine[0]
    assert (erster.betreff, erster.start, erster.ort, erster.online) == ("Projektrunde", datetime(2026, 11, 16, 9), "Raum 2", True)
    assert erster.beitritts_link.startswith("https://teams.microsoft.com") and termine[1].betreff == "(ohne Titel)" and termine[1].start is None
    _, url, kw = session.aufrufe[0]
    assert url.endswith("/me/calendarView") and kw["headers"]["Prefer"] == 'outlook.timezone="Europe/Berlin"'
    assert kw["params"]["startDateTime"] == "2026-11-16T00:00:00" and kw["params"]["endDateTime"] == "2026-11-17T00:00:00"
    with pytest.raises(ValueError):
        OutlookKalender(client).termine(date(2026, 11, 17), date(2026, 11, 16))


def test_termin_erstellen_prueft_eingaben_und_sendet_lokale_zeit():
    client, session = _graph(Antwort(daten={"id": "neu", "subject": "Zahnarzt", "start": {"dateTime": "2026-11-20T15:00:00"}, "end": {"dateTime": "2026-11-20T16:00:00"}}))
    kalender = OutlookKalender(client)
    termin = kalender.termin_erstellen("Zahnarzt", datetime(2026, 11, 20, 15, 0), ort="Praxis")
    nutzlast = session.aufrufe[0][2]["json"]
    assert termin.id == "neu" and session.aufrufe[0][1].endswith("/me/events")
    assert nutzlast["start"] == {"dateTime": "2026-11-20T15:00:00", "timeZone": "Europe/Berlin"}
    assert nutzlast["end"]["dateTime"] == "2026-11-20T16:00:00" and nutzlast["location"] == {"displayName": "Praxis"}
    with pytest.raises(ValueError):
        kalender.termin_erstellen("  ", datetime(2026, 11, 20, 15))
    with pytest.raises(ValueError):
        kalender.termin_erstellen("x", datetime(2026, 11, 20, 15), datetime(2026, 11, 20, 14))
    assert len(session.aufrufe) == 1


def test_kontakte_laden_und_durchsuchen():
    client, _ = _graph(Antwort(daten={"value": [
        {"id": "1", "displayName": "Erika Muster", "emailAddresses": [{"address": "Erika@Example.org"}], "companyName": "Muster GmbH", "businessPhones": ["030 1"]},
        {"id": "2", "displayName": "Max Beispiel", "emailAddresses": [], "mobilePhone": "0170"},
    ]}))
    kontakte = OutlookKontakte(client).kontakte()
    assert kontakte[0].adressen == ("erika@example.org",) and kontakte[0].telefon == "030 1" and kontakte[1].telefon == "0170"
    assert [k.name for k in OutlookKontakte.suchen(kontakte, "muster")] == ["Erika Muster"]
    assert [k.name for k in OutlookKontakte.suchen(kontakte, "EXAMPLE.org")] == ["Erika Muster"]
    assert len(OutlookKontakte.suchen(kontakte, "")) == 2


# =========================================================================== Teams
def test_teams_kanaele_und_nachrichten_ohne_systemereignisse():
    client, session = _graph(
        Antwort(daten={"value": [{"id": "T1", "displayName": "Projekt A", "description": None}]}),
        Antwort(daten={"value": [{"id": "K1", "displayName": "Allgemein", "membershipType": "standard"}]}),
        Antwort(daten={"value": [
            {"id": "m2", "messageType": "message", "createdDateTime": "2026-11-15T10:05:00Z", "from": {"user": {"displayName": "Max"}},
             "body": {"contentType": "html", "content": "<p>Bin <b>dabei</b> &amp; bringe Kuchen</p>"}},
            {"id": "sys", "messageType": "systemEventMessage", "body": {"content": "<systemEventMessage/>"}},
            {"id": "del", "messageType": "message", "deletedDateTime": "2026-11-15T10:06:00Z", "body": {"content": "weg"}},
            {"id": "m1", "messageType": "message", "createdDateTime": "2026-11-15T10:00:00Z", "from": {"user": {"displayName": "Erika"}},
             "body": {"contentType": "text", "content": "Treffen um 15 Uhr?"}},
        ]}),
    )
    dienst = teams_modul.TeamsDienst(client)
    assert dienst.teams()[0].name == "Projekt A" and dienst.kanaele("T1")[0].name == "Allgemein"
    nachrichten = dienst.kanal_nachrichten("T1", "K1")
    assert [(n.von, n.text) for n in nachrichten] == [("Erika", "Treffen um 15 Uhr?"), ("Max", "Bin dabei & bringe Kuchen")]
    assert session.aufrufe[2][1].endswith("/teams/T1/channels/K1/messages")
    text = teams_modul.als_gespraechstext(nachrichten)
    assert text.splitlines()[0].endswith("Erika: Treffen um 15 Uhr?") and "<" not in text


def test_fehlende_teams_berechtigung_wird_klar_gemeldet_statt_verschleiert():
    client, _ = _graph(Antwort(403, {"error": {"code": "Forbidden", "message": "Missing scope"}}))
    with pytest.raises(GraphFehler) as fehler:
        teams_modul.TeamsDienst(client).kanal_nachrichten("T1", "K1")
    assert fehler.value.berechtigung_fehlt

    client, _ = _graph(Antwort(403, {"error": {"code": "Forbidden", "message": "No license"}}))
    ok, meldung = teams_modul.TeamsDienst(client).verfuegbarkeit()
    assert ok is False and "Lizenz" in meldung
    client, _ = _graph(Antwort(daten={"value": []}))
    assert teams_modul.TeamsDienst(client).verfuegbarkeit() == (True, "0 Team(s) gefunden.")


def test_chats_und_besprechungen():
    client, session = _graph(
        Antwort(daten={"value": [{"id": "C1", "topic": None, "chatType": "oneOnOne",
                                  "lastMessagePreview": {"createdDateTime": "2026-11-15T09:00:00Z", "body": {"content": "<div>Bis gleich</div>"}}}]}),
        Antwort(daten={"value": [
            {"id": "E1", "subject": "Online", "start": {"dateTime": "2026-11-16T09:00:00"}, "end": {"dateTime": "2026-11-16T10:00:00"}, "isOnlineMeeting": True},
            {"id": "E2", "subject": "Vor Ort", "start": {"dateTime": "2026-11-16T11:00:00"}, "end": {"dateTime": "2026-11-16T12:00:00"}, "isOnlineMeeting": False},
        ]}),
    )
    dienst = teams_modul.TeamsDienst(client)
    chat = dienst.chats()[0]
    assert (chat.titel, chat.art, chat.letzte_nachricht) == ("Einzelchat", "Einzelchat", "Bis gleich")
    assert session.aufrufe[0][2]["params"]["$expand"] == "lastMessagePreview"
    assert [t.betreff for t in dienst.besprechungen(date(2026, 11, 16), date(2026, 11, 16))] == ["Online"]


def test_funktionsumfang_benennt_grenzen_ehrlich():
    status = {eintrag[1] for eintrag in teams_modul.FUNKTIONSUMFANG}
    assert status == {"vollständig", "teilweise", "nicht verfügbar"}
    texte = " ".join(e[0] for e in teams_modul.FUNKTIONSUMFANG)
    assert "Nachrichten senden" in texte and "Echtzeit" in texte
    assert teams_modul.html_zu_text("<p>a</p><p>b<br>c</p>&nbsp;&lt;x&gt;") == "a\nb\nc\n\xa0<x>"


# =========================================================================== Fassade (Postfach + Auswertung)
def _dienst(tmp_path, *antworten):
    from src.application.services.microsoft_dienst import MicrosoftDienst

    konfig_speichern(tmp_path, MicrosoftKonfig(client_id=CLIENT_ID))
    store = SecretStore(tmp_path, backend=SitzungsBackend())
    store.set(TOKEN_SCHLUESSEL, json.dumps({"client_id": CLIENT_ID, "access_token": "z", "refresh_token": "r", "expires_at": 9e12}))
    session = Session(*antworten)
    return MicrosoftDienst(tmp_path, store=store, session=session), session


def test_postfach_wird_geladen_bewertet_und_regeln_werden_ausgefuehrt(tmp_path):
    from src.application.services import mail_intelligenz as mi

    wichtig = {**ROH_MAIL, "id": "W", "subject": "Unterlagen", "bodyPreview": "Bitte sende mir die Unterlagen bis zum 17.11.2026.",
               "toRecipients": [{"emailAddress": {"address": "ich@example.org"}}]}
    del wichtig["body"]                      # Listenantworten von Graph enthalten nur die Vorschau
    werbung = {"id": "N", "subject": "Angebote der Woche", "from": {"emailAddress": {"name": "Shop", "address": "newsletter@shop.example"}},
               "receivedDateTime": "2026-11-14T07:00:00Z", "isRead": False, "bodyPreview": "Jetzt sparen"}
    dienst, session = _dienst(
        tmp_path,
        Antwort(daten={"value": [wichtig, werbung]}),                                   # Posteingang
        Antwort(daten={"displayName": "Ich", "mail": "Ich@Example.org"}),               # Profil
        Antwort(daten={"value": [{"id": "k", "displayName": "Erika", "emailAddresses": [{"address": "erika@example.org"}]}]}),  # Kontakte
        Antwort(daten={"id": "N"}),                                                     # Regel: als gelesen
        Antwort(daten={"value": [{"id": "ordner-werbung", "displayName": "Werbung"}]}), # Ordnerliste
        Antwort(daten={"id": "N2"}),                                                    # Regel: verschieben
        Antwort(daten={"value": []}),                                                   # Gesendet
    )
    dienst.regeln.speichern([mi.MailRegel("Shop", absender_enthaelt="shop.example", als_gelesen=True, verschieben_nach="werbung")])

    stand = dienst.postfach_laden(regeln_ausfuehren=True, heute=date(2026, 11, 15),
                                  jetzt=datetime.fromisoformat("2026-11-20T12:00:00+00:00"))

    assert [m.id for m in stand.mails] == ["W"]                                        # Werbung wurde wegsortiert
    assert stand.analysen["W"].prioritaet == mi.HOCH
    assert "Kontakten" in " ".join(stand.analysen["W"].gruende) and "nur an dich" in " ".join(stand.analysen["W"].gruende)
    assert stand.uebersicht.gesamt == 1 and stand.uebersicht.mit_frist == 1
    assert [m.id for m in stand.offene_antworten] == ["W"]                             # 6 Tage alt, keine Antwort gesendet
    assert len(stand.regel_aktionen) == 2 and "verschoben" in stand.regel_aktionen[1]
    wege = [(m, url.split("/v1.0/")[1]) for m, url, _ in session.aufrufe]
    assert ("PATCH", "me/messages/N") in wege and ("POST", "me/messages/N/move") in wege
    assert session.aufrufe[5][2]["json"] == {"destinationId": "ordner-werbung"}


def test_regeln_laufen_nicht_bei_suche_und_fehlender_ordner_verschiebt_nichts(tmp_path):
    from src.application.services import mail_intelligenz as mi

    werbung = {"id": "N", "subject": "Angebot", "from": {"emailAddress": {"address": "a@shop.example"}}, "isRead": True}
    dienst, session = _dienst(
        tmp_path, Antwort(daten={"value": [werbung]}), Antwort(daten={"mail": "ich@example.org"}), Antwort(daten={"value": []}),
    )
    dienst.regeln.speichern([mi.MailRegel("Shop", absender_enthaelt="shop", verschieben_nach="GibtEsNicht")])
    stand = dienst.postfach_laden(suche="Angebot", regeln_ausfuehren=True, heute=date(2026, 11, 15))
    assert [m.id for m in stand.mails] == ["N"] and stand.regel_aktionen == []
    assert all(methode == "GET" for methode, _, _ in session.aufrufe)

    dienst, session = _dienst(
        tmp_path / "b", Antwort(daten={"value": [werbung]}), Antwort(daten={"mail": "ich@example.org"}), Antwort(daten={"value": []}),
        Antwort(daten={"value": [{"id": "x", "displayName": "Anderer"}]}), Antwort(daten={"value": []}),
    )
    dienst.regeln.speichern([mi.MailRegel("Shop", absender_enthaelt="shop", verschieben_nach="GibtEsNicht")])
    stand = dienst.postfach_laden(regeln_ausfuehren=True, heute=date(2026, 11, 15))
    assert [m.id for m in stand.mails] == ["N"] and "nicht gefunden" in stand.regel_aktionen[0]
    assert not any(methode == "POST" for methode, _, _ in session.aufrufe)


def test_abgleichstand_wird_gespeichert_und_erster_lauf_meldet_keine_flut(tmp_path):
    dienst, session = _dienst(
        tmp_path,
        Antwort(daten={"value": [ROH_MAIL], "@odata.deltaLink": "https://graph.microsoft.com/v1.0/d?t=1"}),
        Antwort(daten={"value": [ROH_MAIL, {"id": "weg", "@removed": {}}], "@odata.deltaLink": "https://graph.microsoft.com/v1.0/d?t=2"}),
    )
    assert dienst.neue_mails_seit_letztem_abgleich() == (0, 0)          # Erstabgleich: Bestand, keine „neuen“ Mails
    assert dienst.neue_mails_seit_letztem_abgleich() == (1, 1)
    assert session.aufrufe[1][1] == "https://graph.microsoft.com/v1.0/d?t=1"
    gespeichert = json.loads((tmp_path / "Microsoft_Ordner" / "sync.json").read_text(encoding="utf-8"))
    assert list(gespeichert.values()) == ["https://graph.microsoft.com/v1.0/d?t=2"]
    assert "access_token" not in (tmp_path / "Microsoft_Ordner" / "sync.json").read_text(encoding="utf-8")
