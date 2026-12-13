"""Local, bounded FFmpeg preview. The export pipeline never sees preview frames."""
import queue
import subprocess
import threading
import time

import numpy as np
from PyQt5.QtCore import QCoreApplication, QEventLoop, QObject, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QImage

from pipeline import find_tool


_FPS = 24
_PCM_RATE = 48000 * 2 * 2  # stereo, signed 16-bit
_BLOCK = _PCM_RATE // 50   # 20 ms


def _read_picture(pipe):
    # FFmpeg's binary PPM stream carries the scaled dimensions after autorotation.
    magic = pipe.readline(16)
    if not magic:
        return None
    w, h = map(int, pipe.readline(64).split())
    if magic != b"P6\n" or not (0 < w <= 960 and 0 < h <= 540) or pipe.readline(16) != b"255\n":
        raise ValueError("Invalid preview frame")
    data = pipe.read(w * h * 3)
    if len(data) != w * h * 3:
        raise ValueError("Incomplete preview frame")
    return QImage(data, w, h, w * 3, QImage.Format_RGB888).copy()


class _Decoder:
    """Blocking pipe I/O lives on a worker. The bounded queue backpressures FFmpeg."""

    def __init__(self, command, audio=False):
        self.items = queue.Queue(10 if audio else 4)
        self.cancelled = threading.Event()
        self.process = None
        self.done = self.error = False
        threading.Thread(target=self._run, args=(command, audio), daemon=True).start()

    def stop(self):
        self.cancelled.set()
        if self.process is not None:
            try:
                self.process.kill()
            except OSError:
                pass  # Process already gone. The worker always reaps it.

    def _run(self, command, audio):
        try:
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                self.process = proc
                try:
                    while not self.cancelled.is_set():
                        item = proc.stdout.read(_BLOCK) if audio else _read_picture(proc.stdout)
                        if item is None or (audio and not item):
                            self.error = proc.wait() != 0
                            break
                        while not self.cancelled.is_set():
                            try:
                                self.items.put(item, timeout=.04)
                                break
                            except queue.Full:
                                continue
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    self.process = None
        except (OSError, ValueError, subprocess.SubprocessError):
            self.error = True
        finally:
            self.done = True


class _Sound(_Decoder):
    """Open, feed and release the native device off the UI thread."""

    def __init__(self, command, volume):
        super().__init__(command, audio=True)
        self.volume = volume
        self.ready = self.unavailable = False
        self.clock = None
        self._pending = b""
        self._written = 0
        self._output = self._sink = None
        QThreadPool.globalInstance().start(self._pump)

    def _pump(self):
        try:
            while self.items.empty() and not self.cancelled.wait(.01):
                if self.done and self.items.empty():
                    raise OSError("No audio")
            if self.cancelled.is_set():
                return
            self._open_output()
            self.ready = True
            loop = QEventLoop()
            while not self.cancelled.wait(.008):
                loop.processEvents()
                if self._output.state() == self._stopped:
                    raise OSError("Output disconnected")
                if self.clock is not None:
                    self._feed_audio(time.monotonic() - self.clock)
        except (ImportError, OSError, RuntimeError):
            self.unavailable = True
            self.stop()
        finally:
            if self._output:
                self._output.reset()
            self._sink = self._output = None

    def _open_output(self):
        from PyQt5.QtMultimedia import QAudio, QAudioDeviceInfo, QAudioFormat, QAudioOutput

        self._stopped = QAudio.StoppedState
        device = QAudioDeviceInfo.defaultOutputDevice()
        fmt = QAudioFormat()
        fmt.setCodec("audio/pcm")
        fmt.setSampleRate(48000)
        fmt.setChannelCount(2)
        fmt.setSampleSize(16)
        fmt.setSampleType(QAudioFormat.SignedInt)
        fmt.setByteOrder(QAudioFormat.LittleEndian)
        if device.isNull() or not device.isFormatSupported(fmt):
            raise OSError("No compatible audio output")
        self._output = QAudioOutput(device, fmt)
        self._output.setBufferSize(_BLOCK * 5)
        self._sink = self._output.start()
        if self._sink is None:
            raise OSError("Audio output could not start")

    def _feed_audio(self, elapsed):
        # Limit lookahead, and discard stale blocks after UI/device stalls.
        target = int(elapsed * _PCM_RATE)
        for _ in range(10):
            if self._written >= target + _BLOCK * 5:
                break
            free = self._output.bytesFree() // 4 * 4
            if free <= 0:
                break
            if not self._pending:
                try:
                    self._pending = self.items.get_nowait()
                except queue.Empty:
                    break
            if self._written + len(self._pending) < target - _BLOCK * 2:
                self._written += len(self._pending)
                self._pending = b""
                continue
            data = self._pending[:free]
            if self.volume != 1.:
                data = (np.frombuffer(data, dtype="<i2") * self.volume).astype("<i2").tobytes()
            accepted = self._sink.write(data)
            if accepted < 0:
                raise OSError("Audio write failed")
            if not accepted:
                break
            self._written += accepted
            self._pending = self._pending[accepted:]

class PreviewPlayer(QObject):
    """Pause by calling stop(), then resume via play() at the last presented time."""

    frameReady = pyqtSignal(QImage, float)
    ended = pyqtSignal()
    failed = pyqtSignal(str)
    notice = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.playing = False
        self._video = self._audio = None
        self._volume = 1.
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._tick)
        if QCoreApplication.instance():
            QCoreApplication.instance().aboutToQuit.connect(self.stop)

    def setVolume(self, value):
        # Scale only our own samples. Never adjust device or system volume.
        self._volume = min(1., max(0., float(value)))
        if self._audio:
            self._audio.volume = self._volume

    def play(self, path, start, duration, stream_index, audio_path="", muted=False):
        self.stop()
        try:
            ffmpeg = find_tool("ffmpeg")
        except OSError:
            self.failed.emit("找不到 FFmpeg，无法播放预览。")
            return
        self._start = max(0., float(start))
        self._duration = float(duration or 0.)
        self._clock = None
        self._last = time.monotonic()
        self._index = 0
        self.playing = True
        base = [str(ffmpeg), "-nostdin", "-v", "error", "-ss", f"{self._start:.6f}",
                "-threads", "2", "-filter_threads", "1", "-i"]
        index = "V:0" if stream_index is None else stream_index
        self._video = _Decoder(base + [
            str(path), "-map", f"0:{index}", "-an", "-vf",
            f"fps={_FPS}:start_time=0:eof_action=pass,"
            "scale='min(960,iw)':'min(540,ih)':force_original_aspect_ratio=decrease:flags=fast_bilinear",
            "-threads", "1", "-c:v", "ppm", "-pix_fmt", "rgb24", "-f", "image2pipe", "pipe:1"])
        self._timer.start()
        if not muted:
            self._audio = _Sound(base + [
                str(audio_path or path), "-map", "0:a:0", "-vn", "-af", "aresample=async=1:first_pts=0",
                "-ac", "2", "-ar", "48000", "-f", "s16le", "pipe:1"], self._volume)

    def stop(self):
        self.playing = False
        self._timer.stop()
        if self._video:
            self._video.stop()
            self._video = None
        if self._audio:
            self._audio.stop()
            self._audio = None

    def _tick(self):
        video = self._video
        if not video:
            return
        now = time.monotonic()
        if video.error or now - self._last > 12:
            self.stop()
            self.failed.emit("无法解码预览画面，请检查视频或尝试其他位置。")
            return
        if self._audio and (self._audio.error or self._audio.unavailable):
            self._audio.stop()
            self._audio = None
            self.notice.emit("没有可用的音轨或音频设备，将静音预览。")
            if self._video is not video:
                return
        if self._clock is None:
            if video.items.empty():
                if video.done:
                    self.stop()
                    self.ended.emit()
                return
            if self._audio and not self._audio.ready and now - self._last < .75:
                return
            self._clock = now
            if self._audio:
                self._audio.clock = now
        elapsed = now - self._clock
        if ((self._duration and self._start + elapsed >= self._duration) or
                (video.done and video.items.empty() and elapsed >= self._index / _FPS)):
            self.stop()
            self.ended.emit()
            return
        # Only the newest due frame is painted. Decoders cannot enqueue UI events.
        frame = None
        for _ in range(4):
            if self._index > elapsed * _FPS:
                break
            try:
                frame = video.items.get_nowait()
            except queue.Empty:
                break
            self._index += 1
        if frame is not None:
            self._last = now
            self.frameReady.emit(frame, self._start + (self._index - 1) / _FPS)
