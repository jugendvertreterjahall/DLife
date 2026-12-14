import json
import os
from pathlib import Path

import pytest

from KI_Module.key_manager import KeyManager


@pytest.mark.skipif(os.name != "nt", reason="The production secret store uses Windows DPAPI")
def test_keys_are_encrypted_at_rest_and_readable_by_current_user(tmp_path: Path):
    manager = KeyManager(tmp_path)
    manager.set_key("OpenAI", "local-test-secret-not-a-real-key")

    contents = (tmp_path / "api_keys.json").read_text(encoding="utf-8")
    payload = json.loads(contents)

    assert payload["version"] == 2
    assert "local-test-secret-not-a-real-key" not in contents
    assert KeyManager(tmp_path).get_key("OpenAI") == "local-test-secret-not-a-real-key"


@pytest.mark.skipif(os.name != "nt", reason="The production secret store uses Windows DPAPI")
def test_legacy_plaintext_file_is_migrated_without_losing_values(tmp_path: Path):
    key_file = tmp_path / "api_keys.json"
    key_file.write_text(json.dumps({"Llama": "legacy-test-value"}), encoding="utf-8")

    manager = KeyManager(tmp_path)

    assert manager.get_key("Llama") == "legacy-test-value"
    assert json.loads(key_file.read_text(encoding="utf-8"))["version"] == 2