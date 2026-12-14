"""Backward-compatible import shim; KI_Module.ki_manager owns the runtime."""

from KI_Module.ki_manager import (
    AIAnswer,
    KIManager,
    LocalAIManager,
    SYSTEM_PROMPT,
    classify_task,
    frage_ki,
    get_local_ai_manager,
    schaetze_schwierigkeit,
    waehle_modell,
)

__all__ = [
    "AIAnswer",
    "KIManager",
    "LocalAIManager",
    "SYSTEM_PROMPT",
    "classify_task",
    "frage_ki",
    "get_local_ai_manager",
    "schaetze_schwierigkeit",
    "waehle_modell",
]