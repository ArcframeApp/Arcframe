"""Import media, review the output settings and explicitly start a desktop export."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

# On Windows, importing Qt first can bind its older MSVC runtime before ONNX Runtime.
if sys.platform == "win32":
    try:
        import onnxruntime
    except (ImportError, OSError):
        pass  # The core build still has the conventional video paths.

from PyQt5.QtCore import Qt, QProcess, QSettings, QSignalBlocker, QStandardPaths, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QFont, QImage, QKeySequence
from PyQt5.QtWidgets import (QApplication, QBoxLayout, QDoubleSpinBox, QFileDialog,
                             QFrame, QGridLayout, QHBoxLayout, QSpinBox,
                             QLabel, QMainWindow, QProgressBar, QScrollArea, QShortcut, QSizePolicy,
                             QVBoxLayout, QWidget)

from glass_ui import ExportChoice, Filmstrip, GlassButton, GlassPane, GlassStage, StudioCanvas, action_icon, use_system_caption
from app_identity import configure_application
from bili_archive import prepared_inputs
from consumer_audio import master_audio_plan
from media_style import classify_video, INTERP_NAMES, SR_NAMES, STYLE_LABELS
from consumer_picture import make_desktop_job, make_job, plan_picture
from pipeline import AUDIO_BITRATES_KBPS, Pipeline, PipelineCancelled, find_tool
from quality import inspect_audio, inspect_media, QualityError
from remote_worker.client import active_profile


def idle_location():
    try:
        profile = active_profile()
    except (OSError, ValueError):
        return "远端配对设置无法读取。"
    return f"由已配对的工作站 {profile['host']} 制作，完成后自动取回。" if profile else "在本机制作，完成后可直接打开成片。"


def choose_inputs(paths, cancel=None):
    if not 1 <= len(paths) <= 2:
        raise ValueError("每次请拖入一个视频。若有单独音轨，可与视频一起拖入。")
    video = info = audio_info = None
    audio = ""
    for path in paths:
        if not Path(path).is_file():
            raise ValueError(f"找不到文件：{Path(path).name}")
        try:
            current = inspect_media(path, ffprobe=find_tool("ffprobe"), cancel_event=cancel)
        except QualityError as original:
            if cancel and cancel.is_set():
                raise PipelineCancelled("已取消") from original
            try:
                audio_info = inspect_audio(path, ffprobe=find_tool("ffprobe"), cancel_event=cancel)
            except QualityError:
                raise ValueError(f"无法读取《{Path(path).name}》，请重新选择原始媒体文件。") from original
            if audio:
                raise ValueError("已选两条独立音轨。请选择一条，再与视频一起拖入。")
            audio = str(path)
        else:
            if video:
                raise ValueError("已选两个视频。若要使用另一个视频里的声音，先点“添加独立音轨”。")
            video, info = str(path), current
    return video, audio, info, audio_info


def next_output(folder, video, master=False, *, title=None):
    stem = Path(video).stem
    title = title or ("8K120_双杜比母版" if master else "B站投稿")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        suffix = "" if index == 1 else f"_{index}"
        path = folder / f"{stem}_{title}{suffix}.mp4"
        if not path.exists() and not Path(str(path) + ".quality.json").exists():
            return path
        index += 1


class InputProbe(QThread):
    """Read the source once, keeping extracted ZIP files alive while selected."""

    def __init__(self, paths, parent, *, as_audio=False):
        super().__init__(parent)
        self.paths = [str(path) for path in paths]
        self.as_audio = as_audio
        self.cancel_event = threading.Event()
        self.resources = ExitStack()
        self.error = ""
        self.video = self.audio = ""
        self.info = self.audio_info = None

    def run(self):
        try:
            if self.as_audio:
                self.audio = self.paths[0]
            else:
                paths = self.resources.enter_context(prepared_inputs(
                    self.paths, self.cancel_event, lambda _: None))
                self.video, self.audio, self.info, self.audio_info = choose_inputs(paths, cancel=self.cancel_event)
                if self.video:
                    self.original = self.paths[paths.index(self.video)]
                    self.info["style_analysis"] = classify_video(
                        self.video, self.info, find_tool("ffmpeg"), self.cancel_event)
            if self.as_audio:
                self.audio_info = inspect_audio(self.audio, ffprobe=find_tool("ffprobe"),
                                                cancel_event=self.cancel_event)
        except Exception as exc:
            self.error = str(exc) or "无法读取素材，请重新选择文件。"


class ExportThread(QThread):
    stage_text = pyqtSignal(str)
    plan_text = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    completed = pyqtSignal(str, object)
    failed = pyqtSignal(str)

    def __init__(self, video, audio, destination, parent, *, original, options, bitrate=None, style_analysis=None):
        super().__init__(parent)
        self.video, self.audio, self.destination = video, audio, destination
        self.original, self.options, self.bitrate = original, options, bitrate
        self.style_analysis = style_analysis
        self.cancel_event = threading.Event()
        self.detached = threading.Event()
        self.using_remote = False
        self.pipeline = None

    def cancel(self):
        self.cancel_event.set()
        if self.pipeline:
            self.pipeline.cancel()

    def run(self):
        try:
            video, audio = self.video, self.audio
            info = inspect_media(video, ffprobe=find_tool("ffprobe"), cancel_event=self.cancel_event)
            if self.cancel_event.is_set():
                raise PipelineCancelled("已取消")
            submission = self.options is None
            if submission:
                output = next_output(self.destination, video)
            else:
                cfg = make_desktop_job(info, video, output="preview.mp4", audio=audio,
                                       style_analysis=self.style_analysis, **self.options)
                title = f"{cfg['width']}x{cfg['height']}_{cfg['target_fps'].replace('/', '-')}" + "fps"
                if cfg["require_atmos"]:
                    title = "8K120_双杜比母版" if self.options == DEFAULTS else title + "_双杜比"
                output = next_output(self.destination, video, title=title)
            profile = active_profile() if submission else None
            if profile:
                from remote_delivery import export
                self.using_remote = True
                self.plan_text.emit(f"使用远端工作站 {profile['host']}。成片将自动保存到所选文件夹。")
                originals = [self.original] + ([audio] if audio else [])
                result = export(profile, video, audio, originals, output, self.cancel_event,
                                self.detached, self.stage_text.emit, self.progress_value.emit)
                report = json.loads(Path(str(result) + ".quality.json").read_text(encoding="utf8"))
                self.completed.emit(str(result), report)
                return
            with tempfile.TemporaryDirectory(prefix="bili-export-", dir=None if submission else output.parent) as scratch:
                if submission:
                    cfg = make_job(info, video, str(output), audio=audio, workspace=scratch)
                    sound = self.submission_audio_plan(info, audio)
                else:
                    cfg.update(output=str(output), workspace=scratch)
                    if cfg["require_atmos"]:
                        cfg.update(dee_path=os.getenv("DOLBY_DEE_PATH", ""), dee_profile=os.getenv("DOLBY_DEE_PROFILE", ""))
                    if self.bitrate is not None:
                        cfg["audio_bitrate_kbps"] = self.bitrate
                    sound = AUDIO_LABELS[cfg["audio_mode"]]
                plan = cfg["picture_plan"]
                self.plan_text.emit(plan["detail"] + "。\n" + sound)
                self.stage_text.emit(f"{Path(video).name}　·　{cfg['width']} × {cfg['height']}　·　{plan['output_fps']} fps")
                def stage(name, *_):
                    if "RIFE 4.25" in name or "AnimeSR" in name:
                        self.stage_text.emit(name.split(" ", 1)[-1])
                    elif plan.get("sr_method") == "realesrgan_x4plus" and "Real-ESRGAN" in name:
                        self.stage_text.emit("正在用 Real-ESRGAN 做 AI 画面超分并编码")
                    elif plan["method"] == "motion_interpolation" and name.startswith("1/"):
                        self.stage_text.emit(f"正在生成中间帧并编码画面　·　目标 {plan['output_fps']} fps")
                    else:
                        self.stage_text.emit(name.split(" ", 1)[-1])
                self.pipeline = Pipeline(cfg, stage=stage, progress=lambda p: self.progress_value.emit(int(p)))
                if self.cancel_event.is_set():
                    self.pipeline.cancel()
                result = Path(self.pipeline.run())
                try:
                    report = json.loads(Path(str(result) + ".quality.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    report = {}
                self.completed.emit(str(result), report)
        except Exception as exc:
            self.failed.emit("已保留素材和参数，可重新导出。" if self.cancel_event.is_set() else str(exc))

    def submission_audio_plan(self, info, audio):
        from consumer_audio import select_tracks
        external = inspect_audio(audio, ffprobe=find_tool("ffprobe"), cancel_event=self.cancel_event) if audio else None
        tracks = select_tracks(info["audio_streams"], external["audio_streams"] if external else None)
        if not tracks:
            return "视频没有声音，本次将生成静音投稿文件。"
        if any(t["plan"].get("joc") for t in tracks):
            return "检测到 Atmos，正在准备立体声和全景声两条音轨。"
        if os.getenv("DOLBY_DEE_PATH") and os.getenv("DOLBY_DEE_PROFILE"):
            return "正在准备主音轨，并尝试使用本机编码服务制作 Atmos。"
        return "本次制作主音轨。素材未含可用 Atmos，本机也未配置全景声编码服务。"


def result_lines(report, master=False, *, custom_audio=None):
    if not report:
        return "成片已保存。本地格式报告未能读取。"
    media = report.get("media", {})
    audio = report.get("export", {}).get("consumer_audio", {})
    picture = (f"杜比视界 8.4　·　{media.get('width', '?')} × {media.get('height', '?')}　·　"
               f"{float(media.get('fps') or 0):g} fps") if (media.get("dv_profile"), media.get("dv_compatibility")) == (8, 4) else "画面已保存"
    plan = report.get("export", {}).get("picture_plan", {})
    if plan.get("resize") == "upscale" and plan.get("source_size"):
        sw, sh = plan["source_size"]
        picture += f"（由 {sw} × {sh} 放大）"
    lines = [picture]
    motion = report.get("export", {}).get("video_interpolation") or {}
    if motion.get("applied"):
        lines.append("RIFE 4.25 · 运动插帧")
    elif plan.get("method") == "motion_interpolation":
        lines.append("FFmpeg MCI · 运动插帧")
    enhancement = report.get("export", {}).get("video_super_resolution") or {}
    if enhancement.get("detail"):
        lines.append(enhancement["detail"])
    if master:
        confirmed = media.get("atmos") == "confirmed" and media.get("audio_codec") == "eac3"
        lines.append("杜比全景声　·　已校验 E-AC-3 JOC 音轨" if confirmed else "报告缺少 E-AC-3 JOC 音轨验证结果")
        return "\n".join(lines)
    if custom_audio is not None:
        codec = media.get("audio_codec") or "none"
        lines.append("无音轨" if codec == "none" else f"音频　·　{codec.upper()}")
        return "\n".join(lines)
    if audio.get("atmos"):
        lines.append("杜比全景声　·　已校验 Atmos 音轨")
    else:
        lines.append("杜比全景声　·　" + (audio.get("atmos_note") or "本片没有可交付的 Atmos 音轨"))
    if audio.get("hires_delivery") or audio.get("hires"):
        origin = {"ai_bandwidth_extension": "AI 重制立体声母版", "atmos_stereo_downmix": "从 Atmos 混制的立体声母版"}.get(audio.get("master_kind"), "保留无损母版")
        lines.append(f"Hi-Res 无损规格　·　{origin}")
    else:
        lines.append("Hi-Res 无损规格　·　" + ("本片使用普通音轨" if audio.get("audio_tracks") else "无音轨"))
    return "\n".join(lines)


DEFAULTS = dict(resolution="8k", fps="120", interpolation="auto", sr="auto", audio_mode="atmos_auto")
AUDIO_LABELS = {
    "atmos_auto": "杜比全景声 · Atmos",
    "copy": "复制原音轨",
    "hires": "Hi-Res · 无损优先",
    "aac": "AAC",
    "eac3": "E-AC-3 · Dolby Digital Plus",
    "none": "静音 · 移除音轨",
}


class PathLabel(QLabel):
    """Keep the drive and the folder or filename visible when space is limited."""
    def setText(self, text):
        self.path = None
        self.setToolTip("")
        self.setAccessibleName("")
        super().setText(text)

    def setPath(self, path):
        self.path = str(path)
        self.setToolTip(self.path)
        self.setAccessibleName(self.path)
        self.fitPath()

    def fitPath(self):
        super().setText(self.fontMetrics().elidedText(self.path, Qt.ElideMiddle, self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "path", None) is not None:
            self.fitPath()


def info_label(name, kind=QLabel):
    label = kind()
    label.setMinimumWidth(1)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(name)
    return label


class SubmissionWindow(QMainWindow):
    def __init__(self, destination=None):
        super().__init__()
        self.setWindowTitle("8K 杜比工作站")
        self.setAcceptDrops(True)
        self.resize(1120, 660)
        self.settings = QSettings("DolbyWorkstationCommunity", "Dolby Workstation")
        self.remember_folder = destination is None
        remembered = self.settings.value("export/folder", "", type=str) if self.remember_folder else ""
        movies = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation) or Path.home() / "Videos"
        self.destination = Path(destination or (remembered if remembered and Path(remembered).is_dir()
                                                else Path(movies) / "B站投稿"))
        self.soundtrack = ""
        self.exported = None
        self.worker = None
        self.closing = False
        self.started_at = 0
        self.error_text = ""
        self.drag_heading = None
        self.preview_process = None
        self.video_path = ""
        self.prepared_video = ""
        self.info = self.audio_info = None
        self.resources = ExitStack()
        self.probe = None
        self.setup_ui()
        self.refresh_path()
        self.refresh_settings()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.show_elapsed)

    def setup_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        self.setCentralWidget(scroll)
        canvas = StudioCanvas()
        scroll.setWidget(canvas)
        page = QHBoxLayout(canvas)
        page.setContentsMargins(22, 16, 22, 20)
        panel = QWidget()
        panel.setMaximumWidth(1740)
        self.panel = panel
        page.addStretch()
        page.addWidget(panel, 100)
        page.addStretch()
        body = QVBoxLayout(panel)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(action_icon("mark").pixmap(30, 30))
        self.toolbar.addWidget(logo)
        self.toolbar.addWidget(self.caption("8K 杜比工作站", "brand"))
        self.toolbar.addSpacing(5)
        self.frame_caption = PathLabel()
        self.frame_caption.setObjectName("frameCaption")
        self.frame_caption.setTextFormat(Qt.PlainText)
        self.frame_caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.frame_caption.setPath("示例画面 · Big Buck Bunny")
        self.toolbar.addWidget(self.frame_caption, 1)
        self.zoom_hint = self.caption("按住画面放大", "key")
        self.toolbar.addWidget(self.zoom_hint)
        body.addLayout(self.toolbar)
        self.workspace = QBoxLayout(QBoxLayout.LeftToRight)
        self.workspace.setSpacing(18)
        body.addLayout(self.workspace, 1)
        monitor = QWidget()
        monitor.setMinimumWidth(0)
        screen = QVBoxLayout(monitor)
        screen.setContentsMargins(0, 0, 0, 0)
        screen.setSpacing(9)
        self.stage = GlassStage()
        self.stage.setAccessibleName("素材拖放区")
        self.stage.sourceChanged.connect(canvas.setSource)
        canvas.setSource(self.stage.source)
        screen.addWidget(self.stage, 1)
        self.timeline = Filmstrip()
        self.timeline.seekRequested.connect(self.seek_preview)
        self.timeline.hovered.connect(self.stage.show_sample)
        screen.addWidget(self.timeline)
        self.workspace.addWidget(monitor, 7)

        self.dock_row = QBoxLayout(QBoxLayout.LeftToRight, self.stage.dock)
        self.dock_row.setContentsMargins(20, 13, 16, 13)
        self.dock_row.setSpacing(12)
        dock_text = QWidget()
        dock_text.setMinimumWidth(1)
        dock_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        copy = QVBoxLayout(dock_text)
        copy.setContentsMargins(0, 0, 0, 0)
        copy.setSpacing(2)
        self.heading = info_label("heading")
        copy.addWidget(self.heading)
        self.message = info_label("message", PathLabel)
        copy.addWidget(self.message)
        progress = QHBoxLayout()
        progress.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(5)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("导出进度")
        progress.addWidget(self.bar, 1)
        self.timing = self.caption("", "timing")
        progress.addWidget(self.timing)
        copy.addLayout(progress)
        self.dock_row.addWidget(dock_text, 1)
        self.bar.hide()
        self.timing.hide()
        self.action_strip = QWidget()
        self.action_strip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.actions = QHBoxLayout(self.action_strip)
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(4)
        self.primary = GlassButton("选择视频", "primary")
        self.primary.setObjectName("primary")
        self.primary.clicked.connect(self.choose_video)
        self.stop = GlassButton("取消导出")
        self.stop.clicked.connect(self.stop_work)
        self.next_video = GlassButton("下一个视频")
        self.next_video.clicked.connect(self.choose_next)
        for btn in (self.primary, self.next_video, self.stop):
            btn.pressed.connect(lambda: self.stage.press.go(1))
            btn.released.connect(lambda: self.stage.press.go(0))
            self.actions.addWidget(btn)
        self.dock_row.addWidget(self.action_strip, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.next_video.hide()
        self.stop.hide()
        self.open_shortcut = QShortcut(QKeySequence.Open, self)
        self.open_shortcut.activated.connect(self.choose_next)

        self.inspector = GlassPane()
        controls = QVBoxLayout(self.inspector)
        controls.setContentsMargins(19, 15, 19, 16)
        controls.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(self.caption("导出设置", "section"))
        header.addStretch()
        self.preset = self.choice("参数预设", {
            "master": "8K120 双杜比", "submission": "B站投稿", "custom": "自定义",
        })
        self.preset.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.preset.setMinimumWidth(168)
        self.preset.setObjectName("preset")
        self.preset.setToolTip("选择预设可重新套用参数，手动调整后转为自定义。")
        header.addWidget(self.preset)
        controls.addLayout(header)
        self.rule(controls)

        self.parameters = QWidget()
        groups = QVBoxLayout(self.parameters)
        groups.setContentsMargins(0, 0, 0, 0)
        groups.setSpacing(9)
        video_settings = QWidget()
        picture, mixer = QGridLayout(video_settings), QGridLayout()
        picture.setContentsMargins(0, 0, 0, 0)
        for grid in (picture, mixer):
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(7)
            grid.setColumnMinimumWidth(1, 44)
            grid.setColumnStretch(2, 1)
        self.resolution = self.choice("分辨率", {
            "8k": "8K   ·   7680 × 4320", "4k": "4K   ·   3840 × 2160",
            "1440p": "1440p   ·   2560 × 1440", "1080p": "1080p   ·   1920 × 1080",
            "720p": "720p   ·   1280 × 720", "source": "跟随原片", "custom": "自定义尺寸…",
        })
        self.resolution.setToolTip("标准尺寸随横竖屏调整，画面等比缩放并居中补边。")
        self.fps = self.choice("帧率", {
            "120": "120 fps", "120000/1001": "119.88 fps", "100": "100 fps", "60": "60 fps",
            "60000/1001": "59.94 fps", "50": "50 fps", "48": "48 fps", "30": "30 fps",
            "30000/1001": "29.97 fps", "25": "25 fps", "24": "24 fps", "24000/1001": "23.976 fps",
            "source": "跟随原片", "custom": "自定义帧率…",
        })
        self.interpolation = self.choice("插帧模型", {
            "auto": "自动 · 按片源选择", "rife425": "RIFE 4.25 · 动画 / 快速运动",
            "mci": "FFmpeg MCI · 实拍 / 常规运动",
        })
        self.interpolation.setToolTip("提高帧率时生效。RIFE 估计物体运动，MCI 使用 FFmpeg 运动补偿。")
        self.sr = self.choice("画面超分", {
            "auto": "自动 · 按片源选择", "animesr_v2": "AnimeSR v2 · 二维动画 / 线稿",
            "realesrgan_x4plus": "Real-ESRGAN · 实拍 / 三维",
            "off": "关闭 · 仅缩放，保留原有质感",
        })
        self.sr.setToolTip("AnimeSR v2 利用相邻帧恢复二维线条，Real-ESRGAN 逐帧增强纹理。两者均做 4 倍推理。")
        self.audio_mode = self.choice("音频方式", AUDIO_LABELS)
        self.dimensions = QWidget()
        dims = QHBoxLayout(self.dimensions)
        dims.setContentsMargins(0, 0, 0, 0)
        dims.setSpacing(4)
        self.pixel_width, self.pixel_height = QSpinBox(), QSpinBox()
        for field, label, lower, initial in ((self.pixel_width, "宽度", 64, 1920), (self.pixel_height, "高度", 48, 1080)):
            field.setAccessibleName(label)
            field.setRange(lower, 7680)
            field.setValue(initial)
            field.setSingleStep(2)
            field.valueChanged.connect(self.settings_edited)
            dims.addWidget(field, 1)
        dims.insertWidget(1, self.caption("×", "key"))
        self.custom_fps = QDoubleSpinBox()
        self.custom_fps.setAccessibleName("自定义帧率")
        self.custom_fps.setDecimals(3)
        self.custom_fps.setRange(.001, 240)
        self.custom_fps.setValue(120)
        self.custom_fps.setSuffix(" fps")
        self.custom_fps.valueChanged.connect(self.settings_edited)
        self.bitrate = self.choice("音频码率", {})
        self.bitrate_label = self.caption("码率", "field")
        self.bitrate.currentIndexChanged.connect(self.settings_edited)
        for grid, row, icon, label, widget in (
                (picture, 0, "image", "分辨率", self.resolution), (picture, 2, "clock", "帧率", self.fps),
                (picture, 4, "frames", "插帧", self.interpolation), (picture, 5, "scale", "超分", self.sr),
                (mixer, 0, "sound", "音频", self.audio_mode)):
            glyph = QLabel()
            glyph.setPixmap(action_icon(icon).pixmap(16, 16))
            grid.addWidget(glyph, row, 0)
            grid.addWidget(self.caption(label, "field"), row, 1)
            grid.addWidget(widget, row, 2)
            widget.currentIndexChanged.connect(self.settings_edited)
        picture.addWidget(self.dimensions, 1, 2)
        picture.addWidget(self.custom_fps, 3, 2)
        mixer.addWidget(self.bitrate_label, 1, 1)
        mixer.addWidget(self.bitrate, 1, 2)
        self.model_hint = info_label("modelHint")
        groups.addWidget(video_settings, 1)
        groups.addWidget(self.model_hint)
        self.rule(groups)
        groups.addLayout(mixer)
        controls.addWidget(self.parameters, 1)
        self.audio_label = PathLabel()
        self.save_label = PathLabel()
        for label in (self.audio_label, self.save_label):
            label.setObjectName("value")
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.add_sound = GlassButton("添加独立音轨…")
        self.add_sound.clicked.connect(self.choose_sound)
        track = QHBoxLayout()
        track.addWidget(self.caption("音源", "field"))
        track.addSpacing(5)
        track.addWidget(self.audio_label, 1)
        track.addWidget(self.add_sound)
        controls.addLayout(track)
        self.rule(controls)
        self.detail = info_label("detail")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        controls.addWidget(self.detail)
        self.resolve_audio = GlassButton("")
        self.resolve_audio.clicked.connect(self.use_source_audio)
        self.resolve_audio.hide()
        controls.addWidget(self.resolve_audio, 0, Qt.AlignLeft)
        self.copy_error = GlassButton("复制错误详情")
        self.copy_error.clicked.connect(lambda: QApplication.clipboard().setText(self.error_text))
        controls.addWidget(self.copy_error, 0, Qt.AlignLeft)
        self.copy_error.hide()
        self.workspace.addWidget(self.inspector, 3)

        footer = GlassPane()
        self.destination_bar = QBoxLayout(QBoxLayout.LeftToRight, footer)
        self.destination_bar.setContentsMargins(19, 11, 13, 11)
        self.destination_bar.setSpacing(16)
        path_row = QHBoxLayout()
        path_row.setSpacing(12)
        folder_icon = QLabel()
        folder_icon.setPixmap(action_icon("folder").pixmap(22, 22))
        path_row.addWidget(folder_icon)
        target = QVBoxLayout()
        target.setSpacing(1)
        target.addWidget(self.caption("保存到", "key"))
        target.addWidget(self.save_label)
        path_row.addLayout(target, 1)
        self.change_folder = GlassButton("更改位置")
        self.change_folder.clicked.connect(self.choose_folder)
        self.folder = GlassButton("打开文件夹")
        self.folder.clicked.connect(self.open_folder)
        path_row.addWidget(self.change_folder)
        path_row.addWidget(self.folder)
        self.folder.hide()
        self.destination_bar.addLayout(path_row, 1)
        self.export_button = GlassButton("开始导出", "primary")
        self.export_button.setObjectName("export")
        self.export_button.setIcon(action_icon("export", dark=True))
        self.export_button.setMinimumHeight(48)
        self.export_button.setMinimumWidth(186)
        self.export_button.clicked.connect(self.start_export)
        self.destination_bar.addWidget(self.export_button)
        body.addWidget(footer)
        self.preset.currentIndexChanged.connect(self.apply_preset)
        self.setTabOrder(self.primary, self.preset)
        self.setTabOrder(self.preset, self.resolution)
        self.setStyleSheet("""
            QScrollArea { background: #101216; }
            QLabel { background: transparent; color: #f4f6fa; font: 14px "Microsoft YaHei UI"; }
            QLabel#brand { font-size: 19px; font-weight: 600; min-height: 39px; }
            QLabel#section { font-size: 18px; font-weight: 600; }
            QLabel#frameCaption { font-size: 13px; color: #c6c9d1; padding-left: 17px; border-left: 1px solid rgba(255,255,255,52); }
            QLabel#key { font-size: 12px; color: #b8bec9; }
            QLabel#heading { font-size: 21px; font-weight: 600; color: white; }
            QLabel#message { font-size: 13px; color: #f0f3f9; }
            QLabel#timing { font: 13px "Consolas"; color: white; }
            QFrame#rule { background: rgba(234,242,255,28); }
            QPushButton { font: 13px "Microsoft YaHei UI"; }
            QPushButton#primary, QPushButton#export { font-weight: 600; }
            QPushButton#export { font-size: 15px; }
            QLabel#modelHint { color: #b1dcff; font-size: 13px; padding-left: 1px; }
            QLabel#field { color: #cdd1db; font-size: 14px; }
            QLabel#detail { font-size: 13px; color: #e2e6ed; }
            QLabel#value { font-size: 14px; }
            QComboBox, QSpinBox, QDoubleSpinBox {
                background: rgba(1,4,10,65); border: 1px solid rgba(244,248,255,24); border-radius: 9px;
                font: 14px "Microsoft YaHei UI"; color: #f6f8fc; min-height: 32px; padding: 1px 9px;
                selection-background-color: #35719f;
            }
            QComboBox#preset { background: rgba(206,228,255,27); border-radius: 17px; padding-left: 14px; }
            QComboBox::drop-down { border: none; width: 28px; }
            QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { background: rgba(215,233,255,28); border-color: rgba(225,238,255,70); }
            QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #83c9ff; }
            QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color: #a7afbb; background: rgba(17,20,25,36); }
            QComboBox QAbstractItemView {
                background: #292c33; color: #f3f7fd; selection-background-color: #3f546b;
                selection-color: white; padding: 5px; border: 1px solid #545860; outline: none;
            }
            QComboBox QAbstractItemView::item { min-height: 30px; padding: 2px 7px; }
            QProgressBar { border: 0; border-radius: 2px; background: rgba(230,238,255,55); }
            QProgressBar::chunk { border-radius: 2px; background: #8fd0ff; }
            QScrollBar:vertical { background: #181a1f; width: 9px; }
            QScrollBar::handle:vertical { background: #61656d; border: 2px solid #181a1f; border-radius: 4px; min-height: 20px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
            """)
        self.reflow()

    @staticmethod
    def choice(label, items):
        field = ExportChoice()
        field.setAccessibleName(label)
        field.setCursor(Qt.PointingHandCursor)
        field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        field.setMaxVisibleItems(14)
        for value, title in items.items():
            field.addItem(title, value)
        return field

    @staticmethod
    def caption(text, name):
        label = QLabel(text)
        label.setObjectName(name)
        return label

    @staticmethod
    def rule(layout):
        rule = QFrame()
        rule.setObjectName("rule")
        rule.setFixedHeight(1)
        layout.addWidget(rule)

    def reflow(self):
        width = min(self.width() - 44, 1740)
        compact = width < 830
        self.zoom_hint.setVisible(width > 680)
        self.destination_bar.setDirection(QBoxLayout.TopToBottom if width < 540 else QBoxLayout.LeftToRight)
        self.inspector.setMinimumWidth(0 if compact else 374)
        self.inspector.setMaximumWidth(16777215 if compact else 456)
        self.workspace.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self.workspace.setStretch(0, 0 if compact else 7)
        self.workspace.setStretch(1, 0 if compact else 4)
        expected = width if compact else max(width - 474, min(width * .64, width - 392))
        # Avoid huge black mattes and widely spaced controls on tall displays.
        self.panel.setMaximumHeight(16777215 if compact else max(800, round(expected * .5625) + 254))
        self.dock_row.setDirection(QBoxLayout.TopToBottom if expected < 470 else QBoxLayout.LeftToRight)
        self.stage.setMinimumHeight(max(222, round(expected * .55)) if compact else 264)
        self.stage.setMaximumHeight(max(230, round(expected * .56)) if compact else 16777215)
        self.stage.place_dock()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "inspector"):
            self.reflow()

    def load_preview(self, path):
        """Prioritize the first frame. Never scan an entire film for the strip."""
        self.preview_path = Path(path)
        self.frame_caption.setPath(f"{self.preview_path.name} · 预览加载中")
        try:
            self.preview_exe = find_tool("ffmpeg")
        except (OSError, RuntimeError):
            self.preview_exe = None
        if not isinstance(self.preview_exe, (str, Path)):
            self.frame_caption.setPath(f"{self.preview_path.name} · 仅显示示例画面")
            return
        info = self.info or {}
        self.preview_duration = max(0., float(info.get("duration") or 0))
        self.preview_end = max(0., self.preview_duration - 1 / float(info.get("fps") or 24))
        self.preview_stream = (info.get("stream") or {}).get("index", "V:0")
        self.thumbnail_process = self.pending_seek = None
        self.next_thumbnail = 1
        self.timeline.reset(self.preview_duration, self.preview_end)
        self._read_preview(0., 0)

    def seek_preview(self, seconds):
        if not getattr(self, "preview_duration", 0) or self.worker or self.probe:
            return
        seconds = min(self.preview_end, max(0., seconds))
        if self.preview_process or self.thumbnail_process:
            # Coalesce a drag into the latest position. Keep the first frame for tile 0.
            self.pending_seek = seconds
            if self.thumbnail_process:
                self.thumbnail_process.kill()
            return
        self._read_preview(seconds)

    def _read_preview(self, seconds, index=None):
        """Decode a single frame. Index 0 doubles as the first full-size preview."""
        process = QProcess(self)
        if index:
            self.thumbnail_process = process
        else:
            self.preview_process = process
        timeout = QTimer(process)
        timeout.setSingleShot(True)
        timeout.timeout.connect(process.kill)
        timeout.start(6000)

        def finish(*_):
            timeout.stop()
            process.deleteLater()
            if process not in (self.preview_process, self.thumbnail_process):
                return  # Closed or replaced while decoding.
            self.preview_process = self.thumbnail_process = None
            image = QImage.fromData(bytes(process.readAllStandardOutput()), "PNG")
            if not index:
                if not image.isNull():
                    self.timeline.confirmed = seconds
                    self.stage.setFrame(image)
                    self.frame_caption.setPath(self.preview_path.name)
                else:
                    self.timeline.restorePosition()
                    note = "跳转失败" if self.stage.fit_frame else "仅显示示例画面"
                    self.frame_caption.setPath(f"{self.preview_path.name} · {note}")
            if index is not None and self.preview_duration and not image.isNull():
                tile = image.scaled(192, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.timeline.setThumbnail(index, tile)
                self.next_thumbnail = index + 1
            if self.worker or self.closing:
                self.pending_seek = None
                return
            if self.pending_seek is not None:
                target, self.pending_seek = self.pending_seek, None
                self._read_preview(target)
            elif self.preview_duration and not image.isNull() and self.next_thumbnail < self.timeline.count:
                i = self.next_thumbnail
                self._read_preview(min(self.preview_end, i * self.preview_duration / self.timeline.count), i)

        process.finished.connect(finish)
        process.errorOccurred.connect(lambda err: finish() if err == QProcess.FailedToStart else None)
        size = "192:128" if index else "1280:960"
        process.start(str(self.preview_exe), [
            "-nostdin", "-v", "error", "-ss", f"{seconds:.6f}", "-threads", "2", "-i", str(self.preview_path),
            "-map", f"0:{self.preview_stream}", "-frames:v", "1", "-filter_threads", "1", "-vf",
            f"scale={size}:force_original_aspect_ratio=decrease", "-threads", "1", "-pix_fmt", "rgb24",
            "-c:v", "png", "-f", "image2pipe", "pipe:1"])

    def clear_preview(self):
        self.preview_duration = 0
        self.pending_seek = None
        process = self.preview_process or getattr(self, "thumbnail_process", None)
        self.preview_process = self.thumbnail_process = None
        if process is not None:
            process.kill()
            process.waitForFinished(1500)
        self.timeline.reset(0)
        self.stage.setFrame()
        self.frame_caption.setPath("示例画面 · Big Buck Bunny")

    def refresh_path(self):
        self.save_label.setPath(self.exported.parent if self.exported else self.destination)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存文件夹", str(self.destination))
        if path:
            self.destination = Path(path)
            if self.remember_folder:
                self.settings.setValue("export/folder", path)
            self.refresh_path()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.exported.parent if self.exported else self.destination)))

    def choose_video(self):
        if self.worker or self.probe:
            return
        if self.exported:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.exported)))
            return
        self.choose_next()

    def choose_next(self):
        if self.worker or self.probe:
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择视频，可同时选择一条音轨", "", "媒体文件 (*.*)")
        if files:
            self.start_files(files)

    def choose_sound(self):
        if self.soundtrack:
            self.soundtrack, self.audio_info = "", None
            self.refresh_settings()
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择要配入的音轨")
        if path:
            self.start_files([path], as_audio=True)

    def apply_preset(self):
        preset = self.preset.currentData()
        if preset != "custom":
            for name, value in DEFAULTS.items():
                field = getattr(self, name)
                with QSignalBlocker(field):
                    if preset == "submission" and name in ("fps", "audio_mode"):
                        field.addItem("投稿自动匹配" if name == "fps" else "投稿自动选轨", "submission")
                        value = "submission"
                    field.setCurrentIndex(field.findData(value))
        if preset != "submission":
            # Translate the two automatic publishing choices into editable values.
            for field in (self.fps, self.audio_mode):
                index = field.findData("submission")
                if index < 0:
                    continue
                with QSignalBlocker(field):
                    if field.currentIndex() == index:
                        if field is self.fps:
                            rate = plan_picture(self.info)["target_fps"] if self.info else "source"
                            value = rate if field.findData(rate) >= 0 else "source"
                        else:
                            silent = self.info and not (self.soundtrack or self.info.get("audio_streams"))
                            value = "none" if silent else "copy"
                        field.setCurrentIndex(field.findData(value))
                    field.removeItem(index)
        self.refresh_settings()

    def settings_edited(self):
        if self.preset.currentData() != "custom":
            self.preset.setCurrentIndex(self.preset.findData("custom"))
        else:
            self.refresh_settings()

    def desktop_options(self):
        if self.preset.currentData() == "submission":
            return None
        options = {name: getattr(self, name).currentData() for name in DEFAULTS}
        if options["resolution"] == "custom":
            options["resolution"] = f"{self.pixel_width.value()}x{self.pixel_height.value()}"
        if options["fps"] == "custom":
            options["fps"] = f"{self.custom_fps.value():.3f}".rstrip("0").rstrip(".")
        return options

    def export_plan(self):
        options = self.desktop_options()
        if options is None:
            if not self.info:
                return "按片源选择投稿帧率和音轨。" + idle_location()
            cfg = plan_picture(self.info)
            if cfg["picture_plan"].get("error"):
                raise ValueError(cfg["picture_plan"]["error"])
            sound = idle_location()
        else:
            mode = options["audio_mode"]
            if not self.info:
                if mode == "atmos_auto":
                    return "杜比视界 8.4 + 杜比全景声\n需要原有的 JOC 音轨或已配置的 Atmos 编码器。"
                return "本机导出杜比视界 8.4。选择视频后可预览导出规格。"
            analysis = self.info.get("style_analysis") or {}
            cfg = make_desktop_job(self.info, self.prepared_video, output="preview.mp4",
                                   audio=self.soundtrack, style_analysis=analysis, **options)
            plan = cfg["picture_plan"]
            style = STYLE_LABELS[analysis.get("style", "unknown")]
            motion = INTERP_NAMES[plan["interpolation"]]
            enhancement = SR_NAMES[plan["sr_method"]] if plan["resize"] != "native" else "原尺寸"
            notes = list(plan["model_notes"])
            if (plan["interpolation"] == "rife425" and plan["source_fps"] == "24000/1001"
                    and plan["output_fps"] == "120"):
                notes.append("23.976 fps 原片选 119.88 fps 可用整倍数加速")
            for field, method in ((self.interpolation, motion), (self.sr, enhancement)):
                if field.currentData() == "auto":
                    field.setItemText(0, "自动   ·   " + method)
            selected = f"{style}   ·   {motion}   /   {enhancement}"
            if options["interpolation"] == options["sr"] == "auto" and analysis.get("samples"):
                selected = f"{style}   ·   {analysis.get('votes', 0)} / {analysis['samples']} 帧判断一致"
            if analysis.get("reason") and "auto" in (options["interpolation"], options["sr"]):
                notes.append(analysis["reason"])
            if notes:
                selected += "\n" + "。".join(notes)
            self.model_hint.setText(selected)
            samples = analysis.get("samples", 0)
            tip = analysis.get("reason") or f"本机抽取 {samples} 帧，{analysis.get('votes', 0)} 帧判断一致。"
            self.model_hint.setToolTip(tip + " 手选模型优先。")
            self.model_hint.show()
            source = self.audio_info if self.soundtrack else self.info
            if mode != "none" and not source.get("audio_streams"):
                raise ValueError("素材没有音轨。请添加独立音轨，或将音频设为「静音」。")
            if mode == "atmos_auto":
                if master_audio_plan(source, self.soundtrack, "")["action"] == "copy_joc":
                    sound = "保留 Atmos 原音轨"
                elif os.getenv("DOLBY_DEE_PATH") and os.getenv("DOLBY_DEE_PROFILE"):
                    sound = "编码 Atmos"
                else:
                    raise ValueError("未检测到 Atmos。请添加 JOC 音轨或配置 Atmos 编码器。")
            else:
                sound = AUDIO_LABELS[mode]
                if mode in AUDIO_BITRATES_KBPS:
                    sound += " " + self.bitrate.currentText()
        if options is None:
            self.model_hint.setText("B 站投稿预设仅生成文件，不会自动上传。")
            self.model_hint.setToolTip("手动修改画面或音频后，切换至本机自定义导出。")
            self.model_hint.show()
        rate = float(Fraction(cfg["target_fps"]))
        return f"{cfg['width']} × {cfg['height']} · {rate:g} fps · 杜比视界 8.4\n{sound}"

    def use_source_audio(self):
        if self.worker or self.probe or not self.info:
            return
        source = self.audio_info if self.soundtrack else self.info
        mode = "copy" if source.get("audio_streams") else "none"
        self.audio_mode.setCurrentIndex(self.audio_mode.findData(mode))

    def show_dock(self, visible):
        """Free the whole image for inspection once an input is ready."""
        if visible and self.primary.parentWidget() != self.action_strip:
            self.actions.insertWidget(0, self.primary)
            self.primary.show()
        elif not visible and self.primary.parentWidget() == self.action_strip:
            self.toolbar.addWidget(self.primary)
            self.primary.show()
        self.stage.dock.setVisible(visible)
        self.stage.place_dock()

    def refresh_settings(self):
        self.dimensions.setVisible(self.resolution.currentData() == "custom")
        self.custom_fps.setVisible(self.fps.currentData() == "custom")
        mode = self.audio_mode.currentData()
        rates = AUDIO_BITRATES_KBPS.get(mode, ())
        self.bitrate.setVisible(bool(rates))
        self.bitrate_label.setVisible(bool(rates))
        if rates and self.bitrate.itemData(0) != rates[0]:
            with QSignalBlocker(self.bitrate):
                self.bitrate.clear()
                for rate in rates:
                    self.bitrate.addItem(f"{rate} kbps", rate)
                self.bitrate.setCurrentIndex(len(rates) - 1)
        self.exported = None
        self.error_text = ""
        self.primary.setText("更换视频" if self.video_path else "选择视频")
        self.primary.setIcon(action_icon("swap" if self.video_path else "import", dark=True))
        self.primary.setToolTip("选择视频预览（Ctrl+O）")
        self.next_video.hide()
        self.folder.hide()
        self.copy_error.hide()
        self.add_sound.setText("移除独立音轨" if self.soundtrack else "添加独立音轨…")
        self.add_sound.setEnabled(mode != "none")
        self.audio_label.setPath("静音" if mode == "none" else
                                 Path(self.soundtrack).name if self.soundtrack else "视频原声")
        if self.soundtrack and mode != "none":
            self.audio_label.setToolTip(self.soundtrack)
        self.change_folder.show()
        self.refresh_path()
        self.stage.setPhase("idle")
        self.stage.setMaster(self.preset.currentData() == "master")
        self.heading.setText("已载入视频" if self.video_path else "拖入视频")
        self.show_dock(not self.video_path or not self.timeline.duration)
        if self.video_path:
            width = self.info.get("display_width") or self.info["width"]
            height = self.info.get("display_height") or self.info["height"]
            rate = float(Fraction(str(self.info["fps_fraction"])))
            codec = (self.info.get("audio_codec") or "").upper()
            sound = "无音轨" if not self.info.get("audio_streams") else codec or "内嵌音轨"
            self.timeline.meta = f"原片   {width} × {height}   ·   {rate:g} fps   ·   {sound}"
            self.message.setText(self.timeline.meta)
        elif self.soundtrack:
            self.message.setPath(f"已选音轨《{Path(self.soundtrack).name}》，请拖入视频。")
        else:
            self.message.setText("可同时拖入音轨，也支持 B 站离线 ZIP")
        self.problem = ""
        self.resolve_audio.hide()
        self.model_hint.hide()
        for field in (self.interpolation, self.sr):
            field.setItemText(0, "自动 · 按片源选择")
        self.detail.setStyleSheet("")
        try:
            self.detail.setText(self.export_plan())
        except ValueError as exc:
            self.problem = str(exc)
            self.detail.setStyleSheet("color: #ffcf99")
            if self.problem.startswith(("未检测到 Atmos", "素材没有音轨")):
                silent = self.problem.startswith("素材没有音轨")
                self.resolve_audio.setText("改为静音" if silent else "改用原音轨")
                self.resolve_audio.show()
            self.detail.setText(self.problem)
        self.export_button.setEnabled(bool(self.video_path) and self.worker is None)
        self.export_button.setText("检查设置" if self.problem else "开始导出")
        self.export_button.setIcon(action_icon("sound" if not self.resolve_audio.isHidden() else "export",
                                               dark=bool(self.video_path)))
        self.export_button.show()

    @staticmethod
    def local_drop(event):
        urls = event.mimeData().urls()
        return bool(urls) and all(u.isLocalFile() for u in urls)

    def dragEnterEvent(self, event):
        if not self.worker and not self.probe and self.local_drop(event):
            if self.drag_heading is None:
                self.drag_heading = self.heading.text()
                self.heading.setText("松开以载入素材")
            self.stage.dock.show()
            self.stage.setDragActive(True)
            event.acceptProposedAction()

    def clear_drag(self):
        self.stage.setDragActive(False)
        if self.drag_heading is not None:
            self.heading.setText(self.drag_heading)
            self.drag_heading = None
            if self.primary.parentWidget() != self.action_strip:
                self.stage.dock.hide()

    def dragLeaveEvent(self, event):
        self.clear_drag()
        event.accept()

    def dropEvent(self, event):
        self.clear_drag()
        if not self.worker and not self.probe and self.local_drop(event):
            self.start_files([u.toLocalFile() for u in event.mimeData().urls()])
            event.acceptProposedAction()

    def show_elapsed(self):
        if self.worker:
            seconds = int(time.monotonic() - self.started_at)
            percent = f"{self.bar.value()}%   ·   " if self.bar.maximum() else ""
            self.timing.setText(f"{percent}{seconds // 60:02d}:{seconds % 60:02d}")

    def set_input_enabled(self, enabled):
        for field in (self.primary, self.next_video, self.parameters, self.preset, self.change_folder,
                      self.timeline, self.resolve_audio):
            field.setEnabled(enabled)
        self.add_sound.setEnabled(enabled and self.audio_mode.currentData() != "none")
        self.export_button.setEnabled(enabled and bool(self.video_path))

    def start_files(self, paths, *, as_audio=False):
        if self.worker or self.probe or not paths:
            return
        self.set_input_enabled(False)
        self.show_dock(True)
        self.heading.setText("正在分析素材")
        self.message.setPath(Path(paths[0]).name)
        self.copy_error.hide()
        self.probe = InputProbe(paths, self, as_audio=as_audio)
        self.probe.finished.connect(self.probe_done)
        self.probe.start()

    def probe_done(self):
        probe, self.probe = self.probe, None
        probe.deleteLater()
        if self.closing:
            probe.resources.close()
            self.close()
            return
        if not probe.error:
            if probe.video:
                self.clear_preview()
                self.resources.close()
                self.resources = probe.resources.pop_all()
                self.video_path, self.prepared_video = probe.original, probe.video
                self.info = probe.info
                if self.exported and not probe.audio:
                    self.soundtrack, self.audio_info = "", None
                self.load_preview(probe.video)
            if probe.audio:
                self.soundtrack, self.audio_info = probe.audio, probe.audio_info
        probe.resources.close()
        self.set_input_enabled(True)
        if probe.error:
            self.error(probe.error)
        else:
            self.refresh_settings()

    def start_export(self):
        if self.worker or self.probe or not self.video_path:
            return
        if self.problem:
            self.error(self.problem)
            if self.resolve_audio.isVisible():
                self.resolve_audio.setFocus()
                self.centralWidget().ensureWidgetVisible(self.resolve_audio)
            return
        options = self.desktop_options()
        bitrate = self.bitrate.currentData() if self.audio_mode.currentData() in AUDIO_BITRATES_KBPS else None
        job = ExportThread(self.prepared_video, self.soundtrack, self.destination, self,
                           original=self.video_path, options=options, bitrate=bitrate,
                           style_analysis=self.info.get("style_analysis"))
        self.worker = job
        self.exported = None
        self.error_text = ""
        self.set_input_enabled(False)
        self.show_dock(True)
        self.stage.setPhase("running")
        self.heading.setText("正在导出")
        self.message.setPath(Path(self.video_path).name)
        self.bar.setRange(0, 0)
        self.bar.reset()
        self.bar.show()
        self.timing.setText("00:00")
        self.timing.show()
        self.started_at = time.monotonic()
        for field in (self.primary, self.next_video, self.folder, self.export_button, self.copy_error):
            field.hide()
        self.stop.setEnabled(True)
        self.stop.show()
        job.stage_text.connect(self.message.setText)
        job.plan_text.connect(self.detail.setText)
        job.progress_value.connect(self.set_progress)
        job.completed.connect(self.done)
        job.failed.connect(self.error)
        job.finished.connect(self.thread_done)
        self.clock.start()
        job.start()

    def set_progress(self, value):
        if value > 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(min(100, max(self.bar.value(), value)))
            self.show_elapsed()

    def done(self, path, report):
        self.exported = Path(path)
        self.model_hint.hide()
        self.stage.setPhase("success")
        options = self.desktop_options()
        audio = options["audio_mode"] if options else None
        self.heading.setText("导出完成")
        self.message.setPath(self.exported.name)
        detail = result_lines(report, audio == "atmos_auto", custom_audio=audio)
        if options is None:
            detail += "\n投稿时请按成片音轨选择音质选项，最终标识以 B站转码结果为准。"
        self.detail.setStyleSheet("")
        self.detail.setText(detail)
        self.primary.setText("播放成片")
        self.primary.setIcon(action_icon("play", dark=True))
        self.primary.setToolTip("用默认播放器打开成片")
        self.next_video.show()
        self.change_folder.hide()
        self.folder.show()

    def error(self, message):
        cancelled = self.worker is not None and self.worker.cancel_event.is_set()
        self.refresh_settings()
        self.show_dock(True)
        self.stage.setPhase("idle" if cancelled else "error")
        self.heading.setText("已取消导出" if cancelled else "请检查导出设置" if self.problem else "处理遇到问题")
        if not cancelled:
            self.error_text = message
            self.copy_error.show()
            self.detail.setText(message if len(message) <= 180 else "处理失败。可复制完整错误详情以排查原因。")
        else:
            self.message.setText(message)

    def thread_done(self):
        job, self.worker = self.worker, None
        self.clock.stop()
        self.bar.hide()
        self.timing.hide()
        self.stop.hide()
        self.primary.show()
        self.set_input_enabled(True)
        self.refresh_path()
        if job:
            job.deleteLater()
        if self.closing:
            self.close()

    def stop_work(self):
        if self.worker:
            self.worker.cancel()
            self.stop.setEnabled(False)
            self.message.setText("正在结束本次导出…")

    def closeEvent(self, event):
        if self.probe:
            self.closing = True
            self.probe.cancel_event.set()
            event.ignore()
        elif self.worker:
            self.closing = True
            if self.worker.using_remote:
                self.worker.detached.set()
                self.message.setText("正在保存远端任务，稍后可再次拖入素材取回。")
            else:
                self.stop_work()
            event.ignore()
        else:
            self.clear_preview()
            self.resources.close()
            event.accept()


def main(argv=None):
    opts = argparse.ArgumentParser(description="8K 杜比工作站")
    opts.add_argument("files", nargs="*")
    opts.add_argument("--output-dir")
    opts.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = opts.parse_args(argv)
    import PyQt5
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    plugins = Path(PyQt5.__file__).resolve().parent / "Qt5" / "plugins"
    if plugins.is_dir():
        QApplication.setLibraryPaths([str(plugins)])
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 12))
    configure_application(app)
    window = SubmissionWindow(args.output_dir)
    use_system_caption(window)
    window.showMaximized()
    if args.smoke:
        QTimer.singleShot(180, app.quit)
    elif args.files:
        QTimer.singleShot(0, lambda: window.start_files(args.files))
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
