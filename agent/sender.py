"""Sends batches from the outbox to the server, with retries.

- 2xx: records are removed from the outbox.
- Network errors, timeouts, 408, 429 and 5xx: retried with exponential
  backoff and jitter, so hundreds of devices coming back online at the
  same time do not hammer the server together.
- Other 4xx: the server will never accept that batch, so it goes to the
  dead-letter table instead of blocking the queue forever.
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
import urllib.error
import urllib.request
from typing import Callable

from .store import Outbox

log = logging.getLogger("agent.sender")


class SendError(Exception):
    def __init__(self, message: str, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class HttpSink:
    def __init__(self, url: str, token: str = "", timeout_s: float = 10, user_agent: str = "pi-edge-agent"):
        self.url = url
        self.token = token
        self.timeout_s = timeout_s
        self.user_agent = user_agent

    def send(self, device_id: str, records: list[dict]) -> None:
        body = json.dumps({"device_id": device_id, "records": records}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", self.user_agent)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as res:
                res.read()
        except urllib.error.HTTPError as e:
            retryable = e.code in (408, 429) or e.code >= 500
            raise SendError(f"HTTP {e.code}", retryable) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise SendError(f"network error: {reason}", retryable=True) from None


class StdoutSink:
    """No server configured: prints each batch. Useful for a first test on the Pi."""

    def send(self, device_id: str, records: list[dict]) -> None:
        print(json.dumps({"device_id": device_id, "records": records}), flush=True)


def backoff_delay(attempt: int, base: float, cap: float, rnd: Callable[[], float] = random.random) -> float:
    """Exponential backoff with 'equal jitter': between half and all of the capped delay."""
    delay = min(cap, base * (2 ** attempt))
    return delay / 2 + rnd() * delay / 2


class Stats:
    def __init__(self):
        self._lock = threading.Lock()
        self.sent_total = 0
        self.failed_attempts = 0
        self.dead_lettered = 0
        self.last_success_ts: float | None = None
        self.last_error: str | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "sent_total": self.sent_total,
                "failed_attempts": self.failed_attempts,
                "dead_lettered": self.dead_lettered,
                "last_success_ts": self.last_success_ts,
                "last_error": self.last_error,
            }

    def update(self, **changes) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(self, key, value)


class Forwarder(threading.Thread):
    def __init__(self, outbox: Outbox, sink, device_id: str, batch_size: int,
                 backoff_base_s: float, backoff_max_s: float, stop: threading.Event):
        super().__init__(name="forwarder", daemon=True)
        self.outbox = outbox
        self.sink = sink
        self.device_id = device_id
        self.batch_size = batch_size
        self.base = backoff_base_s
        self.cap = backoff_max_s
        self.stop_event = stop
        self.stats = Stats()
        self.heartbeat = time.monotonic()
        self._attempt = 0

    def send_once(self) -> bool:
        """Sends one batch. Returns True if there may be more to send right away."""
        batch = self.outbox.peek(self.batch_size)
        if not batch:
            return False
        ids = [i for i, _ in batch]
        try:
            self.sink.send(self.device_id, [r for _, r in batch])
        except SendError as e:
            s = self.stats
            if e.retryable:
                self._attempt += 1
                s.update(failed_attempts=s.failed_attempts + 1, last_error=str(e))
                raise
            self.outbox.dead_letter(ids, str(e))
            s.update(dead_lettered=s.dead_lettered + len(ids), last_error=str(e))
            log.error("batch rejected, moved to dead letter", extra={"records": len(ids), "error": str(e)})
            return True
        self.outbox.ack(ids)
        if self._attempt:
            log.info("connection restored", extra={"after_attempts": self._attempt})
        self._attempt = 0
        s = self.stats
        s.update(sent_total=s.sent_total + len(ids), last_success_ts=time.time(), last_error=None)
        log.debug("batch sent", extra={"records": len(ids)})
        return len(batch) == self.batch_size

    def _sleep(self, seconds: float) -> None:
        """Waits in small steps so long backoffs still count as 'alive' for the watchdog."""
        end = time.monotonic() + seconds
        while not self.stop_event.is_set():
            self.heartbeat = time.monotonic()
            left = end - self.heartbeat
            if left <= 0:
                return
            self.stop_event.wait(min(1.0, left))

    def run(self) -> None:
        while not self.stop_event.is_set():
            self.heartbeat = time.monotonic()
            try:
                more = self.send_once()
                if not more:
                    self._sleep(1)
            except SendError as e:
                delay = backoff_delay(self._attempt - 1, self.base, self.cap)
                log.warning(
                    "send failed, will retry",
                    extra={"error": str(e), "attempt": self._attempt,
                           "retry_in_s": round(delay, 1), "queued": self.outbox.size()},
                )
                self._sleep(delay)
            except Exception:  # never let the thread die silently
                log.exception("unexpected error in forwarder")
                self._sleep(5)

    def drain(self, timeout_s: float) -> None:
        """Best-effort final flush on shutdown."""
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            try:
                if not self.send_once():
                    return
            except SendError:
                return
