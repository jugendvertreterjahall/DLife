import json

import pytest

from src.infrastructure.ai.model_registry import ModelRecord
from src.infrastructure.ai.model_router import (
    AgentRole,
    EffortLevel,
    ModelProfileStore,
    ModelRouter,
)


class RegistryFixture:
    models = (
        ModelRecord("small:latest", size_bytes=2_000, parameter_count=3_000, loaded=True),
        ModelRecord("coder:latest", size_bytes=5_000, parameter_count=7_000, capabilities=("coding",)),
        ModelRecord("review:latest", size_bytes=8_000, parameter_count=12_000),
    )


def test_router_uses_verified_coding_metadata_and_fast_resource_facts(tmp_path):
    profiles = ModelProfileStore(tmp_path / "profiles.json")
    router = ModelRouter(RegistryFixture(), profiles)

    coding = router.route(AgentRole.CODER, EffortLevel.NORMAL)
    fast = router.route(AgentRole.GENERAL, EffortLevel.QUICK)

    assert coding.model == "coder:latest"
    assert "metadata" in coding.evidence[0]
    assert coding.benchmark_score is None
    assert fast.model == "small:latest"
    assert router.max_parallel_models == 1


def test_measured_benchmark_overrides_unmeasured_metadata_preference(tmp_path):
    profiles = ModelProfileStore(tmp_path / "profiles.json")
    profiles.record("review:latest", AgentRole.CODER, score=0.9, latency_seconds=1.2, evidence="8/9 coding cases passed")
    router = ModelRouter(RegistryFixture(), profiles)

    decision = router.route(AgentRole.CODER, EffortLevel.NORMAL)

    assert decision.model == "review:latest"
    assert decision.benchmark_score == 0.9
    assert json.loads((tmp_path / "profiles.json").read_text(encoding="utf-8"))


def test_benchmark_values_are_validated_and_reloaded(tmp_path):
    path = tmp_path / "profiles.json"
    profiles = ModelProfileStore(path)
    with pytest.raises(ValueError):
        profiles.record("model", AgentRole.CODER, score=1.1, latency_seconds=1, evidence="invalid")

    profiles.record("model", AgentRole.CODER, score=0.5, latency_seconds=2, evidence="one measured case")

    assert ModelProfileStore(path).average_score("model", AgentRole.CODER) == 0.5


def test_expensive_effort_selects_independent_reviewer_models(tmp_path):
    router = ModelRouter(RegistryFixture(), ModelProfileStore(tmp_path / "profiles.json"))

    reviewers = router.reviewer_models(EffortLevel.MAXIMAL, implementation_model="coder:latest")

    assert [decision.model for decision in reviewers] == ["small:latest", "review:latest"]


def test_explicit_model_selection_is_respected_and_validated(tmp_path):
    router = ModelRouter(RegistryFixture(), ModelProfileStore(tmp_path / "profiles.json"))

    decision = router.route(AgentRole.CODER, EffortLevel.QUICK, preferred_model="coder:latest")

    assert decision.model == "coder:latest"
    assert decision.evidence == ("Explicitly selected by the user",)
    with pytest.raises(ValueError):
        router.route(AgentRole.CODER, preferred_model="missing:latest")


def test_expensive_unbenchmarked_route_does_not_assume_larger_means_better(tmp_path):
    router = ModelRouter(RegistryFixture(), ModelProfileStore(tmp_path / "profiles.json"))

    decision = router.route(AgentRole.PLANNER, EffortLevel.EXPENSIVE)

    assert decision.model == "small:latest"
    assert decision.benchmark_score is None