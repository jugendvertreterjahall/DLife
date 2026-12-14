from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import time
from threading import Event
from typing import Any, Callable

from src.infrastructure.ai.repository_workspace import RepositoryWorkspace, WorkspaceError
from src.infrastructure.ai.tool_results import (
    ToolError,
    ToolErrorType,
    ToolExecutionResult,
    ToolStatus,
    classify_tool_error,
)
from src.infrastructure.ai.tool_validation import PruefErgebnis, argumente_pruefen, beispielaufruf


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    required_approval: bool = False

    def ollama_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class CodingToolbox:
    """Validated repository tools; no arbitrary shell or filesystem access."""

    def __init__(
        self,
        workspace: RepositoryWorkspace,
        approval: Callable[[str, str], bool] | None = None,
        cancel_event: Event | None = None,
    ):
        self.workspace = workspace
        self.approval = approval
        self.cancel_event = cancel_event
        self.definitions = {
            definition.name: definition for definition in _tool_definitions()
        }
        self.edited_paths: list[str] = []
        self.edit_diffs: list[str] = []
        self.test_results: list[dict[str, Any]] = []
        self.call_log: list[dict[str, Any]] = []
        self._failed_actions: dict[str, tuple[str, int]] = {}
        self._action_attempts: dict[str, int] = {}
        self._successful_mutations: dict[str, ToolExecutionResult] = {}
        self._successful_reads: dict[tuple[int, str], ToolExecutionResult] = {}
        self._workspace_generation = 0
        self._identical_replays: dict[str, int] = {}
        self.max_identical_success_replays = 1
        self.max_identical_failure_retries = 1
        self._handlers = {
            "project_summary": lambda: self.workspace.project_summary(),
            "list_files": self._list_files,
            "search_text": self._search_text,
            "read_file": self.workspace.read_file,
            "python_symbols": self.workspace.python_symbols,
            "git_status": self.workspace.git_status,
            "git_diff": self.workspace.git_diff,
            "run_tests": self._run_tests,
            "create_directory": self._create_directory,
            "create_file": self._create_file,
            "apply_text_edit": self._apply_text_edit,
            "verify_file": self.workspace.verify_file,
            "verify_directory": self.workspace.verify_directory,
        }

    def schemas(self, *, read_only: bool = False) -> list[dict[str, Any]]:
        return [
            definition.ollama_schema()
            for definition in self.definitions.values()
            if not read_only or not definition.required_approval
        ]

    def execute(self, name: str, arguments: Any, *, iteration: int = 0) -> ToolExecutionResult:
        started = time.monotonic()
        tool_name = name.removeprefix("tool_")
        definition = self.definitions.get(tool_name)
        handler = self._handlers.get(tool_name)
        if definition is None or handler is None:
            verfuegbar = ", ".join(self.definitions)
            return self._finish(
                tool_name, arguments if isinstance(arguments, dict) else {}, None,
                ToolError(
                    ToolErrorType.TOOL_UNAVAILABLE.value,
                    f"Tool '{name}' is not available. Available tools: {verfuegbar}. "
                    "If the task does not need a tool, answer directly.",
                    True, "anderes_werkzeug_oder_direkt_antworten",
                ),
                started, iteration,
            )
        if not isinstance(arguments, dict):
            return self._finish(
                tool_name, {}, None,
                ToolError(ToolErrorType.INVALID_ARGUMENT.value,
                          f"Tool arguments must be a JSON object. Example: {beispielaufruf(tool_name, definition.parameters)}",
                          True, "korrigiere_argumente"),
                started, iteration,
            )
        retry_number = 0
        hinweise: tuple[str, ...] = ()
        # Fingerabdruck über die ROHEN Argumente: So wird auch ein identisch wiederholter,
        # ungültiger Aufruf als Wiederholung erkannt (vorher lief die Prüfung zuerst und
        # der Fehlschlag wurde nie vermerkt - das Modell konnte endlos dasselbe senden).
        action_fingerprint = _action_fingerprint(tool_name, arguments)
        try:
            previous_failure = self._failed_actions.get(action_fingerprint)
            if previous_failure is not None and previous_failure[0] == ToolErrorType.INVALID_ARGUMENT.value:
                return self._finish(tool_name, arguments, None, ToolError(
                    ToolErrorType.DUPLICATE_ACTION.value,
                    "Exactly these arguments were already rejected as invalid. Read the previous error message, "
                    "change the arguments as described there, or continue without this tool.",
                    True, "analyze_previous_error_and_change_action",
                    {"wiederholung": "fehler"},
                ), started, iteration, previous_failure[1])
            geprueft = self._validate_arguments(definition, arguments)
            hinweise = tuple(geprueft.hinweise)
            arguments = geprueft.argumente
            is_mutation = tool_name in {"create_directory", "create_file", "apply_text_edit"}
            cached_success = (
                self._successful_mutations.get(action_fingerprint)
                if is_mutation
                else self._successful_reads.get((self._workspace_generation, action_fingerprint))
            )
            if cached_success is not None:
                replay_count = self._identical_replays.get(action_fingerprint, 0) + 1
                self._identical_replays[action_fingerprint] = replay_count
                if replay_count > self.max_identical_success_replays:
                    # Kein Fehler des Werkzeugs: Das Ergebnis liegt bereits vor. Der Agent beendet daraufhin
                    # die Werkzeugnutzung und antwortet mit den vorhandenen Ergebnissen (statt „blocked“).
                    duplicate_error = ToolError(
                        ToolErrorType.DUPLICATE_ACTION.value,
                        "Identical successful action was requested repeatedly; stopped after returning the cached result once. "
                        "Use the result already shown above and continue with the next step or answer.",
                        True, "nutze_vorhandenes_ergebnis",
                        {"wiederholung": "erfolg"},
                    )
                    return self._finish(tool_name, arguments, None, duplicate_error, started, iteration, replay_count)
                cached_result = ToolExecutionResult(
                    success=True,
                    status=ToolStatus.SUCCESS,
                    tool=tool_name,
                    arguments=dict(arguments),
                    result={
                        "cached": True,
                        "message": "Identical call already succeeded; returned its cached result without executing again.",
                        "original_result": cached_success.result,
                    },
                    duration_seconds=0.0,
                    iteration=iteration,
                    retry_number=replay_count,
                    hinweise=hinweise,
                )
                self.call_log.append(cached_result.as_dict())
                self.workspace.record_tool_action(tool_name, "deduplicated")
                return cached_result
            retry_number = self._action_attempts.get(action_fingerprint, 0)
            if previous_failure is not None:
                previous_error, retries = previous_failure
                if retries >= self.max_identical_failure_retries:
                    duplicate_error = ToolError(
                        ToolErrorType.DUPLICATE_ACTION.value,
                        f"Identical action was already rejected after {previous_error}; inspect that error and choose a different action or verify state before retrying.",
                        True,
                        "analyze_previous_error_and_change_action",
                        {"wiederholung": "fehler"},
                    )
                    result = self._finish(tool_name, arguments, None, duplicate_error, started, iteration, retries)
                    return result
            if definition.required_approval and not self._approved(tool_name, arguments):
                rejected = ToolExecutionResult(
                    success=False,
                    status=ToolStatus.REJECTED,
                    tool=tool_name,
                    arguments=dict(arguments),
                    error=ToolError("USER_REJECTED", "Explicit user approval was declined", True),
                    duration_seconds=time.monotonic() - started,
                    iteration=iteration,
                    retry_number=retry_number,
                )
                self.call_log.append(rejected.as_dict())
                self.workspace.record_tool_action(tool_name, "denied")
                return rejected
            self._action_attempts[action_fingerprint] = retry_number + 1
            result = handler(**arguments)
            execution = ToolExecutionResult(
                success=True,
                status=ToolStatus.SUCCESS,
                tool=tool_name,
                arguments=dict(arguments),
                result=result,
                duration_seconds=time.monotonic() - started,
                iteration=iteration,
                retry_number=retry_number,
                hinweise=hinweise,
            )
            self.call_log.append(execution.as_dict())
            if tool_name in {"create_directory", "create_file", "apply_text_edit"}:
                self._successful_mutations[action_fingerprint] = execution
                self._workspace_generation += 1
                self._successful_reads.clear()
                self._failed_actions.clear()
            else:
                self._successful_reads[(self._workspace_generation, action_fingerprint)] = execution
            self.workspace.record_tool_action(tool_name, "completed")
            return execution
        except Exception as exc:
            error = classify_tool_error(exc)
            retry_number = self._action_attempts.get(action_fingerprint, 0)
            self._action_attempts[action_fingerprint] = retry_number + 1
            prior_count = self._failed_actions.get(action_fingerprint, (error.type, 0))[1]
            self._failed_actions[action_fingerprint] = (error.type, prior_count + 1)
            self.workspace.record_tool_action(tool_name, "error")
            return self._finish(tool_name, arguments, None, error, started, iteration, retry_number)

    def _finish(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        result: Any,
        error: ToolError,
        started: float,
        iteration: int,
        retry_number: int = 0,
    ) -> ToolExecutionResult:
        status = ToolStatus.TIMEOUT if error.type == ToolErrorType.TIMEOUT.value else ToolStatus.FAILED
        execution = ToolExecutionResult(
            success=False,
            status=status,
            tool=tool_name,
            arguments=dict(arguments),
            result=result,
            error=error,
            duration_seconds=time.monotonic() - started,
            iteration=iteration,
            retry_number=retry_number,
        )
        self.call_log.append(execution.as_dict())
        self.workspace.record_tool_action(tool_name, status.value)
        return execution

    def _approved(self, tool_name: str, arguments: dict[str, Any]) -> bool:
        if self.approval is None:
            return False
        detail = ""
        if tool_name == "apply_text_edit":
            try:
                detail = self.workspace.preview_text_edit(
                    arguments["path"], arguments["old_text"], arguments["new_text"]
                )
            except WorkspaceError as exc:
                raise ValueError(str(exc)) from exc
        elif tool_name == "create_file":
            detail = self.workspace.preview_create_file(arguments["path"], arguments["content"])
        elif tool_name == "create_directory":
            detail = f"Create directory {arguments['path']} (parents={arguments.get('create_parents', False)})"
        elif tool_name == "run_tests":
            detail = ", ".join(arguments.get("paths", [])) or "all discovered tests"
        return bool(self.approval(tool_name, detail))

    def _list_files(self, query: str = "", limit: int = 100) -> list[str]:
        return self.workspace.find_files(query, limit=max(1, min(limit, 500)))

    def _search_text(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        return [
            {"path": match.path, "line": match.line, "text": match.text}
            for match in self.workspace.search(query, limit=max(1, min(limit, 200)))
        ]

    def gespeichertes_ergebnis(self, tool_name: str, arguments: dict[str, Any]) -> Any | None:
        """Ergebnis eines identischen, bereits ERFOLGREICHEN, nicht schreibenden Aufrufs im UNVERÄNDERTEN
        Arbeitsstand – nur lesen, nichts ausführen (der Cache ist an ``_workspace_generation`` gebunden)."""
        treffer = self._successful_reads.get((self._workspace_generation, _action_fingerprint(tool_name, arguments)))
        return treffer.result if treffer is not None else None

    def _run_tests(self, paths: list[str] | None = None) -> dict[str, Any]:
        result = self.workspace.run_tests(paths=paths, cancel_event=self.cancel_event)
        test_result = {
            "command": list(result.command),
            "returncode": result.returncode,
            "duration_seconds": round(result.duration_seconds, 2),
            "output": result.output,
        }
        self.test_results.append(test_result)
        return test_result

    def _create_directory(self, path: str, create_parents: bool = False) -> dict[str, Any]:
        created = self.workspace.create_directory(path, create_parents=create_parents)
        verification = self.workspace.verify_directory(path)
        if not verification["exists"]:
            raise WorkspaceError("Directory was not present during post-action verification")
        return {"path": path, "created": str(created), "verification": verification}

    def _apply_text_edit(self, path: str, old_text: str, new_text: str) -> dict[str, str]:
        diff = self.workspace.apply_text_edit(path, old_text, new_text)
        verification = self.workspace.read_file(path)
        if _normalize_text(new_text) and _normalize_text(new_text) not in _normalize_text(verification):
            raise WorkspaceError("Edited text was not found during post-action verification")
        self.edited_paths.append(path)
        self.edit_diffs.append(diff)
        return {"path": path, "diff": diff, "verification": {"file_read_back": True, "replacement_present": True}, "undo_available": True}

    def _create_file(self, path: str, content: str) -> dict[str, str]:
        diff = self.workspace.create_text_file(path, content)
        verification = self.workspace.verify_file(path, expected_content=content)
        if not verification["exists"] or not verification["content_matches"]:
            raise WorkspaceError("Created file did not pass existence and exact-content verification")
        self.edited_paths.append(path)
        self.edit_diffs.append(diff)
        return {"path": path, "diff": diff, "verification": verification, "undo_available": True}

    @staticmethod
    def _validate_arguments(definition: ToolDefinition, arguments: dict[str, Any]) -> PruefErgebnis:
        """Prüft gegen das Schema, das auch das Modell sieht (siehe tool_validation)."""
        return argumente_pruefen(definition.name, definition.parameters, arguments)


def _format_result(result: Any) -> str:
    if isinstance(result, str):
        return result
    import json
    return json.dumps(result, ensure_ascii=False)


def _tool_definitions() -> tuple[ToolDefinition, ...]:
    object_schema = {"type": "object", "additionalProperties": False}
    pfad = {"type": "string", "description": "Path relative to the project root, e.g. src/app.py"}
    begriff = {"type": "string", "description": "Text to look for (case-insensitive)"}

    def grenze(standard: int, maximum: int) -> dict[str, Any]:
        return {"type": "integer", "description": f"Maximum number of results, 1-{maximum} (default {standard}); larger values are capped"}

    return (
        ToolDefinition("project_summary", "Summarize safe project structure, tests, docs, and redacted Git status. Takes no parameters.", {**object_schema, "properties": {}}),
        ToolDefinition("list_files", "List safe project files, optionally filtered by a path substring.", {**object_schema, "properties": {"query": {"type": "string", "description": "Optional substring of the file path"}, "limit": grenze(100, 500)}}),
        ToolDefinition("search_text", "Search safe text files and return path and line references.", {**object_schema, "properties": {"query": begriff, "limit": grenze(50, 200)}, "required": ["query"]}),
        ToolDefinition("read_file", "Read a safe UTF-8 project text file. Secrets, databases, user data, and generated files are blocked.", {**object_schema, "properties": {"relative_path": pfad}, "required": ["relative_path"]}),
        ToolDefinition("python_symbols", "Find Python classes, functions, and imports using the AST parser.", {**object_schema, "properties": {"relative_path": pfad}, "required": ["relative_path"]}),
        ToolDefinition("git_status", "Read branch and Git status with private paths redacted. Takes no parameters.", {**object_schema, "properties": {}}),
        ToolDefinition("git_diff", "Read the unstaged diff for one safe project file only.", {**object_schema, "properties": {"path": pfad}, "required": ["path"]}),
        ToolDefinition("run_tests", "Run discovered pytest files only; this requires user approval.", {**object_schema, "properties": {"paths": {"type": "array", "items": {"type": "string"}, "description": "Test files to run; empty = all discovered tests"}}}, required_approval=True),
        ToolDefinition("create_directory", "Create a new safe project directory. The parent must exist unless create_parents is true; verifies the directory after creation and requires approval.", {**object_schema, "properties": {"path": pfad, "create_parents": {"type": "boolean", "description": "Also create missing parent directories"}}, "required": ["path"]}, required_approval=True),
        ToolDefinition("create_file", "Create a new UTF-8 file without overwriting. Its parent directory must already exist; on MISSING_PARENT create that directory, then retry once. Creation is verified from disk.", {**object_schema, "properties": {"path": pfad, "content": {"type": "string", "description": "Complete file content"}}, "required": ["path", "content"]}, required_approval=True),
        ToolDefinition("apply_text_edit", "Apply one exact, reversible source replacement after showing its diff; this requires user approval.", {**object_schema, "properties": {"path": pfad, "old_text": {"type": "string", "description": "Exact existing text, unique in the file"}, "new_text": {"type": "string", "description": "Replacement text"}}, "required": ["path", "old_text", "new_text"]}, required_approval=True),
        ToolDefinition("verify_file", "Read a safe file from disk and verify existence and optional exact content. This is an observation, not a mutation.", {**object_schema, "properties": {"relative_path": pfad, "expected_content": {"type": "string", "description": "Optional exact content to compare"}}, "required": ["relative_path"]}),
        ToolDefinition("verify_directory", "Check whether a safe project directory actually exists on disk.", {**object_schema, "properties": {"relative_path": pfad}, "required": ["relative_path"]}),
    )


def _action_fingerprint(tool_name: str, arguments: dict[str, Any]) -> str:
    normalized = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(f"{tool_name}\0{normalized}".encode("utf-8")).hexdigest()


def _normalize_text(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")