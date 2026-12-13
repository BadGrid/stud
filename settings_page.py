"""Back side of the hint card: the settings, drawn as the rear panel of a device.

All controls are custom painted (slide switches, fader, LED meter, keycaps) so nothing looks like a stock form.
"""
import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QImage, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QSlider, QVBoxLayout, QWidget

from fx import Spring, Ticker
from settings_store import build_info

AMBER = QColor("#FFC24B")
INK = QColor("#E8EAEF")
LABEL = QColor("#99A0AD")

MODE_NOTES = {
    "fast": "Чуть раньше (~2,3 с), но чаще ошибается.",
    "balance": "Обычный: ~2,6 с, находит больше всего.",
    "smart": "Меньше ложных, но ~3,8 с и почти вся видеопамять.",
}

STYLE = """
QLineEdit { background: transparent; border: none; padding: 0 10px; color: #F1F2F5;
    selection-background-color: #FFC24B; selection-color: #15171c; }
QComboBox { background: transparent; border: none; padding: 0 26px 0 10px; color: #F1F2F5; }
QComboBox::drop-down { border: none; width: 0; }
QComboBox QAbstractItemView { background: #1B1E25; color: #EEF0F4; border: 1px solid #3A3F4A; padding: 4px;
    selection-background-color: #FFC24B; selection-color: #15171c; outline: none; }
"""


def font(pt, weight=QFont.Normal, spacing=0.0, family="Bahnschrift"):
    f = QFont(family, pt)
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def recess(p: QPainter, r: QRectF, radius=7.0, glow=False):
    """A slot milled into the panel: dark floor, shadow under the upper lip, light on the lower one."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 30))
    p.drawRoundedRect(r.translated(0, 1), radius, radius)
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    g.setColorAt(0, QColor(6, 7, 10))
    g.setColorAt(0.35, QColor(15, 17, 22))
    g.setColorAt(1, QColor(23, 26, 32))
    p.setBrush(g)
    p.drawRoundedRect(r, radius, radius)
    p.setBrush(Qt.NoBrush)
    if glow:
        p.setPen(QPen(QColor(255, 194, 75, 60), 3))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        p.setPen(QPen(AMBER, 1))
    else:
        p.setPen(QPen(QColor(0, 0, 0, 170), 1))
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def metal(p: QPainter, r: QRectF, radius: float):
    """A raised aluminium part."""
    p.setPen(Qt.NoPen)
    for i, a in ((3, 35), (2, 55), (1, 80)):
        p.setBrush(QColor(0, 0, 0, a))
        p.drawRoundedRect(r.translated(0, i), radius, radius)
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    g.setColorAt(0, QColor("#E3E6EC"))
    g.setColorAt(0.45, QColor("#B4BAC5"))
    g.setColorAt(0.55, QColor("#99A0AD"))
    g.setColorAt(1, QColor("#C3C8D1"))
    p.setBrush(g)
    p.drawRoundedRect(r, radius, radius)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 150), 1))
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


class Field(QLineEdit):
    def __init__(self, text=""):
        super().__init__(text)
        self.setFixedHeight(32)
        self.setFont(font(11, family="Segoe UI"))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        recess(p, QRectF(self.rect()).adjusted(1, 1, -1, -2), glow=self.hasFocus())
        p.end()
        super().paintEvent(e)


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(32)
        self.setFont(font(10, family="Segoe UI"))
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        recess(p, QRectF(self.rect()).adjusted(1, 1, -1, -2), glow=self.hasFocus())
        p.setPen(Qt.NoPen)
        p.setBrush(AMBER)
        x, y = self.width() - 17, self.height() / 2
        p.drawPolygon(QPolygonF([QPointF(x - 5, y - 2), QPointF(x + 5, y - 2), QPointF(x, y + 4)]))
        p.setPen(INK)
        p.setFont(self.font())
        r = self.rect().adjusted(11, 0, -30, -1)
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(self.currentText(), Qt.ElideRight, r.width()))


class Switch(QWidget):
    """Slide switch with N positions; the knob rides on a spring. Click or drag."""
    picked = Signal(str)

    def __init__(self, options, value):
        super().__init__()
        self.options = list(options)
        keys = [k for k, _ in self.options]
        self.index = keys.index(value) if value in keys else 0
        self.knob = Spring(self.index, k=420, c=27)
        self.ticker = Ticker(self, self._step)
        self.setFixedHeight(34)
        self.setCursor(Qt.PointingHandCursor)

    def _step(self, dt):
        self.knob.step(dt)
        self.update()
        return not self.knob.resting(0.002, 0.02)

    def _pick(self, x):
        i = max(0, min(len(self.options) - 1, int(x / self.width() * len(self.options))))
        if i != self.index:
            self.index = self.knob.target = i
            self.ticker.start()
            self.picked.emit(self.options[i][0])

    def mousePressEvent(self, e):
        self._pick(e.position().x())

    def mouseMoveEvent(self, e):
        self._pick(e.position().x())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -3)
        recess(p, r, 9)
        w = r.width() / len(self.options)
        knob = QRectF(r.x() + self.knob.x * w + 3, r.y() + 3, w - 6, r.height() - 6)
        metal(p, knob, 7)
        p.setFont(font(10, QFont.DemiBold, 0.4))
        for i, (_, text) in enumerate(self.options):
            cell = QRectF(r.x() + i * w, r.y(), w, r.height())
            if abs(self.knob.x - i) < 0.5:
                p.setPen(Qt.NoPen)
                lamp = QPointF(knob.left() + 12, knob.center().y())
                glow = QRadialGradient(lamp, 9)
                glow.setColorAt(0, QColor(255, 160, 30, 190))
                glow.setColorAt(1, QColor(255, 160, 30, 0))
                p.setBrush(glow)
                p.drawEllipse(lamp, 9, 9)
                p.setBrush(QColor("#FF9F1C"))
                p.drawEllipse(lamp, 3, 3)
                p.setPen(QColor("#1A1D24"))
            else:
                p.setPen(LABEL)
            p.drawText(cell, Qt.AlignCenter, text)


class Fader(QSlider):
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setFixedHeight(36)
        self.setCursor(Qt.PointingHandCursor)

    def _x(self):
        return 12 + (self.width() - 24) * (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())

    def _set(self, x):
        t = (x - 12) / max(1, self.width() - 24)
        self.setValue(round(self.minimum() + max(0, min(1, t)) * (self.maximum() - self.minimum())))

    def mousePressEvent(self, e):
        self._set(e.position().x())

    def mouseMoveEvent(self, e):
        self._set(e.position().x())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        mid = 16
        for i in range(21):  # engraved scale
            x = 12 + (self.width() - 24) * i / 20
            p.setPen(QPen(QColor(255, 255, 255, 70 if i % 5 == 0 else 35), 1))
            p.drawLine(QPointF(x, 27), QPointF(x, 34 if i % 5 == 0 else 31))
        recess(p, QRectF(8, mid - 3, self.width() - 16, 7), 3.5)
        x = self._x()
        p.setPen(Qt.NoPen)
        g = QLinearGradient(8, 0, x, 0)
        g.setColorAt(0, QColor("#A8701A"))
        g.setColorAt(1, AMBER)
        p.setBrush(g)
        p.drawRoundedRect(QRectF(10, mid - 1.5, max(0.0, x - 10), 4), 2, 2)
        metal(p, QRectF(x - 11, mid - 13, 22, 24), 5)
        for dx in (-4, 0, 4):  # grip ridges
            p.setPen(QPen(QColor(60, 64, 74, 190), 1))
            p.drawLine(QPointF(x + dx, mid - 7), QPointF(x + dx, mid + 5))


class LevelBar(QWidget):
    """LED meter of the captured device: the proof that sound is actually arriving."""
    N = 34

    def __init__(self):
        super().__init__()
        self.level = self.peak = 0.0
        self.setFixedHeight(16)

    def set_level(self, rms: float):
        x = 0.0 if rms <= 1e-5 else max(0.0, min(1.0, 1 + math.log10(rms) / 2.6))  # -52 dB..0
        self.level = max(x, self.level * 0.82)
        self.peak = max(x, self.peak - 0.012)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 0, -1, -1)
        recess(p, r, 4)
        p.setPen(Qt.NoPen)
        step = (r.width() - 8) / self.N
        lit, top = int(self.level * self.N + 0.5), int(self.peak * self.N + 0.5) - 1
        for i in range(self.N):
            c = QColor("#3BE07A" if i < self.N * 0.65 else "#FFC24B" if i < self.N * 0.86 else "#FF5C6C")
            seg = QRectF(r.x() + 4 + i * step, r.y() + 3.5, step - 2.2, r.height() - 7)
            if i < lit or (i == top and self.peak > 0.02):
                c.setAlpha(55)
                p.setBrush(c)
                p.drawRoundedRect(seg.adjusted(-1.5, -1.5, 1.5, 1.5), 2, 2)
                c.setAlpha(255)
            else:
                c.setAlpha(32)
            p.setBrush(c)
            p.drawRoundedRect(seg, 1.2, 1.2)


class Keycaps(QWidget):
    """The hotkey shown as keys; click and press a new combination."""
    picked = Signal(str)

    def __init__(self, value):
        super().__init__()
        self.value, self.listening = value, False
        self.setFixedHeight(34)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, _):
        self.listening = True
        self.setFocus()
        self.update()

    def focusOutEvent(self, _):
        self.listening = False
        self.update()

    def keyPressEvent(self, e):
        if not self.listening:
            return super().keyPressEvent(e)
        key = e.key()
        if key == Qt.Key_Escape:
            self.listening = False
        elif key not in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr):
            mods = [n for flag, n in ((Qt.ControlModifier, "Ctrl"), (Qt.AltModifier, "Alt"),
                                      (Qt.ShiftModifier, "Shift"), (Qt.MetaModifier, "Meta")) if e.modifiers() & flag]
            vk = e.nativeVirtualKey()  # layout independent: Ctrl+Alt+Ы is still Ctrl+Alt+S
            name = chr(vk) if 48 <= vk <= 57 or 65 <= vk <= 90 else QKeySequence(key).toString()
            if mods or (name.startswith("F") and name[1:].isdigit()):
                self.value = "+".join(mods + [name])
                self.listening = False
                self.picked.emit(self.value)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font(10, QFont.DemiBold))
        if self.listening:
            r = QRectF(self.rect()).adjusted(1, 1, -1, -3)
            recess(p, r, 7, glow=True)
            p.setPen(AMBER)
            p.drawText(r, Qt.AlignCenter, "нажмите сочетание…  (Esc — отмена)")
            return
        x = 1.0
        for i, part in enumerate(self.value.split("+")):
            if i:
                p.setPen(LABEL)
                p.drawText(QRectF(x, 0, 18, 31), Qt.AlignCenter, "+")
                x += 18
            w = max(34, p.fontMetrics().horizontalAdvance(part) + 22)
            cap = QRectF(x, 2, w, 28)
            metal(p, cap, 6)
            p.setPen(QColor("#1A1D24"))
            p.drawText(cap, Qt.AlignCenter, part)
            x += w


class Row(QWidget):
    """label + control (+ optional hint). Rows are also the pieces of the easter egg."""

    def __init__(self, label, control, hint=None):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 3, 8, 3)
        v.setSpacing(2)
        h = QHBoxLayout()
        h.setSpacing(10)
        lab = QLabel(label)
        lab.setFont(font(9, QFont.DemiBold, 1.2))
        lab.setStyleSheet(f"color: {LABEL.name()};")
        lab.setFixedWidth(104)
        h.addWidget(lab)
        h.addWidget(control, 1)
        v.addLayout(h)
        self.hint = None
        if hint:
            t = self.hint = QLabel(hint)
            t.setFont(font(8, family="Segoe UI"))
            t.setStyleSheet("color: rgba(255,255,255,100);")
            t.setContentsMargins(116, 0, 0, 0)
            v.addWidget(t)


class Heading(QWidget):
    """Engraved section title with a milled line."""

    def __init__(self, text, big=False):
        super().__init__()
        self.text, self.big = text, big
        self.setFixedHeight(34 if big else 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font(13 if self.big else 9, QFont.Bold, 5.0 if self.big else 3.0))
        r = QRectF(self.rect()).adjusted(8, 0, -8, 0)
        w = p.fontMetrics().horizontalAdvance(self.text)
        x = r.center().x() - w / 2 if self.big else r.x()
        for dy, c in ((1, QColor(0, 0, 0, 220)), (0, AMBER)):
            p.setPen(c)
            p.drawText(QRectF(x, r.y() + dy, w + 20, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        y = r.center().y()
        spans = ((r.x(), x - 14), (x + w + 12, r.right())) if self.big else ((x + w + 12, r.right()),)
        for a, b in spans:
            p.setPen(QPen(QColor(0, 0, 0, 160), 1))
            p.drawLine(QPointF(a, y), QPointF(b, y))
            p.setPen(QPen(QColor(255, 255, 255, 34), 1))
            p.drawLine(QPointF(a, y + 1), QPointF(b, y + 1))


class Sticker(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(76)
        self.note = "без гарантии · не вскрывать (уже вскрыли)"

    def set_note(self, text):
        self.note = text
        self.update()

    def paintEvent(self, _):
        h, d = build_info()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        p.rotate(-0.9)
        r = QRectF(-206, -31, 412, 62)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(r.translated(1.5, 2.5), 4, 4)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor("#EDEAE0"))
        g.setColorAt(1, QColor("#CFCCC2"))
        p.setBrush(g)
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("#16181d"))
        p.setFont(font(12, QFont.Bold, 2.0))
        p.drawText(QRectF(-194, -29, 250, 20), Qt.AlignVCenter, "СУФЛЁР · STUD")
        p.setFont(font(9, QFont.DemiBold, 0.8, "Consolas"))
        p.drawText(QRectF(-194, -8, 260, 17), Qt.AlignVCenter, f"S/N {h} · {d}")
        p.setFont(font(7, family="Segoe UI"))
        p.drawText(QRectF(-194, 11, 280, 16), Qt.AlignVCenter, self.note)
        rnd = random.Random(h)  # barcode derived from the commit hash
        x = 98.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#16181d"))
        while x < 194:
            w = rnd.choice((1.2, 1.2, 2.2, 3.4))
            p.drawRect(QRectF(x, -23, w, 46))
            x += w + rnd.choice((1.4, 2.0, 2.8))


def _grain() -> QImage:
    """Brushed-anodized texture, generated once."""
    rnd = random.Random(3)
    img = QImage(560, 900, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    for y in range(img.height()):
        x = -rnd.randint(0, 120)
        while x < img.width():
            n = rnd.randint(30, 190)
            v = 255 if rnd.random() < 0.5 else 0
            p.setPen(QColor(v, v, v, rnd.randint(2, 11)))
            p.drawLine(x, y, x + n, y)
            x += n
    p.end()
    return img


class SettingsPage(QWidget):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.ghosts = []  # slots (QRect) of pieces that are scattered over the screen
        self.setStyleSheet(STYLE)
        self._timers = {}
        self._grain = None
        rnd = random.Random(7)
        self.screw_angles = [rnd.uniform(0, 90) for _ in range(4)]

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 18)
        lay.setSpacing(3)
        self.rows = []    # the settings themselves
        self.blocks = []  # everything that sits on the panel (they all fall out on a shake)

        def add(w):
            self.blocks.append(w)
            lay.addWidget(w)
            return w

        def row(label, control, hint=None):
            r = add(Row(label, control, hint))
            self.rows.append(r)
            return r

        add(Heading("НАСТРОЙКИ", big=True))
        add(Heading("ПАРА"))
        self.names = self._line(", ".join(settings.get("me")), "me", as_list=True)
        row("ОБРАЩЕНИЯ", self.names, "Через запятую; первое — основное имя.")
        row("ПРЕДМЕТ", self._line(settings.get("subject"), "subject", placeholder="например, матанализ"))
        row("ТЕРМИНЫ", self._line(", ".join(settings.get("terms")), "terms", as_list=True,
                                  placeholder="слова, которые часто звучат на паре"))

        add(Heading("ЗВУК"))
        audio = QWidget()
        al = QVBoxLayout(audio)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(5)
        self.device = Combo()
        self.device.addItem("Системный вывод по умолчанию", "")
        self.device.activated.connect(lambda i: settings.set("audio_device", self.device.itemData(i)))
        self.level = LevelBar()
        al.addWidget(self.device)
        al.addWidget(self.level)
        row("ИСТОЧНИК", audio)
        mode = Switch((("fast", "быстро"), ("balance", "баланс"), ("smart", "умно")), settings.get("mode"))
        mode.picked.connect(self._pick_mode)
        self.mode_row = row("РЕЖИМ", mode, MODE_NOTES.get(settings.get("mode"), ""))

        add(Heading("КОРПУС"))
        self.opacity = Fader()
        self.opacity.setRange(20, 235)
        self.opacity.setValue(int(settings.get("opacity")))
        self.opacity.valueChanged.connect(lambda v: self._later("opacity", v, 60))
        row("ПЛОТНОСТЬ", self.opacity)
        self.hotkey = Keycaps(settings.get("hotkey"))
        self.hotkey.picked.connect(lambda v: settings.set("hotkey", v))
        self.hotkey_row = row("ХОТКЕЙ", self.hotkey, "Спрятать / показать окно из любой программы.")
        gesture = Switch((("flip", "переворот"), ("shake", "тряска"), ("both", "оба")), settings.get("gesture"))
        gesture.picked.connect(lambda v: settings.set("gesture", v))
        row("ОТКРЫВАТЬ", gesture)

        restart = QLabel("⟳ После перезапуска (в config.json): язык и состав режимов.")
        restart.setFont(font(8, family="Segoe UI"))
        restart.setStyleSheet("color: rgba(255,194,75,160);")
        restart.setAlignment(Qt.AlignCenter)
        restart.setFixedHeight(24)
        add(restart)
        self.sticker = add(Sticker())

    def _pick_mode(self, mode):
        self.mode_row.hint.setText(MODE_NOTES[mode])
        self.settings.set("mode", mode)

    def set_mode_status(self, text: str, busy: bool):
        note = MODE_NOTES.get(self.settings.get("mode"), "")
        ok = not busy and text.startswith("Режим")
        self.mode_row.hint.setText(note if ok else text)
        self.mode_row.hint.setStyleSheet(f"color: {AMBER.name()};" if not ok else "color: rgba(255,255,255,100);")

    def _line(self, text, key, as_list=False, placeholder=""):
        e = Field(text)
        e.setPlaceholderText(placeholder)
        e.setCursorPosition(0)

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

    def paint_panel(self, p: QPainter, w: int, h: int):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, w, h)
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.setClipPath(path, Qt.IntersectClip)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(52, 57, 68, 250))
        g.setColorAt(0.5, QColor(35, 38, 47, 250))
        g.setColorAt(1, QColor(24, 26, 33, 250))
        p.fillRect(r, g)
        if self._grain is None:
            self._grain = _grain()
        p.drawImage(QPointF(0, 0), self._grain, QRectF(0, 0, w, h))
        sheen = QRadialGradient(w * 0.3, -40, w * 0.9)  # light from above
        sheen.setColorAt(0, QColor(255, 255, 255, 30))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(r, sheen)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 55), 1))  # bevel
        p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), 8, 8)
        p.setPen(QPen(QColor(0, 0, 0, 120), 1))
        p.drawRoundedRect(r.adjusted(9.5, 9.5, -9.5, -9.5), 6, 6)
        p.setPen(QPen(QColor(255, 255, 255, 24), 1))
        p.drawRoundedRect(r.adjusted(10.5, 10.5, -10.5, -10.5), 6, 6)
        for (x, y), a in zip(((19, 19), (w - 19, 19), (19, h - 19), (w - 19, h - 19)), self.screw_angles):
            self._screw(p, x, y, a)
        p.restore()

    @staticmethod
    def _screw(p, x, y, angle):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))  # countersink
        p.drawEllipse(QPointF(x, y), 8.5, 8.5)
        g = QRadialGradient(x - 2.5, y - 3, 11)
        g.setColorAt(0, QColor("#E8EBF0"))
        g.setColorAt(0.5, QColor("#979EAA"))
        g.setColorAt(1, QColor("#4B505B"))
        p.setBrush(g)
        p.drawEllipse(QPointF(x, y), 7, 7)
        p.save()
        p.translate(x, y)
        p.rotate(angle)
        p.setBrush(QColor(28, 30, 36))
        p.drawRoundedRect(QRectF(-4.6, -1.2, 9.2, 2.4), 1, 1)
        p.drawRoundedRect(QRectF(-1.2, -4.6, 2.4, 9.2), 1, 1)
        p.restore()

    def paintEvent(self, _):
        p = QPainter(self)
        self.paint_panel(p, self.width(), self.height())
        p.setRenderHint(QPainter.Antialiasing)
        for slot in self.ghosts:
            r = QRectF(slot).adjusted(2, 2, -2, -2)
            recess(p, r, 9)
            p.setPen(QPen(QColor(255, 194, 75, 70), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 9, 9)
