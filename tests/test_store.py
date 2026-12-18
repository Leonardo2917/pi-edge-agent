import os
import tempfile
import unittest

from agent.store import Outbox


class OutboxTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "outbox.db")

    def tearDown(self):
        self.dir.cleanup()

    def test_keeps_order_and_acks(self):
        box = Outbox(self.path, max_rows=1000)
        for i in range(5):
            box.put({"n": i})
        batch = box.peek(3)
        self.assertEqual([r["n"] for _, r in batch], [0, 1, 2])
        box.ack([i for i, _ in batch])
        self.assertEqual([r["n"] for _, r in box.peek(10)], [3, 4])
        box.close()

    def test_survives_restart(self):
        box = Outbox(self.path, max_rows=1000)
        box.put({"n": 1})
        box.close()
        reopened = Outbox(self.path, max_rows=1000)
        self.assertEqual(reopened.size(), 1)
        reopened.close()

    def test_drops_oldest_when_full(self):
        box = Outbox(self.path, max_rows=100)
        for i in range(130):
            box.put({"n": i})
        self.assertEqual(box.size(), 100)
        self.assertEqual(box.dropped, 30)
        self.assertEqual(box.peek(1)[0][1]["n"], 30)
        box.close()

    def test_dead_letter_moves_records(self):
        box = Outbox(self.path, max_rows=1000)
        box.put({"n": 1})
        box.put({"n": 2})
        first = box.peek(1)[0][0]
        box.dead_letter([first], "HTTP 400")
        self.assertEqual(box.size(), 1)
        self.assertEqual(box.dead_size(), 1)
        box.close()
