import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import video_sr as sr

from consumer_picture import make_job, make_master_job, plan_picture
from pipeline import Pipeline, TOOLS_DIR, find_tool
from quality import inspect_media
from video_sr import installed_engine, InferenceUnavailable


class SuperResolutionTests(unittest.TestCase):
    def test_native_scale_matches_active_content_and_selected_profile(self):
        plan = dict(sr_method="realesr_animevideo_v3", source_size=[960, 402],
                    active_size=[1920, 804], output_size=[1920, 1080])
        self.assertEqual(sr.model_scale(plan), 2)
        self.assertEqual(sr.model_scale(dict(plan, active_size=[2560, 1072])), 3)
        self.assertEqual(sr.model_scale(dict(plan, active_size=[7680, 3216])), 4)
        self.assertEqual(sr.model_scale(plan, "quality"), 4)
        self.assertEqual(sr.model_scale(dict(plan, active_size=[7680, 3216]), "speed"), 2)
        for method in ("realesrgan_x4plus", "realesrgan_x4plus_anime", "animesr_v2"):
            self.assertEqual(sr.model_scale(dict(plan, sr_method=method), "speed"), 4)
        self.assertEqual(sr.model_scale(dict(plan, sr_method="native")), 1)
        with self.assertRaises(ValueError):
            sr.model_scale(plan, "unsupported")

    def test_only_the_selected_model_and_scale_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / ("realesrgan-ncnn-vulkan.exe" if sr.os.name == "nt" else "realesrgan-ncnn-vulkan")
            binary.write_bytes(b"engine")
            models = root / "models"
            models.mkdir()
            stem = "realesr-animevideov3-x3"
            hashes = {}
            for ext in (".bin", ".param"):
                path = models / (stem + ext)
                path.write_bytes(ext.encode())
                hashes[path.name] = sr.sha256_file(path)
            with (patch.object(sr, "WIN_ENGINE_HASH", sr.sha256_file(binary)),
                  patch.dict(sr.WEIGHTS, hashes)):
                self.assertTrue(sr.available(root, "realesr_animevideo_v3", 3))
                self.assertFalse(sr.available(root, "realesr_animevideo_v3", 4))
                self.assertFalse(sr.available(root, "realesrgan_x4plus_anime", 3))
                (models / (stem + ".param")).write_bytes(b"corrupt")
                self.assertFalse(sr.available(root, "realesr_animevideo_v3", 3))
                with self.assertRaises(InferenceUnavailable):
                    installed_engine(root, "realesr_animevideo_v3", 3)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt PNG support")
    def test_ncnn_batch_mixes_each_unique_source_once_and_reuses_repeats(self):
        import numpy as np

        def solid(value, scale):
            return sr.png_bytes(np.full((7 * scale, 9 * scale, 3), value, np.uint8))

        def run(args):
            self.assertEqual(args[args.index("-n") + 1], "realesr-animevideov3")
            self.assertEqual(args[args.index("-s") + 1], "2")
            self.assertEqual(args[args.index("-j") + 1], "2:1:2")
            for path in args[args.index("-i") + 1].glob("*.png"):
                (args[args.index("-o") + 1] / path.name).write_bytes(solid(200, 2))

        # Cross the sixteen-frame batch boundary with a repeated drawing.
        inputs = [solid(v, 1) for v in [0] * 15 + [80, 80, 0]]
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(sr, "installed_engine", return_value=("ncnn", "models"))):
            root, stats = Path(tmp), {}
            job = SimpleNamespace(cfg={"picture_plan": {"source_size": [9, 7]}}, job_dir=root,
                                  _run=run, _boundary=lambda: None)
            frames = list(sr._real_frames(job, root, iter(inputs), root, stats,
                                          sr="realesr_animevideo_v3", scale=2, strength=25,
                                          performance="speed"))
        self.assertEqual(stats["inferred_frames"], 3)
        self.assertEqual(len(frames), len(inputs))
        for i, data in enumerate(frames):
            expected = 110 if i in (15, 16) else 50
            np.testing.assert_allclose(sr.png_pixels(data, 18, 14), expected, atol=1)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt PNG support")
    def test_cugan_preserves_noise_selector_and_packed_rows_across_batches(self):
        import numpy as np
        frames = [sr.png_bytes(np.full((7, 9, 3), v, np.uint8)) for v in [10] * 15 + [90, 90, 10, 90]]
        for model, noise in (("realcugan_se", "0"), ("realcugan_se_conservative", "-1")):
            def run(args):
                self.assertEqual(args[args.index("-n") + 1], noise)
                self.assertEqual(args[args.index("-s") + 1], "2")
                for file in args[args.index("-i") + 1].glob("*.png"):
                    (args[args.index("-o") + 1] / file.name).write_bytes(
                        sr.png_bytes(np.full((14, 18, 3), 150, np.uint8)))
            with (tempfile.TemporaryDirectory() as tmp,
                  patch.object(sr, "installed_engine", return_value=("cugan", "models-se"))):
                root, stats = Path(tmp), {}
                job = SimpleNamespace(cfg={"picture_plan": {"source_size": [9, 7]}}, job_dir=root,
                                      _run=run, _boundary=lambda: None)
                results = list(sr._real_frames(job, root, iter(frames), root, stats, sr=model,
                                               scale=2, strength=50, performance="quality", raw_mix=True))
                self.assertEqual(len(results), 19)
                self.assertEqual(results[15], results[16])
                self.assertEqual(results[15], results[18])
                self.assertEqual(results[17], results[0])
                self.assertEqual(len(results[0]), 14 * 18 * 3)
                np.testing.assert_allclose(np.frombuffer(results[16], np.uint8), 120, atol=1)
                self.assertEqual(stats["weights_sha256"], sr.CUGAN_FILES[sr.CUGAN[model][1]+".bin"])

    def test_rife46_preserves_the_unmodified_source_cadence(self):
        info = dict(width=32, height=16, stream={})
        filters = sr.source_filter(info, {"interpolation": "rife46"}, 120)
        self.assertNotIn("fps=", filters)


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_native_master_fallback_preserves_odd_image_through_hdr_resize(self):
        from fractions import Fraction
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for pixel_format, rate, transfer, space in (
                    ("yuv420p", 24, "bt709", "bt709"), ("yuv420p10le", 120, "smpte2084", "bt2020nc")):
                with self.subTest(pixel_format=pixel_format):
                    source = root / (pixel_format + ".nut")
                    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                    f"testsrc=s=97x65:r={rate},format={pixel_format}", "-frames:v", "6",
                                    "-color_trc", transfer, "-colorspace", space,
                                    "-color_primaries", "bt709" if rate == 24 else "bt2020",
                                    "-c:v", "ffv1", str(source)], check=True)
                    info = inspect_media(source)
                    info["duration"] = 6 / rate
                    job = Pipeline(make_master_job(info, str(source)))
                    job.info, job.job_dir, job.rate = info, root, Fraction(120)
                    job.cfg.update(width=192, height=128, hdr_remaster="off", source_transfer_override="auto")
                    job.cfg["picture_plan"]["active_size"] = [192, 128]
                    result = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(source), "-vf",
                                                      job._native_filters(), "-pix_fmt", "yuv420p10le",
                                                      "-f", "rawvideo", "-"], cwd=root, timeout=30)
                    self.assertEqual(len(result), (6 * 120 // rate) * 192 * 128 * 3)

    def test_eligibility_preserves_hdr_precision_and_video_geometry(self):
        base = dict(width=1280, height=720, fps=24, fps_fraction="24", bit_depth=8,
                    pix_fmt="yuv420p", duration=1, color_transfer="bt709")
        self.assertEqual(plan_picture(base)["picture_plan"]["sr_method"], "realesrgan_x4plus")
        for changes in (dict(bit_depth=10), dict(color_transfer="smpte2084"),
                        dict(color_transfer="arib-std-b67"), dict(width=3840, height=2160)):
            with self.subTest(changes=changes):
                self.assertEqual(plan_picture(dict(base, **changes))["picture_plan"]["sr_method"], "native")

    def test_missing_package_is_actionable(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(InferenceUnavailable):
            installed_engine(Path(tmp))

    @unittest.skipUnless(shutil.which("ffmpeg") and (TOOLS_DIR / "models/realesrgan-x4plus.bin").is_file(),
                         "requires installed Real-ESRGAN engine and weights")
    def test_real_model_static_cadence_and_full_colour_export(self):
        try:
            installed_engine(TOOLS_DIR)
        except InferenceUnavailable as exc:
            self.skipTest(str(exc))
        ff = find_tool("ffmpeg")
        def command(*args):
            return subprocess.run([ff, "-nostdin", "-v", "error", *map(str, args)],
                                  capture_output=True, check=True, timeout=60).stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, final = root / "bars.mkv", root / "result.mp4"
            command("-f", "lavfi", "-i", "smptebars=size=160x96:rate=24", "-frames:v", 6,
                    "-c:v", "ffv1", "-color_trc", "bt709", "-colorspace", "bt709",
                    "-color_primaries", "bt709", source)
            cfg = make_job(inspect_media(source), source, final, workspace=root / "scratch")
            # Smaller output for the colour/temporal integration test. The real
            # 8K consumer picture smoke separately asserts the delivery raster.
            cfg.update(width=640, height=384, preset="ultrafast", crf=4)
            cfg["picture_plan"].update(active_size=[640, 384], output_size=[640, 384])
            Pipeline(cfg).run()
            report = json.loads(Path(str(final) + ".quality.json").read_text(encoding="utf-8"))
            sr = report["export"]["video_super_resolution"]
            self.assertTrue(sr["applied"], sr["detail"])
            self.assertEqual(sr["model_output_size"], [640, 384])
            self.assertEqual(sr["inferred_frames"], 1, "repeat identical pictures using the exact same model output")
            self.assertEqual(sr["encoded_frames"], 12)
            self.assertEqual(report["export"]["rpu_final_validation"]["l1_frames_verified"], 12)
            self.assertEqual(report["media"]["fps_fraction"], "48")
            self.assertEqual(report["media"]["color_transfer"], "arib-std-b67")
