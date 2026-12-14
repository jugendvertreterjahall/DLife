from src.infrastructure.ai.model_benchmark import _json_content, _safe_clamp_check


def test_benchmark_accepts_correct_clamp_function():
    source = """
def clamp(value):
    if value < 0:
        return 0
    if value > 10:
        return 10
    return value
"""

    assert _safe_clamp_check(source) is True


def test_benchmark_rejects_unexpected_ast_nodes_and_wrong_behavior():
    assert _safe_clamp_check("import os\ndef clamp(value):\n    return value\n") is False
    assert _safe_clamp_check("def clamp(value):\n    return value\n") is False


def test_json_benchmark_parser_rejects_non_object_responses():
    assert _json_content({"content": '{"answer": 42}'}) == {"answer": 42}
    assert _json_content({"content": '[1, 2]'}) == {}
    assert _json_content({"content": "not json"}) == {}

def test_jeder_benchmarkfall_begrenzt_die_ausgabe(tmp_path):
    """Echter E2E-Lauf 17.11.: Ohne num_predict erzeugte qwen2.5-coder mit erzwungenem JSON-Format über 35 000 Token
    in einer Anfrage (Streaming lieferte ständig Daten, kein Lese-Timeout griff). Jeder Fall muss begrenzt sein."""
    from types import SimpleNamespace

    from src.infrastructure.ai.model_benchmark import BENCHMARK_OPTIONEN, ModelBenchmarkRunner
    from src.infrastructure.ai.model_router import ModelProfileStore

    class Client:
        def __init__(self):
            self.optionen = []

        def chat(self, model, messages, **kwargs):
            self.optionen.append(kwargs.get("options"))
            return {"message": {"content": "{}"}}

        def loaded_models(self):
            return []

    client = Client()
    registry = SimpleNamespace(models=(SimpleNamespace(name="m"),), refresh=lambda: ())
    ergebnis = ModelBenchmarkRunner(client, registry, ModelProfileStore(tmp_path / "profile.json")).run("m")
    assert len(ergebnis.cases) == 5 and len(client.optionen) == 5
    assert all(optionen and optionen.get("num_predict") == BENCHMARK_OPTIONEN["num_predict"] for optionen in client.optionen)
    assert 0 < BENCHMARK_OPTIONEN["num_predict"] <= 4096
