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

# Match consumer_app on Windows before discovery or a PNG test loads Qt's older MSVC DLLs.
if os.name == "nt":
    sr.runtime()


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
    def test_rejects_changed_float_state_even_if_rounded_picture_matches(self):
        from animesr_device import ResidentStep
        step = ResidentStep.__new__(ResidentStep)
        frame = np.zeros((1, 3, 16, 16), np.float32)
        features = np.zeros((1, 64, 4, 4), np.float32)
        inputs = (frame, features)
        rgb = frame.astype(np.uint8)
        changed = features.copy()
        changed.flat[0] = np.finfo(np.float32).eps
        binding = SimpleNamespace(copy_outputs_to_cpu=lambda: (frame, changed, rgb))
        with self.assertRaisesRegex(ArithmeticError, "recurrent"):
            step._check(binding, inputs, rgb[0])
        binding.copy_outputs_to_cpu = lambda: (frame, features, rgb + 1)
        with self.assertRaisesRegex(ArithmeticError, "quantization"):
            step._check(binding, inputs, rgb[0] + 1)
        binding.copy_outputs_to_cpu = lambda: (frame, features, rgb)
        with self.assertRaisesRegex(ArithmeticError, "bound"):
            step._check(binding, inputs, rgb[0] + 1)
        step._check(binding, inputs, rgb[0])

    def test_device_frames_are_identical_at_cuts_and_in_both_output_formats(self):
        from animesr_device import ResidentStep
        if not importlib.util.find_spec("PyQt5"):
            self.skipTest("requires Qt")
        values = (11, 51, 83, 48, 16)
        frames = [sr._png(np.full((51, 97, 3), n, np.uint8)) for n in values]
        for strength in (65, 100):
            def export(session, stats):
                with (patch.object(sr, "available", return_value=True),
                      patch.object(sr, "runtime", return_value=True),
                      patch.object(sr, "_session", return_value=session)):
                    return list(sr.upscale(job(), Path("."), iter(frames), None, {2, 3}, stats,
                                           strength=strength, planar=strength == 100, raw_mix=strength < 100))

            ref = export(WindowSession(), {})
            fake = WindowSession()
            fake.get_providers = lambda: ["DmlExecutionProvider"]
            resets = []
            def bound(window, reset=False, reference=None):
                self.assertEqual(reference is not None, not resets)
                resets.append(reset)
                return np.rint(window[1][0] * 255).astype(np.uint8).repeat(4, 1).repeat(4, 2)
            stats = {}
            with (patch.dict(os.environ, DOLBY_ANIMESR_REFERENCE="0"),
                  patch("animesr_device.ResidentStep", spec=ResidentStep) as cls):
                cls.return_value.run.side_effect = bound
                got = export(fake, stats)
                self.assertEqual([bytes(frame) for frame in got], [bytes(frame) for frame in ref])
                self.assertEqual(stats["state_transport"], "directml")
                self.assertEqual(stats["scene_resets"], 2)
                self.assertEqual(resets, [False, False, True, True, False])
                self.assertEqual(len(fake.windows), 1)
                cls.return_value.run.side_effect = ArithmeticError("mismatch")
                stats = {}
                got = export(fake, stats)
                self.assertEqual([bytes(frame) for frame in got], [bytes(frame) for frame in ref])
                self.assertEqual(stats["state_transport"], "host")
                self.assertEqual(stats["device_fallback"], "ArithmeticError")
                cls.return_value.run.side_effect = [np.zeros((3, 208, 400), np.uint8),
                                                    RuntimeError("driver stopped")]
                with self.assertRaises(sr.InferenceUnavailable):
                    export(fake, {})

    def test_device_memory_limit_uses_actual_overlap_and_respects_override(self):
        dml = "DmlExecutionProvider"
        with patch.dict(os.environ, DOLBY_ANIMESR_REFERENCE="0"):
            self.assertEqual(sr._strategy(dml, 404, 960, sr.TILE), "resident")
            for h, w in ((720, 1280), (128, 2048), (580, 964)):
                tile = min(h, sr.TILE[0]), min(w, sr.TILE[1])
                self.assertEqual(sr._strategy(dml, h, w, tile), "prefetch")
            self.assertEqual(sr._strategy("CPUExecutionProvider", 404, 960, sr.TILE), "reference")
        with patch.dict(os.environ, DOLBY_ANIMESR_REFERENCE="1"):
            for h, w in ((720, 1280), (404, 960)):
                self.assertEqual(sr._strategy(dml, h, w, sr.TILE), "reference")

    def test_prefetch_reuses_slots_and_preserves_float_history_and_cancellation(self):
        # Depend on every channel of the window and on both temporal inputs.
        def infer(_, data):
            middle = np.sum(data["frames"].reshape(1, 3, 3, 96, 96), axis=1)
            frame = np.repeat(np.repeat(middle, 4, axis=2), 4, axis=3)
            return frame + data["feedback"], data["state"] + middle[:, :1]
        session = SimpleNamespace(run=infer)
        rng = np.random.default_rng(910)
        h, w = 128, 172
        tile = 96, 96
        slots = sr._host_slots(tile)
        prev = rng.random((1, 3, 4*h, 4*w), dtype=np.float32)
        hidden = rng.random((1, 64, h, w), dtype=np.float32)
        for i in range(3):
            if i == 2:
                prev.fill(0)
                hidden.fill(0)
            window = tuple(rng.random((3, 1, 3, h, w), dtype=np.float32))
            args = (session, window, prev, hidden, tile)
            ref = sr._step(*args, lambda: None)
            got = sr._step(*args, lambda: None, slots=slots)
            for a, b in zip(ref, got, strict=True):
                np.testing.assert_array_equal(a.view(np.uint32), b.view(np.uint32))
            prev, hidden = got

        calls = 0
        def boundary():
            nonlocal calls
            calls += 1
            if calls == 2:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            sr._step(*args, boundary, slots=slots)
        with patch.object(session, "run", side_effect=RuntimeError("device")):
            with self.assertRaisesRegex(sr.InferenceUnavailable, "device"):
                sr._step(*args, lambda: None, slots=slots)

    def test_bound_history_reused_until_cut_and_inputs_released(self):
        from animesr_device import ResidentStep
        step = ResidentStep.__new__(ResidentStep)
        frame = np.ones((1, 3, 4, 4), np.float32)
        step.shape = (4, 4)
        step.history = None
        seen = []
        out = []
        def binding():
            inputs = {}
            result = object(), object(), SimpleNamespace(numpy=lambda: frame)
            out.append(result)
            return SimpleNamespace(bind_cpu_input=inputs.__setitem__, bind_ortvalue_input=inputs.__setitem__,
                                   bind_output=lambda *_: None, get_outputs=lambda: result,
                                   inputs=inputs, clear_binding_inputs=inputs.clear)
        def run(bound):
            seen.append((bound.inputs, bound.inputs.copy()))
        step.session = SimpleNamespace(io_binding=binding, run_with_iobinding=run)
        for reset in (False, False, True):
            step.run((frame,)*3, reset=reset)
        for inputs, _ in seen:
            self.assertEqual(inputs, {})
        for i, key in enumerate(("feedback", "state")):
            self.assertIs(seen[1][1][key], out[0][i])
            for j in (0, 2):
                self.assertFalse(np.any(seen[j][1][key]))
            self.assertIs(step.history[i], out[2][i])

    @unittest.skipUnless(sr.available(Path(__file__).parents[1] / "tools"), "requires real AnimeSR weights")
    def test_packed_graph_has_identical_state_for_each_tile_and_step(self):
        from animesr_device import build_graph
        ort = sr.runtime()
        model = sr._path(Path(__file__).parents[1] / "tools")
        tile = (80, 96)
        h, w = 88, 112
        graph = build_graph(model, h, w, tile, sr._tiles)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        # Match the CPU reference provider even when DirectML is installed.
        options.add_free_dimension_override_by_name("h", tile[0])
        options.add_free_dimension_override_by_name("w", tile[1])
        options.add_free_dimension_override_by_name("h4", tile[0]*4)
        options.add_free_dimension_override_by_name("w4", tile[1]*4)
        cpu = ["CPUExecutionProvider"]
        original = ort.InferenceSession(str(model), sess_options=options, providers=cpu)
        packed = ort.InferenceSession(graph, sess_options=options, providers=cpu)
        rng = np.random.default_rng(777)
        prev = np.zeros((1, 3, 4*h, 4*w), np.float32)
        state = np.zeros((1, 64, h, w), np.float32)
        for _ in range(3):
            x = rng.random((1, 9, h, w), dtype=np.float32)
            result = packed.run(None, {"frames": x, "feedback": prev, "state": state})
            prev, state = sr._step(original, np.split(x, 3, axis=1), prev, state, tile, lambda: None)
            np.testing.assert_array_equal(result[0], prev)
            np.testing.assert_array_equal(result[1], state)
            np.testing.assert_array_equal(result[2], np.rint(np.clip(prev, 0, 1) * 255).astype(np.uint8))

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
