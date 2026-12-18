"""Stream SDR frames through independently selected interpolation and SR engines."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from math import ceil
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading

from consumer_picture import cadence_filter
from media_style import RIFE_MODELS


MODEL = "realesrgan-x4plus"
NCNN_MODELS = {
    "realesrgan_x4plus": MODEL,
    "realesr_animevideo_v3": "realesr-animevideov3",
    "realesrgan_x4plus_anime": "realesrgan-x4plus-anime",
}
# Real-CUGAN Windows 20220728. -n 0 preserves noise, -n -1 selects conservative.
CUGAN = {
    "realcugan_se": ("0", "models-se/up2x-no-denoise"),
    "realcugan_se_conservative": ("-1", "models-se/up2x-conservative"),
}
CUGAN_FILES = {
    "realcugan-ncnn-vulkan.exe": "af5a36b124c993c77d0e69e42f640cdc108060874ed060d34ceef66d52c77a9d",
    "vcomp140.dll": "54fe6b087528b33c2969143d811eb62f1bd49071d37de9db0745fc079764d698",
    "models-se/up2x-no-denoise.bin": "7f135a712830b16678cb8247b9517308c5f3858fca9b10e1c3ad5ef6e261de0c",
    "models-se/up2x-conservative.bin": "91c72c136e7ff8556323d4449c5ceeff22d9829bf8463a01137cadb8d59b84a0",
    "models-se/up2x-no-denoise.param": "91efac7489bf249f092faa3764e3a3d1d31ef290051e39f2afd2138c98ccce30",
    "models-se/up2x-conservative.param": "91efac7489bf249f092faa3764e3a3d1d31ef290051e39f2afd2138c98ccce30",
}
WEIGHTS = {
    "realesr-animevideov3-x2.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "realesr-animevideov3-x2.param": "b88ff4f00ebf019a7fdac17fdd45a7fd3665d37509efc5baf2e4da2e24420a04",
    "realesr-animevideov3-x3.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "realesr-animevideov3-x3.param": "d1a5755008791d09b57e3425fc9dd0bd26b00fdf79c606210bc0e693f8230881",
    "realesr-animevideov3-x4.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "realesr-animevideov3-x4.param": "850a248e7c14c27e5bd8cf7265113a9441036a7db63963bb8aa5169d788a435e",
    "realesrgan-x4plus-anime.bin": "fe01c269cfd10cdef8e018ab66ebe750cf79c7af4d1f9c16c737e1295229bacc",
    "realesrgan-x4plus-anime.param": "2b8fb6e0ae4d2d85704ca08c119a2f5ea40add4f2ecd512eb7f4cd44b6127ed4",
    "realesrgan-x4plus.bin": "713ee713b0353afaa27976f0563a64a5043bd70b9bd8936c2e26e25ebcdbcddf",
    "realesrgan-x4plus.param": "35330ececcea33b6c397a72548e788d5d53becee4734c50b7fada36e89f10a86",
}
WIN_ENGINE_HASH = "07e49f7cbb4ede01ae4dd4c399d3a7e5846e3d2085c3128eff881e55cb7b1a0c"
PNG = b"\x89PNG\r\n\x1a\n"


class InferenceUnavailable(RuntimeError):
    """The official model or runtime could not produce usable frames."""


def sha256_file(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def model_scale(plan, performance="balanced"):
    """Select a native model scale before the final aspect-aware delivery resize."""
    if performance not in ("speed", "balanced", "quality"):
        raise ValueError("未知的性能选项")
    sr = plan.get("sr_method")
    if sr == "native":
        return 1
    if sr in CUGAN:
        return 2
    if sr != "realesr_animevideo_v3" or performance == "quality":
        return 4
    if performance == "speed":
        return 2
    target = plan.get("active_size") or plan["output_size"]
    ratio = max(out / src for out, src in zip(target, plan["source_size"]))
    return min(4, max(2, ceil(ratio)))


def _weights_name(sr, scale):
    if sr in CUGAN:
        if scale != 2:
            raise InferenceUnavailable("Real-CUGAN SE 仅支持 2 倍推理")
        return CUGAN[sr][1]
    if sr == "realesr_animevideo_v3" and scale in (2, 3, 4):
        return f"{NCNN_MODELS[sr]}-x{scale}"
    if sr in NCNN_MODELS and scale == 4:
        return NCNN_MODELS[sr]
    raise InferenceUnavailable("不支持的 Real-ESRGAN 模型或倍率")


@lru_cache(maxsize=32)
def _cached_hash(path, mtime_ns, size):
    return sha256_file(path)


def available(tools, sr="realesrgan_x4plus", scale=4):
    """Cache UI availability only. Recheck all hashes on the actual render."""
    def digest(path):
        stat = path.stat()
        return _cached_hash(path, stat.st_mtime_ns, stat.st_size)

    try:
        installed_engine(tools, sr, scale, _digest=digest)
        return True
    except InferenceUnavailable:
        return False


def installed_engine(tools, sr="realesrgan_x4plus", scale=4, *, _digest=sha256_file):
    tools = Path(tools)
    stem = _weights_name(sr, scale)
    if sr in CUGAN:
        root = tools / "realcugan"
        if os.name != "nt":
            raise InferenceUnavailable("当前 Real-CUGAN SE 推理程序需要 Windows")
        try:
            for name in ("realcugan-ncnn-vulkan.exe", "vcomp140.dll", stem + ".param", stem + ".bin"):
                if _digest(root / name) != CUGAN_FILES[name]:
                    raise InferenceUnavailable(f"Real-CUGAN SE 文件校验失败：{name}")
        except OSError as exc:
            raise InferenceUnavailable("Real-CUGAN SE 模型文件缺失或无法读取") from exc
        return root / "realcugan-ncnn-vulkan.exe", root / "models-se"
    binary = tools / ("realesrgan-ncnn-vulkan.exe" if os.name == "nt" else "realesrgan-ncnn-vulkan")
    models = tools / "models"
    try:
        if not binary.is_file():
            raise InferenceUnavailable("未安装 Real-ESRGAN 推理程序")
        if os.name == "nt" and _digest(binary) != WIN_ENGINE_HASH:
            raise InferenceUnavailable("Real-ESRGAN 运行程序校验失败")
        for name in (stem + ".bin", stem + ".param"):
            if _digest(models / name) != WEIGHTS[name]:
                raise InferenceUnavailable(f"{name} 模型校验失败")
    except OSError as exc:
        raise InferenceUnavailable(f"{stem} 模型文件缺失或无法读取") from exc
    return binary, models


def source_filter(info, plan, rate, *, lock_cuts=False):
    """Convert the selected SDR frames to full-range sRGB for the trained model."""
    stream = info["stream"]
    pri = stream.get("color_primaries")
    pri = pri if pri in ("bt709", "smpte170m", "bt470bg", "smpte432", "smpte431") else "bt709"
    trc = stream.get("color_transfer")
    trc = trc if trc in ("bt709", "iec61966-2-1", "smpte170m") else "bt709"
    matrix = stream.get("color_space")
    matrix = matrix if matrix in ("bt709", "smpte170m", "bt470bg") else "bt709"
    rng = "full" if stream.get("color_range") == "pc" or stream.get("pix_fmt", "").startswith("yuvj") else "limited"
    # zimg requires an even canvas for subsampled chroma. Expand chroma on
    # odd-sized SDR inputs while preserving every luma sample and pixel.
    chroma = "format=yuv444p," if info["width"] % 2 or info["height"] % 2 else ""
    # RIFE needs the untouched source timeline, never FFmpeg's synthetic frames.
    cadence = ("" if plan.get("interpolation") in RIFE_MODELS else
               cadence_filter(plan, rate, info["duration"], lock_cuts=lock_cuts))
    return ("setpts=PTS-STARTPTS," + cadence + chroma +
            f"zscale=pin={pri}:tin={trc}:min={matrix}:rin={rng}:p=bt709:t=iec61966-2-1:m=gbr:r=full:npl=100,"
            "format=gbrp,format=rgb24")


def png_pixels(data, width, height):
    import numpy as np
    from PyQt5.QtGui import QImage

    image = QImage.fromData(data, "PNG")
    if image.isNull() or (image.width(), image.height()) != (width, height):
        raise InferenceUnavailable("收到损坏的图像或尺寸不一致的输入帧")
    image = image.convertToFormat(QImage.Format_RGB888)
    buf = image.constBits().asstring(image.byteCount())
    return np.frombuffer(buf, np.uint8).reshape(height, -1)[:, :width*3].reshape(height, width, 3)


def _mix(image, source, strength):
    """Blend only the matching post-interpolation sRGB frame, before the HDR step."""
    from PyQt5.QtGui import QImage, QPainter

    if image.isNull() or source.isNull():
        raise InferenceUnavailable("无法读取超分混合帧")
    if image.format() == QImage.Format_Indexed8:
        image = image.convertToFormat(QImage.Format_RGB32)
    # Let Qt resample and composite directly into the result. No full-size
    # float buffers, frame queue, or extra model inference for repeats.
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setOpacity((100 - strength) / 100)
        painter.drawImage(image.rect(), source)
    finally:
        painter.end()
    return image


def _encode_image(image, raw):
    from PyQt5.QtCore import QBuffer, QIODevice
    from PyQt5.QtGui import QImage

    if raw:
        image = image.convertToFormat(QImage.Format_RGB888)
        packed = image.constBits().asstring(image.byteCount())
        row = image.width() * 3
        stride = image.bytesPerLine()
        if row == stride:
            return packed
        # QImage aligns scanlines to 4 bytes. FFmpeg's RGB24 has no padding.
        return b"".join(packed[i:i + row] for i in range(0, len(packed), stride))

    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not image.save(buf, "PNG", 95):
        raise InferenceUnavailable("无法编码推理输出帧")
    return bytes(buf.data())


def png_bytes(rgb, *, original=None, strength=100, raw=False):
    from PyQt5.QtGui import QImage

    def image_of(pixels):
        height, width = pixels.shape[:2]
        return QImage(pixels.data, width, height, width * 3, QImage.Format_RGB888)

    image = image_of(rgb)
    if original is not None:
        image = _mix(image, image_of(original), strength)
    return _encode_image(image, raw)


def _frames(stream, size):
    """Split image2pipe losslessly. Bound memory and check every frame's dimensions."""
    limit = size[0] * size[1] * 4 + 65536
    while sign := stream.read(8):
        if sign != PNG:
            raise ValueError("解码器输出了无效的 PNG 帧")
        out = bytearray(sign)
        while True:
            head = stream.read(8)
            if len(head) != 8:
                raise ValueError("视频解码帧提前结束")
            length, kind = struct.unpack(">I4s", head)
            if len(out) + length + 12 > limit:
                raise ValueError("视频解码帧超出预期范围")
            body = stream.read(length + 4)
            if len(body) != length + 4:
                raise ValueError("视频解码帧不完整")
            if kind == b"IHDR" and struct.unpack(">II", body[:8]) != tuple(size):
                raise ValueError("视频解码后的尺寸与源方向不一致")
            out.extend(head)
            out.extend(body)
            if kind == b"IEND":
                yield bytes(out)
                break


def write_png_frame(stream, path, size):
    image = next(_frames(stream, size), None)
    if image is not None:
        path.write_bytes(image)
        return hashlib.sha256(image).digest()
    return None


def _check_sr_frame(path, size):
    try:
        with path.open("rb") as stream:
            header = stream.read(24)
        if header[:8] == PNG and header[12:16] == b"IHDR" and struct.unpack(">II", header[16:24]) == size:
            return
    except OSError:
        pass
    raise InferenceUnavailable("模型输出缺失或尺寸与所选倍率不符")


def _failure(path, name):
    with path.open("rb") as err:
        err.seek(max(0, err.seek(0, 2) - 1500))
        tail = err.read().decode("utf-8", "replace")
    return RuntimeError(name + "失败：" + tail)


@contextmanager
def _codec(cmd, directory, name, job, reading):
    log = directory / (name + ".log")
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with log.open("wb") as err:
        process = subprocess.Popen(list(map(str, cmd)), cwd=job.job_dir, stderr=err,
                                   stdin=subprocess.DEVNULL if reading else subprocess.PIPE,
                                   stdout=subprocess.PIPE if reading else subprocess.DEVNULL, **hidden)
        # A cancelled job must also break blocking pipe reads/writes.
        finished = threading.Event()
        def watch():
            while not finished.wait(.2):
                if job._cancel.is_set():
                    if process.poll() is None:
                        process.terminate()
                    return
        guard = threading.Thread(target=watch, daemon=True)
        guard.start()
        pipe = process.stdout if reading else process.stdin
        try:
            yield pipe
            pipe.close()
            if process.wait():
                raise _failure(log, name)
        except (BrokenPipeError, OSError):
            job._boundary()
            if process.poll() not in (None, 0):
                raise _failure(log, name)
            raise
        finally:
            finished.set()
            guard.join(timeout=1)
            if process.poll() is None:
                process.kill()
                process.wait()
            try:
                pipe.close()
            except BrokenPipeError:
                pass


def _real_frames(job, tools, frames, folder, stats, *, sr, scale, strength, performance, raw_mix=False):
    """Bound the original Real-ESRGAN batch cache to about 512 MiB on disk."""
    from pipeline import PipelineError, PipelineCancelled
    binary, models = installed_engine(tools, sr, scale)
    stem = _weights_name(sr, scale)
    model = sr if sr in CUGAN else NCNN_MODELS[sr]
    selector = CUGAN[sr][0] if sr in CUGAN else model
    weights = CUGAN_FILES if sr in CUGAN else WEIGHTS
    threads = "2:1:2" if performance == "speed" else "1:1:1"
    size = tuple(job.cfg["picture_plan"]["source_size"])
    scaled = tuple(scale * dim for dim in size)
    worst_frame = 4 * (size[0] * size[1] + scaled[0] * scaled[1]) + 131072
    batch = min(16, max(1, (512 * 1024**2) // worst_frame))
    if shutil.disk_usage(job.job_dir).free < worst_frame * batch + 32 * 1024**2:
        raise InferenceUnavailable("临时空间不足以处理一批 AI 画面")
    inputs, outputs = folder / "input", folder / "output"
    inputs.mkdir()
    outputs.mkdir()
    last_key, last_image = None, None
    inferred = 0
    while True:
        files = {}
        order = []
        for i in range(batch):
            job._boundary()
            data = next(frames, None)
            if data is None:
                break
            key = hashlib.sha256(data).digest()
            if key not in files and key != last_key:
                path = inputs / f"{i:04}.png"
                path.write_bytes(data)
                files[key] = outputs / path.name
            order.append(key)
        if not order:
            break
        if files:
            try:
                job._run([binary, "-i", inputs, "-o", outputs, "-m", models, "-n", selector,
                          "-s", str(scale), "-t", "128" if sr in CUGAN else "256", "-j", threads, "-f", "png"])
            except PipelineCancelled:
                raise
            except (OSError, PipelineError) as exc:
                raise InferenceUnavailable(f"本机 Vulkan 引擎未能完成 {model} {scale} 倍推理") from exc
            for image in files.values():
                _check_sr_frame(image, scaled)
        # Reuse held drawings across batches. Mixed frames already exist in
        # memory, so avoid recompressing and rewriting them to the scratch disk.
        previous_key, data = last_key, last_image
        for key in order:
            job._boundary()
            if key == last_key:
                data = last_image
            elif key != previous_key:
                image = files[key]
                if strength < 100:
                    from PyQt5.QtGui import QImage
                    mixed = _mix(QImage(str(image)), QImage(str(inputs / image.name)), strength)
                    data = _encode_image(mixed, raw_mix)
                    del mixed
                else:
                    data = image.read_bytes()
            previous_key = key
            yield data
        last_key, last_image = previous_key, data
        inferred += len(files)
        for path in (*inputs.glob("*.png"), *outputs.glob("*.png")):
            path.unlink()
    stats.update(model=model, inferred_frames=inferred, threads=threads,
                 weights_sha256=weights[stem + ".bin"], param_sha256=weights[stem + ".param"])


def render(job, ffmpeg, tools, encoder_options, *, strength=100, performance="balanced"):
    """One decoder, optional neural interpolation, optional SR, one HLG timeline."""
    from media_style import INTERP_NAMES, SR_NAMES

    if not isinstance(strength, int) or not 0 <= strength <= 100:
        raise ValueError("超分强度必须为 0 到 100 的整数")
    plan = job.cfg["picture_plan"]
    size = tuple(plan["source_size"])
    cuts = getattr(job, "cut_ticks", set())
    rife = plan.get("interpolation") in RIFE_MODELS
    sr = plan.get("sr_method", "realesrgan_x4plus")
    if sr == "anime4k_vulkan":  # CLI fallback after Anime4K profile failure
        sr = "realesrgan_x4plus"
    use_sr = sr != "native" and strength > 0
    scale = model_scale(plan, performance) if use_sr else 1
    scaled = tuple(scale * x for x in size)
    decoder = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", job.cfg["video"],
               "-map", f"0:{job.info['stream']['index']}", "-an", "-sn", "-dn", "-vf",
               source_filter(job.info, plan, job.rate, lock_cuts=bool(cuts)),
               "-fps_mode", "passthrough", "-c:v", "png",
               "-compression_level", "1", "-threads", "1", "-f", "image2pipe", "pipe:1"]
    planar = use_sr and sr == "animesr_v2" and strength == 100
    raw_mix = use_sr and strength < 100
    pixel_format = "gbrp" if planar else "rgb24" if raw_mix else "png"
    pipe_format = (["-f", "rawvideo", "-pixel_format", pixel_format, "-video_size", f"{scaled[0]}x{scaled[1]}"]
                   if planar or raw_mix else ["-f", "image2pipe", "-c:v", "png"])
    encoder = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-y", "-framerate", str(job.rate),
               *pipe_format, "-i", "pipe:0", "-map", "0:v:0",
               "-vf", job._native_filters(sr_rgb=True), *encoder_options]
    processed = 0
    estimated = max(1, round(job.info["duration"] * job.rate))
    report_frame = getattr(job, "render_progress", None)
    stats, motion_stats = {"encoder_input": pixel_format}, {}
    with tempfile.TemporaryDirectory(prefix="sr-", dir=job.job_dir) as tmp:
        folder = Path(tmp)
        with _codec(decoder, folder, "视频解码", job, True) as source, _codec(encoder, folder, "视频编码", job, False) as sink:
            frames = _frames(source, size)
            if rife:
                from rife425_engine import interpolate
                frames = interpolate(job, tools, frames, folder, cuts, motion_stats, model=plan["interpolation"])
            if use_sr and sr == "animesr_v2":
                from animesr_engine import upscale
                frames = upscale(job, tools, frames, folder, cuts, stats, strength=strength,
                                 planar=planar, raw_mix=raw_mix)
            elif use_sr:
                frames = _real_frames(job, tools, frames, folder, stats, sr=sr, scale=scale,
                                      strength=strength, performance=performance, raw_mix=raw_mix)
            try:
                for image in frames:
                    job._boundary()
                    if planar or raw_mix:
                        if len(image) != scaled[0] * scaled[1] * 3:
                            raise InferenceUnavailable("模型输出帧长度不符")
                    elif image[:8] != PNG or struct.unpack(">II", image[16:24]) != scaled:
                        raise InferenceUnavailable("模型输出帧尺寸不符")
                    sink.write(image)
                    processed += 1
                    if report_frame:
                        report_frame(processed, estimated)
                    job.progress(min(68, 5 + 63 * processed / estimated))
            finally:
                frames.close()
    if not processed:
        raise InferenceUnavailable("模型没有生成有效画面")
    if rife:
        job.manifest["video_interpolation"] = dict(motion_stats, applied=True, encoded_frames=processed)
    if not use_sr:
        motion = INTERP_NAMES[plan["interpolation"]] + " 插帧，" if rife else ""
        return {"applied": False, "encoded_frames": processed, "strength": 0, "performance": performance,
                "detail": motion + "未使用超分模型"}
    name = SR_NAMES[sr]
    stats.update(applied=True, model_scale=scale, encoded_frames=processed, source_size=list(size),
                 strength=strength, performance=performance,
                 model_output_size=list(scaled), output_size=plan["output_size"],
                 model_input="full-range sRGB", cadence_before_inference=plan["method"],
                 reused_frames=processed - stats.get("inferred_frames", processed),
                 detail=f"{name} 实际完成 {scale} 倍超分至 {scaled[0]}×{scaled[1]}，强度 {strength}%，"
                        f"输出画布 {plan['output_size'][0]}×{plan['output_size'][1]}")
    return stats
