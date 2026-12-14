import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.infrastructure.ai.coding_orchestrator import CodingOrchestrator
from src.infrastructure.ai.model_benchmark import ModelBenchmarkRunner
from src.infrastructure.ai.model_registry import OllamaModelRegistry
from src.infrastructure.ai.model_router import EffortLevel, ModelProfileStore, ModelRouter
from src.infrastructure.ai.ollama_client import OllamaClient
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace


@pytest.mark.skipif(
    os.environ.get("DLIVE_RUN_OLLAMA_E2E") != "1",
    reason="Set DLIVE_RUN_OLLAMA_E2E=1 to run the real local-model workflow",
)
def test_real_ollama_coding_workflow_edits_tests_and_reviews(tmp_path: Path):
    project = tmp_path / "sample-project"
    source_dir = project / "src"
    tests_dir = project / "tests"
    source_dir.mkdir(parents=True)
    tests_dir.mkdir()
    source_file = source_dir / "name_utils.py"
    source_file.write_text(
        "def normalize_name(value):\n    return value\n",
        encoding="utf-8",
    )
    (tests_dir / "test_name_utils.py").write_text(
        "from src.name_utils import normalize_name\n\n"
        "def test_normalize_name_strips_and_lowercases():\n"
        "    assert normalize_name('  MiXeD  ') == 'mixed'\n",
        encoding="utf-8",
    )
    (source_dir / "__init__.py").write_text("", encoding="utf-8")

    client = OllamaClient(inference_timeout=240)
    registry = OllamaModelRegistry(client)
    installed = registry.refresh()
    preferred_model = os.environ.get("DLIVE_OLLAMA_MODEL", "qwen2.5-coder:latest")
    implementation_model = next((model for model in installed if model.name == preferred_model), None)
    if implementation_model is None:
        pytest.skip(f"Required local Ollama model is not installed: {preferred_model}")
    independent_models = [model for model in installed if model.name != preferred_model]
    if not independent_models:
        pytest.skip("An independent Ollama model is required for the review agent")
    review_model = min(independent_models, key=lambda model: (model.size_bytes, model.name))
    registry.models = (implementation_model, review_model)

    workspace = RepositoryWorkspace(
        project,
        state_dir=tmp_path / "agent-state",
    )
    router = ModelRouter(registry, ModelProfileStore(tmp_path / "model-profiles.json"))
    orchestrator = CodingOrchestrator(client, router)
    approval_log = []
    result = orchestrator.run(
        "Inspect the project and change only src/name_utils.py: update normalize_name so it strips surrounding whitespace "
        "and lowercases the result. Do not edit tests or change the expected test behavior. "
        "run the tests, and have an independent reviewer inspect the final diff.",
        workspace,
        effort=EffortLevel.EXPENSIVE,
        approval=lambda action, detail: approval_log.append((action, detail)) or True,
        preferred_model=preferred_model,
    )

    assert result.status == "verified", result.answer
    # F15 (Nutzerentscheidung 17.11.): Verhalten prüfen statt Quelltext wörtlich vergleichen. Live scheiterte eine
    # richtige Lösung mit umbenanntem Parameter (`return name.strip().lower()`) an der Textprüfung. Ausgeführt wird
    # der vom Modell geschriebene Code in einem eigenen Prozess (wie beim Testlauf des Agenten), nicht hier im Test.
    pruefung = subprocess.run(
        [sys.executable, "-c",
         "from src.name_utils import normalize_name as n\n"
         "faelle = [('  MiXeD  ', 'mixed'), ('Already', 'already'), ('\\tTAB\\n', 'tab'), ('', ''), ('a B', 'a b')]\n"
         "falsch = [(e, n(e), s) for e, s in faelle if n(e) != s]\n"
         "assert not falsch, falsch\n"],
        cwd=project, capture_output=True, text=True, timeout=60,
    )
    assert pruefung.returncode == 0, pruefung.stderr + "\n" + source_file.read_text(encoding="utf-8")
    assert result.changed_paths == ("src/name_utils.py",)
    assert result.test_returncode == 0
    assert result.reviews
    assert any(action == "apply_text_edit" for action, _ in approval_log)
    assert any(action == "run_tests" for action, _ in approval_log)

    benchmark_profiles = ModelProfileStore(tmp_path / "benchmark-profiles.json")
    benchmark = ModelBenchmarkRunner(client, registry, benchmark_profiles)
    benchmark_result = benchmark.run(preferred_model)

    assert len(benchmark_result.cases) == 5
    assert all(case.score in {0.0, 1.0} for case in benchmark_result.cases)
    assert all(
        benchmark_profiles.average_score(preferred_model, case.role) is not None
        for case in benchmark_result.cases
    )