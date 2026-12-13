"""Regression checks for the preview graph and throwaway review proxies."""
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PyQt5") and shutil.which("ffmpeg") and
                     shutil.which("ffprobe"), "requires Qt and FFmpeg")
class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import preview_player as preview

        cls.preview = preview
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.source = cls.folder / "原片.nut"
        cls.output = cls.folder / "成片.nut"
        # Every tick has a distinct luma. Both clips show the same gray at t = 0.
        for path, rate, size, sar, step in ((cls.source, 24, "48x24", "4/3", 18),
                                            (cls.output, 120, "64x36", "1", 6)):
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            f"nullsrc=size={size}:rate={rate}:duration=0.25", "-vf",
                            f"geq=lum='32+N*{step}':cb=128:cr=128,setsar={sar}", "-c:v", "ffv1",
                            str(path)], check=True, timeout=15)

    def render(self, seconds, *, still=True, fps=60):
        command = self.preview.preview_command(
            self.source, seconds, 0, compare_path=self.output, compare_hdr="", source_fps="24",
            compare_fps=120, still=still, width=320, height=180, fps=fps)
        data = subprocess.run(command, capture_output=True, check=True, timeout=15).stdout
        if still:
            frame = self.preview.QImage.fromData(data, "PNG")
            self.assertFalse(frame.isNull())
            return frame.convertToFormat(self.preview.QImage.Format_RGB888)
        pipe = io.BytesIO(data)
        return list(iter(lambda: self.preview._read_picture(pipe), None))

    def test_subframe_seek_holds_original_and_corrects_sample_aspect(self):
        first, next_tick = self.render(0), self.render(1 / 120)
        self.assertEqual((first.width(), first.height()), (320, 90))
        # 48x24 at SAR 4:3 fits 160x60, with 15px letterboxing on either side.
        self.assertEqual(first.pixelColor(80, 14).red(), 0)
        self.assertGreater(first.pixelColor(80, 15).red(), 0)
        self.assertEqual(next_tick.pixel(80, 45), first.pixel(80, 45))
        self.assertGreater(next_tick.pixelColor(240, 45).red(), first.pixelColor(240, 45).red())
        self.assertLess(next_tick.pixelColor(240, 45).red(), self.render(2 / 120).pixelColor(240, 45).red())

    def test_motion_cadence_and_seek_share_a_clock(self):
        frames = self.render(0, still=False, fps=48)
        self.assertEqual(len(frames), 12)
        self.assertEqual(frames[0].pixel(80, 45), frames[1].pixel(80, 45))
        self.assertNotEqual(frames[0].pixel(240, 45), frames[1].pixel(240, 45))
        self.assertEqual(frames[2], self.render(1 / 24))
        self.assertEqual(len(self.render(0, still=False, fps=120)), 15)

    def test_proxy_cancel_and_release_without_changing_source(self):
        from PyQt5.QtCore import QEvent
        from PyQt5.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        proxy = self.preview.PreviewProxy()
        self.addCleanup(proxy.cancel)
        progress, paths, failures = [], [], []
        proxy.progress.connect(progress.append)
        proxy.ready.connect(paths.append)
        proxy.failed.connect(failures.append)
        original = self.output.read_bytes()

        def wait_for(predicate):
            deadline = time.monotonic() + 25
            while not predicate() and time.monotonic() < deadline:
                app.processEvents()
                app.sendPostedEvents(None, QEvent.DeferredDelete)
                time.sleep(.01)
            self.assertTrue(predicate(), failures)

        proxy.prepare(self.output, .25, hdr="", fps=60)
        self.assertTrue(proxy.busy)
        proxy.cancel()
        proxy.prepare(self.output, .25, hdr="", fps=60)
        wait_for(lambda: not proxy.busy)
        self.assertFalse(failures)
        self.assertEqual(paths, [proxy.path])
        self.assertEqual(progress[-1], 100)
        self.assertEqual(proxy.fps, 60.)
        proxy.cancel()
        wait_for(lambda: not list(self.folder.glob(".arcframe-*")))
        self.assertEqual(self.output.read_bytes(), original)
