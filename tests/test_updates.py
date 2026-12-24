"""Tests for the new-version check. Nothing here goes online."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "package/usr/lib/retro-meter"))
from PyQt5.QtCore import QCoreApplication, QTimer

import updates

app = QCoreApplication.instance() or QCoreApplication(sys.argv)


class UpdatesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "new", "updates.json")
        self.calls, self.answers, self.latest = 0, [], "2.0"

    def make(self, version="1.9"):
        def fetch():
            self.calls += 1
            if isinstance(self.latest, Exception):
                raise self.latest
            return self.latest
        u = updates.Updates(version, self.path, fetch=fetch)
        u.checked.connect(lambda *a: self.answers.append(a))
        return u

    def look(self, u, asked=False):
        self.answers.clear()
        u.look(asked)
        end = time.time() + 5
        while u.busy and time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        self.assertFalse(u.busy)
        return self.answers[-1] if self.answers else None

    def test_numbers(self):
        for a, b in (("1.10", "1.9"), ("2", "1.9.9"), ("1.3.1", "1.3")):
            self.assertTrue(updates.newer(a, b))
            self.assertFalse(updates.newer(b, a))
        self.assertFalse(updates.newer("1.3.0", "1.3"))

    def test_answer_is_not_trusted(self):
        self.assertEqual(updates.read_release(b'{"tag_name": "v1.4.0"}'), "1.4.0")
        self.assertEqual(updates.read_release(b'{"tag_name": "1.4"}'), "1.4")
        for bad in (b"", b"<html>", b"[]", b"{}", b'{"tag_name": 4}', b'{"tag_name": "1.4<b>"}', b'{"tag_name": "1.4\\n"}', b"\xff"):
            with self.assertRaises(ValueError, msg=bad):
                updates.read_release(bad)

    def test_once_a_day_and_remembered(self):
        self.assertEqual(self.look(self.make()), ("2.0", False, True))
        u = self.make()
        self.assertEqual(self.look(u), ("2.0", False, True))
        self.assertEqual(self.calls, 1)
        u.state["next"] = time.time() - 1
        self.look(u)
        self.assertEqual(self.calls, 2)
        u.state["set"] = time.time() + 9999     # the clock was set back
        self.look(u)
        self.assertEqual(self.calls, 3)

    def test_old_news_ends_after_upgrading(self):
        self.look(self.make())
        self.assertEqual(self.make("2.0").news(), "")

    def test_offline(self):
        self.latest = OSError("offline")
        u = self.make()
        self.assertEqual(self.look(u), ("", False, False))
        self.assertLess(u.state["next"], time.time() + updates.RETRY + 1)
        self.assertEqual(self.look(u, True), ("", True, False))

    def test_newest_already(self):
        self.latest = "1.9"
        self.assertEqual(self.look(self.make(), True), ("", True, True))

    def test_skip(self):
        u = self.make()
        self.look(u)
        u.skip("2.0")
        self.assertIsNone(self.look(self.make()))
        self.assertEqual(self.look(self.make(), True), ("2.0", True, True))
        self.latest = "2.1"
        u = self.make()
        u.state["next"] = 0
        self.assertEqual(self.look(u), ("2.1", False, True))

    def test_turned_off_stays_offline(self):
        self.make().set_on(False)
        u = self.make()
        self.assertIsNone(self.look(u))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.look(u, True), ("2.0", True, True))

    def test_damaged_file(self):
        os.makedirs(os.path.dirname(self.path))
        for junk in ("nonsense", "[]", json.dumps({"on": "x", "next": "y", "latest": 7, "skip": None})):
            Path(self.path).write_text(junk)
            self.assertEqual(self.look(self.make()), ("2.0", False, True))


if __name__ == "__main__":
    unittest.main()
