from __future__ import annotations

import os
import json
import threading
from threading import Event
from typing import Any
from urllib.parse import urljoin

import requests


class OllamaError(RuntimeError):
    """Raised when the local Ollama API cannot provide a valid response."""


class OllamaCancelled(OllamaError):
    """Raised when an active Ollama generation is cancelled by the user."""


class OllamaClient:
    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 10.0,
        inference_timeout: float = 600.0,
    ):
        self.base_url = (base_url or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.timeout = timeout
        self.inference_timeout = inference_timeout
        self.session = requests.Session()
        self.session.trust_env = False
        self._active_response = None
        self._active_response_lock = threading.Lock()
        self._generation_lock = threading.Lock()
        self._managed_model: str | None = None

    def _request(
        self,
        method: str,
        endpoint: str,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        url = urljoin(f"{self.base_url}/", endpoint.lstrip("/"))
        try:
            response = self.session.request(method, url, timeout=timeout or self.timeout, **kwargs)
            response.raise_for_status()
            result = response.json()
        except requests.RequestException as exc:
            raise OllamaError(f"Ollama API request failed for {endpoint}: {exc}") from exc
        except ValueError as exc:
            raise OllamaError(f"Ollama returned invalid JSON for {endpoint}") from exc

        if not isinstance(result, dict):
            raise OllamaError(f"Ollama returned an invalid response for {endpoint}")
        return result

    def version(self, timeout: float = 2.0) -> str:
        """Version der laufenden Ollama-Laufzeit; wirft ``OllamaError``, wenn sie nicht erreichbar ist (E41)."""
        return str(self._request("GET", "/api/version", timeout=timeout).get("version") or "")

    def pull(self, name: str, on_progress: Any = None, cancel_event: Event | None = None) -> None:
        """Lädt ein Modell aus dem Ollama-Verzeichnis (E41 – nur auf ausdrücklichen Wunsch des Nutzers).

        ``on_progress(zeile)`` bekommt jede Statuszeile von Ollama (``status``, ``digest``, ``total``, ``completed``).
        ``cancel_event`` bricht ab: Die Verbindung wird geschlossen, Ollama beendet den Download; bereits geladene Teile
        bleiben in Ollamas Zwischenspeicher und werden beim nächsten Versuch fortgesetzt. Ein Fehler von Ollama
        (``{"error": …}``) wird als ``OllamaError`` mit dessen Text weitergegeben."""
        if not name.strip():
            raise ValueError("A model name is required")
        url = urljoin(f"{self.base_url}/", "api/pull")
        try:
            response = self.session.post(url, json={"model": name, "stream": True}, stream=True,
                                         timeout=(5, self.inference_timeout))
            response.raise_for_status()
        except requests.RequestException as exc:
            raise OllamaError(f"Ollama pull request failed: {exc}") from exc
        with self._active_response_lock:
            self._active_response = response
        try:
            for line in response.iter_lines(decode_unicode=True):
                if cancel_event is not None and cancel_event.is_set():
                    raise OllamaCancelled("Ollama pull cancelled")
                if not line:
                    continue
                if isinstance(line, bytes):
                    line = line.decode("utf-8")
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise OllamaError("Ollama returned invalid streaming JSON") from exc
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise OllamaError(str(chunk["error"]))
                if on_progress is not None:
                    on_progress(chunk)
                if chunk.get("status") == "success":
                    return
            if cancel_event is not None and cancel_event.is_set():
                raise OllamaCancelled("Ollama pull cancelled")
            raise OllamaError("Ollama hat den Download ohne Erfolgsmeldung beendet.")
        except OllamaCancelled:
            raise
        except requests.RequestException as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise OllamaCancelled("Ollama pull cancelled") from exc
            raise OllamaError(f"Ollama pull failed: {exc}") from exc
        finally:
            with self._active_response_lock:
                if self._active_response is response:
                    self._active_response = None
            response.close()

    def list_models(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/api/tags")
        models = result.get("models", [])
        if not isinstance(models, list):
            raise OllamaError("Ollama /api/tags response did not contain a model list")
        return [model for model in models if isinstance(model, dict)]

    def show_model(self, name: str) -> dict[str, Any]:
        return self._request("POST", "/api/show", json={"model": name, "verbose": True})

    def loaded_models(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/api/ps")
        models = result.get("models", [])
        if not isinstance(models, list):
            raise OllamaError("Ollama /api/ps response did not contain a model list")
        return [model for model in models if isinstance(model, dict)]

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | str | None = None,
        options: dict[str, Any] | None = None,
        stream: bool = False,
        on_token: Any = None,
        cancel_event: Event | None = None,
        think: bool | None = None,
    ) -> dict[str, Any]:
        """``think``: nur wenn gesetzt, wird ``think`` an Ollama gesendet (False = Denkphase aus); sonst gilt der
        Standard des Modells. Von einer Denkphase wird nur die Länge zurückgegeben (``denk_zeichen``), nie der Text."""
        if not model.strip():
            raise ValueError("A model name is required")
        if not messages or any(not isinstance(message, dict) for message in messages):
            raise ValueError("At least one valid chat message is required")

        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if tools:
            payload["tools"] = tools
        if response_format is not None:
            payload["format"] = response_format
        if options:
            payload["options"] = options
        if think is not None:
            payload["think"] = bool(think)
        if cancel_event is not None and not stream:
            stream = True
        with self._generation_lock:
            self._prepare_model(model)
            self._managed_model = model
            if stream:
                result = self._stream_chat(payload, on_token=on_token, cancel_event=cancel_event)
            else:
                result = self._request("POST", "/api/chat", timeout=self.inference_timeout, json=payload)
                nachricht = result.get("message") if isinstance(result, dict) else None
                if isinstance(nachricht, dict):
                    result["denk_zeichen"] = len(str(nachricht.pop("thinking", "") or ""))
            self._managed_model = model
            return result

    def _prepare_model(self, requested_model: str) -> None:
        previous_model = self._managed_model
        if not previous_model or previous_model == requested_model:
            return
        loaded = self.loaded_models()
        if any(item.get("name") == previous_model for item in loaded):
            self._request(
                "POST",
                "/api/generate",
                timeout=self.timeout,
                json={"model": previous_model, "prompt": "", "stream": False, "keep_alive": 0},
            )
        self._managed_model = None

    def cancel_current_request(self) -> None:
        with self._active_response_lock:
            response = self._active_response
        if response is not None:
            response.close()

    def _stream_chat(
        self,
        payload: dict[str, Any],
        *,
        on_token: Any = None,
        cancel_event: Event | None = None,
    ) -> dict[str, Any]:
        url = urljoin(f"{self.base_url}/", "api/chat")
        content_parts: list[str] = []
        tool_calls: dict[int, dict[str, Any]] = {}
        final_chunk: dict[str, Any] = {}
        denk_zeichen = 0                   # nur die Länge der Denkphase (``message.thinking``), der Text wird verworfen
        try:
            response = self.session.post(
                url,
                json={**payload, "stream": True},
                stream=True,
                timeout=(5, self.inference_timeout),
            )
            response.raise_for_status()
            with self._active_response_lock:
                self._active_response = response
            self._managed_model = payload["model"]
            for line in response.iter_lines(decode_unicode=True):
                if cancel_event is not None and cancel_event.is_set():
                    raise OllamaCancelled("Ollama generation cancelled")
                if not line:
                    continue
                if isinstance(line, bytes):
                    line = line.decode("utf-8")
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise OllamaError("Ollama returned invalid streaming JSON") from exc
                message = chunk.get("message", {})
                denk_zeichen += len(str(message.get("thinking", "") or ""))
                fragment = message.get("content", "")
                if fragment:
                    content_parts.append(fragment)
                    if on_token is not None:
                        on_token(fragment)
                for index, call in enumerate(message.get("tool_calls", [])):
                    _merge_streamed_tool_call(tool_calls, call, index)
                if chunk.get("done"):
                    final_chunk = chunk
            if cancel_event is not None and cancel_event.is_set():
                raise OllamaCancelled("Ollama generation cancelled")
        except OllamaCancelled:
            raise
        except requests.RequestException as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise OllamaCancelled("Ollama generation cancelled") from exc
            raise OllamaError(f"Ollama streaming request failed: {exc}") from exc
        finally:
            with self._active_response_lock:
                self._active_response = None
            if "response" in locals():
                response.close()

        message_result: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(content_parts),
        }
        if tool_calls:
            message_result["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
        final_chunk["model"] = final_chunk.get("model", payload["model"])
        final_chunk["message"] = message_result
        final_chunk["denk_zeichen"] = denk_zeichen
        return final_chunk


def _merge_streamed_tool_call(
    tool_calls: dict[int, dict[str, Any]],
    fragment: dict[str, Any],
    default_index: int,
) -> None:
    index = fragment.get("index", default_index)
    target = tool_calls.setdefault(index, {"type": "function", "function": {"name": "", "arguments": ""}})
    function = fragment.get("function", {})
    name = function.get("name")
    if name:
        target["function"]["name"] += name
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        target["function"]["arguments"] += arguments
    elif isinstance(arguments, dict):
        current = target["function"].get("arguments")
        target["function"]["arguments"] = {**(current if isinstance(current, dict) else {}), **arguments}