"""Entry point: python -m agent"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time

from . import __version__, config as config_mod, logs
from .health import start as start_health
from .sender import Forwarder, HttpSink, StdoutSink
from .sources import build as build_sources
from .store import Outbox

log = logging.getLogger("agent")


class Agent:
    def __init__(self, cfg: config_mod.Config):
        self.cfg = cfg
        os.makedirs(cfg.data_dir, exist_ok=True)
        self.outbox = Outbox(os.path.join(cfg.data_dir, "outbox.db"), cfg.max_queue_rows)
        self.sources = build_sources(cfg.sources)
        sink = (
            HttpSink(cfg.endpoint_url, cfg.api_token, user_agent=f"pi-edge-agent/{__version__}")
            if cfg.sink == "http"
            else StdoutSink()
        )
        self.stop = threading.Event()
        self.forwarder = Forwarder(
            self.outbox, sink, cfg.device_id, cfg.batch_size,
            cfg.backoff_base_s, cfg.backoff_max_s, self.stop,
        )
        self.started = time.time()
        self.heartbeat = time.monotonic()
        self.samples = 0

    # ---- health
    def _stale(self, beat: float) -> bool:
        return time.monotonic() - beat > self.cfg.watchdog_s

    def is_healthy(self) -> bool:
        return not self._stale(self.heartbeat) and not self._stale(self.forwarder.heartbeat)

    def status(self) -> dict:
        return {
            "device_id": self.cfg.device_id,
            "version": __version__,
            "uptime_s": int(time.time() - self.started),
            "healthy": self.is_healthy(),
            "sources": list(self.cfg.sources),
            "sink": self.cfg.sink,
            "samples_taken": self.samples,
            "queued": self.outbox.size(),
            "dead_letter": self.outbox.dead_size(),
            "dropped_oldest": self.outbox.dropped,
            **self.forwarder.stats.snapshot(),
        }

    def _watchdog(self) -> None:
        """If a loop hangs (stuck driver, deadlock...), exit so Docker restarts the container."""
        while not self.stop.wait(5):
            if not self.is_healthy():
                log.critical("watchdog: a loop stopped responding, exiting to be restarted")
                logging.shutdown()
                os._exit(3)

    # ---- main loop
    def sample(self) -> None:
        ts = time.time()
        for src in self.sources:
            try:
                data = src.read()
            except Exception as e:  # one bad sensor must not stop the others
                log.error("source failed", extra={"source": src.name, "error": repr(e)})
                continue
            self.outbox.put({"ts": round(ts, 3), "source": src.name, "data": data})
        self.samples += 1

    def run(self) -> None:
        cfg = self.cfg
        log.info(
            "agent starting",
            extra={"version": __version__, "device_id": cfg.device_id, "sources": list(cfg.sources),
                   "sink": cfg.sink, "interval_s": cfg.sample_interval_s, "queued": self.outbox.size()},
        )
        if cfg.health_port:
            start_health(cfg.health_port, self.is_healthy, self.status)
        self.forwarder.start()
        threading.Thread(target=self._watchdog, name="watchdog", daemon=True).start()

        next_at = time.monotonic()
        while not self.stop.is_set():
            self.heartbeat = time.monotonic()
            self.sample()
            # fixed rate, no drift: schedule from the plan, not from "now"
            next_at += cfg.sample_interval_s
            delay = next_at - time.monotonic()
            if delay < 0:
                next_at = time.monotonic()
                delay = 0
            self.stop.wait(delay)

        log.info("stopping, sending what is left", extra={"queued": self.outbox.size()})
        self.forwarder.join(timeout=15)
        self.forwarder.drain(timeout_s=5)
        log.info("stopped", extra={"queued": self.outbox.size()})
        self.outbox.close()


def main() -> None:
    try:
        cfg = config_mod.load()
    except config_mod.ConfigError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    logs.setup(cfg.log_level)
    agent = Agent(cfg)
    signal.signal(signal.SIGTERM, lambda *_: agent.stop.set())
    signal.signal(signal.SIGINT, lambda *_: agent.stop.set())
    agent.run()


if __name__ == "__main__":
    main()
