"""Back side of the hint card: the settings, drawn as the rear panel of a device (screws, sticker, serial)."""
import random

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from settings_store import build_info

AMBER = "#FFC24B"

STYLE = """
QLabel { color: #E9ECF1; background: transparent; }
QLineEdit, QComboBox, QKeySequenceEdit QLineEdit {
    background: rgba(255,255,255,20); border: 1px solid rgba(255,255,255,45); border-radius: 6px;
    padding: 4px 8px; color: #EEF0F4; selection-background-color: #FFC24B; selection-color: #15171c; }
QLineEdit:focus, QComboBox:focus { border-color: #FFC24B; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #23262d; color: #EEF0F4; border: 1px solid #454a55;
    selection-background-color: #FFC24B; selection-color: #15171c; outline: none; }
QPushButton { background: rgba(255,255,255,16); border: 1px solid rgba(255,255,255,45); color: #C9CED8;
    padding: 4px 10px; }
QPushButton:hover { background: rgba(255,255,255,30); }
QPushButton:checked { background: #FFC24B; border-color: #FFC24B; color: #15171c; font-weight: 600; }
QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,45); border-radius: 2px; }
QSlider::sub-page:horizontal { background: #FFC24B; border-radius: 2px; }
QSlider::handle:horizontal { background: #F4F5F7; width: 14px; margin: -5px 0; border-radius: 7px; }
"""


def ui_font(pt, weight=QFont.Normal, spacing=0.0, family="Segoe UI"):
    f = QFont(family, pt)
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


class Segmented(QWidget):
    picked = Signal(str)

    def __init__(self, options, value):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.TabFocus)
            b.setStyleSheet("border-radius: 6px;")
            b.clicked.connect(lambda _=False, k=key: self.picked.emit(k))
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b, 1)
        self.buttons.get(value, next(iter(self.buttons.values()))).setChecked(True)


class LevelBar(QWidget):
    """Input level of the captured device: the proof that sound is actually arriving."""

    def __init__(self):
        super().__init__()
        self.level = self.peak = 0.0
        self.setFixedHeight(10)

    def set_level(self, rms: float):
        x = 0.0 if rms <= 1e-5 else max(0.0, min(1.0, 1 + __import__("math").log10(rms) / 2.6))  # -52 dB..0
        self.level = max(x, self.level * 0.82)
        self.peak = max(x, self.peak - 0.012)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 28))
        p.drawRoundedRect(self.rect(), 4, 4)
        w = self.width() * self.level
        if w >= 1:
            g = QLinearGradient(0, 0, self.width(), 0)
            g.setColorAt(0, QColor("#4ADE80"))
            g.setColorAt(0.7, QColor(AMBER))
            g.setColorAt(1, QColor("#FF5C6C"))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(0, 0, w, self.height()), 4, 4)
        if self.peak > 0.02:
            p.setBrush(QColor(255, 255, 255, 200))
            p.drawRect(QRectF(self.width() * self.peak - 2, 0, 2, self.height()))


class Row(QWidget):
    """label + control (+ optional hint). Rows are also the pieces of the easter egg."""

    def __init__(self, label, control, hint=None):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 3, 6, 3)
        v.setSpacing(3)
        h = QHBoxLayout()
        h.setSpacing(10)
        lab = QLabel(label)
        lab.setFont(ui_font(8, QFont.DemiBold, 1.4))
        lab.setStyleSheet("color: rgba(255,255,255,135);")
        lab.setFixedWidth(108)
        h.addWidget(lab)
        h.addWidget(control, 1)
        v.addLayout(h)
        if hint:
            t = QLabel(hint)
            t.setFont(ui_font(8))
            t.setStyleSheet("color: rgba(255,255,255,110);")
            t.setWordWrap(True)
            t.setContentsMargins(118, 0, 0, 0)
            v.addWidget(t)


class Sticker(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(72)
        self.note = "без гарантии · не вскрывать (уже вскрыли)"

    def set_note(self, text):
        self.note = text
        self.update()

    def paintEvent(self, _):
        h, d = build_info()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        p.rotate(-0.8)
        r = QRectF(-200, -30, 400, 60)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawRoundedRect(r.translated(1.5, 2), 4, 4)
        p.setBrush(QColor("#D8DBE0"))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("#16181d"))
        p.setFont(ui_font(10, QFont.Bold, 2.0))
        p.drawText(QRectF(-188, -28, 250, 18), Qt.AlignVCenter, "СУФЛЁР · STUD")
        p.setFont(ui_font(9, QFont.DemiBold, 0.6, "Consolas"))
        p.drawText(QRectF(-188, -9, 260, 17), Qt.AlignVCenter, f"S/N {h} · {d}")
        p.setFont(ui_font(7))
        p.drawText(QRectF(-188, 10, 270, 16), Qt.AlignVCenter, self.note)
        rnd = random.Random(h)  # barcode derived from the commit hash
        x = 92.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#16181d"))
        while x < 188:
            w = rnd.choice((1.2, 1.2, 2.2, 3.4))
            p.drawRect(QRectF(x, -22, w, 44))
            x += w + rnd.choice((1.4, 2.0, 2.8))


class SettingsPage(QWidget):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.ghosts = []  # slots (QRect) of pieces that are scattered over the screen
        self.setStyleSheet(STYLE)
        self.setFont(ui_font(10))
        self._timers = {}
        rnd = random.Random(7)
        self.screw_angles = [rnd.uniform(0, 180) for _ in range(4)]

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 34, 30, 16)
        lay.setSpacing(2)
        title = QLabel("НАСТРОЙКИ")
        title.setFont(ui_font(9, QFont.Bold, 3.0))
        title.setStyleSheet(f"color: {AMBER};")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        lay.addSpacing(6)

        self.rows = []

        def row(label, control, hint=None):
            r = Row(label, control, hint)
            self.rows.append(r)
            lay.addWidget(r)
            return r

        self.names = self._line(", ".join(settings.get("me")), "me", as_list=True)
        row("ОБРАЩЕНИЯ", self.names, "Через запятую; первое — основное имя.")
        row("ПРЕДМЕТ", self._line(settings.get("subject"), "subject", placeholder="например, матанализ"))
        row("ТЕРМИНЫ", self._line(", ".join(settings.get("terms")), "terms", as_list=True,
                                  placeholder="слова, которые часто звучат на паре"))

        audio = QWidget()
        al = QVBoxLayout(audio)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(4)
        self.device = QComboBox()
        self.device.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device.addItem("Системный вывод по умолчанию", "")
        self.device.activated.connect(lambda i: settings.set("audio_device", self.device.itemData(i)))
        self.level = LevelBar()
        al.addWidget(self.device)
        al.addWidget(self.level)
        row("ЗВУК", audio)

        mode = Segmented((("fast", "быстро"), ("balance", "баланс"), ("smart", "умно")), settings.get("mode"))
        mode.picked.connect(lambda v: settings.set("mode", v))
        row("РЕЖИМ", mode, "Пока меняет только точность распознавания; выбор моделей — следующий шаг.")

        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(20, 235)
        self.opacity.setValue(int(settings.get("opacity")))
        self.opacity.valueChanged.connect(lambda v: self._later("opacity", v, 60))
        row("ПЛОТНОСТЬ", self.opacity, "Левее — прозрачнее.")

        self.hotkey = QKeySequenceEdit(QKeySequence(settings.get("hotkey")))
        self.hotkey.setMaximumSequenceLength(1)
        self.hotkey.editingFinished.connect(
            lambda: settings.set("hotkey", self.hotkey.keySequence().toString(QKeySequence.PortableText)))
        self.hotkey_row = row("ХОТКЕЙ", self.hotkey, "Спрятать / показать окно из любой программы.")

        gesture = Segmented((("flip", "переворот"), ("shake", "тряска"), ("both", "оба")), settings.get("gesture"))
        gesture.picked.connect(lambda v: settings.set("gesture", v))
        row("ОТКРЫВАТЬ", gesture)

        restart = QLabel("⟳ Только после перезапуска (правятся в config.json): модель, язык, LLM.")
        restart.setFont(ui_font(8))
        restart.setStyleSheet("color: rgba(255,194,75,170);")
        restart.setAlignment(Qt.AlignCenter)
        lay.addSpacing(4)
        lay.addWidget(restart)
        lay.addSpacing(4)
        self.sticker = Sticker()
        lay.addWidget(self.sticker)

    def _line(self, text, key, as_list=False, placeholder=""):
        e = QLineEdit(text)
        e.setPlaceholderText(placeholder)

        def value():
            if not as_list:
                return e.text().strip()
            items = [x.strip() for x in e.text().split(",") if x.strip()]
            return items if (items or key != "me") else self.settings.get("me")  # a name is mandatory

        e.textEdited.connect(lambda _: self._later(key, value, 600))
        e.editingFinished.connect(lambda: self.settings.set(key, value()))
        return e

    def _later(self, key, value, ms):
        """Debounce: write config.json once the user pauses, not on every keystroke."""
        t = self._timers.get(key)
        if t is None:
            t = self._timers[key] = QTimer(self, singleShot=True)
        else:
            t.timeout.disconnect()
        t.timeout.connect(lambda: self.settings.set(key, value() if callable(value) else value))
        t.start(ms)

    def set_devices(self, names, current=""):
        self.device.clear()
        self.device.addItem("Системный вывод по умолчанию", "")
        for n in names:
            self.device.addItem(n.replace(" [Loopback]", ""), n)
        self.device.setCurrentIndex(max(0, self.device.findData(current)))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, QColor(48, 52, 61, 236))
        g.setColorAt(1, QColor(27, 29, 35, 244))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, 8, 8)
        rnd = random.Random(3)  # brushed metal
        for y in range(2, r.height() - 2, 3):
            p.setPen(QColor(255, 255, 255, rnd.randint(3, 9)))
            p.drawLine(2, y, r.width() - 3, y)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(8.5, 8.5, r.width() - 17, r.height() - 17), 6, 6)
        for (x, y), a in zip(((19, 19), (r.width() - 19, 19), (19, r.height() - 19),
                              (r.width() - 19, r.height() - 19)), self.screw_angles):
            rg = QRadialGradient(x - 2, y - 2, 10)
            rg.setColorAt(0, QColor("#B9BEC8"))
            rg.setColorAt(1, QColor("#4A4F59"))
            p.setPen(QPen(QColor(0, 0, 0, 140), 1))
            p.setBrush(rg)
            p.drawEllipse(QRectF(x - 7, y - 7, 14, 14))
            p.save()
            p.translate(x, y)
            p.rotate(a)
            p.setPen(QPen(QColor(25, 27, 32), 2))
            p.drawLine(-4, 0, 4, 0)
            p.drawLine(0, -4, 0, 4)
            p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.DashLine))
        p.setBrush(QColor(0, 0, 0, 55))
        for g_ in self.ghosts:
            p.drawRoundedRect(QRectF(g_).adjusted(1, 1, -1, -1), 8, 8)
