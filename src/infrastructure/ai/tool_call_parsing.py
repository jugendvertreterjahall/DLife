"""Werkzeugaufrufe aus Modellantworten lesen – EIN Parser für Chat und Coding-Agent.

Vorher gab es zwei Parser mit unterschiedlicher Logik. Der des Coding-Agenten
kannte bei reinem JSON-Text den Schlüssel ``parameters`` nicht: Ein Aufruf wie
``{"name": "search_text", "parameters": {"query": "…"}}`` kam ohne Argumente an,
und die Prüfung meldete die mitgeschickten Werte als „fehlend“.

Lesbare Formen:
* natives ``tool_calls``-Feld (Ollama, OpenAI-kompatibel), Argumente als Objekt oder JSON-Text
* reiner JSON-Text: ein Objekt, eine Liste oder mehrere Objekte getrennt durch ``;``/``,``/Zeilen
* JSON in einem Codeblock
* EIN Aufruf als erstes JSON-Objekt in Fließtext (bewusst vorsichtig, siehe Tests)

Argumentschlüssel: ``arguments``, ``parameters``, ``params``, ``args``, ``input``.
Unbekannte Werkzeuge und unlesbare Aufrufe werden nicht verschluckt, sondern
gemeldet – damit das Modell eine konkrete Rückmeldung bekommt.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_ARGUMENT_SCHLUESSEL = ("arguments", "parameters", "params", "args", "input")


@dataclass(slots=True)
class ToolCallAnalyse:
    calls: list[dict[str, Any]] = field(default_factory=list)   # {"name", "arguments"} – nur angebotene Werkzeuge
    ids: list[str | None] = field(default_factory=list)          # parallel zu calls (native Aufruf-IDs)
    unbekannt: list[str] = field(default_factory=list)           # Namen nicht angebotener Werkzeuge
    fehlerhaft: list[str] = field(default_factory=list)          # Beschreibung unlesbarer Aufrufe
    nativ: bool = False

    @property
    def leer(self) -> bool:
        """Keinerlei Werkzeugabsicht erkennbar → die Antwort ist eine Textantwort."""
        return not (self.calls or self.unbekannt or self.fehlerhaft)


def extract_first_tool_call(text: str, allowed_names: set[str]) -> dict[str, Any] | None:
    payload = next(_json_objects_in_text(text), None)
    candidates = payload if isinstance(payload, list) else [payload]
    if not candidates or candidates == [None]:
        return None
    first_call = _as_tool_call(candidates[0])
    if first_call is None or first_call["name"] not in allowed_names:
        return None
    return first_call


def contains_tool_call_payload(text: str) -> bool:
    for payload in _json_objects_in_text(text):
        candidates = payload if isinstance(payload, list) else [payload]
        if any(_as_tool_call(candidate) is not None for candidate in candidates):
            return True
    return False


def contains_unverified_action_claim(text: str) -> bool:
    # F14 (17.11.): auch Code-Bezüge – live behauptete ein Coder nach dem Wiederholungsstopp „Die Funktion
    # `normalize_name` in `src/name_utils.py` wurde bereits aktualisiert“, ohne dass etwas geändert war.
    resource = (
        r"(?:todo|to[\s-]?do|kalendereintrag|termin|notiz|datei|ordner|lernschritt|lernplan|file|folder|test"
        r"|funktion|function|methode|method|klasse|class|code|quelltext|modul|module|implementierung|implementation"
        # live 18.11.: „Da die Änderung bereits erfolgreich durchgeführt wurde …“ (nichts war geändert)
        r"|änderung(?:en)?|aenderung(?:en)?|anpassung(?:en)?|changes?"
        r"|[\w./\\-]+\.(?:py|pyw|js|ts|tsx|jsx|java|cs|go|rs|rb|php|json|md|txt|toml|ya?ml|cfg|ini|html|css))"
    )
    action = (
        r"(?:erstellt|angelegt|gespeichert|hinzugef(?:ü|u)gt|eingetragen|geändert|geaendert|aktualisiert|bearbeitet"
        r"|gelöscht|geloescht|geschrieben|angepasst|umgesetzt|implementiert|behoben|korrigiert|ersetzt"
        r"|durchgeführt|durchgefuehrt|vorgenommen|erledigt|performed|completed|made"
        r"|created|added|saved|updated|modified|changed|deleted|wrote|fixed|implemented|replaced|corrected|applied)"
    )
    claim = re.search(
        rf"\b{resource}\b.{{0,80}}\b{action}\b|\b{action}\b.{{0,80}}\b{resource}\b",
        text,
        re.IGNORECASE,
    )
    if claim is None:
        return False
    nearby_text = text[max(0, claim.start() - 35):claim.end()].casefold()
    return not re.search(r"\b(?:nicht|kein(?:e|en|em|er|es)?|nie|never|not)\b", nearby_text)


def analysiere_tool_calls(message: dict[str, Any] | None, allowed_names: set[str]) -> ToolCallAnalyse:
    """Liest alle Werkzeugaufrufe einer Assistentennachricht."""
    analyse = ToolCallAnalyse()
    if not isinstance(message, dict):
        return analyse
    native = message.get("tool_calls")
    if isinstance(native, (list, tuple)) and native:
        analyse.nativ = True
        for call in native:
            _nativen_aufruf_lesen(call, allowed_names, analyse)
        return analyse

    content = message.get("content", "")
    if not isinstance(content, str) or not content.strip():
        return analyse
    stripped = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        stripped = fenced.group(1)

    werte = _nur_json_werte(stripped)
    if werte is not None:
        kandidaten = [element for wert in werte for element in (wert if isinstance(wert, list) else [wert])]
        aufrufe = [_as_tool_call(kandidat) for kandidat in kandidaten]
        if kandidaten and all(aufruf is not None for aufruf in aufrufe):
            for aufruf in aufrufe:
                if aufruf["name"] in allowed_names:
                    analyse.calls.append(aufruf)
                    analyse.ids.append(None)
                else:
                    analyse.unbekannt.append(aufruf["name"])
            if analyse.unbekannt:                 # alles oder nichts: keine halben Aufrufserien ausführen
                analyse.calls.clear()
                analyse.ids.clear()
            return analyse
        if any(_sieht_aus_wie_aufruf(kandidat) for kandidat in kandidaten):
            analyse.fehlerhaft.append("Ein Werkzeugaufruf im JSON-Text hat keinen Namen oder keine lesbaren Argumente.")
        return analyse

    aufruf = extract_first_tool_call(content, allowed_names)
    if aufruf is not None:
        analyse.calls.append(aufruf)
        analyse.ids.append(None)
    elif _text_versucht_aufruf(content, allowed_names):
        analyse.fehlerhaft.append(
            "Ein Werkzeugaufruf im Antworttext wurde nicht ausgeführt: Er war kein gültiges JSON, verschachtelt oder "
            "nicht das erste JSON-Objekt. Sende Aufrufe nativ oder als alleinstehendes JSON-Objekt."
        )
    return analyse


def _nativen_aufruf_lesen(call: Any, allowed_names: set[str], analyse: ToolCallAnalyse) -> None:
    if not isinstance(call, dict):
        analyse.fehlerhaft.append("Ein Werkzeugaufruf ist kein Objekt.")
        return
    funktion = call.get("function") if isinstance(call.get("function"), dict) else call
    name = funktion.get("name")
    argumente: Any = {}
    for schluessel in _ARGUMENT_SCHLUESSEL:
        if schluessel in funktion:
            argumente = funktion[schluessel]
            break
    if not isinstance(name, str) or not name.strip():
        analyse.fehlerhaft.append("Ein Werkzeugaufruf hat keinen Werkzeugnamen.")
        return
    name = name.strip().removeprefix("tool_")
    if argumente is None:
        argumente = {}
    if isinstance(argumente, str):
        try:
            argumente = json.loads(argumente) if argumente.strip() else {}
        except json.JSONDecodeError:
            analyse.fehlerhaft.append(f"{name}: Die Argumente sind kein gültiges JSON.")
            return
    if not isinstance(argumente, dict):
        analyse.fehlerhaft.append(f"{name}: Die Argumente müssen ein JSON-Objekt sein.")
        return
    if name not in allowed_names:
        analyse.unbekannt.append(name)
        return
    analyse.calls.append({"name": name, "arguments": argumente})
    analyse.ids.append(call.get("id") if isinstance(call.get("id"), str) else None)


def verbundene_werkzeugnamen(name: str, allowed_names: set[str]) -> list[str] | None:
    """„create_todocreate_calendar_event“ → ["create_todo", "create_calendar_event"]: ein Name, der ganz aus mindestens
    zwei erlaubten Namen besteht (E26 Paket 3, live qwen2.5:7b bei mehrstufigen Aufträgen). Sonst None."""
    def zerlegen(rest: str) -> list[str] | None:
        if not rest:
            return []
        for kandidat in sorted(allowed_names, key=len, reverse=True):
            if rest.startswith(kandidat):
                weiter = zerlegen(rest[len(kandidat):].lstrip("_,;+& "))
                if weiter is not None:
                    return [kandidat, *weiter]
        return None

    teile = zerlegen(str(name or ""))
    return teile if teile and len(teile) >= 2 else None


def rueckmeldung_formatfehler(analyse: ToolCallAnalyse, allowed_names: set[str]) -> str:
    """Konkrete Rückmeldung an das Modell bei unlesbaren oder unbekannten Aufrufen."""
    teile = []
    if analyse.unbekannt:
        teile.append("Unbekannte Werkzeuge: " + ", ".join(sorted(set(analyse.unbekannt))) + ".")
        for name in sorted(set(analyse.unbekannt)):
            verbunden = verbundene_werkzeugnamen(name, allowed_names)
            if verbunden:
                teile.append(f"„{name}“ ist kein Werkzeug: Du hast mehrere Werkzeugnamen zu einem verbunden "
                             f"({' + '.join(verbunden)}). Rufe jedes Werkzeug EINZELN auf – je ein Aufruf mit eigenem "
                             f"Namen und eigenen Argumenten, zuerst {verbunden[0]}.")
    teile.extend(analyse.fehlerhaft)
    verfuegbar = ", ".join(sorted(allowed_names)) or "keine"
    return (
        "Dein Werkzeugaufruf wurde NICHT ausgeführt. " + " ".join(teile)
        + f" Verfügbare Werkzeuge: {verfuegbar}. Rufe ein verfügbares Werkzeug mit einem JSON-Objekt als Argumenten auf "
        "oder beantworte die Aufgabe direkt, wenn sie kein Werkzeug braucht."
    )


def _as_tool_call(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    function = value.get("function")
    if isinstance(function, dict):
        name = function.get("name")
        arguments = next((function[key] for key in _ARGUMENT_SCHLUESSEL if key in function), {})
    else:
        name = value.get("tool", value.get("name", value.get("tool_name")))
        arguments = next((value[key] for key in _ARGUMENT_SCHLUESSEL if key in value), {})
    if arguments is None:
        arguments = {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        return None
    return {"name": name.removeprefix("tool_"), "arguments": arguments}


def _sieht_aus_wie_aufruf(value: Any) -> bool:
    return isinstance(value, dict) and any(key in value for key in ("name", "tool", "tool_name", "function")) \
        and any(key in value or (isinstance(value.get("function"), dict) and key in value["function"]) for key in _ARGUMENT_SCHLUESSEL)


def _text_versucht_aufruf(text: str, allowed_names: set[str]) -> bool:
    if not allowed_names:
        return False
    namen = "|".join(re.escape(name) for name in sorted(allowed_names, key=len, reverse=True))
    return re.search(rf'"(?:name|tool|tool_name)"\s*:\s*"(?:tool_)?(?:{namen})"', text) is not None


def _nur_json_werte(text: str) -> list[Any] | None:
    """Alle JSON-Werte, wenn der Text NUR aus JSON-Werten und Trennzeichen besteht; sonst None."""
    decoder = json.JSONDecoder()
    position, werte = 0, []
    while True:
        while position < len(text) and text[position] in " \t\r\n;,":
            position += 1
        if position >= len(text):
            return werte or None
        if text[position] not in "[{":
            return None
        try:
            wert, ende = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            return None
        werte.append(wert)
        position = ende


def _json_objects_in_text(text: str):
    decoder = json.JSONDecoder()
    position = 0
    while position < len(text):
        start = next((index for index in range(position, len(text)) if text[index] in "[{"), None)
        if start is None:
            return
        try:
            payload, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            position = start + 1
            continue
        yield payload
        position = end
