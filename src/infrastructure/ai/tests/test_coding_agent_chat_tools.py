import queue
import json
import sqlite3
import threading
from types import SimpleNamespace

from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.todo_service import ToDoService
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.database.repository import DatabaseManager
from src.infrastructure.ai.model_router import EffortLevel


class FakeRuntime:
    def __init__(self):
        self.histories = []

    def answer(self, question, **kwargs):
        self.histories.append(kwargs)
        if len(self.histories) == 1:
            call = {"id": "call-1", "type": "function", "function": {
                "name": "create_todo", "arguments": {"titel": "Wird nicht angelegt"},
            }}
            assistant_message = {"role": "assistant", "content": "", "tool_calls": [call]}
            return SimpleNamespace(
                text="", model="fake", tool_calls=(call,), assistant_message=assistant_message,
            )
        return SimpleNamespace(
            text="Ich konnte das ToDo nicht anlegen.", model="fake", tool_calls=(), assistant_message=None,
        )


def test_failed_tool_result_is_returned_to_model_and_chat_is_blocked():
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = FakeRuntime()
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}

    def executor(tool_name, arguments):
        return {
            "success": False,
            "status": "failed",
            "tool": tool_name,
            "arguments": arguments,
            "result": None,
            "error": {"type": "PERMISSION_DENIED", "message": "Database is read-only", "recoverable": False},
        }

    executor.tool_schemas = [{"type": "function", "function": {"name": "create_todo"}}]
    session._run_chat("Create a ToDo", EffortLevel.NORMAL, "fake", [], executor, threading.Event())

    messages = []
    while not session.messages.empty():
        messages.append(session.messages.get_nowait())
    completed = next(message.payload for message in messages if message.kind == "chat_completed")
    second_history = session.runtime.histories[1]["history"]
    tool_reply = next(message for message in second_history if message.get("role") == "tool")

    assert session.runtime.histories[0]["tools"] == executor.tool_schemas
    assert '"message": "Database is read-only"' in tool_reply["content"]
    assert completed["status"] == "blocked"
    assert "nicht als erledigt gewertet" in completed["answer"]


def test_later_unrelated_success_does_not_erase_tool_failure():
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}

    failed_call = {"id": "call-1", "function": {"name": "create_todo", "arguments": {"titel": "Aufgabe"}}}
    successful_call = {"id": "call-2", "function": {"name": "search_todos", "arguments": {"query": "Aufgabe"}}}

    class TwoCallRuntime:
        def __init__(self):
            self.count = 0

        def answer(self, question, **kwargs):
            self.count += 1
            if self.count == 1:
                calls = [failed_call, successful_call]
                return SimpleNamespace(text="", model="fake", tool_calls=tuple(calls), assistant_message={
                    "role": "assistant", "content": "", "tool_calls": calls,
                })
            return SimpleNamespace(text="Alles erledigt.", model="fake", tool_calls=(), assistant_message=None)

    session.runtime = TwoCallRuntime()

    def executor(tool_name, arguments):
        if tool_name == "create_todo":
            return {"success": False, "status": "failed", "error": {"type": "EXECUTION_ERROR", "message": "write failed"}}
        return {"success": True, "status": "success", "result": "No matching ToDos found.", "error": None}

    executor.tool_schemas = [
        {"type": "function", "function": {"name": "create_todo"}},
        {"type": "function", "function": {"name": "search_todos"}},
    ]
    session._run_chat("Create the ToDo", EffortLevel.NORMAL, "fake", [], executor, threading.Event())

    messages = []
    while not session.messages.empty():
        messages.append(session.messages.get_nowait())
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    # Jarvis-Reparatur (Statusregeln): Ein nicht behobener Schreibfehler heißt „Aufgabe nicht erfüllt“
    # = failed. „blocked“ bleibt Berechtigungs-/Richtlinienfällen vorbehalten (siehe erster Test).
    assert completed["status"] == "failed"
    assert completed["errors"][0]["message"] == "write failed"
    assert "Alles erledigt" not in completed["answer"]


def test_malformed_native_tool_call_does_not_complete_chat():
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}

    class MalformedRuntime:
        def answer(self, question, **kwargs):
            return SimpleNamespace(text="", model="fake", tool_calls=({"function": {"arguments": "not-json"}},))

    session.runtime = MalformedRuntime()
    session._run_chat("Create a ToDo", EffortLevel.NORMAL, "fake", [], lambda *_: None, threading.Event())

    messages = []
    while not session.messages.empty():
        messages.append(session.messages.get_nowait())
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert completed["status"] == "blocked"
    assert completed["errors"][0]["type"] == "INVALID_TOOL_CALL"


def test_tool_json_in_prose_executes_when_tool_is_allowed():
    runtime = FakeRuntime()
    runtime.answer = lambda question, **kwargs: SimpleNamespace(
        text='Ich lege es an: {"tool":"create_todo","params":{"titel":"Aus JSON ausgeführt"}} Fertig.',
        model="fake", tool_calls=(), assistant_message=None,
    )
    executed = []
    def executor(name, arguments):
        executed.append((name, arguments))
        return {"success": True, "status": "success", "result": "Created 1 ToDo(s): Aus JSON ausgeführt (ID: test-1)", "error": None}
    executor.tool_schemas = DLiveInternalTools().tool_schemas_for_request("Erstelle mir ein Todo")

    messages = _run_chat("Erstelle mir ein Todo", runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert executed == [("create_todo", {"titel": "Aus JSON ausgeführt"})]
    assert completed["status"] == "completed"
    assert "Aus JSON ausgeführt" in completed["answer"]


def test_tool_json_in_prose_is_blocked_when_tool_is_not_allowed():
    runtime = FakeRuntime()
    runtime.answer = lambda question, **kwargs: SimpleNamespace(
        text='Vielleicht: {"tool":"create_todo","params":{"titel":"Nicht erlaubt"}}',
        model="fake", tool_calls=(), assistant_message=None,
    )
    executed = []
    executor = lambda name, arguments: executed.append((name, arguments))
    executor.tool_schemas = []

    messages = _run_chat("moin", runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert executed == []
    assert completed["status"] == "blocked"
    assert completed["errors"][0]["type"] == "ACTION_NOT_EXECUTED"


def test_unverified_todo_success_claim_without_tool_is_not_shown_as_success():
    runtime = FakeRuntime()
    runtime.answer = lambda question, **kwargs: SimpleNamespace(
        text="Todo erstellt: Einkaufsliste",
        model="fake", tool_calls=(), assistant_message=None,
    )
    executor = lambda *_: None
    executor.tool_schemas = DLiveInternalTools().tool_schemas_for_request("Erstelle ein Todo")

    messages = _run_chat("Erstelle ein Todo", runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    # Nach EINER Korrekturrunde („rufe das Werkzeug auf oder sag ehrlich, dass es nicht geklappt hat“)
    # bleibt die unbelegte Behauptung bestehen → Aufgabe nicht erfüllt = failed (vorher: blocked).
    assert completed["status"] == "failed"
    assert completed["errors"][0]["type"] == "ACTION_NOT_EXECUTED"
    assert "Todo erstellt" not in completed["answer"]


def _run_chat(question, runtime, executor, history=None):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session._run_chat(question, EffortLevel.NORMAL, "fake", history or [], executor, threading.Event())
    messages = []
    while not session.messages.empty():
        messages.append(session.messages.get_nowait())
    return messages


def test_hi_and_moin_are_normal_chat_without_tool_calls():
    class GreetingRuntime:
        def __init__(self):
            self.calls = []

        def answer(self, question, **kwargs):
            self.calls.append((question, kwargs))
            return SimpleNamespace(text="Hallo!", model="fake", tool_calls=(), assistant_message=None)

    for greeting in (
        "hi", "moin", "moin jarvis ich bin erika", "du sollst nur mit mir reden",
        "bro bist du dumm", "was soll die scheiße", "erstelle kein todo",
    ):
        runtime = GreetingRuntime()
        executor = lambda *_: None
        executor.tool_schemas = DLiveInternalTools().tool_schemas_for_request(greeting)

        messages = _run_chat(greeting, runtime, executor, history=[{"role": "user", "content": "Lernplan erstellen"}])
        completed = next(message.payload for message in messages if message.kind == "chat_completed")

        assert executor.tool_schemas == []
        assert completed["status"] == "completed"
        assert completed["tool_calls"] == 0
        assert runtime.calls[0][1]["history"] == []


def test_unadvertised_native_tools_cannot_execute_during_plain_chat():
    for tool_name in ("create_todo", "type"):
        call = {"id": "unauthorized", "function": {"name": tool_name, "arguments": {"titel": "Nope"}}}
        runtime = SimpleNamespace(answer=lambda question, **kwargs: SimpleNamespace(
            text="", model="fake", tool_calls=(call,), assistant_message={"role": "assistant", "content": "", "tool_calls": [call]},
        ))
        executed = []
        executor = lambda name, arguments: executed.append((name, arguments))
        executor.tool_schemas = []

        messages = _run_chat("moin jarvis ich bin Erika", runtime, executor)
        completed = next(message.payload for message in messages if message.kind == "chat_completed")

        assert executed == []
        assert completed["status"] == "blocked"
        assert completed["tool_calls"] == 0
        assert completed["errors"][0]["type"] == "TOOL_NOT_ALLOWED"


def test_preflight_clarification_does_not_call_model_or_executor():
    runtime = FakeRuntime()
    calls = []
    executor = lambda *args: calls.append(args)
    executor.tool_schemas = []
    executor.clarification = "Was soll auf die Todo-Liste? Nenne bitte einen konkreten Titel."

    messages = _run_chat("Füge irgendwas zur Todo-Liste hinzu", runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert runtime.histories == []
    assert calls == []
    assert completed["status"] == "completed"
    assert completed["tool_calls"] == 0
    assert "konkreten Titel" in completed["answer"]


class DirectTodoService:
    def __init__(self):
        self.todos = []

    def get_all_todos(self, status="aktiv"):
        return [todo for todo in self.todos if todo.status == status]

    def add_todo(self, todo):
        todo.id = f"direct-{len(self.todos) + 1}"
        todo.status = "aktiv"
        self.todos.append(todo)
        return todo.id


class DirectCalendarManager:
    def __init__(self):
        self.events = []

    def event_speichern(self, event):
        event["id"] = f"event-{len(self.events) + 1}"
        self.events.append(dict(event))

    def alle_events_roh(self):
        return [(None, event) for event in self.events]


class NoModelRuntime:
    def __init__(self):
        self.calls = []

    def answer(self, question, **kwargs):
        self.calls.append((question, kwargs))
        raise AssertionError("Direct action or clarification must not invoke the model")


def _direct_action_executor(question, tools, pending=None):
    intent = tools.direct_action_for_request(question, pending=pending)
    source = (
        intent.get("source_text")
        or (intent.get("pending") or {}).get("original_request")
        or question
    ) if isinstance(intent, dict) else question

    def executor(name, arguments):
        filtered = tools.filter_tool_arguments_for_request(source, name, arguments)
        return tools.execute_result(name, filtered, user_request=source)

    executor.tool_schemas = tools.tool_schemas_for_request(source)
    executor.direct_intent = intent
    return executor


def _direct_todo_tools():
    tools = object.__new__(DLiveInternalTools)
    tools.todo_service = DirectTodoService()
    return tools


def test_original_todo_title_phrasings_execute_directly_once():
    cases = (
        ('Erstelle ein Todo: Einkaufen"', "Einkaufen"),
        ("trag turnen in meine todo liste ein", "turnen"),
        ('trage als todo "wäsche waschen" in mein todo bereich ein', "wäsche waschen"),
    )
    for question, expected_title in cases:
        tools = _direct_todo_tools()
        runtime = NoModelRuntime()
        executor = _direct_action_executor(question, tools)
        messages = _run_chat(question, runtime, executor)
        completed = next(message.payload for message in messages if message.kind == "chat_completed")

        assert runtime.calls == []
        assert len(tools.todo_service.todos) == 1
        assert tools.todo_service.todos[0].titel == expected_title
        assert completed["status"] == "completed"
        assert expected_title in completed["answer"]


def test_ten_todos_with_irrelevant_names_executes_ten_distinct_writes():
    question = "erstelle 10 todos, die Namen sind mir egal"
    tools = _direct_todo_tools()
    runtime = NoModelRuntime()
    executor = _direct_action_executor(question, tools)

    messages = _run_chat(question, runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")
    titles = [todo.titel for todo in tools.todo_service.todos]

    assert runtime.calls == []
    assert len(titles) == 10
    assert len(set(titles)) == 10
    assert completed["status"] == "completed"
    assert completed["answer"].startswith("10 ToDos erstellt: ")      # deutsch, ohne IDs (Phase 0, 10.12.2026)


def test_calendar_title_and_relative_date_execute_through_fake_executor(tmp_path, monkeypatch):
    from datetime import date
    import src.infrastructure.ai.dlive_tools as dlive_tools_module

    monkeypatch.setattr(dlive_tools_module, "berlin_heute", lambda: date(2026, 10, 1))
    tools = object.__new__(DLiveInternalTools)
    tools.todo_service = DirectTodoService()
    tools.calendar_manager = DirectCalendarManager()
    question = "lege für den kommenden Montag einen Termin an mit dem titel: mal schauen"
    runtime = NoModelRuntime()
    executor = _direct_action_executor(question, tools)

    messages = _run_chat(question, runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert runtime.calls == []
    assert tools.calendar_manager.events[0]["titel"] == "mal schauen"
    assert tools.calendar_manager.events[0]["datum"] == "2026-10-05"
    assert completed["status"] == "completed"
    assert "Montag, 2026-10-05" in completed["answer"]


def test_title_slot_followup_executes_without_model_and_numeric_answer_does_not():
    tools = _direct_todo_tools()
    runtime = NoModelRuntime()
    first_question = "Erstelle ein Todo"
    first_executor = _direct_action_executor(first_question, tools)
    first_messages = _run_chat(first_question, runtime, first_executor)
    first_answer = next(message.payload for message in first_messages if message.kind == "chat_completed")

    session = object.__new__(CodingAgentSession)
    session.pending_direct_action = first_executor.direct_intent["pending"]
    numeric_question = "2"
    numeric_executor = _direct_action_executor(numeric_question, tools, pending=session.pending_direct_action)
    numeric_messages = _run_chat(numeric_question, runtime, numeric_executor)
    numeric_answer = next(message.payload for message in numeric_messages if message.kind == "chat_completed")
    assert tools.todo_service.todos == []
    assert "Zahl" in numeric_answer["answer"]

    title_question = "Einkaufen"
    title_executor = _direct_action_executor(title_question, tools, pending=session.pending_direct_action)
    title_messages = _run_chat(title_question, runtime, title_executor)
    title_answer = next(message.payload for message in title_messages if message.kind == "chat_completed")

    assert "Welchen konkreten Titel" in first_answer["answer"]
    assert runtime.calls == []
    assert [todo.titel for todo in tools.todo_service.todos] == ["Einkaufen"]
    assert title_answer["status"] == "completed"


def test_create_todo_native_call_writes_real_sqlite_and_stops_after_confirmation(tmp_path, monkeypatch):
    database = object.__new__(DatabaseManager)
    database.db_path = tmp_path / "dlive_main.db"
    database.conn = sqlite3.connect(database.db_path, check_same_thread=False)
    database.conn.row_factory = sqlite3.Row
    database.create_tables()
    monkeypatch.setattr(DatabaseManager, "_instance", database)

    tools = object.__new__(DLiveInternalTools)
    tools.todo_service = ToDoService()
    question = "Erstelle mir ein Todo, deiner Wahl."
    title = "Erstes Todo"
    call = {"id": "call-1", "type": "function", "function": {"name": "create_todo", "arguments": json.dumps({
        "titel": title, "anzahl": "1", "todos": "[]", "beschreibung": "", "datum": "",
        "kategorie": "", "prioritaet": "", "uhrzeit": "",
    })}}

    class TodoRuntime:
        def __init__(self):
            self.calls = 0
            self.requests = []

        def answer(self, prompt, **kwargs):
            self.calls += 1
            self.requests.append({**kwargs, "history": list(kwargs["history"])})
            return SimpleNamespace(
                text="", model="fake", tool_calls=(call,),
                assistant_message={"role": "assistant", "content": "", "tool_calls": [call]},
            )

    runtime = TodoRuntime()
    invoked = []

    def executor(name, arguments):
        arguments = tools.filter_tool_arguments_for_request(question, name, arguments)
        invoked.append((name, arguments))
        return tools.execute_result(name, arguments)

    executor.tool_schemas = tools.tool_schemas_for_request(question)
    messages = _run_chat(question, runtime, executor, history=[{"role": "user", "content": "Lernplan erstellen"}])
    completed = next(message.payload for message in messages if message.kind == "chat_completed")
    saved = tools.todo_service.get_all_todos(status="aktiv")
    first_tool_result = next(message.payload for message in messages if message.kind == "chat_tool_result")

    assert first_tool_result["success"] is True, first_tool_result
    assert runtime.requests[0]["tools"] == executor.tool_schemas
    assert runtime.requests[0]["history"] == []
    assert invoked == [("create_todo", {"titel": title})]
    assert runtime.calls == 1
    assert completed["status"] == "completed"
    assert completed["tool_calls"] == 1
    assert title in completed["answer"]
    assert any(todo.titel == title for todo in saved)


def test_identical_failed_tool_call_aborts_without_eight_retries():
    call = {"id": "call-1", "function": {"name": "create_todo", "arguments": {"titel": "Todo"}}}

    class RepeatingRuntime:
        def answer(self, question, **kwargs):
            return SimpleNamespace(text="", model="fake", tool_calls=(call,), assistant_message={
                "role": "assistant", "content": "", "tool_calls": [call],
            })

    attempts = []

    def executor(name, arguments):
        attempts.append((name, arguments))
        return {"success": False, "status": "failed", "error": {
            "type": "INVALID_ARGUMENT", "message": "anzahl must be between 1 and 10", "recoverable": False,
        }}

    executor.tool_schemas = [{"type": "function", "function": {"name": "create_todo"}}]
    messages = _run_chat("Create a ToDo", RepeatingRuntime(), executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")

    assert len(attempts) == 1
    # Ausführung, eine beantwortete Wiederholung, dann Stopp; das Modell hat seinen Fehler nicht
    # korrigiert → failed (vorher: blocked; „blocked“ gilt nur für Berechtigung/Richtlinie).
    assert completed["status"] == "failed"
    # F14 (Nutzerentscheidung 17.11.): Nach dem ersten Stopp gibt es – weil die Aktion noch aussteht –
    # GENAU EINE Korrekturrunde mit Werkzeugen; die erneute identische Wiederholung beendet den Lauf.
    # Gezählt werden daher 4 Aufrufe (vorher 3); ausgeführt wird der fehlerhafte Aufruf weiterhin nur 1×.
    assert completed["tool_calls"] == 4
    assert sum("Korrekturrunde mit Werkzeugen" in hinweis for hinweis in completed.get("hinweise") or []) == 1
    assert "Aktionslimit" not in completed["answer"]
    assert "anzahl must be between 1 and 10" in completed["answer"]


def test_identical_successful_call_replays_cache_and_does_not_execute_again():
    call = {"id": "call-1", "function": {"name": "search_todos", "arguments": {"query": "Bio"}}}

    class Runtime:
        def __init__(self):
            self.histories = []

        def answer(self, question, **kwargs):
            self.histories.append(list(kwargs["history"]))
            if len(self.histories) <= 2:
                return SimpleNamespace(text="", model="fake", tool_calls=(call,), assistant_message={
                    "role": "assistant", "content": "", "tool_calls": [call],
                })
            return SimpleNamespace(text="Hier sind die passenden Todos.", model="fake", tool_calls=(), assistant_message=None)

    attempts = []

    def executor(name, arguments):
        attempts.append((name, arguments))
        return {"success": True, "status": "success", "result": ["Bio lernen"], "error": None}

    executor.tool_schemas = [{"type": "function", "function": {"name": "search_todos"}}]
    runtime = Runtime()
    messages = _run_chat("Suche Todo Bio", runtime, executor)
    completed = next(message.payload for message in messages if message.kind == "chat_completed")
    second_tool_reply = [
        message for message in runtime.histories[2] if message.get("role") == "tool"
    ][-1]

    assert attempts == [("search_todos", {"query": "Bio"})]
    assert '"deduplicated": true' in second_tool_reply["content"]
    assert "bereits ausgeführt" in second_tool_reply["content"]
    assert completed["status"] == "completed"
    assert completed["tool_calls"] == 2