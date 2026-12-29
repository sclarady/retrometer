#!/usr/bin/python3
"""Retro Meter desktop clock and hardware monitor."""
import argparse
import concurrent.futures
import configparser
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

VERSION = "1.4.1"
SYS = Path("/sys")
GEAR = (164, 31)
BUBBLE = (25, 49, 490, 103)
SIZE = (540, 338)
COLORS = ("#45f5ce", "#ff69ad", "#ffd265")
CONFIG_DEFAULTS = """# Restart Retro Meter after editing this file.
[display]
clock_24_hour = yes
show_seconds = yes
temperature_unit = C
scale = 1.0
# gauge_style: vu (needle meters), led (digital readout) or ring (original)
gauge_style = vu

[colors]
cpu = #45f5ce
gpu = #ff69ad
ram = #ffd265
board = #9fb4ff
clock = #ff664a
"""
SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abdeg", "3": "abcdg", "4": "bcfg",
    "5": "acdfg", "6": "acdefg", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def number(value):
    try:
        return float(value)
    except ValueError:
        return None


def sensor_values():
    cpu, ram = [], []
    for chip in (SYS / "class/hwmon").glob("hwmon*"):
        name = read(chip / "name")
        if name in {"coretemp", "k10temp", "zenpower", "fam15h_power", "cpu_thermal"}:
            target = cpu
        elif name in {"jc42", "spd5118", "tsod"}:
            target = ram
        else:
            continue
        for sensor in chip.glob("temp*_input"):
            value = number(read(sensor))
            if value is not None:
                label = read(chip / sensor.name.replace("_input", "_label"))
                priority = 0 if label.startswith(("Package", "Tdie")) else 1
                target.append((priority, value / 1000))
    if not cpu:
        for zone in (SYS / "class/thermal").glob("thermal_zone*"):
            if read(zone / "type") in {"x86_pkg_temp", "cpu-thermal", "cpu_thermal"}:
                value = number(read(zone / "temp"))
                if value is not None:
                    cpu.append((0, value / 1000))
    cpu_temp = max((temp for priority, temp in cpu if priority == min(p for p, _ in cpu)), default=None)
    ram_temp = max((temp for _, temp in ram), default=None)
    return cpu_temp, ram_temp


BOARD_CHIPS = ("nct", "it87", "it86", "w83", "f71", "asusec", "asus_ec", "dell_smm", "thinkpad")
BOARD_LABELS = ("motherboard", "systin", "system", "mb temp", "mainboard", "ambient")


def board_value():
    """Motherboard temperature from the board's monitoring chip, or None."""
    found = []
    for chip in (SYS / "class/hwmon").glob("hwmon*"):
        name = read(chip / "name").lower()
        if not name.startswith(BOARD_CHIPS):
            continue
        for sensor in chip.glob("temp*_input"):
            label = read(chip / sensor.name.replace("_input", "_label")).lower()
            rank = next((i for i, wanted in enumerate(BOARD_LABELS) if label.startswith(wanted)), None)
            if rank is None:
                continue
            value = number(read(sensor))
            # Unconnected inputs on Super I/O chips read values like -62 or 127.
            if value is not None and 5 <= value / 1000 <= 110:
                found.append((rank, value / 1000))
    return min(found)[1] if found else None


def gpu_values():
    cards = sorted((SYS / "class/drm").glob("card[0-9]*"), key=lambda card: card.name)
    gpus = []
    for card in cards:
        if not card.name[4:].isdigit():
            continue
        device = card / "device"
        if read(device / "vendor") == "0x10de":
            continue
        usage = number(read(device / "gpu_busy_percent"))
        temps = []
        for chip in (device / "hwmon").glob("hwmon*"):
            value = number(read(chip / "temp1_input"))
            if value is not None:
                temps.append(value / 1000)
        temp = max(temps, default=None)
        if usage is not None or temp is not None:
            gpus.append((usage, temp))
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            query = subprocess.run(
                [nvidia_smi, "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, check=True, timeout=1.5,
            )
            for line in query.stdout.splitlines():
                fields = line.split(",")
                if len(fields) == 2:
                    gpu = tuple(number(field.strip()) for field in fields)
                    if any(value is not None for value in gpu):
                        gpus.append(gpu)
        except (subprocess.SubprocessError, OSError):
            pass
    # Keep usage and temperature paired to the same GPU.
    return next((gpu for gpu in gpus if gpu[0] is not None), gpus[0] if gpus else (None, None))


class Monitor:
    previous = None

    def sample(self):
        cpu_usage = None
        lines = read(Path("/proc/stat")).splitlines()
        if lines and lines[0].startswith("cpu "):
            ticks = list(map(int, lines[0].split()[1:9]))
            if len(ticks) >= 5:
                total, idle = sum(ticks), ticks[3] + ticks[4]
                if self.previous is not None:
                    old_total, old_idle = self.previous
                    if total > old_total:
                        cpu_usage = 100 * (1 - (idle - old_idle) / (total - old_total))
                self.previous = total, idle
        memory = {}
        for line in read(Path("/proc/meminfo")).splitlines():
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemAvailable"}:
                memory[key] = int(value.split()[0])
        ram_usage = None
        if memory.get("MemTotal") and "MemAvailable" in memory:
            ram_usage = 100 * (1 - memory["MemAvailable"] / memory["MemTotal"])
        cpu_temp, ram_temp = sensor_values()
        gpu_usage, gpu_temp = gpu_values()
        return ((cpu_usage, cpu_temp), (gpu_usage, gpu_temp), (ram_usage, ram_temp), board_value())


DEFAULT_COLORS = {"cpu": "#45f5ce", "gpu": "#ff69ad", "ram": "#ffd265", "board": "#9fb4ff", "clock": "#ff664a"}


ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="case" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#46445a"/>
      <stop offset="1" stop-color="#1b1a25"/>
    </linearGradient>
    <linearGradient id="face" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fdedc0"/>
      <stop offset="0.7" stop-color="#f0c66e"/>
      <stop offset="1" stop-color="#d79f45"/>
    </linearGradient>
    <linearGradient id="shine" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#ffffff" stop-opacity="0.45"/>
      <stop offset="1" stop-color="#ffffff" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <!-- case -->
  <rect x="6" y="10" width="116" height="108" rx="20" fill="url(#case)" stroke="#8a8697" stroke-width="2"/>
  <rect x="14" y="18" width="100" height="92" rx="13" fill="#15151d"/>
  <!-- clock window -->
  <rect x="21" y="25" width="86" height="30" rx="6" fill="#0d0a0e" stroke="#4a3442" stroke-width="1.5"/>
  <g fill="#ff5a3c">
    <!-- 1 -->
    <polygon points="34,30 37,32 37,39 34,41"/>
    <polygon points="34,43 37,45 37,51 34,53"/>
    <!-- 2 -->
    <polygon points="42,29 54,29 52,32 44,32"/>
    <polygon points="53,30 56,32 56,39 53,41"/>
    <polygon points="44,40 52,40 54,42 52,44 44,44 42,42"/>
    <polygon points="42,43 45,45 45,51 42,53"/>
    <polygon points="44,52 52,52 54,55 42,55"/>
    <!-- colon -->
    <rect x="61" y="35" width="4" height="4" rx="1"/>
    <rect x="61" y="45" width="4" height="4" rx="1"/>
    <!-- 0 -->
    <polygon points="72,29 84,29 82,32 74,32"/>
    <polygon points="70,30 73,32 73,39 70,41"/>
    <polygon points="83,30 86,32 86,39 83,41"/>
    <polygon points="70,43 73,45 73,51 70,53"/>
    <polygon points="83,43 86,45 86,51 83,53"/>
    <polygon points="74,52 82,52 84,55 72,55"/>
    <!-- 8 dim -->
  </g>
  <g fill="#ff5a3c">
    <polygon points="91,30 94,32 94,39 91,41"/>
    <polygon points="91,43 94,45 94,51 91,53"/>
  </g>
  <!-- VU meter -->
  <rect x="21" y="61" width="86" height="42" rx="6" fill="url(#face)" stroke="#3a2810" stroke-width="1.5"/>
  <path d="M42.1 74.0 A 34 34 0 0 1 85.9 74.0" fill="none" stroke="#2a1d0c" stroke-width="2"/>
  <path d="M79.0 66.2 A 37 37 0 0 1 87.8 71.7" fill="none" stroke="#c8281e" stroke-width="5"/>
  <g stroke="#2a1d0c" stroke-width="2" stroke-linecap="round">
    <line x1="42.1" y1="74.0" x2="45.4" y2="77.8"/>
    <line x1="52.4" y1="68.1" x2="54.1" y2="72.7"/>
    <line x1="64.0" y1="66.0" x2="64.0" y2="71.0"/>
    <line x1="75.6" y1="68.1" x2="73.9" y2="72.7"/>
  </g>
  <line x1="64" y1="100" x2="73.0" y2="65.1" stroke="#1b120a" stroke-width="3" stroke-linecap="round"/>
  <rect x="21" y="92" width="86" height="11" rx="5" fill="#1d1b24"/>
  <circle cx="64" cy="98" r="4.5" fill="#0b0a0e" stroke="#6a6574" stroke-width="1.5"/>
  <rect x="22" y="62" width="84" height="16" rx="5" fill="url(#shine)"/>
</svg>"""
SYSTEM_AUTOSTART = Path("/etc/xdg/autostart/retro-meter.desktop")
LOAD_ERRORS = []


def user_autostart():
    return config_directory() / "autostart" / "retro-meter.desktop"


def launch_command():
    if Path(__file__).resolve() == Path("/usr/lib/retro-meter/Retro-Meter.py") and shutil.which("retro-meter"):
        return "retro-meter"
    return "/usr/bin/python3 -I " + desktop_argument(str(Path(__file__).resolve()))


def desktop_entry(command):
    return (
        "[Desktop Entry]\nType=Application\nName=Retro Meter\n"
        "Comment=Desktop clock and hardware monitor\nIcon=retro-meter\n"
        "Exec=" + command + "\nTerminal=false\n"
    )


def autostart_enabled():
    entry = user_autostart()
    if entry.exists():
        lines = {line.strip().replace(" ", "").lower() for line in read(entry).splitlines()}
        return not ({"hidden=true", "x-gnome-autostart-enabled=false"} & lines)
    return SYSTEM_AUTOSTART.exists()


def set_autostart(enabled):
    """Turn start-at-login on or off for this user. Raises OSError on failure."""
    entry = user_autostart()
    if enabled and SYSTEM_AUTOSTART.exists():
        # The package's own login entry takes over once this user's override is gone.
        if entry.exists():
            entry.unlink()
        return
    entry.parent.mkdir(parents=True, exist_ok=True)
    if enabled:
        entry.write_text(desktop_entry(launch_command()))
    else:
        entry.write_text("[Desktop Entry]\nType=Application\nName=Retro Meter\nHidden=true\n")


def config_directory():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def load_config(path):
    defaults = configparser.ConfigParser(interpolation=None)
    defaults.read_string(CONFIG_DEFAULTS)
    settings = configparser.ConfigParser(interpolation=None)
    settings.read_string(CONFIG_DEFAULTS)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(CONFIG_DEFAULTS)
        settings.read(path, encoding="utf-8")
    except (OSError, UnicodeError, configparser.Error) as error:
        print(f"Retro Meter settings: {error}", file=sys.stderr)
        LOAD_ERRORS.append(f"Your settings file could not be read, so Retro Meter is using its default settings.\n\n"
                           f"File: {path}\nProblem: {error}")
        return defaults
    return settings


def config_text(values):
    """Settings file contents for a dict of option name -> value."""
    yes = lambda flag: "yes" if flag else "no"
    return (
        "# Retro Meter settings. You can also change these from the gear button on the widget.\n"
        "[display]\n"
        f"clock_24_hour = {yes(values['hour24'])}\n"
        f"show_seconds = {yes(values['seconds'])}\n"
        f"temperature_unit = {'F' if values['fahrenheit'] else 'C'}\n"
        f"scale = {values['scale']:g}\n"
        "# gauge_style: vu (needle meters), led (digital readout) or ring (original)\n"
        f"gauge_style = {values['style']}\n"
        "\n[colors]\n"
        f"cpu = {values['cpu']}\n"
        f"gpu = {values['gpu']}\n"
        f"ram = {values['ram']}\n"
        f"board = {values['board']}\n"
        f"clock = {values['clock']}\n"
    )


def install():
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    config = config_directory()
    load_config(config / "retro-meter" / "settings.ini")
    installed = data / "retro-meter" / "Retro-Meter.py"
    installed.parent.mkdir(parents=True, exist_ok=True)
    if installed.resolve() != Path(__file__).resolve():
        shutil.copyfile(__file__, installed)
        for name in ("updates.py", "update_now.py"):
            shutil.copyfile(Path(__file__).with_name(name), installed.with_name(name))
    icon = data / "icons/hicolor/scalable/apps/retro-meter.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_text(ICON_SVG)
    desktop = desktop_entry("/usr/bin/python3 -I " + desktop_argument(str(installed)))
    for folder in (data / "applications", config / "autostart"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "retro-meter.desktop").write_text(desktop)
    print("Installed. Open Retro Meter from your application menu.")


def desktop_argument(value):
    escaped = "".join("\\" + char if char in '\\"$`' else char for char in value)
    return '"' + escaped.replace("\\", "\\\\").replace("%", "%%") + '"'


def run(preview, style_override=None, dialog_preview=None, gear_hover=False):
    from PyQt5.QtCore import QPoint, QPointF, QRectF, QSettings, Qt, QTimer, QUrl
    import math
    from PyQt5.QtGui import QColor, QDesktopServices, QFont, QIcon, QPixmap, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
    from PyQt5.QtWidgets import (
        QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
        QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
    )

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import update_now
    from updates import Updates

    settings_dir = config_directory() / "retro-meter"
    config_path = settings_dir / "settings.ini"
    if preview:
        settings = configparser.ConfigParser(interpolation=None)
        settings.read_string(CONFIG_DEFAULTS)
    else:
        settings = load_config(config_path)
        # xdg-shell does not let clients restore absolute window coordinates.
        if os.environ.get("DISPLAY") and os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] in {"", "wayland", "wayland-egl"}:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    def parse(settings):
        display, palette = settings["display"], settings["colors"]

        def boolean(key):
            try:
                return display.getboolean(key)
            except ValueError:
                return True

        size = number(display.get("scale", "1.0"))
        style = display.get("gauge_style", "vu").strip().lower()
        values = {
            "hour24": boolean("clock_24_hour"),
            "seconds": boolean("show_seconds"),
            "fahrenheit": display.get("temperature_unit", "C").strip().upper() == "F",
            "scale": size if size is not None and 0.5 <= size <= 2 else 1.0,
            "style": style if style in {"vu", "led", "ring"} else "vu",
        }
        for key, fallback in DEFAULT_COLORS.items():
            color = palette.get(key, fallback).strip()
            values[key] = QColor(color).name() if QColor(color).isValid() else fallback
        return values

    opt = parse(settings)
    if style_override:
        opt["style"] = style_override

    def gauge_colors():
        return opt["cpu"], opt["gpu"], opt["ram"]

    def temperature_text(temp):
        if temp is None:
            return "NO SENSOR"
        return f"{temp * 9 / 5 + 32:.0f} °F" if opt["fahrenheit"] else f"{temp:.0f} °C"

    placement = QSettings(str(settings_dir / "placement.ini"), QSettings.IniFormat)

    class Meter(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Retro Meter")
            self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setFixedSize(*(round(dimension * opt["scale"]) for dimension in SIZE))
            self.setToolTip("Drag to move. Click the gear for settings. Right-click to close.")
            self.samples = ((None, None),) * 3 + (None,)
            self.shown = [0.0, 0.0, 0.0]
            self.easing = QTimer(self, timeout=self.ease)
            self.monitor = Monitor()
            self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            self.job = None
            self.drag_offset = None
            self.drag_position = None
            self.gear_hover = False
            self.dialog = None
            self.tip = False
            self.updates = Updates(VERSION, settings_dir / "updates.json", self)
            self.updates.checked.connect(self.show_update)
            self.update_tip = ""
            self.setMouseTracking(True)
            self.timer = QTimer(self, timeout=self.refresh)
            if not preview:
                self.refresh()
                self.timer.start(1000)

        def refresh(self):
            if self.job is not None and self.job.done():
                self.samples = self.job.result()
                self.job = None
            if self.job is None:
                self.job = self.pool.submit(self.monitor.sample)
            if opt["style"] == "vu" and not self.easing.isActive():
                self.easing.start(33)
            self.update()

        def ease(self):
            moving = False
            for i, (usage, _) in enumerate(self.samples[:3]):
                target = max(0.0, min(100.0, usage or 0.0))
                gap = target - self.shown[i]
                if abs(gap) > 0.2:
                    self.shown[i] += gap * 0.25
                    moving = True
                else:
                    self.shown[i] = target
            self.update()
            if not moving:
                self.easing.stop()

        def on_gear(self, pos):
            x, y = pos.x() * SIZE[0] / self.width(), pos.y() * SIZE[1] / self.height()
            return (x - GEAR[0]) ** 2 + (y - GEAR[1]) ** 2 <= 13 ** 2

        def show_tip(self):
            self.tip = True
            self.update()
            QTimer.singleShot(30000, self.dismiss_tip)

        def dismiss_tip(self):
            if self.tip:
                self.tip = False
                placement.setValue("welcome_shown", True)
                placement.sync()
                self.update()

        def show_update(self, version, asked, worked):
            """Answers to "Check now" show in the settings window, not here."""
            if not asked and version:
                self.update_tip = version
                self.update()

        def dismiss_update(self):
            """The bubble shows once for each version. The right-click menu still offers it."""
            self.updates.skip(self.update_tip)
            self.update_tip = ""
            self.update()

        def on_update(self, pos):
            x, y = pos.x() * SIZE[0] / self.width(), pos.y() * SIZE[1] / self.height()
            return bool(self.update_tip) and not self.tip and QRectF(*BUBBLE).contains(x, y)

        def mousePressEvent(self, event):
            if self.update_tip and not self.tip and event.button() == Qt.LeftButton:
                wanted = self.on_update(event.pos())
                self.dismiss_update()
                if wanted:
                    self.download()
                    return
            if self.tip and event.button() in (Qt.LeftButton, Qt.RightButton):
                self.dismiss_tip()
            if event.button() == Qt.LeftButton:
                if self.on_gear(event.pos()):
                    self.open_settings()
                    return
                self.drag_offset = event.globalPos() - self.pos()

        def mouseMoveEvent(self, event):
            hover = self.on_gear(event.pos())
            if hover != self.gear_hover:
                self.gear_hover = hover
                self.setCursor(Qt.PointingHandCursor if hover else Qt.ArrowCursor)
                self.update()
            if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
                self.drag_position = event.globalPos() - self.drag_offset
                self.move(self.drag_position)

        def mouseReleaseEvent(self, event):
            if event.button() == Qt.LeftButton:
                self.drag_offset = None
                if self.drag_position is not None:
                    point = self.drag_position
                    self.drag_position = None
                    screen = app.screenAt(point + self.rect().center())
                    if screen is None:
                        screen = self.screen()
                    if screen is not None:
                        placement.setValue("monitor", screen.name())
                        placement.setValue("offset", point - screen.availableGeometry().topLeft())
                        placement.sync()

        def download(self):
            QTimer.singleShot(0, lambda: update_now.run(None, VERSION, self.close))

        def restored_position(self):
            monitor = placement.value("monitor", "")
            offset = placement.value("offset")
            if not isinstance(offset, QPoint):
                return None
            screen = next((screen for screen in app.screens() if screen.name() == monitor), app.primaryScreen())
            if screen is None:
                return None
            area = screen.availableGeometry()
            return QPoint(
                area.x() + max(0, min(offset.x(), area.width() - self.width())),
                area.y() + max(0, min(offset.y(), area.height() - self.height())),
            )

        def hide_panel_entry(self):
            wmctrl = shutil.which("wmctrl")
            if app.platformName() == "xcb" and wmctrl:
                try:
                    subprocess.run(
                        [wmctrl, "-ir", hex(int(self.winId())), "-b", "add,skip_taskbar,skip_pager"],
                        check=False, timeout=1, capture_output=True,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass

        def leaveEvent(self, event):
            if self.gear_hover:
                self.gear_hover = False
                self.setCursor(Qt.ArrowCursor)
                self.update()

        def apply_settings(self):
            centre = self.geometry().center()
            self.setFixedSize(*(round(dimension * opt["scale"]) for dimension in SIZE))
            if self.isVisible():
                self.move(centre - self.rect().center())
            if opt["style"] == "vu" and not self.easing.isActive():
                self.easing.start(33)
            self.update()

        def open_settings(self):
            if self.dialog is None:
                self.dialog = SettingsDialog(self)
            self.dialog.load()
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()

        def closeEvent(self, event):
            if self.dialog is not None:
                self.dialog.close()
            super().closeEvent(event)
            app.quit()

        def contextMenuEvent(self, event):
            menu = QMenu(self)
            newer = self.updates.known()
            if newer:
                menu.addAction(f"Update to Retro Meter {newer}…" if update_now.can_install() else f"Download Retro Meter {newer}…", self.download)
                menu.addSeparator()
            menu.addAction("Settings…", self.open_settings)
            menu.addAction("Edit Settings File", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(config_path))))
            menu.addSeparator()
            menu.addAction("Close Retro Meter", self.close)
            menu.exec_(event.globalPos())

        def paintEvent(self, event):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(self.width() / SIZE[0], self.height() / SIZE[1])

            def label(rect, value, size, color, weight=QFont.Normal, tracking=0, align=Qt.AlignCenter):
                font = QFont("DejaVu Sans Mono", -1, weight)
                font.setPixelSize(round(size * 4 / 3))
                font.setLetterSpacing(QFont.AbsoluteSpacing, tracking)
                p.setFont(font)
                p.setPen(QColor(color))
                p.drawText(QRectF(*rect), align, value)

            def panel(rect, fill, edge, radius):
                p.setBrush(fill if isinstance(fill, QLinearGradient) else QColor(fill))
                p.setPen(QPen(QColor(edge), 1))
                p.drawRoundedRect(QRectF(*rect), radius, radius)

            case = QLinearGradient(0, 0, 0, SIZE[1])
            case.setColorAt(0, QColor("#343342"))
            case.setColorAt(1, QColor("#171721"))
            panel((1, 1, 538, 336), case, "#777381", 18)
            panel((12, 12, 516, 314), "#181923", "#0c0b10", 12)
            label((26, 21, 200, 20), "RETRO METER", 10, "#e2dce5", QFont.Bold, 2, Qt.AlignLeft | Qt.AlignVCenter)
            self.gear(p)
            board = self.samples[3]
            label((250, 21, 210, 20), "BOARD " + temperature_text(board), 10, opt["board"], QFont.Bold, 1,
                  Qt.AlignRight | Qt.AlignVCenter)
            for i, color in enumerate(gauge_colors()):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(472 + i * 13, 28, 9, 4), 2, 2)
            panel((25, 49, 490, 103), "#100d12", "#42323e", 8)
            now = datetime(2026, 11, 27, 20, 8, 6) if preview else datetime.now()
            clock = now.strftime(("%H:%M" if opt["hour24"] else "%I:%M") + (":%S" if opt["seconds"] else ""))
            width = sum(16 if char == ":" else 40 for char in clock) - 6
            x = (SIZE[0] - width - (36 if not opt["hour24"] else 0)) / 2
            for char in clock:
                if char == ":":
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(opt["clock"]))
                    for y in (77, 95):
                        p.drawRoundedRect(QRectF(x + 3, y, 5, 5), 1, 1)
                    x += 16
                else:
                    self.digit(p, x, 61, char, opt["clock"])
                    x += 40
            if not opt["hour24"]:
                label((x, 86, 36, 25), now.strftime("%p"), 10, opt["clock"], QFont.Bold)
            label((30, 119, 480, 23), now.strftime("%a  %b %d  %Y").upper(), 10, "#ffaf92", tracking=1.5)
            for index, (name, color, pair) in enumerate(zip(("CPU", "GPU", "RAM"), gauge_colors(), self.samples)):
                x = 108 + index * 162
                usage, temp = pair
                if opt["style"] == "vu":
                    self.vu_gauge(p, label, panel, x, name, color, usage, self.shown[index])
                    label((x - 72, 288, 144, 25), temperature_text(temp), 10, color)
                    continue
                if opt["style"] == "led":
                    self.led_gauge(p, label, panel, x, name, color, usage)
                    label((x - 72, 288, 144, 25), temperature_text(temp), 10, color)
                    continue
                ring = QRectF(x - 55, 181, 110, 110)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#101019"))
                p.drawEllipse(ring.adjusted(-8, -8, 8, 8))
                p.setPen(QPen(QColor("#3d3a49"), 8, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(ring, 225 * 16, -270 * 16)
                if usage is not None:
                    usage = max(0, min(100, usage))
                    p.setPen(QPen(QColor(color), 8, Qt.SolidLine, Qt.RoundCap))
                    p.drawArc(ring, 225 * 16, -round(270 * 16 * usage / 100))
                label((x - 50, 201, 100, 19), name, 10, color, QFont.Bold, 2)
                label((x - 50, 223, 100, 32), "N/A" if usage is None else f"{usage:.0f}%", 20, "#f5edf7", QFont.Bold)
                label((x - 72, 286, 144, 25), temperature_text(temp), 10, color)
            if self.tip:
                self.welcome(p, label)
            elif self.update_tip:
                self.update_bubble(p, label)
            p.end()

        def welcome(self, p, label):
            accent = QColor(opt["clock"])
            p.setPen(QPen(accent, 1.5))
            p.setBrush(QColor(24, 22, 32, 245))
            bubble = QPainterPath()
            bubble.addRoundedRect(QRectF(*BUBBLE), 8, 8)
            arrow = QPainterPath()
            arrow.addPolygon(QPolygonF([QPointF(GEAR[0] - 9, 50), QPointF(GEAR[0], 41), QPointF(GEAR[0] + 9, 50)]))
            p.drawPath(bubble.united(arrow))
            label((25, 58, 490, 22), "WELCOME TO RETRO METER", 11, opt["clock"], QFont.Bold, 2)
            label((25, 84, 490, 18), "Drag the meter to move it anywhere on your desktop.", 9, "#f5edf7")
            label((25, 103, 490, 18), "Click the gear above for colors, styles and size.", 9, "#f5edf7")
            label((25, 124, 490, 18), "Right-click to close  ·  Click anywhere to hide this tip", 8, "#9a95a6")

        def update_bubble(self, p, label):
            p.setPen(QPen(QColor(opt["clock"]), 1.5))
            p.setBrush(QColor(24, 22, 32, 245))
            p.drawRoundedRect(QRectF(*BUBBLE), 8, 8)
            label((25, 62, 490, 22), f"RETRO METER {self.update_tip} IS AVAILABLE", 11, opt["clock"], QFont.Bold, 2)
            label((25, 90, 490, 18), "Click here to update now." if update_now.can_install() else "Click here to open the download page.", 9, "#f5edf7")
            label((25, 118, 490, 18), f"You have {VERSION}  ·  Click outside this box to hide it", 8, "#9a95a6")

        def gear(self, p):
            cx, cy = GEAR
            color = QColor("#ffffff" if self.gear_hover else "#9a95a6")
            if self.gear_hover:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 28))
                p.drawEllipse(QPointF(cx, cy), 12, 12)
            outline = QPolygonF()
            teeth = 8
            for i in range(teeth * 4):
                angle = math.pi * 2 * i / (teeth * 4)
                radius = 8 if (i % 4) in (1, 2) else 6.2
                outline.append(QPointF(cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
            path = QPainterPath()
            path.addPolygon(outline)
            path.closeSubpath()
            hole = QPainterPath()
            hole.addEllipse(QPointF(cx, cy), 2.6, 2.6)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPath(path.subtracted(hole))

        def vu_gauge(self, p, label, panel, x, name, color, usage, shown):
            panel((x - 76, 162, 152, 124), "#0b0a0e", "#5c5866", 9)
            face = QRectF(x - 71, 167, 142, 114)
            glow = QLinearGradient(0, face.top(), 0, face.bottom())
            glow.setColorAt(0, QColor("#fbe9b7"))
            glow.setColorAt(0.65, QColor("#efc874"))
            glow.setColorAt(1, QColor("#d9a54c"))
            panel((face.x(), face.y(), face.width(), face.height()), glow, "#3a2810", 6)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(face, 6, 6)
            p.setClipPath(clip)
            cx, cy = x, 268.0

            def at(value, radius):
                angle = math.radians(130 - 0.8 * value)
                return QPointF(cx + radius * math.cos(angle), cy - radius * math.sin(angle))

            arc = lambda r: QRectF(cx - r, cy - r, 2 * r, 2 * r)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#2a1d0c"), 1.2))
            p.drawArc(arc(70), 50 * 16, 80 * 16)
            p.setPen(QPen(QColor("#c8281e"), 4, Qt.SolidLine, Qt.FlatCap))
            p.drawArc(arc(73), 50 * 16, 16 * 16)
            for value in range(0, 101, 5):
                major = value % 20 == 0
                p.setPen(QPen(QColor("#c8281e" if value >= 80 else "#2a1d0c"), 1.6 if major else 1))
                p.drawLine(at(value, 70), at(value, 80 if major else 75))
                if major:
                    point = at(value, 89)
                    label((point.x() - 12, point.y() - 7, 24, 14), str(value), 6.5,
                          "#c8281e" if value >= 80 else "#2a1d0c", QFont.Bold)
            label((x - 40, 224, 80, 14), "LOAD %", 6.5, "#5a4220", QFont.Bold, 1.5)
            if usage is not None:
                p.setPen(QPen(QColor("#00000040"), 2.4, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(cx + 2, cy + 2), at(shown, 86) + QPointF(2, 2))
                p.setPen(QPen(QColor("#1b120a"), 1.8, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(cx, cy), at(shown, 86))
            shine = QLinearGradient(0, face.top(), 0, face.top() + 60)
            shine.setColorAt(0, QColor(255, 255, 255, 70))
            shine.setColorAt(1, QColor(255, 255, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(shine)
            p.drawRect(QRectF(face.x(), face.y(), face.width(), 60))
            p.restore()
            band = QLinearGradient(0, 255, 0, 281)
            band.setColorAt(0, QColor("#24212a"))
            band.setColorAt(1, QColor("#121117"))
            p.setBrush(band)
            p.setPen(Qt.NoPen)
            path = QPainterPath()
            path.addRoundedRect(QRectF(face.x(), 255, face.width(), 26), 6, 6)
            path.addRect(QRectF(face.x(), 255, face.width(), 8))
            p.drawPath(path.simplified())
            p.setBrush(QColor("#0b0a0e"))
            p.setPen(QPen(QColor("#4a4652"), 1))
            p.drawEllipse(QPointF(cx, cy), 5, 5)
            label((x - 64, 257, 50, 22), name, 9, color, QFont.Bold, 2, Qt.AlignLeft | Qt.AlignVCenter)
            label((x + 10, 257, 54, 22), "--" if usage is None else f"{usage:.0f}%", 9, "#f5edf7",
                  QFont.Bold, 1, Qt.AlignRight | Qt.AlignVCenter)

        def led_gauge(self, p, label, panel, x, name, color, usage):
            panel((x - 74, 164, 148, 120), "#0d0a0e", "#42323e", 8)
            label((x - 66, 170, 132, 16), name, 9, color, QFont.Bold, 3, Qt.AlignLeft | Qt.AlignVCenter)
            off = QColor(color)
            off.setAlpha(34)
            text = "" if usage is None else f"{max(0, min(100, usage)):.0f}"
            text = text.rjust(3)
            for i, char in enumerate(text):
                self.digit(p, x - 54 + i * 30, 190, char, color, off, 0.72)
            label((x + 40, 214, 26, 16), "%", 10, color, QFont.Bold)
            segments = 16
            for i in range(segments):
                level = (i + 1) / segments * 100
                lit = usage is not None and usage >= level - 100 / segments / 2
                tone = QColor("#4dff88" if level <= 60 else "#ffc94d" if level <= 85 else "#ff4a3d")
                if not lit:
                    tone.setAlpha(38)
                p.setPen(Qt.NoPen)
                p.setBrush(tone)
                p.drawRoundedRect(QRectF(x - 66 + i * 8.3, 254, 6.4, 18), 1.2, 1.2)

        @staticmethod
        def digit(p, x, y, digit, color, off="#311b20", size=1.0):
            segments = {
                "a": [(4, 0), (30, 0), (34, 3), (30, 6), (4, 6), (0, 3)],
                "g": [(4, 22), (30, 22), (34, 25), (30, 28), (4, 28), (0, 25)],
                "d": [(4, 44), (30, 44), (34, 47), (30, 50), (4, 50), (0, 47)],
                "f": [(0, 5), (6, 8), (6, 19), (0, 23)],
                "b": [(34, 5), (28, 8), (28, 19), (34, 23)],
                "e": [(0, 27), (6, 31), (6, 42), (0, 45)],
                "c": [(34, 27), (28, 31), (28, 42), (34, 45)],
            }
            p.setPen(Qt.NoPen)
            for segment, points in segments.items():
                p.setBrush(QColor(color) if segment in SEGMENTS.get(digit, "") else QColor(off))
                p.drawPolygon(QPolygonF([QPointF(x + px * size, y + py * size) for px, py in points]))

    class ColorButton(QPushButton):
        def __init__(self, title, changed):
            super().__init__()
            self.title, self.changed, self.color = title, changed, "#ffffff"
            self.setMinimumWidth(130)
            self.clicked.connect(self.pick)

        def set_color(self, color):
            self.color = color
            text = "#111111" if QColor(color).lightness() > 140 else "#ffffff"
            self.setText(color.upper())
            self.setStyleSheet(
                f"QPushButton {{ background: {color}; color: {text}; border: 1px solid #00000066;"
                " border-radius: 4px; padding: 5px 10px; font-family: 'DejaVu Sans Mono'; }"
            )

        def pick(self):
            color = QColorDialog.getColor(QColor(self.color), self.window(), self.title)
            if color.isValid():
                self.set_color(color.name())
                self.changed()

    class SettingsDialog(QDialog):
        def __init__(self, meter):
            super().__init__(None)
            self.meter = meter
            self.saved = dict(opt)
            self.loading = False
            self.setWindowTitle("Retro Meter Settings")
            layout = QVBoxLayout(self)

            general = QGroupBox("General")
            box = QVBoxLayout(general)
            self.login = QCheckBox("Start Retro Meter when I log in")
            box.addWidget(self.login)
            layout.addWidget(general)

            versions = QGroupBox("New versions")
            box = QVBoxLayout(versions)
            self.tell = QCheckBox("Tell me about new versions")
            box.addWidget(self.tell)
            self.version_note = QLabel()
            self.version_note.setWordWrap(True)
            box.addWidget(self.version_note)
            row = QHBoxLayout()
            self.look = QPushButton("Check now")
            self.look.clicked.connect(self.look_now)
            self.get = QPushButton(update_now.label())
            self.get.clicked.connect(lambda: meter.download())
            for button in (self.look, self.get):
                button.setAutoDefault(False)
                row.addWidget(button)
            row.addStretch()
            box.addLayout(row)
            layout.addWidget(versions)
            meter.updates.checked.connect(self.checked)

            clock = QGroupBox("Clock")
            form = QFormLayout(clock)
            self.hour24 = QComboBox()
            self.hour24.addItems(["24-hour (20:08)", "12-hour (8:08 PM)"])
            self.seconds = QCheckBox("Show seconds")
            form.addRow("Time format:", self.hour24)
            form.addRow("", self.seconds)
            layout.addWidget(clock)

            look = QGroupBox("Gauges and size")
            form = QFormLayout(look)
            self.style = QComboBox()
            for key, name in (("vu", "VU needle meters"), ("led", "LED readouts"), ("ring", "Rings (original)")):
                self.style.addItem(name, key)
            self.unit = QComboBox()
            self.unit.addItems(["Celsius (°C)", "Fahrenheit (°F)"])
            self.scale = QDoubleSpinBox()
            self.scale.setRange(0.5, 2.0)
            self.scale.setSingleStep(0.1)
            self.scale.setDecimals(1)
            self.scale.setSuffix("×")
            form.addRow("Gauge style:", self.style)
            form.addRow("Temperature:", self.unit)
            form.addRow("Widget size:", self.scale)
            layout.addWidget(look)

            colors = QGroupBox("Colors")
            form = QFormLayout(colors)
            self.colors = {}
            for key, name in (("clock", "Clock"), ("cpu", "CPU"), ("gpu", "GPU"), ("ram", "RAM"), ("board", "Board temp")):
                self.colors[key] = ColorButton(f"{name} color", self.changed)
                form.addRow(f"{name}:", self.colors[key])
            layout.addWidget(colors)

            note = QLabel("Changes show on the widget as you make them.")
            note.setStyleSheet("color: gray;")
            layout.addWidget(note)

            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
            buttons.accepted.connect(self.save)
            buttons.rejected.connect(self.reject)
            buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self.defaults)
            layout.addWidget(buttons)

            self.hour24.currentIndexChanged.connect(self.changed)
            self.seconds.toggled.connect(self.changed)
            self.style.currentIndexChanged.connect(self.changed)
            self.unit.currentIndexChanged.connect(self.changed)
            self.scale.valueChanged.connect(self.changed)

        def look_now(self):
            self.look.setEnabled(False)
            self.version_note.setText("Checking…")
            self.meter.updates.look(True)

        def checked(self, version, asked, worked):
            self.look.setEnabled(True)
            self.show_version()
            if not worked:
                self.version_note.setText("Could not check. Try again when you are online.")
            elif not self.meter.updates.known():
                self.version_note.setText(f"You have the newest version, {VERSION}.")

        def show_version(self):
            newer = self.meter.updates.known()
            self.get.setVisible(bool(newer))
            self.version_note.setText(f"Version {newer} is available. You have {VERSION}." if newer else f"You have version {VERSION}.")

        def show_values(self, values):
            self.loading = True
            self.hour24.setCurrentIndex(0 if values["hour24"] else 1)
            self.seconds.setChecked(values["seconds"])
            self.style.setCurrentIndex(self.style.findData(values["style"]))
            self.unit.setCurrentIndex(1 if values["fahrenheit"] else 0)
            self.scale.setValue(values["scale"])
            for key, button in self.colors.items():
                button.set_color(values[key])
            self.loading = False

        def load(self):
            self.saved = dict(opt)
            self.show_values(opt)
            self.login_was = autostart_enabled()
            self.login.setChecked(self.login_was)
            self.tell.setChecked(self.meter.updates.on)
            self.show_version()

        def changed(self, *_):
            if self.loading:
                return
            opt.update(
                hour24=self.hour24.currentIndex() == 0,
                seconds=self.seconds.isChecked(),
                style=self.style.currentData(),
                fahrenheit=self.unit.currentIndex() == 1,
                scale=round(self.scale.value(), 1),
                **{key: button.color for key, button in self.colors.items()},
            )
            self.meter.apply_settings()

        def defaults(self):
            fresh = configparser.ConfigParser(interpolation=None)
            fresh.read_string(CONFIG_DEFAULTS)
            self.show_values(parse(fresh))
            self.changed()

        def save(self):
            try:
                config_path.parent.mkdir(parents=True, exist_ok=True)
                config_path.write_text(config_text(opt), encoding="utf-8")
            except OSError as error:
                QMessageBox.warning(self, "Retro Meter",
                                    f"Your settings could not be saved.\n\nFile: {config_path}\nProblem: {error.strerror or error}")
                return
            if self.tell.isChecked() != self.meter.updates.on:
                self.meter.updates.set_on(self.tell.isChecked())
            if self.login.isChecked() != self.login_was:
                try:
                    set_autostart(self.login.isChecked())
                except OSError as error:
                    QMessageBox.warning(self, "Retro Meter",
                                        "Your other settings were saved, but the start-at-login choice could not be changed."
                                        f"\n\nProblem: {error.strerror or error}")
            self.saved = dict(opt)
            self.accept()

        def reject(self):
            opt.update(self.saved)
            self.meter.apply_settings()
            super().reject()

        def closeEvent(self, event):
            self.reject()
            event.accept()

    app = QApplication(sys.argv[:1])
    app.setDesktopFileName("retro-meter")
    # The widget is a tool window, which Qt does not count, so closing the
    # settings window would otherwise look like the last window closing.
    app.setQuitOnLastWindowClosed(False)
    icon = QIcon.fromTheme("retro-meter")
    if icon.isNull():
        pixmap = QPixmap()
        if pixmap.loadFromData(ICON_SVG.encode(), "SVG"):
            icon = QIcon(pixmap)
    app.setWindowIcon(icon)
    meter = Meter()
    if preview:
        meter.samples = ((42, 53), (68, 64), (57, None), 34)
        meter.shown = [42.0, 68.0, 57.0]
        meter.ensurePolished()
        if dialog_preview:
            dialog = SettingsDialog(meter)
            dialog.load()
            dialog.adjustSize()
            dialog.ensurePolished()
            return 0 if dialog.grab().save(dialog_preview) else 1
        meter.gear_hover = gear_hover
        meter.tip = os.environ.get("RETRO_METER_PREVIEW_TIP") == "1"
        meter.update_tip = os.environ.get("RETRO_METER_PREVIEW_UPDATE", "")
        return 0 if meter.grab().save(preview) else 1
    position = meter.restored_position()
    if position is not None:
        meter.move(position)
    meter.show()
    QTimer.singleShot(250, meter.hide_panel_entry)
    if not placement.value("welcome_shown", False, type=bool):
        QTimer.singleShot(600, meter.show_tip)
    for message in LOAD_ERRORS:
        QTimer.singleShot(800, lambda message=message: QMessageBox.warning(None, "Retro Meter", message))
    meter.updates.start()
    result = app.exec_()
    meter.pool.shutdown(wait=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--install", action="store_true", help="add a per-user launcher and start at login (not needed with the .deb)")
    options.add_argument("--preview", metavar="PNG", help="render a preview with sample readings")
    parser.add_argument("--style", choices=("vu", "led", "ring"), help="gauge style for this run")
    parser.add_argument("--preview-settings", metavar="PNG", help=argparse.SUPPRESS)
    parser.add_argument("--preview-hover", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.install:
        install()
    else:
        sys.exit(run(args.preview, args.style, args.preview_settings, args.preview_hover))
