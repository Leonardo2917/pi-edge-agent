"""Small HTTP server for monitoring.

GET /health -> 200 when sampling and sending loops are alive, 503 otherwise
               (used by the Docker HEALTHCHECK).
GET /status -> JSON with queue size, totals, last error, uptime...
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

log = logging.getLogger("agent.health")


def start(port: int, is_healthy: Callable[[], bool], status: Callable[[], dict]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (stdlib naming)
            if self.path == "/health":
                ok = is_healthy()
                self._json(200 if ok else 503, {"status": "ok" if ok else "unhealthy"})
            elif self.path == "/status":
                self._json(200, status())
            else:
                self._json(404, {"error": "not found"})

        def log_message(self, *args):  # keep the logs clean
            pass

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
    log.info("health server listening", extra={"port": server.server_address[1]})
    return server
