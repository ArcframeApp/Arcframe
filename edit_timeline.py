"""Read-only media previews. Timeline positions never define export ranges or cut guards."""
import math
import subprocess
import threading
import time

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPolygonF
from PyQt5.QtWidgets import QWidget

from pipeline import find_tool


class MediaOverview(QThread):
    """Decode a small bounded audio envelope and optional scene markers off the UI thread."""
    shotsReady = pyqtSignal(list)
    waveReady = pyqtSignal(list)

    def __init__(self, path: str, info: dict, audio_path: str = "", parent=None):
        super().__init__(parent)
        self.path, self.info, self.audio_path = str(path), info or {}, audio_path
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _decode(self, args, timeout, limit):
        if self._cancel.is_set():
            return b""
        # QProcess.start holds the GIL and can stall both Qt threads when a
        # replacement clip starts decoding at the same time as its thumbnails.
        command = [str(find_tool("ffmpeg")), "-nostdin", "-v", "error",
                   "-threads", "2", "-filter_threads", "1", *args]
        deadline = time.monotonic() + timeout
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            while not self._cancel.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    data, _ = proc.communicate(timeout=min(.06, remaining))
                except subprocess.TimeoutExpired as exc:
                    if exc.output and len(exc.output) > limit:
                        break
                    continue
                if self._cancel.is_set() or proc.returncode or len(data) > limit:
                    return b""
                return data
            proc.kill()
            proc.communicate()
            return b""

    def _wave(self, duration):
        if duration > 1800 or (not self.audio_path and not self.info.get("audio_streams", True)):
            return []
        # Keep leading silence and do not stretch shorter external tracks across the clip.
        rate = 8000 if duration <= 300 else 4000 if duration <= 900 else 2000
        pcm = self._decode([
            "-i", str(self.audio_path or self.path), "-map", "0:a:0", "-t", str(duration),
            "-af", f"aresample={rate}:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "-"],
            timeout=9, limit=8_000_000)
        if not pcm:
            return []
        samples = np.frombuffer(pcm, dtype="<i2")
        # Bound the overview to 8192 peaks even when the input is a feature-length clip.
        total = max(1, round(duration * rate))
        stride = max(2, math.ceil(total / 8192))
        count = math.ceil(total / stride)
        signal = np.zeros(count * stride, dtype=np.float32)
        signal[:min(total, samples.size)] = samples[:total]
        np.abs(signal, out=signal)
        peaks = signal.reshape(count, stride).max(axis=1)
        return (peaks / max(1., float(peaks.max()))).tolist()

    def _shots(self, duration):
        shots = [0.]
        fps = float(self.info.get("fps") or 24)
        pixels = int(self.info.get("width") or 0) * int(self.info.get("height") or 0)
        if duration > 180 or pixels * duration * fps > 12_000_000_000:
            return shots
        stream = (self.info.get("stream") or {}).get("index", "V:0")
        # Retain timestamps of decoded frames. Thin the analysis on longer sources.
        step = max(1, math.ceil(fps * duration / 1800))
        filters = ["setpts=PTS-STARTPTS"]
        if step > 1:
            filters.append(f"select='not(mod(n,{step}))'")
        filters += ["scale=192:108:flags=area", "format=yuv420p", "scdet=threshold=9",
                    "metadata=mode=print:key=lavfi.scd.time:file=-"]
        data = self._decode([
            "-i", self.path, "-map", f"0:{stream}", "-t", str(duration),
            "-vf", ",".join(filters), "-fps_mode", "passthrough", "-f", "null", "-"],
            timeout=10, limit=256_000)
        for line in data.splitlines():
            if line.startswith(b"lavfi.scd.time="):
                stamp = float(line.partition(b"=")[2])
                if shots[-1] < stamp < duration:
                    shots.append(stamp)
        return shots

    def run(self):
        for measure, signal, fallback in ((self._wave, self.waveReady, []),
                                          (self._shots, self.shotsReady, [0.])):
            if self._cancel.is_set():
                return
            try:
                duration = float(self.info.get("duration") or 0)
                result = measure(duration) if 0 < duration < math.inf else fallback
            except (OSError, ValueError, TypeError, OverflowError, RuntimeError):
                result = fallback
            if not self._cancel.is_set():
                signal.emit(result)


class EditTimeline(QWidget):
    """A zoomable time ruler, contact strip and optional source audio envelope."""
    seekRequested = pyqtSignal(float)
    hovered = pyqtSignal(object, float, str)
    count = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("原片预览位置")
        self.setMouseTracking(True)
        self.meta = ""
        self._wave_visible = True
        self.zoom = 1.
        self.reset(0)

    def reset(self, duration, end=None):
        self._clear_hover()
        self.duration = max(0., float(duration or 0))
        self.end = self.duration if end is None else max(0., min(float(end), self.duration))
        self.position = self.confirmed = self._start = 0.
        self.frames = [None] * self.count
        self._wave = np.empty(0, dtype=np.float32)
        self._shots = []
        self._invalidate()

    def _invalidate(self):
        self._cache_key = None
        self.update()

    def setThumbnail(self, index, image):
        self.frames[index] = image
        self._invalidate()

    def setWaveform(self, values):
        self._wave = np.clip(np.asarray(values, dtype=np.float32), 0., 1.)
        self._invalidate()

    def setShots(self, times):
        self._shots = [t for t in times if 0 < t < self.duration]
        self._invalidate()

    def setWaveVisible(self, visible):
        self._wave_visible = bool(visible)
        self._invalidate()

    @property
    def _span(self):
        return self.duration / self.zoom

    def _center(self):
        self._start = max(0., min(self.position - self._span / 2, self.duration - self._span))
        self._invalidate()

    def setZoom(self, factor):
        self.zoom = max(1., min(float(factor), 8.))
        self._center()

    def setPosition(self, seconds):
        self.position = max(0., min(float(seconds), self.end))
        if not self._start <= self.position <= self._start + self._span:
            self._center()
        self.update()

    def restorePosition(self):
        self.setPosition(self.confirmed)

    def _geometry(self):
        margin = min(32, self.width() // 28)
        return margin, max(1, self.width() - 2 * margin)

    def _fraction(self, event):
        left, width = self._geometry()
        return max(0., min(1., (event.x() - left) / width))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.duration:
            self.setPosition(self._start + self._fraction(event) * self._span)
            event.accept()

    def mouseMoveEvent(self, event):
        if not self.duration:
            return
        fraction = self._fraction(event)
        seconds = self._start + fraction * self._span
        if event.buttons() & Qt.LeftButton:
            self.setPosition(seconds)
        self.hover_x = event.x()
        index = min(self.count - 1, int(seconds * self.count / self.duration))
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
        if event.button() == Qt.LeftButton and self.duration:
            self._clear_hover()
            self.setPosition(self._start + self._fraction(event) * self._span)
            self.seekRequested.emit(self.position)

    def keyPressEvent(self, event):
        step = min(1., self._span / 50)
        target = {Qt.Key_Left: self.position - step, Qt.Key_Right: self.position + step,
                  Qt.Key_Home: 0., Qt.Key_End: self.end}.get(event.key())
        if target is None or not self.duration:
            return super().keyPressEvent(event)
        self.setPosition(target)
        self.seekRequested.emit(self.position)

    @staticmethod
    def timecode(seconds):
        minutes, cs = divmod(round(seconds * 100), 6000)
        return f"{minutes:02d}:{cs // 100:02d}.{cs % 100:02d}"

    def _ruler(self, p, left, width, top):
        p.setPen(QColor("#c1c8d0"))
        font = QFont("Consolas")
        font.setPixelSize(12)
        p.setFont(font)
        # Choose a readable, stable interval rather than forcing exactly ten labels.
        span = self._span or 1.
        goal = span * 90 / width
        intervals = (.01, .02, .05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120,
                     300, 600, 900, 1800, 3600, 7200, 14400, 43200)
        major = next((i for i in intervals if i >= goal), max(1., goal))
        sub = 16 if major * width / span >= 120 else 10
        stride = major / sub
        first = math.ceil(self._start / stride - .00001)
        last = math.floor((self._start + span) / stride + .00001)
        for tick in range(first, last + 1):
            seconds = tick * stride
            x = left + round((seconds - self._start) * width / span)
            tall = tick % sub == 0
            height = 11 if tall else 7 if tick % (sub // 2) == 0 else 4
            p.fillRect(x, top - 4 - height, 1, height, QColor("#42444a"))
            if tall and (self.duration or not tick):
                label = self.timecode(seconds)
                if major >= 1:
                    label = label.split(".")[0]
                size = p.fontMetrics().horizontalAdvance(label)
                pos = max(left, min(x - size // 2, left + width - size))
                p.drawText(pos, top - 21, label)

    def _tracks(self, p, left, width, top):
        bottom = self.height() - 12
        audio = min(39, self.height() // 4) if self._wave_visible and self._wave.size else 0
        height = max(1, bottom - top - audio)
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(left, top, width, bottom - top), 6, 6)
        p.setClipPath(clip)
        p.fillPath(clip, QColor("#222327"))
        if not self.duration:
            p.restore()
            return
        start = self._start / self.duration
        stride = width * self.zoom / self.count
        origin = left - start * width * self.zoom
        for i, image in enumerate(self.frames):
            if image is None or image.isNull():
                continue
            x = round(origin + i * stride)
            x2 = round(origin + (i + 1) * stride)
            if x2 <= left or x >= left + width:
                continue
            box = QRectF(x, top, max(1, x2 - x - 1), height)
            # At high zoom avoid cropping off most of the shot vertically.
            copies = max(1, round(box.width() * image.height() / (height * image.width())))
            cell = box.width() / copies
            scale = max(cell / image.width(), height / image.height())
            sw, sh = cell / scale, height / scale
            src = QRectF((image.width() - sw) / 2, (image.height() - sh) / 2, sw, sh)
            for n in range(copies):
                p.drawImage(QRectF(x + n * cell, top, cell, height), image, src)
        for stamp in self._shots:
            x = round(origin + stamp / self.duration * width * self.zoom)
            p.fillRect(x, top, 1, height, QColor(255, 255, 255, 90))
        if audio:
            p.fillRect(left, bottom - audio, width, audio, QColor("#223947"))
            mid = bottom - audio // 2
            # Use the loudest real sample in each displayed pixel, including at 8x.
            edges = ((start + np.arange(width + 1) / width / self.zoom) * len(self._wave)).astype(int)
            edges = edges.clip(0, len(self._wave) - 1)
            levels = np.maximum.reduceat(self._wave, edges)[:-1]
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QColor("#638ba5"))
            for col, level in enumerate(levels):
                dy = round(float(level) * (audio - 2) / 2)
                p.drawLine(left + col, mid - dy, left + col, mid + dy)
        p.restore()

    def paintEvent(self, event):
        left, width = self._geometry()
        top = min(37, max(30, self.height() // 4))
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr)
        if self._cache_key != key:
            self._layer = QImage(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)),
                                 QImage.Format_RGB32)
            self._layer.setDevicePixelRatio(dpr)
            self._layer.fill(QColor("#141416"))
            draw = QPainter(self._layer)
            self._ruler(draw, left, width, top)
            self._tracks(draw, left, width, top)
            draw.end()
            self._cache_key = key
        p = QPainter(self)
        p.drawImage(0, 0, self._layer)
        if not self.duration:
            return
        if self.hover_x is not None and left <= self.hover_x <= left + width:
            p.fillRect(self.hover_x, top, 1, self.height() - top - 12, QColor(255, 255, 255, 165))
        if self.hasFocus():
            p.fillRect(left, self.height() - 8, width, 1, QColor("#81838c"))
        x = left + round((self.position - self._start) * width / self._span)
        y = top - 18
        red = QColor("#ff514a")
        p.fillRect(x - 1, y + 9, 2, self.height() - y - 13, red)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(red)
        p.drawPolygon(QPolygonF([QPointF(x + dx, y + dy) for dx, dy in
                                 ((-6, 0), (6, 0), (6, 7), (0, 14), (-6, 7))]))
