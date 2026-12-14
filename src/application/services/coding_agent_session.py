from __future__ import annotations

import queue
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from config.settings import DATA_PFAD
from KI_Module.ki_manager import LocalAIManager, get_local_ai_manager
from src.infrastructure.ai.coding_orchestrator import AgentEvent, CodingOrchestrator, CodingRunResult
from src.infrastructure.ai.model_benchmark import ModelBenchmarkRunner, ModelBenchmarkResult
from src.infrastructure.ai.model_registry import ModelRecord, OllamaModelRegistry
from src.infrastructure.ai.model_router import AgentRole, EffortLevel, ModelProfileStore, ModelRouter
from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaClient
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace
from src.infrastructure.ai.agentensteuerung import (
    ABLEHNUNG_BEI_AKTION,
    ABSCHLUSS_OHNE_WERKZEUGE,
    BLOCKIERENDE_FEHLER,
    DENKHINWEIS,
    FORTSETZEN_NACH_WERKZEUGEN,
    KEINE_WERKZEUGE,
    KORREKTUR_AKTION_AUSSTEHEND,
    KORREKTUR_KEINE_RUECKBESTAETIGUNG,
    KORREKTUR_NACH_WIEDERHOLUNG_CHAT,
    KORREKTUR_NOTIZ_NICHT_GELESEN,
    KORREKTUR_RUECKFRAGE_OHNE_WERKZEUG,
    KORREKTUR_SCHRITTE_OFFEN,
    SCHREIBWERKZEUGE,
    STATUS_BLOCKIERT,
    STATUS_ERFOLG,
    STATUS_FEHLGESCHLAGEN,
    UEBERSICHTSWERKZEUGE,
    UNBELEGTE_BEHAUPTUNG,
    Antwortteil,
    behauptet_persistente_aktion,
    bezieht_sich_auf_verlauf,
    denkphase_vorgabe,
    direkt_beantworten,
    grenzen_fuer,
    unterstuetzt_werkzeuge,
    werkzeugergebnis_text,
)
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabenprofil, Aufgabentyp, Notizabsicht, klassifiziere
from src.infrastructure.ai.quellenbindung import Quellenbuch, kein_notizwerkzeug
from src.infrastructure.ai.tool_call_parsing import (
    analysiere_tool_calls,
    contains_tool_call_payload,
    contains_unverified_action_claim,
    rueckmeldung_formatfehler,
)

# Kompatibilität: früher feste Werte, jetzt aus der gemeinsamen Steuerung (je Aufwandsstufe).
MAX_CHAT_TOOL_CALLS = grenzen_fuer(EffortLevel.NORMAL).chat_werkzeugaufrufe
MAX_IDENTICAL_TOOL_REPLAYS = grenzen_fuer(EffortLevel.NORMAL).max_identische_wiederholungen
_LANGE_ANTWORT = {Aufgabentyp.ERKLAERUNG_LERNEN, Aufgabentyp.RECHERCHE, Aufgabentyp.CODING}
_WERKZEUG_ERWARTET = {
    Aufgabentyp.APP_AKTION, Aufgabentyp.MEHRSTUFIG, Aufgabentyp.DATEISUCHE, Aufgabentyp.DATEI_ANALYSE,
    Aufgabentyp.APP_ABFRAGE,
}
# Schreibwerkzeuge, nach deren bestätigtem Erfolg der Chat sofort mit einer festen Bestätigung endet (kein weiterer
# Modellaufruf, kein Modelltext über das Ergebnis).
_SOFORT_BESTAETIGT = {
    "create_todo", "create_calendar_event", "complete_todo", "update_todo", "append_to_note",
    "update_appointment", "delete_todo", "delete_appointment", "delete_note",          # E26 Paket 2
    "complete_appointment",                                                             # Phase 0, 10.12.2026
}


class _ChatVerstoss(Exception):
    """Das Modell versuchte trotz fehlender Freigabe ein Werkzeug – auch nach einer Korrektur."""

    def __init__(self, fehler: dict[str, Any], antwort: str):
        super().__init__(fehler.get("message", ""))
        self.fehler = fehler
        self.antwort = antwort


@dataclass(frozen=True, slots=True)
class SessionMessage:
    kind: str
    payload: Any


@dataclass(slots=True)
class ApprovalRequest:
    request_id: str
    action: str
    detail: str
    response_event: threading.Event
    approved: bool = False


class CodingAgentSession:
    """Runs Jarvis coding work off the Tk thread and relays all UI work via a queue."""

    def __init__(self, data_dir: Path | None = None, runtime: LocalAIManager | None = None):
        self.data_dir = data_dir or DATA_PFAD
        self.runtime = runtime or get_local_ai_manager()
        self.client = self.runtime.client
        self.registry = self.runtime.registry
        self.router = self.runtime.router
        self.orchestrator = CodingOrchestrator(self.client, self.router)
        self.messages: queue.Queue[SessionMessage] = queue.Queue()
        self.cancel_event: threading.Event | None = None
        self._maintenance_cancel_event: threading.Event | None = None
        self.worker: threading.Thread | None = None
        self._maintenance_thread: threading.Thread | None = None
        self.workspace: RepositoryWorkspace | None = None
        self._pending_approvals: dict[str, ApprovalRequest] = {}
        self._approval_lock = threading.Lock()
        self.pending_direct_action: dict[str, Any] | None = None

    @property
    def running(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    @property
    def busy(self) -> bool:
        return self.running or (self._maintenance_thread is not None and self._maintenance_thread.is_alive())

    @property
    def models(self) -> tuple[ModelRecord, ...]:
        return self.registry.models

    def select_workspace(self, root: Path) -> RepositoryWorkspace:
        if self.busy:
            raise RuntimeError("The project cannot be changed during an active coding task")
        self.workspace = RepositoryWorkspace(root)
        return self.workspace

    def undo_last_edit(self) -> str:
        if self.running:
            raise RuntimeError("Undo is unavailable while a coding task is active")
        if self.workspace is None:
            raise RuntimeError("Select a coding project first")
        return self.workspace.undo_last_edit()

    def refresh_models(self) -> None:
        self._start_maintenance(self._refresh_models, "DLiveModelDiscovery")

    def benchmark_model(self, model_name: str) -> None:
        if not model_name.strip():
            raise ValueError("Choose an installed model before starting a benchmark")
        cancel_event = threading.Event()
        self._maintenance_cancel_event = cancel_event
        try:
            self._start_maintenance(
                lambda: self._benchmark_model(model_name, cancel_event),
                "DLiveModelBenchmark",
            )
        except Exception:
            self._maintenance_cancel_event = None
            raise

    def start(
        self,
        task: str,
        workspace_root: Path,
        effort: EffortLevel,
        preferred_model: str | None = None,
        conversation_history: list[dict[str, str]] | None = None,
    ) -> None:
        if self.busy:
            raise RuntimeError("A coding task is already running")
        if not task.strip():
            raise ValueError("Task must not be empty")
        root = workspace_root.expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Selected coding project is not a directory")

        self.cancel_event = threading.Event()
        self.worker = threading.Thread(
            target=self._run,
            args=(task, root, effort, preferred_model, conversation_history or [], self.cancel_event),
            name="DLiveCodingAgent",
            daemon=True,
        )
        self.worker.start()

    def start_chat(
        self,
        question: str,
        effort: EffortLevel,
        *,
        preferred_model: str | None = None,
        history: list[dict[str, str]] | None = None,
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        if self.busy:
            raise RuntimeError("Another Jarvis operation is already running")
        if not question.strip():
            raise ValueError("Question must not be empty")
        self.cancel_event = threading.Event()
        self.worker = threading.Thread(
            target=self._run_chat,
            args=(question, effort, preferred_model, history or [], tool_executor, self.cancel_event),
            name="DLiveJarvisChat",
            daemon=True,
        )
        self.worker.start()

    def cancel(self) -> None:
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.client.cancel_current_request()
        if self._maintenance_cancel_event is not None:
            self._maintenance_cancel_event.set()
            self.client.cancel_current_request()
        with self._approval_lock:
            for request in self._pending_approvals.values():
                request.response_event.set()

    def resolve_approval(self, request_id: str, approved: bool) -> None:
        with self._approval_lock:
            request = self._pending_approvals.pop(request_id, None)
        if request is not None:
            request.approved = approved
            request.response_event.set()

    def _refresh_models(self) -> None:
        try:
            models = self.registry.refresh()
            self.messages.put(SessionMessage("models", models))
        except Exception as exc:
            self.messages.put(SessionMessage("error", f"Ollama-Modellerkennung fehlgeschlagen: {exc}"))
        finally:
            self._maintenance_thread = None

    def _benchmark_model(self, model_name: str, cancel_event: threading.Event | None) -> None:
        try:
            self.messages.put(SessionMessage("benchmark_started", model_name))
            runner = ModelBenchmarkRunner(self.client, self.registry, self.router.profiles)
            result = runner.run(model_name, cancel_event=cancel_event)
            self.messages.put(SessionMessage("benchmark", result))
        except Exception as exc:
            self.messages.put(SessionMessage("error", f"Benchmark fehlgeschlagen: {exc}"))
        finally:
            self._maintenance_thread = None
            self._maintenance_cancel_event = None

    def _start_maintenance(self, target, name: str) -> None:
        if self.running:
            raise RuntimeError("Model maintenance cannot run during an active coding task")
        if self._maintenance_thread is not None and self._maintenance_thread.is_alive():
            raise RuntimeError("Another model discovery or benchmark is already running")
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._maintenance_thread = thread
        thread.start()

    def _run(
        self,
        task: str,
        root: Path,
        effort: EffortLevel,
        preferred_model: str | None,
        conversation_history: list[dict[str, str]],
        cancel_event: threading.Event,
    ) -> None:
        try:
            if not self.registry.models:
                self.registry.refresh()
                self.messages.put(SessionMessage("models", self.registry.models))
            self.workspace = RepositoryWorkspace(root)
            result = self.orchestrator.run(
                task,
                self.workspace,
                effort=effort,
                approval=self._request_approval,
                progress=self._report_progress,
                on_token=lambda token: self.messages.put(SessionMessage("token", token)),
                cancel_event=cancel_event,
                preferred_model=preferred_model,
                conversation_history=conversation_history,
            )
            self.messages.put(SessionMessage("completed", result))
        except Exception as exc:
            self.messages.put(SessionMessage("failed", f"{type(exc).__name__}: {exc}"))
        finally:
            with self._approval_lock:
                for request_id in list(self._pending_approvals):
                    request = self._pending_approvals.pop(request_id)
                    request.response_event.set()

    def _run_chat(
        self,
        question: str,
        effort: EffortLevel,
        preferred_model: str | None,
        history: list[dict[str, str]],
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
        cancel_event: threading.Event,
    ) -> None:
        try:
            direct_intent = getattr(tool_executor, "direct_intent", None) if tool_executor is not None else None
            if isinstance(direct_intent, dict) and direct_intent.get("kind") == "clarification":
                self.pending_direct_action = direct_intent.get("pending")
                self.messages.put(SessionMessage("chat_started", {
                    "model": preferred_model or "Auto",
                    "effort": effort.value,
                }))
                self.messages.put(SessionMessage("chat_completed", {
                    "answer": direct_intent["prompt"],
                    "model": preferred_model or "Auto",
                    "status": "completed",
                    "tool_calls": 0,
                    "errors": [],
                }))
                return
            if isinstance(direct_intent, dict) and direct_intent.get("kind") in {"cancel", "expired"}:
                self.pending_direct_action = None
                self.messages.put(SessionMessage("chat_started", {
                    "model": preferred_model or "Auto",
                    "effort": effort.value,
                }))
                self.messages.put(SessionMessage("chat_completed", {
                    "answer": direct_intent.get("prompt", "Die offene Anfrage wurde verworfen. Es wurde nichts ausgeführt."),
                    "model": preferred_model or "Auto",
                    "status": "completed",
                    "tool_calls": 0,
                    "errors": [],
                }))
                return
            if isinstance(direct_intent, dict) and direct_intent.get("kind") == "clear_pending":
                self.pending_direct_action = None
                history = []
                direct_intent = None
            legacy_clarification = getattr(tool_executor, "clarification", None) if tool_executor is not None else None
            if direct_intent is None and isinstance(legacy_clarification, str) and legacy_clarification.strip():
                self.messages.put(SessionMessage("chat_started", {
                    "model": preferred_model or "Auto",
                    "effort": effort.value,
                }))
                self.messages.put(SessionMessage("chat_completed", {
                    "answer": legacy_clarification,
                    "model": preferred_model or "Auto",
                    "status": "completed",
                    "tool_calls": 0,
                    "errors": [],
                }))
                return
            if isinstance(direct_intent, dict) and direct_intent.get("kind") == "execute":
                self.pending_direct_action = None
                tool_name = direct_intent["tool_name"]
                arguments = direct_intent["arguments"]
                tool_schemas = getattr(tool_executor, "tool_schemas", None) if tool_executor is not None else None
                allowed_names = {
                    item.get("function", {}).get("name")
                    for item in tool_schemas or []
                    if isinstance(item, dict) and isinstance(item.get("function"), dict)
                }
                model_name = preferred_model or "DLive-Executor"
                self.messages.put(SessionMessage("chat_started", {"model": model_name, "effort": effort.value}))
                if tool_executor is None or tool_name not in allowed_names:
                    error = {"type": "TOOL_NOT_ALLOWED", "message": "Die erkannte Aktion ist für diese Anfrage nicht freigegeben.", "recoverable": False}
                    self.messages.put(SessionMessage("chat_completed", {
                        "answer": "Aktion nicht ausgeführt: Das passende Werkzeug war nicht freigegeben.",
                        "model": model_name,
                        "status": "blocked",
                        "tool_calls": 0,
                        "errors": [error],
                    }))
                    return
                self.messages.put(SessionMessage("chat_tool_started", {
                    "tool": tool_name,
                    "iteration": 1,
                    "arguments": _chat_argument_summary(arguments),
                }))
                try:
                    result = tool_executor(tool_name, arguments)
                except Exception as exc:
                    result = {
                        "success": False,
                        "status": "failed",
                        "tool": tool_name,
                        "arguments": arguments,
                        "result": None,
                        "error": {"type": type(exc).__name__, "message": str(exc), "recoverable": False},
                    }
                success = result.get("success") is True and result.get("status") == "success"
                self.messages.put(SessionMessage("chat_tool_result", {**result, "iteration": 1}))
                if success and tool_name == "create_todo":
                    answer_text = _todo_erstellt_text(result.get("result")) + _todo_details(arguments)
                elif success and tool_name == "create_note":     # E26 Paket 4: „Notiere: …“
                    answer_text = f"Notiz „{arguments.get('titel')}“ angelegt ({len(str(arguments.get('inhalt') or ''))} Zeichen)."
                elif success and tool_name == "create_calendar_event":
                    event = result.get("result") or {}
                    answer_text = (
                        f"Termin erstellt: {event.get('titel')} am {event.get('wochentag', '')}, {event.get('datum')}"
                        + (f" um {event['startzeit']}" if event.get("startzeit") else "")
                        + f" (Kategorie: {event.get('kategorie')})"
                    )
                elif success and tool_name.removeprefix("tool_") in _SOFORT_BESTAETIGT:
                    # Phase 0 (10.12.2026): Folgeaufträge („Verschiebe es auf Montag“, „Hake es ab“) laufen direkt –
                    # vorher landete jeder Erfolg außer Anlegen hier im Fehlerzweig („Nicht ausgeführt: …“).
                    answer_text = _bestaetigung(tool_name, result)
                else:
                    error = result.get("error") or {"type": "UNKNOWN_ERROR", "message": "Executor ohne Fehlerdetails fehlgeschlagen."}
                    answer_text = _direkt_fehlertext(error)
                self.messages.put(SessionMessage("chat_completed", {
                    "answer": answer_text,
                    "model": model_name,
                    "status": "completed" if success else "blocked",
                    "tool_calls": 1,
                    "errors": [] if success else [error],
                }))
                return
            vorschau = getattr(self.runtime, "modell_vorschau", None)
            tool_schemas = getattr(tool_executor, "tool_schemas", None) if tool_executor is not None else None
            allowed_tool_names = {
                item.get("function", {}).get("name")
                for item in tool_schemas or []
                if isinstance(item, dict) and isinstance(item.get("function"), dict)
            }
            allowed_tool_names.discard(None)
            # Aufgabenklassifikation vor dem ersten Modellaufruf (nachvollziehbar, im Thinking-Panel sichtbar).
            profil = klassifiziere(question)
            routing_gruende: tuple[str, ...] = ()
            if callable(vorschau):
                # Anbieterneutral: kann ein lokales oder ein Cloud-Modell liefern und
                # fragt Ollama nur ab, wenn tatsächlich lokal geantwortet wird.
                selected_model, routing_gruende = vorschau(
                    question, preferred_model, effort, history, werkzeuge=bool(allowed_tool_names),
                )
            else:
                if not self.registry.models:
                    self.registry.refresh()
                    self.messages.put(SessionMessage("models", self.registry.models))
                selected_model = preferred_model or self.router.route(AgentRole.GENERAL, effort).model
            self.messages.put(SessionMessage("chat_started", {
                "model": selected_model, "effort": effort.value, "routing": list(routing_gruende),
                "aufgabe": profil.als_dict(),
            }))
            grenzen = grenzen_fuer(effort)
            if allowed_tool_names and self._modell_ohne_werkzeuge(selected_model):
                self._chat_ende(
                    STATUS_BLOCKIERT,
                    f"Das gewählte Modell „{selected_model}“ unterstützt laut Ollama keine Werkzeugaufrufe, diese "
                    f"Anfrage ({profil.bezeichnung}) braucht aber eines. Bitte „Auto“ oder ein Modell mit "
                    "Werkzeugunterstützung wählen. Es wurde nichts ausgeführt.",
                    selected_model, 0, [{"type": "MODEL_CAPABILITY", "message": "Modell ohne Werkzeugunterstützung"}],
                    profil, beleg=Quellenbuch().beleg(profil.notizabsicht) if profil.notizabsicht is not None else None,
                )
                return
            if not allowed_tool_names:
                self._chat_direkt(question, effort, selected_model, history, tool_schemas, profil, grenzen, cancel_event)
            else:
                self._chat_mit_werkzeugen(
                    question, effort, selected_model, history, tool_executor, tool_schemas, allowed_tool_names,
                    profil, grenzen, cancel_event,
                )
        except OllamaCancelled:
            self.messages.put(SessionMessage("chat_completed", {
                "answer": "Chat wurde abgebrochen.", "model": preferred_model or "Auto", "status": "cancelled",
                "tool_calls": 0, "errors": [],
            }))
        except Exception as exc:
            self.messages.put(SessionMessage("chat_failed", f"{type(exc).__name__}: {exc}"))
        finally:
            with self._approval_lock:
                for request_id in list(self._pending_approvals):
                    request = self._pending_approvals.pop(request_id)
                    request.response_event.set()

    # ------------------------------------------------------------------ Chat: Bausteine
    def _modell_ohne_werkzeuge(self, model: str) -> bool:
        getter = getattr(getattr(self, "registry", None), "get", None)
        try:
            record = getter(model) if callable(getter) else None
        except Exception:
            record = None
        return unterstuetzt_werkzeuge(record) is False

    def _chat_ende(
        self, status: str, answer: str, model: str, tool_calls: int, errors: list[dict[str, Any]],
        profil: Aufgabenprofil | None = None, hinweise: list[str] | None = None, selbstkontrolle: dict | None = None,
        beleg: dict | None = None, denkphase: dict | None = None,
    ) -> None:
        nutzlast: dict[str, Any] = {
            "answer": answer, "model": model, "status": status, "tool_calls": tool_calls, "errors": errors,
        }
        if denkphase:
            nutzlast["denkphase"] = denkphase      # E20 P2.1b: Messgrößen der Denkphase je Modellanfrage (kein Inhalt)
        if profil is not None:
            nutzlast["aufgabe"] = profil.als_dict()
        if hinweise:
            nutzlast["hinweise"] = list(hinweise)
        if selbstkontrolle:
            nutzlast["selbstkontrolle"] = selbstkontrolle
        if beleg:
            nutzlast["beleg"] = beleg              # F21: worauf die Antwort beruht (keine Faktenprüfung)
        self.messages.put(SessionMessage("chat_completed", nutzlast))

    def _chat_direkt(self, question, effort, selected_model, history, tool_schemas, profil, grenzen, cancel_event) -> None:
        """Ohne freigegebene Werkzeuge: direkt und vollständig antworten (Wissen, Erklärung, Lernen, Coding-Frage).

        Verlauf nur bei erkennbarer Anschlussfrage – sonst könnten alte Aktionswünsche aus dem
        Verlauf in eine Begrüßung „hineinwirken“. Versucht das Modell dennoch ein Werkzeug, bekommt
        es genau eine Korrektur; bleibt es dabei, wird nichts ausgeführt (Status „blocked“)."""
        kontext = list(history[-6:]) if history and bezieht_sich_auf_verlauf(question) else []
        letzte = {"modell": selected_model, "hinweis": ""}
        start = time.monotonic()
        denk = _Denkphase(denkphase_vorgabe(profil.typ, effort))      # E26 P2.3: Fakten/Erklären ohne Denkphase

        def anfragen(prompt: str, zusatz: list[dict[str, Any]]):
            if cancel_event.is_set():
                raise OllamaCancelled("Chat cancelled")
            verlauf = kontext + (([{"role": "user", "content": question}] + zusatz) if prompt != question else [])
            antwort = self.runtime.answer(
                prompt, model=selected_model, effort=effort, history=verlauf, cancel_event=cancel_event,
                tools=tool_schemas, aufgabe=question, aufgabenprofil=profil, lange_antwort=profil.typ in _LANGE_ANTWORT,
                **denk.optionen(),
            )
            if denk.erfasse(antwort):
                letzte["hinweis"] = DENKHINWEIS
            return antwort

        def senden(prompt: str, zusatz: list[dict[str, Any]]) -> Antwortteil:
            antwort = anfragen(prompt, zusatz)
            befund = _werkzeugverstoss(antwort)
            if befund is not None:
                antwort = anfragen(KEINE_WERKZEUGE, zusatz + [{"role": "assistant", "content": getattr(antwort, "text", "") or ""}])
                befund = _werkzeugverstoss(antwort)
                if befund is not None:
                    raise _ChatVerstoss(befund, getattr(antwort, "text", "") or "")
            letzte["modell"] = getattr(antwort, "model", selected_model)
            hinweis, letzte["hinweis"] = letzte["hinweis"], ""
            return Antwortteil(getattr(antwort, "text", "") or "", getattr(antwort, "abbruchgrund", None), letzte["modell"],
                               hinweis=hinweis)

        try:
            if profil.direkt_beantworten:
                ergebnis = direkt_beantworten(
                    senden, question, profil, grenzen,
                    zeit_abgelaufen=lambda: time.monotonic() - start > grenzen.chat_max_dauer_s,
                )
            else:
                if profil.notizabsicht is not None:
                    # F21: Notizfrage ohne freigegebenes Notizwerkzeug – kein Modellaufruf, denn jeder Modelltext
                    # über die Notizen wäre unbelegt (vorher: Modellantwort + Hinweis, live mit erfundenem Inhalt).
                    antwort, hinweis, beleg = kein_notizwerkzeug(profil.notizabsicht)
                    self._chat_ende(STATUS_BLOCKIERT, antwort, selected_model, 0,
                                    [{"type": "TOOL_NOT_AVAILABLE", "message": hinweis}], profil, [hinweis], beleg=beleg)
                    return
                # Die Aufgabe bräuchte ein Werkzeug, das hier nicht freigegeben ist: keine „Korrektur“, die das
                # Modell zum Erfinden von Fundstellen drängen würde – ehrlich als „blocked“ melden.
                teil = senden(question, [])
                hinweis = (
                    f"Für diese Aufgabe ({profil.bezeichnung}) ist hier kein passendes Werkzeug freigegeben; "
                    "die Antwort beruht nicht auf deinen Daten in DLive."
                )
                self._chat_ende(
                    STATUS_BLOCKIERT, f"{teil.text}\n\nHinweis: {hinweis}".strip(), letzte["modell"], 0,
                    [{"type": "TOOL_NOT_AVAILABLE", "message": hinweis}], profil,
                    [hinweis] + ([teil.hinweis] if teil.hinweis else []), denkphase=denk.nutzlast(),
                )
                return
        except _ChatVerstoss as verstoss:
            texte = {
                "TOOL_NOT_ALLOWED": "Für diese Nachricht wurde keine passende Aktion angefordert; es wurde nichts ausgeführt.",
                "INVALID_TOOL_CALL": "Ein Werkzeugaufruf war ungültig; die Aufgabe wurde nicht als abgeschlossen bestätigt.",
            }
            self._chat_ende(
                STATUS_BLOCKIERT,
                texte.get(verstoss.fehler["type"], "Nicht ausgeführt: Es gab keinen erfolgreichen, freigegebenen Werkzeugaufruf."),
                letzte["modell"], 0, [verstoss.fehler], profil, denkphase=denk.nutzlast(),
            )
            return
        antwort = ergebnis.text
        if ergebnis.status != STATUS_ERFOLG:
            antwort += "\n\n" + "\n".join(f"Hinweis: {fehler['message']}" for fehler in ergebnis.fehler)
        self._chat_ende(
            ergebnis.status, antwort.strip(), letzte["modell"], 0, ergebnis.fehler, profil, ergebnis.hinweise,
            ergebnis.selbstkontrolle, denkphase=denk.nutzlast(),
        )

    def _chat_mit_werkzeugen(
        self, question, effort, selected_model, history, tool_executor, tool_schemas, allowed_tool_names, profil,
        grenzen, cancel_event,
    ) -> None:
        """Werkzeugschleife. Die ursprüngliche Aufgabe und ALLE Werkzeugrunden bleiben im Kontext;
        Fehler werden konkret zurückgemeldet; ein späterer Erfolg desselben Werkzeugs löst frühere Fehler;
        identische Aufrufe: einmal beantwortet, danach Abschluss ohne Werkzeuge."""
        kontext = [] if allowed_tool_names == {"create_todo"} else list(history[-8:])
        start = time.monotonic()
        aufgabenverlauf: list[dict[str, Any]] = []
        cache: dict[str, dict[str, Any]] = {}
        wiederholungen: dict[str, int] = {}
        fehler_offen: dict[str, list[dict[str, Any]]] = {}
        blockierend: list[dict[str, Any]] = []
        validierung: dict[str, int] = {}
        validierung_gesamt = 0
        formatfehler = 0
        korrekturen = 0
        call_index = 0
        schreib_erfolge: list[str] = []
        such_erfolg = False                 # mindestens ein Such-/Listenwerkzeug (search_*, list_*) erfolgreich
        quellen = Quellenbuch()             # F21: tatsächlich ausgeführte Notizsuchen und Lesevorgänge
        # E26 Paket 1: Ergebnistexte erfolgreicher Übersichten (list_todos/list_appointments) – bei einer DLive-Abfrage
        # die Antwort selbst, damit kein Modelltext Einträge hinzuerfindet oder weglässt.
        uebersichten: dict[str, str] = {}
        uebersicht_verlangt = {name.removeprefix("tool_") for name in allowed_tool_names} & UEBERSICHTSWERKZEUGE
        wiederholungskorrektur_genutzt = False
        schreiben_moeglich = any(name.removeprefix("tool_") in SCHREIBWERKZEUGE for name in allowed_tool_names)
        frage = question
        modell = selected_model
        hinweise: list[str] = []
        # E20 P2.1a/b: nach einem Rückfall ohne Denkphase weiter; Messgrößen. E26 P2.3: Start-Vorgabe je Aufgabentyp.
        denk = _Denkphase(denkphase_vorgabe(profil.typ, effort))
        # E26 Paket 3: mehrstufiger DLive-Auftrag – erledigt erst, wenn JEDER Schritt sein Zielwerkzeug erfolgreich
        # ausgeführt hat (Erfolge in Reihenfolge: Werkzeug, Ergebnis, ggf. Lesetext). Genug Werkzeugaufrufe je Schritt.
        schritte = tuple(getattr(profil, "dlive_schritte", ()) or ())
        ziel_erfolge: list[tuple[str, dict[str, Any], str | None]] = []
        werkzeug_budget = max(grenzen.chat_werkzeugaufrufe, 3 * len(schritte))

        def ende(status, antwort, errors):
            if schritte and status != STATUS_ERFOLG and not antwort.startswith(("Nur ", "Alle ")):
                # E26 Paket 3: Bei jedem Abbruch eines mehrstufigen Auftrags (Format-, Wiederholungs-, Zeitstopp …) steht
                # vorn, was erledigt ist und was nicht – live verschwieg die Stoppmeldung bereits ausgeführte Schritte.
                antwort = _schritte_antwort(schritte, _schritt_stand(schritte, ziel_erfolge)) + "\n\n" + antwort
            beleg = quellen.beleg(profil.notizabsicht) if profil.notizabsicht is not None else None
            self._chat_ende(status, antwort, modell, call_index, errors, profil, hinweise, beleg=beleg,
                            denkphase=denk.nutzlast())

        def fehlertext(errors):
            return "; ".join(str(item.get("message", "Unbekannter Fehler")) for item in errors)

        while True:
            if cancel_event.is_set():
                raise OllamaCancelled("Chat cancelled")
            if time.monotonic() - start > grenzen.chat_max_dauer_s:
                ende(STATUS_FEHLGESCHLAGEN, "Zeitlimit für diese Aufgabe erreicht; die Aufgabe wurde nicht abgeschlossen.",
                     [{"type": "TIME_LIMIT", "message": "Zeitlimit erreicht"}])
                return
            verlauf = list(kontext) + (([{"role": "user", "content": question}] + aufgabenverlauf) if aufgabenverlauf else [])
            antwort = self.runtime.answer(
                frage, model=selected_model, effort=effort, history=verlauf, cancel_event=cancel_event,
                tools=tool_schemas, aufgabe=question, aufgabenprofil=profil, **denk.optionen(),
            )
            modell = getattr(antwort, "model", modell)
            if denk.erfasse(antwort):
                hinweise.append(DENKHINWEIS)
            if getattr(antwort, "werkzeuge_entfernt", False):
                ende(STATUS_BLOCKIERT, f"Das Modell „{modell}“ unterstützt laut Ollama keine Werkzeugaufrufe; es wurde nichts ausgeführt.",
                     [{"type": "MODEL_CAPABILITY", "message": "Modell ohne Werkzeugunterstützung"}])
                return
            text = getattr(antwort, "text", "") or ""
            roh = list(getattr(antwort, "tool_calls", ()) or ())
            analyse = analysiere_tool_calls({"content": text, "tool_calls": roh}, allowed_tool_names)

            if analyse.leer:
                ergebnis = self._chat_abschluss(
                    text, profil, call_index, fehler_offen, blockierend, schreib_erfolge, korrekturen, grenzen,
                    such_erfolg=such_erfolg, quellen=quellen, schreiben_moeglich=schreiben_moeglich,
                    uebersichten=uebersichten, ziel_erfolge=ziel_erfolge,
                )
                if ergebnis is None or isinstance(ergebnis, str):   # eine Korrekturrunde (Text = eigener Korrekturprompt)
                    korrekturen += 1
                    aufgabenverlauf += [{"role": "assistant", "content": text}]
                    if isinstance(ergebnis, str):
                        frage = ergebnis
                    else:
                        frage = UNBELEGTE_BEHAUPTUNG if contains_unverified_action_claim(text) else ABLEHNUNG_BEI_AKTION
                    continue
                ende(*ergebnis)
                return

            if not analyse.calls:
                # Nur unbekannte oder unlesbare Aufrufe: konkrete Rückmeldung statt stillem Verwerfen.
                formatfehler += 1
                fehlertyp = "TOOL_NOT_ALLOWED" if analyse.unbekannt and not analyse.fehlerhaft else "INVALID_TOOL_CALL"
                if formatfehler > grenzen.max_formatfehler:
                    ende(STATUS_BLOCKIERT if fehlertyp == "TOOL_NOT_ALLOWED" else STATUS_FEHLGESCHLAGEN,
                         "Werkzeugaufrufe des Modells waren wiederholt nicht freigegeben oder nicht lesbar; nichts davon wurde ausgeführt.",
                         [{"type": fehlertyp, "message": rueckmeldung_formatfehler(analyse, allowed_tool_names)}])
                    return
                aufgabenverlauf += [{"role": "assistant", "content": text},
                                    {"role": "user", "content": rueckmeldung_formatfehler(analyse, allowed_tool_names)}]
                frage = FORTSETZEN_NACH_WERKZEUGEN
                continue

            assistant_message = getattr(antwort, "assistant_message", None)
            if analyse.nativ and isinstance(assistant_message, dict) and isinstance(assistant_message.get("tool_calls"), list):
                aufgabenverlauf.append(assistant_message)
            else:
                aufgabenverlauf.append({
                    "role": "assistant", "content": "",
                    "tool_calls": [{"type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in analyse.calls],
                })
            stopp = None
            for aufruf, aufruf_id in zip(analyse.calls, analyse.ids):
                tool_name, arguments = aufruf["name"], aufruf["arguments"]
                if call_index >= werkzeug_budget:
                    stopp = "budget"
                    break
                call_index += 1
                fingerprint = hashlib.sha256(
                    f"{tool_name}\0{json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)}".encode("utf-8")
                ).hexdigest()
                ist_wiederholung = fingerprint in cache
                if ist_wiederholung:
                    wiederholungen[fingerprint] = wiederholungen.get(fingerprint, 0) + 1
                    if wiederholungen[fingerprint] > grenzen.max_identische_wiederholungen:
                        stopp = "wiederholung"
                        result = {
                            "success": False, "status": "failed", "tool": tool_name, "arguments": arguments, "result": None,
                            "error": {"type": "DUPLICATE_ACTION", "recoverable": False,
                                      "message": "Identischer Aufruf mehrfach wiederholt; nach Cache-Rückmeldung kontrolliert beendet."},
                        }
                    else:
                        result = {
                            **cache[fingerprint], "deduplicated": True,
                            "message": "Dieser identische Aufruf wurde bereits ausgeführt; das gespeicherte Ergebnis wird "
                                       "zurückgegeben, ohne ihn erneut auszuführen.",
                        }
                elif schritte and _schritt_bereits_erledigt(tool_name.removeprefix("tool_"), schritte, ziel_erfolge):
                    # E26 Paket 3 (live, llama3.2): Nach dem ersten Schritt legte das Modell dasselbe ToDo noch einmal an
                    # („Zahnarzt anrufen (2)“). Ein erledigter Schritt wird nicht erneut ausgeführt – Rückmeldung statt Aufruf.
                    offen = [s.text for s, e in zip(schritte, _schritt_stand(schritte, ziel_erfolge)) if e is None]
                    result = {
                        "success": False, "status": "failed", "tool": tool_name, "arguments": arguments, "result": None,
                        "error": {"type": "ALREADY_DONE", "recoverable": False,
                                  "message": "Dieser Schritt ist bereits erledigt und wird nicht noch einmal ausgeführt. "
                                             + ("Noch offen: " + "; ".join(offen) if offen else "Alle Schritte sind erledigt.")},
                    }
                else:
                    self.messages.put(SessionMessage("chat_tool_started", {
                        "tool": tool_name, "iteration": call_index, "arguments": _chat_argument_summary(arguments),
                    }))
                    try:
                        result = tool_executor(tool_name, arguments)
                    except Exception as exc:
                        result = {
                            "success": False, "status": "failed", "tool": tool_name, "arguments": arguments, "result": None,
                            "error": {"type": type(exc).__name__, "message": str(exc), "recoverable": False},
                        }
                    if not isinstance(result, dict):
                        result = {"success": False, "status": "failed", "tool": tool_name, "arguments": arguments, "result": None,
                                  "error": {"type": "EXECUTION_ERROR", "message": "Der Executor lieferte kein Ergebnis.", "recoverable": False}}
                    cache[fingerprint] = dict(result)
                    quellen.erfasse(tool_name, arguments, result)
                erfolg = result.get("success") is True and result.get("status") == "success"
                self.messages.put(SessionMessage("chat_tool_result", {
                    **result, "iteration": call_index, "duration_seconds": result.get("duration_seconds"),
                }))
                aufgabenverlauf.append({
                    "role": "tool", "tool_name": tool_name, "tool_call_id": aufruf_id, "content": werkzeugergebnis_text(result),
                })
                if stopp == "wiederholung":
                    break
                if not ist_wiederholung:
                    if erfolg:
                        # Ein späterer Erfolg desselben Werkzeugs löst dessen frühere Fehler (vorher blieb jeder
                        # einmal aufgetretene Fehler „ungelöst“ und machte die ganze Aufgabe zu „blocked“).
                        fehler_offen.pop(tool_name, None)
                        if tool_name.removeprefix("tool_") in SCHREIBWERKZEUGE:
                            schreib_erfolge.append(tool_name)
                        if tool_name.removeprefix("tool_").startswith(("search_", "list_")):
                            such_erfolg = True
                        uebersicht_text = _uebersicht_text(tool_name, result)
                        if uebersicht_text is not None:
                            uebersichten[tool_name.removeprefix("tool_")] = uebersicht_text
                    else:
                        fehler = result.get("error") or {"type": "UNKNOWN_ERROR", "message": "Executor failed without error detail"}
                        if fehler.get("type") == "ALREADY_DONE":
                            pass                        # E26 Paket 3: kein Fehler der Aufgabe – nur Rückmeldung ans Modell
                        elif fehler.get("type") in BLOCKIERENDE_FEHLER:
                            blockierend.append(fehler)
                        else:
                            fehler_offen.setdefault(tool_name, []).append(fehler)
                        if fehler.get("type") == "INVALID_ARGUMENT":
                            validierung[tool_name] = validierung.get(tool_name, 0) + 1
                            validierung_gesamt += 1
                            if validierung[tool_name] == grenzen.max_validierungsfehler_je_werkzeug:
                                aufgabenverlauf.append({"role": "user", "content": (
                                    f"{tool_name} ist {validierung[tool_name]}-mal an den Argumenten gescheitert. Verwende exakt den "
                                    "gültigen Beispielaufruf aus der Fehlermeldung oder fahre ohne dieses Werkzeug fort.")})
                if erfolg and not ist_wiederholung and schritte:
                    # E26 Paket 3: Erfolg eines Zielwerkzeugs festhalten; sind ALLE Schritte erledigt → feste Antwort aus
                    # den geprüften Ergebnissen (kein Modelltext). Sonst weiter – kein Abschluss nach dem ersten Schritt.
                    name = tool_name.removeprefix("tool_")
                    if any(name in schritt.ziel for schritt in schritte):
                        lesetext = quellen.gelesen[-1].text() if name == "read_note" and quellen.gelesen else None
                        ziel_erfolge.append((name, result, lesetext))
                        stand = _schritt_stand(schritte, ziel_erfolge)
                        if all(eintrag is not None for eintrag in stand):
                            ende(STATUS_ERFOLG, _schritte_antwort(schritte, stand), [])
                            return
                elif erfolg and not ist_wiederholung and tool_name.removeprefix("tool_") in _SOFORT_BESTAETIGT:
                    ende(STATUS_ERFOLG, _bestaetigung(tool_name, result), [])
                    return
                if (profil.typ is Aufgabentyp.APP_ABFRAGE and uebersicht_verlangt
                        and uebersicht_verlangt <= set(uebersichten)):
                    # E26 Paket 1: Alle verlangten Übersichten liegen vor → feste DLive-Antwort, kein weiterer Modellaufruf.
                    ende(STATUS_ERFOLG, _uebersichten_antwort(uebersichten), [])
                    return
            if stopp == "wiederholung" and schreiben_moeglich and not schreib_erfolge and not wiederholungskorrektur_genutzt:
                # F14: Die verlangte Aktion steht noch aus und ein Schreibwerkzeug ist freigegeben → GENAU EINE
                # Korrekturrunde MIT Werkzeugen (vorher: Abschluss ohne Werkzeuge, die Aktion war unmöglich).
                # Identische Aufrufe bleiben gesperrt; ein erneuter Stopp endet wie bisher.
                wiederholungskorrektur_genutzt = True
                hinweise.append("Identischer Werkzeugaufruf wiederholt – eine Korrekturrunde mit Werkzeugen, "
                                "weil die verlangte Aktion noch aussteht.")
                frage = KORREKTUR_NACH_WIEDERHOLUNG_CHAT.format(werkzeug=tool_name)
                continue
            if stopp == "wiederholung":
                letztes = cache.get(fingerprint) or {}
                if letztes.get("success") is True or (profil.typ is Aufgabentyp.DATEISUCHE and such_erfolg):
                    # Ergebnis liegt vor: einmal OHNE Werkzeuge abschließen lassen (keine unnötige Blockierung).
                    hinweise.append("Identischer Werkzeugaufruf wiederholt – Abschluss ohne weitere Werkzeuge.")
                    abschluss = self.runtime.answer(
                        ABSCHLUSS_OHNE_WERKZEUGE, model=selected_model, effort=effort,
                        history=list(kontext) + [{"role": "user", "content": question}] + aufgabenverlauf,
                        cancel_event=cancel_event, tools=None, aufgabe=question, aufgabenprofil=profil,
                        **denk.optionen(),
                    )
                    if denk.erfasse(abschluss):
                        hinweise.append(DENKHINWEIS)
                    abschluss_text = (getattr(abschluss, "text", "") or "").strip()
                    if abschluss_text and not getattr(abschluss, "tool_calls", ()):
                        ergebnis = self._chat_abschluss(
                            abschluss_text, profil, call_index, fehler_offen, blockierend, schreib_erfolge,
                            grenzen.max_korrekturen, grenzen, such_erfolg=such_erfolg, quellen=quellen,
                            schreiben_moeglich=schreiben_moeglich, ziel_erfolge=ziel_erfolge,
                        )
                        ende(*ergebnis)
                        return
                if profil.notizabsicht is not None and not quellen.gelesen:
                    # F21: auch nach einem Wiederholungsstopp (live 21.11.: read_note mit Titel als ID wiederholt) die
                    # verständliche Notizantwort aus dem Quellenbuch statt der technischen Stoppmeldung.
                    ende(*self._chat_abschluss(
                        "", profil, call_index, fehler_offen, blockierend, schreib_erfolge, grenzen.max_korrekturen,
                        grenzen, such_erfolg=such_erfolg, quellen=quellen,
                    ))
                    return
                errors = fehler_offen.get(tool_name) or blockierend or [letztes.get("error") or {}]
                ende(STATUS_FEHLGESCHLAGEN,
                     "Wiederholter identischer Werkzeugaufruf gestoppt. Das vorherige Ergebnis wurde nicht erneut ausgeführt. "
                     f"Letzter Fehler: {fehlertext(errors) or 'keiner – das Modell hat trotz vorliegendem Ergebnis nicht geantwortet'}",
                     [item for item in errors if item])
                return
            if stopp == "budget":
                errors = blockierend + [f for liste in fehler_offen.values() for f in liste]
                details = fehlertext(errors)
                antwort = (f"Aktion kontrolliert abgebrochen (Werkzeuglimit {werkzeug_budget}). Bisherige Fehler: {details}"
                           if details else f"Aktion kontrolliert abgebrochen: Werkzeuglimit {werkzeug_budget} erreicht.")
                if schritte:   # E26 Paket 3: was erledigt ist und was nicht
                    antwort = _schritte_antwort(schritte, _schritt_stand(schritte, ziel_erfolge)) + "\n\n" + antwort
                ende(STATUS_FEHLGESCHLAGEN, antwort, errors)
                return
            if validierung_gesamt >= grenzen.max_validierungsfehler_gesamt:
                errors = [f for liste in fehler_offen.values() for f in liste]
                ende(STATUS_FEHLGESCHLAGEN, f"Kontrollierter Abbruch nach {validierung_gesamt} ungültigen Werkzeugaufrufen. Letzte Fehler: {fehlertext(errors[-2:])}",
                     errors)
                return
            frage = FORTSETZEN_NACH_WERKZEUGEN

    def _chat_abschluss(self, text, profil, call_index, fehler_offen, blockierend, schreib_erfolge, korrekturen, grenzen,
                        *, such_erfolg=False, quellen=None, schreiben_moeglich=False, uebersichten=None,
                        ziel_erfolge=None):
        """Bewertet die abschließende Textantwort. Rückgabe (status, antwort, fehler) – oder eine Korrekturrunde:
        None (Korrekturtext nach Art der Antwort) bzw. der Korrekturtext selbst (str). ``completed`` nur, wenn die
        Aufgabe tatsächlich erfüllt ist."""
        def fehlertext(errors):
            return "; ".join(str(item.get("message", "Unbekannter Fehler")) for item in errors)

        def kurzhinweis(errors):
            # Kurz halten: die vollständige Validierungsmeldung (live: > 400 Zeichen) steht in den Fehlerdetails.
            kurz = "; ".join(
                (meldung if len(meldung) <= 140 else meldung[:139].rstrip() + "…")
                for meldung in (str(item.get("message", "Unbekannter Fehler")) for item in errors)
            )
            return f"\n\nHinweis: Nicht alle Werkzeugaufrufe waren erfolgreich ({kurz})." if errors else ""

        schritte = tuple(getattr(profil, "dlive_schritte", ()) or ())
        if schritte:
            # E26 Paket 3: Erledigt nur, wenn JEDER Schritt sein Zielwerkzeug erfolgreich ausgeführt hat. Sonst eine
            # Korrekturrunde mit den offenen Schritten (nicht, wenn der Nutzer eine Bestätigung abgelehnt hat), danach
            # ehrlich „nur teilweise erledigt“ – erledigte Schritte bleiben sichtbar, der Modelltext wird nicht gezeigt.
            stand = _schritt_stand(schritte, ziel_erfolge or [])
            fehler = blockierend + [f for liste in fehler_offen.values() for f in liste]
            if all(eintrag is not None for eintrag in stand):
                return (STATUS_ERFOLG, _schritte_antwort(schritte, stand) + kurzhinweis(fehler), fehler)
            offen = "; ".join(f"{nr}. {s.text}" for nr, (s, e) in enumerate(zip(schritte, stand), start=1) if e is None)
            if not blockierend and korrekturen < grenzen.max_korrekturen:
                return KORREKTUR_SCHRITTE_OFFEN.format(offen=offen)
            return (STATUS_BLOCKIERT if blockierend else STATUS_FEHLGESCHLAGEN,
                    _schritte_antwort(schritte, stand) + kurzhinweis(fehler),
                    [{"type": "INCOMPLETE", "recoverable": False, "message": f"Nicht erledigt: {offen}"}] + fehler)

        if blockierend:
            if all(f.get("type") == "NOT_CONFIRMED" for f in blockierend):
                # Oberflächennachweis 09.12.: Nach einem bewussten „Nein“ im Bestätigungsdialog hieß es „Aktion
                # fehlgeschlagen …“ – es ist aber eine Entscheidung des Nutzers, kein Fehler.
                return (STATUS_BLOCKIERT, ("Nicht ausgeführt: Du hast die Aktion im Bestätigungsdialog abgelehnt – es "
                                           "wurde nichts geändert."),
                        blockierend + [f for liste in fehler_offen.values() for f in liste])
            return (STATUS_BLOCKIERT, f"Aktion fehlgeschlagen und nicht als erledigt gewertet. Fehler: {fehlertext(blockierend)}",
                    blockierend + [f for liste in fehler_offen.values() for f in liste])
        offen_schreiben = [f for name, liste in fehler_offen.items() if name.removeprefix("tool_") in SCHREIBWERKZEUGE for f in liste]
        offen_lesen = [f for name, liste in fehler_offen.items() if name.removeprefix("tool_") not in SCHREIBWERKZEUGE for f in liste]
        if offen_schreiben:
            errors = offen_schreiben + offen_lesen
            return (STATUS_FEHLGESCHLAGEN, f"Aktion fehlgeschlagen und nicht als erledigt gewertet. Fehler: {fehlertext(errors)}", errors)
        if profil.typ is Aufgabentyp.APP_ABFRAGE and uebersichten:
            # E26 Paket 1: Die Übersicht aus DLive ist die Antwort – der Modelltext wird nicht gezeigt (er könnte Einträge
            # hinzuerfinden oder weglassen). Fehlt eine zweite verlangte Übersicht, steht das als Hinweis darunter.
            return (STATUS_ERFOLG, _uebersichten_antwort(uebersichten) + kurzhinweis(offen_lesen), offen_lesen)
        quellen = quellen if quellen is not None else Quellenbuch()
        absicht = profil.notizabsicht
        if absicht is not None and not quellen.gelesen:
            # F21 Stufe 1 (Freigabe 21.11.): Ohne erfolgreich gelesene Notiz erscheint KEIN Modelltext über Notizen –
            # live 21.11. erfanden die Modelle Inhalte auch nach einer bloßen Suche. Stattdessen ein fester Text
            # aus dem Quellenbuch (was gesucht, gefunden, versucht wurde).
            if absicht is Notizabsicht.INHALT:
                if not quellen.lesen_versucht and korrekturen < grenzen.max_korrekturen:
                    return KORREKTUR_NOTIZ_NICHT_GELESEN
                fehlerart = "QUELLE_NICHT_GEFUNDEN" if quellen.nichts_gefunden else "QUELLE_NICHT_GELESEN"
                meldung = ("Keine passende Notiz gefunden" if quellen.nichts_gefunden
                           else "Inhalt einer Notiz verlangt, aber keine Notiz erfolgreich gelesen")
                return (STATUS_FEHLGESCHLAGEN, quellen.antwort_inhalt_nicht_gelesen(),
                        [{"type": fehlerart, "recoverable": False,
                          "message": f"{meldung}; ohne gelesene Notiz werden keine Notizinhalte wiedergegeben."}] + offen_lesen)
            if quellen.suche_erfolgreich:   # reine Titelfrage: die Suche ist die Aufgabe
                return (STATUS_ERFOLG, quellen.antwort_titel() + kurzhinweis(offen_lesen), offen_lesen)
            if call_index == 0 and korrekturen < grenzen.max_korrekturen:
                return None
            return (STATUS_FEHLGESCHLAGEN, quellen.antwort_suche_fehlgeschlagen(),
                    [{"type": "TASK_NOT_FULFILLED", "recoverable": False,
                      "message": "Keine erfolgreiche Notizsuche – ohne Suchergebnis werden keine Notizen genannt."}] + offen_lesen)
        # Dateisuche: Die Suche IST die Aufgabe. Lief sie (auch ohne Treffer), machen danach gescheiterte Leseversuche
        # die Aufgabe nicht zu „failed“ (live 17.11.: Suche ohne Treffer, dann read_note mit geratener ID → NOT_FOUND →
        # „Aktion fehlgeschlagen“). Sie bleiben als Hinweis sichtbar. Für Datei-Analyse/Aktion/mehrstufig gilt weiter:
        # ungelöster Lesefehler = nicht erfüllt.
        suche_erfuellt = profil.typ is Aufgabentyp.DATEISUCHE and such_erfolg
        if offen_lesen and profil.typ in _WERKZEUG_ERWARTET and not suche_erfuellt:
            return (STATUS_FEHLGESCHLAGEN, f"Aktion fehlgeschlagen und nicht als erledigt gewertet. Fehler: {fehlertext(offen_lesen)}",
                    offen_lesen)
        if contains_unverified_action_claim(text) and not schreib_erfolge:
            if korrekturen < grenzen.max_korrekturen:
                return None
            return (STATUS_FEHLGESCHLAGEN, "Nicht ausgeführt: Es gab keinen erfolgreichen, freigegebenen Werkzeugaufruf.",
                    [{"type": "ACTION_NOT_EXECUTED",
                      "message": "The model returned a tool request or success claim, but no allowed executor call succeeded.",
                      "recoverable": False}])
        if contains_tool_call_payload(text):
            return (STATUS_BLOCKIERT, "Nicht ausgeführt: Es gab keinen erfolgreichen, freigegebenen Werkzeugaufruf.",
                    [{"type": "ACTION_NOT_EXECUTED", "message": "Werkzeugaufruf im Text für ein nicht freigegebenes Werkzeug.", "recoverable": False}])
        rueckfrage = text.strip().endswith("?") and len(text.strip()) < 400
        # E26 Paket 2 (live): „Möchtest du es jetzt endgültig löschen?“ ist keine echte Unklarheit, sondern eine eigene
        # Rückbestätigung des Modells – DLive fragt vor dem Löschen selbst. Auswahlfragen („A oder B?“) bleiben Rückfragen.
        bestaetigungsfrage = rueckfrage and " oder " not in text and bool(_BESTAETIGUNGSFRAGE.search(text))
        if profil.typ in _WERKZEUG_ERWARTET and call_index == 0 and rueckfrage and korrekturen < grenzen.max_korrekturen:
            # E26 Paket 1b: Eine Rückfrage, bevor überhaupt gesucht wurde („Möchtest du die ID eingeben?“), bekommt eine
            # Korrekturrunde; stellt das Modell sie danach immer noch, bleibt sie die Antwort (echte Unklarheit).
            return KORREKTUR_RUECKFRAGE_OHNE_WERKZEUG
        if profil.typ in _WERKZEUG_ERWARTET and call_index == 0 and not rueckfrage:
            # Aktion, Dateisuche, Datei-Analyse, mehrstufig: Ohne Werkzeugaufruf beruht die Antwort nicht auf
            # deinen Daten (Regel: keine erfundenen Inhalte) – eine Korrekturrunde, danach ehrlich failed.
            if korrekturen < grenzen.max_korrekturen:
                return None
            if profil.typ is Aufgabentyp.APP_ABFRAGE:
                # E26 Paket 1: Ohne Abruf beruht jeder Modelltext über ToDos/Termine auf nichts – er wird nicht gezeigt.
                return (STATUS_FEHLGESCHLAGEN,
                        "Ich konnte deine Einträge nicht abrufen (kein Werkzeugaufruf) – deshalb nenne ich keine ToDos "
                        "oder Termine. Bitte versuche es noch einmal oder sieh direkt in DLive nach.",
                        [{"type": "TASK_NOT_FULFILLED", "message": "Kein Werkzeug aufgerufen, obwohl die Aufgabe eines erfordert."}])
            return (STATUS_FEHLGESCHLAGEN, (text.strip() + "\n\n" if text.strip() else "")
                    + "Hinweis: Die Aufgabe wurde nicht ausgeführt – kein Werkzeug wurde aufgerufen.",
                    [{"type": "TASK_NOT_FULFILLED", "message": "Kein Werkzeug aufgerufen, obwohl die Aufgabe eines erfordert."}])
        if (profil.typ in {Aufgabentyp.APP_AKTION, Aufgabentyp.MEHRSTUFIG} and schreiben_moeglich and not schreib_erfolge
                and call_index > 0 and (not rueckfrage or bestaetigungsfrage)):
            # E20 P1 (J12): Eine verlangte DLive-Aktion (z. B. ein ToDo erledigen) ist nicht erfüllt, nur weil vorher
            # gesucht wurde – bisher endete das ohne Behauptung im Text als „completed“. Eine Korrekturrunde, dann failed.
            # MEHRSTUFIG = DLive-Aktion plus weitere Leistung (z. B. ToDo-Titel mit „lernen“): die Aktion gehört dazu.
            if korrekturen < grenzen.max_korrekturen:
                return KORREKTUR_KEINE_RUECKBESTAETIGUNG if bestaetigungsfrage else KORREKTUR_AKTION_AUSSTEHEND
            return (STATUS_FEHLGESCHLAGEN, (text.strip() + "\n\n" if text.strip() else "")
                    + "Hinweis: Die verlangte Aktion wurde nicht ausgeführt – kein Schreibwerkzeug war erfolgreich.",
                    [{"type": "ACTION_NOT_EXECUTED", "recoverable": False,
                      "message": "Die verlangte DLive-Aktion wurde nicht ausgeführt (kein erfolgreicher Schreibaufruf)."}]
                    + offen_lesen)
        if not text.strip():
            return (STATUS_FEHLGESCHLAGEN, "Das Modell hat keine Textantwort geliefert.",
                    [{"type": "EMPTY_ANSWER", "message": "Leere Modellantwort"}])
        # F21: Antwort zu Notizen nach erfolgreichem Lesen – die Quelle steht darunter (Herkunft, keine Faktenprüfung).
        quelle = f"\n\n{quellen.quellenzeile()}" if absicht is not None and quellen.gelesen else ""
        return (STATUS_ERFOLG, text.strip() + kurzhinweis(offen_lesen) + quelle, offen_lesen)

    def _request_approval(self, action: str, detail: str) -> bool:
        request = ApprovalRequest(uuid.uuid4().hex, action, detail, threading.Event())
        with self._approval_lock:
            self._pending_approvals[request.request_id] = request
        self.messages.put(SessionMessage("approval", request))
        while not request.response_event.wait(0.1):
            if self.cancel_event is not None and self.cancel_event.is_set():
                self.resolve_approval(request.request_id, False)
                return False
        return request.approved

    def _report_progress(self, event: AgentEvent) -> None:
        self.messages.put(SessionMessage("progress", event))


def _native_chat_tool_requests(tool_calls: Any) -> list[tuple[str, dict[str, Any], str | None]]:
    if not isinstance(tool_calls, (list, tuple)):
        return []
    requests = []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function", {})
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        arguments = function.get("arguments", {})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                continue
        if isinstance(name, str) and name and isinstance(arguments, dict):
            request_id = call.get("id")
            requests.append((name, arguments, request_id if isinstance(request_id, str) else None))
    return requests


def _is_unexecuted_tool_request(text: str) -> bool:
    return contains_tool_call_payload(text)


def _werkzeugverstoss(antwort: Any) -> dict[str, Any] | None:
    """Ohne Werkzeugfreigabe: Versucht die Antwort trotzdem eine Aktion (nativ, als JSON im Text oder als
    Erfolgsbehauptung über gespeicherte Daten)?"""
    roh = list(getattr(antwort, "tool_calls", ()) or ())
    text = getattr(antwort, "text", "") or ""
    if roh:
        analyse = analysiere_tool_calls({"content": "", "tool_calls": roh}, set())
        if analyse.unbekannt and not analyse.fehlerhaft:
            return {"type": "TOOL_NOT_ALLOWED", "message": "The request did not authorize these tools: " + ", ".join(analyse.unbekannt),
                    "recoverable": False}
        return {"type": "INVALID_TOOL_CALL", "message": "Ollama returned a malformed native tool call", "recoverable": False}
    if contains_tool_call_payload(text) or behauptet_persistente_aktion(text):
        return {"type": "ACTION_NOT_EXECUTED",
                "message": "The model returned a tool request or success claim, but no allowed executor call succeeded.",
                "recoverable": False}
    return None


class _Denkphase:
    """Denkphase je Chat-Lauf (E20 P2.1a/b).

    Live/Prüfung 01.12.: Nach einem Rückfall ohne Denkphase fragten Korrekturrunde und weitere Werkzeugrunden wieder MIT
    Denkphase und konnten das Budget erneut aufbrauchen (bis zu vier Aufrufe, doppelte Wartezeit). Deshalb gilt: Nach dem
    ersten Rückfall laufen alle weiteren Modellaufrufe dieses Laufs mit ``think=False``. Dazu Messgrößen je Modellanfrage
    (Ausgabe-Token, Länge der Denkphase in Zeichen, Rückfall) – nie der Denktext selbst.

    E26 P2.3: ``vorgabe=False`` (``denkphase_vorgabe``, z. B. Wissensfrage bei NORMAL) → schon der erste Aufruf ohne
    Denkphase; ein Rückfall kann dann nicht mehr auftreten. ``think`` erreicht nur Denk-Modelle (``LocalAIManager``)."""

    def __init__(self, vorgabe: bool | None = None) -> None:
        self.aus = vorgabe is False
        self.aufrufe: list[dict[str, Any]] = []

    def optionen(self) -> dict[str, Any]:
        """Zusatzargument für ``runtime.answer`` – nur nach einem Rückfall (sonst nichts, alte Laufzeiten bleiben gültig)."""
        return {"think": False} if self.aus else {}

    def erfasse(self, antwort: Any) -> bool:
        """Messgrößen einer Antwort erfassen; True genau beim ersten Rückfall dieses Laufs (dann den Hinweis zeigen)."""
        def zahl(name: str) -> int | None:
            wert = getattr(antwort, name, None)
            return wert if isinstance(wert, int) and not isinstance(wert, bool) else None

        rueckfall = getattr(antwort, "denken_wiederholt", False) is True
        self.aufrufe.append({
            "ausgabe_token": zahl("ausgabe_token"), "denk_zeichen": zahl("denk_zeichen") or 0, "rueckfall": rueckfall,
            "rueckfall_ausgabe_token": zahl("rueckfall_ausgabe_token"),
            "ohne_denkphase": getattr(antwort, "ohne_denkphase", False) is True,
        })
        erster = rueckfall and not self.aus
        self.aus = self.aus or rueckfall
        return erster

    def nutzlast(self) -> dict[str, Any] | None:
        """Für das Chat-Ergebnis – nur wenn eine Denkphase vorkam oder abgeschaltet wurde (Nicht-Denk-Modelle: None)."""
        if not any(a["denk_zeichen"] or a["rueckfall"] or a["ohne_denkphase"] for a in self.aufrufe):
            return None
        return {"rueckfall": any(a["rueckfall"] for a in self.aufrufe), "modellanfragen": list(self.aufrufe)}


def _uebersicht_text(tool_name: str, result: dict[str, Any]) -> str | None:
    """Ergebnistext einer erfolgreichen Übersicht (list_todos/list_appointments), sonst None."""
    if tool_name.removeprefix("tool_") not in UEBERSICHTSWERKZEUGE:
        return None
    inhalt = result.get("result")
    text = inhalt.get("text") if isinstance(inhalt, dict) else None
    return text.strip() if isinstance(text, str) and text.strip() else None


def _uebersichten_antwort(uebersichten: dict[str, str]) -> str:
    """Feste Reihenfolge: erst ToDos, dann Termine."""
    return "\n\n".join(uebersichten[name] for name in ("list_todos", "list_appointments") if name in uebersichten)


_BESTAETIGUNGSFRAGE = re.compile(
    r"\b(?:wirklich|sicher|bestätig\w*|bestaetig\w*|einverstanden|endgültig|endgueltig|soll\s+ich|sollen\s+wir"
    r"|möchtest\s+du|moechtest\s+du|willst\s+du|darf\s+ich)\b",
    re.IGNORECASE,
)


def _schritt_stand(schritte: tuple[Any, ...], ziel_erfolge: list[tuple[str, dict[str, Any], str | None]]) -> list[Any]:
    """E26 Paket 3: je Schritt der Erfolg, der ihn erfüllt (der Reihe nach zugeordnet: zwei update_todo-Schritte
    brauchen zwei Erfolge) – oder None."""
    verbraucht: set[int] = set()
    stand: list[Any] = []
    for schritt in schritte:
        index = next((i for i, (name, _, _) in enumerate(ziel_erfolge) if i not in verbraucht and name in schritt.ziel), None)
        if index is not None:
            verbraucht.add(index)
        stand.append(ziel_erfolge[index] if index is not None else None)
    return stand


def _schritt_bereits_erledigt(name: str, schritte: tuple[Any, ...],
                              ziel_erfolge: list[tuple[str, dict[str, Any], str | None]]) -> bool:
    """Haben alle Schritte mit diesem Zielwerkzeug schon ihren Erfolg? Dann wäre ein weiterer Aufruf eine Wiederholung."""
    noetig = sum(1 for schritt in schritte if name in schritt.ziel)
    return noetig > 0 and sum(1 for erfolg_name, _, _ in ziel_erfolge if erfolg_name == name) >= noetig


def _schritt_ergebnis(erfolg: tuple[str, dict[str, Any], str | None]) -> str:
    name, result, lesetext = erfolg
    if name == "read_note":
        return lesetext or "Notiz gelesen."
    return _uebersicht_text(name, result) or _bestaetigung(name, result)


def _schritte_antwort(schritte: tuple[Any, ...], stand: list[Any]) -> str:
    """Feste Antwort eines mehrstufigen Auftrags aus den GEPRÜFTEN Werkzeugergebnissen (kein Modelltext)."""
    erledigt = [(nr, e) for nr, e in enumerate(stand, start=1) if e is not None]
    offen = [(nr, s) for nr, (s, e) in enumerate(zip(schritte, stand), start=1) if e is None]
    if not offen:
        return f"Alle {len(schritte)} Schritte erledigt:\n" + "\n".join(f"{nr}. {_schritt_ergebnis(e)}" for nr, e in erledigt)
    zeilen = [f"Nur {len(erledigt)} von {len(schritte)} Schritten erledigt."]
    if erledigt:
        zeilen += ["Erledigt:"] + [f"{nr}. {_schritt_ergebnis(e)}" for nr, e in erledigt]
    zeilen += ["Nicht erledigt:"] + [f"{nr}. „{s.text}“" for nr, s in offen]
    return "\n".join(zeilen)


def _bestaetigung(tool_name: str, result: dict[str, Any]) -> str:
    if tool_name.removeprefix("tool_") in {"update_todo", "append_to_note", "update_appointment", "delete_todo",
                                           "delete_appointment", "delete_note", "complete_appointment"}:
        # E26 Paket 1/2: Text aus den zurückgelesenen, geprüften Daten (dlive_tools)
        inhalt = result.get("result") if isinstance(result.get("result"), dict) else {}
        return str(inhalt.get("text") or f"Geändert: {inhalt.get('titel') or inhalt.get('id') or '?'}")
    if tool_name.removeprefix("tool_") == "create_todo":
        return _todo_erstellt_text(result.get("result"))
    if tool_name.removeprefix("tool_") == "create_note":           # E26 Paket 3 (Schritt „Notiz anlegen“)
        return f"Notiz erstellt: {result.get('result')}"
    if tool_name.removeprefix("tool_") == "complete_todo":
        todo = result.get("result") if isinstance(result.get("result"), dict) else {}
        titel = todo.get("titel") or todo.get("id") or "?"
        if todo.get("bereits_erledigt"):
            return f"Das ToDo „{titel}“ war bereits erledigt – nichts geändert."
        return f"ToDo als erledigt markiert: „{titel}“."
    event = result.get("result") or {}
    return (
        f"Kalendereintrag erstellt: {event.get('titel')} am {event.get('wochentag', '')}, {event.get('datum')}"
        + (f" um {event['startzeit']}" if event.get("startzeit") else "")
        + f" (Kategorie: {event.get('kategorie')})"
    )


def _todo_erstellt_text(inhalt: Any) -> str:
    """Werkzeugergebnis „Created 2 ToDo(s): A (ID: x); B (ID: y)“ → „2 ToDos erstellt: „A“, „B““ – deutsch und ohne
    interne IDs (Oberflächenprüfung 10.12.: vorher „Todo erstellt: Created 1 ToDo(s): Mathe lernen (ID: ffcf7a95)“)."""
    text = str(inhalt or "")
    titel = re.findall(r"(.+?) \(ID: [^)]+\)(?:; |$)", re.sub(r"^Created \d+ ToDo\(s\):\s*", "", text))
    if len(titel) == 1:
        return f"ToDo „{titel[0]}“ erstellt"
    if titel:
        return f"{len(titel)} ToDos erstellt: " + ", ".join(f"„{t}“" for t in titel)
    return f"ToDo erstellt: {text}"


def _direkt_fehlertext(error: dict[str, Any]) -> str:
    """Fehlertext des Direktpfads (ohne Modell) – deutsch und ohne doppeltes „Nicht ausgeführt: Nicht ausgeführt: …“."""
    art = error.get("type")
    if art == "NOT_CONFIRMED":
        return "Nicht ausgeführt: Du hast die Aktion im Bestätigungsdialog abgelehnt – es wurde nichts geändert."
    if art == "NOT_FOUND":
        return ("Nicht ausgeführt: Den Eintrag gibt es so nicht (mehr) – vielleicht wurde er inzwischen geändert oder "
                "gelöscht. Es wurde nichts geändert.")
    if art == "NOT_SUPPORTED":
        return ("Nicht ausgeführt: Das unterstützt Jarvis bei diesem Eintrag nicht (z. B. bei einem Serientermin) – "
                "bitte direkt in DLive ändern. Es wurde nichts geändert.")
    meldung = str(error.get("message") or "Aktion fehlgeschlagen.")
    return meldung if meldung.startswith("Nicht ausgeführt") else f"Nicht ausgeführt: {meldung}"


def _todo_details(arguments: dict[str, Any]) -> str:
    """E26 Paket 4: Fälligkeit und Erinnerung eines direkt angelegten ToDos in der Bestätigung (aus den Argumenten, die
    das Werkzeug geprüft und gespeichert hat)."""
    teile = []
    datum = str(arguments.get("datum") or "")
    if datum:
        try:
            tag = date.fromisoformat(datum)
            teile.append("fällig " + tag.strftime("%d.%m.%Y") + (f" {arguments['uhrzeit']}" if arguments.get("uhrzeit") else ""))
        except ValueError:
            teile.append(f"fällig {datum}")
    if arguments.get("prioritaet"):
        teile.append(f"Priorität {arguments['prioritaet']}")
    if arguments.get("erinnerung"):
        teile.append(f"Erinnerung {arguments['erinnerung']} (solange DLive geöffnet ist)")
    return (" – " + ", ".join(teile)) if teile else ""


def _chat_argument_summary(arguments: dict[str, Any]) -> str:
    return ", ".join(
        f"{key}=<{len(str(value))} chars> ({type(value).__name__})" if key in {"inhalt", "content"}
        else f"{key}={str(value)[:100]} ({type(value).__name__})"
        for key, value in arguments.items()
    )