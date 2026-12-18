"""Local multi-frame classification and deterministic desktop model selection."""
from __future__ import annotations

from pathlib import Path
import subprocess

STYLE_FILE = Path(__file__).resolve().parent / "tools" / "models" / "style.onnx"
STYLE_SHA256 = "ea8f4497b0e3ee86f43b6a6fd38884e25f960979a1debb5c4e1ee6a22e80d111"
STYLE_LABELS = {"animation": "二维动画", "cg": "三维渲染", "live": "实拍 / 非绘画", "unknown": "混合或未识别"}
SR_NAMES = {"animesr_v2": "AnimeSR v2", "realesrgan_x4plus": "Real-ESRGAN",
            "realesr_animevideo_v3": "AnimeVideo v3", "realesrgan_x4plus_anime": "ESRGAN Anime",
            "realcugan_se": "Real-CUGAN SE", "realcugan_se_conservative": "CUGAN 保守",
            "anime4k_vulkan": "Anime4K", "native": "常规缩放"}
INTERP_NAMES = {"rife425": "RIFE 4.25", "rife46": "RIFE 4.6",
                "rife425_lite": "RIFE 4.25 Lite", "rife426": "RIFE 4.26",
                "mci": "FFmpeg MCI", "none": "无需插帧"}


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
    result = {"style": style, "score": round(float(mean[winner]), 4), "votes": votes,
              "samples": len(scores), "classifier": "deepghs/mobilenetv3_v1.5_dist"}
    # Retain the original five-way evidence without weakening the style gate.
    labels = p.argmax(axis=1)
    if style == "animation":
        for key, column in (("comic", 2), ("illustration", 3)):
            if p[:, column].mean() >= .72 and (labels == column).mean() >= .75:
                result["artwork"] = key
    elif style == "unknown":
        # A 2D/CG split can still support motion interpolation, but does not
        # justify imposing an animation restoration model on every frame.
        graphics = scores[:, 0] + scores[:, 1]
        if (graphics.mean() >= .90 and (graphics >= .80).mean() >= .75
                and {0, 1}.issubset(scores.argmax(1))):
            result["mixed_graphics"] = True
    return result


MOTION_LABELS = {"held": "静帧较多", "gentle": "变化较小", "active": "连续运动", "rapid": "变化较大"}


def _motion_counts(frames, changes=None):
    """Sample frame differences inside a burst. Ignore large jumps and flat frames."""
    import numpy as np
    if len(frames) < 2:
        return 0, 0
    pixels = frames[:, ::4, ::4, :].astype(np.int16)
    difference = np.abs(np.diff(pixels, axis=0)).mean(axis=(1, 2, 3))
    valid = difference < 35
    if changes is not None:
        # Channel differences alone can give a solid colour a high global std.
        textured = pixels.std(axis=(1, 2)).max(axis=1) >= 6
        valid &= textured[:-1] & textured[1:]
        changes.extend(difference[valid].tolist())
    return int(((difference < 1) & valid).sum()), int(valid.sum())


def _motion_profile(changes, groups):
    """Describe typical changes, not optical-flow speed. One scene cannot decide."""
    from statistics import median
    if groups < 2 or len(changes) < 6:
        return {}
    value = median(changes)
    if sum(x < 1 for x in changes) * 2 >= len(changes):
        level = "held"
    else:
        level = "gentle" if value < 3 else "rapid" if value >= 8 else "active"
    return {"motion": level, "median_change": round(value, 2), "motion_groups": groups}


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
        still = pairs = groups = 0
        changes = []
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
                rgb = group[len(group) // 2] if short else group[0]
                if rgb[::4, ::4].std(axis=(0, 1)).max() < 6:
                    continue
                held, valid = _motion_counts(group, changes)
                groups += int(valid > 0)
                still += held
                pairs += valid
                array = rgb.transpose(2, 0, 1)[None].astype(np.float32) / 127.5 - 1
                predictions.append(session.run(["output"], {"input": array})[0][0])
        return dict(consensus(predictions), still_pairs=still, compared_pairs=pairs,
                    **_motion_profile(changes, groups))
    except Exception as exc:
        # Classification is optional on portable installations without ORT.
        return dict(unknown, reason=f"风格识别不可用（{type(exc).__name__}）")


AUTO_RIFE = ("rife425", "rife46")
RIFE_MODELS = (*AUTO_RIFE, "rife425_lite", "rife426")
AUTO_ANIMATION_SR = ("animesr_v2", "realesr_animevideo_v3", "realesrgan_x4plus_anime")
ANIMATION_SR = (*AUTO_ANIMATION_SR, "realcugan_se", "realcugan_se_conservative")
DESKTOP_SR = ("realesrgan_x4plus", *ANIMATION_SR)


def model_inventory(tools=None):
    from animesr_engine import available as has_animesr
    from rife425_engine import available as has_rife
    from video_sr import CUGAN, available as has_ncnn
    tools = Path(tools or Path(__file__).resolve().parent / "tools")
    return {"animesr_v2": has_animesr(tools),
            "realesrgan_x4plus": has_ncnn(tools, "realesrgan_x4plus", 4),
            "realesr_animevideo_v3": all(has_ncnn(tools, "realesr_animevideo_v3", n) for n in (2, 3, 4)),
            "realesrgan_x4plus_anime": has_ncnn(tools, "realesrgan_x4plus_anime"),
            **{model: has_ncnn(tools, model, 2) for model in CUGAN},
            **{model: has_rife(tools, model=model) for model in RIFE_MODELS}}


def _animation_order(plan, analysis, performance):
    """Match the model to the active picture, excluding any canvas padding."""
    level = analysis.get("motion")
    anime, video, drawing = AUTO_ANIMATION_SR
    gentle, grain = "realcugan_se_conservative", "realcugan_se"
    fast = performance == "speed"
    if level not in MOTION_LABELS:
        if fast:
            return (video, anime, drawing), "优先轻量超分"
        return AUTO_ANIMATION_SR, "沿用动画时序模型"

    # A one-pixel difference is possible after rounding the active size to 4:2:0.
    def fits(scale):
        return all(out <= src * scale + 1 for out, src in zip(plan["active_size"], plan["source_size"]))

    if fits(2):
        return (gentle, grain, video, anime, drawing), "两倍内保留笔触"
    if fast:
        return (video, gentle, grain, anime, drawing), "优先轻量超分"
    if level == "held" and analysis.get("artwork") in ("comic", "illustration"):
        return (drawing, video, anime, gentle, grain), "静态图稿逐帧放大"
    if performance == "balanced":
        if fits(3):
            return (video, anime, drawing, gentle, grain), "匹配三倍放大"
        if level == "held":
            return (video, anime, drawing, gentle, grain), "静帧较多，逐帧放大"
    return (anime, video, drawing, gentle, grain), "利用相邻帧恢复线条"


def _interpolation_order(plan, analysis, performance):
    from fractions import Fraction
    level = analysis.get("motion")
    if level not in MOTION_LABELS:
        if performance == "speed":
            return AUTO_RIFE[::-1], "优先轻量插帧"
        return AUTO_RIFE, "常规运动插帧"
    if performance == "speed":
        if level == "rapid" or (level == "active" and
                                Fraction(plan["output_fps"]) >= 3 * Fraction(plan["source_fps"])):
            return ("rife425_lite", "rife46", "rife425", "rife426"), "降低补帧负载"
        return ("rife46", "rife425_lite", "rife425", "rife426"), "优先轻量插帧"
    if performance == "balanced" and level in ("held", "gentle"):
        return ("rife46", "rife425", "rife426", "rife425_lite"), "轻量插帧"
    return ("rife425", "rife426", "rife46", "rife425_lite"), "优先运动细节"


def select_models(plan, sr, interpolation, analysis, installed, *, performance="balanced",
                  strength=100, pan_strength=100):
    """Resolve each auto choice independently. Manual choices never inherit a speed override."""
    from fractions import Fraction
    from video_sr import model_scale
    if interpolation not in ("auto", "mci", *RIFE_MODELS):
        raise ValueError("未知的插帧方式")
    style = analysis.get("style", "unknown")
    motion = plan["method"] == "motion_interpolation"
    if interpolation in RIFE_MODELS and not motion:
        raise ValueError(f"{INTERP_NAMES[interpolation]} 需要提高帧率。请提高目标帧率，或选择自动插帧。")
    for name in (sr if strength else "off", interpolation):
        if name in (*ANIMATION_SR, *RIFE_MODELS) and not installed.get(name):
            title = (SR_NAMES | INTERP_NAMES)[name]
            raise ValueError(f"找不到可用的 {title}，请安装对应模型或改用自动选择。")
    can_upscale = plan["sr_method"] == "realesrgan_x4plus"
    if strength and sr in ANIMATION_SR and not can_upscale:
        raise ValueError(f"{SR_NAMES[sr]} 需要适合放大的 8-bit SDR 片源，最高支持 1080p。")
    notes, reasons = [], {}

    def prefer(kind, recommendation, fallback, names):
        order, reason = recommendation
        chosen = next((key for key in order if installed.get(key)), fallback)
        if chosen == order[0]:
            reasons[kind] = reason
        else:
            notes.append(f"{names[order[0]]} 不可用，使用 {names[chosen]}")
        return chosen

    if can_upscale and sr in ANIMATION_SR:
        plan["sr_method"] = sr
    elif can_upscale and sr == "auto":
        if style == "animation":
            order = _animation_order(plan, analysis, performance)
            plan["sr_method"] = prefer("sr", order, "realesrgan_x4plus", SR_NAMES)
        else:
            reasons["sr"] = "使用通用超分"
    interp = "none"
    if motion:
        if interpolation != "auto":
            interp = interpolation
        elif style in ("animation", "cg") or (style == "unknown" and analysis.get("mixed_graphics")):
            order = _interpolation_order(plan, analysis, performance)
            interp = prefer("interpolation", order, "mci", INTERP_NAMES)
        else:
            interp = "mci"
            reasons["interpolation"] = "常规运动补偿"
    # The standalone SR path already supports a native fallback. A combined
    # RIFE+SR render cannot restart safely if the general SR weights are absent.
    if (sr == "auto" and interp in RIFE_MODELS and plan["sr_method"] == "realesrgan_x4plus"
            and installed.get("realesrgan_x4plus") is False):
        can_upscale = False
        plan.update(sr_method="native", sr_detail="使用高精度缩放")
        reasons.pop("sr", None)
        notes.append("通用超分不可用，保留插帧并使用高精度缩放")
    pan = (interp in RIFE_MODELS and style == "animation"
           and Fraction(plan["output_fps"]) >= 3 * Fraction(plan["source_fps"])
           and plan["source_size"][0] * plan["source_size"][1] <= 1920 * 1080)
    plan.update(interpolation=interp, interpolation_preference=interpolation, sr_preference=sr,
                style_analysis=analysis, model_notes=notes, auto_reasons=reasons, performance=performance,
                sr_strength=strength if can_upscale else 0, pan_strength=pan_strength if pan else 0,
                pan_available=pan)
    if can_upscale:
        scale = plan["model_scale"] = model_scale(plan, performance)
        plan["sr_detail"] = f"{SR_NAMES[plan['sr_method']]} · {scale} 倍推理 · 强度 {strength}%"
    if can_upscale or interp in RIFE_MODELS:
        plan["detail"] = f"{INTERP_NAMES[interp]} · {plan['sr_detail']}"
