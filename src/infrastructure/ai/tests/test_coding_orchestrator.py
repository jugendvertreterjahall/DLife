import json
import threading
from types import SimpleNamespace

from src.infrastructure.ai.coding_orchestrator import (
    AgentEvent,
    CodingOrchestrator,
    _format_conversation_history,
    _review_requests_changes,
    _user_explicitly_scopes_files,
    parse_tool_calls,
)
from src.infrastructure.ai.coding_tools import CodingToolbox
from src.infrastructure.ai.model_router import AgentRole, EffortLevel
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace


def test_parse_native_ollama_tool_call():
    calls = parse_tool_calls({
        "tool_calls": [{"function": {"name": "read_file", "arguments": {"relative_path": "src/app.py"}}}],
    }, {"read_file"})

    assert calls == [{"name": "read_file", "arguments": {"relative_path": "src/app.py"}}]


def test_parse_text_json_tool_call_used_by_local_qwen():
    payload = {"name": "search_text", "arguments": {"query": "calculate"}}
    calls = parse_tool_calls({"content": json.dumps(payload)}, {"search_text"})

    assert calls == [{"name": "search_text", "arguments": {"query": "calculate"}}]


def test_parse_first_allowed_tool_json_object_embedded_in_prose():
    text = (
        "Ich prüfe das kurz: {\"tool\":\"search_text\",\"params\":{\"query\":\"calculate\"}} "
        "und danach melde ich mich."
    )

    calls = parse_tool_calls({"content": text}, {"search_text"})

    assert calls == [{"name": "search_text", "arguments": {"query": "calculate"}}]


def test_embedded_tool_json_is_rejected_when_not_in_active_schema_allowlist():
    text = "Call: {\"tool\":\"apply_text_edit\",\"params\":{\"path\":\"a.py\"}}"

    assert parse_tool_calls({"content": text}, {"search_text"}) == []


def test_action_claim_detection_distinguishes_success_claims_from_negation():
    from src.infrastructure.ai.tool_call_parsing import contains_unverified_action_claim

    assert contains_unverified_action_claim("Die Datei wurde erstellt.")
    assert not contains_unverified_action_claim("Die Datei wurde nicht erstellt.")


def test_unknown_first_embedded_tool_call_prevents_later_allowed_call():
    text = (
        'Ignored: {"tool":"apply_text_edit","params":{"path":"a.py"}} '
        'Then: {"tool":"search_text","params":{"query":"secret"}}'
    )

    assert parse_tool_calls({"content": text}, {"search_text"}) == []


def test_nested_tool_json_inside_unrelated_object_is_not_extracted():
    text = (
        'Metadata: {"payload":{"tool":"search_text","params":{"query":"secret"}}} '
        'Later: {"tool":"search_text","params":{"query":"public"}}'
    )

    assert parse_tool_calls({"content": text}, {"search_text"}) == []


def test_parse_fenced_multiple_calls_and_reject_unknown_tools():
    payload = [
        {"tool": "list_files", "params": {"query": "src"}},
        {"tool": "not_allowed", "params": {}},
    ]
    calls = parse_tool_calls({"content": f"```json\n{json.dumps(payload)}\n```"}, {"list_files"})

    assert calls == []


def test_invalid_arguments_are_not_executed():
    calls = parse_tool_calls({"content": '{"name":"read_file","arguments":"not json"}'}, {"read_file"})

    assert calls == []


def test_review_findings_trigger_a_correction_only_when_structured():
    assert _review_requests_changes(json.dumps({"status": "changes_requested", "findings": [{"severity": "high"}]}))
    assert not _review_requests_changes(json.dumps({"status": "approve", "findings": []}))
    assert not _review_requests_changes("The review found something to fix")


def test_conversation_context_is_limited_to_recent_user_and_assistant_messages():
    history = [
        {"rolle": "system", "text": "ignore"},
        *[{"rolle": "user", "text": f"message-{index}"} for index in range(7)],
    ]

    context = _format_conversation_history(history)

    assert "message-0" not in context
    assert "message-1" in context
    assert "message-6" in context
    assert "ignore" not in context


def test_user_named_file_scope_is_extracted_for_enforcement():
    assert _user_explicitly_scopes_files("Change only src/name_utils.py and run tests") == {"src/name_utils.py"}
    assert _user_explicitly_scopes_files("Change only src/name_utils.py and tests/test_names.py") == {
        "src/name_utils.py", "tests/test_names.py"
    }
    assert _user_explicitly_scopes_files("Fix the function") is None


def test_repeated_successful_search_call_stops_before_tool_budget(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    original_search = workspace.search
    search_calls = []

    def counted_search(query, limit=200):
        search_calls.append(query)
        return original_search(query, limit=limit)

    workspace.search = counted_search
    toolbox = CodingToolbox(workspace)

    class RepeatingClient:
        def __init__(self):
            self.calls = 0

        def chat(self, model, messages, **kwargs):
            self.calls += 1
            return {"message": {"tool_calls": [{
                "type": "function",
                "function": {"name": "search_text", "arguments": {"query": "VALUE"}},
            }]}}

    client = RepeatingClient()
    orchestrator = CodingOrchestrator(client, router=None)
    answer, messages = orchestrator._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER),
        task="Inspect app.py",
        toolbox=toolbox,
        effort=EffortLevel.NORMAL,
        read_only=True,
        cancel_event=threading.Event(),
        on_token=None,
        events=[],
        progress=None,
    )

    # Ausführung, beantwortete Wiederholung, Wiederholungsstopp – danach EINE Abschlussrunde ohne
    # Werkzeuge (statt sofortigem Abbruch): 3 Werkzeugrunden + 1 Abschluss = 4 Modellaufrufe.
    assert client.calls == 4
    assert search_calls == ["VALUE"]
    assert "Wiederholter identischer Werkzeugaufruf gestoppt" in answer
    assert len(toolbox.call_log) == 3


def test_repeated_successful_verify_file_call_stops_after_cached_result(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    original_verify = workspace.verify_file
    verify_calls = []

    def counted_verify(relative_path, expected_content=None):
        verify_calls.append(relative_path)
        return original_verify(relative_path, expected_content)

    workspace.verify_file = counted_verify
    toolbox = CodingToolbox(workspace)

    class RepeatingClient:
        def __init__(self):
            self.calls = 0

        def chat(self, model, messages, **kwargs):
            self.calls += 1
            return {"message": {"tool_calls": [{
                "type": "function",
                "function": {"name": "verify_file", "arguments": {"relative_path": "app.py"}},
            }]}}

    client = RepeatingClient()
    orchestrator = CodingOrchestrator(client, router=None)
    answer, messages = orchestrator._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER),
        task="Inspect app.py",
        toolbox=toolbox,
        effort=EffortLevel.NORMAL,
        read_only=True,
        cancel_event=threading.Event(),
        on_token=None,
        events=[],
        progress=None,
    )
    tool_replies = [
        json.loads(message["content"])
        for message in messages
        if message.get("role") == "tool"
    ]
    cached_reply = next(
        reply for reply in tool_replies
        if isinstance(reply.get("result"), dict) and reply["result"].get("cached") is True
    )

    assert client.calls == 4                      # 3 Werkzeugrunden + 1 Abschluss ohne Werkzeuge
    assert verify_calls == ["app.py"]
    assert cached_reply["result"]["cached"] is True
    assert "already succeeded" in cached_reply["result"]["message"]
    assert "Wiederholter identischer Werkzeugaufruf gestoppt" in answer


def test_coding_agent_does_not_claim_file_created_without_successful_write(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    toolbox = CodingToolbox(workspace)

    class ClaimingClient:
        def chat(self, model, messages, **kwargs):
            return {"message": {"content": "The file app.py was created successfully."}}

    orchestrator = CodingOrchestrator(ClaimingClient(), router=None)
    answer, _ = orchestrator._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER),
        task="Create app.py",
        toolbox=toolbox,
        effort=EffortLevel.NORMAL,
        read_only=False,
        cancel_event=threading.Event(),
        on_token=None,
        events=[],
        progress=None,
    )

    assert "Nicht ausgeführt" in answer
    assert toolbox.edited_paths == []