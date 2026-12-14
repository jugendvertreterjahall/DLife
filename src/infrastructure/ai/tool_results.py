from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

#: Höchstlänge eines Werkzeugergebnisses im Modellkontext. Größere Ergebnisse werden
#: in der Mitte gekürzt – Status und Fehler stehen vorn und bleiben immer erhalten.
MAX_ERGEBNIS_ZEICHEN = 12_000


class ToolStatus(str, Enum):
    STARTED = "started"
    SUCCESS = "success"
    FAILED = "failed"
    REJECTED = "rejected"
    TIMEOUT = "timeout"


class ToolErrorType(str, Enum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    NOT_FOUND = "NOT_FOUND"
    MISSING_PARENT = "MISSING_PARENT"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    ALREADY_EXISTS = "ALREADY_EXISTS"
    EXECUTION_ERROR = "EXECUTION_ERROR"
    TIMEOUT = "TIMEOUT"
    TOOL_UNAVAILABLE = "TOOL_UNAVAILABLE"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    DUPLICATE_ACTION = "DUPLICATE_ACTION"
    INVALID_TOOL_CALL = "INVALID_TOOL_CALL"
    NETWORK_ERROR = "NETWORK_ERROR"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


#: Fehlerarten, die das Modell durch einen geänderten Aufruf selbst beheben kann.
BEHEBBARE_FEHLER = frozenset({
    ToolErrorType.INVALID_ARGUMENT.value, ToolErrorType.NOT_FOUND.value, ToolErrorType.MISSING_PARENT.value,
    ToolErrorType.TOOL_UNAVAILABLE.value, ToolErrorType.INVALID_TOOL_CALL.value, ToolErrorType.TIMEOUT.value,
    ToolErrorType.DUPLICATE_ACTION.value, ToolErrorType.NETWORK_ERROR.value,
})


@dataclass(frozen=True, slots=True)
class ToolError:
    type: str
    message: str
    recoverable: bool
    suggested_action: str | None = None
    details: dict[str, Any] | None = None       # z. B. Validierungsprobleme und ein gültiger Beispielaufruf


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    success: bool
    status: ToolStatus
    tool: str
    arguments: dict[str, Any]
    result: Any = None
    error: ToolError | None = None
    duration_seconds: float = 0.0
    iteration: int = 0
    retry_number: int = 0
    hinweise: tuple[str, ...] = field(default_factory=tuple)   # z. B. Typumwandlungen, ignorierte Parameter

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["status"] = self.status.value
        result["hinweise"] = list(self.hinweise)
        return result

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False)

    def fuer_modell(self, max_zeichen: int = MAX_ERGEBNIS_ZEICHEN) -> str:
        """Kompakte Form für den Modellkontext: Status und Fehler zuerst, ein großes Ergebnis wird
        in der Mitte gekürzt. Bleibt immer gültiges JSON (nur der Ergebnisteil wird zu gekürztem Text)."""
        nutzlast: dict[str, Any] = {"success": self.success, "status": self.status.value, "tool": self.tool}
        if self.error is not None:
            nutzlast["error"] = {key: value for key, value in asdict(self.error).items() if value is not None}
        if self.hinweise:
            nutzlast["hinweise"] = list(self.hinweise)
        nutzlast["result"] = self.result
        text = json.dumps(nutzlast, ensure_ascii=False, default=str)
        if len(text) <= max_zeichen:
            return text
        roh = json.dumps(self.result, ensure_ascii=False, default=str)
        nutzlast["result"] = kuerzen(roh, max(400, max_zeichen - (len(text) - len(roh)) - 200))
        nutzlast["result_gekuerzt"] = True
        return json.dumps(nutzlast, ensure_ascii=False, default=str)


def kuerzen(text: str, max_zeichen: int = MAX_ERGEBNIS_ZEICHEN) -> str:
    """Kürzt in der Mitte und lässt Anfang (Status, Fehler) und Ende stehen."""
    if len(text) <= max_zeichen:
        return text
    kopf = int(max_zeichen * 0.8)
    fuss = max(0, max_zeichen - kopf - 60)
    return f"{text[:kopf]}\n…[gekürzt: {len(text) - kopf - fuss} Zeichen ausgelassen]…\n{text[len(text) - fuss:] if fuss else ''}"


def classify_tool_error(error: Exception) -> ToolError:
    from src.infrastructure.ai.repository_workspace import (
        MissingParentDirectory,
        WorkspaceConflict,
        WorkspaceError,
    )
    from src.infrastructure.ai.tool_validation import ToolArgumentError

    if isinstance(error, ToolArgumentError):
        return ToolError(ToolErrorType.INVALID_ARGUMENT.value, str(error), True, "korrigiere_argumente", error.details())
    if isinstance(error, MissingParentDirectory):
        return ToolError(ToolErrorType.MISSING_PARENT.value, str(error), True, "create_directory")
    if isinstance(error, FileNotFoundError):
        return ToolError(ToolErrorType.NOT_FOUND.value, str(error), True, "inspect_path_or_create_parent")
    if isinstance(error, PermissionError):
        return ToolError(ToolErrorType.PERMISSION_DENIED.value, str(error), False)
    if isinstance(error, FileExistsError):
        return ToolError(ToolErrorType.ALREADY_EXISTS.value, str(error), False, "verify_existing_path")
    if isinstance(error, WorkspaceConflict):
        return ToolError(ToolErrorType.VALIDATION_ERROR.value, str(error), False)
    if isinstance(error, (TypeError, ValueError)):
        # Ein Argument war für das Werkzeug unbrauchbar (z. B. ein gesperrter Pfad): mit anderen Argumenten lösbar.
        return ToolError(ToolErrorType.INVALID_ARGUMENT.value, str(error), True, "korrigiere_argumente")
    if isinstance(error, WorkspaceError):
        return ToolError(ToolErrorType.VALIDATION_ERROR.value, str(error), False)
    if isinstance(error, TimeoutError):
        return ToolError(ToolErrorType.TIMEOUT.value, str(error), True, "retry_once_after_state_check")
    if isinstance(error, (ConnectionError,)):
        return ToolError(ToolErrorType.NETWORK_ERROR.value, str(error), True, "spaeter_erneut_versuchen")
    if isinstance(error, OSError):
        return ToolError(ToolErrorType.EXECUTION_ERROR.value, str(error), False)
    return ToolError(ToolErrorType.UNKNOWN_ERROR.value, f"Interner Fehler im Werkzeug ({type(error).__name__}): {error}", False)
