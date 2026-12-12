"""Window gestures: drives the real window with synthetic drags and saves screenshots to tests/out/shots/.

python tests/test_window.py        (the window appears on screen for a few seconds; config.json is not touched)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

import window

SHOTS = os.path.join(HERE, "out", "shots")
app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
window.STATE = os.path.join(os.path.dirname(HERE), "tests", "out", "shots", "state_test.json")
os.makedirs(SHOTS, exist_ok=True)
settings = window.demo_settings()
settings.set("gesture", "flip")  # do not depend on what is chosen in config.json
settings.set("opacity", 150)
win = window.HintWindow(settings)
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


def film(name, times):
    """Contact sheet of the screen around the card at the given ms after now."""
    g = win._rest(0).united(win._rest(1)).adjusted(-90, -70, 90, 70)
    frames = []
    for ms in times:
        QTimer.singleShot(ms, lambda ms=ms: frames.append((ms, app.primaryScreen().grabWindow(
            0, g.x(), g.y(), g.width(), g.height()))))

    def sheet():
        cw, ch = g.width() // 2, g.height() // 2
        out = QPixmap(cw * 4, ch * ((len(frames) + 3) // 4))
        out.fill(QColor("black"))
        p = QPainter(out)
        for i, (ms, f) in enumerate(frames):
            p.drawPixmap(i % 4 * cw, i // 4 * ch, f.scaled(cw, ch, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            p.setPen(QColor("#0f0"))
            p.drawText(i % 4 * cw + 6, i // 4 * ch + ch - 6, f"{ms} ms")
        p.end()
        out.save(os.path.join(SHOTS, name + ".png"))

    QTimer.singleShot(times[-1] + 200, sheet)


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
    win.drag_to(held + QPoint(-120, 0))


@step(450)
def mid_shot():
    check("corner drag turns the card", win.flipping and -75 < win.scene.spring.x < -50)
    shot("2_flip_mid")
    release(held + QPoint(-120, 0))


@step(1500)
def snapped_back():
    check("a short pull snaps back", win.side == 0 and not win.flipping and win.width() == window.WIDTH)
    film("film_flip", [30, 90, 150, 210, 280, 360, 480, 700, 900, 1100, 1300, 1600])
    win.flip_to(1)


@step(2100)
def back():
    check("flip opens the settings", win.side == 1 and win.back.isVisible())
    shot("3_back")


@step(100)
def flip_home():
    g = press(corner())
    win.drag_to(g + QPoint(-360, 0))
    QTimer.singleShot(300, lambda: release(g + QPoint(-360, 0)))


@step(2000)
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
    film("film_spill", [40, 150, 260, 370, 480, 600, 750, 900, 1100, 1400, 1800, 2400])
    g = press(QPoint(200, 30))
    for i in range(8):
        win.drag_to(g + QPoint(80 if i % 2 else -80, 0), now=i * 0.08)
    release(g)


@step(200)
def spilling():
    check("shaking starts the spill animation", win.flipping)


@step(3800)
def spilled():
    check("the spill ends on the settings side", win.side == 1 and not win.flipping)
    shot("4_spilled")


@step(100)
def shake_back():
    film("film_back", [40, 110, 180, 250, 320, 400, 520, 750])
    g = press(QPoint(200, 14))
    for i in range(8):
        win.drag_to(g + QPoint(80 if i % 2 else -80, 0), now=i * 0.08)
    release(g)


@step(1600)
def shaken_back():
    check("shaking again puts the settings away", win.side == 0 and not win.flipping)


@step(500)
def egg():
    win.front_pos = QPoint(900, 220)
    win._place()
    g = press(corner())
    for i, dx in enumerate((-60, -220, -80, -260, -90, -270, -80, -260, -90)):
        if win._mode:
            win.drag_to(g + QPoint(dx, 0), now=i * 0.08)
    release(g)


@step(4500)
def scattered():
    check("shake + flip scatters the settings", len(win.pieces) == len(win.back.rows))
    shot("5_scattered", full=True)


@step(100)
def collect():
    for piece in list(win.pieces)[:-1]:
        x, y = piece.home_center()
        piece.drop(x + 30, y - 24)  # dropped close enough
    far = win.pieces[-1]
    x, y = far.home_center()
    far.drop(x + 320, y + 120)


@step(1500)
def one_left():
    check("pieces dropped near their slot snap home; a far one stays", len(win.pieces) == 1)
    shot("6_one_left")
    last = win.pieces[0]
    last.drop(*last.home_center())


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
