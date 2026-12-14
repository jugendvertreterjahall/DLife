from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Any

from config.settings import DATA_PFAD


IGNORED_DIRECTORIES = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "Daten", "data",
    "Backups", "Screenshots",
}
SENSITIVE_NAMES = {".env", ".env.local", ".env.production", "credentials.json", "secrets.json"}
SENSITIVE_SUFFIXES = {".pyc", ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12", ".pfx"}
IGNORED_DIRECTORIES_CASEFOLD = {name.casefold() for name in IGNORED_DIRECTORIES}
MAX_READ_BYTES = 512_000


class WorkspaceError(RuntimeError):
    pass


class WorkspaceConflict(WorkspaceError):
    pass


class MissingParentDirectory(WorkspaceError):
    pass


@dataclass(frozen=True, slots=True)
class SearchMatch:
    path: str
    line: int
    text: str


@dataclass(frozen=True, slots=True)
class TestRun:
    command: tuple[str, ...]
    returncode: int
    output: str
    duration_seconds: float


class RepositoryWorkspace:
    """Repository inspection and guarded, reversible operations for one project."""

    def __init__(self, root: Path, state_dir: Path | None = None):
        self.root = root.expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise WorkspaceError(f"Workspace is not a directory: {self.root}")
        root_id = hashlib.sha256(str(self.root).encode("utf-8")).hexdigest()[:16]
        default_state_dir = DATA_PFAD / "Jarvis_Ordner" / "coding_agent" / root_id
        self.state_dir = (state_dir or default_state_dir).resolve()
        self._owned_paths: set[str] = set()
        self._edit_history: list[dict[str, Any]] = []
        self._load_edit_history()
        self.allow_test_edits = False
        self.allowed_edit_paths: set[str] | None = None

    def _safe_path(self, relative_path: str | Path) -> Path:
        supplied = Path(relative_path)
        if supplied.is_absolute():
            raise WorkspaceError("Absolute paths are not allowed")
        resolved = (self.root / supplied).resolve(strict=False)
        if not resolved.is_relative_to(self.root):
            raise WorkspaceError("Path escapes the selected project")
        relative = resolved.relative_to(self.root)
        if any(part.casefold() in IGNORED_DIRECTORIES_CASEFOLD for part in relative.parts):
            raise WorkspaceError("Access to private, generated, or dependency directories is blocked")
        if relative.name.casefold() in SENSITIVE_NAMES or relative.suffix.casefold() in SENSITIVE_SUFFIXES:
            raise WorkspaceError("Access to secret or binary data files is blocked")
        if relative.name.casefold().startswith(".env"):
            raise WorkspaceError("Environment files are blocked")
        return resolved

    def _safe_edit_path(self, relative_path: str) -> Path:
        path = self._safe_path(relative_path)
        relative = path.relative_to(self.root)
        if self.allowed_edit_paths is not None:
            allowed = {item.casefold() for item in self.allowed_edit_paths}
            if relative.as_posix().casefold() not in allowed:
                raise WorkspaceError("Edit scope is limited to the files explicitly named by the user")
        is_test = any(part.casefold() in {"test", "tests"} for part in relative.parts[:-1])
        is_test = is_test or relative.name.casefold().startswith("test_") or ".test." in relative.name.casefold()
        if is_test and not self.allow_test_edits:
            raise WorkspaceError("Test files are protected unless the user explicitly asks to change tests")
        return path

    def list_files(self, limit: int = 20_000) -> list[str]:
        paths: list[str] = []
        for current, directories, filenames in os.walk(self.root):
            directories[:] = sorted(
                name for name in directories
                if name.casefold() not in IGNORED_DIRECTORIES_CASEFOLD
            )
            current_path = Path(current)
            for filename in sorted(filenames):
                candidate = current_path / filename
                try:
                    relative = candidate.relative_to(self.root).as_posix()
                    self._safe_path(relative)
                except (ValueError, WorkspaceError):
                    continue
                if candidate.is_file():
                    paths.append(relative)
                    if len(paths) >= limit:
                        return paths
        return paths

    def find_files(self, query: str, limit: int = 50) -> list[str]:
        term = query.casefold().strip()
        files = self.list_files()
        if not term:
            return files[:limit]
        return [path for path in files if term in path.casefold()][:limit]

    def read_file(self, relative_path: str, max_bytes: int = MAX_READ_BYTES) -> str:
        path = self._safe_path(relative_path)
        if not path.is_file():
            raise WorkspaceError(f"File does not exist: {relative_path}")
        if path.stat().st_size > max_bytes:
            raise WorkspaceError(f"File exceeds the {max_bytes}-byte read limit")
        try:
            return path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceError("Only UTF-8 text files can be read") from exc

    def search(self, query: str, limit: int = 100) -> list[SearchMatch]:
        term = query.casefold()
        if not term:
            raise ValueError("Search query must not be empty")
        matches: list[SearchMatch] = []
        for relative in self.list_files():
            try:
                content = self.read_file(relative)
            except (WorkspaceError, OSError):
                continue
            for line_number, line in enumerate(content.splitlines(), start=1):
                if term in line.casefold():
                    matches.append(SearchMatch(relative, line_number, line[:500]))
                    if len(matches) >= limit:
                        return matches
        return matches

    def python_symbols(self, relative_path: str) -> list[dict[str, Any]]:
        source = self.read_file(relative_path)
        try:
            tree = ast.parse(source, filename=relative_path)
        except SyntaxError as exc:
            return [{"kind": "syntax_error", "name": exc.msg, "line": exc.lineno}]

        results: list[dict[str, Any]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                results.append({
                    "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    "name": node.name,
                    "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                })
            elif isinstance(node, ast.Import):
                results.extend({"kind": "import", "name": alias.name, "line": node.lineno} for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                results.append({
                    "kind": "import_from",
                    "name": node.module or "",
                    "line": node.lineno,
                })
        return sorted(results, key=lambda item: (item["line"], item["kind"], item["name"]))

    def test_files(self) -> list[str]:
        return [path for path in self.list_files() if Path(path).name.startswith("test_") and path.endswith(".py")]

    @property
    def can_undo(self) -> bool:
        return bool(self._edit_history)

    @property
    def last_edit_path(self) -> str | None:
        return self._edit_history[-1]["path"] if self._edit_history else None

    def record_tool_action(self, tool_name: str, status: str) -> None:
        self._audit({"action": "tool", "tool": tool_name, "status": status})

    def project_summary(self) -> dict[str, Any]:
        files = self.list_files()
        extension_counts: dict[str, int] = {}
        for relative in files:
            suffix = Path(relative).suffix.casefold() or "[no extension]"
            extension_counts[suffix] = extension_counts.get(suffix, 0) + 1
        return {
            "root_name": self.root.name,
            "file_count": len(files),
            "languages_by_extension": dict(sorted(extension_counts.items())),
            "test_files": self.test_files()[:200],
            "documentation_files": [
                path for path in files
                if Path(path).name.casefold().startswith(("readme", "contributing", "agents"))
                or Path(path).suffix.casefold() in {".md", ".rst"}
            ][:100],
            "git_status": self.git_status(),
        }

    def git_status(self) -> str:
        if shutil.which("git") is None:
            return "Git executable is not available."
        try:
            branch = self._run_git(["branch", "--show-current"]).stdout.strip()
            result = self._run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all"])
        except WorkspaceError as exc:
            return str(exc)
        safe_lines = [f"## {branch or '(detached HEAD)'}"]
        entries = result.stdout.split("\0")
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                continue
            status = entry[:2]
            changed_paths = [entry[3:]]
            if "R" in status or "C" in status:
                if index < len(entries):
                    changed_paths.append(entries[index])
                    index += 1
            display_path = changed_paths[0] if all(self._is_safe_status_path(path) for path in changed_paths) else "<private path omitted>"
            safe_lines.append(f"{status} {display_path}")
        return "\n".join(safe_lines)

    def _is_safe_status_path(self, path: str) -> bool:
        try:
            self._safe_path(path)
            return True
        except WorkspaceError:
            return False

    def git_diff(self, path: str | None = None) -> str:
        if not path:
            raise WorkspaceError("A specific safe project path is required for Git diff")
        self._safe_path(path)
        args = ["diff", "HEAD", "--", path]
        return self._run_git(args).stdout

    def preview_text_edit(self, relative_path: str, old_text: str, new_text: str) -> str:
        path = self._safe_edit_path(relative_path)
        if not path.is_file():
            raise WorkspaceError("Edits may only modify existing files")
        if self._has_foreign_changes(relative_path):
            raise WorkspaceConflict(f"Refusing to modify a file with existing user changes: {relative_path}")
        original = self.read_file(relative_path)
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise WorkspaceError("Expected and replacement text must be strings")
        newline = _dominant_newline(original)
        normalized_old = _normalize_newlines(old_text, newline)
        normalized_new = _normalize_newlines(new_text, newline)
        if not normalized_old or original.count(normalized_old) != 1:
            raise WorkspaceConflict("Expected source text must occur exactly once in the current file")
        updated = original.replace(normalized_old, normalized_new, 1)
        return "".join(difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{relative_path}",
            tofile=f"b/{relative_path}",
        ))

    def _run_git(self, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                ["git", *arguments],
                cwd=self.root,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorkspaceError(f"Git operation failed: {exc}") from exc
        if result.returncode and "not a git repository" in result.stderr.casefold():
            raise WorkspaceError("Selected project is not a Git repository")
        return result

    def _has_foreign_changes(self, relative_path: str) -> bool:
        if relative_path in self._owned_paths:
            return False
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all", "--", relative_path],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            shell=False,
        )
        if result.returncode and "not a git repository" in result.stderr.casefold():
            return False
        return bool(result.stdout.strip())

    def apply_text_edit(self, relative_path: str, old_text: str, new_text: str) -> str:
        path = self._safe_path(relative_path)
        diff = self.preview_text_edit(relative_path, old_text, new_text)
        original = self.read_file(relative_path)
        newline = _dominant_newline(original)
        updated = original.replace(
            _normalize_newlines(old_text, newline),
            _normalize_newlines(new_text, newline),
            1,
        )

        self.state_dir.mkdir(parents=True, exist_ok=True)
        backup_dir = self.state_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        action_id = uuid.uuid4().hex
        backup_path = backup_dir / f"{action_id}.bak"
        backup_path.write_bytes(original.encode("utf-8"))
        self._atomic_write(path, updated.encode("utf-8"))
        self._owned_paths.add(relative_path)
        action = {
            "id": action_id,
            "path": relative_path,
            "backup": str(backup_path),
            "after_sha256": hashlib.sha256(updated.encode("utf-8")).hexdigest(),
        }
        self._edit_history.append(action)
        self._audit({"action": "edit", **action})
        return diff

    def create_text_file(self, relative_path: str, content: str) -> str:
        diff = self.preview_create_file(relative_path, content)
        path = self._safe_path(relative_path)
        encoded = content.encode("utf-8")
        action_id = uuid.uuid4().hex
        if not path.parent.is_dir():
            raise MissingParentDirectory("Parent directory must exist; create it with create_directory first")
        try:
            with path.open("xb") as new_file:
                new_file.write(encoded)
        except FileExistsError as exc:
            raise WorkspaceConflict(f"Refusing to overwrite an existing file: {relative_path}") from exc

        action = {
            "id": action_id,
            "path": relative_path,
            "operation": "create",
            "backup": "",
            "after_sha256": hashlib.sha256(encoded).hexdigest(),
        }
        self._edit_history.append(action)
        self._owned_paths.add(relative_path)
        self._audit({"action": "create_file", **action})
        return diff

    def create_directory(self, relative_path: str, *, create_parents: bool = False) -> Path:
        path = self._safe_path(relative_path)
        if path.exists():
            if path.is_dir():
                return path
            raise WorkspaceConflict(f"A file already exists at the requested directory path: {relative_path}")
        if not create_parents and not path.parent.is_dir():
            raise MissingParentDirectory("Parent directory must exist or create_parents must be enabled")
        try:
            path.mkdir(parents=create_parents, exist_ok=False)
        except FileExistsError:
            if path.is_dir():
                return path
            raise WorkspaceConflict(f"A file already exists at the requested directory path: {relative_path}")
        self._audit({"action": "create_directory", "path": relative_path})
        if not path.is_dir():
            raise WorkspaceError("Directory creation returned but the directory is not present on disk")
        return path

    def verify_file(self, relative_path: str, expected_content: str | None = None) -> dict[str, Any]:
        path = self._safe_path(relative_path)
        exists = path.is_file()
        if not exists:
            return {"exists": False, "content_matches": False, "path": relative_path}
        content = self.read_file(relative_path)
        matches = expected_content is None or content == expected_content
        return {
            "exists": True,
            "content_matches": matches,
            "path": relative_path,
            "size_bytes": path.stat().st_size,
            "content": content if expected_content is None else None,
        }

    def verify_directory(self, relative_path: str) -> dict[str, Any]:
        path = self._safe_path(relative_path)
        return {"exists": path.is_dir(), "path": relative_path}

    def preview_create_file(self, relative_path: str, content: str) -> str:
        path = self._safe_edit_path(relative_path)
        if path.exists():
            raise WorkspaceConflict(f"Refusing to overwrite an existing file: {relative_path}")
        if not path.parent.is_dir():
            raise MissingParentDirectory("Parent directory must exist; create it with create_directory first")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_READ_BYTES:
            raise WorkspaceError(f"New file content exceeds the {MAX_READ_BYTES}-byte limit")
        if self._has_foreign_changes(relative_path):
            raise WorkspaceConflict(f"Refusing to create a file with existing user changes: {relative_path}")
        return "".join(difflib.unified_diff(
            [],
            content.splitlines(keepends=True),
            fromfile="/dev/null",
            tofile=f"b/{relative_path}",
        ))

    def undo_last_edit(self) -> str:
        if not self._edit_history:
            raise WorkspaceError("There is no edit from this session to undo")
        action = self._edit_history[-1]
        path = self._safe_path(action["path"])
        current = path.read_bytes()
        digest = hashlib.sha256(current).hexdigest()
        if digest != action["after_sha256"]:
            raise WorkspaceConflict("File changed after the agent edit; refusing to overwrite it")
        if action.get("operation") == "create":
            path.unlink()
        else:
            original = Path(action["backup"]).read_bytes()
            self._atomic_write(path, original)
        self._edit_history.pop()
        if not any(item["path"] == action["path"] for item in self._edit_history):
            self._owned_paths.discard(action["path"])
        self._audit({"action": "undo", "path": action["path"], "id": action["id"]})
        return action["path"]

    def _load_edit_history(self) -> None:
        journal = self.state_dir / "actions.jsonl"
        try:
            entries = journal.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        backup_root = (self.state_dir / "backups").resolve()
        history: list[dict[str, Any]] = []
        for line in entries:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            action_id = entry.get("id")
            if entry.get("action") == "undo":
                history = [item for item in history if item.get("id") != action_id]
            elif entry.get("action") in {"edit", "create_file"}:
                operation = "create" if entry.get("action") == "create_file" else "edit"
                backup = Path(str(entry.get("backup", ""))).resolve() if operation == "edit" else None
                if operation == "edit" and (backup is None or not backup.is_relative_to(backup_root)):
                    continue
                action = {
                    "id": action_id,
                    "path": entry.get("path"),
                    "operation": operation,
                    "backup": str(backup or ""),
                    "after_sha256": entry.get("after_sha256"),
                }
                if isinstance(action["path"], str) and isinstance(action["after_sha256"], str):
                    history.append(action)

        latest_by_path = {action["path"]: action for action in history}
        valid_paths = set()
        for relative_path, action in latest_by_path.items():
            try:
                target = self._safe_path(relative_path)
                if hashlib.sha256(target.read_bytes()).hexdigest() == action["after_sha256"]:
                    valid_paths.add(relative_path)
            except (OSError, TypeError, WorkspaceError):
                continue
        self._edit_history = [action for action in history if action["path"] in valid_paths]
        self._owned_paths.update(valid_paths)

    def run_tests(
        self,
        paths: list[str] | None = None,
        timeout: int = 300,
        cancel_event: Event | None = None,
    ) -> TestRun:
        allowed = set(self.test_files())
        selected = paths or sorted(allowed)
        if not selected:
            raise WorkspaceError("No pytest test files were found in this project")
        for relative in selected:
            self._safe_path(relative)
            if relative not in allowed and not (relative in {"tests", "test"} and (self.root / relative).is_dir()):
                raise WorkspaceError(f"Only discovered test files or test directories may be executed: {relative}")
        command = [sys.executable, "-m", "pytest", "-q", *selected]
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                command,
                cwd=self.root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
            )
            deadline = started + max(1, min(timeout, 600))
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    process.terminate()
                    try:
                        output, _ = process.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        output, _ = process.communicate()
                    run = TestRun(tuple(command), 130, output[-20_000:], time.monotonic() - started)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.kill()
                    output, _ = process.communicate()
                    run = TestRun(tuple(command), 124, output[-20_000:], time.monotonic() - started)
                    break
                try:
                    output, _ = process.communicate(timeout=min(0.2, remaining))
                    run = TestRun(tuple(command), process.returncode, output[-20_000:], time.monotonic() - started)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except OSError as exc:
            run = TestRun(tuple(command), 127, str(exc), time.monotonic() - started)
        self._audit({
            "action": "run_tests",
            "paths": selected,
            "returncode": run.returncode,
            "duration_seconds": round(run.duration_seconds, 3),
        })
        return run

    def _audit(self, record: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(), **record}
        with (self.state_dir / "actions.jsonl").open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _atomic_write(path: Path, content: bytes) -> None:
        handle, temporary_name = tempfile.mkstemp(prefix=f"{path.name}.", dir=path.parent)
        try:
            with os.fdopen(handle, "wb") as temporary:
                temporary.write(content)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_name, path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def _dominant_newline(content: str) -> str:
    return "\r\n" if "\r\n" in content else "\n"


def _normalize_newlines(content: str, newline: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)