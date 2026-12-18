"""Test server that plays the role of your backend.

POST /ingest  accepts batches from the agent. Set FAIL_RATE (0-1) to make it
              randomly answer 503, so you can watch the agent retry.
GET  /        shows how many records arrived per device.
"""

import json
import os
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAIL_RATE = float(os.getenv("FAIL_RATE", "0"))
TOKEN = os.getenv("API_TOKEN", "")
PORT = int(os.getenv("PORT", "9000"))

received: dict[str, int] = {}
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        with lock:
            self._reply(200, {"received": dict(received), "fail_rate": FAIL_RATE})

    def do_POST(self):  # noqa: N802
        if self.path != "/ingest":
            return self._reply(404, {"error": "not found"})
        if TOKEN and self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._reply(401, {"error": "bad token"})
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length))
            device, records = payload["device_id"], payload["records"]
        except (ValueError, KeyError):
            return self._reply(400, {"error": "bad payload"})
        if random.random() < FAIL_RATE:
            return self._reply(503, {"error": "simulated outage"})
        with lock:
            received[device] = received.get(device, 0) + len(records)
            total = received[device]
        print(f"{device}: +{len(records)} records (total {total})", flush=True)
        self._reply(200, {"accepted": len(records)})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"receiver listening on :{PORT} (fail rate {FAIL_RATE})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
