"""
Schlanker HTTP-Client für die offizielle beste.schule API.

Recherche-Quellen (Stand: 04.09.2026), da die interaktive API-Referenz auf
https://beste.schule/docs/ hinter einem Login liegt und nicht anonym
durchsuchbar war:
    - https://beste.schule/documentation/entwickler-in/verwendung-der-api
    - https://beste.schule/documentation/entwickler-in/aufbau-der-routen
    - https://beste.schule/documentation/entwickler-in/query-parameter
    - Als Gegenprobe die quelloffene Home-Assistant-Integration "beste-schule"
      von RF1705 (github.com/RF1705/beste-schule), die dieselbe offizielle
      API produktiv nutzt.

Dadurch BESTÄTIGT und in diesem Client entsprechend umgesetzt:
    - Auth-Header: "Authorization: Bearer <TOKEN>" + "Accept: application/json"
    - Jede Ressource besitzt eine Index-Route in der Mehrzahl, z.B.
      GET /finalgrades (nicht z.B. /finalgrade oder /grades/final)
    - Filtern erfolgt über "filter[<feld>]=<wert>", global u.a. verfügbar für
      student/group/subject/interval/year/teacher
    - Verknüpfte Objekte lassen sich mit "include=<a>,<b>" mitladen, z.B.
      /finalgrades?include=subject,interval - Antwortobjekte enthalten die
      Felder dann direkt (kein zusätzliches "attributes"-Verschachteln)
    - journal = Klassenbuch, journal-lesson = Unterrichtsstunde im
      Klassenbuch -> die Index-Route dafür folgt der o.g. Konvention und
      heißt "journal-lessons" (ersetzt die frei geratene Route
      "/journal/day-student" aus der ursprünglichen Version)

Bewusst NICHT geändert, weil öffentlich nicht abschließend zu verifizieren:
    - Die genaue Route für den klassischen/statischen Stundenplan. Dafür
      bleibt die Fallback-Kette aus der ursprünglichen Version aktiv.
      Taucht im Tab "Verbindungsdetails" ein 404 auf: im eingeloggten
      Browser den Netzwerk-Tab von beste.schule öffnen, die dort sichtbare
      Route in `stundenplan_abrufen()` unten ergänzen - der Rest der App
      muss dafür nicht angefasst werden.
"""

import requests

API_BASIS_URL = "https://beste.schule/api"
STANDARD_TIMEOUT = 12  # Sekunden


class BesteSchuleAPIError(Exception):
    """Wird ausgelöst, wenn eine Anfrage an die beste.schule API fehlschlägt."""

    def __init__(self, nachricht, status_code=None):
        super().__init__(nachricht)
        self.status_code = status_code


def feld(objekt, name, standard=""):
    """Liest ein Feld defensiv aus einer API-Antwort.

    Unterstützt sowohl ein flaches Objekt ({"value": 1, ...}, laut
    offizieller Doku der Normalfall) als auch - zur Sicherheit - ein
    JSON:API-artig unter "attributes" verschachteltes Objekt."""
    if not isinstance(objekt, dict):
        return standard
    if name in objekt and objekt.get(name) not in (None, ""):
        return objekt.get(name)
    attrs = objekt.get("attributes")
    if isinstance(attrs, dict) and attrs.get(name) not in (None, ""):
        return attrs.get(name)
    return standard


class BesteSchuleAPI:
    """Führt authentifizierte GET-Anfragen gegen die beste.schule API aus.

    Läuft rein synchron/blockierend - wer diese Klasse nutzt, MUSS ihre
    Methoden aus einem Hintergrund-Thread aufrufen, damit die GUI
    währenddessen nicht einfriert (siehe ui_frame.py, aktualisieren())."""

    def __init__(self, token: str):
        token = (token or "").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise ValueError("Kein API-Token übergeben.")
        self.token = token
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        })

    def _get(self, pfad, **query_parameter):
        url = f"{API_BASIS_URL}{pfad}"
        bereinigt = {k: v for k, v in query_parameter.items() if v is not None}
        try:
            antwort = self._session.get(url, params=bereinigt or None, timeout=STANDARD_TIMEOUT)
        except requests.exceptions.Timeout as exc:
            raise BesteSchuleAPIError("beste.schule antwortet nicht (Zeitüberschreitung) – später erneut versuchen.") from exc
        except requests.exceptions.ConnectionError as exc:      # E39: offline o. ä. – vorher roher urllib3-Text
            raise BesteSchuleAPIError("Keine Verbindung zu beste.schule – bitte die Internetverbindung prüfen.") from exc
        except requests.exceptions.RequestException as exc:
            raise BesteSchuleAPIError(f"Netzwerkfehler bei {pfad} ({type(exc).__name__}).") from exc

        if antwort.status_code == 401:
            raise BesteSchuleAPIError("Token wurde abgelehnt (401) - bitte neu verbinden.", 401)
        if antwort.status_code == 403:
            raise BesteSchuleAPIError(f"Kein Zugriff auf {pfad} (403).", 403)
        if antwort.status_code == 404:
            raise BesteSchuleAPIError(f"Route {pfad} existiert nicht (404).", 404)
        if not antwort.ok:
            raise BesteSchuleAPIError(
                f"{pfad} antwortete mit Status {antwort.status_code}: {antwort.text[:200]}",
                antwort.status_code,
            )
        try:
            return antwort.json()
        except ValueError as exc:
            raise BesteSchuleAPIError(f"Antwort von {pfad} war kein gültiges JSON.") from exc

    @staticmethod
    def _als_liste(rohdaten):
        """Normalisiert Antworten auf eine einfache Python-Liste, egal ob
        die API mit {"data": [...]} oder direkt mit [...] antwortet."""
        if isinstance(rohdaten, dict):
            return rohdaten.get("data", [])
        if isinstance(rohdaten, list):
            return rohdaten
        return []

    def _erste_erfolgreiche_route(self, versuche):
        """versuche: Liste aus (pfad, query_parameter_dict), der Reihe nach
        ausprobiert. Gibt (rohdaten, pfad) der ersten erfolgreichen Route
        zurück, oder wirft den letzten Fehler, wenn alle fehlschlagen."""
        letzter_fehler = BesteSchuleAPIError("Keine Route angegeben.")
        for pfad, query_parameter in versuche:
            try:
                return self._get(pfad, **query_parameter), pfad
            except BesteSchuleAPIError as exc:
                letzter_fehler = exc
        raise letzter_fehler

    # ------------------------------------------------------------------
    # Öffentliche Abfragen
    # ------------------------------------------------------------------

    def verbindung_testen(self):
        """Wirft eine BesteSchuleAPIError, wenn der Token ungültig ist -
        wird beim Klick auf 'Verbinden' genutzt, um sofort Rückmeldung zu
        geben statt eines falschen Tokens, der erst später aktualisiert."""
        self.profil_abrufen()
        return True

    def profil_abrufen(self):
        """Profil des eingeloggten Nutzers. Kein Standard-Index-Endpunkt,
        daher mit Fallback-Kette."""
        daten, _pfad = self._erste_erfolgreiche_route([
            ("/profile", {}),
            ("/me", {}),
        ])
        if isinstance(daten, dict):
            return daten.get("data", daten)
        return daten

    def endnoten_abrufen(self):
        """Endnoten inkl. Fach & Halbjahr, neueste zuerst.
        GET /finalgrades?include=subject,interval - vollständig durch die
        offizielle Doku bestätigt (Index-Route + include-Syntax)."""
        rohdaten = self._get("/finalgrades", include="subject,interval")
        liste = self._als_liste(rohdaten)
        return sorted(liste, key=lambda eintrag: feld(eintrag, "given_at", ""), reverse=True)
    def noten_abrufen(self):
        """Normale Einzelnoten (Klassenarbeiten, Tests, mündliche Noten ...).
 
        GET /grades?include=collection - die Notensammlung ("collection")
        liefert Art (type), Bezeichnung (name) und Gewichtung (weighting).
        Weil nicht sicher ist, welche include-Werte die Schule zulässt, wird
        mit weniger include-Werten wiederholt, falls eine Anfrage abgelehnt
        wird. Mehrseitige Antworten werden zusammengesetzt.
        Gibt die rohen Einträge als Liste zurück (Auswertung: noten_logik.py)."""
        versuche = [
            {"include": "collection,subject,interval", "per_page": 250},
            {"include": "collection,subject", "per_page": 250},
            {"include": "collection", "per_page": 250},
            {"per_page": 250},
        ]
        letzter_fehler = BesteSchuleAPIError("Keine Route angegeben.")
        for query in versuche:
            try:
                rohdaten = self._get("/grades", **query)
            except BesteSchuleAPIError as exc:
                if exc.status_code == 401:
                    raise
                letzter_fehler = exc
                continue
 
            noten = list(self._als_liste(rohdaten))
            meta = rohdaten.get("meta") if isinstance(rohdaten, dict) else None
            letzte_seite = meta.get("last_page") if isinstance(meta, dict) else None
            if isinstance(letzte_seite, int):
                for seite in range(2, min(letzte_seite, 20) + 1):
                    noten.extend(self._als_liste(self._get("/grades", **query, page=seite)))
            return noten
        raise letzter_fehler
    def klassenbuch_abrufen(self):
        """Klassenbuch-Einträge (Unterrichtsstunden inkl. Vertretungen,
        Raum- und Themenangaben). 'journal-lessons' ergibt sich aus der
        offiziellen Namenskonvention (journal-lesson = Unterrichtsstunde
        im Klassenbuch, Index-Route = Mehrzahl). Die beiden weiteren
        Routen sind Fallbacks aus der ursprünglichen Version, für den
        Fall, dass an eurer Schule ein anderer API-Stand aktiv ist."""
        rohdaten, pfad = self._erste_erfolgreiche_route([
            ("/journal-lessons", {"include": "subject"}),
            ("/journal/day-student", {}),
            ("/journal/week-student", {}),
        ])
        return self._als_liste(rohdaten), pfad

    def stundenplan_abrufen(self):
        """Regulärer/statischer Stundenplan. Für diese konkrete Route gibt
        die öffentlich einsehbare Doku keine abschließende Bestätigung
        (siehe Modul-Docstring oben) - daher bewusst vorsichtige
        Fallback-Kette statt einer geratenen Einzel-Route."""
        rohdaten, pfad = self._erste_erfolgreiche_route([
            ("/time-tables/showCurrent", {}),
            ("/time-tables", {}),
            ("/lessons", {}),
        ])
        return self._als_liste(rohdaten), pfad
