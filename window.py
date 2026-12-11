"""Always-on-top hint window (Qt / PySide6): dark acrylic, rounded corners, smooth transitions.

Use from other code:  win = HintWindow(); win.question.emit(ev)  (thread-safe; ev as from Understander)
Demo:                 python window.py --demo [--shot out.png]
"""
import argparse
import ctypes
import json
import os
import sys
from ctypes import wintypes

from PySide6.QtCore import (QEasingCurve, QPoint, QPropertyAnimation, QRect, QSequentialAnimationGroup,
                            Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QLabel, QMenu, QVBoxLayout, QWidget)

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "window_state.json")  # position of the window, git-ignored

ACCENT = {"me": QColor("#FF5C6C"), "all": QColor("#FFC24B"), "other": QColor("#8E96A3")}
WIDTH = 560


def _dwm(hwnd: int, attr: int, value: int):
    v = ctypes.c_int(value)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))


class _ACCENT(ctypes.Structure):
    _fields_ = [("State", ctypes.c_int), ("Flags", ctypes.c_int), ("Color", ctypes.c_uint), ("Anim", ctypes.c_int)]


class _WCAD(ctypes.Structure):
    _fields_ = [("Attr", ctypes.c_int), ("Data", ctypes.POINTER(_ACCENT)), ("Size", ctypes.c_size_t)]


def apply_backdrop(hwnd: int, tint=(14, 16, 22, 150)):
    """Windows 11: dark mode, native rounded corners, acrylic blur behind the window.
    The accent-policy acrylic (unlike DWMSBT_TRANSIENTWINDOW) keeps blurring while the window is inactive,
    which is our normal state: the hint window never takes focus."""
    _dwm(hwnd, 20, 1)   # DWMWA_USE_IMMERSIVE_DARK_MODE
    _dwm(hwnd, 33, 2)   # DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND
    r, g, b, a = tint
    acc = _ACCENT(4, 2, (a << 24) | (b << 16) | (g << 8) | r, 0)  # ACCENT_ENABLE_ACRYLICBLURBEHIND, ABGR tint
    data = _WCAD(19, ctypes.pointer(acc), ctypes.sizeof(acc))      # WCA_ACCENT_POLICY
    ctypes.windll.user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data))


def pick_font() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI"):
        if f in fams:
            return f
    return QApplication.font().family()


class HintWindow(QWidget):
    question = Signal(dict)  # emit from any thread

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH)
        self.accent = QColor("#8E96A3")
        self._drag = None
        self._busy = None
        self._pending = None
        fam = pick_font()

        self.chip = QLabel()
        self.chip.setFont(self._font(fam, 9, QFont.DemiBold, spacing=1.6))
        self.when = QLabel()
        self.when.setFont(self._font(fam, 9, QFont.Normal))
        self.when.setStyleSheet("color: rgba(255,255,255,90);")
        self.q = QLabel()
        self.q.setFont(self._font(fam, 11, QFont.Normal))
        self.q.setWordWrap(True)
        self.q.setStyleSheet("color: rgba(255,255,255,140);")
        self.a = QLabel()
        self.a.setFont(self._font(fam, 21, QFont.DemiBold))
        self.a.setWordWrap(True)
        self.a.setStyleSheet("color: rgba(255,255,255,245);")

        self.content = QWidget(self)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.chip)
        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(26, 18, 22, 20)
        lay.setSpacing(6)
        lay.addWidget(top)
        lay.addWidget(self.q)
        lay.addSpacing(4)
        lay.addWidget(self.a)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.content)
        self.fx = QGraphicsOpacityEffect(self.content)
        self.content.setGraphicsEffect(self.fx)

        self.question.connect(self.show_hint)
        self.set_idle("Слушаю…")
        self._restore_pos()

    @staticmethod
    def _font(fam, pt, weight, spacing=0.0):
        f = QFont(fam, pt)
        f.setWeight(weight)
        if spacing:
            f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
        return f

    # ---------- content ----------
    def _fill(self, kind: str, chip: str, q: str, a: str):
        self.accent = ACCENT.get(kind, ACCENT["other"])
        self.chip.setText(chip)
        self.chip.setStyleSheet(f"color: {self.accent.name()};")
        self.q.setText(q)
        self.q.setVisible(bool(q))
        self.a.setText(a)
        self.a.setVisible(bool(a))
        self.content.layout().activate()
        self.update()

    def set_idle(self, text: str):
        self._fill("other", text.upper(), "", "")
        self.setFixedHeight(self.content.sizeHint().height())

    def show_hint(self, ev: dict):
        kind = ev.get("addressee_type", "all")
        name = ev.get("addressee_name", "")
        chip = {"me": "ВАМ", "all": "ВСЕМ", "other": f"ДРУГОМУ · {name}".strip(" ·")}.get(kind, "ВОПРОС")
        data = (kind, chip, ev.get("question", ""), ev.get("answer", ""))
        if self._busy is not None:  # an animation runs: keep only the newest
            self._pending = data
            return
        self._swap(data)

    def _swap(self, data):
        if not self.isVisible():
            self.show()
        out = QPropertyAnimation(self.fx, b"opacity")
        out.setDuration(140)
        out.setEndValue(0.0)
        out.setEasingCurve(QEasingCurve.InQuad)
        grp = QSequentialAnimationGroup(self)
        grp.addAnimation(out)
        self._busy = grp

        def middle():
            self._fill(*data)
            h = self.content.sizeHint().height()
            top, bottom = self.y(), self.y() + self.height()
            # the window grows/shrinks downwards from its top edge
            self.setFixedHeight(h)
            self.move(self.x(), top)
            inn = QPropertyAnimation(self.fx, b"opacity")
            inn.setDuration(320)
            inn.setStartValue(0.0)
            inn.setEndValue(1.0)
            inn.setEasingCurve(QEasingCurve.OutCubic)
            slide = QPropertyAnimation(self.content, b"pos")
            slide.setDuration(320)
            slide.setStartValue(QPoint(0, 10))
            slide.setEndValue(QPoint(0, 0))
            slide.setEasingCurve(QEasingCurve.OutCubic)
            inn.finished.connect(self._done)
            self._anims = (inn, slide)
            inn.start()
            slide.start()

        out.finished.connect(middle)
        grp.start()

    def _done(self):
        self._busy = None
        if self._pending:
            data, self._pending = self._pending, None
            self._swap(data)

    # ---------- paint / backdrop ----------
    def showEvent(self, e):
        super().showEvent(e)
        apply_backdrop(int(self.winId()))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(0, 0, -1, -1)
        base = QColor(14, 16, 22, 40)  # light extra tint (the main one is in the acrylic itself)
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(r, 8, 8)
        # accent edge on the left
        c = QColor(self.accent)
        c.setAlpha(230)
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.setClipPath(path)
        p.setBrush(c)
        p.drawRect(QRect(0, 0, 4, self.height()))
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.drawRoundedRect(r, 8, 8)

    # ---------- drag / menu ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self._save_pos()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction("Закрыть", QApplication.quit)
        m.exec(e.globalPos())

    def _save_pos(self):
        try:
            json.dump({"x": self.x(), "y": self.y()}, open(STATE, "w"))
        except OSError:
            pass

    def _restore_pos(self):
        try:
            s = json.load(open(STATE))
            self.move(s["x"], s["y"])
        except (OSError, ValueError, KeyError):
            geo = QApplication.primaryScreen().availableGeometry()
            self.move(geo.right() - WIDTH - 24, geo.top() + 24)


DEMO = [
    {"addressee_type": "all", "addressee_name": "", "question": "Какую неопределённость получаем, если подставить бесконечность?",
     "answer": "Бесконечность делить на бесконечность"},
    {"addressee_type": "me", "addressee_name": "Андрей", "question": "Андрей, чему равен предел 5 делить на x при x → ∞?",
     "answer": "Ноль"},
    {"addressee_type": "other", "addressee_name": "Маша", "question": "Маша, как раскрывается неопределённость ∞ − ∞?",
     "answer": "Привести к общему знаменателю"},
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--shot", help="save a screenshot of the window area and exit")
    args = ap.parse_args()
    app = QApplication(sys.argv)
    win = HintWindow()
    win.show()
    if args.demo:
        for i, ev in enumerate(DEMO):
            QTimer.singleShot(900 + i * 3500, lambda ev=ev: win.question.emit(ev))
    if args.shot:
        def grab(n):
            g = win.frameGeometry().adjusted(-30, -30, 30, 30)
            app.primaryScreen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(args.shot.replace(".png", f"_{n}.png"))
        for n, ms in enumerate((600, 2400, 5600, 9000)):
            QTimer.singleShot(ms, lambda n=n: grab(n))
        QTimer.singleShot(9500, app.quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
