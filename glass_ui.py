"""Qt optics for the workstation monitor and its on-image transport."""
import ctypes
import math
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from PyQt5.QtCore import QEvent, QEasingCurve, QPoint, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QComboBox, QPushButton, QWidget


def _motion_enabled():
    if sys.platform == "win32":
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return bool(enabled.value)
    return QApplication.isEffectEnabled(Qt.UI_General)


class _Motion(QVariantAnimation):
    """Interruptible interaction. An idle control has no running timer."""
    def __init__(self, owner, duration, changed=None, easing=QEasingCurve.OutCubic):
        super().__init__(owner)
        self.owner = owner
        self.amount = 0.
        self.changed = changed or owner.update
        self.setDuration(duration)
        self.setEasingCurve(easing)
        self.valueChanged.connect(self._apply)

    def _apply(self, value):
        self.amount = float(value)
        self.changed()

    def go(self, end):
        self.stop()
        if not self.owner.isVisible() or not _motion_enabled():
            self._apply(end)
            return
        start = self.amount
        if abs(start - end) > .001:
            self.setStartValue(start)
            self.setEndValue(float(end))
            self.start()


def _path(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _stroke(painter, path, color, width):
    painter.setPen(QPen(color, width))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)


@lru_cache(maxsize=32)
def action_icon(name, dark=False):
    glyphs = {
        "swap": ((2, 5, 13, 5, 10, 2), (14, 11, 3, 11, 6, 14)),
        "export": ((8, 10, 8, 2), (4.5, 5.5, 8, 2, 11.5, 5.5), (2, 10, 2, 14, 14, 14, 14, 10)),
        "sound": ((2, 7, 2, 10), (5, 4, 5, 13), (8, 2, 8, 15), (11, 5, 11, 12), (14, 7, 14, 10)),
        "image": ((1, 3, 15, 3, 15, 13, 1, 13, 1, 3), (4, 6, 4, 8), (4, 6, 6, 6), (12, 10, 10, 10, 12, 10, 12, 8)),
        "clock": ((8, 4, 8, 8, 11, 10),),
        "frames": ((1, 11, 1, 3, 11, 3), (5, 6, 15, 6, 15, 13, 5, 13, 5, 6)),
        "scale": ((1, 6, 1, 2, 5, 2), (11, 2, 15, 2, 15, 6), (1, 10, 1, 14, 5, 14), (11, 14, 15, 14, 15, 10)),
        "import": ((8, 2, 8, 10), (5, 7, 8, 10, 11, 7), (2, 11, 2, 14, 14, 14, 14, 11)),
        "play": ((5, 3, 13, 8, 5, 13, 5, 3),),
        "folder": ((2, 12, 2, 4, 6, 4, 8, 6, 14, 6), (2, 13, 4, 8, 15, 8, 13, 13, 2, 13)),
        "mark": ((2, 4, 11, 2, 13, 9, 4, 11, 2, 4), (4, 14, 15, 11), (6, 5, 9, 6, 6.7, 8, 6, 5)),
    }
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(4, 4)
    p.setPen(QPen(QColor("#10212e" if dark else "#f5f8ff"), 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if name == "clock":
        p.drawEllipse(QRectF(1.5, 1.5, 13, 13))
    for points in glyphs[name]:
        line = QPainterPath()
        line.moveTo(*points[:2])
        for i in range(2, len(points), 2):
            line.lineTo(*points[i:i + 2])
        p.drawPath(line)
    p.end()
    pix.setDevicePixelRatio(4)
    return QIcon(pix)


@lru_cache(maxsize=5)
def _lens_map(width, height, radius):
    """Displacement along the rounded surface normal, strongest just inside its rim."""
    y, x = np.indices((height, width), dtype=np.float32)
    cx, cy = x - (width - 1) / 2, y - (height - 1) / 2
    qx = abs(cx) - (width / 2 - radius)
    qy = abs(cy) - (height / 2 - radius)
    outside_x, outside_y = np.maximum(qx, 0), np.maximum(qy, 0)
    corner_len = np.hypot(outside_x, outside_y)
    distance = corner_len + np.minimum(np.maximum(qx, qy), 0) - radius
    nx = np.where(corner_len > 0, outside_x / np.maximum(corner_len, .001), qx >= qy) * np.sign(cx)
    ny = np.where(corner_len > 0, outside_y / np.maximum(corner_len, .001), qy > qx) * np.sign(cy)
    depth = np.clip(-distance / 21, 0, 1)
    bevel = (1 - depth) ** 1.8 * 21
    return x, y, nx * bevel, ny * bevel


def _pixels(image):
    image = image.convertToFormat(QImage.Format_RGB32)
    addr = image.constBits()
    addr.setsize(image.byteCount())
    return np.frombuffer(addr, np.uint8).reshape(image.height(), image.width(), 4).copy()


def use_system_caption(window):
    """Honor Windows dark captions while retaining native snap and window menus."""
    if sys.platform == "win32" and sys.getwindowsversion().build >= 22000:
        flag = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(window.winId())), 20, ctypes.byref(flag), ctypes.sizeof(flag))


class StudioCanvas(QWidget):
    """A low-resolution wash of the source frame, kept behind all text."""
    def __init__(self):
        super().__init__()
        self.wash = self.previous = QImage()
        self.fade = _Motion(self, 320)

    def setSource(self, image):
        self.previous = self.wash
        if image.isNull():
            self.wash = QImage()
        else:
            # Two small passes suppress hard edges without a full-size blur.
            self.wash = image.scaled(24, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.wash = self.wash.scaled(8, 6, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self.fade.stop()
        self.fade.amount = 0.
        self.fade.go(1)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d0e12"))
        if not self.wash.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            if not self.previous.isNull() and self.fade.amount < 1:
                p.setOpacity(.42 * (1. - self.fade.amount))
                p.drawImage(self.rect(), self.previous)
            p.setOpacity(.42 * self.fade.amount)
            p.drawImage(self.rect(), self.wash)
            p.setOpacity(1)
        shade = QLinearGradient(0, 0, self.width() * .45, self.height())
        shade.setColorAt(0, QColor(6, 8, 13, 176))
        shade.setColorAt(.45, QColor(8, 11, 17, 88))
        shade.setColorAt(1, QColor(9, 11, 15, 229))
        p.fillRect(self.rect(), shade)


class GlassPane(QWidget):
    """Tinted surface over the source wash, with a thin directional rim."""
    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.LayoutRequest and self.layout():
            # A wrapping label can make QBoxLayout underestimate a nested grid.
            # Let the outer viewport scroll before Qt starts clipping spin boxes.
            self.setMinimumHeight(self.layout().minimumSize().height())
        return result

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(.8, .8, -.8, -.8)
        shape = _path(bounds, 20)
        fill = QLinearGradient(0, 0, self.width() * .62, self.height())
        fill.setColorAt(0, QColor(255, 255, 255, 23))
        fill.setColorAt(.42, QColor(226, 234, 255, 12))
        fill.setColorAt(1, QColor(181, 193, 215, 18))
        p.fillPath(shape, fill)
        rim = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
        rim.setColorAt(0, QColor(255, 255, 255, 133))
        rim.setColorAt(.28, QColor(246, 249, 255, 28))
        rim.setColorAt(.78, QColor(212, 222, 240, 18))
        rim.setColorAt(1, QColor(255, 255, 255, 53))
        _stroke(p, shape, rim, 1.1)
        _stroke(p, _path(bounds.adjusted(2., 2., -2., -2.), 18), QColor(255, 255, 255, 11), 1.1)


class Filmstrip(QWidget):
    """The handle selects an inspection time only. It never trims the export."""
    seekRequested = pyqtSignal(float)
    hovered = pyqtSignal(object, float, str)
    count = 10

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("原片预览位置")
        self.setToolTip("拖动或点击查看原片，方向键微调。导出始终保留完整时长。")
        self.setFixedHeight(76)
        self.setMouseTracking(True)
        self.meta = ""
        self.hover_x = None
        self.reset(0)

    def reset(self, duration, end=None):
        self._clear_hover()
        self.confirmed = 0.
        self.end = duration if end is None else end
        self.duration = float(duration or 0)
        self.frames = [None] * self.count
        self.position = 0.
        self.setVisible(self.duration > 0)
        self.update()

    def setThumbnail(self, index, image):
        self.frames[index] = image
        self.update()

    def restorePosition(self):
        self._move(self.confirmed)

    def _move(self, pos):
        self.position = min(max(0., pos), self.end)
        self.update()

    def _fraction(self, event):
        return max(0., min(1., (event.x() - 4) / max(1, self.width() - 8)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._move(self.duration * self._fraction(event))
            event.accept()

    def mouseMoveEvent(self, event):
        fraction = self._fraction(event)
        self.hover_x = event.x()
        if event.buttons() & Qt.LeftButton:
            self._move(self.duration * fraction)
        index = min(self.count - 1, round(fraction * self.count))
        self.hovered.emit(self.frames[index], fraction,
                          self.timecode(min(self.end, self.duration * index / self.count)))
        self.update()

    def _clear_hover(self):
        self.hover_x = None
        self.hovered.emit(None, 0., "")
        self.update()

    def leaveEvent(self, event):
        self._clear_hover()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._clear_hover()
            self._move(self.duration * self._fraction(event))
            self.seekRequested.emit(self.position)

    def keyPressEvent(self, event):
        step = min(1., self.duration / 50)
        target = {Qt.Key_Left: self.position - step, Qt.Key_Right: self.position + step,
                  Qt.Key_Home: 0., Qt.Key_End: self.duration}.get(event.key())
        if target is None:
            return super().keyPressEvent(event)
        self._move(target)
        self.seekRequested.emit(self.position)

    @staticmethod
    def timecode(seconds):
        minutes, cs = divmod(int(round(seconds * 100)), 6000)
        return f"{minutes:02d}:{cs // 100:02d}.{cs % 100:02d}"

    def paintEvent(self, event):
        if self.duration <= 0:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        strip = _path(QRectF(2, 6, w - 4, h - 36), 8)
        p.save()
        p.setClipPath(strip)
        p.fillPath(strip, QColor(0, 0, 0, 74))
        for i, image in enumerate(self.frames):
            if image is None or image.isNull():
                continue
            x0 = round(2 + i * (w - 4) / self.count)
            x1 = round(2 + (i + 1) * (w - 4) / self.count)
            box = QRectF(x0, 6, max(1, x1 - x0 - 1), h - 36)
            scale = max(box.width() / image.width(), box.height() / image.height())
            sw, sh = box.width() / scale, box.height() / scale
            p.drawImage(box, image, QRectF((image.width() - sw) / 2, (image.height() - sh) / 2, sw, sh))
        p.fillPath(strip, QColor(4, 8, 13, 48))
        if self.hover_x is not None:
            p.fillRect(self.hover_x, 6, 1, h - 36, QColor(255, 255, 255, 175))
        p.restore()
        _stroke(p, strip, QColor(138, 208, 255, 201) if self.hasFocus() else QColor(255, 255, 255, 60), 1)
        x = 4 + round((w - 8) * self.position / self.duration)
        p.fillPath(_path(QRectF(x - 2.5, 1, 5, h - 26), 2.5), QColor(0, 0, 0, 126))
        p.fillPath(_path(QRectF(x - 1.5, 2, 3, h - 28), 1.5), QColor("#ffffff"))
        p.fillPath(_path(QRectF(x - 4, 1, 8, 6), 2), QColor("#ffffff"))
        font = self.font()
        font.setPixelSize(12)
        p.setFont(font)
        p.setPen(QColor("#c7cbd4"))
        p.drawText(1, h - 20, max(1, w - 165), 20, Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.meta, Qt.ElideRight, max(1, w - 165)))
        font.setFamily("Consolas")
        font.setPixelSize(13)
        p.setFont(font)
        p.setPen(QColor("#e6eaf2"))
        p.drawText(0, h - 20, w - 1, 20, Qt.AlignRight | Qt.AlignVCenter,
                   f"{self.timecode(self.position)}  /  {self.timecode(self.duration)}")


class OpticalDock(QWidget):
    """Light bends at the rounded boundary and magnifies the frame under the controls."""
    def __init__(self, monitor):
        super().__init__(monitor)
        self.monitor = monitor
        self.cache_key = None
        self.refraction = QImage()

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self.monitor.place_dock()
        return result

    def paintEvent(self, event):
        stage = self.monitor
        stage.prepare_frame()
        w, h = self.width(), self.height()
        if w < 4 or h < 4:
            return
        radius = min(24, h // 2)
        strength = round(stage.drag.amount + .6 * stage.press.amount + .28 * stage.mode.amount, 2)
        key = (stage.frame_key, self.geometry().getRect(), strength)
        if key != self.cache_key:
            x, y, dx, dy = _lens_map(w, h, radius)
            # In the core a low-pass image softens the text backing. The steep
            # glass bevel redirects sharp scene detail back into the rim.
            sx = np.rint(self.x() + x + (w * .5 - x) * .045 - dx * (1 + .50 * strength)).astype(np.int32)
            sy = np.rint(self.y() + y + (h * .5 - y) * .09 - dy * (1 + .50 * strength)).astype(np.int32)
            np.clip(sx, 0, stage.width() - 1, out=sx)
            np.clip(sy, 0, stage.height() - 1, out=sy)
            sample = stage.soft[sy, sx]
            bevel = np.abs(dx) + np.abs(dy) > 1.9
            sample[bevel] = stage.sharp[sy[bevel], sx[bevel]]
            self.refraction = QImage(sample.data, w, h, sample.strides[0], QImage.Format_RGB32).copy()
            self.cache_key = key
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(1.2, 1.2, -1.2, -1.2)
        shape = _path(bounds, radius)
        p.save()
        p.setClipPath(shape)
        p.drawImage(0, 0, self.refraction)
        milk = QLinearGradient(0, 0, 0, h)
        milk.setColorAt(0, QColor(12, 17, 25, 120))
        milk.setColorAt(.16, QColor(11, 15, 24, 167))
        milk.setColorAt(.74, QColor(10, 13, 23, 182))
        milk.setColorAt(1, QColor(19, 24, 36, 119))
        p.fillRect(self.rect(), milk)
        p.restore()
        edge = QLinearGradient(0, 0, w * .82, h)
        edge.setColorAt(0, QColor(255, 255, 255, 240))
        edge.setColorAt(.39, QColor(255, 255, 255, 80))
        edge.setColorAt(.74, QColor(250, 254, 247, 190))
        edge.setColorAt(1, QColor(255, 255, 253, 235))
        _stroke(p, shape, edge, 1.4)
        _stroke(p, _path(bounds.adjusted(2, 2, -2, -2), radius - 2), QColor(255, 255, 248, 71), .8)


class GlassStage(QWidget):
    sourceChanged = pyqtSignal(QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sample = QImage(str(Path(__file__).resolve().parent / "assets/studio-frame.jpg"))
        self.source = self.sample
        self.fit_frame = False
        self.frame_key = None
        self.surface = QImage()
        self.sharp = self.soft = None
        self._phase = "idle"
        self.stage_width = 0
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("按住画面并移动，可查看两倍放大的局部")
        self.dock = OpticalDock(self)
        self.entry = _Motion(self, 710, self.place_dock, QEasingCurve.OutBack)
        self.drag = _Motion(self, 340, self.place_dock, QEasingCurve.OutCubic)
        self.press = _Motion(self, 160, self.place_dock)
        self.mode = _Motion(self, 460, self.place_dock, QEasingCurve.InOutCubic)
        self.loupe = _Motion(self, 235, easing=QEasingCurve.OutBack)
        self.pop = _Motion(self, 185, easing=QEasingCurve.OutBack)
        self.hover_sample = None
        self.aim = QPoint()
        self.entered = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self.entered:
            self.entered = True
            self.entry.go(1)

    def setPhase(self, phase):
        if phase != self._phase:
            self._phase = phase
            self.updateGeometry()
            self.place_dock()

    def setMaster(self, value):
        self.mode.go(float(value))

    def setDragActive(self, active):
        self.drag.go(float(active))

    def setFrame(self, image=None):
        self.fit_frame = image is not None and not image.isNull()
        self.source = image if self.fit_frame else self.sample
        self.sourceChanged.emit(self.source)
        self.frame_key = None
        self.update()
        self.dock.update()

    def prepare_frame(self):
        key = (self.width(), self.height(), self.source.cacheKey())
        if key == self.frame_key:
            return
        w, h = max(1, self.width()), max(1, self.height())
        image = QImage(w, h, QImage.Format_RGB32)
        image.fill(QColor("#07090c"))
        self.picture_bounds = QRectF()
        if not self.source.isNull():
            aspect = Qt.KeepAspectRatio if self.fit_frame else Qt.KeepAspectRatioByExpanding
            dims = self.source.size().scaled(w, h, aspect)
            self.picture_bounds = QRectF((w - dims.width()) / 2, (h - dims.height()) / 2,
                                         dims.width(), dims.height())
            draw = QPainter(image)
            draw.setRenderHint(QPainter.SmoothPixmapTransform)
            draw.drawImage(self.picture_bounds, self.source, QRectF(self.source.rect()))
            draw.end()
        self.surface = image
        self.sharp = _pixels(image)
        soft = image.scaled(max(2, w // 7), max(2, h // 7), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self.soft = _pixels(soft.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        self.frame_key = key

    def place_dock(self):
        if self.dock.layout() is None:
            return
        w, h = self.width(), self.height()
        margin = max(10, min(22, w // 30))
        drag, intro, mode = self.drag.amount, self.entry.amount, self.mode.amount
        inset = round(margin * (1 - .48 * drag))
        width = max(100, w - 2 * inset)
        height = max(self.dock.layout().minimumSize().height(), self.dock.layout().heightForWidth(width))
        # During a preset switch the dock lifts, bends and settles at the new stop.
        lift = 13 * math.sin(math.pi * max(0., min(1., mode))) + 15 * drag - 2 * self.press.amount
        y = round(h - height - margin - lift + (1 - intro) * (height + margin + 6))
        self.dock.setGeometry(inset, y, width, height)
        self.dock.update()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_dock()

    def mousePressEvent(self, event):
        self.prepare_frame()
        if event.button() == Qt.LeftButton and self.picture_bounds.contains(event.pos()):
            self.aim = event.pos()
            self.loupe.go(1)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.aim = event.pos()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.loupe.go(0)
        super().mouseReleaseEvent(event)

    def show_sample(self, image, position, stamp):
        if image is None:
            self.pop.go(0)
            return
        self.hover_sample = image, position, stamp
        if not self.pop.state() or self.pop.endValue() != 1.:
            self.pop.go(1)
        self.update()

    def paint_sample(self, p):
        if self.hover_sample is None or self.pop.amount < .01 or self.dock.isVisible():
            return
        image, position, stamp = self.hover_sample
        amount = min(1., self.pop.amount)
        size = image.size().scaled(156, 88, Qt.KeepAspectRatio)
        w, h = max(76, size.width()), size.height()
        center = max(w / 2 + 14, min(self.width() - w / 2 - 14, self.width() * position))
        box = QRectF(center - w / 2, self.height() - h - 19 + 15 * (1. - self.pop.amount), w, h)
        p.save()
        p.setOpacity(amount)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rim = box.adjusted(-4, -4, 4, 4)
        p.fillPath(_path(rim.adjusted(-2, -1, 2, 4), 15), QColor(0, 0, 0, 70))
        p.fillPath(_path(rim, 13), QColor(27, 31, 38, 225))
        _stroke(p, _path(rim, 13), QColor(255, 255, 255, 196), 1.15)
        p.setClipPath(_path(box, 10), Qt.IntersectClip)
        p.drawImage(QRectF(center - size.width() / 2, box.top(), size.width(), h), image)
        shadow = QLinearGradient(0, box.bottom() - 31, 0, box.bottom())
        shadow.setColorAt(0, QColor(0, 0, 0, 0))
        shadow.setColorAt(1, QColor(4, 6, 10, 205))
        p.fillRect(box, shadow)
        font = self.font()
        font.setFamily("Consolas")
        font.setPixelSize(13)
        p.setFont(font)
        p.setPen(Qt.white)
        p.drawText(box.adjusted(0, 0, 0, -3), Qt.AlignBottom | Qt.AlignHCenter, stamp)
        p.restore()

    def paint_loupe(self, p):
        amount = self.loupe.amount
        frame = self.picture_bounds
        if amount < .01 or frame.isEmpty():
            return
        r = min(85, self.width() * .13) * (.48 + .52 * amount)
        cx, cy = self.aim.x(), self.aim.y()
        bounds = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        area = QPainterPath()
        area.addEllipse(bounds)
        p.save()
        p.setOpacity(min(1., amount))
        p.fillPath(area.translated(1.8, 3.5), QColor(10, 16, 15, 84))
        p.setClipPath(area, Qt.IntersectClip)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        # Draw from the preview's original pixels. The outer rim has a wider
        # field of view than the lens centre, as on a thick inspection loupe.
        for rim, zoom in ((0, 1.34), (4.5, 1 + min(1., amount))):
            circle = bounds.adjusted(rim, rim, -rim, -rim)
            if rim:
                interior = QPainterPath()
                interior.addEllipse(circle)
                p.setClipPath(interior, Qt.IntersectClip)
            span = circle.width() / zoom
            sx, sy = self.source.width() / frame.width(), self.source.height() / frame.height()
            src = QRectF((cx - frame.x() - span / 2) * sx, (cy - frame.y() - span / 2) * sy,
                         span * sx, span * sy)
            p.drawImage(circle, self.source, src)
        p.restore()
        glint = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
        glint.setColorAt(0, QColor(255, 255, 255, round(245 * min(1, amount))))
        glint.setColorAt(.48, QColor(248, 251, 246, round(95 * min(1, amount))))
        glint.setColorAt(1, QColor(255, 255, 255, round(230 * min(1, amount))))
        _stroke(p, area, glint, 1.8)

    def paintEvent(self, event):
        self.prepare_frame()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(.7, .7, -.7, -.7)
        face = _path(bounds, 17)
        p.setClipPath(face)
        p.drawImage(0, 0, self.surface)
        self.paint_loupe(p)
        self.paint_sample(p)
        if self.dock.isVisible():
            dock = QRectF(self.dock.geometry())
            for offset, alpha, spread in ((5, 24, 2), (3, 23, 1)):
                p.fillPath(_path(dock.adjusted(-spread, offset, spread, offset + spread), 25), QColor(10, 17, 18, alpha))
        p.setClipping(False)
        _stroke(p, face, QColor(255, 255, 255, 58), 1)
        if self.drag.amount > .01:
            _stroke(p, _path(bounds.adjusted(3, 3, -3, -3), 10), QColor(240, 255, 244, round(240 * self.drag.amount)), 2.2)


class ExportChoice(QComboBox):
    """Keep native popup and keyboard behavior, without changing values on scroll."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.arrow = _Motion(self, 160)

    def wheelEvent(self, event):
        event.ignore()

    def showPopup(self):
        self.arrow.go(1)
        super().showPopup()

    def hidePopup(self):
        self.arrow.go(0)
        super().hidePopup()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() - 16, self.height() / 2)
        painter.rotate(self.arrow.amount * 180)
        ink = QColor("#d2d6de" if self.isEnabled() else "#747a83")
        painter.setPen(QPen(ink, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        path.moveTo(-4, -1.8)
        path.lineTo(0, 2)
        path.lineTo(4, -1.8)
        painter.drawPath(path)


class GlassButton(QPushButton):
    def __init__(self, text, variant="quiet", parent=None):
        super().__init__(text, parent)
        self._primary = variant == "primary"
        self._hover = _Motion(self, 180)
        self._press = _Motion(self, 140)
        self.pressed.connect(lambda: self._press.go(1))
        self.released.connect(lambda: self._press.go(0))
        self.setIconSize(QSize(15, 15))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._hover.go(1)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover.go(0)

    def sizeHint(self):
        metrics = QFontMetrics(self.font())
        icon = self.iconSize().width() + 7 if not self.icon().isNull() else 0
        return QSize(metrics.horizontalAdvance(self.text()) + icon + (32 if self._primary else 20),
                     max(39 if self._primary else 30, metrics.height() + 10))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.font())
        width, height = self.width(), self.height()
        hover, press = self._hover.amount, self._press.amount
        pad = 2 + 1.6 * press - hover * .65
        bounds = QRectF(self.rect()).adjusted(pad, pad, -pad, -pad).translated(0, .8 * press)
        radius = bounds.height() / 2
        shape = _path(bounds, radius)
        if self._primary:
            fill = QLinearGradient(0, 0, 0, height)
            if self.objectName() == "export":
                fill.setColorAt(0, QColor.fromRgbF(.61 + .12 * hover, .85 + .08 * hover, 1.))
                fill.setColorAt(1, QColor.fromRgbF(.42 + .12 * hover, .73 + .08 * hover, 1.))
            else:
                fill.setColorAt(0, QColor("#ffffff"))
                fill.setColorAt(1, QColor("#e2e8ef"))
            if self.isEnabled():
                p.fillPath(shape, fill)
                _stroke(p, shape, QColor(255, 255, 255, 133), .95)
                ink = QColor("#0c1c2c")
            else:
                p.fillPath(shape, QColor(222, 231, 249, 32))
                ink = QColor("#a8afba")
        else:
            p.fillPath(shape, QColor(223, 232, 255, round(16 + 22 * hover + 14 * press)))
            _stroke(p, shape, QColor(224, 236, 255, round(24 + 38 * hover)), .95)
            ink = QColor("#f3f6fa")
        if self.hasFocus():
            _stroke(p, _path(bounds.adjusted(-1.3, -1.3, 1.3, 1.3), radius + 1), QColor("#93ceff"), 1.5)
        if not self.isEnabled() and not self._primary:
            p.setOpacity(.50)
        icon = self.icon()
        metrics = self.fontMetrics()
        text_w = metrics.horizontalAdvance(self.text())
        extent = self.iconSize().width() if not icon.isNull() else 0
        start = round((width - text_w - (extent + 6 if extent else 0)) / 2)
        y = round(press)
        if extent:
            icon.paint(p, start, (height - extent) // 2 + y, extent, extent)
            start += extent + 6
        p.setPen(ink)
        p.drawText(start, y, text_w + 2, height, Qt.AlignLeft | Qt.AlignVCenter, self.text())
