from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

if TYPE_CHECKING:  # nur für Typhinweise; zur Laufzeit keine Abhängigkeit
    from src.infrastructure.ai.aufgaben_klassifikation import Aufgabenprofil


_BERLIN = ZoneInfo("Europe/Berlin")
_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")

# Grundsätze aus dem Jarvis-Reparaturauftrag (Phase 6). Vorher enthielt der Kontext ohne Werkzeuge
# „Keine Aktionswerkzeuge sind … freigegeben“ + „Nenne nur Fähigkeiten aus der folgenden Liste“ +
# „stelle genau eine kurze Rückfrage“ – Modelle schlossen daraus, sie könnten gar nichts (live belegt).
_GRUNDSAETZE = (
    "1. Bearbeite Aufgaben direkt und liefere Ergebnisse statt Absichtserklärungen.",
    "2. Nutze den vorhandenen Kontext und dein Fach- und Allgemeinwissen.",
    "3. Setze Werkzeuge nur ein, wenn die Aufgabe sie wirklich erfordert.",
    "4. Analysiere Werkzeugfehler konkret anhand der Fehlermeldung.",
    "5. Korrigiere behebbare Fehler selbstständig und versuche es mit geänderten Argumenten erneut.",
    "6. Stelle keine unnötigen Rückfragen; triff bei unwesentlichen Lücken eine kenntlich gemachte Annahme.",
    "7. Melde nichts als erledigt, was kein Werkzeug tatsächlich ausgeführt hat.",
    "8. Kommuniziere echte Grenzen (fehlende Werkzeuge, Berechtigungen, Daten) offen und konkret.",
)


def build_system_prompt(
    base_prompt: str,
    tools: list[dict[str, Any]] | None,
    *,
    now: datetime | None = None,
    aufgabe: "Aufgabenprofil | None" = None,
) -> str:
    current_time = datetime.now(_BERLIN) if now is None else _to_berlin(now)
    weekday = _WEEKDAYS[current_time.weekday()]
    tool_descriptions = _tool_descriptions(tools)
    tool_names = {name for name, _ in tool_descriptions}

    if tool_descriptions:
        capabilities = "\n".join(f"- {name}: {description}" for name, description in tool_descriptions)
        werkzeugregel = (
            "Nutze ein Werkzeug nur, wenn die Aufgabe es erfordert (z. B. Daten in DLive anlegen oder eigene Dateien "
            "und Notizen suchen oder lesen). Wissens-, Erklär- und Lernaufgaben beantwortest du direkt."
        )
    else:
        capabilities = "- keine (für diese Anfrage nicht nötig oder nicht freigegeben)"
        werkzeugregel = (
            "Für diese Anfrage stehen keine Werkzeuge bereit. Das ist bei Wissens-, Erklär- und Lernaufgaben normal: "
            "Beantworte sie direkt und vollständig aus deinem Wissen. Behaupte nicht, du hättest etwas in DLive "
            "gespeichert, angelegt oder gesucht."
        )

    teile = [
        base_prompt.rstrip(),
        "",
        "Verbindlicher Zeitkontext (Europe/Berlin): "
        f"{weekday}, {current_time:%Y-%m-%d}, {current_time:%H:%M}.",
        "Zielgruppe: persönliche Nutzer der DLive-Produktivitäts-App. "
        "Tonfall: freundlich, klar, natürlich und in der Du-Form.",
        "Arbeitsgrundsätze:",
        *_GRUNDSAETZE,
        "Behaupte keine Werkzeuge oder DLive-Funktionen, die unten nicht aufgeführt sind. Dein Wissen darfst du immer nutzen.",
        f"Für diese Anfrage freigegebene Werkzeuge:\n{capabilities}",
        werkzeugregel,
    ]
    if aufgabe is not None:
        teile.append(_aufgabenhinweis(aufgabe))
    teile.append("Beispiele für korrektes Verhalten:\n" + "\n".join(f"- {example}" for example in _usage_examples(tool_names)))
    return "\n".join(teile)


def _aufgabenhinweis(aufgabe: "Aufgabenprofil") -> str:
    """Kurzer, typabhängiger Arbeitsauftrag – die Klassifikation steht vor dem Modellaufruf fest."""
    from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp

    zeilen = [f"Erkannte Aufgabenart: {aufgabe.bezeichnung}."]
    if aufgabe.typ in {Aufgabentyp.WISSENSFRAGE, Aufgabentyp.ERKLAERUNG_LERNEN, Aufgabentyp.CODING, Aufgabentyp.RECHERCHE}:
        zeilen.append("Liefere das Ergebnis direkt – ohne Dateisuche, ohne erfundene Dateien oder Quellen, ohne Rückfrage.")
    if aufgabe.typ is Aufgabentyp.ERKLAERUNG_LERNEN:
        zeilen.append(
            "Gliedere mit Überschriften, erkläre fachlich korrekt und prüfungsnah: nenne konkrete Daten, Personen, "
            "Begriffe und Beispiele, begründe Bewertungen und erfinde nichts – kennzeichne Unsicheres."
        )
        zeilen.append(
            "Klausur- oder Übungsaufgaben: verwende Operatoren und alle Anforderungsbereiche (I Wiedergabe, II Erklärung/"
            "Analyse, III Beurteilung), gib einen kurzen Erwartungshorizont an und wiederhole nicht einfach den Lerntext."
        )
    if aufgabe.typ is Aufgabentyp.RECHERCHE:
        zeilen.append(
            "Du hast keinen Internetzugang: Antworte aus deinem Wissen, nenne den ungefähren Wissensstand und weise "
            "darauf hin, dass aktuelle Angaben geprüft werden sollten."
        )
    if aufgabe.typ in {Aufgabentyp.DATEISUCHE, Aufgabentyp.DATEI_ANALYSE}:
        zeilen.append("Nutze die freigegebenen Such- und Lesewerkzeuge und nenne nur tatsächlich gefundene Treffer.")
    if aufgabe.typ is Aufgabentyp.APP_ABFRAGE:
        zeilen.append(
            "Rufe für die Übersicht list_todos bzw. list_appointments auf (Datum als YYYY-MM-DD oder heute, morgen, "
            "Wochentag); DLive zeigt das Ergebnis direkt an. Erfinde keine Einträge."
        )
    # F21: Ergänzung zur technischen Quellenbindung (quellenbindung.py) – der Prompt allein schützt nicht.
    absicht = getattr(getattr(aufgabe, "notizabsicht", None), "value", None)
    if absicht == "inhalt":
        zeilen.append(
            "Gefragt ist der Inhalt eigener Notizen des Nutzers: Gib nur wieder, was in einem erfolgreichen "
            "read_note-Ergebnis steht. Konntest du keine Notiz lesen, sage das ehrlich, statt Inhalte zu vermuten."
        )
    elif absicht == "titel":
        zeilen.append("Gefragt sind passende Notizen: Nenne die Treffer aus search_notes; ihren Inhalt kennst du ohne read_note nicht.")
    schritte = tuple(getattr(aufgabe, "dlive_schritte", ()) or ())
    if schritte:   # E26 Paket 3
        zeilen.append(
            "Dieser Auftrag hat mehrere Schritte – führe JEDEN der Reihe nach mit dem passenden Werkzeug aus: "
            + " ".join(f"{nummer}. {schritt.text}." for nummer, schritt in enumerate(schritte, start=1))
            + " Rufe die Werkzeuge einzeln nacheinander auf (je Aufruf genau EIN Werkzeugname). Er gilt erst als "
            "erledigt, wenn alle Schritte ausgeführt sind; DLive meldet das Ergebnis selbst."
        )
    elif aufgabe.teilaufgaben:
        zeilen.append("Behandle ausdrücklich jeden dieser verlangten Teile: " + "; ".join(aufgabe.teilaufgaben) + ".")
    if aufgabe.typ is Aufgabentyp.ERKLAERUNG_LERNEN and aufgabe.teilaufgaben:
        zeilen.append("Schließe mit einem kurzen Abschnitt „Selbstkontrolle“, der jeden verlangten Teil abhakt.")
    if aufgabe.typ in {Aufgabentyp.ERKLAERUNG_LERNEN, Aufgabentyp.RECHERCHE, Aufgabentyp.CODING}:
        zeilen.append("Wird die Ausgabe sehr lang, schreibe einfach weiter – bei einem Abbruch wird automatisch fortgesetzt.")
    return " ".join(zeilen)


def _to_berlin(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=_BERLIN)
    return value.astimezone(_BERLIN)


def _tool_descriptions(tools: list[dict[str, Any]] | None) -> list[tuple[str, str]]:
    descriptions = []
    for schema in tools or []:
        if not isinstance(schema, dict):
            continue
        function = schema.get("function")
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        description = function.get("description", "")
        parameters = function.get("parameters", {})
        properties = parameters.get("properties", {}) if isinstance(parameters, dict) else {}
        required = set(parameters.get("required", [])) if isinstance(parameters, dict) else set()
        fields = [
            f"{field}{' (erforderlich)' if field in required else ''}"
            for field in properties
        ] if isinstance(properties, dict) else []
        detail = str(description).strip() or "Freigegebenes Werkzeug."
        if fields:
            detail += " Felder: " + ", ".join(fields) + "."
        descriptions.append((name, detail))
    return descriptions


def _usage_examples(tool_names: set[str]) -> list[str]:
    examples = []
    if "create_todo" in tool_names:
        examples.append(
            "Bei einem ausdrücklich gewünschten Todo rufe create_todo einmal mit dem Titel "
            "und nur den vom Nutzer genannten optionalen Feldern auf."
        )
    if "create_calendar_event" in tool_names:
        examples.append(
            "Bei einem ausdrücklich gewünschten Termin nutze create_calendar_event; bestätige "
            "Datum und Kategorie erst anhand des Executor-Ergebnisses."
        )
    if "update_todo" in tool_names:
        examples.append("Zum Ändern eines ToDos: erst search_todos, dann update_todo mit der ID und nur den geänderten Feldern.")
    if "append_to_note" in tool_names:
        examples.append("Zum Ergänzen einer Notiz: erst search_notes, dann append_to_note mit der ID und genau dem Text des Nutzers.")
    if "update_appointment" in tool_names:   # E26 Paket 2
        examples.append("Zum Ändern eines Termins: erst search_appointments, dann update_appointment mit der ID und nur den geänderten Feldern.")
    if "complete_appointment" in tool_names:   # Phase 0, 10.12.2026
        examples.append("Zum Abhaken eines Termins: erst search_appointments, dann complete_appointment mit der ID.")
    if tool_names & {"delete_todo", "delete_appointment", "delete_note"}:
        examples.append("Zum Löschen: erst suchen, dann genau EINEN Eintrag mit seiner ID löschen, den der Nutzer genannt hat; "
                        "DLive fragt den Nutzer vorher um Bestätigung. Gibt es keinen passenden Eintrag, sage das.")
    if tool_names - {"create_todo", "create_calendar_event"}:
        examples.append("Nutze ausschließlich das passende Werkzeug aus der freigegebenen Werkzeugliste.")
    examples.extend((
        "Bei einer Wissens- oder Lernaufgabe (z. B. „Erkläre …“, „Erstelle eine Lernunterlage …“) antworte direkt "
        "mit dem vollständigen Ergebnis – ohne Werkzeug und ohne Rückfrage.",
        "Bei einer normalen Begrüßung antworte kurz im Chat und rufe kein Werkzeug auf.",
        "Melde eine Aktion nur bei Executor-Ergebnis success=true als erledigt; nenne sonst den echten Fehler.",
        "Fehlt für eine folgenreiche Aktion eine wesentliche Angabe, frage einmal kurz nach; sonst triff eine "
        "kenntlich gemachte Annahme.",
    ))
    return examples[:5]
