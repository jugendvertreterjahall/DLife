"""API-Schlüssel der KI-Anbieter.

Windows: unverändert ``api_keys.json`` (Format v2, DPAPI-verschlüsselt) – bereits
gespeicherte Schlüssel bleiben lesbar. Andere Systeme: Schlüsselbund über den
zentralen ``SecretStore``. Ohne sicheren Speicher gelten Schlüssel nur für die
laufende Sitzung; im Klartext wird nie etwas abgelegt.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from src.infrastructure.security.secret_store import (
    SecretStore,
    WindowsDataProtector,
    atomar_schreiben,
)

# Rückwärtskompatibler Name für bestehende Importe.
_WindowsDataProtector = WindowsDataProtector


class KeyManager:
    """Stores provider keys protected by the operating system."""

    def __init__(self, data_pfad: Path):
        self.key_file = Path(data_pfad) / "api_keys.json"
        self._protector = WindowsDataProtector() if os.name == "nt" else None
        self._store = None if self._protector else SecretStore(Path(data_pfad))
        self._keys = self._laden()

    @property
    def dauerhaft(self) -> bool:
        return self._protector is not None or bool(self._store and self._store.dauerhaft)

    @property
    def speicherort(self) -> str:
        return "Windows DPAPI (verschlüsselte Datei)" if self._protector else self._store.backend_name

    def _laden(self) -> dict[str, str]:
        if self._protector is None:
            return {}
        if not self.key_file.exists():
            return {}
        try:
            payload = json.loads(self.key_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

        if isinstance(payload, dict) and payload.get("version") == 2 and isinstance(payload.get("keys"), dict):
            keys: dict[str, str] = {}
            for provider, value in payload["keys"].items():
                if not isinstance(value, str):
                    continue
                try:
                    keys[str(provider)] = self._protector.decrypt(value)
                except (OSError, ValueError):
                    # Auf einem anderen Gerät/Konto gespeichert: dieser Schlüssel
                    # ist hier nicht lesbar, die übrigen bleiben nutzbar.
                    continue
            return keys

        if not isinstance(payload, dict):
            return {}
        # Altformat (Klartext) einmalig verschlüsselt neu schreiben.
        self._keys = {
            str(provider): value
            for provider, value in payload.items()
            if isinstance(provider, str) and isinstance(value, str)
        }
        if self._keys:
            self._speichern()
        return self._keys

    def set_key(self, provider: str, key: str) -> None:
        provider = provider.strip()
        if not provider:
            raise ValueError("Provider name must not be empty")
        key = key.strip()
        if self._protector is None:
            self._store.set(f"ki/{provider}", key)
            return
        if not key:
            self._keys.pop(provider, None)
        else:
            self._keys[provider] = key
        self._speichern()

    def get_key(self, provider: str) -> str:
        if self._protector is None:
            return self._store.get(f"ki/{provider}")
        return self._keys.get(provider, "")

    def has_key(self, provider: str) -> bool:
        return bool(self.get_key(provider))

    def _speichern(self) -> None:
        payload = {
            "version": 2,
            "keys": {provider: self._protector.encrypt(key) for provider, key in self._keys.items()},
        }
        atomar_schreiben(self.key_file, json.dumps(payload, indent=2))
