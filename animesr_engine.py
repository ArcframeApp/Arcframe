"""AnimeSR v2: recurrent 4× restoration using a three-frame window per shot."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

import numpy as np

from video_sr import InferenceUnavailable, png_bytes as _png, png_pixels, sha256_file


MODEL = "AnimeSR_v2"
SHA256 = "0dc81b8f748838d6627fef0e89ea145d6ade398b3b624af4acdc39434b2181e5"
# Keep the largest fused activations bounded on laptop GPUs. Each tile sees
# neighboring pixels and recurrent context from the full preceding frame.
TILE = (320, 512)
HALO = 32


def _path(tools):
    override = os.getenv("DOLBY_ANIMESR_MODEL")
    return Path(override) if override else Path(tools) / "models" / (MODEL + ".onnx")


@lru_cache(maxsize=4)
def _verified(path, mtime_ns, size):
    return sha256_file(path) == SHA256


@lru_cache(maxsize=1)
def runtime():
    """On Windows, call before importing Qt to avoid conflicting DLLs."""
    try:
        import onnxruntime as ort
        return ort if ort.get_available_providers() else None
    except (ImportError, OSError, RuntimeError, AttributeError):
        return None


def available(tools):
    """Verify both the model fingerprint and a loadable runtime without opening a session."""
    path = _path(tools)
    try:
        stat = path.stat()
        return _verified(path, stat.st_mtime_ns, stat.st_size) and runtime() is not None
    except OSError:
        return False


def _session(path, height, width):
    ort = runtime()
    opts = ort.SessionOptions()
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.intra_op_num_threads = min(6, os.cpu_count() or 1)
    for key, value in (("h", height), ("w", width), ("h4", 4*height), ("w4", 4*width)):
        opts.add_free_dimension_override_by_name(key, value)
    supported = ort.get_available_providers()
    providers = [ep for ep in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider")
                 if ep in supported]
    return ort.InferenceSession(str(path), sess_options=opts, providers=providers)


def _tiles(length, span):
    """Yield (input origin, output start, output end), all in source pixels."""
    start = 0
    while start < length:
        origin = min(max(start - HALO, 0), length - span)
        end = length if origin + span == length else origin + span - HALO
        yield origin, start, end
        start = end


def _read(data, width, height):
    rgb = png_pixels(data, width, height)
    # The two strided convolutions require a four-pixel grid. Preserve odd
    # edges by extending the picture and cropping only the generated padding.
    if width % 4 or height % 4:
        rgb = np.pad(rgb, ((0, -height % 4), (0, -width % 4), (0, 0)), mode="edge")
    return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], np.float32) / 255


def _step(session, window, previous, state, tile, boundary, buffers=None):
    """Store the unrounded floating-point output and hidden state across calls."""
    h, w = state.shape[-2:]
    th, tw = tile
    feedback, hidden = buffers if buffers is not None else (np.empty_like(previous), np.empty_like(state))
    for oy, sy, ey in _tiles(h, th):
        for ox, sx, ex in _tiles(w, tw):
            boundary()
            region = np.s_[:, :, oy:oy+th, ox:ox+tw]
            data = {"frames": np.concatenate([x[region] for x in window], axis=1),
                    "feedback": previous[:, :, 4*oy:4*(oy+th), 4*ox:4*(ox+tw)],
                    "state": state[region]}
            try:
                sr, features = session.run(None, data)
            except Exception as exc:
                raise InferenceUnavailable(f"AnimeSR v2 推理失败：{exc}") from exc
            hidden[:, :, sy:ey, sx:ex] = features[:, :, sy-oy:ey-oy, sx-ox:ex-ox]
            feedback[:, :, 4*sy:4*ey, 4*sx:4*ex] = sr[:, :, 4*(sy-oy):4*(ey-oy), 4*(sx-ox):4*(ex-ox)]
    return feedback, hidden


def _planes(feedback, height, width):
    """Quantize in small strips, without modifying floating-point recurrent state."""
    out = np.empty((3, height, width), dtype=np.uint8)
    buf = np.empty((min(64, height), width), dtype=np.float32)
    # FFmpeg's native gbrp plane order. Never round earlier in the network.
    for plane, channel in zip(out, (1, 2, 0)):
        for y in range(0, height, 64):
            band = plane[y:y+64]
            values = buf[:len(band)]
            np.clip(feedback[0, channel, y:y+len(band), :width], 0, 1, out=values)
            np.multiply(values, 255, out=values)
            np.rint(values, out=band, casting="unsafe")
    return memoryview(out).cast("B")


def upscale(job, tools, frames, work, cuts, stats, *, strength=100, planar=False, raw_mix=False):
    """Keep the PNG API for clients. Stream native GBR planes to the encoder at full strength."""
    if planar and strength != 100:
        raise ValueError("部分强度需要先按原片混合")
    path = _path(tools)
    if runtime() is None:
        raise InferenceUnavailable("无法加载 ONNX Runtime，请检查运行环境或重新解压便携包")
    if not available(tools):
        raise InferenceUnavailable("AnimeSR v2 模型缺失或校验未通过，请安装 tools/models/AnimeSR_v2.onnx")
    width, height = job.cfg["picture_plan"]["source_size"]
    h, w = height + (-height % 4), width + (-width % 4)
    tile = min(h, TILE[0]), min(w, TILE[1])
    job._boundary()
    try:
        session = _session(path, *tile)
    except Exception as exc:
        raise InferenceUnavailable(f"无法加载 AnimeSR v2，请检查 ONNX Runtime 与显卡驱动：{exc}") from exc
    stats.update(model=MODEL, model_scale=4, weights_sha256=SHA256,
                 provider=session.get_providers()[0], inferred_frames=0, scene_resets=0,
                 model_output_size=[width*4, height*4], model_input="full-range sRGB")
    stream = (_read(data, width, height) for data in frames)
    current = next(stream, None)
    if current is None:
        raise InferenceUnavailable("没有可供 AnimeSR v2 超分的画面")
    previous = current
    i = 0
    buffers = None
    while current is not None:
        job._boundary()
        following = next(stream, None)
        if i == 0 or i in cuts:
            previous = current
            if i:
                feedback.fill(0)
                state.fill(0)
                stats["scene_resets"] += 1
            else:
                feedback = np.zeros((1, 3, 4*h, 4*w), np.float32)
                state = np.zeros((1, 64, h, w), np.float32)
        # Do not leak the next shot through the forward-looking third channel.
        future = current if following is None or i + 1 in cuts else following
        next_state = _step(session, (previous, current, future), feedback, state, tile, job._boundary, buffers)
        buffers = feedback, state
        feedback, state = next_state
        job._boundary()
        i += 1
        stats.update(applied=True, inferred_frames=i)
        if planar:
            yield _planes(feedback, height * 4, width * 4)
            previous, current = current, following
            continue
        view = feedback[0, :, :height*4, :width*4].transpose(1, 2, 0)
        rgb = np.ascontiguousarray(np.rint(np.clip(view, 0, 1) * 255), dtype=np.uint8)
        # Mix the matching source only at export, never into temporal feedback.
        original = None
        if strength < 100:
            unpadded = current[0, :, :height, :width].transpose(1, 2, 0)
            original = np.ascontiguousarray(np.rint(unpadded * 255), dtype=np.uint8)
        yield _png(rgb, original=original, strength=strength, raw=raw_mix)
        previous, current = current, following
