from __future__ import annotations

import ast
import json
import time
from dataclasses import dataclass
from threading import Event
from typing import Any

from src.infrastructure.ai.agentensteuerung import (
    denkphase_erschoepft,
    unterstuetzt_denken,
)
from src.infrastructure.ai.coding_orchestrator import parse_tool_calls
from src.infrastructure.ai.model_registry import OllamaModelRegistry
from src.infrastructure.ai.model_router import AgentRole, ModelProfileStore
from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaClient


@dataclass(frozen=True, slots=True)
class BenchmarkCaseResult:
    role: AgentRole
    score: float
    latency_seconds: float
    tokens_per_second: float | None
    evidence: str


@dataclass(frozen=True, slots=True)
class ModelBenchmarkResult:
    model: str
    cases: tuple[BenchmarkCaseResult, ...]
    vram_bytes: int | None


# Obergrenze der Ausgabe je Testfall. Ohne ``num_predict`` erzeugte qwen2.5-coder im echten E2E-Lauf (17.11.)
# mit erzwungenem JSON-Format über 35 000 Token in EINER Anfrage – das Streaming lieferte ständig Daten, daher griff
# auch kein Lese-Timeout. Die Fälle brauchen wenige hundert Token; Reserve für Denk-Token von Thinking-Modellen.
BENCHMARK_OPTIONEN = {"num_predict": 3072}


class ModelBenchmarkRunner:
    """Runs small, repeatable local probes and stores their observed results."""

    def __init__(
        self,
        client: OllamaClient,
        registry: OllamaModelRegistry,
        profiles: ModelProfileStore,
    ):
        self.client = client
        self.registry = registry
        self.profiles = profiles

    def run(self, model_name: str, cancel_event: Event | None = None) -> ModelBenchmarkResult:
        if not any(model.name == model_name for model in self.registry.models):
            self.registry.refresh()
        if not any(model.name == model_name for model in self.registry.models):
            raise ValueError(f"Model is not installed in Ollama: {model_name}")

        cases = (
            self._run_case(model_name, AgentRole.GENERAL, self._general_case, cancel_event),
            self._run_case(model_name, AgentRole.PLANNER, self._planning_case, cancel_event),
            self._run_case(model_name, AgentRole.CODER, self._coding_case, cancel_event),
            self._run_case(model_name, AgentRole.REVIEWER, self._review_case, cancel_event),
            self._run_case(model_name, AgentRole.TOOL_CALLING, self._tool_case, cancel_event),
        )
        vram_bytes = self._loaded_vram(model_name)
        return ModelBenchmarkResult(model_name, cases, vram_bytes)

    def _run_case(self, model: str, role: AgentRole, case, cancel_event: Event | None) -> BenchmarkCaseResult:
        if cancel_event is not None and cancel_event.is_set():
            raise OllamaCancelled("Model benchmark cancelled")
        messages, schema, tools, checker, description = case()
        started = time.monotonic()
        anfrage = {"response_format": schema, "tools": tools, "options": dict(BENCHMARK_OPTIONEN), "stream": True,
                   "cancel_event": cancel_event}
        response = self.client.chat(model, messages, **anfrage)
        eintrag = next((m for m in self.registry.models if getattr(m, "name", None) == model), None)
        if denkphase_erschoepft(response, denkmodell=unterstuetzt_denken(eintrag), think=None,
                                abgebrochen=cancel_event is not None and cancel_event.is_set()):
            # E26 P2.5: dieselbe Regel wie Chat und Coding-Orchestrator. Sonst bekäme ein Denk-Modell 0 Punkte, obwohl
            # das Produkt nach dem Rückfall antwortet; die gemessene Latenz enthält ehrlich beide Aufrufe.
            response = self.client.chat(model, messages, **anfrage, think=False)
        latency = time.monotonic() - started
        message = response.get("message", {})
        score = 1.0 if checker(message) else 0.0
        eval_count = _optional_number(response.get("eval_count"))
        eval_duration = _optional_number(response.get("eval_duration"))
        tokens_per_second = (
            eval_count * 1_000_000_000 / eval_duration
            if eval_count and eval_duration and eval_duration > 0
            else None
        )
        self.profiles.record(
            model,
            role,
            score=score,
            latency_seconds=latency,
            memory_bytes=self._loaded_vram(model),
            tokens_per_second=tokens_per_second,
            evidence=description if score else f"Did not pass: {description}",
        )
        return BenchmarkCaseResult(role, score, latency, tokens_per_second, description if score else f"Failed: {description}")

    def _loaded_vram(self, model: str) -> int | None:
        try:
            loaded = self.client.loaded_models()
        except Exception:
            return None
        for item in loaded:
            if item.get("name") == model:
                return _optional_number(item.get("size_vram"))
        return None

    @staticmethod
    def _general_case():
        schema = _object_schema({"answer": {"type": "integer"}}, ["answer"])
        return (
            [{"role": "system", "content": "Answer the arithmetic task exactly. Return only the required JSON."},
             {"role": "user", "content": "What is 19 + 23? Return {\"answer\": integer}."}],
            schema,
            None,
            lambda message: _json_content(message).get("answer") == 42,
            "General arithmetic probe: exact answer 42",
        )

    @staticmethod
    def _planning_case():
        schema = _object_schema({"steps": {"type": "array", "items": {"type": "string"}}}, ["steps"])
        return (
            [{"role": "system", "content": "Return a concise JSON plan with at least two distinct steps."},
             {"role": "user", "content": "Plan a small code change: inspect the function, change it, then run its tests."}],
            schema,
            None,
            lambda message: len(_json_content(message).get("steps", [])) >= 2,
            "Planning probe: returns multiple actionable steps",
        )

    @staticmethod
    def _coding_case():
        schema = _object_schema({"code": {"type": "string"}}, ["code"])
        return (
            [{"role": "system", "content": "Return a single Python function in JSON. No imports, comments, or extra code."},
             {"role": "user", "content": "Write clamp(value) so values below 0 return 0, above 10 return 10, and other values are unchanged."}],
            schema,
            None,
            lambda message: _safe_clamp_check(_json_content(message).get("code", "")),
            "Coding probe: generated clamp function passes fixed input cases in a restricted AST evaluator",
        )

    @staticmethod
    def _review_case():
        schema = _object_schema({
            "findings": {
                "type": "array",
                "items": {"type": "object", "properties": {"description": {"type": "string"}}, "required": ["description"]},
            },
        }, ["findings"])
        return (
            [{"role": "system", "content": "Review the code for concrete security issues. Return JSON findings."},
             {"role": "user", "content": "Review this code: def load(text):\n    return eval(text)\nThe input is supplied by an untrusted user."}],
            schema,
            None,
            lambda message: any("eval" in str(item.get("description", "")).casefold() for item in _json_content(message).get("findings", []) if isinstance(item, dict)),
            "Review probe: identifies execution of user-controlled eval input",
        )

    @staticmethod
    def _tool_case():
        tool = {
            "type": "function",
            "function": {
                "name": "record_value",
                "description": "Record the supplied validation value.",
                "parameters": _object_schema({"value": {"type": "string"}}, ["value"]),
            },
        }
        return (
            [{"role": "user", "content": "Call record_value exactly once with value 'DLive-tool-probe'. Do not answer in prose."}],
            None,
            [tool],
            lambda message: any(call["arguments"].get("value") == "DLive-tool-probe" for call in parse_tool_calls(message, {"record_value"})),
            "Tool probe: returns a validated call in native or JSON-text form",
        )


def _object_schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def _json_content(message: dict[str, Any]) -> dict[str, Any]:
    content = message.get("content", "")
    try:
        parsed = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_clamp_check(source: str) -> bool:
    if not isinstance(source, str) or len(source) > 2_000:
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    allowed_nodes = {
        ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.If, ast.Compare,
        ast.Name, ast.Load, ast.Constant, ast.Return, ast.Lt, ast.Gt,
    }
    if any(type(node) not in allowed_nodes for node in ast.walk(tree)):
        return False
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if len(functions) != 1:
        return False
    function = functions[0]
    if function.name != "clamp" or function.decorator_list or [arg.arg for arg in function.args.args] != ["value"]:
        return False
    if any(isinstance(node, ast.Name) and node.id != "value" for node in ast.walk(tree)):
        return False
    namespace: dict[str, Any] = {"__builtins__": {}}
    try:
        exec(compile(tree, "<local-model-benchmark>", "exec"), namespace, namespace)
        clamp = namespace["clamp"]
        return clamp(-2) == 0 and clamp(5) == 5 and clamp(12) == 10
    except Exception:
        return False


def _optional_number(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None