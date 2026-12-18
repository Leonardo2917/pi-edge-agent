# Pi Edge Agent

A production-ready template for running a data-collection service on a Raspberry Pi with Docker. It starts on boot, survives network and power cuts without losing data, restarts itself if it hangs, and does not wear out the SD card.

[Versión en español](README.es.md)

```mermaid
flowchart LR
  S[Sources<br/>system metrics · sensors] -->|every N s| Q[(SQLite outbox<br/>on disk)]
  Q -->|batches| F[Forwarder<br/>retries + backoff]
  F -->|HTTPS POST| B[Your backend]
  F -.->|rejected 4xx| D[(Dead letter)]
  W[Watchdog] -. exits if a loop hangs .-> R[Docker restart policy]
  H[/health · /status/]
```

## Why it exists

Field devices fail in boring ways: the Wi-Fi or 4G drops for an hour, someone pulls the plug, a sensor driver hangs, the logs fill the SD card. This template handles all of that, so the code you add only has to read your sensor.

| Problem in the field | How the agent handles it |
|---|---|
| Network down | Readings go to a SQLite outbox **before** sending. They are sent in order when the connection comes back. |
| Power cut or crash | The outbox is on disk and survives reboots; Docker starts the agent again on boot. |
| Server overloaded or down | Exponential backoff with jitter (2 s → 5 min), so a fleet coming back online does not flood the server. |
| Server rejects a batch (4xx) | The batch moves to a dead-letter table for review instead of blocking the queue forever. |
| Offline for days | The outbox has a size cap; the oldest readings are dropped first and counted. |
| A sensor or loop hangs | A watchdog exits the process and the restart policy brings it back. A bad sensor never stops the others. |
| SD card wear | WAL journal with `synchronous=NORMAL`, rotated Docker logs (3 × 5 MB), read-only container filesystem. |
| "Is it working?" | `/health` for Docker's healthcheck, `/status` with queue size, totals and the last error, and JSON logs. |

## Quick start on a Raspberry Pi

```bash
git clone https://github.com/Leonardo2917/pi-edge-agent.git
cd pi-edge-agent
./scripts/install-pi.sh        # installs Docker if needed and starts the agent
curl localhost:8080/status
```

With no `ENDPOINT_URL`, readings are printed to the logs (`docker compose logs -f agent`). Set it in `.env` to send them to your backend, then run `docker compose restart agent`.

## Try it on your computer

A fake backend that fails 30 % of the time lets you watch the retries:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

- http://localhost:8080/status: the agent (queue, sent, failed attempts)
- http://localhost:9000: what the backend received

Stop the `receiver` container for a minute and start it again: the queue grows, then drains in order.

Without Docker: `python -m agent` (Python 3.10+, no dependencies).

## Data format

The agent sends `POST` requests with `Authorization: Bearer <API_TOKEN>`:

```json
{
  "device_id": "pi-greenhouse-01",
  "records": [
    {
      "ts": 1766068512.25,
      "source": "system",
      "data": {
        "cpu_temp_c": 48.3, "cpu_pct": 7.5, "load_1m": 0.12,
        "mem_used_pct": 31.2, "disk_used_pct": 22.8,
        "uptime_s": 86400, "throttled": 0
      }
    }
  ]
}
```

Any `2xx` answer confirms the batch. `408`, `429`, `5xx` and network errors are retried. Any other `4xx` sends the batch to the dead letter.

## Add your own sensor

```python
# agent/sources.py
class MySensor:
    name = "my_sensor"

    def read(self) -> dict:
        return {"value": read_from_hardware()}

SOURCES["my_sensor"] = MySensor
```

Then set `SOURCES=system,my_sensor`.

## Configuration

All settings are environment variables (see `.env.example`). Invalid values stop the agent at startup with a list of every problem.

| Variable | Default | Description |
|---|---|---|
| `DEVICE_ID` | hostname | Device name sent with every batch |
| `SOURCES` | `system` | Comma-separated: `system`, `simulated`, or your own |
| `SAMPLE_INTERVAL_S` | `10` | Seconds between samples (fixed rate, no drift) |
| `ENDPOINT_URL` / `API_TOKEN` | | Backend URL and bearer token |
| `BATCH_SIZE` | `50` | Records per request |
| `MAX_QUEUE_ROWS` | `100000` | Max readings kept offline |
| `BACKOFF_BASE_S` / `BACKOFF_MAX_S` | `2` / `300` | Retry timing |
| `WATCHDOG_S` | `60` | Exit if a loop is stuck this long |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

## Prebuilt images

GitHub Actions runs the tests on Python 3.10 and 3.12. On every push to `main`, it also publishes a multi-arch image (`amd64`, `arm64`, `armv7`) to `ghcr.io/leonardo2917/pi-edge-agent`. To use it instead of building on the Pi, replace `build: .` with `image: ghcr.io/leonardo2917/pi-edge-agent:main` in `docker-compose.yml`.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

The tests cover the outbox (order, persistence after a restart, size cap, dead letter), retries against a real HTTP server (503 then 200, 400, server down), the backoff math, config validation and reading `/proc`.

## Project structure

```
agent/
  __main__.py   main loop, watchdog, graceful shutdown
  sources.py    system metrics (/proc, /sys) and simulated sensor
  store.py      SQLite outbox and dead letter
  sender.py     HTTP sink, retries, backoff
  health.py     /health and /status
  config.py     validated settings
  logs.py       JSON logs
receiver/       fake backend for local tests
scripts/        Raspberry Pi installer
tests/          unit and integration tests
```

## License

MIT
