"""Local, per-configuration throughput estimates. No filenames or media are saved."""
from fractions import Fraction
import hashlib
import json
import math
import os
from statistics import median


SETTINGS_KEY = "export/renderTimesV1"


def duration_label(seconds):
    seconds = max(0, math.ceil(seconds))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:" if hours else "") + f"{minutes:02d}:{seconds:02d}"


def profile(cfg, duration):
    plan = cfg["picture_plan"]
    fields = [cfg["route"], cfg["audio_mode"], bool(cfg.get("audio")), cfg.get("preset"), cfg.get("crf")]
    fields.extend(plan.get(key) for key in ("source_size", "active_size", "output_size", "source_fps",
                                           "output_fps", "method", "interpolation", "sr_method",
                                           "model_scale", "performance"))
    if plan.get("sr_method") == "animesr_v2":
        # Keep earlier host timings and the forced-reference mode separate.
        fields.append(("animesr_v2.1", os.environ.get("DOLBY_ANIMESR_REFERENCE") == "1"))
    # All intermediate strengths have the same extra resize/blend cost.
    fields.extend((0 < plan.get("sr_strength", 0) < 100, bool(plan.get("pan_strength"))))
    key = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
    try:
        frames = max(0, round(Fraction(str(duration or 0)) * Fraction(plan["output_fps"])))
    except (ValueError, ZeroDivisionError):
        frames = 0  # A missing container duration should never prevent export.
    return key, frames


def read_history(settings):
    try:
        entries = json.loads(settings.value(SETTINGS_KEY, "{}", type=str))
        if not isinstance(entries, dict):
            return {}
        return {k: rows for k, rows in entries.items()
                if len(k) == 64 and isinstance(rows, list) and 0 < len(rows) <= 5
                and all(isinstance(row, list) and len(row) == 3
                        and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in row)
                        and sum(row) > 0 for row in rows)}
    except (ValueError, TypeError, OverflowError):
        return {}


class RenderEstimate:
    """Keep picture, metadata and finishing times separate from the weighted UI progress bar."""

    def __init__(self, cfg, duration, settings):
        self.key, self.frames = profile(cfg, duration)
        self.reset(settings)

    def reset(self, settings):
        samples = read_history(settings).get(self.key, ())
        self.rates = tuple(map(median, zip(*samples))) if samples else ()
        self.phase = 0
        self.times = [0., 0., 0.]
        self.completed = 0
        self.origin = None
        self.rate = None
        self.last = 0.

    def preview(self):
        if not self.frames:
            return "片长未知"
        if not self.rates:
            return "首次导出时校准用时"
        return "预计用时 " + duration_label(self.frames * sum(self.rates))

    def stage(self, number, elapsed):
        phase = 2 if number >= 5 else 1 if number == 4 else 0
        if phase > self.phase:
            for i in range(self.phase + 1, phase + 1):
                self.times[i] = elapsed
            self.phase = phase

    def frame(self, count, total, elapsed):
        if self.phase or count <= self.completed or total <= 0:
            return
        self.completed, self.frames, self.last = count, total, elapsed
        if not self.origin or count == 2:
            # Exclude model warm-up. With RIFE alone an unchanged anchor can
            # arrive before the first batch, so count two is a new baseline.
            self.origin = (count, elapsed)
            return
        first, started = self.origin
        if elapsed - started >= 1. and count - first >= 2:
            # Amortize RIFE batch stalls over all frames since warm-up, not
            # over the few frames written since the last progress notification.
            rate = (elapsed - started) / (count - first)
            self.rate = rate if self.rate is None else .75 * self.rate + .25 * rate

    def remaining(self, elapsed, progress):
        phase = self.phase
        spent = elapsed - self.times[phase]
        if phase == 0 and self.completed >= self.frames > 0:
            return "画面收尾中"
        if phase == 0 and self.rate:
            seconds = (self.frames - self.completed) * self.rate - (elapsed - self.last)
        elif phase == 1 and 71 <= progress < 79:
            # The analyzer reports the measured-frame fraction over 70..79.
            seconds = spent * (79 - progress) / (progress - 70)
        elif self.rates and self.frames:
            seconds = self.frames * self.rates[phase] - spent
        else:
            return ("正在校准用时", "正在分析元数据", "正在收尾")[phase]
        if self.rates and self.frames:
            seconds += self.frames * sum(self.rates[phase + 1:])
            label = "预计剩余 "
        else:
            label = "画面约剩 " if not phase else "分析约剩 "
        return label + duration_label(seconds) if seconds > 0 else "正在更新预估"

    def record(self, settings, report, elapsed):
        export = report.get("export", {})
        # Do not learn an unrelated speed after a runtime fallback to non-neural scaling.
        sr = export.get("video_super_resolution") or {}
        neural = export.get("picture_plan", {}).get("sr_method") not in (None, "native")
        if (not self.frames or report.get("status", "pass") != "pass"
                or not export.get("decode_verified") or elapsed <= 0
                or not math.isfinite(elapsed) or (neural and not sr.get("applied"))):
            return
        times = self.times[:self.phase + 1] + [elapsed] * (3 - self.phase)
        sample = [max(0., b - a) / self.frames for a, b in zip(times, times[1:])]
        history = read_history(settings)
        history[self.key] = history.pop(self.key, [])[-4:] + [sample]
        settings.setValue(SETTINGS_KEY, json.dumps(dict(list(history.items())[-64:]), separators=(",", ":")))
