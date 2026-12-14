from pathlib import Path
import shutil
import subprocess

import pytest

from src.infrastructure.ai.repository_workspace import (
    RepositoryWorkspace,
    WorkspaceConflict,
    WorkspaceError,
)


def create_workspace(tmp_path: Path) -> RepositoryWorkspace:
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "sample.py").write_text(
        "import json\n\nclass Sample:\n    def run(self):\n        return 'old'\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "other.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_sample.py").write_text("def test_ready():\n    assert True\n", encoding="utf-8")
    (tmp_path / "Daten").mkdir()
    (tmp_path / "Daten" / "private.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".env").write_text("secret=value", encoding="utf-8")
    return RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")


def test_index_excludes_private_data_and_finds_symbols(tmp_path):
    workspace = create_workspace(tmp_path)

    assert "src/sample.py" in workspace.find_files("sample")
    assert "Daten/private.json" not in workspace.list_files()
    assert ".env" not in workspace.list_files()
    symbols = workspace.python_symbols("src/sample.py")
    assert {symbol["name"] for symbol in symbols} >= {"Sample", "run", "json"}


def test_safe_read_rejects_private_paths_and_path_traversal(tmp_path):
    workspace = create_workspace(tmp_path)

    with pytest.raises(WorkspaceError):
        workspace.read_file("Daten/private.json")
    with pytest.raises(WorkspaceError):
        workspace.read_file("../outside.txt")
    with pytest.raises(WorkspaceError):
        workspace.read_file(".env")


def test_edit_is_reversible_and_creates_audit_record(tmp_path):
    workspace = create_workspace(tmp_path)

    diff = workspace.apply_text_edit("src/sample.py", "return 'old'", "return 'new'")

    assert "-        return 'old'" in diff
    assert "return 'new'" in workspace.read_file("src/sample.py")
    assert workspace.undo_last_edit() == "src/sample.py"
    assert "return 'old'" in workspace.read_file("src/sample.py")
    assert (tmp_path / "state" / "actions.jsonl").exists()


def test_edit_rejects_empty_source_and_undo_detects_later_changes(tmp_path):
    workspace = create_workspace(tmp_path)
    with pytest.raises(WorkspaceConflict):
        workspace.apply_text_edit("src/sample.py", "", "raise")

    workspace.apply_text_edit("src/sample.py", "return 'old'", "return 'new'")
    (tmp_path / "src" / "sample.py").write_text("external change", encoding="utf-8")
    with pytest.raises(WorkspaceConflict):
        workspace.undo_last_edit()


def test_multiple_edits_can_be_undone_in_reverse_order_after_restart(tmp_path):
    workspace = create_workspace(tmp_path)
    state_dir = tmp_path / "state"
    workspace.apply_text_edit("src/sample.py", "return 'old'", "return 'middle'")
    workspace.apply_text_edit("src/sample.py", "return 'middle'", "return 'new'")

    restarted_workspace = RepositoryWorkspace(tmp_path, state_dir=state_dir)
    restarted_workspace.undo_last_edit()
    assert "return 'middle'" in restarted_workspace.read_file("src/sample.py")
    restarted_workspace.undo_last_edit()

    assert "return 'old'" in restarted_workspace.read_file("src/sample.py")


def test_new_file_creation_is_non_overwriting_and_reversible_after_restart(tmp_path):
    workspace = create_workspace(tmp_path)
    state_dir = tmp_path / "state"

    diff = workspace.create_text_file("src/new_module.py", "VALUE = 42\n")

    assert "+VALUE = 42" in diff
    assert workspace.read_file("src/new_module.py") == "VALUE = 42\n"
    with pytest.raises(WorkspaceConflict):
        workspace.create_text_file("src/new_module.py", "VALUE = 0\n")
    RepositoryWorkspace(tmp_path, state_dir=state_dir).undo_last_edit()
    assert not (tmp_path / "src" / "new_module.py").exists()


def test_test_files_are_protected_from_edits_and_creation_by_default(tmp_path):
    workspace = create_workspace(tmp_path)
    test_file = "tests/test_sample.py"

    with pytest.raises(WorkspaceError, match="Test files are protected"):
        workspace.preview_text_edit(test_file, "assert True", "assert False")
    with pytest.raises(WorkspaceError, match="Test files are protected"):
        workspace.preview_create_file("tests/test_new_case.py", "def test_new(): pass\n")

    workspace.allow_test_edits = True
    assert "test_new_case.py" in workspace.preview_create_file("tests/test_new_case.py", "def test_new(): pass\n")


def test_explicit_file_scope_blocks_other_edits_and_new_files(tmp_path):
    workspace = create_workspace(tmp_path)
    workspace.allowed_edit_paths = {"src/sample.py"}

    with pytest.raises(WorkspaceError, match="Edit scope is limited"):
        workspace.preview_create_file("src/extra.py", "VALUE = 1\n")
    with pytest.raises(WorkspaceError, match="Edit scope is limited"):
        workspace.preview_text_edit("src/other.py", "VALUE = 1", "VALUE = 2")

    assert "return 'new'" in workspace.preview_text_edit(
        "src/sample.py",
        "return 'old'",
        "return 'new'",
    )


def test_search_returns_line_references(tmp_path):
    workspace = create_workspace(tmp_path)

    matches = workspace.search("return 'old'")

    assert [(match.path, match.line) for match in matches] == [("src/sample.py", 5)]


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is unavailable")
def test_git_status_redacts_private_paths_even_when_quoted(tmp_path):
    (tmp_path / "Daten").mkdir()
    (tmp_path / "Daten" / "private note.json").write_text("{}", encoding="utf-8")
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")

    status = workspace.git_status()

    assert "private note.json" not in status
    assert "<private path omitted>" in status


def test_multiline_edits_match_lf_model_output_and_preserve_windows_crlf(tmp_path):
    workspace = create_workspace(tmp_path)
    path = tmp_path / "src" / "sample.py"
    original = "class Sample:\r\n    def run(self):\r\n        return 'old'\r\n"
    path.write_bytes(original.encode("utf-8"))
    old_text = "class Sample:\n    def run(self):\n        return 'old'"
    new_text = "class Sample:\n    def run(self):\n        return 'new'"

    workspace.apply_text_edit("src/sample.py", old_text, new_text)

    updated = path.read_bytes().decode("utf-8")
    assert "return 'new'" in updated
    assert "\r\n" in updated
    assert "\n" not in updated.replace("\r\n", "")