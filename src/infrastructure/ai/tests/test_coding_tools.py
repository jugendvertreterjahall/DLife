from pathlib import Path

from src.infrastructure.ai.coding_tools import CodingToolbox
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace
from src.infrastructure.ai.tool_results import ToolErrorType, ToolStatus


def make_tools(tmp_path: Path, approval=None):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    return workspace, CodingToolbox(workspace, approval=approval)


def test_tool_schemas_are_typed_and_exclude_arbitrary_shell(tmp_path):
    _, tools = make_tools(tmp_path)

    names = {item["function"]["name"] for item in tools.schemas()}

    assert {
        "project_summary", "python_symbols", "run_tests", "create_directory",
        "create_file", "apply_text_edit", "verify_file", "verify_directory",
    } <= names
    assert "run_command" not in names


def test_tool_arguments_are_validated_and_safe_reads_work(tmp_path):
    _, tools = make_tools(tmp_path)

    symbols = tools.execute("python_symbols", {"relative_path": "src/app.py"})
    extra = tools.execute("read_file", {"relative_path": "src/app.py", "extra": True})
    wrong_type = tools.execute("python_symbols", {"relative_path": 4})

    assert symbols.success is True
    assert "value" in str(symbols.result)
    assert extra.error.type == ToolErrorType.INVALID_ARGUMENT.value
    assert wrong_type.error.type == ToolErrorType.INVALID_ARGUMENT.value


def test_edits_and_tests_require_explicit_approval(tmp_path):
    _, tools = make_tools(tmp_path)

    edit_result = tools.execute("apply_text_edit", {
        "path": "src/app.py", "old_text": "return 1", "new_text": "return 2",
    })
    test_result = tools.execute("run_tests", {"paths": ["tests/test_app.py"]})

    assert edit_result.status is ToolStatus.REJECTED
    assert test_result.status is ToolStatus.REJECTED


def test_approved_edit_receives_a_diff_before_mutation(tmp_path):
    approvals = []
    workspace, tools = make_tools(tmp_path, approval=lambda name, detail: approvals.append((name, detail)) or True)

    result = tools.execute("apply_text_edit", {
        "path": "src/app.py", "old_text": "return 1", "new_text": "return 2",
    })

    assert approvals[0][0] == "apply_text_edit"
    assert "-    return 1" in approvals[0][1]
    assert "return 2" in workspace.read_file("src/app.py")
    assert result.success is True
    assert result.result["undo_available"] is True
    assert result.status is ToolStatus.SUCCESS


def test_new_file_tool_requires_approval_and_records_creation(tmp_path):
    workspace, tools = make_tools(tmp_path, approval=lambda _name, _detail: True)

    result = tools.execute("create_file", {"path": "src/new.py", "content": "VALUE = 42\n"})

    assert result.success is True
    assert result.result["verification"]["content_matches"] is True
    assert workspace.read_file("src/new.py") == "VALUE = 42\n"
    assert tools.edited_paths == ["src/new.py"]


def test_missing_parent_is_recoverable_then_directory_file_and_readback_succeed(tmp_path):
    workspace, tools = make_tools(tmp_path, approval=lambda _name, _detail: True)

    first = tools.execute("create_file", {"path": "AgentTest/hello.txt", "content": "Hello from Jarvis"}, iteration=1)
    directory = tools.execute("create_directory", {"path": "AgentTest"}, iteration=2)
    created = tools.execute("create_file", {"path": "AgentTest/hello.txt", "content": "Hello from Jarvis"}, iteration=3)
    verified = tools.execute("verify_file", {
        "relative_path": "AgentTest/hello.txt",
        "expected_content": "Hello from Jarvis",
    }, iteration=4)

    assert first.status is ToolStatus.FAILED
    assert first.error.type == ToolErrorType.MISSING_PARENT.value
    assert first.error.recoverable is True
    assert first.error.suggested_action == "create_directory"
    assert directory.success is True
    assert created.success is True
    assert verified.success is True
    assert verified.result["exists"] is True
    assert verified.result["content_matches"] is True
    assert [item["iteration"] for item in tools.call_log] == [1, 2, 3, 4]


def test_identical_deterministic_failure_is_not_executed_twice(tmp_path):
    _, tools = make_tools(tmp_path, approval=lambda _name, _detail: True)
    arguments = {"path": "MissingDirectory/test.txt", "content": "x"}

    first = tools.execute("create_file", arguments, iteration=1)
    second = tools.execute("create_file", arguments, iteration=2)

    assert first.error.type == ToolErrorType.MISSING_PARENT.value
    assert second.error.type == ToolErrorType.DUPLICATE_ACTION.value
    assert second.error.recoverable is True
    assert len(tools.call_log) == 2
    assert tools.call_log[1]["iteration"] == 2


def test_successful_search_text_is_cached_and_bounded(tmp_path):
    workspace, tools = make_tools(tmp_path)
    original_search = workspace.search
    calls = []

    def counted_search(query, limit=200):
        calls.append(query)
        return original_search(query, limit=limit)

    workspace.search = counted_search
    arguments = {"query": "return 1"}

    first = tools.execute("search_text", arguments, iteration=1)
    replay = tools.execute("search_text", arguments, iteration=2)
    stopped = tools.execute("search_text", arguments, iteration=3)

    assert first.success is True
    assert replay.success is True
    assert replay.result["cached"] is True
    assert "without executing again" in replay.result["message"]
    assert stopped.error.type == ToolErrorType.DUPLICATE_ACTION.value
    assert calls == ["return 1"]


def test_successful_verify_file_is_cached_without_a_second_read(tmp_path):
    workspace, _ = make_tools(tmp_path)
    original_verify = workspace.verify_file
    calls = []

    def counted_verify(relative_path, expected_content=None):
        calls.append(relative_path)
        return original_verify(relative_path, expected_content)

    workspace.verify_file = counted_verify
    tools = CodingToolbox(workspace)
    arguments = {"relative_path": "src/app.py"}

    first = tools.execute("verify_file", arguments, iteration=1)
    replay = tools.execute("verify_file", arguments, iteration=2)

    assert first.result["exists"] is True
    assert replay.result["cached"] is True
    assert replay.result["original_result"]["exists"] is True
    assert calls == ["src/app.py"]


def test_successful_state_change_allows_a_recovery_retry(tmp_path):
    _, tools = make_tools(tmp_path, approval=lambda _name, _detail: True)
    arguments = {"path": "NewFolder/file.txt", "content": "ready"}

    failed = tools.execute("create_file", arguments)
    directory = tools.execute("create_directory", {"path": "NewFolder"})
    retried = tools.execute("create_file", arguments)

    assert failed.status is ToolStatus.FAILED
    assert directory.success is True
    assert retried.success is True
    assert retried.retry_number == 1