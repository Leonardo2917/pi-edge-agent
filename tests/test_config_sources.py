import os
import tempfile
import unittest

from agent.config import ConfigError, load
from agent.sources import SystemSource


class ConfigTest(unittest.TestCase):
    def test_defaults_print_to_stdout(self):
        cfg = load({"DEVICE_ID": "pi-1"})
        self.assertEqual(cfg.sink, "stdout")
        self.assertEqual(cfg.sources, ("system",))
        self.assertEqual(cfg.sample_interval_s, 10)

    def test_endpoint_switches_to_http(self):
        cfg = load({"ENDPOINT_URL": "https://example.com/ingest"})
        self.assertEqual(cfg.sink, "http")

    def test_lists_every_problem(self):
        with self.assertRaises(ConfigError) as ctx:
            load({"SOURCES": "system,camera", "SAMPLE_INTERVAL_S": "abc", "SINK": "http"})
        msg = str(ctx.exception)
        self.assertIn("unknown source 'camera'", msg)
        self.assertIn("SAMPLE_INTERVAL_S", msg)
        self.assertIn("ENDPOINT_URL", msg)


class SystemSourceTest(unittest.TestCase):
    def test_reads_proc_files(self):
        with tempfile.TemporaryDirectory() as proc:
            def write(name, text):
                with open(os.path.join(proc, name), "w") as f:
                    f.write(text)

            write("meminfo", "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 250 kB\n")
            write("uptime", "1234.56 999.0\n")
            write("stat", "cpu  100 0 100 800 0 0 0 0\n")
            src = SystemSource(proc=proc, disk_path=proc)

            first = src.read()
            self.assertIsNone(first["cpu_pct"])  # needs two samples
            self.assertEqual(first["mem_used_pct"], 75.0)
            self.assertEqual(first["uptime_s"], 1234)

            write("stat", "cpu  150 0 150 900 0 0 0 0\n")  # +100 busy, +100 idle
            self.assertEqual(src.read()["cpu_pct"], 50.0)
