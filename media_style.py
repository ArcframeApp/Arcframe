"""Local multi-frame classification and deterministic desktop model selection."""
from __future__ import annotations

from pathlib import Path
import subprocess

STYLE_FILE = Path(__file__).resolve().parent / "tools" / "models" / "style.onnx"
STYLE_SHA256 = "ea8f4497b0e3ee86f43b6a6fd38884e25f960979a1debb5c4e1ee6a22e80d111"
STYLE_LABELS = {"animation": "二维动画", "cg": "三维渲染", "live": "实拍 / 非绘画", "unknown": "混合或未识别"}
SR_NAMES = {"animesr_v2": "AnimeSR v2", "realesrgan_x4plus": "Real-ESRGAN",
            "anime4k_vulkan": "Anime4K", "native": "常规缩放"}
INTERP_NAMES = {"rife425": "RIFE 4.25", "mci": "FFmpeg MCI", "none": "无需插帧"}


def consensus(predictions):
    """Use the model's five classes, grouping animation, comics and illustrations."""
    import numpy as np
    if len(predictions) < 3:
        return {"style": "unknown", "samples": len(predictions), "reason": "可用样本不足"}
    p = np.asarray(predictions)
    scores = np.stack((p[:, 1:4].sum(axis=1), p[:, 0], p[:, 4]), axis=1)
    mean = scores.mean(axis=0)
    winner = int(mean.argmax())
    votes = int((scores.argmax(axis=1) == winner).sum())
    style = ("animation", "cg", "live")[winner]
    if float(mean[winner]) < .72 or votes < len(scores) * .75:
        style = "unknown"
    return {"style": style, "score": round(float(mean[winner]), 4), "votes": votes,
            "samples": len(scores), "classifier": "deepghs/mobilenetv3_v1.5_dist"}


def _motion_counts(frames):
    """Compare adjacent frames within one burst, never across sparse seeks."""
    import numpy as np
    if len(frames) < 2:
        return 0, 0
    # Aim for repeated drawings / near-stills, not an estimate of optical flow.
    pixels = frames[:, ::4, ::4, :].astype(np.int16)
    difference = np.abs(np.diff(pixels, axis=0)).mean(axis=(1, 2, 3))
    return int((difference < 1.0).sum()), int((difference < 35).sum())


def classify_video(video, info, ffmpeg, cancel, model=None):
    """Sample at most five points off the UI thread. Never upload media or fetch weights."""
    model = Path(model or STYLE_FILE)
    unknown = {"style": "unknown", "samples": 0}
    if not model.is_file():
        return dict(unknown, reason="未安装风格识别模型")
    duration = float(info.get("duration") or 0)
    if duration <= 0 or not isinstance(ffmpeg, (str, Path)):
        return dict(unknown, reason="缺少有效片长")
    try:
        import numpy as np
        import onnxruntime as ort
        from video_sr import sha256_file
        if sha256_file(model) != STYLE_SHA256:
            return dict(unknown, reason="识别模型校验失败")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        session = ort.InferenceSession(str(model), sess_options=opts, providers=["CPUExecutionProvider"])
        predictions = []
        # Decode short previews once. Sparse seeks avoid scanning a feature-length file.
        short = duration <= 10
        total = max(1, int(info.get("total_frames") or round(duration * float(info.get("fps") or 24))))
        count = min(5, total)
        burst = min(6, total // count)
        still = pairs = 0
        # Decode the same five regions for both checks. Only one image per
        # region is classified. The others reveal held frames within each shot.
        filters = "scale=384:384:flags=bicubic"
        if short:
            starts = [min(total - burst, max(0, int((i + .5) * total / count - burst / 2)))
                      for i in range(count)]
            select = "+".join(f"between(n,{n},{n + burst - 1})" for n in starts)
            filters = f"select='{select}'," + filters
        for fraction in ((0,) if short else (.1, .3, .5, .7, .9)):
            if cancel.is_set():
                return unknown
            cmd = [ffmpeg, "-nostdin", "-v", "error", "-ss", f"{duration * fraction:.6f}",
                   "-threads", "2", "-i", str(video), "-map", f"0:{info['stream']['index']}",
                   "-frames:v", str(burst * (count if short else 1)), "-fps_mode", "passthrough",
                   "-an", "-vf", filters, "-pix_fmt", "rgb24",
                   "-threads", "1", "-f", "rawvideo", "pipe:1"]
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                for _ in range(60):
                    try:
                        data, _ = proc.communicate(timeout=.2)
                        break
                    except subprocess.TimeoutExpired:
                        if cancel.is_set():
                            proc.kill()
                            proc.communicate()
                            return unknown
                else:
                    proc.kill()
                    proc.communicate()
                    break
            if proc.returncode or not data or len(data) % (384 * 384 * 3):
                continue
            frames = np.frombuffer(data, np.uint8).reshape(-1, 384, 384, 3)
            for i in range(0, len(frames), burst):
                group = frames[i:i + burst]
                held, valid = _motion_counts(group)
                still += held
                pairs += valid
                rgb = group[len(group) // 2] if short else group[0]
                if rgb.std() < 6:
                    continue
                array = rgb.transpose(2, 0, 1)[None].astype(np.float32) / 127.5 - 1
                predictions.append(session.run(["output"], {"input": array})[0][0])
        return dict(consensus(predictions), still_pairs=still, compared_pairs=pairs)
    except Exception as exc:
        # Classification is optional on portable installations without ORT.
        return dict(unknown, reason=f"风格识别不可用（{type(exc).__name__}）")


def model_inventory(tools=None):
    from animesr_engine import available as has_animesr
    from rife425_engine import available as has_rife
    tools = Path(tools or Path(__file__).resolve().parent / "tools")
    return {"animesr_v2": has_animesr(tools), "rife425": has_rife(tools)}


def select_models(plan, sr, interpolation, analysis, installed):
    """Manual choices are independent. An unavailable explicit engine is an error."""
    if interpolation not in ("auto", "mci", "rife425"):
        raise ValueError("未知的插帧方式")
    style = analysis.get("style", "unknown")
    motion = plan["method"] == "motion_interpolation"
    if interpolation == "rife425" and not motion:
        raise ValueError("RIFE 4.25 需要提高帧率。请提高目标帧率，或选择自动插帧。")
    for name in (sr, interpolation):
        if name in ("animesr_v2", "rife425") and not installed.get(name):
            title = (SR_NAMES | INTERP_NAMES)[name]
            raise ValueError(f"找不到可用的 {title}，请安装对应模型或改用自动选择。")
    can_upscale = plan["sr_method"] == "realesrgan_x4plus"
    if sr == "animesr_v2" and not can_upscale:
        raise ValueError("AnimeSR v2 需要适合放大的 8-bit SDR 片源，最高支持 1080p。")
    reasons = []
    if sr == "animesr_v2" or (sr == "auto" and can_upscale and style == "animation"
                              and installed.get("animesr_v2")):
        plan["sr_method"] = "animesr_v2"
        plan["sr_detail"] = "AnimeSR v2 结合相邻帧进行 4 倍动画超分"
    elif sr == "auto" and style == "animation" and can_upscale:
        reasons.append("AnimeSR v2 未安装，使用通用超分")
    interp = "none"
    if motion:
        prefer_rife = style in ("animation", "cg")
        if interpolation == "auto" and prefer_rife and not installed.get("rife425"):
            reasons.append("RIFE 4.25 未安装，使用 MCI")
        interp = "rife425" if (interpolation == "rife425" or
                (interpolation == "auto" and prefer_rife and installed.get("rife425"))) else "mci"
    plan.update(interpolation=interp, interpolation_preference=interpolation, sr_preference=sr,
                style_analysis=analysis, model_notes=reasons)
    if interp == "rife425" or plan["sr_method"] == "animesr_v2":
        plan["detail"] = f"{INTERP_NAMES[interp]} · {plan['sr_detail']}"
