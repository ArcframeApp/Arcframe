"""Qt optics for the workstation monitor and its on-image transport."""
import ctypes
import sys
from functools import lru_cache

import numpy as np
from PyQt5.QtCore import QEvent, QEasingCurve, QPoint, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QApplication, QSlider, QWidget

from studio_controls import action_icon, button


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
    depth = np.clip(-distance / 10, 0, 1)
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


class Transport(QWidget):
    """Sample the actual frame under a reversible, expanding volume control."""
    def __init__(self, stage):
        super().__init__(stage)
        self.stage = stage
        self.expansion = _Motion(self, 330, self.arrange, QEasingCurve.OutBack)
        self.back = button("rewind", "", "上一帧（←）", lambda: stage.step.emit(-1), size=21)
        self.play = button("play", "", "播放或暂停（空格）", stage.toggle.emit, size=24)
        self.forward = button("forward", "", "下一帧（→）", lambda: stage.step.emit(1), size=21)
        self.sound = button("audio", "", "展开或收起预览音量", self.toggle_volume, size=21)
        for control in (self.back, self.play, self.forward, self.sound):
            control.setParent(self)
        self.sound.setCheckable(True)
        self.volume = QSlider(Qt.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setValue(65)
        self.volume.setAccessibleName("预览音量")
        self.volume.setToolTip("仅调整预览音量")
        self.volume.setCursor(Qt.PointingHandCursor)
        self.volume.hide()
        self.hide()

    def set_playing(self, playing):
        self.play.setIcon(action_icon("pause" if playing else "play"))

    def toggle_volume(self, checked):
        self.expansion.go(float(checked))

    def arrange(self):
        room = max(0, self.stage.width() - 16)
        extra = min(122, max(0, room - 234))
        slide = round(extra * self.expansion.amount)
        w = min(room, 234 + slide)
        h = 54
        self.setGeometry((self.stage.width() - w) // 2, max(1, self.stage.height() - h - 25), w, h)
        for control, x in zip((self.back, self.play, self.forward, self.sound), (17, 65, 113, 182)):
            control.move(x, 11)
        self.volume.setGeometry(224, 11, max(1, slide - 11), 32)
        self.volume.setVisible(slide >= 22)
        self.update()

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w < 1 or h < 1 or not self.stage.fit_frame:
            return
        # Only the pixels behind this glass need to be blurred and refracted.
        area = QImage(w, h, QImage.Format_RGB32)
        area.fill(QColor("#101011"))
        sample = QPainter(area)
        sample.setRenderHint(QPainter.SmoothPixmapTransform)
        sample.translate(-self.x(), -self.y())
        self.stage.draw_picture(sample)
        sample.end()
        low = area.scaled(max(1, w // 9), 6, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        soft = _pixels(low.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        sharp = _pixels(area)
        x, y, dx, dy = _lens_map(w, h, h // 2)
        sx = np.clip(np.rint(x + (w * .5 - x) * .028 - dx * .78), 0, w - 1).astype(int)
        sy = np.clip(np.rint(y + (h * .5 - y) * .16 - dy * .78), 0, h - 1).astype(int)
        mix = np.minimum(1., (np.abs(dx) + np.abs(dy)) * .13)[..., None]
        data = (sharp[sy, sx] * mix + soft[sy, sx] * (1. - mix)).astype(np.uint8)
        lens = QImage(data.data, w, h, data.strides[0], QImage.Format_RGB32)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = _path(bounds, h / 2 - 1)
        p.save()
        p.setClipPath(shape)
        p.drawImage(0, 0, lens)
        p.fillPath(shape, QColor(6, 7, 10, 72))
        sheen = QLinearGradient(0, 0, 0, h)
        for stop, alpha in ((0, 95), (.09, 33), (.28, 11), (.78, 5), (.95, 32), (1, 86)):
            sheen.setColorAt(stop, QColor(250, 253, 255, alpha))
        p.fillPath(shape, sheen)
        _stroke(p, shape, QColor(255, 255, 255, 19), 6)
        p.restore()
        edge = QLinearGradient(w * self.expansion.amount * .39, 0, w, h)
        for at, alpha in ((0, 195), (.37, 82), (.67, 176), (.9, 59), (1, 184)):
            edge.setColorAt(at, QColor(255, 255, 255, alpha))
        _stroke(p, shape, edge, 1.3)
        p.fillRect(161, 17, 1, 20, QColor(255, 255, 255, 83))


class GlassStage(QWidget):
    step = pyqtSignal(int)
    toggle = pyqtSignal()
    importRequested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.source = QImage()
        self.fit_frame = False
        self.zoom = 1.
        self.split_labels = ()
        self.dock = QWidget(self)
        self.dock.setObjectName("statusDock")
        self.transport = Transport(self)
        self.drag = _Motion(self, 250)
        self.loupe = _Motion(self, 220, easing=QEasingCurve.OutBack)
        self.pop = _Motion(self, 170, easing=QEasingCurve.OutBack)
        self.hover_sample = None
        self.aim = QPoint()

    def eventFilter(self, obj, event):
        if obj is self.dock and event.type() == QEvent.LayoutRequest:
            self.place_dock()
        return False

    def setDragActive(self, active):
        self.drag.go(float(active))

    def setFrame(self, image=None):
        old = self.fit_frame
        self.fit_frame = image is not None and not image.isNull()
        self.source = image if self.fit_frame else QImage()
        if self.fit_frame != old:
            self.setCursor(Qt.CrossCursor if self.fit_frame else Qt.ArrowCursor)
            self.setToolTip("按住画面查看两倍放大细节" if self.fit_frame else "")
            self.place_dock()
        self.transport.update()
        self.update()

    def frame_rect(self):
        if not self.fit_frame:
            return QRectF()
        size = self.source.size().scaled(self.size(), Qt.KeepAspectRatio)
        w, h = size.width() * self.zoom, size.height() * self.zoom
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def place_dock(self):
        self.transport.arrange()
        self.transport.setVisible(self.fit_frame and self.dock.isHidden())
        layout = self.dock.layout()
        if layout:
            w = max(120, min(self.width() - 16, 580))
            h = max(layout.minimumSize().height(), layout.heightForWidth(w))
            y = max(0, self.height() - h - 15) if self.fit_frame else (self.height() - h) // 2
            self.dock.setGeometry((self.width() - w) // 2, max(0, y), w, h)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_dock()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.fit_frame:
            self.importRequested.emit()
            return
        if event.button() == Qt.LeftButton and self.frame_rect().contains(event.pos()):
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
        box = QRectF(center - w / 2, self.height() - h - 94 + 15 * (1. - self.pop.amount), w, h)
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

    def draw_picture(self, p):
        frame = self.frame_rect()
        if not self.split_labels or self.zoom == 1.:
            p.drawImage(frame, self.source)
            return
        # A zoom should enlarge the same detail in both panes, not the seam.
        half = self.width() / 2
        for side in (0, 1):
            p.save()
            p.setClipRect(QRectF(side * half, 0, half, self.height()), Qt.IntersectClip)
            p.drawImage(self.pane_rect(frame, side), self.source)
            p.restore()

    def pane_rect(self, frame, side):
        shift = (frame.width() - self.width()) / 4
        return frame.translated(shift if side == 0 else -shift, 0)

    def paint_comparison(self, p):
        half = self.width() // 2
        p.fillRect(half - 1, 0, 2, self.height(), QColor(13, 13, 14))
        font = self.font()
        font.setPixelSize(12)
        p.setFont(font)
        for side, title in enumerate(self.split_labels):
            caption = p.fontMetrics().elidedText(title, Qt.ElideRight, max(40, half - 44))
            rect = QRectF(side * half + 12, 12, p.fontMetrics().horizontalAdvance(caption) + 18, 23)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(31, 31, 34, 208))
            p.drawRoundedRect(rect, 6, 6)
            p.setPen(QColor("#e7e7eb"))
            p.drawText(rect, Qt.AlignCenter, caption)

    def paint_loupe(self, p):
        amount = self.loupe.amount
        frame = self.frame_rect()
        if amount < .01 or frame.isEmpty():
            return
        r = min(85, self.width() * .13) * (.48 + .52 * amount)
        cx, cy = self.aim.x(), self.aim.y()
        if self.split_labels and self.zoom != 1.:
            frame = self.pane_rect(frame, int(cx >= self.width() / 2))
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
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#101011"))
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if self.fit_frame:
            self.draw_picture(p)
            if self.split_labels:
                self.paint_comparison(p)
            self.paint_loupe(p)
            self.paint_sample(p)
        if self.drag.amount > .01:
            _stroke(p, _path(QRectF(self.rect()).adjusted(5, 5, -5, -5), 12),
                    QColor(255, 255, 255, round(220 * self.drag.amount)), 2)
