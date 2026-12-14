from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from Kalender.kalender_utils import (
    datum_aus_natuerlicher_angabe,
    naechstes_datum_fuer_wochentag,
)
from pathlib import Path


class FakeTodo:
    def __init__(self, todo_id, titel, status="aktiv", datum="", uhrzeit="", kategorie=""):
        self.id = todo_id
        self.titel = titel
        self.status = status
        self.datum = datum
        self.uhrzeit = uhrzeit
        self.kategorie = kategorie


class FakeTodoService:
    def __init__(self):
        self.todos = []
        self.next_id = 1

    def get_all_todos(self, status="aktiv"):
        return [todo for todo in self.todos if todo.status == status]

    def add_todo(self, todo):
        todo.id = f"todo-{self.next_id}"
        self.next_id += 1
        self.todos.append(FakeTodo(
            todo.id, todo.titel, datum=todo.datum, uhrzeit=todo.uhrzeit, kategorie=todo.kategorie
        ))
        return todo.id

    def set_status(self, todo_id, status):
        for todo in self.todos:
            if todo.id == todo_id:
                todo.status = status


def test_create_todo_returns_success_only_after_readback():
    tools = DLiveInternalTools()
    tools.todo_service = FakeTodoService()

    result = tools.execute_result("create_todo", {"titel": "Mathe lernen"})

    assert result["success"] is True
    assert result["status"] == "success"
    assert "todo-1" in result["result"]
    assert [todo.titel for todo in tools.todo_service.get_all_todos()] == ["Mathe lernen"]


def test_failed_todo_completion_returns_actual_error():
    tools = DLiveInternalTools()
    tools.todo_service = FakeTodoService()

    result = tools.execute_result("complete_todo", {"todo_id": "missing"})

    assert result["success"] is False
    assert result["status"] == "failed"
    assert result["error"]["type"] == "NOT_FOUND"
    assert "missing" in result["error"]["message"]


def test_only_native_tool_calls_are_parsed_for_execution():
    from src.application.services.coding_agent_session import _native_chat_tool_requests

    assert _native_chat_tool_requests('{"tool":"create_todo","params":{"titel":"x"}}') == []
    assert _native_chat_tool_requests([
        {"id": "call-1", "function": {"name": "create_todo", "arguments": '{"titel":"x"}'}}
    ]) == [("create_todo", {"titel": "x"}, "call-1")]


def test_create_todo_schema_is_minimal_strict_and_intent_filtered():
    tools = DLiveInternalTools()

    schemas = tools.tool_schemas_for_request("Erstelle mir ein Todo, deiner Wahl.")
    parameters = schemas[0]["function"]["parameters"]

    assert [schema["function"]["name"] for schema in schemas] == ["create_todo"]
    assert parameters["required"] == ["titel"]
    assert parameters["additionalProperties"] is False
    assert set(parameters["properties"]) == {"titel"}
    assert "anzahl" not in parameters["properties"]
    assert "todos" not in parameters["properties"]
    assert tools.filter_tool_arguments_for_request(
        "Erstelle mir ein Todo, deiner Wahl.", "create_todo",
        {"titel": "Lernen", "anzahl": "1", "todos": "[]", "kategorie": "Arbeit"},
    ) == {"titel": "Lernen"}


def test_conversation_insults_and_negated_todo_never_expose_tools():
    tools = DLiveInternalTools()

    for message in (
        "moin jarvis, ich bin Erika",
        "du sollst nur mit mir reden",
        "bro bist du dumm",
        "was soll die Scheiße",
        "erstelle kein Todo",
    ):
        assert tools.tool_schemas_for_request(message) == [], message


def test_vague_todo_addition_chooses_a_deterministic_title():
    tools = DLiveInternalTools()
    question = "Füge irgendwas zur Todo-Liste hinzu"

    intent = tools.direct_action_for_request(question)

    assert intent["kind"] == "execute"
    assert intent["tool_name"] == "create_todo"
    assert intent["arguments"]["titel"] == "Einkäufe erledigen"


def test_unresolved_addition_pronoun_gets_clarified():
    assert DLiveInternalTools.clarification_for_request("Ich will es hinzufügen") == "Was genau möchtest du hinzufügen und wohin?"


def test_direct_todo_parser_handles_colon_title_and_loose_trailing_quote():
    intent = DLiveInternalTools.direct_action_for_request('Erstelle ein Todo: Einkaufen"')

    assert intent["kind"] == "execute"
    assert intent["tool_name"] == "create_todo"
    assert intent["arguments"] == {"titel": "Einkaufen"}


def test_direct_todo_parser_handles_trag_x_in_meine_todo_liste_ein():
    intent = DLiveInternalTools.direct_action_for_request("trag turnen in meine todo liste ein")

    assert intent["kind"] == "execute"
    assert intent["arguments"] == {"titel": "turnen"}


def test_direct_todo_parser_handles_als_todo_with_quoted_title():
    intent = DLiveInternalTools.direct_action_for_request('trage als todo "wäsche waschen" in mein todo bereich ein')

    assert intent["kind"] == "execute"
    assert intent["arguments"] == {"titel": "wäsche waschen"}


def test_direct_todo_parser_generates_ten_distinct_titles_for_egal_case():
    intent = DLiveInternalTools.direct_action_for_request("erstelle 10 todos, die Namen sind mir egal")
    arguments = intent["arguments"]

    assert intent["kind"] == "execute"
    assert intent["tool_name"] == "create_todo"
    assert arguments["anzahl"] == 10
    assert len(arguments["todos"]) == 10
    assert len(set(arguments["todos"])) == 10


def test_direct_calendar_parser_handles_title_and_coming_monday():
    from datetime import date
    import src.infrastructure.ai.dlive_tools as dlive_tools_module

    original_today = dlive_tools_module.berlin_heute
    dlive_tools_module.berlin_heute = lambda: date(2026, 10, 1)
    try:
        intent = DLiveInternalTools.direct_action_for_request(
            "lege für den kommenden Montag einen Termin an mit dem titel: mal schauen"
        )
    finally:
        dlive_tools_module.berlin_heute = original_today

    assert intent["kind"] == "execute"
    assert intent["tool_name"] == "create_calendar_event"
    assert intent["arguments"] == {"titel": "mal schauen", "datum": "2026-10-05"}


def test_direct_calendar_parser_handles_comma_title_style():
    from datetime import date
    import src.infrastructure.ai.dlive_tools as dlive_tools_module

    original_today = dlive_tools_module.berlin_heute
    dlive_tools_module.berlin_heute = lambda: date(2026, 10, 1)
    try:
        intent = DLiveInternalTools.direct_action_for_request(
            "erstelle einen Termin, Schuhe putzen, für den kommenden Montag"
        )
    finally:
        dlive_tools_module.berlin_heute = original_today

    assert intent["kind"] == "execute"
    assert intent["arguments"] == {"titel": "Schuhe putzen", "datum": "2026-10-05"}


def test_direct_todo_batch_over_twenty_asks_for_valid_count():
    intent = DLiveInternalTools.direct_action_for_request("erstelle 21 todos, namen egal")

    assert intent["kind"] == "clarification"
    assert "höchstens 20" in intent["prompt"]


def test_calendar_request_gets_only_calendar_tool_and_filters_foreign_fields():
    tools = DLiveInternalTools()
    question = "Erstelle einen Kalendereintrag am kommenden Montag mit dem Namen Vorstellungsgespräch"

    schemas = tools.tool_schemas_for_request(question)
    arguments = tools.filter_tool_arguments_for_request(question, "create_calendar_event", {
        "titel": "Vorstellungsgespräch", "datum": "2026-10-02", "inhalt": "unexpected",
        "startzeit": "egal", "kategorie": "Arbeit", "todos": [],
    })

    assert [schema["function"]["name"] for schema in schemas] == ["create_calendar_event"]
    assert schemas[0]["function"]["parameters"]["additionalProperties"] is False
    assert set(schemas[0]["function"]["parameters"]["properties"]) == {"titel", "datum"}
    assert arguments == {"titel": "Vorstellungsgespräch", "datum": "2026-10-02"}


def test_calendar_explicit_time_and_category_are_allowed_and_irrelevant_time_is_empty():
    tools = DLiveInternalTools()
    question = "Erstelle einen Termin am Montag um 10:30 in der Kategorie Arbeit; die Uhrzeit ist egal"

    schemas = tools.tool_schemas_for_request(question)
    arguments = tools.filter_tool_arguments_for_request(question, "create_calendar_event", {
        "titel": "Besprechung", "datum": "2026-10-05", "startzeit": "egal", "kategorie": "Arbeit",
    })

    assert set(schemas[0]["function"]["parameters"]["properties"]) == {
        "titel", "datum", "startzeit", "kategorie",
    }
    assert arguments["startzeit"] == ""
    assert arguments["kategorie"] == "Arbeit"


def test_calendar_time_is_not_requested_when_user_says_it_does_not_matter():
    schemas = DLiveInternalTools().tool_schemas_for_request(
        "Erstelle einen Kalendereintrag am kommenden Montag; die Uhrzeit ist egal"
    )

    assert "startzeit" not in schemas[0]["function"]["parameters"]["properties"]


def test_actual_count_one_and_live_model_string_payload_both_execute():
    tools = DLiveInternalTools()
    tools.todo_service = FakeTodoService()

    integer_result = tools.execute_result("create_todo", {"titel": "Test Todo", "anzahl": 1})
    model_result = tools.execute_result("create_todo", {
        "titel": "Model Todo", "anzahl": "1", "todos": "[]",
        "beschreibung": "", "datum": "", "kategorie": "", "prioritaet": "", "uhrzeit": "",
    })

    assert integer_result["success"] is True
    assert model_result["success"] is True
    assert {todo.titel for todo in tools.todo_service.get_all_todos()} == {"Test Todo", "Model Todo"}


def test_placeholder_todo_title_is_rejected():
    result = DLiveInternalTools().execute_result("create_todo", {"titel": "null"})

    assert result["success"] is False
    assert result["error"]["type"] == "INVALID_ARGUMENT"
    assert "concrete titel" in result["error"]["message"]


def test_next_monday_is_resolved_from_calendar_date_not_model_output():
    from datetime import date

    assert naechstes_datum_fuer_wochentag("kommenden Montag", date(2026, 10, 1)) == date(2026, 10, 5)
    assert naechstes_datum_fuer_wochentag("nächsten Montag", date(2026, 10, 5)) == date(2026, 10, 12)
    assert datum_aus_natuerlicher_angabe("morgen", date(2026, 10, 1)) == date(2026, 10, 2)
    assert datum_aus_natuerlicher_angabe("übermorgen", date(2026, 10, 1)) == date(2026, 10, 3)
    assert datum_aus_natuerlicher_angabe("nächste Woche Freitag", date(2026, 10, 1)) == date(2026, 10, 9)
    assert datum_aus_natuerlicher_angabe("am 05.10.2026", date(2026, 10, 1)) == date(2026, 10, 5)


def test_create_todo_persists_requested_date_time_and_category():
    tools = DLiveInternalTools()
    tools.todo_service = FakeTodoService()

    result = tools.execute_result("create_todo", {
        "titel": "Mathe lernen", "datum": "2026-10-05", "uhrzeit": "17:30", "kategorie": "Schule"
    })

    assert result["success"] is True
    saved = tools.todo_service.get_all_todos()[0]
    assert (saved.datum, saved.uhrzeit, saved.kategorie) == ("2026-10-05", "17:30", "Schule")


def test_calendar_write_is_read_back_before_success():
    tools = DLiveInternalTools()

    class FakeCalendar:
        def __init__(self):
            self.events = []

        def event_speichern(self, event):
            event["id"] = "event-1"
            self.events.append(dict(event))

        def alle_events_roh(self):
            return [(None, event) for event in self.events]

    tools.calendar_manager = FakeCalendar()
    result = tools.execute_result("create_calendar_event", {
        "titel": "Lernen", "datum": "2026-10-05", "kategorie": "Schule"
    })

    assert result["success"] is True
    assert result["result"]["datum"] == "2026-10-05"
    assert result["result"]["kategorie"] == "Schule"


def test_calendar_tool_overrides_wrong_model_date_with_coming_monday(tmp_path, monkeypatch):
    from datetime import date
    import src.infrastructure.ai.dlive_tools as dlive_tools_module

    monkeypatch.setattr(dlive_tools_module, "berlin_heute", lambda: date(2026, 10, 1))
    tools = DLiveInternalTools()

    class FakeCalendar:
        def __init__(self):
            self.events = []

        def event_speichern(self, event):
            event["id"] = "event-relative"
            self.events.append(dict(event))

        def alle_events_roh(self):
            return [(None, event) for event in self.events]

    tools.calendar_manager = FakeCalendar()
    result = tools.execute_result(
        "create_calendar_event",
        {"titel": "Vorstellungsgespräch", "datum": "2023-03-06"},
        user_request="Erstelle einen Termin am kommenden Montag",
    )

    assert result["success"] is True
    assert result["result"]["datum"] == "2026-10-05"
    assert result["result"]["wochentag"] == "Montag"
    assert tools.calendar_manager.events[0]["datum"] == "2026-10-05"


def test_calendar_tool_rejects_unrequested_past_date_but_accepts_explicit_one(monkeypatch):
    from datetime import date
    import src.infrastructure.ai.dlive_tools as dlive_tools_module

    monkeypatch.setattr(dlive_tools_module, "berlin_heute", lambda: date(2026, 10, 1))
    tools = DLiveInternalTools()

    class FakeCalendar:
        def __init__(self):
            self.events = []

        def event_speichern(self, event):
            event["id"] = f"event-{len(self.events) + 1}"
            self.events.append(dict(event))

        def alle_events_roh(self):
            return [(None, event) for event in self.events]

    tools.calendar_manager = FakeCalendar()
    rejected = tools.execute_result(
        "create_calendar_event", {"titel": "Termin", "datum": "2026-09-30"}, user_request="Erstelle einen Termin"
    )
    accepted = tools.execute_result(
        "create_calendar_event",
        {"titel": "Historischer Termin", "datum": "2020-01-01"},
        user_request="Erstelle einen Termin am 2020-01-01",
    )

    assert rejected["success"] is False
    assert "Vergangenheit" in rejected["error"]["message"]
    assert accepted["success"] is True
    assert accepted["result"]["datum"] == "2020-01-01"


def test_filtered_calendar_call_succeeds_with_default_time_and_category():
    tools = DLiveInternalTools()

    class FakeCalendar:
        def __init__(self):
            self.events = []

        def event_speichern(self, event):
            event["id"] = "event-2"
            self.events.append(dict(event))

        def alle_events_roh(self):
            return [(None, event) for event in self.events]

    tools.calendar_manager = FakeCalendar()
    question = "Erstelle einen Kalendereintrag am kommenden Montag mit dem Namen Vorstellungsgespräch"
    arguments = tools.filter_tool_arguments_for_request(question, "create_calendar_event", {
        "titel": "Vorstellungsgespräch", "datum": "2026-10-05", "inhalt": "old model field",
    })
    result = tools.execute_result("create_calendar_event", arguments)

    assert result["success"] is True
    assert result["result"]["startzeit"] == ""
    assert result["result"]["kategorie"] == "Termine"


def test_word_document_is_read_from_disk_and_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    tools = DLiveInternalTools()

    created = tools.execute_result("create_file", {
        "datei_name": "Lernnotizen.docx", "inhalt": ["Kapitel lesen", "Aufgaben lösen"],
    })
    read = tools.execute_result("read_file", {"datei_name": "Lernnotizen.docx"})

    assert created["success"] is True
    assert read["success"] is True
    assert read["result"] == "Kapitel lesen\nAufgaben lösen"


def test_read_missing_word_document_returns_not_found():
    result = DLiveInternalTools().execute_result("read_file", {"datei_name": "nicht-da.docx"})

    assert result["success"] is False
    assert result["error"]["type"] == "NOT_FOUND"