"""Window gestures: drives the real window with synthetic drags and saves screenshots to tests/out/shots/.

python tests/test_window.py        (the window appears on screen for a few seconds; config.json is not touched)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import window

SHOTS = os.path.join(HERE, "out", "shots")
app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
window.STATE = os.path.join(os.path.dirname(HERE), "tests", "out", "shots", "state_test.json")
os.makedirs(SHOTS, exist_ok=True)
win = window.HintWindow(window.demo_settings())
win.front_pos = QPoint(900, 220)
win.back.set_devices(["Динамики (пример) [Loopback]"])
win.level = 0.08
win.show()
results = []


def check(name, ok):
    results.append(ok)
    print(("ok    " if ok else "FAIL  ") + name)


def shot(name, full=False):
    scr = app.primaryScreen()
    if full:
        pm = scr.grabWindow(0)
        pm = pm.scaledToWidth(1280, Qt.SmoothTransformation)
    else:
        g = win.geometry().adjusted(-30, -30, 30, 30)
        pm = scr.grabWindow(0, g.x(), g.y(), g.width(), g.height())
    pm.save(os.path.join(SHOTS, name + ".png"))


def mouse(kind, local: QPoint, glob: QPoint):
    buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    ev = QMouseEvent(kind, QPointF(local), QPointF(glob), Qt.LeftButton, buttons, Qt.NoModifier)
    QApplication.sendEvent(win, ev)


def press(local: QPoint):
    g = win.mapToGlobal(local)
    mouse(QEvent.MouseButtonPress, local, g)
    return g


def release(glob: QPoint):
    mouse(QEvent.MouseButtonRelease, win.mapFromGlobal(glob), glob)


def corner():
    return QPoint(win.width() - 8, win.height() - 8)


steps = []


def step(delay):
    def reg(fn):
        steps.append((delay, fn))
        return fn
    return reg


@step(300)
def hint():
    win.question.emit(window.DEMO[1])


@step(900)
def front():
    shot("1_front")
    check("starts on the hint side", win.side == 0)


@step(100)
def small_drag_does_not_flip():
    start = win.front_pos.x()
    g = press(QPoint(200, 30))
    for dx in range(0, 200, 20):
        win.drag_to(g + QPoint(dx, 0), now=dx / 200)
    release(g + QPoint(180, 0))
    check("ordinary drag moves the window", win.front_pos.x() == start + 180)
    check("ordinary drag does not open settings", win.side == 0 and not win.flipping)
    win.front_pos = QPoint(900, 220)
    win._place()


@step(200)
def half_flip():
    global held
    held = press(corner())
    win.drag_to(held + QPoint(-150, 0))


@step(250)
def mid_shot():
    check("corner drag turns the card", win.flipping and 40 < win.angle < 80)
    shot("2_flip_mid")
    release(held + QPoint(-150, 0))


@step(600)
def snapped_back():
    check("a short pull snaps back", win.side == 0 and not win.flipping and win.width() == window.WIDTH)
    g = press(corner())
    win.drag_to(g + QPoint(-120, 0))
    win.drag_to(g + QPoint(-330, 0))
    release(g + QPoint(-330, 0))


@step(800)
def back():
    check("a long pull opens the settings", win.side == 1 and win.back.isVisible())
    shot("3_back")


@step(100)
def flip_home():
    g = press(corner())
    win.drag_to(g + QPoint(-360, 0))
    release(g + QPoint(-360, 0))


@step(800)
def shake_not_in_flip_mode():
    check("same gesture flips back", win.side == 0 and win.front.isVisible())
    g = press(QPoint(200, 30))
    for i in range(8):
        win.drag_to(g + QPoint(80 if i % 2 else -80, 0), now=i * 0.08)
    release(g)
    check("shaking does nothing while the gesture is 'flip'", win.side == 0)
    win.settings.set("gesture", "both")
    win.front_pos = QPoint(900, 220)
    win._place()


@step(200)
def shake():
    g = press(QPoint(200, 30))
    for i in range(8):
        win.drag_to(g + QPoint(80 if i % 2 else -80, 0), now=i * 0.08)
    release(g)


@step(230)
def spilling():
    shot("4_spill")
    check("shaking spills the settings", win.side == 1)


@step(1200)
def close_again():
    win.flip_to(0)


@step(900)
def egg():
    win.front_pos = QPoint(900, 220)
    win._place()
    g = press(corner())
    for i, dx in enumerate((-60, -220, -80, -260, -90, -270, -80, -260, -90)):
        if win._mode:
            win.drag_to(g + QPoint(dx, 0), now=i * 0.08)
    release(g)


@step(1900)
def scattered():
    check("shake + flip scatters the settings", len(win.pieces) == len(win.back.rows))
    shot("5_scattered", full=True)


@step(100)
def collect():
    for n, piece in enumerate(list(win.pieces)[:-1]):
        piece.move(piece.target() + QPoint(12, -9))  # dropped close enough
        piece.mouseReleaseEvent(None)
    far = win.pieces[-1]
    far.move(far.target() + QPoint(300, 200))
    far.mouseReleaseEvent(None)


@step(600)
def one_left():
    check("pieces dropped near their slot snap home; a far one stays", len(win.pieces) == 1)
    shot("6_one_left")
    last = win.pieces[0]
    last.move(last.target())
    last.mouseReleaseEvent(None)


@step(600)
def all_home():
    check("all collected", not win.pieces and not win.back.ghosts)
    shot("7_collected")


@step(100)
def done():
    print(f"{sum(results)}/{len(results)} passed")
    app.exit(0 if all(results) else 1)


def run(i=0):
    if i >= len(steps):
        return
    delay, fn = steps[i]

    def go():
        try:
            fn()
        except Exception:
            import traceback
            traceback.print_exc()
            app.exit(2)
            return
        run(i + 1)

    QTimer.singleShot(delay, go)


run()
sys.exit(app.exec())
