import threading
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from KI_Module.ki_manager import LocalAIManager, SYSTEM_PROMPT
from src.infrastructure.ai.coding_orchestrator import CodingOrchestrator
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.system_context import build_system_prompt


def _schemas():
    return [
        {"type": "function", "function": {
            "name": "create_todo",
            "description": "Create one active ToDo",
            "parameters": {"type": "object", "properties": {"titel": {"type": "string"}}, "required": ["titel"]},
        }},
        {"type": "function", "function": {
            "name": "create_calendar_event",
            "description": "Create and verify a calendar event",
            "parameters": {"type": "object", "properties": {"titel": {"type": "string"}, "datum": {"type": "string"}}, "required": ["titel", "datum"]},
        }},
    ]


def test_system_prompt_includes_berlin_datetime_and_exact_schema_capabilities():
    now = datetime(2026, 10, 1, 9, 15, tzinfo=ZoneInfo("Europe/Berlin"))

    prompt = build_system_prompt(SYSTEM_PROMPT, _schemas(), now=now)

    assert "Donnerstag, 2026-10-01, 09:15" in prompt
    assert "Europe/Berlin" in prompt
    assert "create_todo: Create one active ToDo" in prompt
    assert "create_calendar_event: Create and verify a calendar event" in prompt
    assert "titel (erforderlich)" in prompt
    assert "delete_all_data" not in prompt
    examples = prompt.split("Beispiele für korrektes Verhalten:\n", 1)[1].splitlines()
    assert 3 <= len(examples) <= 5


def test_prompt_without_tools_tells_model_to_answer_directly():
    """Jarvis-Reparatur: Ohne Werkzeuge stand hier „Keine Aktionswerkzeuge … freigegeben“ zusammen mit
    „Nenne nur Fähigkeiten aus der folgenden Liste“ und „stelle genau eine kurze Rückfrage“. Live lehnte
    Jarvis daraufhin eine Lernaufgabe ab („keine freigegebenen Werkzeuge“)."""
    prompt = build_system_prompt(SYSTEM_PROMPT, [], now=datetime(2026, 10, 1, tzinfo=ZoneInfo("Europe/Berlin")))

    assert "Für diese Anfrage stehen keine Werkzeuge bereit" in prompt
    assert "Beantworte sie direkt und vollständig aus deinem Wissen" in prompt
    assert "Keine Aktionswerkzeuge sind für diese Anfrage freigegeben." not in prompt
    assert "Nenne nur Fähigkeiten aus der folgenden Liste" not in prompt
    assert "stelle genau eine kurze Rückfrage" not in prompt
    assert "create_todo:" not in prompt
    assert "create_calendar_event:" not in prompt
    # Die Schutzregeln gegen erfundene Aktionen und erfundene Fähigkeiten bleiben verbindlich:
    assert "Behaupte nicht, du hättest etwas in DLive gespeichert, angelegt oder gesucht." in prompt
    assert "Melde nichts als erledigt, was kein Werkzeug tatsächlich ausgeführt hat." in prompt
    assert "Behaupte keine Werkzeuge oder DLive-Funktionen, die unten nicht aufgeführt sind." in prompt


def test_local_ai_manager_sends_runtime_context_and_all_supplied_tools():
    captured = {}
    model = SimpleNamespace(name="fake", context_length=8192)

    class FakeClient:
        def chat(self, model_name, messages, **kwargs):
            captured["messages"] = messages
            captured["tools"] = kwargs["tools"]
            return {"message": {"content": "Ready", "tool_calls": []}}

    class FakeRegistry:
        models = (model,)

        def get(self, name):
            return model

    class FakeRouter:
        def route(self, role, effort, *, preferred_model=None):
            return SimpleNamespace(model="fake")

    manager = object.__new__(LocalAIManager)
    manager._lock = threading.RLock()
    manager.registry = FakeRegistry()
    manager.router = FakeRouter()
    manager.client = FakeClient()
    schemas = _schemas()

    manager.answer("Test", tools=schemas)

    system = captured["messages"][0]["content"]
    assert "Verbindlicher Zeitkontext" in system
    assert "Europe/Berlin" in system
    assert all(schema["function"]["name"] in system for schema in schemas)
    assert captured["tools"] == schemas


def test_coding_agent_prompt_includes_its_filtered_tool_schemas():
    schemas = [{"type": "function", "function": {
        "name": "search_text",
        "description": "Search safe text files",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    }}]
    captured = {}

    class FakeClient:
        def chat(self, model_name, messages, **kwargs):
            captured["messages"] = messages
            return {"message": {"content": "Inspected."}}

    class FakeToolbox:
        definitions = {"search_text": object()}
        edited_paths = []

        def schemas(self, *, read_only=False):
            return schemas

    orchestrator = CodingOrchestrator(FakeClient(), router=None)
    decision = SimpleNamespace(model="fake", role=SimpleNamespace(value="coding"))

    orchestrator._run_agent(
        decision=decision,
        task="Inspect files only",
        toolbox=FakeToolbox(),
        effort=EffortLevel.QUICK,
        read_only=True,
        cancel_event=threading.Event(),
        on_token=None,
        events=[],
        progress=None,
    )

    system = captured["messages"][0]["content"]
    assert "search_text: Search safe text files" in system
    assert "Europe/Berlin" in system