import pytest

from src.infrastructure.ai.agent_state import AgentExecutionState, TaskStatus


def test_task_cannot_complete_from_a_plan_without_verification():
    state = AgentExecutionState("create a verified file", required_criteria=("file_contents",))
    state.set_plan(["create directory", "create file", "verify file contents"])
    state.transition(TaskStatus.IN_PROGRESS)
    state.transition(TaskStatus.VERIFYING)

    with pytest.raises(ValueError, match="before verification"):
        state.transition(TaskStatus.COMPLETED)


def test_task_completes_only_after_actual_verification_evidence():
    state = AgentExecutionState("create a verified file", required_criteria=("file_contents",))
    state.transition(TaskStatus.IN_PROGRESS)
    state.transition(TaskStatus.VERIFYING)
    state.verify("file_contents", passed=True, evidence="read back exact bytes from disk")

    state.transition(TaskStatus.COMPLETED)

    assert state.status is TaskStatus.COMPLETED
    assert state.as_dict()["verification_results"]["file_contents"]["status"] == "PASSED"


def test_failed_verification_cannot_mark_task_completed():
    state = AgentExecutionState("run tests", required_criteria=("tests",))
    state.transition(TaskStatus.IN_PROGRESS)
    state.transition(TaskStatus.VERIFYING)
    state.verify("tests", passed=False, evidence="pytest returned exit code 1")

    with pytest.raises(ValueError, match="before verification"):
        state.transition(TaskStatus.COMPLETED)

    state.transition(TaskStatus.FAILED)
    assert state.status is TaskStatus.FAILED