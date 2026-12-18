"""Servidor HTTP mínimo para healthcheck (pensado para Coolify/Docker)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class HealthServer:
    def __init__(self, port: int) -> None:
        self._port = port
        self._state = {
            "status": "starting",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "last_cycle_at": None,
            "cycles_completed": 0,
            "merged_total": 0,
            "last_error": None,
        }
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def update(self, cycle: bool = False, **fields: object) -> None:
        """Actualiza el estado; solo los ciclos completados tocan ``last_cycle_at``."""
        with self._lock:
            self._state.update(fields)
            if cycle:
                self._state["last_cycle_at"] = datetime.now(timezone.utc).isoformat()

    @property
    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self) -> None:
        health = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (API de http.server)
                if self.path != "/healthz":
                    self.send_error(404)
                    return
                body = json.dumps(health.snapshot).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt: str, *args: object) -> None:
                return  # silenciar logs de acceso

        self._server = ThreadingHTTPServer(("0.0.0.0", self._port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, name="healthz", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server = None
