"""Plattformübergreifender Speicher für Zugangsdaten.

Regel: Ein Geheimnis wird entweder vom Betriebssystem geschützt gespeichert
oder gar nicht dauerhaft. Es gibt bewusst KEINEN Klartext-Fallback.

Backends (in dieser Reihenfolge):

1. ``DpapiDateiBackend`` – Windows. Werte werden mit DPAPI für den aktuellen
   Windows-Benutzer verschlüsselt und als Datei im DLive-Datenordner abgelegt.
   Folge für den USB-Betrieb: Die Datei reist mit dem Stick, ist auf einem
   fremden Rechner/Benutzerkonto aber nicht entschlüsselbar. Das ist gewollt –
   ein verlorener Stick gibt keine API-Schlüssel preis.
2. ``KeyringBackend`` – macOS-Schlüsselbund / Linux Secret Service über das
   optionale Paket ``keyring``.
3. ``SitzungsBackend`` – nur im Arbeitsspeicher. Greift, wenn kein sicherer
   Speicher verfügbar ist; ``dauerhaft`` ist dann ``False`` und die Oberfläche
   sagt das dem Nutzer.

Grenze, ehrlich benannt: DPAPI schützt pro Windows-Konto. Mehrere DLive-Konten
unter DEMSELBEN Windows-Konto sind dadurch kryptografisch nicht gegeneinander
abgeschottet (siehe docs/SECURITY.md).
"""
from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import threading
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

DIENSTNAME = "DLive"


class SecretStoreFehler(RuntimeError):
    """Ein Geheimnis konnte nicht sicher gelesen oder gespeichert werden."""


# ---------------------------------------------------------------------------
# Windows DPAPI
# ---------------------------------------------------------------------------
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_byte))]


class WindowsDataProtector:
    """Verschlüsselt kleine Geheimnisse mit Windows DPAPI für den aktuellen Benutzer."""

    _BESCHREIBUNG = "DLive credential"
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Windows DPAPI is unavailable on this platform")
        self._crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_wchar_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptProtectData.restype = ctypes.c_int
        self._crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptUnprotectData.restype = ctypes.c_int
        self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self._kernel32.LocalFree.restype = ctypes.c_void_p

    def encrypt(self, secret: str) -> str:
        return base64.b64encode(self._transform(secret.encode("utf-8"), protect=True)).decode("ascii")

    def decrypt(self, secret: str) -> str:
        return self._transform(base64.b64decode(secret, validate=True), protect=False).decode("utf-8")

    def _transform(self, value: bytes, *, protect: bool) -> bytes:
        input_buffer = ctypes.create_string_buffer(value, len(value))
        input_blob = _DataBlob(len(value), ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_byte)))
        output_blob = _DataBlob()
        if protect:
            succeeded = self._crypt32.CryptProtectData(
                ctypes.byref(input_blob), self._BESCHREIBUNG, None, None, None,
                self._CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob),
            )
        else:
            succeeded = self._crypt32.CryptUnprotectData(
                ctypes.byref(input_blob), None, None, None, None,
                self._CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob),
            )
        if not succeeded:
            raise OSError(ctypes.get_last_error(), "Windows DPAPI operation failed")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            self._kernel32.LocalFree(output_blob.pbData)


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------
class SecretBackend(Protocol):
    name: str
    dauerhaft: bool

    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> None: ...


def atomar_schreiben(pfad: Path, text: str) -> None:
    """Schreibt eine Datei so, dass nie ein halber Stand zurückbleibt."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    temporaer = pfad.with_name(f"{pfad.name}.tmp")
    try:
        temporaer.write_text(text, encoding="utf-8")
        os.replace(temporaer, pfad)
    finally:
        if temporaer.exists():
            temporaer.unlink()


class DpapiDateiBackend:
    name = "Windows DPAPI (verschlüsselte Datei)"
    dauerhaft = True

    def __init__(self, datei: Path, protector: WindowsDataProtector | None = None) -> None:
        self._datei = datei
        self._protector = protector or WindowsDataProtector()
        self._lock = threading.RLock()

    def _laden(self) -> dict[str, str]:
        try:
            payload = json.loads(self._datei.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise SecretStoreFehler(f"Geheimnisdatei ist nicht lesbar: {self._datei.name}") from exc
        eintraege = payload.get("eintraege") if isinstance(payload, dict) else None
        return {str(k): v for k, v in eintraege.items() if isinstance(v, str)} if isinstance(eintraege, dict) else {}

    def get(self, key: str) -> str | None:
        with self._lock:
            verschluesselt = self._laden().get(key)
            if verschluesselt is None:
                return None
            try:
                return self._protector.decrypt(verschluesselt)
            except (OSError, ValueError):
                # Anderer Rechner oder anderes Windows-Konto: nicht entschlüsselbar.
                log.warning("Geheimnis '%s' ist auf diesem Gerät/Konto nicht entschlüsselbar", key)
                return None

    def set(self, key: str, value: str) -> None:
        with self._lock:
            eintraege = self._laden()
            eintraege[key] = self._protector.encrypt(value)
            atomar_schreiben(self._datei, json.dumps({"version": 1, "eintraege": eintraege}, indent=2))

    def delete(self, key: str) -> None:
        with self._lock:
            eintraege = self._laden()
            if eintraege.pop(key, None) is not None:
                atomar_schreiben(self._datei, json.dumps({"version": 1, "eintraege": eintraege}, indent=2))


class KeyringBackend:
    name = "Schlüsselbund des Betriebssystems"
    dauerhaft = True

    def __init__(self, namensraum: str) -> None:
        import keyring  # optionales Paket
        import keyring.errors

        self._keyring = keyring
        self._fehler = keyring.errors.KeyringError
        self._dienst = f"{DIENSTNAME}:{namensraum}"
        # Probezugriff: auf Systemen ohne Schlüsselbund-Dienst schlägt er fehl.
        try:
            keyring.get_password(self._dienst, "__probe__")
        except Exception as exc:
            raise SecretStoreFehler("Kein nutzbarer Schlüsselbund-Dienst vorhanden") from exc

    def get(self, key: str) -> str | None:
        try:
            return self._keyring.get_password(self._dienst, key)
        except self._fehler as exc:
            raise SecretStoreFehler("Schlüsselbund konnte nicht gelesen werden") from exc

    def set(self, key: str, value: str) -> None:
        try:
            self._keyring.set_password(self._dienst, key, value)
        except self._fehler as exc:
            raise SecretStoreFehler("Schlüsselbund konnte nicht beschrieben werden") from exc

    def delete(self, key: str) -> None:
        try:
            self._keyring.delete_password(self._dienst, key)
        except self._fehler:
            pass  # war nicht vorhanden


class SitzungsBackend:
    name = "Nur diese Sitzung (kein sicherer Speicher gefunden)"
    dauerhaft = False

    def __init__(self) -> None:
        self._werte: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self._werte.get(key)

    def set(self, key: str, value: str) -> None:
        self._werte[key] = value

    def delete(self, key: str) -> None:
        self._werte.pop(key, None)


# ---------------------------------------------------------------------------
# Fassade
# ---------------------------------------------------------------------------
class SecretStore:
    """Schlüssel/Wert-Speicher für Zugangsdaten eines Nutzers."""

    DATEINAME = "geheimnisse.json"

    def __init__(self, datenordner: Path, backend: SecretBackend | None = None) -> None:
        self._datenordner = Path(datenordner)
        self._backend = backend or self._backend_waehlen()

    def _backend_waehlen(self) -> SecretBackend:
        if os.name == "nt":
            return DpapiDateiBackend(self._datenordner / self.DATEINAME)
        try:
            return KeyringBackend(namensraum=str(self._datenordner.resolve()))
        except (ImportError, SecretStoreFehler) as exc:
            log.warning("Kein dauerhafter Geheimnisspeicher: %s", exc)
            return SitzungsBackend()

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def dauerhaft(self) -> bool:
        return self._backend.dauerhaft

    def get(self, key: str) -> str:
        return self._backend.get(key) or ""

    def has(self, key: str) -> bool:
        return bool(self.get(key))

    def set(self, key: str, value: str) -> None:
        key = key.strip()
        if not key:
            raise ValueError("Schlüsselname darf nicht leer sein")
        if value:
            self._backend.set(key, value)
        else:
            self._backend.delete(key)

    def delete(self, key: str) -> None:
        self._backend.delete(key)


_stores: dict[Path, SecretStore] = {}
_stores_lock = threading.Lock()


def secret_store(datenordner: Path | None = None) -> SecretStore:
    """Gemeinsam genutzter Store je Datenordner (Standard: angemeldeter Nutzer)."""
    from src.core.paths import user_data_dir

    ordner = Path(datenordner) if datenordner is not None else user_data_dir()
    with _stores_lock:
        if ordner not in _stores:
            _stores[ordner] = SecretStore(ordner)
        return _stores[ordner]
