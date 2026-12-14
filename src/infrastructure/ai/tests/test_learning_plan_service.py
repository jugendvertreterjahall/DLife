import json
from types import SimpleNamespace

from src.application.services.learning_plan_service import LearningPlanService
from Cards.LernplanCard import LernplanCard


def test_add_learning_steps_persists_and_verifies_plan_state(tmp_path):
    plan_file = tmp_path / "Mathe.json"
    plan_file.write_text(json.dumps({
        "id": "plan-1",
        "lernplanname": "Mathe",
        "schritte": [{"text": "Grundlagen", "erledigt": True}],
        "fortschritt_prozent": 0,
    }), encoding="utf-8")
    service = LearningPlanService(tmp_path)

    result = service.add_steps("plan-1", [{
        "text": "Drei Aufgaben ohne Hilfe lösen", "faellig_am": "2026-10-05", "dauer_minuten": 25,
    }])

    saved = json.loads(plan_file.read_text(encoding="utf-8"))
    assert result["plan_name"] == "Mathe"
    assert saved["schritte"][-1] == {
        "text": "Drei Aufgaben ohne Hilfe lösen",
        "erledigt": False,
        "faellig_am": "2026-10-05",
        "dauer_minuten": 25,
    }
    assert saved["fortschritt_prozent"] == 50


def test_add_learning_steps_reports_missing_plan(tmp_path):
    service = LearningPlanService(tmp_path)

    try:
        service.add_steps("missing", ["Read chapter 1"])
    except FileNotFoundError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("Missing learning plan must not be reported as successful")


def test_learning_plan_card_persists_steps_and_recalculates_progress():
    plan = SimpleNamespace(
        id="plan-1", lernplanname="Mathe", aktuelles_fach="Mathe", aktuelles_thema="Brüche",
        fortschritt_prozent=0,
        schritte=[{"text": "Grundlagen", "erledigt": True}, {"text": "Üben", "erledigt": False}],
    )

    LernplanCard.fortschritt_neu_berechnen(plan)
    saved = LernplanCard.to_dict(plan)

    assert plan.fortschritt_prozent == 50
    assert saved["schritte"] == plan.schritte