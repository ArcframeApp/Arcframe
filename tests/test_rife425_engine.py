"""Cadence and cut protection checks without requiring Vulkan on CI."""
from fractions import Fraction
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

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
