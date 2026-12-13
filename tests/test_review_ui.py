"""Post-export viewing must not modify either file or start another export."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PyQt5") and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "requires desktop media tools")
class ReviewTests(unittest.TestCase):
    def test_synced_review_navigation_reset_and_existing_result(self):
        import consumer_app as ui
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])

        def wait_for(predicate):
            deadline = time.monotonic() + 18
            while not predicate():
                self.assertLess(time.monotonic(), deadline)
                app.processEvents()
                QTest.qWait(10)

        def idle():
            return not (w.probe or w.preview_process or w.thumbnail_process or w.overview)

        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "Pipeline") as pipeline:
            source, result = (Path(folder) / name for name in ("原片.mp4", "成片.mp4"))
            for f, color, fps in ((source, "red", 24), (result, "blue", 48)):
                subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                                f"color=c={color}:s=320x134:r={fps}:d=2", "-c:v", "libx264", f],
                               check=True, timeout=40)
            w = ui.SubmissionWindow(folder)
            w.setAttribute(Qt.WA_DontShowOnScreen)
            w.resize(1190, 720)
            w.show()
            w.stage.transport.volume.setValue(0)
            try:
                w.start_files([source])
                wait_for(idle)
                self.assertFalse(w.mode_bar.isVisible())
                self.assertTrue(w.load_result.isVisible())
                self.assertIn("7680 × 3216", w.resolution.currentText())
                w.aspect.setCurrentIndex(1)
                self.assertIn("7680 × 4320", w.resolution.currentText())
                w.reset.click()
                self.assertEqual(w.aspect.currentData(), "source")
                report = {"media": ui.inspect_media(result, ffprobe=ui.find_tool("ffprobe"))}
                w.done(str(result), report)
                w.thread_done()
                wait_for(idle)
                self.assertEqual(w.mode, "split")
                self.assertTrue(w.stage.transport.isVisible())
                self.assertEqual(w.review_file, result)
                pic = w.stage.source
                self.assertGreater(pic.pixelColor(pic.width() // 4, pic.height() // 2).red(), 200)
                self.assertGreater(pic.pixelColor(pic.width() * 3 // 4, pic.height() // 2).blue(), 200)
                w.seek_preview(.5)
                wait_for(idle)
                for mode in ("source", "output", "split"):
                    w.modes[mode].click()
                    wait_for(idle)
                    self.assertEqual(w.mode, mode)
                    self.assertAlmostEqual(w.timeline.confirmed, .5)
                w.step_preview(1)
                wait_for(idle)
                self.assertAlmostEqual(w.timeline.confirmed, .5 + 1 / 48)
                w.toggle_play()
                wait_for(lambda: w.timeline.confirmed > .65)
                w.modes["output"].click()
                wait_for(lambda: w.player.playing and w.timeline.confirmed > .8)
                w.pause_preview()
                self.assertFalse(w.player.playing)
                w.start_files([source])
                wait_for(idle)
                self.assertFalse(w.mode_bar.isVisible())
                self.assertIsNone(w.review_file)
                w.open_review(result)
                wait_for(idle)
                self.assertEqual(w.mode, "split")
                self.assertIsNone(w.exported)
                self.assertTrue(w.export_button.isVisible())
                self.assertFalse(w.stage.dock.isVisible())
                pipeline.assert_not_called()
            finally:
                w.close()
                app.processEvents()
