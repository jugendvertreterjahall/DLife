from src.infrastructure.ai.model_registry import OllamaModelRegistry


class OllamaClientFixture:
    def list_models(self):
        return [{"name": "qwen-coder:latest", "digest": "abc", "size": 1000}]

    def loaded_models(self):
        return [{"name": "qwen-coder:latest", "size_vram": 900}]

    def show_model(self, name):
        assert name == "qwen-coder:latest"
        return {
            "details": {"family": "qwen2", "quantization_level": "Q4_K_M"},
            "model_info": {
                "general.tags": ["code", "chat"],
                "general.base_model.0.name": "Qwen Coder 7B",
                "general.parameter_count": 7_000_000_000,
                "qwen2.context_length": 32_768,
            },
        }


def test_refresh_uses_live_metadata_for_registry_records():
    registry = OllamaModelRegistry(OllamaClientFixture())

    models = registry.refresh()

    assert len(models) == 1
    model = models[0]
    assert model.name == "qwen-coder:latest"
    assert model.family == "qwen2"
    assert model.parameter_count == 7_000_000_000
    assert model.context_length == 32_768
    assert model.quantization == "Q4_K_M"
    assert model.capabilities == ("coding",)
    assert model.capability_evidence
    assert model.loaded is True
    assert model.vram_bytes == 900


def test_refresh_without_metadata_does_not_invent_capabilities():
    registry = OllamaModelRegistry(OllamaClientFixture())

    model = registry.refresh(inspect_metadata=False)[0]

    assert model.capabilities == ()
    assert model.context_length is None