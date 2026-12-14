"""Nachgebaute Ollama-Schnittstelle für Tests (E41) – lokal, ohne Modelle, ohne Internet.

Modellnamen steuern das Verhalten von ``/api/pull``:
* ``ok:…``       – zwei Teile (1000 + 500 Bytes), danach Erfolg
* ``langsam:…``  – 400 kleine Schritte à 20 ms (für Abbruchtests)
* ``fehlt:…``    – Ollama meldet „file does not exist“
* ``voll:…``     – erst Fortschritt, dann „no space left on device“
Alles andere verhält sich wie ``ok:…``.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class OllamaAttrappe:
    def __init__(self, modelle: tuple[str, ...] = ("llama3.2:3b",), version: str = "0.40.22"):
        self.modelle = list(modelle)
        self.version = version
        self.anfragen: list[tuple[str, str]] = []
        self.pulls: list[str] = []
        self.abgebrochen: list[str] = []
        self.fertig: list[str] = []
        attrappe = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, daten: dict, status: int = 200) -> None:
                roh = json.dumps(daten).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(roh)))
                self.end_headers()
                self.wfile.write(roh)

            def do_GET(self):
                attrappe.anfragen.append(("GET", self.path))
                if self.path == "/api/version":
                    self._json({"version": attrappe.version})
                elif self.path == "/api/tags":
                    self._json({"models": [{"name": m, "model": m, "size": 2_000_000_000} for m in attrappe.modelle]})
                elif self.path == "/api/ps":
                    self._json({"models": []})
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                laenge = int(self.headers.get("Content-Length") or 0)
                koerper = json.loads(self.rfile.read(laenge) or b"{}")
                attrappe.anfragen.append(("POST", self.path))
                if self.path == "/api/show":
                    self._json({"details": {}, "model_info": {}})
                    return
                if self.path != "/api/pull":
                    self._json({"error": "not found"}, 404)
                    return
                name = str(koerper.get("model") or koerper.get("name") or "")
                attrappe.pulls.append(name)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()

                def senden(zeile: dict) -> None:
                    self.wfile.write((json.dumps(zeile) + "\n").encode())
                    self.wfile.flush()

                try:
                    senden({"status": "pulling manifest"})
                    if name.startswith("fehlt:"):
                        senden({"error": "pull model manifest: file does not exist"})
                        return
                    if name.startswith("langsam:"):
                        for schritt in range(400):
                            senden({"status": "pulling aaa", "digest": "sha256:aaa", "total": 400,
                                    "completed": schritt})
                            time.sleep(0.02)
                    else:
                        for fertig in (0, 250, 600, 1000):
                            senden({"status": "pulling aaa", "digest": "sha256:aaa", "total": 1000, "completed": fertig})
                        if name.startswith("voll:"):
                            senden({"error": "write /models/blobs/sha256-aaa-partial: no space left on device"})
                            return
                        for fertig in (0, 500):
                            senden({"status": "pulling bbb", "digest": "sha256:bbb", "total": 500, "completed": fertig})
                    senden({"status": "verifying sha256 digest"})
                    senden({"status": "writing manifest"})
                    senden({"status": "success"})
                    attrappe.modelle.append(name)
                    attrappe.fertig.append(name)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    attrappe.abgebrochen.append(name)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):  # Rückgabe: die laufende Attrappe
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def warten(self, bedingung, sekunden: float = 10.0) -> bool:
        ende = time.monotonic() + sekunden
        while time.monotonic() < ende:
            if bedingung():
                return True
            time.sleep(0.02)
        return False
