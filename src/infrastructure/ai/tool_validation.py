"""Prüfung und sichere Umwandlung von Werkzeugargumenten – direkt aus dem JSON-Schema.

Es gibt genau EINE Quelle: das Schema, das auch das Modell sieht. Daraus folgen
Pflichtfelder, Typen, Wertebereiche und erlaubte Parameter. So können Schema und
Prüfung nicht auseinanderlaufen.

Sichere Umwandlungen (nur wenn der Sinn eindeutig ist):

* ganze Zahl:   ``"50"`` → 50, ``50.0`` → 50
* Kommazahl:    ``"2.5"`` → 2.5
* Wahrheitswert: ``"true"/"false"/"ja"/"nein"/1/0``
* Liste:        JSON-Text ``"[...]"`` → Liste; einzelner Wert → einelementige Liste
* Objekt:       JSON-Text ``"{...}"`` → Objekt
* ``null`` bei optionalen Parametern gilt als „nicht angegeben“.

Alles andere ist ein Fehler. Die Meldung nennt den Parameter, das Erwartete,
das tatsächlich Übergebene und einen gültigen Beispielaufruf – damit ein Modell
den Aufruf korrigieren kann, statt blind Werte zu variieren.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

_TYPNAMEN = {
    "string": "Text", "integer": "ganze Zahl", "number": "Zahl", "boolean": "Wahrheitswert (true/false)",
    "array": "Liste", "object": "Objekt",
}
_WAHR = {"true", "ja", "yes", "1", "wahr"}


def _typname(typ: Any) -> str:
    """Lesbarer Name auch für Typlisten wie ["string", "array"]."""
    if isinstance(typ, list):
        return " oder ".join(_TYPNAMEN.get(einzel, str(einzel)) for einzel in typ)
    return _TYPNAMEN.get(typ, str(typ)) if typ is not None else "einen Wert"
_FALSCH = {"false", "nein", "no", "0", "falsch"}


@dataclass(frozen=True, slots=True)
class ArgumentProblem:
    parameter: str
    art: str            # fehlt | falscher_typ | unbekannt | ungueltiger_wert
    erwartet: str
    erhalten: str
    korrektur: str


@dataclass(slots=True)
class PruefErgebnis:
    argumente: dict[str, Any]
    hinweise: list[str] = field(default_factory=list)     # Umwandlungen und ignorierte Parameter


class ToolArgumentError(ValueError):
    """Ungültige Argumente – mit allem, was zur Korrektur nötig ist."""

    def __init__(self, werkzeug: str, probleme: list[ArgumentProblem], beispiel: str):
        self.werkzeug = werkzeug
        self.probleme = probleme
        self.beispiel = beispiel
        super().__init__(self._text())

    def _text(self) -> str:
        teile = [
            f"Parameter '{p.parameter}': {_ART_TEXT[p.art]} – erwartet {p.erwartet}, erhalten {p.erhalten}. Korrektur: {p.korrektur}"
            for p in self.probleme
        ]
        return f"Ungültige Argumente für {self.werkzeug}: " + " | ".join(teile) + f" | Gültiger Aufruf z. B.: {self.beispiel}"

    def details(self) -> dict[str, Any]:
        return {"probleme": [asdict(problem) for problem in self.probleme], "beispielaufruf": self.beispiel}


_ART_TEXT = {"fehlt": "fehlt", "falscher_typ": "falscher Typ", "unbekannt": "unbekannter Parameter",
             "ungueltiger_wert": "ungültiger Wert"}


def _beschreibe(wert: Any) -> str:
    if wert is None:
        return "null"
    typ = {str: "Text", bool: "Wahrheitswert", int: "ganze Zahl", float: "Zahl", list: "Liste", dict: "Objekt"}.get(type(wert), type(wert).__name__)
    darstellung = json.dumps(wert, ensure_ascii=False) if isinstance(wert, (str, int, float, bool, list, dict)) else repr(wert)
    if len(darstellung) > 60:
        darstellung = darstellung[:57] + "…"
    return f"{typ} {darstellung}"


def _platzhalter(definition: dict[str, Any]) -> Any:
    if "enum" in definition and definition["enum"]:
        return definition["enum"][0]
    if "default" in definition:
        return definition["default"]
    typ = definition.get("type")
    if isinstance(typ, list):
        typ = typ[0] if typ else None
    if typ == "integer":
        return definition.get("minimum", 1)
    if typ == "number":
        return definition.get("minimum", 1.0)
    if typ == "boolean":
        return True
    if typ == "array":
        return []
    if typ == "object":
        return {}
    return "<Text>"


def beispielaufruf(werkzeug: str, schema: dict[str, Any], mit: set[str] | None = None) -> str:
    """Gültiger Beispielaufruf aus Pflichtfeldern (und optional weiteren genannten Parametern)."""
    eigenschaften = schema.get("properties", {}) or {}
    namen = list(schema.get("required", []) or [])
    for name in sorted(mit or ()):
        if name in eigenschaften and name not in namen:
            namen.append(name)
    beispiel = {name: _platzhalter(eigenschaften.get(name, {})) for name in namen}
    return f"{werkzeug}({json.dumps(beispiel, ensure_ascii=False)})"


def _als_typ(name: str, wert: Any, definition: dict[str, Any], hinweise: list[str]) -> tuple[Any, ArgumentProblem | None]:
    """Wandelt ``wert`` sicher in den Schema-Typ um. Rückgabe: (Wert, Problem oder None)."""
    typ = definition.get("type")
    erwartet = _typname(typ)

    def problem(korrektur: str, art: str = "falscher_typ") -> tuple[Any, ArgumentProblem]:
        return wert, ArgumentProblem(name, art, erwartet, _beschreibe(wert), korrektur)

    if typ is None:
        return wert, None
    if isinstance(typ, list):
        # Mehrere erlaubte Typen (z. B. ["string", "array"]): zuerst exakte Treffer, dann Umwandlungen.
        exakt = {"string": str, "array": list, "object": dict, "boolean": bool}
        for einzeltyp in typ:
            python_typ = exakt.get(einzeltyp)
            if python_typ is not None and isinstance(wert, python_typ):
                return _als_typ(name, wert, {**definition, "type": einzeltyp}, hinweise)
        for einzeltyp in typ:
            versuch_hinweise: list[str] = []
            umgewandelt, fehler = _als_typ(name, wert, {**definition, "type": einzeltyp}, versuch_hinweise)
            if fehler is None:
                hinweise.extend(versuch_hinweise)
                return umgewandelt, None
        return wert, ArgumentProblem(name, "falscher_typ", erwartet, _beschreibe(wert), f"{erwartet} angeben.")
    if typ == "string":
        if isinstance(wert, str):
            return wert, None
        # Keine Umwandlung Zahl → Text: Bei Pfaden oder Namen wäre "4" sinnlos – lieber klar melden.
        return problem('Text in Anführungszeichen angeben, z. B. "Beispiel".')
    if typ == "integer":
        if isinstance(wert, bool):
            return problem("eine ganze Zahl ohne Anführungszeichen angeben, z. B. 50.")
        if isinstance(wert, int):
            return wert, None
        if isinstance(wert, float) and wert.is_integer():
            hinweise.append(f"{name}: {wert} in ganze Zahl {int(wert)} umgewandelt")
            return int(wert), None
        if isinstance(wert, str) and re.fullmatch(r"\s*[+-]?\d+(\.0+)?\s*", wert):
            zahl = int(float(wert))
            hinweise.append(f"{name}: Text {json.dumps(wert)} in ganze Zahl {zahl} umgewandelt")
            return zahl, None
        return problem("eine ganze Zahl ohne Anführungszeichen angeben, z. B. 50.")
    if typ == "number":
        if isinstance(wert, (int, float)) and not isinstance(wert, bool):
            return wert, None
        if isinstance(wert, str) and re.fullmatch(r"\s*[+-]?\d+([.,]\d+)?\s*", wert):
            zahl = float(wert.replace(",", "."))
            hinweise.append(f"{name}: Text {json.dumps(wert)} in Zahl {zahl} umgewandelt")
            return zahl, None
        return problem("eine Zahl ohne Anführungszeichen angeben, z. B. 2.5.")
    if typ == "boolean":
        if isinstance(wert, bool):
            return wert, None
        if isinstance(wert, (str, int)) and str(wert).strip().lower() in _WAHR | _FALSCH:
            ergebnis = str(wert).strip().lower() in _WAHR
            hinweise.append(f"{name}: {json.dumps(wert, ensure_ascii=False)} als {str(ergebnis).lower()} gelesen")
            return ergebnis, None
        return problem("true oder false angeben.")
    if typ == "array":
        if isinstance(wert, str):
            text = wert.strip()
            if text.startswith("["):
                try:
                    gelesen = json.loads(text)
                except json.JSONDecodeError:
                    return problem('eine Liste angeben, z. B. ["a", "b"].')
                if isinstance(gelesen, list):
                    hinweise.append(f"{name}: Listentext in Liste umgewandelt")
                    wert = gelesen
            elif text:
                hinweise.append(f"{name}: einzelner Wert als einelementige Liste übernommen")
                wert = [wert]
            else:
                hinweise.append(f"{name}: leerer Text als leere Liste übernommen")
                wert = []
        if not isinstance(wert, list):
            return problem('eine Liste angeben, z. B. ["a", "b"].')
        elemente = definition.get("items") or {}
        if elemente.get("type"):
            neu = []
            for index, element in enumerate(wert):
                umgewandelt, fehler = _als_typ(f"{name}[{index}]", element, elemente, hinweise)
                if fehler:
                    return wert, fehler
                neu.append(umgewandelt)
            wert = neu
        return wert, None
    if typ == "object":
        if isinstance(wert, str) and wert.strip().startswith("{"):
            try:
                gelesen = json.loads(wert)
            except json.JSONDecodeError:
                gelesen = None
            if isinstance(gelesen, dict):
                hinweise.append(f"{name}: Objekttext in Objekt umgewandelt")
                return gelesen, None
        if isinstance(wert, dict):
            return wert, None
        return problem('ein Objekt angeben, z. B. {"text": "…"}.')
    return wert, None


def _grenzen(name: str, wert: Any, definition: dict[str, Any]) -> ArgumentProblem | None:
    if "enum" in definition and wert not in definition["enum"]:
        erlaubt = ", ".join(json.dumps(option, ensure_ascii=False) for option in definition["enum"])
        return ArgumentProblem(name, "ungueltiger_wert", f"einen der Werte {erlaubt}", _beschreibe(wert), f"einen der erlaubten Werte verwenden: {erlaubt}.")
    if isinstance(wert, (int, float)) and not isinstance(wert, bool):
        kleinster, groesster = definition.get("minimum"), definition.get("maximum")
        if (kleinster is not None and wert < kleinster) or (groesster is not None and wert > groesster):
            bereich = f"{kleinster if kleinster is not None else '…'} bis {groesster if groesster is not None else '…'}"
            return ArgumentProblem(name, "ungueltiger_wert", f"einen Wert von {bereich}", _beschreibe(wert), f"einen Wert von {bereich} angeben.")
    if isinstance(wert, list):
        mindestens, hoechstens = definition.get("minItems"), definition.get("maxItems")
        if (mindestens is not None and len(wert) < mindestens) or (hoechstens is not None and len(wert) > hoechstens):
            bereich = f"{mindestens if mindestens is not None else 0} bis {hoechstens if hoechstens is not None else '…'}"
            return ArgumentProblem(name, "ungueltiger_wert", f"eine Liste mit {bereich} Einträgen", f"Liste mit {len(wert)} Einträgen",
                                   f"{bereich} Einträge angeben.")
    if isinstance(wert, str) and definition.get("minLength") and len(wert.strip()) < definition["minLength"]:
        return ArgumentProblem(name, "ungueltiger_wert", "einen nicht leeren Text", _beschreibe(wert), "einen nicht leeren Text angeben.")
    return None


def argumente_pruefen(
    werkzeug: str,
    schema: dict[str, Any] | None,
    argumente: Any,
    *,
    unbekannte_ignorieren: bool = False,
) -> PruefErgebnis:
    """Prüft ``argumente`` gegen ``schema`` und gibt die (sicher umgewandelten) Argumente zurück.

    ``unbekannte_ignorieren=True`` ist für lesende Werkzeuge gedacht: Ein überzähliger
    Parameter kann dort nichts bewirken und wird mit Hinweis verworfen. Bei
    verändernden Werkzeugen ist er ein Fehler – er deutet auf ein Missverständnis hin.
    Wirft ``ToolArgumentError`` mit allen Problemen auf einmal.
    """
    schema = schema or {}
    eigenschaften: dict[str, Any] = schema.get("properties", {}) or {}
    pflicht = list(schema.get("required", []) or [])
    if argumente is None:
        argumente = {}
    if isinstance(argumente, str):
        try:
            argumente = json.loads(argumente) if argumente.strip() else {}
        except json.JSONDecodeError:
            raise ToolArgumentError(werkzeug, [ArgumentProblem("(alle)", "falscher_typ", "ein JSON-Objekt", _beschreibe(argumente),
                                                               "Argumente als JSON-Objekt übergeben.")],
                                    beispielaufruf(werkzeug, schema)) from None
    if not isinstance(argumente, dict):
        raise ToolArgumentError(werkzeug, [ArgumentProblem("(alle)", "falscher_typ", "ein JSON-Objekt", _beschreibe(argumente),
                                                           "Argumente als JSON-Objekt übergeben.")], beispielaufruf(werkzeug, schema))

    hinweise: list[str] = []
    probleme: list[ArgumentProblem] = []
    ergebnis: dict[str, Any] = {}
    # E26 Paket 1b (live 08.12., Qwen3.5): Parametername mit Leerzeichen („ von“) – dreimal derselbe Fehler, Aufgabe
    # gescheitert. Ein Name, der sich nur durch Leerraum von einem bekannten unterscheidet, ist eindeutig.
    bereinigt: dict[str, Any] = {}
    for name, wert in argumente.items():
        sauber = name.strip() if isinstance(name, str) else name
        if sauber != name and sauber in eigenschaften and sauber not in argumente:
            hinweise.append(f"Parametername '{name}' als '{sauber}' gelesen (Leerzeichen entfernt)")
            name = sauber
        bereinigt[name] = wert
    argumente = bereinigt
    for name, wert in argumente.items():
        if name not in eigenschaften:
            if wert in (None, "", [], {}):
                hinweise.append(f"leerer unbekannter Parameter '{name}' ignoriert")
                continue
            if unbekannte_ignorieren or schema.get("additionalProperties", True) is not False:
                hinweise.append(f"unbekannter Parameter '{name}' ignoriert ({werkzeug} kennt ihn nicht)")
                continue
            vorschlag = difflib.get_close_matches(name, list(eigenschaften), n=1, cutoff=0.5)
            erlaubt = ", ".join(eigenschaften) or "keine Parameter"
            korrektur = f"Parameter weglassen oder '{vorschlag[0]}' verwenden." if vorschlag else "Parameter weglassen."
            probleme.append(ArgumentProblem(name, "unbekannt", f"nur diese Parameter: {erlaubt}", _beschreibe(wert), korrektur))
            continue
        if wert is None:
            if name not in pflicht:
                hinweise.append(f"{name}: null als „nicht angegeben“ behandelt")
            continue                            # Pflichtfeld mit null fällt unten als „fehlt“ auf
        definition = eigenschaften[name] or {}
        if name not in pflicht and wert in ("[]", "{}"):
            hinweise.append(f"{name}: leerer Platzhalter {wert} als „nicht angegeben“ behandelt")
            continue
        umgewandelt, problem = _als_typ(name, wert, definition, hinweise)
        if problem is None and name not in pflicht and isinstance(umgewandelt, (list, dict)) and not umgewandelt:
            # Leere Liste/leeres Objekt bei optionalem Feld = nicht angegeben (Modelle senden oft alle Felder leer mit).
            hinweise.append(f"{name}: leer als „nicht angegeben“ behandelt")
            continue
        if problem is None:
            if isinstance(umgewandelt, str) and definition.get("enum"):
                passend = next((option for option in definition["enum"]
                                if isinstance(option, str) and option.casefold() == umgewandelt.casefold()), None)
                if passend is not None and passend != umgewandelt:
                    hinweise.append(f"{name}: {json.dumps(umgewandelt, ensure_ascii=False)} als {json.dumps(passend, ensure_ascii=False)} gelesen")
                    umgewandelt = passend
            problem = _grenzen(name, umgewandelt, definition)
        if problem is not None:
            probleme.append(problem)
        else:
            ergebnis[name] = umgewandelt

    for name in pflicht:
        if name not in ergebnis and not any(p.parameter == name for p in probleme):
            definition = eigenschaften.get(name, {}) or {}
            erwartet = _typname(definition.get("type"))
            beschreibung = str(definition.get("description", "")).strip()
            erhalten = "null" if name in argumente else "nichts"
            probleme.append(ArgumentProblem(
                name, "fehlt", erwartet + (f" ({beschreibung})" if beschreibung else ""), erhalten,
                f"'{name}' immer mitsenden, z. B. {json.dumps({name: _platzhalter(definition)}, ensure_ascii=False)}.",
            ))
    if probleme:
        raise ToolArgumentError(werkzeug, probleme, beispielaufruf(werkzeug, schema, {p.parameter for p in probleme}))
    return PruefErgebnis(ergebnis, hinweise)


def signatur_abweichungen(schema: dict[str, Any], handler: Any) -> list[str]:
    """Vergleicht ein Schema mit der Python-Signatur seines Handlers (für Tests und Diagnose).

    Meldet Schema-Parameter, die der Handler nicht kennt, und Pflichtparameter des
    Handlers (ohne Standardwert), die im Schema nicht als Pflicht stehen.
    """
    import inspect

    try:
        signatur = inspect.signature(handler)
    except (TypeError, ValueError):
        return ["Signatur nicht lesbar"]
    parameter = {name: p for name, p in signatur.parameters.items()
                 if name != "self" and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)}
    nimmt_alles = any(p.kind is p.VAR_KEYWORD for p in signatur.parameters.values())
    eigenschaften = set((schema or {}).get("properties", {}) or {})
    pflicht = set((schema or {}).get("required", []) or [])
    abweichungen = []
    if not nimmt_alles:
        abweichungen += [f"Schema-Parameter '{name}' fehlt im Handler" for name in sorted(eigenschaften - set(parameter))]
    handler_pflicht = {name for name, p in parameter.items() if p.default is p.empty}
    abweichungen += [f"Handler verlangt '{name}', Schema markiert ihn nicht als Pflicht" for name in sorted(handler_pflicht - pflicht)]
    # Ein Schema darf strenger sein als der Handler (Pflichtfeld trotz Standardwert) – das ist keine Abweichung.
    return abweichungen
