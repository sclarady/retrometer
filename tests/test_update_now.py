"""Tests for Update now, with a made-up release. Nothing here goes online or installs anything."""
import hashlib
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "package/usr/lib/retro-meter"))
import update_now as un

NAME = "retro-meter_9.0_all.deb"


def release(version="9.0", data=b"hello", **changes):
    file = {"name": NAME, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
            "browser_download_url": un.FILES + version + "/" + NAME}
    file.update(changes)
    return json.dumps({"tag_name": "v" + version, "assets": [None, {"name": "other"}, file]}).encode()


class UpdateNow(unittest.TestCase):
    def run_job(self, feed, data=b"hello", install=None, stop=False):
        def get(url):
            if stop and url != un.FEED:
                job[0].stop = True
            return io.BytesIO(feed if url == un.FEED else data)
        job, self.installed = [None], []

        def fake(path, version):
            with open(path, "rb") as f:
                self.installed.append((os.path.basename(path), version, f.read()))
            self.folder = os.path.dirname(path)
            if install:
                raise install
        with mock.patch.object(un, "get", get), mock.patch.object(un, "install", fake), mock.patch.object(un.threading, "Thread"):
            job[0] = un.Job("1.0")
            job[0].work()
        job[0].show()                           # every stage has words
        return job[0]

    def test_goes_through(self):
        job = self.run_job(release())
        self.assertEqual((job.stage, self.installed), ("done", [(NAME, "9.0", b"hello")]))
        self.assertFalse(os.path.exists(self.folder))

    def test_only_a_checked_file_is_installed(self):
        for data in (b"hellO", b"hell", b"hello!", b""):
            self.assertEqual((self.run_job(release(), data).stage, self.installed), ("page", []), data)
        for bad in ({"digest": None}, {"digest": "sha256:12"}, {"size": 0}, {"size": 10 ** 12}, {"size": "5"}, {"name": "x_" + NAME},
                    {"browser_download_url": "https://example.com/" + NAME}, {"browser_download_url": None}):
            self.assertEqual((self.run_job(release(**bad)).stage, self.installed), ("page", []), bad)
        for bad in (b"x", b"[]", b"{}", b'{"tag_name": "latest"}'):
            self.assertEqual((self.run_job(bad).stage, self.installed), ("page", []), bad)

    def test_other_endings(self):
        self.assertEqual((self.run_job(release("1.0", name=NAME.replace("9.0", "1.0"))).stage, self.installed), ("newest", []))
        self.assertEqual((self.run_job(release(), stop=True).stage, self.installed), ("stopped", []))
        self.assertEqual(self.run_job(release(), install=un.Declined("no")).stage, "declined")
        self.assertEqual(self.run_job(release(), install=un.Trouble("no")).stage, "page")
        self.assertEqual(self.run_job(release(), install=RuntimeError()).stage, "page")
        self.assertTrue(un.numbers("1.10") > un.numbers("1.9.9"))

    def test_a_copy_that_was_not_installed_opens_the_page(self):
        un.can_install.cache_clear()
        self.assertFalse(un.can_install())
        self.assertEqual(un.label(), "Download")


if __name__ == "__main__":
    unittest.main()
