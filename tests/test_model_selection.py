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

    def test_performance_changes_inference_and_encoder_without_changing_delivery(self):
        full = dict(self.installed, rife46=True, realesr_animevideo_v3=True, realesrgan_x4plus_anime=True)
        for mode, interp, sr, scale, preset, crf in (
                ("speed", "rife46", "realesr_animevideo_v3", 2, "veryfast", 20),
                ("balanced", "rife425", "animesr_v2", 4, "fast", 18),
                ("quality", "rife425", "animesr_v2", 4, "medium", 16)):
            job = make_desktop_job(self.source, "test.mp4", "output.mp4", installed=full,
                                   style_analysis={"style": "animation"}, performance=mode,
                                   strength=65, pan_strength=40)
            plan = job["picture_plan"]
            self.assertEqual((job["width"], job["height"], job["target_fps"]), (7680, 4320, "120"))
            self.assertEqual((job["preset"], job["crf"]), (preset, crf))
            self.assertEqual((plan["interpolation"], plan["sr_method"], plan["model_scale"]), (interp, sr, scale))
            self.assertEqual((plan["sr_strength"], plan["pan_strength"]), (65, 40))
            self.assertNotIn("minterpolate=", source_filter(self.source, plan, 120))
        forced = self.plan(installed=full, sr="realesrgan_x4plus_anime", interpolation="rife425",
                           performance="speed")
        self.assertEqual((forced["sr_method"], forced["interpolation"]), ("realesrgan_x4plus_anime", "rife425"))
        three = self.plan(installed=full, resolution="720p", sr="realesr_animevideo_v3")
        self.assertEqual(three["model_scale"], 3)

    def test_strength_off_bypasses_only_sr_and_unavailable_choices_are_explained(self):
        p = self.plan(sr="realesrgan_x4plus_anime", strength=0, pan_strength=0)
        self.assertEqual((p["sr_method"], p["sr_strength"], p["interpolation"]), ("native", 0, "rife425"))
        self.assertTrue(p["pan_available"])
        self.assertEqual(p["pan_strength"], 0)
        self.assertFalse(self.plan(fps="48")["pan_available"])
        self.assertFalse(self.plan("live", interpolation="rife425")["pan_available"])
        p = self.plan(performance="speed")
        self.assertEqual((p["interpolation"], p["sr_method"]), ("rife425", "animesr_v2"))
        self.assertEqual(len(p["model_notes"]), 2)
        for kwargs in (dict(sr="realesrgan_x4plus_anime"), dict(sr="realesr_animevideo_v3"),
                       dict(interpolation="rife46"), dict(performance="ultra"), dict(strength=101),
                       dict(strength=0.1), dict(strength=-1), dict(pan_strength=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.plan(**kwargs)

    def test_additional_manual_models_are_independent_and_do_not_change_auto(self):
        all_models = dict(self.installed, rife425_lite=True, rife426=True,
                          realcugan_se=True, realcugan_se_conservative=True)
        for sr in ("realcugan_se", "realcugan_se_conservative"):
            for motion in ("rife425_lite", "rife426"):
                plan = self.plan(installed=all_models, performance="quality", sr=sr, interpolation=motion)
                self.assertEqual((plan["sr_method"], plan["interpolation"], plan["model_scale"]), (sr, motion, 2))
                self.assertNotIn("minterpolate=", source_filter(self.source, plan, 120))
                self.assertNotIn("fps=", source_filter(self.source, plan, 120))
                with self.assertRaises(ValueError):
                    self.plan(sr=sr)
                with self.assertRaises(ValueError):
                    self.plan(interpolation=motion)
        default = self.plan(installed=all_models)
        self.assertEqual((default["interpolation"], default["sr_method"]), ("rife425", "animesr_v2"))
        fast = self.plan(installed=all_models, performance="speed")
        self.assertEqual(fast["interpolation"], "rife425")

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

    def test_motion_requires_textured_pairs_in_multiple_regions(self):
        import numpy as np
        from media_style import _motion_counts, _motion_profile

        changes = []
        solid = np.zeros((5, 32, 32, 3), np.uint8)
        solid[:, :, :, 1] = 255
        self.assertEqual(_motion_counts(solid, changes), (0, 0))
        base = np.zeros((32, 32, 3), np.uint8)
        base[16:] = 40
        seq = np.stack([base + offset for offset in (0, 0, 12, 24, 120, 120)])
        self.assertEqual(_motion_counts(seq, changes), (2, 4))
        self.assertEqual(changes, [0, 12, 12, 0])
        self.assertFalse(_motion_profile(changes, 2))
        self.assertFalse(_motion_profile(changes * 2, 1))
        self.assertEqual(_motion_profile(changes * 2, 2)["motion"], "held")
        for level, change in (("gentle", 2), ("active", 6), ("rapid", 11)):
            self.assertEqual(_motion_profile([change] * 7 + [32], 2)["motion"], level)

    def test_subtypes_require_agreement_and_mixed_graphics_do_not_include_live(self):
        anime, cg, live, comic, art = ([0, 1, 0, 0, 0], [1, 0, 0, 0, 0], [0, 0, 0, 0, 1],
                                       [0, 0, 1, 0, 0], [0, 0, 0, 1, 0])
        self.assertEqual(consensus([art] * 4 + [anime])["artwork"], "illustration")
        self.assertEqual(consensus([comic] * 5)["artwork"], "comic")
        self.assertNotIn("artwork", consensus([comic] * 3 + [anime] * 2))
        mixed = consensus([anime] * 3 + [cg] * 2)
        self.assertTrue(mixed["mixed_graphics"])
        self.assertEqual(mixed["style"], "unknown")
        self.assertNotIn("mixed_graphics", consensus([live] * 3 + [cg, anime]))

    def smart_plan(self, level="gentle", style="animation", **kwargs):
        from media_style import ANIMATION_SR, RIFE_MODELS
        full = dict.fromkeys((*ANIMATION_SR, *RIFE_MODELS), True)
        source = dict(self.source, width=960, height=402,
                      style_analysis=dict(style=style, motion=level, samples=5, votes=5))
        return make_desktop_job(source, "in.mp4", "out.mp4",
                                installed=kwargs.pop("installed", full), **kwargs)["picture_plan"]

    def test_active_image_drives_scale_without_changing_the_canvas(self):
        for resolution, method, scale in (("1080p", "realcugan_se_conservative", 2),
                                           ("1440p", "realesr_animevideo_v3", 3),
                                           ("8k", "animesr_v2", 4)):
            plan = self.smart_plan(resolution=resolution, fit_source=False)
            self.assertEqual((plan["sr_method"], plan["model_scale"]), (method, scale))
            self.assertEqual((plan["interpolation"], plan["output_fps"]), ("rife46", "120"))
            self.assertEqual(set(plan["auto_reasons"]), {"sr", "interpolation"})
        plan = self.smart_plan(resolution="1080p", fit_source=False)
        self.assertEqual(plan["active_size"], [1920, 804])
        self.assertEqual(plan["output_size"], [1920, 1080])
        plan = self.smart_plan(resolution="source", fps="source")
        self.assertEqual((plan["sr_method"], plan["interpolation"], plan["auto_reasons"]),
                         ("native", "none", {}))

    def test_automatic_motion_speed_and_quality_are_independent(self):
        for level, mode, method, interp in (
                ("gentle", "quality", "animesr_v2", "rife425"),
                ("rapid", "balanced", "animesr_v2", "rife425"),
                ("held", "balanced", "realesr_animevideo_v3", "rife46"),
                ("rapid", "speed", "realesr_animevideo_v3", "rife425_lite"),
                ("active", "speed", "realesr_animevideo_v3", "rife425_lite"),
                ("gentle", "speed", "realesr_animevideo_v3", "rife46")):
            plan = self.smart_plan(level, performance=mode)
            self.assertEqual((plan["sr_method"], plan["interpolation"]), (method, interp))
        self.assertEqual(self.smart_plan("active", performance="speed", fps="48")["interpolation"], "rife46")
        plan = self.smart_plan(style_analysis=dict(style="animation", artwork="comic", motion="held"))
        self.assertEqual(plan["sr_method"], "realesrgan_x4plus_anime")
        mixed = self.smart_plan(style_analysis=dict(style="unknown", mixed_graphics=True, motion="rapid"))
        self.assertEqual((mixed["sr_method"], mixed["interpolation"]), ("realesrgan_x4plus", "rife425"))
        for style in ("unknown", "live"):
            plan = self.smart_plan("rapid", style=style)
            self.assertEqual((plan["sr_method"], plan["interpolation"]), ("realesrgan_x4plus", "mci"))

    def test_smart_selection_preserves_overrides_and_explains_fallback(self):
        for field, name, key in (("sr", "animesr_v2", "sr_method"), ("interpolation", "rife426", "interpolation")):
            p = self.smart_plan(resolution="1080p", **{field: name})
            self.assertEqual(p[key], name)
            self.assertNotIn(field, p["auto_reasons"])
            self.assertEqual(len(p["auto_reasons"]), 1)
        fallback = self.smart_plan(resolution="1080p", installed=self.installed)
        self.assertEqual((fallback["sr_method"], fallback["interpolation"]), ("animesr_v2", "rife425"))
        self.assertEqual(len(fallback["model_notes"]), 2)
        self.assertFalse(fallback["auto_reasons"])
        no_sr = self.smart_plan(strength=0)
        self.assertEqual(no_sr["sr_method"], "native")
        self.assertNotIn("sr", no_sr["auto_reasons"])
        self.assertEqual(self.smart_plan("rapid", installed={"rife426": True})["interpolation"], "rife426")

    def test_unavailable_general_sr_does_not_break_selected_interpolation(self):
        p = self.smart_plan(style="cg", installed=dict(rife425=True, realesrgan_x4plus=False))
        self.assertEqual((p["interpolation"], p["sr_method"], p["sr_strength"]), ("rife425", "native", 0))
        self.assertIn("高精度缩放", p["model_notes"][-1])
        self.assertNotIn("sr", p["auto_reasons"])
