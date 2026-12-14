from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from src.infrastructure.ai.model_registry import ModelRecord, OllamaModelRegistry


class EffortLevel(str, Enum):
    QUICK = "Schnell"
    NORMAL = "Normal"
    EXPENSIVE = "Aufwendig"
    MAXIMAL = "Maximal"


class AgentRole(str, Enum):
    GENERAL = "general"
    REPOSITORY_ANALYST = "repository_analyst"
    CODER = "coding"
    DEBUGGER = "debugging"
    TESTER = "testing"
    REVIEWER = "review"
    TOOL_CALLING = "tool_calling"
    SECURITY_REVIEWER = "security_review"
    PLANNER = "planning"
    DOCUMENTATION = "documentation"


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    model: str
    role: AgentRole
    effort: EffortLevel
    evidence: tuple[str, ...]
    benchmark_score: float | None
    loaded: bool
    size_bytes: int


class ModelProfileStore:
    """Persists measured task scores and latency; it does not guess capabilities."""

    def __init__(self, path: Path):
        self.path = path
        self._profiles = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def observations(self, model: str, role: AgentRole) -> list[dict[str, Any]]:
        model_profile = self._profiles.get(model, {})
        if not isinstance(model_profile, dict):
            return []
        role_data = model_profile.get(role.value, [])
        return [item for item in role_data if isinstance(item, dict)] if isinstance(role_data, list) else []

    def average_score(self, model: str, role: AgentRole) -> float | None:
        scores = [item.get("score") for item in self.observations(model, role)]
        numeric_scores = [score for score in scores if isinstance(score, (int, float)) and math.isfinite(score)]
        return sum(numeric_scores) / len(numeric_scores) if numeric_scores else None

    def average_latency(self, model: str, role: AgentRole) -> float | None:
        values = [item.get("latency_seconds") for item in self.observations(model, role)]
        measured = [value for value in values if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0]
        return sum(measured) / len(measured) if measured else None

    def record(
        self,
        model: str,
        role: AgentRole,
        *,
        score: float,
        latency_seconds: float,
        memory_bytes: int | None = None,
        tokens_per_second: float | None = None,
        evidence: str,
    ) -> None:
        if not 0 <= score <= 1 or not math.isfinite(score):
            raise ValueError("Benchmark score must be between 0 and 1")
        if latency_seconds < 0 or not math.isfinite(latency_seconds):
            raise ValueError("Latency must be a finite non-negative number")
        if memory_bytes is not None and memory_bytes < 0:
            raise ValueError("Memory usage cannot be negative")
        if tokens_per_second is not None and (tokens_per_second < 0 or not math.isfinite(tokens_per_second)):
            raise ValueError("Token speed must be finite and non-negative")
        model_profile = self._profiles.setdefault(model, {})
        role_observations = model_profile.setdefault(role.value, [])
        role_observations.append({
            "score": score,
            "latency_seconds": latency_seconds,
            "memory_bytes": memory_bytes,
            "tokens_per_second": tokens_per_second,
            "evidence": evidence,
            "measured_at": datetime.now(timezone.utc).isoformat(),
        })
        self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary_name = tempfile.mkstemp(prefix=f"{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as temporary:
                json.dump(self._profiles, temporary, ensure_ascii=False, indent=2)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_name, self.path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


class ModelRouter:
    """Chooses only installed models, using metadata and recorded measurements."""

    def __init__(self, registry: OllamaModelRegistry, profiles: ModelProfileStore):
        self.registry = registry
        self.profiles = profiles
        self.max_parallel_models = 1

    def route(
        self,
        role: AgentRole,
        effort: EffortLevel = EffortLevel.NORMAL,
        *,
        exclude: set[str] | None = None,
        required_context: int = 0,
        preferred_model: str | None = None,
        erfordert_werkzeuge: bool = False,
    ) -> RoutingDecision:
        models = self.registry.models or self.registry.refresh()
        excluded = exclude or set()
        candidates = [model for model in models if model.name not in excluded]
        adequate = [model for model in candidates if model.context_length is None or model.context_length >= required_context]
        if adequate:
            candidates = adequate
        # Reine Embedding-Modelle können nicht chatten.
        chatfaehig = [model for model in candidates if "embeddings" not in model.capabilities]
        if chatfaehig:
            candidates = chatfaehig
        if erfordert_werkzeuge and not preferred_model:
            # Nur Modelle, die laut Ollama Werkzeugaufrufe können (unbekannt = nicht ausschließen).
            mit_werkzeugen = [
                model for model in candidates
                if not model.ollama_capabilities or "tools" in model.ollama_capabilities
            ]
            if not mit_werkzeugen:
                raise RuntimeError("Kein installiertes Ollama-Modell unterstützt laut Ollama Werkzeugaufrufe.")
            candidates = mit_werkzeugen
        if not candidates:
            raise RuntimeError("No installed Ollama model is available for this role")

        selected = next((model for model in candidates if model.name == preferred_model), None) if preferred_model else None
        if preferred_model and selected is None:
            raise ValueError(f"Selected model is not installed or does not meet the context requirement: {preferred_model}")

        scores = {model.name: self.profiles.average_score(model.name, role) for model in candidates}
        has_benchmark = any(score is not None for score in scores.values())
        if selected is None and role is AgentRole.CODER and not has_benchmark:
            code_models = [model for model in candidates if "coding" in model.capabilities]
            if code_models:
                candidates = code_models
        if selected is None and role in {AgentRole.GENERAL, AgentRole.PLANNER, AgentRole.DOCUMENTATION} and not has_benchmark:
            # Allgemeine Aufgaben nicht bevorzugt an Code-Spezialmodelle geben (live: eine Geschichtsaufgabe
            # landete bei qwen2.5-coder, weil es gerade geladen war).
            allgemeine = [model for model in candidates if "coding" not in model.capabilities]
            if allgemeine:
                candidates = allgemeine

        if selected is None:
            selected = min(candidates, key=lambda model: self._sort_key(model, scores, effort, role))
        benchmark_score = scores.get(selected.name)
        if preferred_model:
            evidence = ("Explicitly selected by the user",)
        elif benchmark_score is not None:
            evidence = (f"Measured {role.value} benchmark score: {benchmark_score:.3f}",)
        elif role is AgentRole.CODER and "coding" in selected.capabilities:
            evidence = ("Ollama metadata marks this model as code-specialized; no local benchmark recorded",)
        else:
            evidence = ("No task benchmark or matching Ollama capability metadata; selected by measured size/load state",)
        if erfordert_werkzeuge and not preferred_model:
            evidence += ("Only models with Ollama tool-calling capability were considered",)
        return RoutingDecision(
            model=selected.name,
            role=role,
            effort=effort,
            evidence=evidence,
            benchmark_score=benchmark_score,
            loaded=selected.loaded,
            size_bytes=selected.size_bytes,
        )

    def reviewer_models(
        self,
        effort: EffortLevel,
        *,
        implementation_model: str,
    ) -> tuple[RoutingDecision, ...]:
        count = {
            EffortLevel.QUICK: 0,
            EffortLevel.NORMAL: 0,
            EffortLevel.EXPENSIVE: 1,
            EffortLevel.MAXIMAL: 2,
        }[effort]
        decisions = []
        excluded = {implementation_model}
        for _ in range(count):
            try:
                decision = self.route(AgentRole.REVIEWER, effort, exclude=excluded)
            except RuntimeError:
                break
            decisions.append(decision)
            excluded.add(decision.model)
        return tuple(decisions)

    def _sort_key(
        self,
        model: ModelRecord,
        scores: dict[str, float | None],
        effort: EffortLevel,
        role: AgentRole,
    ) -> tuple[float, ...]:
        score = scores.get(model.name)
        unmeasured_penalty = 0.0 if score is not None else 1.0
        quality = -(score or 0.0)
        loaded_preference = 0.0 if model.loaded else 1.0
        size = float(model.size_bytes or float("inf"))
        if effort is EffortLevel.QUICK:
            latency = self.profiles.average_latency(model.name, role)
            return (loaded_preference, 1.0 if latency is None else 0.0, latency if latency is not None else size, quality)
        if effort in {EffortLevel.EXPENSIVE, EffortLevel.MAXIMAL}:
            return (unmeasured_penalty, quality, loaded_preference, size)
        return (unmeasured_penalty, quality, loaded_preference, size)