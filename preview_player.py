"""Local, bounded FFmpeg preview. The export pipeline never sees preview frames."""
from fractions import Fraction
import json
from pathlib import Path
import queue
import tempfile
import subprocess
import threading
import time

import numpy as np
from PyQt5.QtCore import QCoreApplication, QEventLoop, QObject, QProcess, QTemporaryFile, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QImage

from pipeline import find_tool


_PCM_RATE = 48000 * 2 * 2  # stereo, signed 16-bit
_BLOCK = _PCM_RATE // 50   # 20 ms


def _rate(value):
    return min(Fraction(60), max(Fraction(1, 1000), Fraction(str(value or 24)))).limit_denominator(100000)


def _seek(seconds, source_fps):
    """Select the picture covering the playhead, not the next frame at or after it."""
    if source_fps:
        rate = float(Fraction(str(source_fps)))
        if rate > 0:
            return int(seconds * rate + 1e-6) / rate
    return seconds


def _sdr(hdr):
    # Preview the compatible base layer of Dolby Vision 8.4 (HLG) or 8.1 (PQ).
    # Match pipeline's linear-light Mobius SDR conversion, never pass RPU to the GUI.
    if not hdr:
        return ""
    transfer = "smpte2084" if hdr in ("pq", "smpte2084") else "arib-std-b67"
    return (f",zscale=pin=bt2020:tin={transfer}:min=bt2020nc:rin=limited:"
            "p=bt2020:t=linear:m=gbr:r=full:npl=100,format=gbrpf32le,"
            "tonemap=tonemap=mobius:param=0.3:desat=0,"
            "zscale=pin=bt2020:tin=linear:min=gbr:rin=full:p=bt709:t=bt709:m=bt709:"
            "r=limited:npl=100:dither=ordered,format=yuv420p")


def _fit(width, height, cuda=False, hdr=""):
    # Square pixels, with both dimensions rounded down to whole chroma samples.
    if cuda:
        fmt = "p010le" if hdr else "nv12"
        planar = "yuv420p10le" if hdr else "yuv420p"
        return (f"scale_cuda={width}:{height}:force_original_aspect_ratio=decrease:"
                f"force_divisible_by=2:reset_sar=1:format={fmt},hwdownload,format={fmt},format={planar}")
    # Works with older FFmpeg versions that predate reset_sar.
    return (f"scale='max(2,trunc(min({width},{height}*dar)/2)*2)':"
            f"'max(2,trunc(min({height},{width}/dar)/2)*2)',setsar=1")


def preview_command(path, start, stream_index, *, compare_path="", hdr="", compare_hdr="hlg",
                    still=True, width=1280, height=720, fps=24, source_fps=None, compare_fps=None, cuda=False):
    """One FFmpeg filter graph and one clock for both stills and moving comparisons."""
    seconds = max(0., float(start))
    argv = [str(find_tool("ffmpeg")), "-nostdin", "-v", "error", "-filter_complex_threads", "2"]
    sources = [(path, stream_index, hdr, source_fps)]
    if compare_path:
        sources.append((compare_path, "V:0", compare_hdr, compare_fps))
    w, h = (max(2, int(n) // len(sources) // 2 * 2) for n in (width, height))
    graph = []
    for i, (media, index, tone, cadence) in enumerate(sources):
        pos = _seek(seconds, cadence)
        # Stay just before a frame boundary, including millisecond Matroska PTS.
        margin = min(.001, .25 / float(Fraction(str(cadence)))) if cadence else .000001
        hardware = cuda and i == len(sources) - 1
        if hardware:
            argv += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
        argv += ["-ss", f"{max(0., pos - margin):.6f}", "-threads", "4", "-i", str(media)]
        stream = "V:0" if index is None else index
        chain = f"[{i}:{stream}]setpts=PTS-STARTPTS"
        if not still:
            # Preserve any sub-frame phase at a seek and hold source frames until the next PTS.
            chain += f"-{seconds-pos:.9f}/TB,fps={_rate(fps)}:start_time=0:round=up:eof_action=pass"
        chain += "," + _fit(w, h, hardware, tone) + _sdr(tone) + ",format=rgb24"
        if compare_path:
            chain += f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"
        graph.append(chain + f"[p{i}]")
    if compare_path:
        graph.append("[p0][p1]hstack=inputs=2:shortest=1[pair]")
    argv += ["-filter_complex", ";".join(graph), "-map", "[pair]" if compare_path else "[p0]",
             "-an", "-threads", "1", "-fps_mode", "passthrough"]
    if still:
        argv += ["-frames:v", "1", "-c:v", "png"]
    else:
        argv += ["-c:v", "ppm"]
    return argv + ["-pix_fmt", "rgb24", "-f", "image2pipe", "pipe:1"]


class PreviewProxy(QObject):
    """A disposable, video-only SDR review copy. Never used as an export input."""

    progress = pyqtSignal(int)
    ready = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = self._file = None
        self.path = ""
        self.width = self.height = self.fps = 0
        if QCoreApplication.instance():
            QCoreApplication.instance().aboutToQuit.connect(self.cancel)

    @property
    def busy(self):
        return self._process is not None

    def cancel(self):
        process, self._process = self._process, None
        if process is not None:
            process.kill()  # finish() releases the temporary file after the writer exits.
        elif self._file is not None:
            self._file.remove()
        self._file = None
        self.path = ""
        self.width = self.height = self.fps = 0

    def prepare(self, path, duration, stream_index="V:0", *, hdr="hlg", fps=60, directory=None):
        self.cancel()
        try:
            ffmpeg, ffprobe = str(find_tool("ffmpeg")), str(find_tool("ffprobe"))
        except OSError:
            self.failed.emit("找不到 FFmpeg 或 FFprobe，无法生成预览。")
            return
        for folder in (Path(directory) if directory else Path(path).parent, Path(tempfile.gettempdir())):
            target = QTemporaryFile(str(folder / ".arcframe-XXXXXX.mp4"))
            if target.open():
                target.close()
                self._file = target
                break
        else:
            self.failed.emit("没有可写的预览临时目录。")
            return
        name = target.fileName()
        rate = _rate(fps)
        self.progress.emit(0)

        def launch(argv, done, report=False):
            process = QProcess(self)
            self._process = process
            process.setStandardErrorFile(QProcess.nullDevice())

            def update():
                while process.canReadLine():
                    line = bytes(process.readLine())
                    if line.startswith(b"out_time_us=") and process is self._process and duration:
                        value = line.split(b"=", 1)[1].strip()
                        if value.isdigit():
                            self.progress.emit(min(99, int(int(value) / (duration * 10000))))

            def finish(code, *_):
                process.deleteLater()
                if self._process is process and self._file is target:
                    self._process = None
                    done(code, bytes(process.readAllStandardOutput()))
                elif self._file is not target:
                    target.remove()

            if report:
                process.readyReadStandardOutput.connect(update)
            process.finished.connect(finish)
            process.errorOccurred.connect(lambda error: finish(-1) if error == QProcess.FailedToStart else None)
            process.start(argv[0], argv[1:])

        def complete(code, data):
            try:
                if code:
                    raise ValueError
                stream = json.loads(data)["streams"][0]
                self.width, self.height = int(stream["width"]), int(stream["height"])
                self.fps = float(Fraction(stream["avg_frame_rate"]))
                if min(self.width, self.height, self.fps) <= 0:
                    raise ValueError
            except (KeyError, IndexError, ValueError, ZeroDivisionError):
                self.cancel()
                self.failed.emit("无法准备流畅预览，请检查视频和剩余磁盘空间。")
                return
            self.path = name
            self.progress.emit(100)
            if self._file is target:
                self.ready.emit(name)

        def encode(cuda):
            args = [ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-progress", "pipe:1",
                    "-stats_period", "0.25", "-threads", "6", "-filter_threads", "3"]
            if cuda:
                args += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
            filters = f"fps={rate}:start_time=0:round=up:eof_action=pass," + _fit(960, 540, cuda, hdr) + _sdr(hdr)
            index = stream_index if stream_index is not None else "V:0"
            args += ["-i", str(path), "-map", f"0:{index}", "-an", "-vf", filters,
                     "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-crf", "15",
                     "-g", "15", "-pix_fmt", "yuv420p", "-map_metadata", "-1", "-map_chapters", "-1", name]

            def encoded(code, _):
                if code and cuda:
                    encode(False)
                elif code:
                    complete(code, b"")
                else:
                    launch([ffprobe, "-v", "error", "-show_entries", "stream=width,height,avg_frame_rate",
                            "-of", "json", name], complete)
            launch(args, encoded, report=True)

        encode(True)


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
        proc = self.process
        if proc is not None:
            try:
                proc.kill()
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
        self._timer.setInterval(6)
        self._timer.timeout.connect(self._tick)
        if QCoreApplication.instance():
            QCoreApplication.instance().aboutToQuit.connect(self.stop)

    def setVolume(self, value):
        # Scale only our own samples. Never adjust device or system volume.
        self._volume = min(1., max(0., float(value)))
        if self._audio:
            self._audio.volume = self._volume

    def play(self, path, start, duration, stream_index, audio_path="", muted=False, *,
             compare_path="", hdr="", compare_hdr="hlg", fps=24, source_fps=None, compare_fps=None):
        self.stop()
        try:
            command = preview_command(
                path, start, stream_index, compare_path=compare_path, hdr=hdr, compare_hdr=compare_hdr,
                fps=fps, source_fps=source_fps, compare_fps=compare_fps, still=False, width=960, height=540)
        except OSError:
            self.failed.emit("找不到 FFmpeg，无法播放预览。")
            return
        self._fps = float(_rate(fps))
        self._start = max(0., float(start))
        self._duration = float(duration or 0.)
        self._clock = None
        self._last = time.monotonic()
        self._index = 0
        self.playing = True
        self._video = _Decoder(command)
        self._timer.start()
        if not muted:
            self._audio = _Sound([
                command[0], "-nostdin", "-v", "error", "-ss", f"{self._start:.6f}",
                "-threads", "2", "-filter_threads", "1", "-i",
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
                (video.done and video.items.empty() and elapsed >= self._index / self._fps)):
            self.stop()
            self.ended.emit()
            return
        # Only the newest due frame is painted. Decoders cannot enqueue UI events.
        frame = None
        for _ in range(4):
            if self._index > elapsed * self._fps:
                break
            try:
                frame = video.items.get_nowait()
            except queue.Empty:
                break
            self._index += 1
        if frame is not None:
            self._last = now
            self.frameReady.emit(frame, self._start + (self._index - 1) / self._fps)
