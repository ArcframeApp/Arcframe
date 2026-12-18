"""AnimeSR window, cut handling, tiled inference and optional installed-model smoke test."""
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import animesr_engine as sr


class WindowSession:
    """Expose the temporal inputs independently of local model availability."""

    def __init__(self):
        self.windows = []

    def get_providers(self):
        return ["test"]

    def run(self, outputs, data):
        window = data["frames"]
        self.windows.append(tuple(np.rint(window[0, ::3, 0, 0] * 255).astype(int)) +
                            (int(data["state"][0, 0, 0, 0]),))
        return np.repeat(np.repeat(window[:, 3:6], 4, axis=3), 4, axis=2), data["state"] + 1


def job(width=97, height=51):
    return SimpleNamespace(cfg={"picture_plan": {"source_size": (width, height)}},
                           _boundary=lambda: None)


class AnimeSRTests(unittest.TestCase):
    def test_missing_or_invalid_weights_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "other.onnx"
            with patch.dict(os.environ, DOLBY_ANIMESR_MODEL=str(path)):
                self.assertFalse(sr.available(tmp))
                path.write_bytes(b"invalid")
                self.assertFalse(sr.available(tmp))
                with self.assertRaises(sr.InferenceUnavailable):
                    list(sr.upscale(job(), tmp, [], tmp, set(), {}))

    def test_installed_file_alone_cannot_enable_a_broken_runtime(self):
        with patch.dict(os.environ, DOLBY_ANIMESR_MODEL=__file__), patch.object(sr, "_verified", return_value=True), \
                patch.object(sr, "runtime", return_value=None):
            self.assertFalse(sr.available("."))
            with self.assertRaisesRegex(sr.InferenceUnavailable, "ONNX Runtime"):
                list(sr.upscale(job(), Path("."), [], None, set(), {}))

    def test_tile_cores_cover_whole_image_with_context(self):
        for length, span in ((320, 320), (324, 320), (1080, 320), (1920, 512)):
            previous_end = 0
            for origin, start, end in sr._tiles(length, span):
                self.assertEqual(previous_end, start)
                self.assertGreater(end, start)
                self.assertLessEqual(origin + span, length)
                if origin:
                    self.assertGreaterEqual(start - origin, sr.HALO)
                if origin + span < length:
                    self.assertGreaterEqual(origin + span - end, sr.HALO)
                previous_end = end
            self.assertEqual(previous_end, length)

    def test_planar_stream_is_identical_to_png_quantization_without_touching_state(self):
        frame = np.random.default_rng(42).uniform(-.2, 1.2, (1, 3, 164, 388)).astype(np.float32)
        frame[0, 1, 0, :3] = [0., .5, 1.]
        before = frame.copy()
        result = np.frombuffer(sr._planes(frame, 156, 384), np.uint8).reshape(3, 156, 384)
        expected = np.rint(np.clip(frame[0, :, :156, :384], 0, 1) * 255).astype(np.uint8)
        np.testing.assert_array_equal(result[[2, 0, 1]], expected)
        np.testing.assert_array_equal(frame, before)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt")
    def test_direct_encoder_frames_match_png_for_temporal_model_cuts_and_mixing(self):
        frames = [sr._png(np.random.default_rng(n).integers(0, 256, (51, 97, 3), np.uint8))
                  for n in range(5)]
        with (patch.object(sr, "available", return_value=True), patch.object(sr, "runtime", return_value=True),
              patch.object(sr, "_session", side_effect=lambda *a: WindowSession())):
            for amount in (100, 65):
                expected = sr.upscale(job(), Path("."), iter(frames), None, {3}, {}, strength=amount)
                actual = sr.upscale(job(), Path("."), iter(frames), None, {3}, {}, strength=amount,
                                    planar=amount == 100, raw_mix=amount < 100)
                for png, direct in zip(expected, actual, strict=True):
                    pixels = np.frombuffer(direct, np.uint8)
                    if amount == 100:
                        pixels = pixels.reshape(3, 204, 388)[[2, 0, 1]].transpose(1, 2, 0)
                    np.testing.assert_array_equal(sr.png_pixels(png, 388, 204), pixels.reshape(204, 388, 3))

    def test_running_state_survives_tiling_and_cancellation_propagates(self):
        session = WindowSession()
        shape = (1, 3, 128, 172)
        image = np.random.default_rng(9).random(shape, dtype=np.float32)
        state = np.ones((1, 64, *shape[2:]), dtype=np.float32)
        fb = np.zeros((1, 3, 512, 688), dtype=np.float32)
        out, hidden = sr._step(session, (image,)*3, fb, state, (96, 96), lambda: None)
        np.testing.assert_array_equal(out, image.repeat(4, 2).repeat(4, 3))
        np.testing.assert_array_equal(hidden, state + 1)
        self.assertGreater(len(session.windows), 1)

        def cancel():
            raise InterruptedError()

        with self.assertRaises(InterruptedError):
            sr._step(session, (image,)*3, fb, state, (96, 96), cancel)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt PNG support")
    def test_no_lookahead_or_recurrent_state_across_a_cut(self):
        from PyQt5.QtGui import QImage
        session, stats = WindowSession(), {}
        frames = [sr._png(np.full((51, 97, 3), n, np.uint8)) for n in (5, 20, 70, 80, 90)]
        with (patch.object(sr, "available", return_value=True), patch.object(sr, "runtime", return_value=True),
              patch.object(sr, "_session", return_value=session)):
            result = list(sr.upscale(job(), Path("."), iter(frames), None, {2, 3}, stats))
        self.assertEqual(session.windows, [(5, 5, 20, 0), (5, 20, 20, 1), (70, 70, 70, 0),
                                           (80, 80, 90, 0), (80, 90, 90, 1)])
        self.assertEqual(len(result), 5)
        self.assertEqual(stats["scene_resets"], 2)
        for data in result:
            image = QImage.fromData(data, "PNG")
            self.assertEqual((image.width(), image.height()), (388, 204))

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt PNG support")
    def test_partial_strength_uses_matching_unpadded_frame_without_changing_feedback(self):
        class WhiteSession(WindowSession):
            def run(self, outputs, data):
                if self.windows:
                    np.testing.assert_array_equal(data["feedback"], 1)
                out, state = super().run(outputs, data)
                return np.ones_like(out), state

        levels = (3, 63, 127)
        frames = [sr._png(np.full((51, 97, 3), n, np.uint8)) for n in levels]
        with (patch.object(sr, "available", return_value=True), patch.object(sr, "runtime", return_value=True),
              patch.object(sr, "_session", return_value=WhiteSession())):
            result = list(sr.upscale(job(), Path("."), iter(frames), None, set(), {}, strength=50))
        self.assertEqual(len(result), len(levels))
        for data, level in zip(result, levels):
            np.testing.assert_allclose(sr.png_pixels(data, 388, 204), (255 + level) / 2, atol=1)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5") and sr.available(Path(__file__).parents[1] / "tools"),
                         "requires installed AnimeSR v2 weights and Qt")
    def test_installed_model_cut_starts_an_independent_sequence(self):
        stats = {}
        frames = [sr._png(np.random.default_rng(n).integers(0, 256, (51, 97, 3), np.uint8))
                  for n in range(3)]
        result = list(sr.upscale(job(), Path(__file__).parents[1] / "tools", frames * 2, None, {3}, stats))
        self.assertEqual(result[:3], result[3:])
        self.assertEqual(stats["inferred_frames"], 6)
        self.assertEqual(stats["weights_sha256"], sr.SHA256)
