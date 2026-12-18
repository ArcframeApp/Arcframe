"""Render estimates use frame times rather than the weighted progress bar."""
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from render_eta import RenderEstimate, duration_label, profile, read_history


class MemorySettings:
    data = "{}"

    def value(self, *_args, **_kwargs):
        return self.data

    def setValue(self, key, data):
        self.data = data


class RenderEstimateTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(video="private.mp4", route="transcode", audio_mode="copy", preset="fast",
                        picture_plan=dict(source_size=[960, 402], output_size=[1920, 804], output_fps="120",
                                          sr_method="animesr_v2", interpolation="rife425", performance="balanced"))
        self.settings = MemorySettings()
        self.eta = RenderEstimate(self.cfg, 1, self.settings)

    def test_forcing_animesr_reference_separates_only_its_history(self):
        def key(flag):
            with patch.dict(os.environ, DOLBY_ANIMESR_REFERENCE=flag):
                return profile(self.cfg, 1)[0]
        self.assertNotEqual(key("0"), key("1"))
        self.cfg["picture_plan"]["sr_method"] = "off"
        self.assertEqual(key("0"), key("1"))

    def test_live_rate_and_transitions_do_not_project_weighted_percent(self):
        self.assertIn("首次", self.eta.preview())
        self.eta.frame(1, 120, 5)
        self.eta.frame(20, 120, 24)
        self.assertEqual(self.eta.remaining(24, 2), "画面约剩 01:40")
        self.assertEqual(self.eta.remaining(24, 55), "画面约剩 01:40")
        self.eta.frame(40, 120, 34)
        self.assertEqual(self.eta.remaining(34, 55), "画面约剩 01:15")
        self.eta.stage(4, 100)
        self.assertEqual(self.eta.remaining(105, 75), "分析约剩 00:04")
        self.eta.stage(5, 110)
        self.assertEqual(self.eta.remaining(112, 90), "正在收尾")
        self.eta.record(self.settings, {"export": {"decode_verified": True}}, 120)
        self.assertNotIn("private", self.settings.data)
        self.assertNotIn("animesr", self.settings.data)
        next_job = RenderEstimate(self.cfg, 9, self.settings)
        self.assertEqual(next_job.preview(), "预计用时 18:00")
        next_job.stage(4, 901)
        self.assertEqual(next_job.remaining(906, 75), "预计剩余 01:34")
        self.assertEqual(duration_label(3601), "1:00:01")
        self.eta.reset(self.settings)
        self.assertEqual((self.eta.phase, self.eta.completed), (0, 0))
        self.assertEqual(self.eta.preview(), "预计用时 02:00")

    def test_rife_startup_and_later_batch_stall_are_not_per_frame_costs(self):
        self.eta.frame(1, 1080, 1)
        self.eta.frame(2, 1080, 36)
        self.eta.frame(8, 1080, 42)
        self.assertAlmostEqual(self.eta.rate, 1.)
        self.eta.frame(150, 1080, 184)
        self.eta.frame(151, 1080, 220)
        self.assertGreater(self.eta.rate, 1.)
        self.assertLess(self.eta.rate, 1.1)

    def test_profile_excludes_paths_and_distinguishes_models_sizes_rates_and_blending(self):
        key, frames = profile(self.cfg, 9)
        self.assertEqual(frames, 1080)
        self.assertEqual(profile(dict(self.cfg, video="other.mp4"), 2)[0], key)
        for change in (dict(interpolation="rife426"), dict(sr_method="realcugan_se"), dict(sr_strength=75),
                       dict(performance="speed"), dict(output_fps="120000/1001"), dict(output_size=[7680, 3216])):
            cfg = dict(self.cfg, picture_plan=dict(self.cfg["picture_plan"], **change))
            self.assertNotEqual(profile(cfg, 9)[0], key)

    def test_missing_data_or_failed_export_never_trains(self):
        self.eta.record(self.settings, {}, 120)
        self.eta.record(self.settings, {"status": "fail", "export": {"decode_verified": True}}, 120)
        self.assertEqual(profile(self.cfg, "N/A")[1], 0)
        self.eta.record(self.settings, {"export": {"decode_verified": True,
                                                 "picture_plan": self.cfg["picture_plan"]}}, 120)
        self.assertEqual(read_history(self.settings), {})
        for data in ("{", "true", "null", '{"x": [42]}'):
            self.settings.data = data
            self.assertEqual(RenderEstimate(self.cfg, None, self.settings).preview(), "片长未知")

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires PyQt5")
    def test_queued_frames_reach_inspector_then_reset_after_export(self):
        import consumer_app as ui
        from PyQt5.QtCore import QSettings
        from PyQt5.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        info = dict(width=640, height=360, fps_fraction="24", duration=1, pix_fmt="yuv420p",
                    bit_depth=8, stream={"r_frame_rate": "24"})
        with TemporaryDirectory() as tmp, patch.object(ui, "Pipeline") as pipeline, \
                patch.object(ui, "inspect_media", return_value=info), patch.object(ui, "find_tool"), \
                patch.object(ui, "QSettings", return_value=QSettings(str(Path(tmp) / "prefs.ini"), QSettings.IniFormat)):
            w = ui.SubmissionWindow(tmp)
            try:
                w.info = info
                w.video_path = w.prepared_video = str(Path(tmp) / "source.mp4")
                w.audio_mode.setCurrentIndex(w.audio_mode.findData("none"))
                w.sr.setCurrentIndex(w.sr.findData("off"))
                self.assertIn("首次", w.detail.text())
                result = Path(tmp) / "result.mp4"
                result.touch()
                Path(str(result) + ".quality.json").write_text(
                    json.dumps({"export": {"decode_verified": True}}), encoding="utf8")

                def run():
                    clock.monotonic.return_value = 101.0
                    pipeline.return_value.render_progress(120, 120)
                    pipeline.call_args.kwargs["stage"]("4/6 分析", 4, 6)
                    return result

                pipeline.return_value.run.side_effect = run
                # A mock export can finish within one Windows clock tick. Give it a real interval.
                with patch.object(ui, "time") as clock:
                    clock.monotonic.return_value = 100.0
                    w.start_export()
                    estimate = w.live_estimate
                    self.assertTrue(w.worker.wait(5000))
                    clock.monotonic.return_value = 102.0
                    app.processEvents()
                self.assertEqual((estimate.phase, estimate.completed), (1, 120))
                self.assertIsNone(w.live_estimate)
                self.assertTrue(w.timing.isHidden())
                w.refresh_settings()
                self.assertIn("预计用时", w.detail.text())
                w.performance_buttons["quality"].click()
                self.assertIn("首次", w.detail.text())
            finally:
                w.close()
                app.processEvents()

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires PyQt5")
    def test_auto_hint_and_export_reuse_the_probe_when_output_changes(self):
        import consumer_app as ui
        from PyQt5.QtCore import QSettings
        from PyQt5.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        info = dict(width=960, height=402, fps_fraction="24", duration=9, pix_fmt="yuv420p",
                    bit_depth=8, stream={"r_frame_rate": "24"})
        analysis = dict(style="animation", motion="gentle", samples=5, votes=5, score=.83)
        models = dict(realcugan_se_conservative=True, rife46=True, rife425=True,
                      animesr_v2=True)
        with (TemporaryDirectory() as tmp, patch.object(ui, "Pipeline") as pipeline,
              patch.object(ui, "inspect_media", return_value=info), patch.object(ui, "find_tool"),
              patch.object(ui, "classify_video") as classify, patch("media_style.model_inventory", return_value=models),
              patch.object(ui, "QSettings", return_value=QSettings(str(Path(tmp) / "prefs.ini"), QSettings.IniFormat))):
            w = ui.SubmissionWindow(tmp)
            try:
                w.info = dict(info, style_analysis=analysis)
                w.video_path = w.prepared_video = str(Path(tmp) / "source.mp4")
                w.audio_mode.setCurrentIndex(w.audio_mode.findData("none"))
                w.resolution.setCurrentIndex(w.resolution.findData("1080p"))
                self.assertIn("CUGAN 保守", w.sr.currentText())
                self.assertIn("变化较小", w.model_hint.text())
                self.assertIn("两倍内保留笔触", w.model_hint.toolTip())
                self.assertIn("4.6", w.interpolation.currentText())
                w.resolution.setCurrentIndex(w.resolution.findData("8k"))
                self.assertIn("AnimeSR", w.sr.currentText())
                self.assertNotIn("CUGAN", w.model_hint.toolTip())
                self.assertEqual(w.sr.currentData(), "auto")
                w.performance_buttons["quality"].click()
                self.assertIn("4.25", w.interpolation.currentText())
                w.resolution.setCurrentIndex(w.resolution.findData("1080p"))
                result = Path(tmp) / "result.mp4"
                result.touch()
                Path(str(result) + ".quality.json").write_text(
                    json.dumps({"export": {"decode_verified": True}}), encoding="utf8")
                pipeline.return_value.run.return_value = result
                w.start_export()
                self.assertTrue(w.worker.wait(5000))
                app.processEvents()
                plan = pipeline.call_args.args[0]["picture_plan"]
                self.assertEqual((plan["sr_method"], plan["interpolation"]), ("realcugan_se_conservative", "rife425"))
                self.assertEqual(plan["style_analysis"], analysis)
                classify.assert_not_called()
            finally:
                w.close()
