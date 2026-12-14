from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class VerificationStatus(str, Enum):
    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    NOT_RUN = "NOT_RUN"


_ALLOWED_TRANSITIONS = {
    TaskStatus.PENDING: {TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED, TaskStatus.FAILED},
    TaskStatus.IN_PROGRESS: {TaskStatus.VERIFYING, TaskStatus.BLOCKED, TaskStatus.FAILED},
    TaskStatus.VERIFYING: {TaskStatus.IN_PROGRESS, TaskStatus.COMPLETED, TaskStatus.BLOCKED, TaskStatus.FAILED},
    TaskStatus.COMPLETED: set(),
    TaskStatus.FAILED: set(),
    TaskStatus.BLOCKED: set(),
}


@dataclass(slots=True)
class AgentExecutionState:
    current_task: str
    required_criteria: tuple[str, ...] = ()
    status: TaskStatus = TaskStatus.PENDING
    current_plan: list[str] = field(default_factory=list)
    current_step: str | None = None
    completed_steps: list[str] = field(default_factory=list)
    failed_steps: list[str] = field(default_factory=list)
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)
    verification_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    retry_count: int = 0
    last_error: dict[str, Any] | None = None

    def transition(self, status: TaskStatus) -> None:
        if status not in _ALLOWED_TRANSITIONS[self.status]:
            raise ValueError(f"Invalid task state transition: {self.status.value} -> {status.value}")
        if status is TaskStatus.COMPLETED:
            missing = [criterion for criterion in self.required_criteria if not self.is_verified(criterion)]
            if missing:
                raise ValueError("Cannot complete task before verification: " + ", ".join(missing))
        self.status = status

    def set_plan(self, steps: list[str]) -> None:
        self.current_plan = list(steps)
        self.completed_steps.clear()
        self.failed_steps.clear()
        self.current_step = self.current_plan[0] if self.current_plan else None

    def record_tool(self, result: dict[str, Any]) -> None:
        self.tool_history.append(dict(result))
        if result.get("status") == "failed":
            self.last_error = result.get("error")
            self.retry_count += 1
        elif result.get("status") == "success":
            self.last_error = None

    def observe(self, kind: str, detail: str, *, source: str) -> None:
        self.observations.append({"kind": kind, "detail": detail, "source": source})

    def verify(self, criterion: str, *, passed: bool, evidence: str) -> None:
        self.verification_results[criterion] = {
            "status": VerificationStatus.PASSED.value if passed else VerificationStatus.FAILED.value,
            "evidence": evidence,
        }
        if passed and criterion not in self.completed_steps:
            self.completed_steps.append(criterion)
        elif not passed and criterion not in self.failed_steps:
            self.failed_steps.append(criterion)

    def is_verified(self, criterion: str) -> bool:
        return self.verification_results.get(criterion, {}).get("status") == VerificationStatus.PASSED.value

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["status"] = self.status.value
        return result