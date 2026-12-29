"""Looks for a newer version on GitHub, at most once a day, without holding anything up.

It reads the newest release number and sends nothing about the user. It installs nothing: see update_now.py for that.
"""
import json
import os
import re
import sys
import threading
import time
import urllib.request

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

PAGE = "https://github.com/sclarady/retrometer/releases/latest"
FEED = "https://api.github.com/repos/sclarady/retrometer/releases/latest"
DAY = 24 * 60 * 60
RETRY = 60 * 60     # after a check that did not work


def valid(version):
    return isinstance(version, str) and bool(re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){0,3}", version))


def newer(a, b):
    """Is version a newer than version b? 1.10 is newer than 1.9."""
    def parts(version):
        numbers = [int(n) for n in version.split(".")]
        return numbers + [0] * (4 - len(numbers))
    return parts(a) > parts(b)


def read_release(data):
    """The version number in GitHub's answer. ValueError if there isn't one."""
    release = json.loads(data)
    tag = release.get("tag_name") if isinstance(release, dict) else None
    version = tag[1:] if isinstance(tag, str) and tag.startswith("v") else tag
    if not valid(version):
        raise ValueError("no version number in the answer")
    return version


def fetch_latest():
    request = urllib.request.Request(FEED, headers={"User-Agent": "RetroMeter", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=15) as reply:
        return read_release(reply.read(1024 * 1024))


class Updates(QObject):
    # newest version if it is newer than this one, else ""; whether the user asked; whether the check worked
    checked = pyqtSignal(str, bool, bool)

    def __init__(self, version, path, parent=None, fetch=None):
        super().__init__(parent)
        self.version, self.path, self.busy = version, str(path), False
        self.fetch = fetch or fetch_latest
        # next: when to check again. set: when that was decided. latest: newest version seen. skip: one not to mention.
        self.state = {"on": True, "next": 0, "set": 0, "latest": "", "skip": ""}
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            for key, good in (("on", lambda v: type(v) is bool), ("next", lambda v: type(v) in (int, float)),
                              ("set", lambda v: type(v) in (int, float)), ("latest", valid), ("skip", valid)):
                if good(saved.get(key)):
                    self.state[key] = saved[key]
        except (OSError, ValueError, AttributeError):
            pass
        self._answer.connect(self._finish)

    _answer = pyqtSignal(str, bool)

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.state, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError as err:
            print("Could not save the update check: %s" % err, file=sys.stderr)

    @property
    def on(self):
        return self.state["on"]

    def set_on(self, on):
        self.state["on"] = bool(on)
        self.save()

    def known(self):
        """A newer version found earlier, or "". Does not go online."""
        latest = self.state["latest"]
        return latest if latest and newer(latest, self.version) else ""

    def news(self):
        """A newer version to tell the user about without being asked, or ""."""
        return self.known() if self.on and self.known() != self.state["skip"] else ""

    def skip(self, version):
        """Don't bring this version up again."""
        self.state["skip"] = version
        self.save()

    def due(self):
        now = time.time()       # now < set: the clock was set back, which must not stop the checks
        return self.on and (now >= self.state["next"] or now < self.state["set"])

    def start(self, wait=5000):
        """Look shortly after the program opens, then notice when a day has passed."""
        QTimer.singleShot(wait, self.look)
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.look())
        self.timer.start(10 * 60 * 1000)

    def look(self, asked=False):
        """Check if it is time to, or right now when the user asks. The answer arrives as the checked signal."""
        if not asked and not self.due():
            if self.news():
                self.checked.emit(self.news(), False, True)
            return
        self.asked = asked or (self.busy and self.asked)
        if not self.busy:
            self.busy = True
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            answer = (self.fetch(), True)
        except Exception as err:        # offline, blocked, or an odd answer: never bother the program with it
            print("Update check: %s" % err, file=sys.stderr)
            answer = ("", False)
        try:
            self._answer.emit(*answer)
        except RuntimeError:
            pass                        # the program closed meanwhile

    def _finish(self, latest, worked):
        self.busy = False
        now = time.time()
        self.state.update({"set": now, "next": now + (DAY if worked else RETRY)})
        if worked:
            self.state["latest"] = latest
        self.save()
        asked = self.asked
        self.checked.emit(self.known() if asked else self.news(), asked, worked)
