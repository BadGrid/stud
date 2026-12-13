"""Always-on-top hint window (Qt / PySide6): dark acrylic card; the settings are on its back side.

Use from other code:  win = HintWindow(settings); win.question.emit(ev)  (thread-safe; ev as from Understander)
Demo:                 python window.py --demo
"""
import argparse
import ctypes
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
from ctypes import wintypes

from PySide6.QtCore import (QAbstractNativeEventFilter, QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRect,
                            QRectF, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QLabel, QMenu, QVBoxLayout, QWidget

from fx import FlipScene, Piece, SpillScene, Stage, rounded
from settings_page import AMBER, SettingsPage
from settings_store import CONFIG, Settings

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "window_state.json")  # position of the window, git-ignored

ACCENT = {"me": QColor("#FF5C6C"), "all": QColor("#FFC24B"), "other": QColor("#8E96A3")}
WIDTH = 560
CORNER = 30          # px: the grab zone for flipping
FLIP_PULL = 0.6      # drag distance (in window widths) for a full 180 degrees


# ---------------------------------------------------------------- Win32 helpers
def _dwm(hwnd: int, attr: int, value: int):
    v = ctypes.c_int(value)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))


class _ACCENT(ctypes.Structure):
    _fields_ = [("State", ctypes.c_int), ("Flags", ctypes.c_int), ("Color", ctypes.c_uint), ("Anim", ctypes.c_int)]


class _WCAD(ctypes.Structure):
    _fields_ = [("Attr", ctypes.c_int), ("Data", ctypes.POINTER(_ACCENT)), ("Size", ctypes.c_size_t)]


def apply_backdrop(hwnd: int, tint=(14, 16, 22, 150), blur=True):
    """Windows 11: dark mode, native rounded corners, acrylic blur behind the window.
    The accent-policy acrylic (unlike DWMSBT_TRANSIENTWINDOW) keeps blurring while the window is inactive,
    which is our normal state: the hint window never takes focus."""
    _dwm(hwnd, 20, 1)   # DWMWA_USE_IMMERSIVE_DARK_MODE
    _dwm(hwnd, 33, 2)   # DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND
    r, g, b, a = tint
    # while dragging the blur is switched off: acrylic makes a moving window lag badly behind the mouse
    if not blur:
        a = max(a, 215)
    acc = _ACCENT(4 if blur else 2, 2, (a << 24) | (b << 16) | (g << 8) | r, 0)  # ACCENT_ENABLE_ACRYLICBLURBEHIND, ABGR tint
    data = _WCAD(19, ctypes.pointer(acc), ctypes.sizeof(acc))      # WCA_ACCENT_POLICY
    ctypes.windll.user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data))


def set_noactivate(hwnd: int, on: bool):
    """The front never steals focus from the lesson; the settings side must take it (typing)."""
    u = ctypes.windll.user32
    style = u.GetWindowLongW(wintypes.HWND(hwnd), -20)  # GWL_EXSTYLE
    style = style | 0x08000000 if on else style & ~0x08000000  # WS_EX_NOACTIVATE
    u.SetWindowLongW(wintypes.HWND(hwnd), -20, style)


def parse_hotkey(text: str):
    """'Ctrl+Alt+S' -> (win32 modifiers, virtual key) or None."""
    mods = {"ctrl": 2, "alt": 1, "shift": 4, "meta": 8}
    named = {"space": 0x20, "tab": 9, "return": 13, "enter": 13, "ins": 0x2D, "del": 0x2E, "home": 0x24,
             "end": 0x23, "pgup": 0x21, "pgdown": 0x22, "pause": 0x13, "`": 0xC0}
    m, vk = 0, None
    for part in (p.strip().lower() for p in text.split("+")):
        if part in mods:
            m |= mods[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            vk = 0x70 + int(part[1:]) - 1
        else:
            vk = named.get(part)
    return (m, vk) if vk else None


class HotkeyFilter(QAbstractNativeEventFilter):
    ID = 0x57D1

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, kind, message):
        if kind == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.ID:  # WM_HOTKEY
                self.callback()
        return False, 0

    def register(self, text: str) -> bool:
        ctypes.windll.user32.UnregisterHotKey(None, self.ID)
        k = parse_hotkey(text)
        return bool(k and ctypes.windll.user32.RegisterHotKey(None, self.ID, k[0] | 0x4000, k[1]))


# ---------------------------------------------------------------- gestures
class ShakeDetector:
    """A deliberate shake: 4+ sharp direction reversals (swings of 40+ px) within 1.1 s. Plain dragging never does."""
    SWING, COUNT, WINDOW = 40, 4, 1.1

    def __init__(self):
        self.reset()

    def reset(self):
        self.ext, self.dir, self.turns = [None, None], [0, 0], []

    def feed(self, x: float, y: float, now: float = None) -> bool:
        now = time.monotonic() if now is None else now
        for i, v in enumerate((x, y)):
            if self.ext[i] is None:
                self.ext[i] = v
                continue
            d = v - self.ext[i]
            if self.dir[i] == 0:
                if abs(d) >= 15:
                    self.dir[i], self.ext[i] = (1 if d > 0 else -1), v
            elif d * self.dir[i] > 0:
                self.ext[i] = v
            elif abs(d) >= self.SWING:
                self.dir[i], self.ext[i] = -self.dir[i], v
                self.turns.append(now)
        self.turns = [t for t in self.turns if now - t <= self.WINDOW]
        if len(self.turns) >= self.COUNT:
            self.reset()
            return True
        return False


def render(widget) -> QPixmap:
    """Widget and children onto a transparent pixmap (works for hidden widgets too)."""
    dpr = widget.devicePixelRatioF()
    pm = QPixmap(widget.size() * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    widget.render(pm, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
    return pm


# ---------------------------------------------------------------- the window
def pick_font() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI"):
        if f in fams:
            return f
    return QApplication.font().family()


MENU_STYLE = """
QMenu { background: #1C1F27; border: 1px solid #434956; border-radius: 10px; padding: 6px;
    font-family: Bahnschrift; font-size: 11pt; color: #E8EAEF; }
QMenu::item { padding: 8px 22px 8px 14px; border-radius: 6px; margin: 1px 0; }
QMenu::item:selected { background: #FFC24B; color: #15171C; }
QMenu::separator { height: 1px; background: #353A46; margin: 5px 8px; }
"""


class HintWindow(QWidget):
    question = Signal(dict)  # emit from any thread
    mode_status = Signal(str, bool)  # text, busy — from the model switching thread

    def __init__(self, settings: Settings = None):
        super().__init__()
        self.settings = settings or Settings()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.accent = ACCENT["other"]
        self.level = 0.0            # input level (RMS), written by the audio thread
        self.side = 0               # 0 = hints, 1 = settings
        self.flipping = False       # an overlay animation is playing instead of the window
        self.scene = None
        self.stage = Stage()
        self.pieces = []
        self.shake = ShakeDetector()
        self._mode = None           # current mouse gesture: "move" | "corner" | "flip"
        self._dragging = False
        self._busy = self._pending = None
        self._after_flip = None
        self.front_h = 80
        fam = pick_font()

        self.front = QWidget(self)
        self.chip = QLabel()
        self.chip.setFont(self._font(fam, 9, QFont.DemiBold, spacing=1.6))
        self.q = QLabel()
        self.q.setFont(self._font(fam, 11, QFont.Normal))
        self.q.setWordWrap(True)
        self.q.setStyleSheet("color: rgba(255,255,255,140);")
        self.a = QLabel()
        self.a.setFont(self._font(fam, 21, QFont.DemiBold))
        self.a.setWordWrap(True)
        self.a.setStyleSheet("color: rgba(255,255,255,245);")
        lay = QVBoxLayout(self.front)
        lay.setContentsMargins(26, 18, 22, 20)
        lay.setSpacing(6)
        lay.addWidget(self.chip)
        lay.addWidget(self.q)
        lay.addSpacing(4)
        lay.addWidget(self.a)
        self.fx = QGraphicsOpacityEffect(self.front)
        self.fx.setOpacity(1.0)
        self.front.setGraphicsEffect(self.fx)

        self.back = SettingsPage(self.settings, self)
        self.back.hide()

        self.front_pos = self._restore_pos()
        self.hotkey = HotkeyFilter(self.toggle_visible)
        QApplication.instance().installNativeEventFilter(self.hotkey)
        self._register_hotkey()
        self.settings.changed.connect(self._on_setting)
        self.meter = QTimer(self)
        self.meter.timeout.connect(self._tick_meter)
        self.meter.start(33)

        self.question.connect(self.show_hint)
        self.mode_status.connect(self.back.set_mode_status)
        self.set_idle("Слушаю…")

    @staticmethod
    def _font(fam, pt, weight, spacing=0.0):
        f = QFont(fam, pt)
        f.setWeight(weight)
        if spacing:
            f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
        return f

    # ---------- geometry ----------
    def _height(self, w: QWidget) -> int:
        w.ensurePolished()
        lay = w.layout()
        lay.activate()
        return lay.totalHeightForWidth(WIDTH) if lay.hasHeightForWidth() else w.sizeHint().height()

    def _rest(self, side: int) -> QRect:
        x, y = self.front_pos.x(), self.front_pos.y()
        if side == 0:
            return QRect(x, y, WIDTH, self.front_h)
        h = self._height(self.back)
        scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        return QRect(x, max(scr.top(), min(y, scr.bottom() - h - 8)), WIDTH, h)

    def _place(self):
        g = self._rest(self.side)
        self.front.setGeometry(0, 0, WIDTH, self.front_h)
        if self.side == 1:
            self.back.setGeometry(0, 0, WIDTH, g.height())
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.setGeometry(g)
        self.update()

    # ---------- hint content ----------
    def _fill(self, kind: str, chip: str, q: str, a: str):
        self.accent = ACCENT.get(kind, ACCENT["other"])
        self.chip.setText(chip)
        self.chip.setStyleSheet(f"color: {self.accent.name()};")
        self.q.setText(q)
        self.q.setVisible(bool(q))
        self.a.setText(a)
        self.a.setVisible(bool(a))
        self.front_h = self._height(self.front)
        self.front.resize(WIDTH, self.front_h)
        if self.side == 0 and not self.flipping:
            self._place()

    def set_idle(self, text: str):
        self._fill("other", text.upper(), "", "")

    def show_hint(self, ev: dict):
        kind = ev.get("addressee_type", "all")
        name = ev.get("addressee_name", "")
        chip = {"me": "ВАМ", "all": "ВСЕМ", "other": f"ДРУГОМУ · {name}".strip(" ·")}.get(kind, "ВОПРОС")
        data = (kind, chip, ev.get("question", ""), ev.get("answer", ""))
        if self.side == 1 or self.flipping:  # settings are open: prepare the front quietly
            self._fill(*data)
        elif self._busy is not None:  # an animation runs: keep only the newest
            self._pending = data
        else:
            self._swap(data)

    def _swap(self, data):
        out = QPropertyAnimation(self.fx, b"opacity", self)
        out.setDuration(140)
        out.setEndValue(0.0)
        out.setEasingCurve(QEasingCurve.InQuad)
        self._busy = out

        def middle():
            self._fill(*data)
            inn = QPropertyAnimation(self.fx, b"opacity", self)
            inn.setDuration(320)
            inn.setStartValue(0.0)
            inn.setEndValue(1.0)
            inn.setEasingCurve(QEasingCurve.OutCubic)
            slide = QPropertyAnimation(self.front, b"pos", self)
            slide.setDuration(320)
            slide.setStartValue(QPoint(0, 10))
            slide.setEndValue(QPoint(0, 0))
            slide.setEasingCurve(QEasingCurve.OutCubic)
            inn.finished.connect(self._done)
            self._busy = inn
            inn.start()
            slide.start()

        out.finished.connect(middle)
        out.start()

    def _done(self):
        self._busy = None
        if self._pending:
            data, self._pending = self._pending, None
            self._swap(data)

    # ---------- animations (played on the overlay) ----------
    def _snapshot(self) -> QPixmap:
        """What the card looks like on screen right now, blur included."""
        g = self.geometry()
        scr = QApplication.screenAt(g.center()) or QApplication.primaryScreen()
        o = scr.geometry().topLeft()
        return scr.grabWindow(0, g.x() - o.x(), g.y() - o.y(), g.width(), g.height())

    def _front_image(self) -> QPixmap:
        """The hint side drawn by hand (it is not on screen while the settings are)."""
        self.front.resize(WIDTH, self.front_h)
        self.front.layout().activate()
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(WIDTH * dpr), int(self.front_h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRect(0, 0, WIDTH, self.front_h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(22, 24, 31, 236))
        p.drawRoundedRect(r, 9, 9)
        self._paint_front_base(p, r)
        p.drawPixmap(0, 0, render(self.front))
        p.end()
        return pm

    def _back_image(self):
        self.back.resize(WIDTH, self._height(self.back))
        self.back.layout().activate()
        return render(self.back)

    def _step_aside(self):
        """Out of the way (not hidden: it keeps the mouse grab) while the overlay performs."""
        QTimer.singleShot(30, lambda: self.flipping and self.move(self.x(), self._offscreen()))

    def _offscreen(self) -> int:
        return max(s.geometry().bottom() for s in QApplication.screens()) + 3000

    def begin_flip(self):
        self.gather_pieces()
        self.fx.setOpacity(1.0)
        front, back = self._rest(0), self._rest(1)
        shot = self._snapshot()
        pms = (shot, self._back_image()) if self.side == 0 else (self._front_image(), shot)
        self.scene = FlipScene(pms[0], pms[1], front, back, self.side)
        self.flipping = True
        self.stage.play(self.scene, front.united(back), self._flip_done)
        self._step_aside()

    def flip_to(self, side: int, then=None):
        if not self.flipping:
            if side == self.side:
                return
            self.begin_flip()
        elif not isinstance(self.scene, FlipScene):
            return
        self._after_flip = then
        self.scene.flip_to(side)
        self.stage.ticker.start()

    def _flip_done(self):
        side = self.scene.side
        self._finish(side)
        then, self._after_flip = self._after_flip, None
        if then:
            QTimer.singleShot(60, then)

    def _finish(self, side: int):
        self.flipping = False
        self.scene = None
        self._show_side(side)
        # keep the last frame on screen until the real window has painted under it
        QTimer.singleShot(60, lambda: self.flipping or self.stage.stop())

    def _show_side(self, side: int):
        self.side = side
        self.front.setVisible(side == 0)
        self.back.setVisible(side == 1)
        self._place()
        self.repaint()
        set_noactivate(int(self.winId()), side == 0)
        if side == 1:
            self.activateWindow()

    # ---------- shake: the settings spill out ----------
    def spill(self):
        if self.side == 1 or self.flipping:
            return
        front, back = self._rest(0), self._rest(1)
        shot = self._snapshot()
        self.back.resize(WIDTH, back.height())
        self.back.layout().activate()
        parts = [(render(w), w.geometry()) for w in self.back.blocks]
        self.scene = SpillScene(shot, front, back, parts, self.back.paint_panel)
        self.flipping = True
        self.stage.play(self.scene, front.united(back), lambda: self._finish(1))
        self._step_aside()

    def gather_back(self):
        """Shake on the settings side: everything goes back into the card."""
        if self.side != 1 or self.flipping:
            return
        self.gather_pieces()
        front, back = self._rest(0), self._rest(1)
        parts = [(render(w), w.geometry()) for w in self.back.blocks]
        self.scene = SpillScene(self._front_image(), front, back, parts, self.back.paint_panel, reverse=True)
        self.flipping = True
        self.stage.play(self.scene, front.united(back), lambda: self._finish(0))
        self._step_aside()

    # ---------- easter egg: shake + flip ----------
    def scatter(self):
        if self.side != 1 or self.flipping or self.pieces:
            return
        scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        for row in self.back.rows:
            pm = render(row)

            def home(r=row):
                return r.mapToGlobal(QPoint(0, 0))

            piece = Piece(pm, row.size(), home(), home, self._piece_home, scr, QColor(AMBER))
            piece.row = row
            hide = QGraphicsOpacityEffect(row)
            hide.setOpacity(0.0)
            row.setGraphicsEffect(hide)
            row.setEnabled(False)
            self.back.ghosts.append(row.geometry())
            self.pieces.append(piece)
            piece.show()
        self.back.sticker.set_note("детали разлетелись — соберите мышкой по местам")
        self.back.update()

    def _piece_home(self, piece):
        if piece not in self.pieces:
            return
        self.pieces.remove(piece)
        row = piece.row
        row.setGraphicsEffect(None)
        row.setEnabled(True)
        if row.geometry() in self.back.ghosts:
            self.back.ghosts.remove(row.geometry())
        piece.ticker.stop()
        piece.hide()
        piece.deleteLater()
        self.back.update()
        if not self.pieces:
            self.back.sticker.set_note("СОБРАНО ✔ гарантия восстановлена")

    def gather_pieces(self):
        for piece in list(self.pieces):
            self._piece_home(piece)

    # ---------- settings ----------
    def _on_setting(self, key, value):
        if key == "opacity" and self.isVisible():
            apply_backdrop(int(self.winId()), (14, 16, 22, int(value)))
        elif key == "hotkey":
            self._register_hotkey()
        elif key == "gesture":
            self.update()

    def _register_hotkey(self):
        text = self.settings.get("hotkey")
        if text and not self.hotkey.register(text):
            self.back.sticker.set_note(f"хоткей {text} занят или не поддерживается")

    def toggle_visible(self):
        if self.isVisible():
            self.gather_pieces()
            if self.flipping:
                self._finish(self.side)
            self.stage.stop()
            self.hide()
        else:
            self.show()

    def _tick_meter(self):
        if self.side == 1 and self.back.isVisible():
            self.back.level.set_level(self.level)

    # ---------- paint ----------
    def showEvent(self, e):
        super().showEvent(e)
        hwnd = int(self.winId())
        apply_backdrop(hwnd, (14, 16, 22, int(self.settings.get("opacity"))))
        set_noactivate(hwnd, self.side == 0)

    def _paint_front_base(self, p, r):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(14, 16, 22, 40))  # light extra tint (the main one is in the acrylic itself)
        p.drawRoundedRect(r, 8, 8)
        c = QColor(self.accent)
        c.setAlpha(230)
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), 8, 8)
        p.setClipPath(path)
        p.setBrush(c)
        p.drawRect(QRect(0, 0, 4, r.height() + 1))
        p.setClipping(False)

    def paintEvent(self, e):
        if self.side != 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(0, 0, -1, -1)
        self._paint_front_base(p, r)
        if self.settings.get("gesture") != "shake":  # dog-ear: "pull here"
            x, y = r.right(), r.bottom()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 46))
            p.drawPolygon(QPolygonF([QPointF(x - 18, y), QPointF(x, y - 18), QPointF(x - 16, y - 16)]))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.drawRoundedRect(r, 8, 8)

    # ---------- mouse ----------
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or self.flipping:
            return
        pos = e.position()
        g = e.globalPosition().toPoint()
        corner = (min(pos.x(), self.width() - pos.x()) <= CORNER
                  and min(pos.y(), self.height() - pos.y()) <= CORNER)
        self.shake.reset()
        self._press = g
        if corner and self.settings.get("gesture") in ("flip", "both"):
            self._mode = "corner"  # becomes "flip" once the mouse actually moves
        else:
            self._mode = "move"
            self._offset = g - self.pos()

    def mouseMoveEvent(self, e):
        if self._mode is None or not e.buttons() & Qt.LeftButton:
            return
        self.drag_to(e.globalPosition().toPoint())

    def _blur(self, on: bool):
        apply_backdrop(int(self.winId()), (14, 16, 22, int(self.settings.get("opacity"))), blur=on)

    def drag_to(self, g: QPoint, now: float = None):
        if self._mode == "move":
            if not self._dragging:
                if (g - self._press).manhattanLength() < 4:
                    return
                self._dragging = True
                if self.side == 0:
                    self._blur(False)
            old = self.pos()
            self.move(g - self._offset)
            self.front_pos += self.pos() - old
            if self.shake.feed(g.x(), g.y(), now) and self.settings.get("gesture") in ("shake", "both"):
                self._end_drag()
                self._save_pos()
                if self.side == 0:
                    self.spill()
                else:
                    self.gather_back()  # shake again to put the settings away
            return
        if self._mode == "corner":
            if (g - self._press).manhattanLength() < 5:
                return
            self._mode = "flip"
            self.begin_flip()
        if self._mode == "flip" and self.flipping:
            start = 180 * self.side
            turn = (g.x() - self._press.x()) / (FLIP_PULL * WIDTH) * 180
            self.scene.drag(start + max(-180, min(180, turn)))
            self.stage.ticker.start()
            if self.shake.feed(g.x(), g.y(), now):  # flipping and shaking at once
                self._mode = None
                self.flip_to(1, then=self.scatter)

    def _end_drag(self):
        if self._dragging and self.side == 0:
            self._blur(True)
        self._dragging = False
        self._mode = None

    def mouseReleaseEvent(self, e):
        mode = self._mode
        self._end_drag()
        if mode == "flip" and self.flipping:
            self.scene.release()
            self.stage.ticker.start()
        elif mode == "move":
            self._save_pos()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.side == 1:
            self.flip_to(0)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        m.setAttribute(Qt.WA_TranslucentBackground)
        m.setStyleSheet(MENU_STYLE)
        other = 1 - self.side
        # the flip starts after the menu is gone, so it is not in the snapshot
        m.addAction("Настройки" if self.side == 0 else "К подсказкам",
                    lambda: QTimer.singleShot(150, lambda: self.flip_to(other)))
        m.addAction("Спрятать\t" + self.settings.get("hotkey"), self.toggle_visible)
        m.addSeparator()
        m.addAction("Выключить суфлёра", QApplication.quit)
        m.exec(e.globalPos())

    # ---------- position ----------
    def _save_pos(self):
        try:
            with open(STATE, "w") as f:
                json.dump({"x": self.front_pos.x(), "y": self.front_pos.y()}, f)
        except OSError:
            pass

    def _restore_pos(self) -> QPoint:
        geo = QApplication.primaryScreen().availableGeometry()
        try:
            with open(STATE) as f:
                s = json.load(f)
            pos = QPoint(s["x"], s["y"])
            if any(sc.availableGeometry().contains(pos + QPoint(40, 20)) for sc in QApplication.screens()):
                return pos
        except (OSError, ValueError, KeyError):
            pass
        return QPoint(geo.right() - WIDTH - 24, geo.top() + 24)


DEMO = [
    {"addressee_type": "all", "addressee_name": "", "question": "Какую неопределённость получаем, если подставить бесконечность?",
     "answer": "Бесконечность делить на бесконечность"},
    {"addressee_type": "me", "addressee_name": "Андрей", "question": "Андрей, чему равен предел 5 делить на x при x → ∞?",
     "answer": "Ноль"},
    {"addressee_type": "other", "addressee_name": "Маша", "question": "Маша, как раскрывается неопределённость ∞ − ∞?",
     "answer": "Привести к общему знаменателю"},
]


def demo_settings() -> Settings:
    """A throw-away copy of config.json, so playing with the demo changes nothing."""
    path = os.path.join(tempfile.mkdtemp(prefix="stud-demo-"), "config.json")
    shutil.copy(CONFIG, path)
    return Settings(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="sample cards, fake sound level, config.json untouched")
    args = ap.parse_args()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = HintWindow(demo_settings() if args.demo else Settings())
    win.show()
    if args.demo:
        for i, ev in enumerate(DEMO):
            QTimer.singleShot(900 + i * 3500, lambda ev=ev: win.question.emit(ev))
        win.back.set_devices(["Динамики (пример) [Loopback]"])
        fake = QTimer(win)
        fake.timeout.connect(lambda: setattr(win, "level", abs(math.sin(time.time() * 3)) * random.random() * 0.2))
        fake.start(40)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
