import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent.sender import Forwarder, HttpSink, SendError, backoff_delay
from agent.store import Outbox


class FakeServer:
    """Answers with the next status code in `codes` (then 200) and records what it got."""

    def __init__(self, codes):
        self.codes = list(codes)
        self.batches = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code = outer.codes.pop(0) if outer.codes else 200
                if code == 200:
                    outer.batches.append(body)
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/ingest"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class BackoffTest(unittest.TestCase):
    def test_grows_and_is_capped(self):
        self.assertEqual(backoff_delay(0, 2, 300, rnd=lambda: 1), 2)
        self.assertEqual(backoff_delay(3, 2, 300, rnd=lambda: 1), 16)
        self.assertEqual(backoff_delay(20, 2, 300, rnd=lambda: 1), 300)

    def test_jitter_stays_between_half_and_full(self):
        self.assertEqual(backoff_delay(3, 2, 300, rnd=lambda: 0), 8)


class ForwarderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.box = Outbox(os.path.join(self.dir.name, "o.db"), max_rows=1000)
        for i in range(3):
            self.box.put({"n": i})

    def tearDown(self):
        self.box.close()
        self.dir.cleanup()

    def forwarder(self, url):
        return Forwarder(self.box, HttpSink(url, timeout_s=2), "dev-1", 10, 1, 10, threading.Event())

    def test_retries_server_errors_without_losing_data(self):
        server = FakeServer([503])
        fwd = self.forwarder(server.url)
        with self.assertRaises(SendError) as ctx:
            fwd.send_once()
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(self.box.size(), 3)  # still queued
        fwd.send_once()
        self.assertEqual(self.box.size(), 0)
        self.assertEqual(server.batches[0]["device_id"], "dev-1")
        self.assertEqual([r["n"] for r in server.batches[0]["records"]], [0, 1, 2])
        self.assertEqual(fwd.stats.snapshot()["sent_total"], 3)
        server.close()

    def test_rejected_batch_goes_to_dead_letter(self):
        server = FakeServer([400])
        fwd = self.forwarder(server.url)
        fwd.send_once()
        self.assertEqual(self.box.size(), 0)
        self.assertEqual(self.box.dead_size(), 3)
        server.close()

    def test_server_down_is_retryable(self):
        with socket.socket() as s:  # find a port nobody listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        fwd = self.forwarder(f"http://127.0.0.1:{port}/ingest")
        with self.assertRaises(SendError) as ctx:
            fwd.send_once()
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(self.box.size(), 3)
