"""Verify Arcframe preset values and the default local Dolby master workflow."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires PyQt5")
class MasterWindowTests(unittest.TestCase):
    def test_local_presets_round_trip_edits_and_reset(self):
        import consumer_app as ui
        from PyQt5.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        expected = {
            "master": ("8k", "120", "auto", "auto", "atmos_auto"),
            "master_copy": ("8k", "120", "auto", "auto", "copy"),
            "upscale8": ("8k", "source", "auto", "auto", "copy"),
            "smooth4": ("4k", "120", "auto", "auto", "copy"),
            "cinema_dolby": ("4k", "60", "auto", "auto", "atmos_auto"),
            "standard": ("4k", "60", "auto", "auto", "copy"),
            "film": ("4k", "source", "auto", "auto", "copy"),
            "hires": ("4k", "source", "auto", "auto", "hires"),
            "qhd": ("1440p", "60", "auto", "auto", "copy"),
            "light": ("1080p", "60", "auto", "auto", "aac"),
            "review": ("720p", "source", "auto", "off", "aac"),
            "motion": ("source", "120", "auto", "off", "copy"),
            "native": ("source", "source", "auto", "off", "copy"),
        }
        bitrates = {"light": 192, "review": 128}
        fields = ("resolution", "fps", "interpolation", "sr", "audio_mode")
        self.assertEqual(ui.DEFAULTS, dict(zip(fields, expected["master"])))
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "Pipeline") as pipeline:
            window = ui.SubmissionWindow(folder)
            try:
                menu = window.preset
                self.assertCountEqual([menu.itemData(i) for i in range(menu.count())], [*expected, "custom"])
                self.assertNotIn("投稿", menu.toolTip())
                titles = {menu.itemData(i): menu.itemText(i) for i in range(menu.count())}
                for title in titles.values():
                    self.assertNotRegex(title, "投稿|通用|电影|运动|二维动画")
                self.assertIn("原声", titles["standard"])
                self.assertIn("原声", titles["film"])
                self.assertIn("原帧率", titles["film"])
                for key in (*expected, "master", "review", "light"):
                    with self.subTest(preset=key):
                        menu.setCurrentIndex(menu.findData(key))
                        self.assertEqual(menu.currentData(), key)
                        self.assertEqual(tuple(getattr(window, name).currentData() for name in fields),
                                         expected[key])
                        self.assertEqual(window.desktop_options(), dict(zip(fields, expected[key])))
                        self.assertEqual(window.fps.findData("submission"), -1)
                        self.assertEqual(window.audio_mode.findData("submission"), -1)
                        if key in bitrates:
                            self.assertEqual(window.bitrate.currentData(), bitrates[key])
                            window.bitrate.setCurrentIndex(window.bitrate.findData(256))
                            self.assertEqual(menu.currentData(), "custom")
                            self.assertEqual(window.bitrate.currentData(), 256)
                        self.assertIsNone(window.worker)
                        self.assertIsNone(window.recommendation)
                        self.assertFalse(window.export_button.isEnabled())
                # An edit must not mutate the preset. Reselecting also restores its bitrate.
                menu.setCurrentIndex(menu.findData("light"))
                self.assertEqual(window.bitrate.currentData(), 192)
                window.resolution.setCurrentIndex(window.resolution.findData("custom"))
                window.fps.setCurrentIndex(window.fps.findData("custom"))
                self.assertEqual(menu.currentData(), "custom")
                window.reset.click()
                self.assertEqual(menu.currentData(), "master")
                self.assertEqual(window.desktop_options(), ui.DEFAULTS)
                for control in (window.dimensions, window.custom_fps, window.bitrate):
                    self.assertTrue(control.isHidden())
                pipeline.assert_not_called()
            finally:
                window.close()
                app.processEvents()

    def test_adjustments_reach_the_job_and_reset_without_export(self):
        import consumer_app as ui
        from PyQt5.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "Pipeline") as pipeline:
            w = ui.SubmissionWindow(folder)
            try:
                self.assertEqual(w.job_options(), ui.DEFAULTS)
                w.performance_buttons["speed"].click()
                w.strength.setValue(65)
                w.pan_strength.setValue(30)
                self.assertEqual(w.preset.currentData(), "custom")
                self.assertEqual(w.strength_value.text(), "65%")
                self.assertEqual(w.job_options(), dict(ui.DEFAULTS, performance="speed", strength=65, pan_strength=30))
                for field, key in ((w.sr, "realesr_animevideo_v3"), (w.interpolation, "rife46")):
                    field.setCurrentIndex(field.findData(key))
                    self.assertEqual(field.currentData(), key)
                w.performance_buttons["quality"].click()
                self.assertEqual(w.job_options()["interpolation"], "rife46")
                self.assertEqual(w.job_options()["sr"], "realesr_animevideo_v3")
                w.reset.click()
                self.assertEqual(w.job_options(), ui.DEFAULTS)
                self.assertEqual(w.strength_value.text(), "100%")
                self.assertTrue(w.performance_buttons["balanced"].isChecked())
                pipeline.assert_not_called()
            finally:
                w.close()
                app.processEvents()
        result = ui.result_lines({"export": {"picture_plan": {"interpolation": "rife46"},
                                             "video_interpolation": {"applied": True}, "elapsed_seconds": 6.2}})
        self.assertIn("RIFE 4.6", result)
        self.assertNotIn("4.25", result)
        self.assertIn("6.2", result)

    def test_legacy_audio_report_distinguishes_verified_tracks_and_master_origins(self):
        from consumer_app import result_lines

        for kind, expected, atmos in (("ai_bandwidth_extension", "AI 重制", False),
                                      ("atmos_stereo_downmix", "从 Atmos 混制", True),
                                      (None, "保留无损母版", False)):
            with self.subTest(kind=kind):
                audio = {"atmos": atmos, "hires_delivery": True, "master_kind": kind,
                         "audio_tracks": 2 if atmos else 1}
                text = result_lines({"export": {"consumer_audio": audio}})
                self.assertIn(expected, text)
                self.assertEqual("已校验 Atmos" in text, atmos)

    def test_desktop_waits_for_confirmation_then_exports_a_local_master(self):
        import consumer_app as ui
        from PyQt5.QtCore import QMimeData, QPointF, Qt, QUrl
        from PyQt5.QtGui import QDropEvent
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        info = dict(width=640, height=360, fps_fraction="24", pix_fmt="yuv420p", bit_depth=8,
                    audio_codec="eac3", atmos="confirmed",
                    audio_streams=[{"codec_type": "audio", "codec_name": "eac3",
                                    "profile": "Dolby Digital Plus + Dolby Atmos"}],
                    stream={"r_frame_rate": "24", "field_order": "progressive"})
        report = {"media": {"width": 7680, "height": 4320, "fps": 120, "dv_profile": 8,
                            "dv_compatibility": 4, "audio_codec": "eac3", "atmos": "confirmed"}}
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(ui, "inspect_media", return_value=info), patch.object(ui, "find_tool"),
              patch.object(ui, "Pipeline") as pipeline):
            source = Path(folder) / "original.mp4"
            source.touch()
            output = Path(folder) / "original_8K120_双杜比母版.mp4"
            Path(str(output) + ".quality.json").write_text(json.dumps(report), encoding="utf8")
            # A previous report must keep its name, even if the MP4 was moved.
            next_file = output.with_stem(output.stem + "_2")
            def save_result():
                Path(str(next_file) + ".quality.json").write_text(json.dumps(report), encoding="utf8")
                next_file.touch()
                return next_file
            pipeline.return_value.run.side_effect = save_result
            window = ui.SubmissionWindow(folder)
            self.assertEqual(window.windowTitle(), "弧光 Arcframe")
            self.assertEqual(window.preset.currentData(), "master")
            self.assertFalse(window.export_button.isEnabled())
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(source))])
            event = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            window.dropEvent(event)
            self.assertTrue(event.isAccepted())
            until = time.monotonic() + 5
            while window.probe and time.monotonic() < until:
                app.processEvents()
                QTest.qWait(5)
            self.assertIsNone(window.probe)
            self.assertEqual(Path(window.video_path), source)
            self.assertIsNone(window.worker)
            pipeline.assert_not_called()
            self.assertFalse(next_file.exists())
            self.assertTrue(window.export_button.isEnabled())
            window.export_button.click()
            self.assertIsNotNone(window.worker)
            self.assertTrue(window.worker.wait(5000))
            until = time.monotonic() + 3
            while window.worker and time.monotonic() < until:
                app.processEvents()
            cfg = pipeline.call_args.args[0]
            self.assertTrue(cfg["desktop_export"])
            self.assertEqual(cfg["delivery"], "general")
            self.assertEqual((cfg["width"], cfg["height"], cfg["audio_mode"]), (7680, 4320, "atmos_auto"))
            self.assertEqual((cfg["target_fps"], cfg["require_atmos"], cfg["bili_one_click"]), ("120", True, False))
            self.assertEqual(Path(cfg["workspace"]).parent, Path(folder))
            self.assertEqual(window.exported, next_file)
            self.assertIn("120 fps", window.detail.text())
            self.assertIn("E-AC-3 JOC", window.detail.text())
            window.close()
