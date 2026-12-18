"""RIFE v4 interpolation for the desktop's streaming PNG pipeline."""
from __future__ import annotations

from fractions import Fraction
from itertools import islice
from math import ceil
import os
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory

import numpy as np

from video_sr import InferenceUnavailable, PNG, png_bytes, png_pixels, sha256_file


BINARY = "rife-ncnn-vulkan.exe"
# The TNTwise 20250112 runner chooses padding from the exact directory name:
# 64 for v4.25 and v4.26, 128 for v4.25 Lite, 32 for v4.6.
TNT_MODELS = {"rife425": "rife-v4.25", "rife425_lite": "rife-v4.25-lite", "rife426": "rife-v4.26"}
RUNTIME = {
    BINARY: (7242752, "ddee627a5342e6ac4456625921b8d5ff52c2b459102c1c220106623ae358725a"),
    "vcomp140.dll": (192104, "036b9b3f7ece8dfd48aeccd77113721c5305043aaa9c64d1e72812252727aa7c"),
}
WEIGHTS = {
    "rife425": {
        "flownet.bin": (11360684, "10de487a095e61cb2971c39e3b5e17005a70fba6201c77fb96e063f4423b583f"),
        "flownet.param": (31289, "6ba231fb00e4ae82b120f938d9b2df91db32fbf322bd110f29450efaf61848d6"),
    },
    "rife425_lite": {
        "flownet.bin": (11276252, "350a15e464bea5ad378e06c0fb43996e90a0d35653d5a6ef6bc980d832538fb7"),
        "flownet.param": (35830, "e55b76f197b89637dc824ce89e64878df419214d3cf6a10aea0283c61b93a908"),
    },
    "rife426": {
        "flownet.bin": (11360684, "94d58e30b75d7c7609cfa6f3bdad524deddd14f5f75e85c36d2f827ef5c64731"),
        "flownet.param": (67885, "79f16c28903f93f8308f0c4c947f8c7e0c17d99a57b85473e5f298dd578d137b"),
    },
    # nihui/rife-ncnn-vulkan 20221029 Windows files installed by setup.ps1.
    "rife46": {
        "flownet.bin": (10614320, "f334ed2260149ce0188a6dcf049844e8b0cdd912e01cbcfb63553157d2508958"),
        "flownet.param": (16749, "28df14d57a225725ee5386f52eba422488450d37c9f40800ed4f62e8ba846692"),
    },
}


def _directory(tools):
    return Path(os.environ.get("DOLBY_RIFE425_DIR") or Path(tools) / "rife425")


def _weights(tools, model):
    if model in TNT_MODELS:
        return _directory(tools) / TNT_MODELS[model]
    if model == "rife46":
        return Path(tools) / "rife-v4.6"
    raise InferenceUnavailable(f"未知 RIFE 模型：{model}")


def _files(tools, model):
    for folder, files in ((_directory(tools), RUNTIME), (_weights(tools, model), WEIGHTS[model])):
        for name, (size, digest) in files.items():
            yield folder / name, size, digest


def available(tools, model="rife425"):
    """Presence and size only. Full validation runs once per export."""
    try:
        return os.name == "nt" and model in WEIGHTS and all(
            path.stat().st_size == size for path, size, _ in _files(tools, model))
    except OSError:
        return False


def _installed(tools, model="rife425"):
    label = _weights(tools, model).name.replace("rife-v", "RIFE ").replace("-lite", " Lite")
    if not available(tools, model):
        raise InferenceUnavailable(f"未安装完整的 Windows {label}，请安装模型或改用运动补偿。")
    try:
        for path, _, expected in _files(tools, model):
            if sha256_file(path) != expected:
                raise InferenceUnavailable(f"{label} 文件校验失败：{path.name}")
    except OSError as exc:
        raise InferenceUnavailable(f"无法读取 {label} 模型文件。") from exc
    return _directory(tools).resolve()


def _run(job, root, weights, *options):
    from pipeline import PipelineCancelled, PipelineError
    try:
        job._run([root / BINARY, "-m", weights, "-j", "1:1:1", *options], cwd=root)
    except PipelineCancelled:
        raise
    except (OSError, PipelineError) as exc:
        raise InferenceUnavailable(f"{weights.name} 推理失败，请检查 Vulkan 驱动和可用显存。\n{exc}") from exc


def _result(path, size):
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InferenceUnavailable("RIFE 未生成预期的插帧。") from exc
    if (len(data) < 36 or not data.startswith(PNG) or data[12:16] != b"IHDR"
            or struct.unpack(">II", data[16:24]) != size or data[-8:-4] != b"IEND"):
        raise InferenceUnavailable("RIFE 输出无效或分辨率与原片不符。")
    return data


def _batch_shape(size, ratio):
    # The CLI samples k * input_count / requested_count, then clamps at EOF.
    # Include one right anchor; consume only the intervals before that anchor.
    # Keep disk usage bounded even at 4K and for unusual fractional frame rates.
    peak = 4 * size[0] * size[1] + 131072
    slots = (512 * 1024**2) // peak
    p, q = ratio.numerator, ratio.denominator
    groups = min(slots // (p + q), 32 // q)
    if groups >= 2:
        return (groups - 1) * q, (p + q) * groups * peak
    # Some NTSC conversions need >1000 frames per exact cycle. Use explicit
    # time steps for those, never round a batch's frame count and drift.
    return 0, 3 * peak


def _slow_pair(a, b):
    """Bound the correction to small movements, e.g. a subpixel background pan."""
    # Sample cheaply before allocating per-pixel floats. Reject holds, large
    # motion, and shot changes even if a cut has not been flagged upstream.
    sample = np.abs(b[::4, ::4].astype(np.int16) - a[::4, ::4])
    if not .25 <= sample.mean() <= 3 or np.mean(sample > 48) > .005:
        return None
    delta = b.astype(np.float32) - a
    # Strong edges may move by many pixels. Keep the motion model in charge
    # of those areas, with a soft transition over 24..48 RGB code values.
    weight = np.clip((48 - np.abs(delta).max(axis=2)) / 24, 0, 1)
    return a, delta, weight


def _steady_frame(pair, image, t, strength=100):
    """Suppress RIFE's ease-in/ease-out on slow animation without moving anchors."""
    a, delta, weight = pair
    # Confirm a timing error on the actual prediction. A correct result, even
    # in an otherwise eligible shot, must pass through without re-encoding.
    d = delta[::4, ::4]
    mask = (np.abs(d) >= 3) & (np.abs(d) <= 24)
    if not np.any(mask):
        return None
    step = d[mask]
    travel = image[::4, ::4][mask].astype(np.float32) - a[::4, ::4][mask]
    progress = (step * travel).sum() / (step * step).sum()
    if abs(progress - t) < .04:
        return None
    error = a + delta * t - image
    # A prediction far from the straight RGB path is likely a disocclusion
    # or a transient moving detail. Never erase it with an endpoint blend.
    trust = weight * np.clip((20 - np.abs(error).max(axis=2)) / 11, 0, 1)
    if strength != 100:
        trust *= strength / 100
    corrected = image + error * trust[:, :, None]
    # A fixed ordered threshold staggers one-code steps across neighboring
    # pixels instead of making them all flip on the central output tick.
    bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32)
    h, w = weight.shape
    offset = np.tile((bayer + .5) / 16, ((h + 3) // 4, (w + 3) // 4))[:h, :w]
    return np.floor(corrected + offset[:, :, None]).astype(np.uint8)


def _infer(job, root, weights, folder, frames, ratio, start, stop, cuts, stats, size, use_batch, previous):
    source, target = folder / "src", folder / "out"
    source.mkdir()
    target.mkdir()
    loaded = False
    last_pair, pair = -1, None
    first_tick = ceil(start * ratio)
    cut_frames = getattr(job, "cut_frames", {})
    for tick in range(first_tick, stop):
        job._boundary()
        left, remainder = divmod(tick * ratio.denominator, ratio.numerator)
        i = left - start
        # A coarse container time base can put a cut on either side of the
        # nominal CFR tick. Pin the first new frame to its measured PTS.
        if left in cut_frames and tick <= cut_frames[left]:
            if tick < cut_frames[left]:
                yield frames[i - 1] if i else previous
            else:
                yield frames[i]
            continue
        if left + 1 in cut_frames:
            yield frames[i + 1] if tick >= cut_frames[left + 1] else frames[i]
            continue
        if not remainder or ceil((left + 1) * ratio) in cuts or frames[i] == frames[i + 1]:
            # This also keeps held animation drawings pixel-identical.
            yield frames[i]
            continue
        if not loaded:
            count = ceil(Fraction(len(frames), ratio.denominator)) * ratio.denominator if use_batch else 2
            for n in range(count):
                job._boundary()
                (source / f"{n:08d}.png").write_bytes(frames[min(n, len(frames) - 1)])
            if use_batch:
                _run(job, root, weights, "-i", source, "-o", target, "-n", str(int(count * ratio)), "-f", "%08d.png")
            loaded = True
        if use_batch:
            result = target / f"{tick - first_tick + 1:08d}.png"
        else:
            result = target / "single.png"
            _run(job, root, weights, "-0", source / "00000000.png", "-1", source / "00000001.png",
                 "-s", format(remainder / ratio.numerator, ".12f"), "-o", result)
        data = _result(result, size)
        result.unlink()
        if stats["pan_strength"]:
            if i != last_pair:
                pair = _slow_pair(png_pixels(frames[i], *size), png_pixels(frames[i + 1], *size))
                last_pair = i
            if pair is not None:
                corrected = _steady_frame(pair, png_pixels(data, *size),
                                              remainder / ratio.numerator, stats["pan_strength"])
                if corrected is not None:
                    data = png_bytes(corrected)
                    stats["cadence_corrected_frames"] += 1
        stats["inferred_frames"] += 1
        yield data


def interpolate(job, tools, frames, work, cuts, stats, *, model="rife425"):
    """Yield exact target ticks. Source ticks and hard-cut holds bypass inference."""
    root = _installed(tools, model)
    weights = _weights(tools, model).resolve()
    plan = job.cfg["picture_plan"]
    size = tuple(plan["source_size"])
    ratio = Fraction(job.rate) / Fraction(str(plan["source_fps"]))
    if ratio <= 1:
        raise InferenceUnavailable("RIFE 需要输出帧率高于原片帧率。")
    total = max(1, round(Fraction(str(job.info["duration"])) * job.rate))
    span, reserve = _batch_shape(size, ratio)
    if shutil.disk_usage(work).free < reserve + 32 * 1024**2:
        raise InferenceUnavailable("临时空间不足，无法运行 RIFE。")
    style = plan.get("style_analysis") or {}
    steady = (style.get("style") == "animation" and ratio >= 3
              and size[0] * size[1] <= 1920 * 1080)
    stats.update(model=weights.name, backend="ncnn-vulkan",
                 weights_sha256=WEIGHTS[model]["flownet.bin"][1],
                 pan_strength=plan.get("pan_strength", 100) if steady else 0,
                 inferred_frames=0, output_frames=0, cadence_corrected_frames=0)
    stream = iter(frames)
    first = next(stream, None)
    if first is None:
        raise InferenceUnavailable("RIFE 没有收到解码帧。")
    start = 0
    previous = first
    while True:
        job._boundary()
        batch = [first, *islice(stream, span or 1)]
        if len(batch) == 1:
            break
        stop = min(total, ceil((start + len(batch) - 1) * ratio))
        with TemporaryDirectory(prefix="rife-", dir=work) as scratch:
            generated = _infer(job, root, weights, Path(scratch).resolve(), batch, ratio, start, stop,
                               cuts, stats, size, bool(span), previous)
            for image in generated:
                stats["output_frames"] += 1
                yield image
        start += len(batch) - 1
        previous, first = batch[-2:]
    if total > ceil((start + 1) * ratio) + 1:
        raise InferenceUnavailable("视频时长大于实际解码帧数，请检查原片时间轴。")
    last_cut = getattr(job, "cut_frames", {}).get(start, 0)
    while stats["output_frames"] < total:
        job._boundary()
        stats["output_frames"] += 1
        yield previous if stats["output_frames"] - 1 < last_cut else first
