"""Configuration from environment variables, validated at startup.

A bad value stops the agent with a clear message listing every problem,
instead of failing later in the field.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from typing import Mapping

from .sources import SOURCES


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    device_id: str
    sources: tuple[str, ...]
    sample_interval_s: float
    sink: str  # "http" or "stdout"
    endpoint_url: str
    api_token: str
    batch_size: int
    data_dir: str
    max_queue_rows: int
    backoff_base_s: float
    backoff_max_s: float
    health_port: int
    watchdog_s: float
    log_level: str


def load(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    errors: list[str] = []

    def num(name: str, default: float, low: float, high: float, cast=float):
        raw = env.get(name, "").strip()
        if raw == "":
            return cast(default)
        try:
            value = cast(raw)
        except ValueError:
            errors.append(f"{name}={raw!r} is not a number")
            return cast(default)
        if not low <= value <= high:
            errors.append(f"{name}={value} must be between {low} and {high}")
        return value

    device_id = env.get("DEVICE_ID", "").strip() or socket.gethostname()
    sources = tuple(s.strip() for s in env.get("SOURCES", "system").split(",") if s.strip())
    for s in sources:
        if s not in SOURCES:
            errors.append(f"unknown source {s!r} (available: {', '.join(SOURCES)})")
    if not sources:
        errors.append("SOURCES must list at least one source")

    sink = env.get("SINK", "").strip().lower() or ("http" if env.get("ENDPOINT_URL") else "stdout")
    endpoint = env.get("ENDPOINT_URL", "").strip()
    if sink not in ("http", "stdout"):
        errors.append(f"SINK={sink!r} must be 'http' or 'stdout'")
    if sink == "http" and not endpoint.startswith(("http://", "https://")):
        errors.append("ENDPOINT_URL must start with http:// or https:// when SINK=http")

    sample = num("SAMPLE_INTERVAL_S", 10, 0.2, 86400)
    base = num("BACKOFF_BASE_S", 2, 0.1, 3600)
    cap = num("BACKOFF_MAX_S", 300, 1, 86400)
    if base > cap:
        errors.append("BACKOFF_BASE_S cannot be bigger than BACKOFF_MAX_S")

    watchdog = num("WATCHDOG_S", max(60, sample * 6), 5, 86400)
    if watchdog < sample * 2:
        errors.append("WATCHDOG_S must be at least twice SAMPLE_INTERVAL_S")

    level = env.get("LOG_LEVEL", "INFO").strip().upper()
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        errors.append(f"LOG_LEVEL={level!r} must be DEBUG, INFO, WARNING or ERROR")

    cfg = Config(
        device_id=device_id,
        sources=sources,
        sample_interval_s=sample,
        sink=sink,
        endpoint_url=endpoint,
        api_token=env.get("API_TOKEN", "").strip(),
        batch_size=num("BATCH_SIZE", 50, 1, 5000, int),
        data_dir=env.get("DATA_DIR", "./data").strip(),
        max_queue_rows=num("MAX_QUEUE_ROWS", 100_000, 100, 10_000_000, int),
        backoff_base_s=base,
        backoff_max_s=cap,
        health_port=num("HEALTH_PORT", 8080, 0, 65535, int),
        watchdog_s=watchdog,
        log_level=level,
    )
    if errors:
        raise ConfigError("invalid configuration:\n  - " + "\n  - ".join(errors))
    return cfg
