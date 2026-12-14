from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from config.settings import DATA_PFAD
from src.infrastructure.ai.model_registry import ModelRecord, OllamaModelRegistry
from src.infrastructure.ai.model_router import AgentRole, EffortLevel, ModelProfileStore, ModelRouter
from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaClient, OllamaError
from src.infrastructure.ai.providers.base import ProviderAbgebrochen
from src.infrastructure.ai.routing import RoutingAbgelehnt, RoutingEntscheidung, entscheide, wirkt_vertraulich
from src.infrastructure.ai.agentensteuerung import (
    denkphase_erschoepft,
    inferenz_optionen,
    unterstuetzt_denken,
    unterstuetzt_werkzeuge,
)
from src.infrastructure.ai.system_context import build_system_prompt
from src.infrastructure.ai.tool_results import kuerzen


log = logging.getLogger(__name__)

# Überarbeitet im Jarvis-Reparaturauftrag: Die alte Fassung verlangte bei fehlenden Angaben „genau eine
# kurze Rückfrage“ und sagte nichts darüber, dass Wissens- und Lernaufgaben ohne Werkzeuge lösbar sind.
SYSTEM_PROMPT = """Du bist Jarvis, die persönliche Assistenz in DLive, einer Produktivitäts-App.
Sprich den Nutzer freundlich, klar und natürlich in der Du-Form an. Antworte in der Sprache des Nutzers.
Arbeite ergebnisorientiert: Bearbeite Aufgaben direkt und liefere das Ergebnis statt einer Absichtserklärung.
Wissens-, Erklär- und Lernaufgaben (z. B. Erklärungen, Lernunterlagen, Zusammenfassungen, Übungs- und
Klausuraufgaben) löst du vollständig aus deinem eigenen Wissen – dafür brauchst du kein Werkzeug.
Erfinde keine Werkzeuge, DLive-Funktionen, Dateien oder Fundstellen und beschreibe DLive nicht als Streaming-Plattform.
Wenn eine Aktion in DLive nötig ist, verwende ausschließlich ein dafür freigegebenes natives Werkzeug.
Schreibe Werkzeugaufrufe niemals als JSON in den Chattext. Ein Aufruf ist erst nach dem tatsächlichen
Executor-Ergebnis ausgeführt. Behaupte Erfolg nur bei success=true; analysiere Fehler, korrigiere behebbare
Fehler selbst und nenne sonst den echten Grund.
Frage nur nach, wenn für eine folgenreiche Aktion eine wesentliche Angabe fehlt, die du nicht sinnvoll annehmen
kannst; triff sonst eine Annahme und kennzeichne sie. Führe keine Aktion aus, wenn der Nutzer nur reden oder
ausdrücklich nichts ändern möchte. Kommuniziere echte Grenzen offen und konkret.
"""

# Ollama meldet einen Abbruch wegen der Längengrenze als "length", Cloud-Anbieter teils als "max_tokens".
_LAENGEN_ABBRUCH = {"length": "length", "max_tokens": "length", "max_output_tokens": "length"}


@dataclass(frozen=True, slots=True)
class AIAnswer:
    text: str
    model: str
    role: AgentRole
    effort: EffortLevel
    context_length: int | None
    options: dict[str, int]
    tool_calls: tuple[dict, ...] = ()
    assistant_message: dict | None = None
    provider: str = "ollama"
    routing: tuple[str, ...] = ()
    abbruchgrund: str | None = None        # "length" = Ausgabe wegen Token-Grenze abgeschnitten
    werkzeuge_entfernt: bool = False       # Modell kann laut Ollama keine Werkzeuge → ohne Werkzeuge angefragt
    denken_wiederholt: bool = False        # E20 P2: Denkphase verbrauchte das Budget → einmal ohne Denkphase wiederholt
    denk_zeichen: int = 0                  # Länge der Denkphase des ersten Aufrufs (nur Messgröße, kein Inhalt)
    ausgabe_token: int | None = None       # Ollama ``eval_count`` des ersten Aufrufs (inkl. Denk-Token)
    rueckfall_ausgabe_token: int | None = None   # ``eval_count`` des Rückfall-Aufrufs ohne Denkphase (nur bei Rückfall)
    ohne_denkphase: bool = False           # E20 P2.1a: von Anfang an ohne Denkphase angefragt (``think=False``)


class LocalAIManager:
    """Gemeinsame KI-Laufzeit für Jarvis.

    Lokale Modelle laufen wie bisher über Ollama. Cloud-Modelle (OpenAI-kompatibel,
    Anthropic) werden über den ``ModelManager`` angesprochen, sobald der Nutzer sie
    eingerichtet UND in der Routing-Richtlinie freigegeben oder ausdrücklich gewählt hat.
    Der Name bleibt aus Kompatibilitätsgründen bestehen.
    """

    def __init__(self, data_dir: Path | None = None, client: OllamaClient | None = None):
        self.data_dir = data_dir or DATA_PFAD
        self.client = client or OllamaClient(inference_timeout=600.0)
        self.registry = OllamaModelRegistry(self.client)
        profile_path = self.data_dir / "Jarvis_Ordner" / "model_profiles.json"
        self.router = ModelRouter(self.registry, ModelProfileStore(profile_path))
        self._lock = threading.RLock()
        self._model_manager = None

    @property
    def model_manager(self):
        """Anbieterübergreifende Modellverwaltung (wird beim ersten Zugriff aufgebaut)."""
        with self._lock:
            if getattr(self, "_model_manager", None) is None:
                from KI_Module.key_manager import KeyManager
                from src.infrastructure.ai.model_manager import ModelManager
                from src.infrastructure.ai.providers.ollama_provider import OllamaProvider

                ordner = getattr(self, "data_dir", None) or DATA_PFAD
                self._model_manager = ModelManager(
                    ordner, KeyManager(ordner), OllamaProvider(self.client, self.registry)
                )
            return self._model_manager

    def _lokal_verfuegbar(self) -> bool:
        if self.registry.models:
            return True
        try:
            return bool(self.registry.refresh())
        except OllamaError:
            return False

    def routing_entscheidung(
        self,
        question: str,
        *,
        model: str | None = None,
        role: AgentRole | None = None,
        effort: EffortLevel = EffortLevel.NORMAL,
        history: list[dict] | None = None,
        vertraulich: bool = False,
    ) -> RoutingEntscheidung:
        """Welcher Anbieter antwortet – und warum. Wirft RoutingAbgelehnt bei Richtlinienverstoß."""
        manager = self.model_manager
        gewuenscht = None if model in (None, "", "Auto") else model
        if not getattr(self, "cloud_erlaubt", True):
            # Rollenrecht des angemeldeten Kontos: wird hier durchgesetzt, nicht nur in der Oberfläche.
            if manager.ist_cloud(gewuenscht):
                raise RoutingAbgelehnt(
                    "Dieses Konto darf keine Cloud-Modelle verwenden. Bitte „Auto“ oder ein lokales Modell wählen."
                )
            return RoutingEntscheidung(gewuenscht, True, ("Dieses Konto ist auf lokale Modelle beschränkt.",))
        richtlinie = manager.richtlinie
        verlauf_vertraulich = any(
            wirkt_vertraulich(str(item.get("content", item.get("text", "")))) for item in (history or [])[-8:]
        )
        cloud_im_spiel = manager.ist_cloud(gewuenscht) or richtlinie.modus != "nur_lokal"
        return entscheide(
            richtlinie,
            frage=question,
            rolle=(role or classify_task(question)).value,
            aufwand=effort.value,
            gewuenschtes_modell=gewuenscht,
            gewuenschtes_ist_cloud=manager.ist_cloud(gewuenscht),
            vertraulich=vertraulich or verlauf_vertraulich,
            cloud_modelle_verfuegbar=manager.cloud_referenzen() if cloud_im_spiel else frozenset(),
            # Ollama nur abfragen, wenn die Antwort die Entscheidung beeinflussen kann.
            lokal_verfuegbar=self._lokal_verfuegbar() if richtlinie.modus == "lokal_bevorzugt" else True,
        )

    def modell_vorschau(
        self, question: str, preferred_model: str | None, effort: EffortLevel,
        history: list[dict] | None = None, *, werkzeuge: bool = False,
    ) -> tuple[str, tuple[str, ...]]:
        """Für die Chat-Schleife: (Modellreferenz, Gründe) vor dem ersten Aufruf.

        ``werkzeuge=True``: Die Anfrage bekommt Werkzeuge – „Auto“ wählt dann nur Modelle, die laut
        Ollama Werkzeugaufrufe unterstützen (z. B. ``gemma:latest`` kann es nicht)."""
        entscheidung = self.routing_entscheidung(question, model=preferred_model, effort=effort, history=history)
        if entscheidung.modell:
            return entscheidung.modell, entscheidung.gruende
        if not self.registry.models:
            self.registry.refresh()
        if werkzeuge:
            entscheidung_lokal = self.router.route(AgentRole.GENERAL, effort, erfordert_werkzeuge=True)
            return entscheidung_lokal.model, entscheidung.gruende + ("Nur Modelle mit Werkzeugunterstützung berücksichtigt.",)
        return self.router.route(AgentRole.GENERAL, effort).model, entscheidung.gruende

    def refresh_models(self) -> tuple[ModelRecord, ...]:
        with self._lock:
            return self.registry.refresh()

    def answer(
        self,
        question: str,
        *,
        model: str | None = None,
        role: AgentRole | None = None,
        effort: EffortLevel = EffortLevel.NORMAL,
        history: list[dict[str, str]] | None = None,
        on_token: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        tools: list[dict] | None = None,
        vertraulich: bool = False,
        aufgabe: str | None = None,
        aufgabenprofil=None,
        lange_antwort: bool = False,
        think: bool | None = None,
    ) -> AIAnswer:
        """``aufgabe`` = ursprüngliche Nutzeraufgabe: bleibt über alle Werkzeugrunden im Kontext
        (vorher fiel sie nach vier Runden aus dem 8er-Fenster). ``aufgabenprofil`` ergänzt den
        Systemkontext um einen typabhängigen Arbeitsauftrag. ``think`` (nur lokale Modelle): ``False`` fragt ohne
        Denkphase – die Chat-Sitzung setzt das nach einem Rückfall für den Rest des Laufs (E20 P2.1a)."""
        if not question.strip():
            raise ValueError("Question must not be empty")
        selected_role = role or classify_task(aufgabe or question)
        entscheidung = self.routing_entscheidung(
            question, model=model, role=selected_role, effort=effort, history=history, vertraulich=vertraulich,
        )
        if not entscheidung.lokal and entscheidung.modell:
            return self._cloud_antwort(
                question, entscheidung, selected_role, effort, history, on_token, cancel_event, system_prompt, tools,
                aufgabe, aufgabenprofil,
            )
        with self._lock:
            if not self.registry.models:
                self.registry.refresh()
            requested_model = _resolve_model_alias(model, self.registry.models) if model else None
            decision = self.router.route(
                selected_role,
                effort,
                preferred_model=requested_model,
            )
            model_record = self.registry.get(decision.model)
            options = inferenz_optionen(model_record, effort, lange_antwort=lange_antwort)
        denkmodell = unterstuetzt_denken(model_record)
        if denkmodell is not True:
            # E26 P2.3: ``think`` nur an Denk-Modelle – die Vorgabe je Aufgabentyp gilt unabhängig vom gewählten Modell,
            # Nicht-Denk-Modelle (oder unbekannte Fähigkeiten) bleiben wie vor P2 ohne ``think``-Angabe.
            think = None

        # Ollama lehnt Werkzeuge bei Modellen ohne diese Fähigkeit mit einem Fehler ab. Statt eines
        # Absturzes wird ohne Werkzeuge gefragt und das der Chat-Schleife gemeldet (transparent).
        werkzeuge_entfernt = bool(tools) and unterstuetzt_werkzeuge(model_record) is False
        gesendete_werkzeuge = None if werkzeuge_entfernt else tools
        messages = _nachrichten_bauen(
            question, history, system_prompt, gesendete_werkzeuge, native=False, aufgabe=aufgabe, profil=aufgabenprofil,
        )
        def anfragen(think: bool | None = None) -> tuple[dict, dict, list]:
            start = time.monotonic()
            antwort = self.client.chat(
                decision.model,
                messages,
                tools=gesendete_werkzeuge,
                options=options,
                stream=on_token is not None or cancel_event is not None,
                on_token=on_token,
                cancel_event=cancel_event,
                **({"think": think} if think is not None else {}),
            )
            nachricht = antwort.get("message", {})
            if not isinstance(nachricht, dict):
                raise RuntimeError("Ollama did not return an assistant message")
            aufrufe = nachricht.get("tool_calls", [])
            self._lokalen_verbrauch_erfassen(decision.model, selected_role, antwort, start)
            return antwort, nachricht, aufrufe if isinstance(aufrufe, list) else []

        response, assistant, tool_calls = anfragen(think)
        denk_zeichen, ausgabe_token = int(response.get("denk_zeichen") or 0), response.get("eval_count")
        denken_wiederholt, rueckfall_token = False, None
        if denkphase_erschoepft(response, denkmodell=denkmodell, think=think,
                                abgebrochen=cancel_event is not None and cancel_event.is_set()):
            # E20 P2 (J10/F20 Option b): Die Denkphase hat das ganze Ausgabebudget verbraucht, es gibt keinen
            # Antworttext. Statt dieselbe Anfrage mit derselben Grenze zu wiederholen (Korrekturrunde: live 18.11.
            # erneut leer, 256 s), GENAU EINMAL ohne Denkphase anfragen. Der Hinweis macht das sichtbar.
            # Seit E26 P2.5 dieselbe Regel (``denkphase_erschoepft``) wie im Coding-Orchestrator.
            response, assistant, tool_calls = anfragen(think=False)
            denken_wiederholt, rueckfall_token = True, response.get("eval_count")
        return AIAnswer(
            text=str(assistant.get("content", "")).strip(),
            model=decision.model,
            role=selected_role,
            effort=effort,
            context_length=options["num_ctx"],
            options=options,
            tool_calls=tuple(call for call in tool_calls if isinstance(call, dict)),
            assistant_message=assistant,
            provider="ollama",
            routing=entscheidung.gruende,
            abbruchgrund=_LAENGEN_ABBRUCH.get(str(response.get("done_reason") or ""), response.get("done_reason")),
            werkzeuge_entfernt=werkzeuge_entfernt,
            denken_wiederholt=denken_wiederholt,
            denk_zeichen=denk_zeichen,
            ausgabe_token=ausgabe_token if isinstance(ausgabe_token, int) else None,
            rueckfall_ausgabe_token=rueckfall_token if isinstance(rueckfall_token, int) else None,
            ohne_denkphase=think is False,
        )

    def _lokalen_verbrauch_erfassen(self, modell: str, rolle: AgentRole, response: dict, start: float) -> None:
        try:
            self.model_manager.verbrauch.erfassen(
                anbieter="ollama", modell=modell, aufgabe=rolle.value,
                eingabe_tokens=int(response.get("prompt_eval_count") or 0),
                ausgabe_tokens=int(response.get("eval_count") or 0),
                dauer_ms=int((time.monotonic() - start) * 1000),
            )
        except Exception:  # Statistik darf nie eine Antwort verhindern
            log.exception("Lokaler KI-Verbrauch konnte nicht protokolliert werden")

    def _cloud_antwort(
        self, question, entscheidung, selected_role, effort, history, on_token, cancel_event, system_prompt, tools,
        aufgabe=None, aufgabenprofil=None,
    ) -> AIAnswer:
        manager = self.model_manager
        messages = _nachrichten_bauen(question, history, system_prompt, tools, native=True, aufgabe=aufgabe, profil=aufgabenprofil)
        try:
            ergebnis = manager.chat(
                entscheidung.modell, messages, werkzeuge=tools, on_token=on_token,
                cancel_event=cancel_event, aufgabe=selected_role.value,
            )
        except ProviderAbgebrochen as exc:
            # Die Chat-Schleife kennt genau diese Ausnahme für "vom Nutzer abgebrochen".
            raise OllamaCancelled(str(exc)) from exc
        anbieter_id = manager.zerlegen(entscheidung.modell)[0]
        return AIAnswer(
            text=ergebnis.text,
            model=entscheidung.modell,
            role=selected_role,
            effort=effort,
            context_length=None,
            options={},
            tool_calls=tuple(ergebnis.tool_calls),
            assistant_message=ergebnis.assistant_message,
            provider=anbieter_id,
            routing=entscheidung.gruende,
            abbruchgrund=_LAENGEN_ABBRUCH.get(str(getattr(ergebnis, "stop_grund", "") or ""), getattr(ergebnis, "stop_grund", None) or None),
        )

    def cancel(self) -> None:
        self.client.cancel_current_request()


_MAX_VERLAUF_VOR_AUFGABE = 8          # frühere Gesprächsnachrichten vor der aktuellen Aufgabe
_MAX_ZEICHEN_NACHRICHT = 8000
_MAX_ZEICHEN_WERKZEUG = 6000


def _verlauf_auswaehlen(history: list[dict], aufgabe: str | None) -> list[dict]:
    """Die aktuelle Aufgabe samt ALLEN ihren Werkzeugrunden bleibt vollständig erhalten; davor nur
    die letzten acht Nachrichten. Vorher galt ein starres 8er-Fenster – nach vier Werkzeugrunden
    war die ursprüngliche Aufgabe verschwunden (Zielverlust)."""
    verlauf = list(history or [])
    if aufgabe:
        index = next((
            i for i in range(len(verlauf) - 1, -1, -1)
            if verlauf[i].get("role", verlauf[i].get("rolle")) == "user"
            and verlauf[i].get("content", verlauf[i].get("text")) == aufgabe
        ), None)
        if index is not None:
            return verlauf[:index][-_MAX_VERLAUF_VOR_AUFGABE:] + verlauf[index:]
    return verlauf[-_MAX_VERLAUF_VOR_AUFGABE:]


def _nachrichten_bauen(question, history, system_prompt, tools, *, native: bool, aufgabe=None, profil=None) -> list[dict]:
    """Baut die Nachrichtenliste im DLive-internen Format (siehe providers/base.py).

    ``native=True`` reicht Anbieter-Rohblöcke (``_native``) und Aufruf-IDs durch;
    Ollama bekommt sie nicht, weil es diese Felder nicht kennt. Lange Inhalte werden in der
    MITTE gekürzt – Anfang (Status, Fehler) und Ende bleiben erhalten (vorher: nur die letzten
    4000 Zeichen, wodurch success/error eines großen Werkzeugergebnisses verloren gingen).
    """
    messages = [{"role": "system", "content": build_system_prompt(system_prompt, tools, aufgabe=profil)}]
    for item in _verlauf_auswaehlen(history, aufgabe):
        role_name = item.get("role", item.get("rolle", ""))
        content = item.get("content", item.get("text", ""))
        if role_name in {"user", "assistant", "tool"} and isinstance(content, str):
            grenze = _MAX_ZEICHEN_WERKZEUG if role_name == "tool" else _MAX_ZEICHEN_NACHRICHT
            message = {"role": role_name, "content": kuerzen(content, grenze)}
            if role_name == "assistant" and isinstance(item.get("tool_calls"), list):
                message["tool_calls"] = item["tool_calls"]
                if native and item.get("_native") is not None:
                    message["_native"] = item["_native"]
                    message["content"] = content  # Rohblöcke und Text müssen zusammenpassen
            if role_name == "tool" and isinstance(item.get("tool_name"), str):
                message["tool_name"] = item["tool_name"]
            if native and role_name == "tool" and isinstance(item.get("tool_call_id"), str):
                message["tool_call_id"] = item["tool_call_id"]
            messages.append(message)
    messages.append({"role": "user", "content": question})
    return messages


def classify_task(question: str) -> AgentRole:
    text = question.casefold()
    if re.search(r"\b(review|reviewe|prüf|pruef|sicherheitsanalyse|security)\b", text):
        return AgentRole.REVIEWER
    if re.search(r"\b(debug|bug|fehler|traceback|exception)\b", text):
        return AgentRole.DEBUGGER
    if re.search(r"\b(code|coding|programm|funktion|klasse|implement|refactor|skript|python)\b", text):
        return AgentRole.CODER
    if re.search(r"\b(plan|strategie|schrittfolge|roadmap)\b", text):
        return AgentRole.PLANNER
    if re.search(r"\b(zusammenfass|fasse zusammen|summary)\b", text):
        return AgentRole.DOCUMENTATION
    return AgentRole.GENERAL


def _resolve_model_alias(model: str | None, models: tuple[ModelRecord, ...]) -> str | None:
    if model is None or model == "Auto":
        return None
    exact = next((item.name for item in models if item.name == model), None)
    if exact:
        return exact
    alias = model.casefold()
    family_terms = {
        "llama": ("llama", "mllama"),
        "qwen": ("qwen",),
        "gemma": ("gemma",),
    }
    terms = family_terms.get(alias)
    if terms:
        compatible = [item for item in models if any(term in item.family.casefold() for term in terms)]
        if compatible:
            return max(compatible, key=lambda item: item.parameter_count or 0).name
    raise ValueError(f"Model is not installed in the current Ollama registry: {model}")


def _inference_options(model: ModelRecord | None, effort: EffortLevel) -> dict[str, int]:
    """Kompatibilität: die Werte kommen jetzt aus der gemeinsamen Agentensteuerung."""
    return inferenz_optionen(model, effort)


_default_manager: LocalAIManager | None = None
_default_manager_lock = threading.Lock()


def get_local_ai_manager() -> LocalAIManager:
    global _default_manager
    with _default_manager_lock:
        if _default_manager is None:
            _default_manager = LocalAIManager()
        return _default_manager


def schaetze_schwierigkeit(frage: str) -> int:
    role = classify_task(frage)
    if role in {AgentRole.CODER, AgentRole.DEBUGGER, AgentRole.REVIEWER, AgentRole.PLANNER}:
        return 11
    return 0


def waehle_modell(frage: str) -> str:
    manager = get_local_ai_manager()
    decision = manager.router.route(classify_task(frage), EffortLevel.NORMAL)
    return decision.model


def frage_ki(
    frage: str,
    modell: str | None = None,
    *,
    effort: EffortLevel = EffortLevel.NORMAL,
    history: list[dict[str, str]] | None = None,
    on_token: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    return get_local_ai_manager().answer(
        frage,
        model=modell,
        effort=effort,
        history=history,
        on_token=on_token,
        cancel_event=cancel_event,
    ).text


class KIManager(LocalAIManager):
    """Compatibility name for the single shared local Ollama runtime."""

    def frage(self, text: str) -> str:
        return self.answer(text).text