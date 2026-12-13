"""Desktop model routing must be explainable and respect both independent overrides."""
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from consumer_picture import make_desktop_job
from media_style import classify_video, consensus
from video_sr import source_filter


class ModelSelectionTests(unittest.TestCase):
    def test_held_frames_counted_within_bursts_and_large_cuts_ignored(self):
        import numpy as np
        from media_style import _motion_counts
        frames = np.full((6, 16, 16, 3), 2, dtype=np.uint8)
        frames[2:4] = 9
        frames[4:] = 220
        self.assertEqual(_motion_counts(frames), (3, 4))
        self.assertEqual(_motion_counts(frames[:1]), (0, 0))

    def test_agreement_and_average_score_both_required(self):
        uncertain = [0.25, 0.5, 0.1, 0.0, 0.15]
        group = [0.1, 0.25, 0.25, 0.3, 0.1]
        self.assertEqual(consensus([uncertain] * 5)["style"], "unknown")
        self.assertEqual(consensus([group] * 5)["style"], "animation")

    source = {"width": 480, "height": 270, "fps_fraction": "24", "fps": 24.0, "duration": 2,
              "stream": {"r_frame_rate": "24"}, "pix_fmt": "yuv420p", "bit_depth": 8}
    installed = {"rife425": True, "animesr_v2": True}

    def plan(self, style="animation", **options):
        available = options.pop("installed", self.installed)
        source = options.pop("source", self.source)
        cfg = make_desktop_job(source, "test.mp4", "output.mp4", style_analysis={"style": style},
                               installed=available, **options)
        return cfg["picture_plan"]

    def test_auto_selects_per_style_and_preserves_source(self):
        for style, expected in (("animation", ("rife425", "animesr_v2")),
                                ("cg", ("rife425", "realesrgan_x4plus")),
                                ("live", ("mci", "realesrgan_x4plus")),
                                ("unknown", ("mci", "realesrgan_x4plus"))):
            plan = self.plan(style)
            self.assertEqual((plan["interpolation"], plan["sr_method"]), expected)
            self.assertEqual(plan["style_analysis"]["style"], style)
        same = self.plan(resolution="source", fps="source")
        self.assertEqual((same["interpolation"], same["sr_method"]), ("none", "native"))
        plan = self.plan(source=dict(self.source, bit_depth=10, pix_fmt="yuv420p10le"), fps="source")
        self.assertEqual(plan["sr_method"], "native")

    def test_independent_overrides_and_no_double_interpolation(self):
        for sr, interp, expected in (("off", "rife425", ("rife425", "native")),
                                      ("animesr_v2", "mci", ("mci", "animesr_v2")),
                                      ("realesrgan_x4plus", "auto", ("rife425", "realesrgan_x4plus")),
                                      ("auto", "mci", ("mci", "animesr_v2"))):
            plan = self.plan(sr=sr, interpolation=interp)
            self.assertEqual((plan["interpolation"], plan["sr_method"]), expected)
            graph = source_filter(self.source, plan, 120)
            self.assertEqual("minterpolate=" in graph, expected[0] == "mci")
            if expected[0] == "rife425":
                self.assertNotIn("fps=", graph)
        manual = self.plan("live", sr="animesr_v2", interpolation="rife425")
        self.assertEqual((manual["interpolation"], manual["sr_method"]), ("rife425", "animesr_v2"))

    def test_auto_explains_missing_weights_and_manual_choices_do_not_degrade(self):
        p = self.plan(installed={})
        self.assertEqual((p["interpolation"], p["sr_method"]), ("mci", "realesrgan_x4plus"))
        self.assertEqual(len(p["model_notes"]), 2)
        for options in (dict(installed={}, sr="animesr_v2"), dict(installed={}, interpolation="rife425"),
                        dict(sr="animesr_v2", resolution="source"),
                        dict(interpolation="rife425", fps="24"), dict(interpolation="unknown")):
            with self.subTest(**options), self.assertRaises(ValueError):
                self.plan(**options)

    def test_consensus_skips_mixed_or_missing_data(self):
        anime, cg, real = [0, 1, 0, 0, 0], [1, 0, 0, 0, 0], [0, 0, 0, 0, 1]
        self.assertEqual(consensus([anime] * 4 + [cg])["style"], "animation")
        self.assertEqual(consensus([real] * 4 + [anime])["style"], "live")
        self.assertEqual(consensus([cg, anime, anime, cg, cg])["style"], "unknown")
        self.assertEqual(consensus([cg] * 2)["style"], "unknown")
        with patch("subprocess.Popen") as launch:
            probe = classify_video("in", self.source, "ffmpeg", threading.Event(), Path("missing.onnx"))
            launch.assert_not_called()
        self.assertEqual(probe["style"], "unknown")
