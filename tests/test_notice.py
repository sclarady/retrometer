"""Runs the meter with made-up version numbers and clicks through the notice. Uses throwaway settings and no internet."""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
APP = Path(__file__).resolve().parent.parent / "package/usr/lib/retro-meter"
sys.path.insert(0, str(APP))
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

import updates

spec = importlib.util.spec_from_file_location("meter", APP / "Retro-Meter.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
latest, opened = ["99.0"], []


def fetch():
    if not latest[0]:
        raise OSError("offline")
    return latest[0]


updates.fetch_latest = fetch
import update_now
update_now.open_page = lambda: opened.append(update_now.PAGE)      # run from here, not from the .deb


def clicks(app):
    meter = next(w for w in app.topLevelWidgets() if type(w).__name__ == "Meter")
    meter.tip = False
    inside, outside = QPoint(270, 100), QPoint(270, 300)
    meter.updates.look()
    QTest.qWait(200)
    assert meter.update_tip == "99.0"
    QTest.mouseClick(meter, Qt.LeftButton, pos=outside)
    assert not meter.update_tip and not opened
    meter.updates.look()
    QTest.qWait(100)
    assert not meter.update_tip                     # once for each version
    latest[0], meter.updates.state["next"] = "99.1", 0
    meter.updates.look()
    QTest.qWait(200)
    QTest.mouseClick(meter, Qt.LeftButton, pos=inside)
    QTest.qWait(50)
    assert opened == [updates.PAGE] and not meter.update_tip
    meter.open_settings()
    d = meter.dialog
    assert "99.1 is available" in d.version_note.text() and d.get.isVisible() and d.tell.isChecked()
    for answer, words, shown in ((module.VERSION, "newest version", False), ("", "Could not check", False), ("99.2", "99.2", True)):
        latest[0] = answer
        d.look.click()
        QTest.qWait(200)
        assert words in d.version_note.text() and d.get.isVisible() == shown and not meter.update_tip, d.version_note.text()
    d.tell.click()
    d.reject()
    assert meter.updates.on                         # Cancel changes nothing
    meter.open_settings()
    d.tell.click()
    d.save()
    assert not meter.updates.on
    meter.close()
    print("OK: the notice works")
    return 0


QApplication.exec_ = lambda *a: clicks(QApplication.instance())
sys.exit(module.run(None))
