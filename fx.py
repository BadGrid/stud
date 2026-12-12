"""Animations with physics, drawn on a transparent click-through overlay.

The real window is never resized while animating (acrylic cannot keep up with that): it steps aside,
the overlay plays snapshots of it in true perspective, then the window returns in its final state.
"""
import math
import random
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

MARGIN = 240  # room around the card for perspective, shadows and flying parts


def clamp(v, a=0.0, b=1.0):
    return max(a, min(b, v))


def smooth(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


class Spring:
    """Damped spring, integrated in small fixed steps so frame hiccups cannot blow it up."""

    def __init__(self, x, k=140.0, c=14.0):
        self.x, self.v, self.target, self.k, self.c = float(x), 0.0, float(x), k, c

    def step(self, dt):
        n = max(1, int(dt * 240) + 1)
        h = dt / n
        for _ in range(n):
            self.v += (self.k * (self.target - self.x) - self.c * self.v) * h
            self.x += self.v * h

    def resting(self, eps=0.4, v=6.0):
        return abs(self.target - self.x) < eps and abs(self.v) < v


class Ticker(QObject):
    """~60 fps callbacks with real elapsed time; stops when the callback returns False."""

    def __init__(self, parent, fn):
        super().__init__(parent)
        self.fn, self.last = fn, 0.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)

    def start(self):
        if not self.timer.isActive():
            self.last = time.perf_counter()
            self.timer.start(15)

    def stop(self):
        self.timer.stop()

    def _tick(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, 1 / 30), now
        if not self.fn(dt):
            self.stop()


class Stage(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
                         | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.scene = None
        self.done = None
        self.frames = 0
        self.ticker = Ticker(self, self._step)

    def play(self, scene, area: QRect, done):
        area = area.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)
        self.scene, self.done, self.frames = scene, done, 0
        self.setGeometry(area)
        scene.origin = QPointF(area.topLeft())
        self.show()
        self.raise_()
        self.repaint()
        self.ticker.start()

    def stop(self):
        self.ticker.stop()
        self.scene = None
        self.hide()

    def _step(self, dt):
        if self.scene is None:
            return False
        alive = self.scene.step(dt)
        self.frames += 1
        self.update()
        if not alive and self.done:
            done, self.done = self.done, None
            done()  # the caller shows the real window, then calls stop()
        return alive

    def paintEvent(self, _):
        if self.scene is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        self.scene.paint(p)


def rounded(rect: QRectF, r=9) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


class FlipScene:
    """A card with two faces turning around its vertical axis. angle: 0 = front, 180 = back (any multiple)."""

    def __init__(self, front_pm, back_pm, front: QRect, back: QRect, side: int):
        self.pm = (front_pm, back_pm)
        self.rect = (QRectF(front), QRectF(back))
        self.spring = Spring(180 * side)
        self.held = False
        self.origin = QPointF()

    # ----- input
    def drag(self, degrees):
        """Card follows the finger on a stiff spring (so it has weight and keeps its speed when let go)."""
        self.held = True
        self.spring.k, self.spring.c = 520.0, 34.0
        self.spring.target = degrees

    def release(self) -> int:
        """Throwing: the current speed counts. Returns the side the card will land on."""
        s = self.spring
        s.target = 180 * round((s.x + 0.14 * s.v) / 180)
        s.k, s.c = 130.0, 13.0
        self.held = False
        return int(round(s.target / 180)) % 2

    def flip_to(self, side: int):
        s = self.spring
        here = int(round(s.x / 180))
        s.target = 180 * (here if here % 2 == side else here + 1)
        s.k, s.c = 105.0, 12.5
        s.v += 140 if s.target > s.x else -140
        self.held = False

    @property
    def side(self):
        return 1 if math.cos(math.radians(self.spring.x)) < 0 else 0

    def step(self, dt):
        self.spring.step(dt)
        return self.held or not self.spring.resting()

    def paint(self, p: QPainter):
        a = self.spring.x
        away = math.degrees(math.acos(clamp(math.cos(math.radians(a)), -1, 1)))  # 0..180 from the front
        face_angle = (a + 90) % 180 - 90  # the visible face is never mirrored
        m = smooth((away - 45) / 90)
        f, b = self.rect
        w = f.width()
        h = f.height() + (b.height() - f.height()) * m
        c = f.center() + (b.center() - f.center()) * m - self.origin
        edge_on = abs(math.sin(math.radians(a)))
        lift = 1 + 0.07 * edge_on
        roll = clamp(self.spring.v * 0.004, -4, 4) * edge_on  # leans into the motion

        t = QTransform()
        t.translate(c.x(), c.y() - 16 * edge_on)
        t.rotate(roll)
        t.rotate(face_angle, Qt.YAxis, 1300)
        t.scale(lift, lift)
        card = QRectF(-w / 2, -h / 2, w, h)
        outline = t.map(rounded(card))

        p.setPen(Qt.NoPen)
        for grow, alpha in ((0, 46), (5, 26), (11, 14), (19, 7)):  # soft shadow, further away when lifted
            st = QTransform(t)
            st.scale(1 + grow * 2 / w, 1 + grow * 2 / h)
            p.setBrush(QColor(0, 0, 0, alpha))
            p.drawPath(st.map(rounded(card)).translated(0, 8 + 30 * edge_on))
        side_dir = 1 if face_angle > 0 else -1
        for i in range(int(9 * edge_on), 0, -1):  # thickness of the card
            p.setBrush(QColor(70, 74, 84) if i % 2 else QColor(52, 56, 64))
            p.drawPath(outline.translated(side_dir * i, 0))

        pm = self.pm[self.side]
        p.save()
        p.setTransform(t, True)
        p.setClipPath(rounded(card))
        p.drawPixmap(card, pm, QRectF(pm.rect()))
        p.restore()

        p.setBrush(QColor(0, 0, 0, int(150 * edge_on ** 2)))  # turning away from the light
        p.drawPath(outline)
        if edge_on > 0.02:  # glint sweeping across the surface
            box = outline.boundingRect()
            x = box.left() + box.width() * ((face_angle + 90) / 180 * 1.6 - 0.3)
            g = QLinearGradient(x - 90, box.top(), x + 90, box.top() + 50)
            g.setColorAt(0, QColor(255, 255, 255, 0))
            g.setColorAt(0.5, QColor(255, 255, 255, int(75 * edge_on)))
            g.setColorAt(1, QColor(255, 255, 255, 0))
            p.setBrush(g)
            p.drawPath(outline)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 60), 1))
        p.drawPath(outline)


class _Part:
    """One thing lying on the panel. Coordinates are relative to the panel's top left corner."""

    def __init__(self, pm, rect: QRect, delay, leaving):
        self.pm, self.w_px, self.h_px = pm, rect.width(), rect.height()
        self.tx, self.ty = rect.x() + rect.width() / 2, rect.y() + rect.height() / 2
        self.delay, self.leaving = delay, leaving
        self.hits, self.gone = 0, False
        if leaving:  # a small dip first, then it is pulled up and away
            self.x, self.y, self.a = self.tx, self.ty, 0.0
            self.vy, self.w = 170.0, random.uniform(-14, 14)
        else:  # waits just above the panel and drops out from under its top edge
            self.x = self.tx + random.uniform(-9, 9)
            self.y = -self.h_px / 2 - 4
            self.a = random.uniform(-3.5, 3.5)
            self.vy, self.w = 90.0, random.uniform(-16, 16)

    @property
    def bottom(self):
        return self.y + self.h_px / 2

    def step(self, dt):
        """True while it still moves."""
        if self.gone:
            return False
        if self.delay > 0:
            self.delay -= dt
            return True
        if self.leaving:
            self.vy -= 5200 * dt
            self.y += self.vy * dt
            self.a += self.w * dt
            self.gone = self.bottom < -6
            return not self.gone
        self.vy += 2700 * dt  # gravity
        self.y += self.vy * dt
        if self.y >= self.ty and self.vy > 0:  # lands on its own slot, one or two short bounces
            self.y = self.ty
            if not self.hits:
                self.w = random.uniform(-22, 22)
            self.hits += 1
            self.vy = -self.vy * 0.24 if self.vy > 170 else 0.0
        if self.hits:
            self.x += (self.tx - self.x) * min(1.0, 14 * dt)
            self.w += (260 * -self.a - 17 * self.w) * dt
        self.a += self.w * dt
        done = self.hits and self.vy == 0 and abs(self.x - self.tx) < 0.6 and abs(self.a) < 0.2 and abs(self.w) < 4
        if done:
            self.x, self.y, self.a, self.gone = self.tx, self.ty, 0.0, False
        return not done

    def paint(self, p):
        if self.gone or (self.delay > 0 and not self.leaving):
            return
        p.save()
        p.translate(self.x, self.y)
        p.rotate(self.a)
        p.drawPixmap(QRectF(-self.w_px / 2, -self.h_px / 2, self.w_px, self.h_px), self.pm, QRectF(self.pm.rect()))
        p.restore()


class SpillScene:
    """Shake: the settings pour down out of the card and the panel stretches after them.
    reverse=True is the way back: they are sucked up into the card and the panel rolls up."""

    def __init__(self, front_pm, front: QRect, back: QRect, parts, paint_panel, reverse=False):
        """parts: [(pixmap, QRect relative to the page)], top to bottom."""
        self.front_pm, self.front, self.back = front_pm, QRectF(front), QRectF(back)
        self.paint_panel, self.reverse = paint_panel, reverse
        n = len(parts)
        # pouring: the bottom one leaves first (no one passes through another); going back: the top one first
        self.parts = [_Part(pm, r, 0.03 * i if reverse else 0.1 + 0.052 * (n - 1 - i), reverse)
                      for i, (pm, r) in enumerate(parts)]
        start, end = (back, front) if reverse else (front, back)
        self.height = Spring(start.height(), k=300, c=27)
        self.top = Spring(start.y(), k=170, c=24)
        self.top.target = end.y()
        self.card = 0.0 if reverse else 1.0  # opacity of the hint card
        self.t = 0.0
        self.origin = QPointF()

    def step(self, dt):
        self.t += dt
        hits = sum(part.hits for part in self.parts)
        moving = [part.step(dt) for part in self.parts]
        out = [part.bottom for part in self.parts if not part.gone and (self.reverse or part.delay <= 0)]
        full = self.back.height()
        if any(moving):
            self.height.target = min(full, max([self.front.height()] + [b + 20 for b in out]))
        else:
            self.height.target = self.front.height() if self.reverse else full
        if sum(part.hits for part in self.parts) > hits and not self.reverse:
            self.height.v += 26  # the floor gives a little under each landing
        self.height.step(dt)
        self.top.step(dt)
        if self.reverse:
            if not any(moving):
                self.card = clamp(self.card + dt / 0.16)
        else:
            self.card = 1 - clamp((self.t - 0.06) / 0.14)
        finished = not any(moving) and self.height.resting() and (not self.reverse or self.card >= 1)
        return not finished and self.t < 3.5

    def paint(self, p):
        wobble = 0.0 if self.reverse else 13 * math.sin(self.t * 46) * math.exp(-self.t * 8)  # the shake dies out
        x = self.back.x() - self.origin.x() + wobble
        y = self.top.x - self.origin.y()
        w, h = int(self.back.width()), max(40, int(self.height.x))
        p.save()
        p.translate(x, y)
        if self.card < 1:
            self.paint_panel(p, w, h)
            p.save()
            p.setClipRect(QRectF(0, 3, w, h))  # things come out of the panel, not out of thin air
            for part in self.parts:
                part.paint(p)
            p.restore()
        p.restore()
        if self.card > 0:
            p.setOpacity(self.card)
            p.drawPixmap(self.front.translated(-self.origin + QPointF(wobble, 0)), self.front_pm,
                         QRectF(self.front_pm.rect()))
            p.setOpacity(1)


# ---------------------------------------------------------------- easter egg: loose parts over the whole screen
class Piece(QWidget):
    """One setting that flew off. It drifts, bounces off the screen edges, can be grabbed and thrown,
    and its slot pulls it in when it gets close."""

    def __init__(self, pm, size, start: QPoint, target, on_home, area: QRect, accent: QColor):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.OpenHandCursor)
        self.pm, self.card, self.target, self.on_home, self.area = pm, size, target, on_home, area
        self.accent = accent
        self.side_px = int(math.hypot(size.width(), size.height())) + 4
        self.setFixedSize(self.side_px, self.side_px)
        self.x, self.y = start.x() + size.width() / 2, start.y() + size.height() / 2
        angle, speed = random.uniform(0, math.tau), random.uniform(900, 2100)
        self.vx, self.vy = math.cos(angle) * speed, math.sin(angle) * speed
        self.a, self.w = 0.0, random.uniform(-420, 420)
        self.grabbed = None
        self.magnet = False
        self.trail = []
        self.ticker = Ticker(self, self.step)
        self._place()

    def _place(self):
        self.move(round(self.x - self.side_px / 2), round(self.y - self.side_px / 2))

    def home_center(self):
        t = self.target()
        return t.x() + self.card.width() / 2, t.y() + self.card.height() / 2

    def drop(self, x, y, vx=0.0, vy=0.0):
        """Let go at (x, y) with a velocity; close and slow enough means the slot catches it."""
        self.grabbed = None
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        hx, hy = self.home_center()
        self.magnet = math.hypot(x - hx, y - hy) <= 90 and math.hypot(vx, vy) < 1400
        self._place()
        self.ticker.start()

    def step(self, dt):
        if self.grabbed is not None:
            return False
        before = self.a
        if self.magnet:
            hx, hy = self.home_center()
            self.vx += (260 * (hx - self.x) - 24 * self.vx) * dt
            self.vy += (260 * (hy - self.y) - 24 * self.vy) * dt
            self.w += (200 * -self.a - 20 * self.w) * dt
        else:
            drag = math.exp(-1.5 * dt)
            self.vx, self.vy, self.w = self.vx * drag, self.vy * drag, self.w * drag
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.a += self.w * dt
        if not self.magnet:  # walls
            c, s = abs(math.cos(math.radians(self.a))), abs(math.sin(math.radians(self.a)))
            hw = (self.card.width() * c + self.card.height() * s) / 2
            hh = (self.card.width() * s + self.card.height() * c) / 2
            for axis, half, lo, hi in (("x", hw, self.area.left(), self.area.right()),
                                       ("y", hh, self.area.top(), self.area.bottom())):
                pos, v = getattr(self, axis), getattr(self, "v" + axis)
                if pos - half < lo or pos + half > hi:
                    setattr(self, axis, clamp(pos, lo + half, max(lo + half, hi - half)))
                    setattr(self, "v" + axis, -v * 0.72)
                    self.w += random.uniform(-90, 90) * min(1, abs(v) / 600)
        self._place()
        if abs(self.a - before) > 0.02:
            self.update()
        if self.magnet:
            hx, hy = self.home_center()
            if math.hypot(self.x - hx, self.y - hy) < 1 and math.hypot(self.vx, self.vy) < 14 and abs(self.a) < 0.6:
                self.on_home(self)
                return False
            return True
        return math.hypot(self.vx, self.vy) > 6 or abs(self.w) > 2

    def showEvent(self, e):
        super().showEvent(e)
        self.ticker.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.translate(self.side_px / 2, self.side_px / 2)
        p.rotate(self.a)
        r = QRectF(-self.card.width() / 2, -self.card.height() / 2, self.card.width(), self.card.height())
        p.setPen(QPen(self.accent, 1.2))
        p.setBrush(QColor(32, 35, 43, 248))
        p.drawRoundedRect(r, 9, 9)
        p.drawPixmap(r, self.pm, QRectF(self.pm.rect()))

    def mousePressEvent(self, e):
        g = e.globalPosition()
        self.ticker.stop()
        self.raise_()
        self.setCursor(Qt.ClosedHandCursor)
        self.magnet = False
        self.grabbed = (self.x - g.x(), self.y - g.y())
        self.trail = [(time.perf_counter(), g.x(), g.y())]

    def mouseMoveEvent(self, e):
        if self.grabbed is None:
            return
        g = e.globalPosition()
        self.x, self.y = g.x() + self.grabbed[0], g.y() + self.grabbed[1]
        self.a *= 0.85  # straightens out in the hand
        self.trail = self.trail[-5:] + [(time.perf_counter(), g.x(), g.y())]
        self._place()
        self.update()

    def mouseReleaseEvent(self, e):
        if self.grabbed is None:
            return
        self.setCursor(Qt.OpenHandCursor)
        vx = vy = 0.0
        now = time.perf_counter()
        recent = [s for s in self.trail if now - s[0] < 0.12]
        if len(recent) > 1:
            dt = max(1e-3, recent[-1][0] - recent[0][0])
            vx, vy = (recent[-1][1] - recent[0][1]) / dt, (recent[-1][2] - recent[0][2]) / dt
        self.drop(self.x, self.y, clamp(vx, -3000, 3000), clamp(vy, -3000, 3000))
