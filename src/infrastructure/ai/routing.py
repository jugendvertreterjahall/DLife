"""Nachvollziehbare Modellwahl über Anbietergrenzen hinweg.

Die Richtlinie entscheidet NUR, ob eine Anfrage lokal bleibt oder an ein vom
Nutzer festgelegtes Cloud-Modell geht. Welches lokale Modell antwortet, bestimmt
weiterhin der bestehende ``ModelRouter`` (Messwerte/Metadaten aus Ollama).

Grundsätze:
* Ohne ausdrückliche Einstellung verlässt nichts den Rechner (Standard: nur lokal).
* Vertrauliche Inhalte bleiben lokal, solange die Richtlinie das verlangt – auch
  wenn dann gar nicht geantwortet werden kann. Kein stilles Ausweichen in die Cloud.
* Jede Entscheidung liefert ihre Gründe im Klartext mit.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

MODUS_NUR_LOKAL = "nur_lokal"
MODUS_LOKAL_BEVORZUGT = "lokal_bevorzugt"
MODUS_CLOUD_BEVORZUGT = "cloud_bevorzugt"
MODI = (MODUS_NUR_LOKAL, MODUS_LOKAL_BEVORZUGT, MODUS_CLOUD_BEVORZUGT)

_KOMPLEXE_ROLLEN = {"coding", "debugging", "review", "security_review", "planning", "repository_analyst"}
_HOHER_AUFWAND = {"Aufwendig", "Maximal"}
_LANG_AB_ZEICHEN = 4000

# Hinweise auf vertrauliche Inhalte. Bewusst grob: lieber einmal zu oft lokal.
_SENSIBEL = re.compile(
    r"\b(passwort|password|kennwort|pin|tan|iban|bic|kontonummer|kreditkarte|sozialversicherung|"
    r"steuer-?id|steuernummer|ausweisnummer|reisepass|diagnose|befund|krankheit|medikament|therapie|"
    r"gehalt|kontostand|api[- ]?key|token|geheim|vertraulich|confidential)\w*",
    re.IGNORECASE,
)


def wirkt_vertraulich(text: str) -> bool:
    return bool(_SENSIBEL.search(text or ""))


@dataclass(slots=True)
class RoutingRichtlinie:
    modus: str = MODUS_NUR_LOKAL
    schnell_modell: str = ""          # Cloud-Referenz für einfache Aufgaben, z. B. "anthropic:claude-haiku-5-5"
    stark_modell: str = ""            # Cloud-Referenz für anspruchsvolle Aufgaben
    vertrauliches_nur_lokal: bool = True

    @classmethod
    def aus_dict(cls, daten: Any) -> "RoutingRichtlinie":
        if not isinstance(daten, dict):
            return cls()
        modus = daten.get("modus")
        return cls(
            modus=modus if modus in MODI else MODUS_NUR_LOKAL,
            schnell_modell=str(daten.get("schnell_modell") or ""),
            stark_modell=str(daten.get("stark_modell") or ""),
            vertrauliches_nur_lokal=bool(daten.get("vertrauliches_nur_lokal", True)),
        )

    def als_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RoutingEntscheidung:
    modell: str | None                 # None = lokal, konkretes Modell wählt der ModelRouter
    lokal: bool
    gruende: tuple[str, ...] = field(default_factory=tuple)

    @property
    def begruendung(self) -> str:
        return " ".join(self.gruende)


def ist_komplex(frage: str, rolle: str, aufwand: str) -> bool:
    return rolle in _KOMPLEXE_ROLLEN or aufwand in _HOHER_AUFWAND or len(frage or "") >= _LANG_AB_ZEICHEN


def entscheide(
    richtlinie: RoutingRichtlinie,
    *,
    frage: str,
    rolle: str = "general",
    aufwand: str = "Normal",
    gewuenschtes_modell: str | None = None,
    gewuenschtes_ist_cloud: bool = False,
    vertraulich: bool = False,
    cloud_modelle_verfuegbar: frozenset[str] = frozenset(),
    lokal_verfuegbar: bool = True,
) -> RoutingEntscheidung:
    vertraulich = vertraulich or wirkt_vertraulich(frage)
    sperre = vertraulich and richtlinie.vertrauliches_nur_lokal

    if gewuenschtes_modell:
        if gewuenschtes_ist_cloud and sperre:
            raise RoutingAbgelehnt(
                "Die Anfrage wirkt vertraulich und die Richtlinie „Vertrauliches nur lokal“ ist aktiv. "
                f"Sie wird deshalb nicht an {gewuenschtes_modell} gesendet. Wähle ein lokales Modell "
                "oder ändere die Richtlinie in den KI-Einstellungen."
            )
        return RoutingEntscheidung(
            gewuenschtes_modell, lokal=not gewuenschtes_ist_cloud,
            gruende=("Modell wurde von dir ausdrücklich gewählt.",),
        )

    if sperre:
        return RoutingEntscheidung(None, True, ("Vertraulicher Inhalt erkannt: bleibt auf diesem Gerät.",))
    if richtlinie.modus == MODUS_NUR_LOKAL:
        return RoutingEntscheidung(None, True, ("Richtlinie „nur lokal“: nichts verlässt das Gerät.",))

    komplex = ist_komplex(frage, rolle, aufwand)
    wunsch = richtlinie.stark_modell if komplex else richtlinie.schnell_modell
    art = "anspruchsvolle" if komplex else "einfache"
    cloud_moeglich = bool(wunsch) and wunsch in cloud_modelle_verfuegbar

    if richtlinie.modus == MODUS_CLOUD_BEVORZUGT:
        if cloud_moeglich:
            return RoutingEntscheidung(wunsch, False, (f"Richtlinie „Cloud bevorzugt“: {art} Aufgabe → {wunsch}.",))
        grund = "kein Cloud-Modell dafür festgelegt" if not wunsch else f"{wunsch} ist nicht verfügbar"
        return RoutingEntscheidung(None, True, (f"Cloud bevorzugt, aber {grund}: lokales Modell.",))

    # lokal bevorzugt: Cloud nur für anspruchsvolle Aufgaben oder wenn lokal nichts läuft
    if komplex and cloud_moeglich:
        return RoutingEntscheidung(wunsch, False, (f"Anspruchsvolle Aufgabe: {wunsch} statt lokalem Modell.",))
    if not lokal_verfuegbar and cloud_moeglich:
        return RoutingEntscheidung(wunsch, False, (f"Kein lokales Modell erreichbar: Ausweichen auf {wunsch}.",))
    return RoutingEntscheidung(None, True, ("Richtlinie „lokal bevorzugt“: lokales Modell genügt.",))


class RoutingAbgelehnt(RuntimeError):
    """Die Richtlinie verbietet, diese Anfrage an das gewünschte Modell zu senden."""
