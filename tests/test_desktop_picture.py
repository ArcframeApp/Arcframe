"""User-selected desktop settings must survive planning, rendering and QC."""
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from consumer_picture import make_desktop_job, recommend_picture
from pipeline import Pipeline, PipelineError, find_tool, probe_video


def source(rate="24", **changes):
    info = dict(width=640, height=360, fps_fraction=rate, fps=float(Fraction(rate)), duration=1,
                stream={"r_frame_rate": rate}, bit_depth=8, pix_fmt="yuv420p", color_transfer="bt709")
    info.update(changes)
    return info


class DesktopPictureTests(unittest.TestCase):
    def test_balanced_size_and_exact_cadence(self):
        for rate, target in (("24000/1001", "48000/1001"), ("24", "48"), ("25", "50"),
                             ("30000/1001", "60000/1001"), ("30", "60"), ("60", "source")):
            with self.subTest(rate=rate):
                clip = source(rate, width=1920, height=1080)
                rec = recommend_picture(clip)
                self.assertEqual((rec["resolution"], rec["fps"]), ("4k", target))
                cfg = make_desktop_job(clip, "input.mov", resolution=rec["resolution"], fps=rec["fps"],
                                       audio_mode="copy", installed={})
                self.assertEqual(cfg["target_fps"], rec["target_fps"])
                self.assertEqual((rec["width"], rec["height"]), (3840, 2160))

    def test_recommendations_respect_source_limits_and_repeated_frames(self):
        for clip, size, fps in (
            (source(width=720, height=1280), "1440p", "48"),
            (source(width=640, height=480), "1280x960", "48"),
            (source(width=3840, height=2160, bit_depth=10, color_transfer="smpte2084"), "source", "source"),
            (source(width=1920, height=1080, pix_fmt="yuv420p10le", bit_depth=10), "source", "source"),
            (source(stream={"r_frame_rate": "30"}), "720p", "source"),
            (source(style_analysis={"compared_pairs": 20, "still_pairs": 15}), "720p", "source"),
            (source(style_analysis={"compared_pairs": 4, "still_pairs": 4}), "720p", "48"),
            (source("25", stream={"r_frame_rate": "25", "field_order": "tt"}), "720p", "50"),
            (source("120", width=7680, height=4320), "source", "source"),
        ):
            with self.subTest(clip=clip):
                rec = recommend_picture(clip)
                self.assertEqual((rec["resolution"], rec["fps"]), (size, fps))
                self.assertTrue(rec["reason"])
                if clip["width"] == 720:
                    self.assertEqual((rec["width"], rec["height"]), (1440, 2560))
        for clip in ({}, source(dv_profile=5), source(color_primaries="bt2020", color_transfer="unknown"),
                     source("0"), source("240", width=7680, height=4320)):
            self.assertIsNone(recommend_picture(clip))

    def test_default_plan_only_uses_supplied_probe_and_never_starts_export(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as process:
            root = Path(tmp)
            job = make_desktop_job(source("24000/1001"), root / "未导出.mp4")
            process.assert_not_called()
            self.assertFalse(list(root.iterdir()))
        self.assertEqual((job["width"], job["height"], job["fps_override"]), (7680, 4320, "120"))
        self.assertEqual((job["color_mode"], job["audio_mode"]), ("dv84", "atmos_auto"))
        self.assertTrue(job["desktop_export"] and job["master_8k120"] and job["require_atmos"])
        self.assertFalse(job["bili_one_click"])
        self.assertEqual(job["picture_plan"]["method"], "motion_interpolation")
        self.assertEqual(job["picture_plan"]["sr_method"], "realesrgan_x4plus")

    def test_wide_and_portrait_presets_keep_display_aspect_by_default(self):
        for w, h, target in ((960, 402, [7680, 3216]), (402, 960, [3216, 7680]),
                             (1440, 1080, [5760, 4320]), (1080, 1080, [4320, 4320])):
            with self.subTest(w=w, h=h):
                info = source(width=w, height=h)
                job = make_desktop_job(info, "in.mp4", audio_mode="copy", installed={})
                plan = job["picture_plan"]
                self.assertEqual(plan["active_size"], target)
                self.assertEqual(plan["output_size"], target)
                self.assertEqual((job["width"], job["height"]), tuple(target))
                self.assertEqual(job["target_fps"], "120")
                self.assertFalse(job.get("master_8k120"))
        legacy = make_desktop_job(source(width=960, height=402), "in.mp4", fit_source=False)
        self.assertEqual(legacy["picture_plan"]["output_size"], [7680, 4320])
        self.assertEqual(legacy["picture_plan"]["active_size"], [7680, 3216])
        anamorphic = source(width=720, height=576, stream={"sample_aspect_ratio": "16:15"})
        self.assertEqual(make_desktop_job(anamorphic, "in.mp4")["picture_plan"]["output_size"], [5760, 4320])

    def test_presets_rotate_but_custom_bounds_fit_and_pad(self):
        portrait = source(width=360, height=640)
        for key, width in (("720p", 720), ("1080p", 1080), ("1440p", 1440), ("4k", 2160), ("8k", 4320)):
            with self.subTest(key=key):
                job = make_desktop_job(portrait, "in.mp4", resolution=key, fps="source")
                self.assertEqual((job["width"], job["height"]), (width, width * 16 // 9))
                self.assertNotIn("fps_override", job)
        job = make_desktop_job(portrait, "in.mp4", resolution="1280×720", fps="60000/1001", sr="off")
        plan = job["picture_plan"]
        self.assertEqual((plan["output_size"], plan["active_size"]), ([1280, 720], [404, 720]))
        self.assertEqual(job["fps_override"], "60000/1001")
        self.assertEqual(plan["sr_method"], "native")

    def test_native_anamorphic_or_odd_sizes_do_not_invoke_neural_sr(self):
        for info, size in [(source(width=639), [640, 360]),
                           (source(width=720, height=480, stream={"sample_aspect_ratio": "4:3"}), [960, 480])]:
            with self.subTest(size=size):
                plan = make_desktop_job(info, "in.mp4", resolution="source", fps="source")["picture_plan"]
                self.assertEqual(plan["output_size"], size)
                self.assertEqual((plan["method"], plan["sr_method"]), ("keep", "native"))

    def test_custom_frame_rate_and_precision(self):
        hdr = source("60", bit_depth=10, pix_fmt="yuv420p10le", color_transfer="smpte2084")
        job = make_desktop_job(hdr, "in.mp4", resolution="4k", fps="29.97")
        self.assertEqual(job["fps_override"], "2997/100")
        self.assertEqual(job["picture_plan"]["method"], "decimate")
        self.assertEqual(job["picture_plan"]["sr_method"], "native")
        with self.assertRaisesRegex(ValueError, "原片帧率"):
            make_desktop_job(hdr, "in.mp4", fps="120")
        for info in (hdr, source(width=3840, height=2160)):
            with self.assertRaisesRegex(ValueError, "Real-ESRGAN"):
                make_desktop_job(info, "in.mp4", fps="source", sr="realesrgan_x4plus")
        forced = make_desktop_job(source(), "in.mp4", fps="240", resolution="4k", sr="realesrgan_x4plus")
        self.assertEqual(forced["picture_plan"]["sr_preference"], "realesrgan_x4plus")

    def test_reject_invalid_choices_before_creating_a_workspace(self):
        for option in (dict(resolution="1921x1080"), dict(resolution="8000x100"),
                       dict(resolution="small"), dict(fps="240"), dict(fps="1/0"),
                       dict(fps="0"), dict(fps="241", resolution="720p"),
                       dict(sr="invalid"), dict(audio_mode="invalid")):
            with self.subTest(option=option), self.assertRaises(ValueError):
                make_desktop_job(source(), "in.mp4", **option)

    def test_audio_choice_is_independent_of_picture_settings(self):
        for mode in ("atmos_auto", "copy", "hires", "aac", "eac3", "none"):
            with self.subTest(mode=mode):
                job = make_desktop_job(source(), "in.mp4", audio="mix.wav", audio_mode=mode, resolution="1080p")
                self.assertEqual(job["audio_mode"], mode)
                self.assertEqual(job["audio"], "" if mode == "none" else "mix.wav")
                self.assertEqual(job["require_atmos"], mode == "atmos_auto")
                self.assertNotIn("master_8k120", job)

    def test_reject_inapplicable_or_unsupported_audio_bitrates(self):
        for mode, bitrate in (("aac", 448), ("eac3", 128), ("copy", 256), ("atmos_auto", 640),
                              ("hires", 192), ("none", 128), ("aac", "128")):
            job = make_desktop_job(source(), __file__, audio_mode=mode)
            job["audio_bitrate_kbps"] = bitrate
            with self.subTest(mode=mode, bitrate=bitrate), patch.object(Pipeline, "_inspect", return_value=source()), \
                    self.assertRaisesRegex(PipelineError, "码率"):
                Pipeline(job)._prepare()

    def test_requested_soundtrack_does_not_silently_export_muted(self):
        with patch.object(Pipeline, "_inspect", return_value=source()), \
                patch.object(Pipeline, "_run", return_value="dovi_rpu setts"), \
                patch("pipeline.find_tool", return_value="ffmpeg"), \
                patch("pipeline._json_command", return_value={"streams": []}):
            for mode in ("aac", "eac3", "copy", "hires", "atmos_auto"):
                with self.subTest(mode=mode), self.assertRaisesRegex(PipelineError, "音轨"):
                    Pipeline(make_desktop_job(source(), __file__, audio_mode=mode))._prepare()

    def test_real_picture_and_audio_settings_match_report(self):
        try:
            find_tool("dovi_tool")
            find_tool("ffprobe")
            ffmpeg = find_tool("ffmpeg")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if b"dovi_rpu" not in subprocess.check_output([ffmpeg, "-hide_banner", "-bsfs"], timeout=15):
            self.skipTest("FFmpeg native Dolby support required")
        clip = Path(__file__).resolve().parents[1] / "assets" / "preview-24fps.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "custom.mp4"
            job = make_desktop_job(probe_video(clip), clip, out, workspace=tmp, resolution="256x144",
                                   fps="60", sr="off", audio_mode="eac3")
            job.update(preset="ultrafast", audio_bitrate_kbps=448)
            progress = []
            pipeline = Pipeline(job)
            pipeline.render_progress = lambda count, total: progress.append((count, total))
            pipeline.run()
            self.assertTrue(progress)
            self.assertEqual(progress[-1][0], progress[-1][1])
            report = json.loads(Path(str(out) + ".quality.json").read_text("utf-8"))
            media = report["media"]
            self.assertEqual(report["status"], "pass")
            self.assertEqual((media["width"], media["height"], media["fps_fraction"]), (256, 144, "60"))
            self.assertEqual((media["dv_profile"], media["dv_compatibility"]), (8, 4))
            self.assertEqual((media["audio_codec"], int(media["audio_streams"][0]["bit_rate"])), ("eac3", 448000))
            self.assertIn("cut_protection", report["export"])
            self.assertEqual(report["export"]["audio_bitrate_kbps"], 448)
            self.assertEqual(report["export"]["picture_plan"], job["picture_plan"])
