import json
from datetime import date
from pathlib import Path
from typing import Any


class LearningPlanService:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def list_plans(self) -> list[dict[str, Any]]:
        plans = []
        for path in sorted(self.folder.glob("*.json")):
            data = self._read(path)
            if isinstance(data, dict) and data.get("id") and data.get("lernplanname"):
                plans.append({
                    "id": data["id"],
                    "name": data["lernplanname"],
                    "fach": data.get("aktuelles_fach", ""),
                    "thema": data.get("aktuelles_thema", ""),
                    "schritte": data.get("schritte", []),
                })
        return plans

    def add_steps(self, plan_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(steps, list) or not steps:
            raise ValueError("steps must be a non-empty list")
        normalized = []
        for step in steps:
            if isinstance(step, str):
                text = step.strip()
                due_date = ""
                duration = None
            elif isinstance(step, dict):
                text = str(step.get("text", "")).strip()
                due_date = str(step.get("faellig_am", "")).strip()
                duration = step.get("dauer_minuten")
            else:
                raise ValueError("Each learning step must be text or an object")
            if not text:
                raise ValueError("Learning step text must not be empty")
            if due_date:
                try:
                    if date.fromisoformat(due_date).isoformat() != due_date:
                        raise ValueError
                except ValueError as exc:
                    raise ValueError("faellig_am must be a valid YYYY-MM-DD date") from exc
            normalized_step: dict[str, Any] = {"text": text, "erledigt": False, "faellig_am": due_date}
            if duration is not None:
                if isinstance(duration, bool) or not isinstance(duration, int) or not 1 <= duration <= 600:
                    raise ValueError("dauer_minuten must be an integer between 1 and 600")
                normalized_step["dauer_minuten"] = duration
            normalized.append(normalized_step)

        path, data = self._find_plan(plan_id)
        current_steps = data.get("schritte", [])
        if not isinstance(current_steps, list):
            raise ValueError("The learning plan has an invalid steps list")
        data["schritte"] = [*current_steps, *normalized]
        completed = sum(bool(step.get("erledigt")) for step in data["schritte"] if isinstance(step, dict))
        data["fortschritt_prozent"] = round(completed * 100 / len(data["schritte"])) if data["schritte"] else 0

        temporary_path = path.with_suffix(path.suffix + ".tmp")
        temporary_path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
        temporary_path.replace(path)
        verified = self._read(path)
        if not isinstance(verified, dict) or verified.get("id") != plan_id:
            raise RuntimeError(f"Saved learning plan {plan_id} could not be verified")
        if verified.get("schritte", [])[-len(normalized):] != normalized:
            raise RuntimeError(f"Added learning steps for plan {plan_id} could not be verified")
        return {"plan_id": plan_id, "plan_name": data["lernplanname"], "added_steps": normalized}

    def _find_plan(self, plan_id: str) -> tuple[Path, dict[str, Any]]:
        for path in self.folder.glob("*.json"):
            data = self._read(path)
            if isinstance(data, dict) and data.get("id") == plan_id:
                return path, data
        raise FileNotFoundError(f"Learning plan {plan_id} was not found")

    @staticmethod
    def _read(path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise RuntimeError(f"Could not read learning plan file {path.name}: {exc}") from exc