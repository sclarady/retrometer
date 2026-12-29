"""Update now: downloads the newest release from GitHub, checks it, installs it and offers to restart.

It only runs when the user clicks Update now. The same file is used in all of Shawn's apps; only the lines
under "This app" differ.
"""
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser

# This app
APP, PACKAGE, REPO, DESKTOP = "Retro Meter", "retro-meter", "retrometer", "retro-meter"
FILE = r"retro-meter_%s(?:-\w+)?_(?:all|amd64)\.deb"
START = ["/usr/bin/retro-meter"]
WAIT = "Type your password if your system asks for it."

PAGE = "https://github.com/sclarady/%s/releases/latest" % REPO
FEED = "https://api.github.com/repos/sclarady/%s/releases/latest" % REPO
FILES = "https://github.com/sclarady/%s/releases/download/" % REPO
BIGGEST = 500 * 1024 * 1024
HERE = os.path.abspath(__file__)


class Trouble(Exception):
    """Why the update stopped, in words for the user."""


class Declined(Trouble):
    """The password window was closed."""


def numbers(version):
    parts = [int(n) for n in version.split(".")]
    return parts + [0] * (4 - len(parts))


@functools.lru_cache()
def can_install():
    """Only a copy that came from the .deb can be updated this way."""
    if not (sys.platform.startswith("linux") and shutil.which("pkexec") and shutil.which("apt-get")):
        return False
    try:
        owner = subprocess.run(["dpkg-query", "-S", HERE], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
    except OSError:
        return False
    return owner.stdout.split(":")[0] == PACKAGE


def ask(*command):
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, errors="replace")


def install(path, version):
    """The system asks for the password in its own window."""
    try:
        if ask("dpkg-deb", "-f", path, "Package").stdout.strip() != PACKAGE:
            raise Trouble("The download is not %s, so it was not installed." % APP)
        ran = ask("pkexec", shutil.which("apt-get"), "install", "-y", "--no-remove", "-o", "DPkg::Lock::Timeout=120", path)
        if ran.returncode == 126:
            raise Declined("Nothing was installed, because the password window was closed.")
        if ran.returncode == 127:
            raise Trouble("Your system didn't allow the update.")
        now = ask("dpkg-query", "-W", "-f", "${Status} ${Version}", PACKAGE).stdout
        if ran.returncode or not re.fullmatch(r"install ok installed %s(-\w+)?" % re.escape(version), now):
            print(ran.stdout, file=sys.stderr)
            why = " ".join([line for line in ran.stdout.splitlines() if line.startswith("E:")][:2])
            raise Trouble("The update couldn't be installed. " + why)
    except OSError as why:
        raise Trouble("The update couldn't be installed on this system.") from why


def open_page():
    try:
        subprocess.Popen(["xdg-open", PAGE], stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        webbrowser.open(PAGE)


def label():
    """What the app's own button should say."""
    return "Update now" if can_install() else "Download"


def read_release(data):
    """(version, address, size, sha256) from GitHub's answer. The address is "" if there is no file that can be checked."""
    release = json.loads(data)
    tag = release.get("tag_name") if isinstance(release, dict) else None
    version = tag[1:] if isinstance(tag, str) and tag.startswith("v") else tag
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){0,3}", version):
        raise ValueError("no version number in the answer")
    files = release.get("assets")
    for file in files if isinstance(files, list) else ():
        if not isinstance(file, dict) or not isinstance(file.get("name"), str) or not re.fullmatch(FILE % re.escape(version), file["name"]):
            continue
        url, size, digest = file.get("browser_download_url"), file.get("size"), file.get("digest")
        if isinstance(url, str) and url.startswith(FILES) and type(size) is int and 0 < size <= BIGGEST and \
                isinstance(digest, str) and re.fullmatch("sha256:[0-9a-f]{64}", digest):
            return version, url, size, digest[7:]
    return version, "", 0, ""


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": PACKAGE}), timeout=30)


class Job:
    """The whole update, in a thread. A window looks at stage, version, done, size and words from time to time.

    stage: look, download, install, then one of done, newest, declined, page (couldn't; offer the web page) or stopped."""

    def __init__(self, current):
        self.current, self.stage, self.version, self.done, self.size, self.words, self.stop = current, "look", "", 0, 0, "", False
        threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        folder = tempfile.mkdtemp(prefix=PACKAGE + "-update-")
        try:
            self.stage = self.steps(folder)
        except Declined as why:
            self.words, self.stage = str(why), "declined"
        except Trouble as why:
            self.words, self.stage = str(why), "page"
        except Exception as why:
            print("Update: %r" % why, file=sys.stderr)
            self.words, self.stage = "Something went wrong with the update.", "page"
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def steps(self, folder):
        try:
            with get(FEED) as reply:
                self.version, url, self.size, sha = read_release(reply.read(4 * 1024 * 1024))
        except (OSError, ValueError) as why:
            raise Trouble("Couldn't reach GitHub. Are you online?") from why
        if numbers(self.version) <= numbers(self.current):
            return "newest"
        if not url:
            raise Trouble("Version %s has to be downloaded from its web page." % self.version)
        if self.stop:
            return "stopped"
        self.stage = "download"
        path, total = os.path.join(folder, os.path.basename(url)), hashlib.sha256()
        try:
            with get(url) as reply, open(path, "xb") as out:
                while self.done <= self.size:
                    part = reply.read(64 * 1024)
                    if self.stop:
                        return "stopped"
                    if not part:
                        break
                    self.done += len(part)
                    total.update(part)
                    out.write(part)
        except OSError as why:
            raise Trouble("Couldn't download the update. Are you online?") from why
        if self.done != self.size or total.hexdigest() != sha:
            raise Trouble("The download was damaged, so it was not installed.")
        self.stage = "install"
        if self.stop:
            return "stopped"
        install(path, self.version)
        return "done"

    def show(self):
        """What a window should say now: heading, text, the button that goes on, the button that closes."""
        have = "You have %s." % self.current
        return {
            "look": ("Looking for the new version…", have, "", "Cancel"),
            "download": ("Downloading %s %s…" % (APP, self.version), have, "", "Cancel"),
            "install": ("Installing %s %s…" % (APP, self.version), WAIT, "", ""),
            "done": ("%s %s is installed" % (APP, self.version),
                     "It starts the next time you open %s, or you can restart it now." % APP if START else "You can go on using it.",
                     "Restart now" if START else "", "Later" if START else "Close"),
            "newest": ("You have the newest version", have, "", "Close"),
            "declined": ("Not updated", "%s You still have %s." % (self.words, self.current), "Try again", "Close"),
            "page": ("Not updated", "%s You still have %s." % (self.words, self.current), "Open the download page", "Close"),
            "stopped": ("Not updated", have, "", "Close"),
        }[self.stage]


def start_again():
    """Opens the app once this one has closed."""
    subprocess.Popen(["/bin/sh", "-c", 'n=0; while kill -0 "$1" 2>/dev/null && [ $n -lt 75 ]; do sleep 0.2; n=$((n+1)); done; shift; exec "$@"',
                      "sh", str(os.getpid())] + START, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, cwd=os.path.expanduser("~"))


def run(parent, current, close=None):
    """Shows the update window. close() ends the app and returns whether it did; without it every window is closed."""
    if not can_install():
        open_page()
        return
    if "PyQt5" in sys.modules:
        from PyQt5 import QtCore, QtWidgets as W
    else:
        try:
            from PyQt6 import QtCore, QtWidgets as W
        except ImportError:
            from PyQt5 import QtCore, QtWidgets as W

    def close_all():
        app = W.QApplication.instance()
        app.closeAllWindows()
        if any(w.isVisible() and w.isWindow() for w in app.topLevelWidgets()):
            return False
        QtCore.QTimer.singleShot(0, app.quit)
        return True

    class Window(W.QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle("Update " + APP)
            out = W.QVBoxLayout(self)
            out.setContentsMargins(24, 20, 24, 18)
            out.setSpacing(12)
            self.title, self.words = W.QLabel(), W.QLabel()
            for each in (self.title, self.words):
                each.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                each.setWordWrap(True)
                out.addWidget(each)
            font = self.title.font()
            font.setBold(True)
            self.title.setFont(font)
            self.bar = W.QProgressBar()
            self.bar.setTextVisible(False)
            out.addWidget(self.bar)
            out.addStretch(1)
            row = W.QHBoxLayout()
            row.addStretch(1)
            self.yes, self.no = W.QPushButton(), W.QPushButton()
            for each, action in ((self.yes, self.act), (self.no, self.reject)):
                each.clicked.connect(lambda _=False, action=action: action())
                row.addWidget(each)
            out.addLayout(row)
            self.restart = False
            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self.look)
            self.begin()

        def begin(self):
            self.shown, self.job = None, Job(current)
            self.timer.start(100)
            self.look()

        def look(self):
            stage = self.job.stage
            self.bar.setRange(0, 1000 if stage == "download" else 0)
            if stage == "download":
                self.bar.setValue(int(self.job.done * 1000 // self.job.size))
            if stage == self.shown:
                return
            self.shown = stage
            title, words, yes, no = self.job.show()
            self.title.setText(title)
            self.words.setText(words)
            self.bar.setVisible(stage in ("look", "download", "install"))
            for each, text in ((self.yes, yes), (self.no, no)):
                each.setText(text)
                each.setVisible(bool(text))
            if not self.bar.isVisibleTo(self):
                self.timer.stop()
            self.fit()

        def fit(self):
            self.ensurePolished()
            box = self.layout()
            box.invalidate()
            box.activate()
            wide = max(440, box.minimumSize().width())
            high = max(box.totalHeightForWidth(wide), box.minimumSize().height())
            self.setMinimumSize(wide, high)
            self.resize(wide, high)

        def showEvent(self, event):
            self.fit()
            super().showEvent(event)

        def act(self):
            if self.shown == "declined":
                self.begin()
                return
            self.restart = self.shown == "done"
            if not self.restart:
                open_page()
            self.accept()

        def reject(self):
            if self.job.stage == "install":     # it can't be stopped halfway, so the window stays
                return
            self.job.stop = True
            self.timer.stop()
            super().reject()

    window = Window()
    QtCore.QTimer.singleShot(0, lambda: (window.raise_(), window.activateWindow()))
    window.exec()
    window.deleteLater()
    if window.restart and (close or close_all)():
        start_again()


def run_apart(current):
    """The same window in a program of its own, for when the app itself has to close first."""
    if can_install():
        subprocess.Popen(["/usr/bin/python3", "-I", HERE, current], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, cwd="/")
    else:
        open_page()


if __name__ == "__main__":
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError:
        from PyQt5.QtWidgets import QApplication
    program = QApplication(sys.argv[:1])
    program.setApplicationName(APP)
    program.setDesktopFileName(DESKTOP)
    run(None, sys.argv[1], lambda: True)
