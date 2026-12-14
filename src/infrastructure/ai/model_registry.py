from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.infrastructure.ai.ollama_client import OllamaClient


@dataclass(frozen=True, slots=True)
class ModelRecord:
    name: str
    digest: str = ""
    size_bytes: int = 0
    modified_at: str = ""
    family: str = ""
    parameter_count: int | None = None
    context_length: int | None = None
    quantization: str = ""
    tags: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    capability_evidence: tuple[str, ...] = ()
    ollama_capabilities: tuple[str, ...] = ()
    loaded: bool = False
    vram_bytes: int | None = None


class OllamaModelRegistry:
    """Discovers installed models and reports only Ollama-provided metadata."""

    def __init__(self, client: OllamaClient | None = None):
        self.client = client or OllamaClient()
        self.models: tuple[ModelRecord, ...] = ()

    def refresh(self, inspect_metadata: bool = True) -> tuple[ModelRecord, ...]:
        installed = self.client.list_models()
        running = {item.get("name"): item for item in self.client.loaded_models()}
        records = []

        for item in installed:
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue

            metadata: dict[str, Any] = {}
            if inspect_metadata:
                try:
                    metadata = self.client.show_model(name)
                except Exception:
                    metadata = {}

            details = metadata.get("details") if isinstance(metadata.get("details"), dict) else {}
            model_info = metadata.get("model_info") if isinstance(metadata.get("model_info"), dict) else {}
            raw_tags = model_info.get("general.tags", [])
            tags = tuple(str(tag).casefold() for tag in raw_tags) if isinstance(raw_tags, list) else ()
            raw_capabilities = item.get("capabilities", [])
            ollama_capabilities = tuple(str(value).casefold() for value in raw_capabilities) if isinstance(raw_capabilities, list) else ()
            base_name = str(model_info.get("general.base_model.0.name", ""))
            evidence = list(tags)
            if base_name:
                evidence.append(base_name)

            normalized_evidence = " ".join(evidence).casefold()
            capabilities = []
            capability_evidence = []
            if "code" in tags or "coder" in normalized_evidence:
                capabilities.append("coding")
                capability_evidence.append("Ollama model tags or base-model metadata identify code training")
            if "vision" in normalized_evidence:
                capabilities.append("vision")
                capability_evidence.append("Ollama model metadata identifies vision")
            if "embedding" in normalized_evidence:
                capabilities.append("embeddings")
                capability_evidence.append("Ollama model metadata identifies embeddings")

            loaded_info = running.get(name, {})
            context_length = _first_integer(
                model_info,
                lambda key: key.endswith(".context_length"),
            )
            parameter_count = _optional_int(model_info.get("general.parameter_count"))
            records.append(ModelRecord(
                name=name,
                digest=str(item.get("digest", "")),
                size_bytes=_optional_int(item.get("size")) or 0,
                modified_at=str(item.get("modified_at", "")),
                family=str(details.get("family", "")),
                parameter_count=parameter_count,
                context_length=context_length,
                quantization=str(details.get("quantization_level", "")),
                tags=tags,
                capabilities=tuple(capabilities),
                capability_evidence=tuple(capability_evidence),
                ollama_capabilities=ollama_capabilities,
                loaded=bool(loaded_info),
                vram_bytes=_optional_int(loaded_info.get("size_vram")),
            ))

        self.models = tuple(records)
        return self.models

    def get(self, name: str) -> ModelRecord | None:
        return next((model for model in self.models if model.name == name), None)


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _first_integer(mapping: dict[str, Any], predicate) -> int | None:
    for key, value in mapping.items():
        if predicate(str(key)):
            parsed = _optional_int(value)
            if parsed is not None:
                return parsed
    return None