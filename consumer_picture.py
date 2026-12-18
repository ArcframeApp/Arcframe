"""Plan desktop exports, CLI masters and one-click Bilibili submissions."""
from fractions import Fraction
from math import ceil
from pathlib import Path

from quality import assess_bilibili


RESOLUTIONS = {"8k": (7680, 4320), "4k": (3840, 2160), "1440p": (2560, 1440),
               "1080p": (1920, 1080), "720p": (1280, 720)}
MAX_DV_PIXEL_RATE = 7680 * 4320 * 120


def supports_8k_dolby_level(stream, width, height, rate):
    """Check the declared DV level's decoded width and pixels/second limits."""
    # Dolby Vision Profiles and Levels, Table 1 (level IDs 1 through 13).
    limits = ((1280, 22118400), (1280, 27648000), (1920, 49766400),
              (2560, 62208000), (3840, 124416000), (3840, 199065600),
              (3840, 248832000), (3840, 398131200), (3840, 497664000),
              (3840, 995328000), (7680, 995328000), (7680, 1990656000),
              (7680, MAX_DV_PIXEL_RATE))
    record = next((d for d in stream.get("side_data_list", [])
                   if d.get("side_data_type") == "DOVI configuration record"), {})
    level = record.get("dv_level")
    if not isinstance(level, int) or not 1 <= level <= len(limits):
        return False
    max_width, max_pixel_rate = limits[level - 1]
    return 0 < width <= max_width and height > 0 and 0 < width * height * rate <= max_pixel_rate


def _delivery_size(source, resolution="8k", *, fit_source=False):
    """Orient standard presets with the picture and honor explicit canvas dimensions."""
    width = int(source.get("display_width") or source["width"])
    height = int(source.get("display_height") or source["height"])
    if min(width, height) <= 0:
        raise ValueError("无法读取源画面尺寸")
    try:
        sar = Fraction(str(source.get("stream", {}).get("sample_aspect_ratio") or "1:1").replace(":", "/"))
        if sar <= 0:
            sar = Fraction(1)
    except (ValueError, ZeroDivisionError):
        sar = Fraction(1)
    if source.get("rotation") in (90, 270):
        sar = 1 / sar
    display_w, display_h = width * sar, Fraction(height)
    if resolution in RESOLUTIONS:
        canvas = RESOLUTIONS[resolution]
        if display_w < display_h:
            canvas = canvas[::-1]
    elif resolution == "source":
        # HEVC 4:2:0 needs whole chroma samples, including for odd-sized input.
        canvas = (2 * ceil(display_w / 2), 2 * ceil(display_h / 2))
    else:
        try:
            w, h = map(int, str(resolution).lower().replace("×", "x").split("x"))
        except ValueError as exc:
            raise ValueError("请按 宽×高 输入分辨率，例如 1920×1080") from exc
        canvas = (w, h)
    if not (64 <= canvas[0] <= 7680 and 48 <= canvas[1] <= 7680 and not any(n % 2 for n in canvas)):
        raise ValueError("输出尺寸须为偶数，宽 64–7680，高 48–7680")
    factor = min(canvas[0] / display_w, canvas[1] / display_h)
    active = tuple(max(2, 2 * round(side * factor / 2)) for side in (display_w, display_h))
    # Keep the full image inside the selected bounds. For source-shaped exports
    # encode only that active rectangle instead of baking black bars into it.
    if fit_source and resolution != "source":
        if active[0] < 64 or active[1] < 48:
            raise ValueError("原片比例下画面过小。请提高分辨率或选择固定画布。")
        canvas = active
    return canvas, active


def _rate_grid(stream, rate):
    # Some VFR containers expose an average far from the nominal time grid.
    try:
        nominal = Fraction(stream.get("r_frame_rate") or rate)
    except (ValueError, ZeroDivisionError):
        nominal = rate
    return nominal, abs(nominal - rate) / rate < Fraction(1, 500)


def plan_picture(source, *, master_8k120=False, resolution="8k", fps=None, sr="auto", fit_source=False):
    rate = Fraction(str(source["fps_fraction"]))
    if rate <= 0:
        raise ValueError("源视频缺少有效帧率，请选择可正常播放的原视频")
    width = int(source.get("display_width") or source["width"])
    height = int(source.get("display_height") or source["height"])
    (w, h), active = _delivery_size(source, resolution, fit_source=fit_source)
    padded = active != (w, h)
    resized = (w, h) != (width, height) or padded
    # Rounding odd sizes and normalizing sample aspect should not trigger AI.
    upscale = resolution != "source" and resized and active[0] * active[1] > width * height
    stream = source.get("stream", {})
    transfer = source.get("color_transfer", "unknown")
    wide = source.get("color_primaries") == "bt2020" or source.get("color_space") in ("bt2020nc", "bt2020c")
    hdr = transfer in ("arib-std-b67", "smpte2084") or bool(source.get("dv_profile")) or wide
    interlaced = stream.get("field_order") in ("tt", "bb", "tb", "bt")
    nominal, stable = _rate_grid(stream, rate)
    pix_fmt = source.get("pix_fmt", "")
    motion_input = source.get("bit_depth") == 8 and pix_fmt in (
        "yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "nv12", "nv21")
    manual = fps is not None
    if manual:
        try:
            target = rate if fps == "source" else Fraction(str(fps))
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError("请输入有效的帧率，例如 60 或 60000/1001") from exc
        if not 0 < target <= 240:
            raise ValueError("输出帧率须大于 0 且不超过 240 fps")
        if w * h * target > MAX_DV_PIXEL_RATE:
            raise ValueError("所选尺寸和帧率超出杜比视界的像素速率上限，请降低分辨率或帧率")
    elif master_8k120:
        ntsc = rate.denominator == 1001 or (stable and nominal.denominator == 1001)
        target = Fraction(120000, 1001) if ntsc else Fraction(120)
    else:
        target = rate / ceil(rate / 60) if rate > 60 else rate
    if manual or master_8k120:
        preserve_cadence = rate == target and stable and (source["width"], source["height"]) == (w, h)
    else:
        preserve_cadence = rate <= 60
    suitable = (not interlaced and not resized and preserve_cadence
                and supports_8k_dolby_level(stream, source["width"], source["height"], rate)
                and assess_bilibili(source)["status"] != "fail")
    route = "preserve" if suitable else "transcode"
    method = "keep"
    detail = "沿用源帧率，在 10-bit 画面上制作杜比视界"
    error = None
    if source.get("dv_profile") == 5:
        error = "此杜比视界原片采用 Profile 5 专用色彩。请提供同一视频的 HLG、HDR10 或 SDR 版本后重新拖入。"
    elif wide and transfer in (None, "", "unknown", "unspecified", "reserved"):
        error = "原视频使用广色域，但缺少区分 HLG 和 HDR10 的色彩信息。请提供保留 HDR 信息的原始视频。"
    elif suitable:
        method = "preserve"
        detail = "原片已有合规的杜比视界 8.4，保留原画面、动态元数据与帧率"
    elif manual and interlaced:
        if target > rate * 2:
            error = "隔行片源仅支持去隔行至两倍源帧率，请降低帧率"
        else:
            method = "deinterlace_fields" if target > rate else "deinterlace"
            detail = f"按原场序去隔行并输出 {target} fps"
    elif manual and target < rate:
        method = "decimate"
        detail = f"按原时间轴选帧至 {target} fps"
    elif manual or master_8k120:
        if manual and target > rate and not stable:
            error = "不规则帧率的视频无法稳定补帧，请选择原片帧率"
        elif master_8k120 and (interlaced or not stable or rate > target):
            error = "8K120 母版需要帧率稳定、逐行扫描且不高于目标帧率的素材"
        elif rate != target:
            if hdr or not motion_input or width < 64 or height < 48:
                error = ("运动补帧需要至少 64×48 的 8-bit SDR YUV 素材，请选用原片帧率或更低帧率" if manual else
                         "8K120 运动补帧需要至少 64×48 的 8-bit SDR YUV 素材；高精度 HDR / SDR 可使用原生 120 或 120000/1001 fps 素材")
            else:
                method = "motion_interpolation"
                detail = f"按原时间轴运动补帧至 {target} fps，启用切镜检测"
    elif interlaced:
        target = rate * 2 if rate <= 30 else target
        method = "deinterlace_fields" if rate <= 30 else "deinterlace"
        detail = "按原场序去隔行，恢复运动画面的时间顺序"
    elif rate > 60:
        method = "decimate"
        detail = "按原帧率的整数分频选帧，保留运动节奏"
    elif not stable:
        detail = "源视频帧间隔不规则，按原平均节奏制作"
    elif hdr or (source.get("bit_depth") or 0) > 8:
        detail = "沿用原帧率，保留高精度画面后制作杜比视界"
    elif 20 <= rate <= 30 and motion_input and width >= 64 and height >= 48:
        target = rate * 2
        method = "motion_interpolation"
        detail = "按运动轨迹生成中间帧，切镜时保持剪辑边界"
    if resized:
        detail += f"；源画面 {width}×{height}，等比{'放大' if upscale else '缩放'}至 {active[0]}×{active[1]}"
        if padded:
            detail += f"，居中补黑边至 {w}×{h}"
        if source.get("dv_profile"):
            detail += "，按新画面重新生成杜比元数据"
    neural = (upscale and motion_input and not hdr and min(width, height) >= 32
              and max(width, height) <= 1920 and min(width, height) <= 1080)
    if sr not in ("auto", "off", "realesrgan_x4plus"):
        raise ValueError("未知的画面超分方式")
    if sr == "realesrgan_x4plus" and not neural and not error:
        error = ("Real-ESRGAN 需要输出尺寸大于原片，请提高分辨率或关闭超分" if not upscale else
                 "Real-ESRGAN 需要 32 像素以上、最高 1080p 的 8-bit SDR YUV 片源，请改用自动或关闭超分")
    neural = neural and sr != "off"
    sr_detail = ("使用 Real-ESRGAN 通用模型做 4 倍画面超分，再适配成片尺寸" if neural else
                 "沿用高精度缩放，保留源信号精度" if resized else "保留原画面尺寸")
    if neural and sr == "auto":
        sr_detail = "尝试" + sr_detail
    plan = {"method": method, "source_fps": str(rate), "output_fps": str(target),
            "source_size": [width, height], "output_size": [w, h],
            "active_size": list(active),
            "resize": "upscale" if upscale else "fit" if resized else "native",
            "sr_method": "realesrgan_x4plus" if neural else "native",
            "sr_detail": sr_detail, "detail": error or (detail + "；" + sr_detail)}
    if manual:
        plan["sr_preference"] = sr
    if error:
        plan["error"] = error
    if neural and method == "motion_interpolation" and not error and not (master_8k120 or manual):
        from anime_render import eligible
        if eligible(source, plan):
            # A clock such as 1/16000 can represent 24 fps using alternating
            # packet lengths. Its average rate may be slightly above 24.
            target = Fraction(48)
            plan.update(sr_method="anime4k_vulkan", output_fps="48",
                        sr_detail="自动检测显卡，使用两级 Anime4K 模型放大画面")
            plan["detail"] = detail + "；" + plan["sr_detail"]
    cfg = {"route": route, "delivery": "general" if master_8k120 or manual else "bilibili",
           "color_mode": "dv84", "rpu_mode": "auto",
           "hdr_remaster": "auto", "width": w, "height": h, "target_fps": str(target),
           "picture_plan": plan, "ai": False, "interp": False}
    if target != rate and route != "preserve":
        cfg["fps_override"] = str(target)
    return cfg


# Use exact time bases. Decimal rounding here can drift over a long export.
_DOUBLE_RATES = {"24000/1001": "48000/1001", "24": "48", "25": "50",
                 "30000/1001": "60000/1001", "30": "60"}


def recommend_picture(source):
    """Suggest one balanced canvas and cadence using the desktop planner's guardrails."""
    try:
        return _recommend_picture(source)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        # A recommendation is optional. Let the normal validation UI explain bad input.
        return None


def _recommend_picture(source):
    rate = Fraction(str(source["fps_fraction"]))
    if rate <= 0:
        return None
    (w, h), _ = _delivery_size(source, "source")
    original = plan_picture(source, resolution="source", fps="source")
    if original["picture_plan"].get("error"):
        return None
    stream = source.get("stream", {})
    analysis = source.get("style_analysis") or {}
    resolution, fps = "source", "source"
    spatial = "保留原尺寸"
    cadence = "保留原帧率"
    # Test the actual upscale path, including bit depth, chroma format and HDR.
    # Stay near 2x per edge. Preserve unusual aspect ratios without large borders.
    if max(w, h) <= 1920 and min(w, h) <= 1080:
        resolution = f"{w * 2}x{h * 2}"
        long, short = sorted((w, h), reverse=True)
        if abs(long / short - 16 / 9) < .02:
            choices = [(abs(a / long - 2), key) for key, (a, _) in RESOLUTIONS.items()
                       if 1.5 <= a / long <= 2.5]
            if choices:
                resolution = min(choices)[1]
        trial = plan_picture(source, resolution=resolution, fps="source", fit_source=True)
        if trial["picture_plan"]["sr_method"] == "native":
            resolution = "source"
        else:
            scale = min(trial["width"] / w, trial["height"] / h)
            spatial = f"按原比例放大 {scale:.2f}".rstrip("0").rstrip(".") + " 倍"
    if source.get("dv_profile") or source.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        spatial = "保留 HDR 尺寸"
    elif (source.get("bit_depth") or 0) > 8:
        spatial = "保留高位深原尺寸"

    candidate = _DOUBLE_RATES.get(str(rate))
    interlaced = stream.get("field_order") in ("tt", "bb", "tb", "bt")
    pairs = analysis.get("compared_pairs", 0)
    held = analysis.get("still_pairs", 0)
    if interlaced and candidate:
        fps, cadence = candidate, "按场频去隔行"
    elif not _rate_grid(stream, rate)[1]:
        cadence = "帧间隔不稳，保留原帧率"
    elif candidate and pairs >= 6 and held / pairs >= .5:
        cadence = "静帧较多，保留原帧率"
    elif candidate:
        trial = plan_picture(source, resolution=resolution, fps=candidate, fit_source=True)
        if trial["picture_plan"]["method"] == "motion_interpolation":
            fps, cadence = candidate, "按原帧率的 2 倍插帧"
    elif rate >= 48:
        cadence = "帧率已高，沿用原帧率"
    result = plan_picture(source, resolution=resolution, fps=fps, fit_source=True)
    if result["picture_plan"].get("error"):
        return None
    return dict(resolution=resolution, fps=fps, width=result["width"], height=result["height"],
                target_fps=result["target_fps"], reason=f"{spatial}，{cadence}")


def _picture_job(cfg, video, output, audio, workspace, *, audio_mode, suffix):
    if cfg["picture_plan"].get("error"):
        raise ValueError(cfg["picture_plan"]["error"])
    if not output:
        source = Path(video).resolve()
        output = source.with_name(f"{source.stem}_{suffix}.mp4")
        number = 2
        while output.exists():
            output = source.with_name(f"{source.stem}_{suffix}_{number}.mp4")
            number += 1
    cfg.update(video=str(video), output=str(output), audio=str(audio or ""),
               bili_one_click=cfg["delivery"] == "bilibili", audio_mode=audio_mode,
               ai_denoise=False, music_sr=False, require_atmos=audio_mode == "atmos_auto", preset="fast", crf=18)
    if workspace:
        cfg["workspace"] = str(workspace)
    return cfg


def make_job(source_info, video, output=None, audio="", workspace=None):
    return _picture_job(plan_picture(source_info), video, output, audio, workspace,
                        audio_mode="hires", suffix="B站投稿")


def make_master_job(source, video, output=None, audio="", workspace=None, *, copy_audio=False):
    """Build an 8K120 Dolby Vision master with strict Atmos or explicit source-audio copy."""
    cfg = plan_picture(source, master_8k120=True)
    cfg["master_8k120"] = True
    if copy_audio:
        cfg["master_copy_audio"] = True
    return _picture_job(cfg, video, output, audio, workspace,
                        audio_mode="copy" if copy_audio else "atmos_auto",
                        suffix="8K120_原声母版" if copy_audio else "8K120_双杜比母版")


# x265 settings affect only video encoding. No mode changes the requested size or cadence.
PERFORMANCE = {"speed": ("veryfast", 20), "balanced": ("fast", 18), "quality": ("medium", 16)}


def make_desktop_job(source, video, output=None, audio="", workspace=None, *,
                     resolution="8k", fps="120", sr="auto", audio_mode="atmos_auto",
                     interpolation="auto", style_analysis=None, installed=None, fit_source=None,
                     performance="balanced", strength=100, pan_strength=100):
    """Plan the editable desktop output from an already probed source."""
    if audio_mode not in ("atmos_auto", "copy", "hires", "aac", "eac3", "none"):
        raise ValueError("未知的音频处理方式")
    if fps is None:
        raise ValueError("请选择输出帧率")
    from media_style import ANIMATION_SR, DESKTOP_SR, model_inventory, select_models
    if performance not in PERFORMANCE:
        raise ValueError("未知的性能模式")
    if sr not in ("auto", "off", *DESKTOP_SR):
        raise ValueError("未知的画面超分方式")
    for title, amount in (("超分强度", strength), ("慢移修正", pan_strength)):
        if type(amount) is not int or not 0 <= amount <= 100:
            raise ValueError(f"{title}须为 0 到 100 的整数")
    if fit_source is None:
        fit_source = resolution in RESOLUTIONS
    cfg = plan_picture(source, resolution=resolution, fps=fps,
                       sr="off" if strength == 0 else "auto" if sr in ANIMATION_SR else sr,
                       fit_source=fit_source)
    plan = cfg["picture_plan"]
    if not plan.get("error"):
        analysis = source.get("style_analysis") if style_analysis is None else style_analysis
        select_models(plan, sr, interpolation, analysis or {"style": "unknown"},
                      model_inventory() if installed is None else installed,
                      performance=performance, strength=strength, pan_strength=pan_strength)
    cfg["desktop_export"] = True
    if (sorted((cfg["width"], cfg["height"])) == [4320, 7680]
            and cfg["target_fps"] in ("120", "120000/1001") and audio_mode in ("atmos_auto", "copy")):
        cfg["master_8k120"] = True
        if audio_mode == "copy":
            cfg["master_copy_audio"] = True
    _picture_job(cfg, video, output, "" if audio_mode == "none" else audio, workspace,
                 audio_mode=audio_mode, suffix=f"{cfg['width']}x{cfg['height']}_DV84")
    cfg["preset"], cfg["crf"] = PERFORMANCE[performance]
    return cfg


def _cut_expression(intervals):
    """A logarithmic number of comparisons per output frame, even for long edits."""
    def branch(lo, hi):
        if hi - lo == 1:
            first, stop = intervals[lo]
            return f"between(n,{first},{stop - 1})"
        mid = (lo + hi) // 2
        return f"if(lt(n,{intervals[mid][0]}),{branch(lo, mid)},{branch(mid, hi)})"
    return branch(0, len(intervals))


def prepare_cut_guard(job, ffmpeg):
    """Map detected cuts to output ticks using the decoded source timestamps."""
    stream = job.info["stream"]
    time_base = Fraction(stream["time_base"])
    metadata = job.job_dir / "master-cut-scores.txt"
    gate = job.job_dir / "master-cut-gate.expr"
    intervals = []
    job.cut_ticks = set()
    job.cut_frames = {}
    previous_tick = current_tick = None
    detected = 0
    # scdet uses the same luma difference metric as minterpolate's fdiff.
    # Keep the original time base (including e.g. 1/90000), not printed seconds.
    filters = (f"setpts=PTS-STARTPTS,settb=expr={time_base},scdet=threshold=10,"
               f"metadata=mode=print:file={metadata.name}")
    try:
        job._run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", Path(job.cfg["video"]).resolve(),
                  "-map", f"0:{stream['index']}", "-an", "-sn", "-dn", "-vf", filters,
                  "-fps_mode", "passthrough", "-f", "null", "-"], cwd=job.job_dir)
        with metadata.open(encoding="utf-8", errors="replace") as rows:
            for line in rows:
                if line.startswith("frame:"):
                    job._boundary()
                    source_index = int(line.split()[0].split(":", 1)[1])
                    pts = int(line.split()[1].split(":", 1)[1])
                    previous_tick, current_tick = current_tick, ceil(pts * time_base * job.rate)
                # scdet.time is present only on a detected cut. Also protect a
                # large luma jump (40% of full scale): in a one-frame flash the
                # incoming and outgoing differences can be equal, giving the
                # return a near-zero fdiff score despite the abrupt change.
                elif line.startswith("lavfi.scd.time=") or (
                        line.startswith("lavfi.scd.mafd=") and float(line.partition("=")[2]) >= 40):
                    if (previous_tick is None or previous_tick >= current_tick
                            or (intervals and intervals[-1][1] == current_tick)):
                        continue
                    detected += 1
                    job.cut_ticks.add(current_tick)
                    job.cut_frames[source_index] = current_tick
                    if intervals and intervals[-1][1] == previous_tick:
                        intervals[-1] = (intervals[-1][0], current_tick)
                    else:
                        intervals.append((previous_tick, current_tick))
    finally:
        metadata.unlink(missing_ok=True)
    if intervals:
        gate.write_text(_cut_expression(intervals), encoding="ascii")
    return {"detected_cuts": detected, "held_output_frames": sum(b - a for a, b in intervals)}


def cadence_filter(plan, rate, duration, *, lock_cuts=False):
    """Generate the target cadence before color conversion and UHD upscaling."""
    method = plan.get("method")
    if method == "motion_interpolation":
        # minterpolate needs neighboring frames. Supply its lookahead at EOF
        # and trim to the source timeline rather than losing the final frames.
        count = max(1, round(Fraction(str(duration)) * rate))
        motion = f"minterpolate=fps={rate}:mi_mode=mci:mc_mode=obmc:me=epzs:search_param=16:scd=fdiff"
        if lock_cuts:
            # The first output tick at or after the new source PTS owns the cut.
            # fps round=up holds the old frame until that tick. The gate belongs
            # to this job, so arbitrarily many cuts fit without growing argv.
            motion = (f"split[interpolate][hold];[interpolate]{motion}[motion];"
                      f"[hold]fps={rate}:round=up[original];[motion][original]"
                      "blend=all_expr=B:/enable=master-cut-gate.expr")
        return f"tpad=stop_mode=clone:stop=3,{motion},trim=end_frame={count},"
    if method in ("deinterlace", "deinterlace_fields"):
        mode = "send_field" if method == "deinterlace_fields" else "send_frame"
        return f"bwdif=mode={mode}:parity=auto:deint=all,fps={rate},"
    return f"fps={rate},"
