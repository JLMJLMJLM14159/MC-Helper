import datetime
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import history
import logbuf


class HistoryTests(unittest.TestCase):
    def setUp(self):
        history.configure(Path(tempfile.mkdtemp()) / "downloads.json")

    def test_totals_by_day(self):
        d = datetime.date(2026, 12, 1)
        history.record("a", 5 << 20, 10, today=d)
        history.record("b", 3 << 20, 2, today=d)
        history.record("old", 7 << 20, 2, today=d - datetime.timedelta(days=6))
        history.record("older", 11 << 20, 2, today=d - datetime.timedelta(days=20))
        s = history.summary(today=d)
        self.assertEqual((s["today"], s["week"], s["month"]), (8 << 20, 15 << 20, 26 << 20))
        self.assertEqual(s["days"][0], {"day": "2026-12-01", "bytes": 8 << 20})
        self.assertIn("Downloaded 3.0 MB in 2s (1.5 MB/s) — b", [l["text"] for l in logbuf.since(0)])

    def test_nothing_downloaded_is_not_recorded(self):
        history.record("x", 0, 5)
        self.assertEqual(history.summary()["today"], 0)


if __name__ == "__main__":
    unittest.main()
