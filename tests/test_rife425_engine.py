"""Cadence and cut protection checks without requiring Vulkan on CI."""
from fractions import Fraction
from pathlib import Path
import importlib.util
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from pipeline import Pipeline, PipelineCancelled, PipelineError
from video_sr import InferenceUnavailable, PNG
import rife425_engine as rife


def fake_cli(command, cwd):
    """Expose input position in a stub PNG, mirroring the CLI's 1-based output."""
    def arg(key):
        return command[command.index(key) + 1]

    def emit(path, position):
        header = PNG + b"\0\0\0\rIHDR" + struct.pack(">II", 384, 216)
        path.write_bytes(header + str(position).encode() + b"\0\0\0\0IEND\0\0\0\0")

    if "-i" in command:
        images = sorted(arg("-i").glob("*.png"))
        first = int(images[0].read_bytes())
        count = int(arg("-n"))
        for tick in range(count):
            emit(arg("-o") / f"{tick+1:08d}.png", first + Fraction(tick * len(images), count))
    else:
        first = int(arg("-0").read_bytes())
        emit(arg("-o"), first + Fraction(arg("-s")))


class Rife425Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.stats = {}
        self.job = Pipeline({"picture_plan": {"source_size": [384, 216], "source_fps": "24"}})
        self.job.rate = Fraction(120)
        self.job._run = fake_cli

    def render(self, count, cuts=(), source="24", target="120"):
        self.job.cfg["picture_plan"]["source_fps"] = source
        self.job.rate = Fraction(target)
        self.job.info = {"duration": str(Fraction(count) / Fraction(source))}
        frames = [str(i).encode() for i in range(count)]
        with patch.object(rife, "_installed", return_value=self.folder):
            return list(rife.interpolate(self.job, self.folder, iter(frames), self.folder,
                                         set(cuts), self.stats))

    def test_variants_use_specific_weights_with_shared_runner_and_preserve_cut_holds(self):
        self.job.info = {"duration": "0.125"}
        layouts = {
            "rife46": "rife-v4.6", "rife425": "rife425/rife-v4.25",
            "rife425_lite": "rife425/rife-v4.25-lite", "rife426": "rife425/rife-v4.26",
        }
        self.assertEqual(set(layouts), set(rife.WEIGHTS))
        for model, location in layouts.items():
            root = self.folder / "rife425"
            with self.subTest(model=model), patch.dict("os.environ", DOLBY_RIFE425_DIR=str(root)), \
                    patch.object(rife, "_installed", return_value=root), \
                    patch.object(self.job, "_run", side_effect=fake_cli) as run:
                frames = list(rife.interpolate(self.job, self.folder, [b"0", b"1", b"2"],
                                               self.folder, {10}, self.stats, model=model))
                self.assertEqual(frames[::5], [b"0", b"1", b"2"])
                self.assertEqual(frames[5:], [b"1"] * 5 + [b"2"] * 5)
                self.assertEqual(self.stats["model"], Path(location).name)
                self.assertEqual(self.stats["weights_sha256"], rife.WEIGHTS[model]["flownet.bin"][1])
                self.assertEqual(self.stats["inferred_frames"], 4)
                self.assertEqual(self.stats["pan_strength"], 0)  # No animation diagnosis.
                command = run.call_args.args[0]
                self.assertEqual(command[0], root / rife.BINARY)
                self.assertEqual(command[command.index("-m") + 1], self.folder.resolve() / location)

    def test_426_rejects_same_size_425_weights(self):
        self.assertEqual(rife.WEIGHTS["rife425"]["flownet.bin"][0],
                         rife.WEIGHTS["rife426"]["flownet.bin"][0])

        def digest(path):
            if path.name in rife.RUNTIME:
                return rife.RUNTIME[path.name][1]
            self.assertEqual(path.parent.name, "rife-v4.26")
            return rife.WEIGHTS["rife425" if path.name == "flownet.bin" else "rife426"][path.name][1]

        with patch.object(rife, "available", return_value=True), \
                patch.object(rife, "sha256_file", side_effect=digest):
            with self.assertRaisesRegex(InferenceUnavailable, "4.26 文件校验失败：flownet.bin"):
                rife._installed(self.folder, "rife426")

    def test_rife46_verifies_only_requested_weights_and_rejects_wrong_hash(self):
        with patch.dict("os.environ", DOLBY_RIFE425_DIR=str(self.folder / "rife425")), \
                patch.object(rife, "available", return_value=True):
            def digest(path):
                if path.parent.name == "rife425":
                    return rife.RUNTIME[path.name][1]
                self.assertEqual(path.parent, self.folder / "rife-v4.6")
                return rife.WEIGHTS["rife425"][path.name][1]

            with patch.object(rife, "sha256_file", side_effect=digest):
                with self.assertRaisesRegex(InferenceUnavailable, "4.6 文件校验失败"):
                    rife._installed(self.folder, "rife46")
            with self.assertRaisesRegex(InferenceUnavailable, "未知"):
                rife._installed(self.folder, "rife_unknown")

    def test_one_extra_anchor_preserves_every_tick_across_batches_and_cuts(self):
        result = self.render(68, [30, 155, 160, 310])
        self.assertEqual(len(result), 340)
        self.assertEqual(self.stats["inferred_frames"], (67 - 4) * 4)
        for tick, data in enumerate(result):
            if tick % 5 == 0 or (tick // 5 + 1) * 5 in (30, 155, 160, 310, 340):
                self.assertEqual(data, str(tick // 5).encode())
            else:
                self.assertEqual(Fraction(data[24:-12].decode()), Fraction(tick, 5))
        self.assertFalse(list(self.folder.iterdir()))

    def test_five_over_two_cycle_and_ntsc_timing(self):
        result = self.render(39, source="24", target="60")
        self.assertEqual(len(result), 98)
        for tick, data in enumerate(result[:95]):
            pos = Fraction(data[24:-12].decode()) if data.startswith(PNG) else Fraction(data.decode())
            self.assertEqual(pos, Fraction(2 * tick, 5))
        result = self.render(4, [6], "24000/1001", "60")
        self.assertEqual(len(result), 10)
        self.assertEqual(result[3:6], [b"1"] * 3)
        self.assertAlmostEqual(float(Fraction(result[6][24:-12].decode())), 2400 / 1001)
        self.assertEqual(result[-1], b"3")

    def test_no_crossfade_on_one_frame_or_isolated_cuts(self):
        self.job._run = lambda *a, **kw: self.fail("no inference needed")
        self.assertEqual(self.render(1), [b"0"] * 5)
        self.assertEqual(self.render(3, [5, 10]), [b"0"] * 5 + [b"1"] * 5 + [b"2"] * 5)
        self.assertEqual(self.stats["inferred_frames"], 0)

    def test_real_pts_owns_cuts_including_batch_seams_and_tail(self):
        # 24 fps with millisecond ticks: 42 ms * 120 fps rounds up to tick 6.
        self.job.cut_frames = {1: 6, 2: 10, 3: 16, 4: 21}
        self.job._run = lambda *a, **kw: self.fail("must not interpolate between cuts")
        with patch.object(rife, "_batch_shape", return_value=(3, 1024)):
            actual = self.render(5, self.job.cut_frames.values())
        self.assertEqual(actual, [b"0"] * 6 + [b"1"] * 4 + [b"2"] * 6 + [b"3"] * 5 + [b"4"] * 4)

    def test_cut_earlier_than_fractional_nominal_tick(self):
        # At 24000/1001, frame 3 normally starts at tick 16, but a millisecond
        # timestamp of 125 ms puts the first frame of the next shot at tick 15.
        self.job.cut_frames = {3: 15}
        actual = self.render(4, [15], "24000/1001", "120")
        self.assertEqual(actual[11:15], [b"2"] * 4)
        self.assertEqual(actual[15:], [b"3"] * 5)

    def test_correction_is_selective_and_preserves_occlusions(self):
        a = np.full((52, 96, 3), 40, np.uint8)
        self.assertIsNone(rife._slow_pair(a, a))
        self.assertIsNone(rife._slow_pair(a, a + 80))
        b = a.copy()
        b[:, :12] += 10
        b[2, 2] = 240
        pair = rife._slow_pair(a, b)
        linear = a.copy()
        linear[:, :12] += 2
        self.assertIsNone(rife._steady_frame(pair, linear, .2))
        late = a.copy()
        late[2, 2] = 124  # Strong edge.
        late[10, 10] = 200  # Object visible only between the two samples.
        corrected = rife._steady_frame(pair, late, .2)
        self.assertEqual(corrected[0, 0, 0], 42)
        np.testing.assert_array_equal(corrected[2, 2], late[2, 2])
        np.testing.assert_array_equal(corrected[10, 10], late[10, 10])
        np.testing.assert_array_equal(corrected[:, 12:], a[:, 12:])

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "requires Qt PNG support")
    def test_animated_pan_regularizes_only_synthetic_ticks_and_never_a_cut(self):
        size = (97, 53)  # Include PNG row padding.
        a = np.full((53, 97, 3), 40, np.uint8)
        b = a + 1
        b[:, :12] = 50
        frames = [rife.png_bytes(x) for x in (a, b, a + 160)]
        self.job.cfg["picture_plan"].update(source_size=size, style_analysis={"style": "animation"})
        self.job.info = {"duration": "0.125"}
        self.job.cut_frames = {2: 10}

        def eased(command, cwd):
            # A 5x RIFE interval with most displacement on its middle tick.
            target = command[command.index("-o") + 1]
            for n, value in enumerate((1, 3, 7, 9), start=2):
                prediction = a.copy()
                prediction[:, :12] += value
                (target / f"{n:08d}.png").write_bytes(rife.png_bytes(prediction))

        self.job._run = eased
        with patch.object(rife, "_installed", return_value=self.folder):
            result = list(rife.interpolate(self.job, self.folder, frames, self.folder, {10}, self.stats))
        self.assertEqual(len(result), 15)
        self.assertEqual(result[::5], frames)
        self.assertEqual(result[5:], [frames[1]] * 5 + [frames[2]] * 5)
        self.assertEqual(self.stats["pan_strength"], 100)
        self.assertEqual(self.stats["cadence_corrected_frames"], 4)
        rgb = np.stack([rife.png_pixels(image, *size) for image in result[:6]])
        np.testing.assert_array_equal(rgb[:, 0, 0, 0], [40, 42, 44, 46, 48, 50])
        # The low-amplitude ramp must not flip the entire background in one tick.
        background = rgb[:, :48, 12:96].mean(axis=(1, 2, 3))
        np.testing.assert_allclose(np.diff(background), .2, atol=.051)

        # A partial correction adjusts only the predicted ticks. A disabled
        # correction must bypass pixel inspection and preserve raw network output.
        for strength, expected in ((50, [41.5, 43.5, 46.5, 48.5]), (0, [41, 43, 47, 49])):
            self.job.cfg["picture_plan"]["pan_strength"] = strength
            with patch.object(rife, "_installed", return_value=self.folder), \
                    patch.object(rife, "_slow_pair", wraps=rife._slow_pair) as pair:
                result = list(rife.interpolate(self.job, self.folder, frames, self.folder,
                                               {10}, self.stats, model="rife46"))
            self.assertEqual(pair.call_count, int(strength > 0))
            self.assertEqual(result[::5], frames)
            self.assertEqual(result[5:], [frames[1]] * 5 + [frames[2]] * 5)
            self.assertEqual(self.stats["pan_strength"], strength)
            self.assertEqual(self.stats["cadence_corrected_frames"], 4 if strength else 0)
            levels = [rife.png_pixels(image, *size)[:48, :12].mean() for image in result[1:5]]
            np.testing.assert_allclose(levels, expected)

    def test_reject_missing_or_corrupt_engine_without_substitution(self):
        with patch.dict("os.environ", DOLBY_RIFE425_DIR=str(self.folder)):
            self.assertFalse(rife.available(self.folder))
            with self.assertRaises(InferenceUnavailable):
                rife._installed(self.folder)
            with patch.object(rife, "available", return_value=True), \
                    patch.object(rife, "sha256_file", return_value="bad"):
                with self.assertRaisesRegex(InferenceUnavailable, "校验"):
                    rife._installed(self.folder)

    def test_cli_failure_and_cancellation_do_not_leave_batch_files(self):
        with patch.object(self.job, "_run", side_effect=PipelineError("driver")):
            with self.assertRaisesRegex(InferenceUnavailable, "driver"):
                self.render(2)
        with patch.object(self.job, "_run", return_value=None):
            with self.assertRaisesRegex(InferenceUnavailable, "未生成"):
                self.render(2)
        with patch.object(self.job, "_run", side_effect=PipelineCancelled("stop")):
            with self.assertRaises(PipelineCancelled):
                self.render(2)
        self.assertFalse(list(self.folder.iterdir()))
