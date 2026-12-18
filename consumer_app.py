"""Import media, review the output settings and explicitly start a desktop export."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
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

from PyQt5.QtCore import Qt, QSize, QProcess, QSettings, QSignalBlocker, QStandardPaths, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QCursor, QPainter, QDesktopServices, QFont, QImage, QKeySequence
from PyQt5.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QDoubleSpinBox, QFileDialog,
                             QFrame, QGridLayout, QHBoxLayout, QSpinBox,
                             QLabel, QMainWindow, QMenu, QSlider, QProgressBar, QScrollArea, QShortcut, QSizePolicy,
                             QVBoxLayout, QWidget)

from glass_ui import GlassStage, use_system_caption
from studio_controls import (ExportChoice, StrengthSlider, ShotList, action_icon, bar, button, label, line,
                             timecode, STUDIO_STYLE)
from edit_timeline import EditTimeline, MediaOverview
from preview_player import PreviewPlayer, PreviewProxy, preview_command
from app_identity import APP_NAME, app_icon, configure_application
from bili_archive import prepared_inputs
from consumer_audio import master_audio_plan
from media_style import classify_video, INTERP_NAMES, MOTION_LABELS, RIFE_MODELS, SR_NAMES, STYLE_LABELS
from consumer_picture import RESOLUTIONS, _delivery_size, make_desktop_job, recommend_picture
from pipeline import AUDIO_BITRATES_KBPS, MP4_COPY_CODECS, Pipeline, PipelineCancelled, find_tool
from render_eta import RenderEstimate, duration_label
from quality import inspect_audio, inspect_media, QualityError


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
    title = title or ("8K120_双杜比母版" if master else "弧光")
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


class ReviewProbe(QThread):
    """Check a second local video without replacing or reclassifying the source."""
    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = Path(path)
        self.cancel_event = threading.Event()
        self.error = ""
        self.info = None

    def run(self):
        try:
            self.info = inspect_media(self.path, ffprobe=find_tool("ffprobe"), cancel_event=self.cancel_event)
        except Exception as exc:
            self.error = str(exc) or "无法读取成片"


class ExportThread(QThread):
    stage_text = pyqtSignal(str)
    plan_text = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    stage_started = pyqtSignal(int, float)
    frame_processed = pyqtSignal(int, int, float)
    completed = pyqtSignal(str, object)
    failed = pyqtSignal(str)

    def __init__(self, video, audio, destination, parent, *, options, bitrate=None, style_analysis=None):
        super().__init__(parent)
        self.video, self.audio, self.destination = video, audio, destination
        self.options, self.bitrate = options, bitrate
        self.started_at = time.monotonic()
        self.last_notice = -1.
        self.style_analysis = style_analysis
        self.cancel_event = threading.Event()
        self.pipeline = None

    def render_progress(self, completed, total):
        elapsed = time.monotonic() - self.started_at
        if elapsed - self.last_notice >= .25 or completed == total:
            self.frame_processed.emit(completed, total, elapsed)
            self.last_notice = elapsed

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
            cfg = make_desktop_job(info, video, output="preview.mp4", audio=audio,
                                   style_analysis=self.style_analysis, **self.options)
            title = f"{cfg['width']}x{cfg['height']}_{cfg['target_fps'].replace('/', '-')}fps"
            if cfg["require_atmos"]:
                title = "8K120_双杜比母版" if self.options == DEFAULTS else title + "_双杜比"
            output = next_output(self.destination, video, title=title)
            with tempfile.TemporaryDirectory(prefix="arcframe-", dir=output.parent) as scratch:
                cfg.update(output=str(output), workspace=scratch)
                if cfg["require_atmos"]:
                    cfg.update(dee_path=os.getenv("DOLBY_DEE_PATH", ""), dee_profile=os.getenv("DOLBY_DEE_PROFILE", ""))
                if self.bitrate is not None:
                    cfg["audio_bitrate_kbps"] = self.bitrate
                sound = AUDIO_LABELS[cfg["audio_mode"]]
                plan = cfg["picture_plan"]
                self.plan_text.emit(plan["detail"] + "。\n" + sound)
                self.stage_text.emit(f"{Path(video).name}　·　{cfg['width']} × {cfg['height']}　·　{plan['output_fps']} fps")
                def stage(name, number=1, *_):
                    self.stage_started.emit(number, time.monotonic() - self.started_at)
                    if "RIFE " in name or "超分" in name:
                        self.stage_text.emit(name.split(" ", 1)[-1])
                    elif plan["method"] == "motion_interpolation" and name.startswith("1/"):
                        self.stage_text.emit(f"正在生成中间帧并编码画面　·　目标 {plan['output_fps']} fps")
                    else:
                        self.stage_text.emit(name.split(" ", 1)[-1])
                self.pipeline = Pipeline(cfg, stage=stage, progress=lambda p: self.progress_value.emit(int(p)))
                self.pipeline.render_progress = self.render_progress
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
        engine = INTERP_NAMES.get(plan.get("interpolation"), "RIFE 4.25")
        lines.append(engine + " · 运动插帧")
    elif plan.get("method") == "motion_interpolation":
        lines.append("FFmpeg MCI · 运动插帧")
    enhancement = report.get("export", {}).get("video_super_resolution") or {}
    if enhancement.get("detail"):
        lines.append(enhancement["detail"])
    elapsed = report.get("export", {}).get("elapsed_seconds")
    if elapsed:
        lines.append(f"用时 {elapsed:.1f} 秒")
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


@dataclass(frozen=True)
class ExportPreset:
    title: str
    description: str
    resolution: str
    fps: str
    interpolation: str = "auto"
    sr: str = "auto"
    audio_mode: str = "copy"
    bitrate: int | None = None

    def options(self):
        return dict(resolution=self.resolution, fps=self.fps, interpolation=self.interpolation,
                    sr=self.sr, audio_mode=self.audio_mode)


PRESETS = {
    "master": ExportPreset("8K 120 帧 · 双杜比", "杜比视界 8.4 + 杜比全景声。需要 JOC 音轨或已配置的 Atmos 编码器。",
                           "8k", "120", audio_mode="atmos_auto"),
    "master_copy": ExportPreset("8K 120 帧 · 原声", "自动匹配画面模型，保留原音轨。适合没有全景声的素材。",
                                "8k", "120"),
    "upscale8": ExportPreset("8K 原帧率 · 原声", "只调整画面尺寸和色彩，保留原片的帧率与音轨。",
                             "8k", "source"),
    "smooth4": ExportPreset("4K 120 帧 · 原声", "需要高帧率播放时使用。自动匹配画面模型，保留原音轨。",
                            "4k", "120"),
    "cinema_dolby": ExportPreset("4K 60 帧 · 双杜比", "适合 4K 电视和家庭影院。需要 JOC 音轨或已配置的 Atmos 编码器。",
                                 "4k", "60", audio_mode="atmos_auto"),
    "standard": ExportPreset("4K 60 帧 · 原声", "自动匹配插帧和超分模型，保留原音轨。",
                             "4k", "60"),
    "film": ExportPreset("4K 原帧率 · 原声", "保留原片节奏和音轨，自动选择超分模型。",
                         "4k", "source"),
    "hires": ExportPreset("4K 原帧率 · 无损优先", "保留帧率，优先使用可用的高解析音轨。实际输出取决于音源。",
                          "4k", "source", audio_mode="hires"),
    "qhd": ExportPreset("1440p 60 帧 · 原声", "输出 2560 × 1440 画面，保留原音轨。",
                        "1440p", "60"),
    "light": ExportPreset("1080p 60 帧 · AAC", "自动匹配画面模型，音频编码为 AAC 192 kbps。",
                          "1080p", "60", audio_mode="aac", bitrate=192),
    "review": ExportPreset("720p 原帧率 · 预览", "快速检查构图和声音。使用常规缩放，音频编码为 AAC 128 kbps。",
                           "720p", "source", sr="off", audio_mode="aac", bitrate=128),
    "motion": ExportPreset("原尺寸 120 帧 · 原声", "保持原尺寸，按需提高帧率，保留原音轨。",
                           "source", "120", sr="off"),
    "native": ExportPreset("原尺寸原帧率 · 杜比视界", "沿用原片尺寸、帧率和音轨，输出杜比视界 8.4。按需重新编码。",
                           "source", "source", sr="off"),
}
DEFAULTS = PRESETS["master"].options()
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


class FileCaption(PathLabel):
    """Keep the actual source name centred and its file actions close at hand."""
    def __init__(self, window):
        super().__init__()
        self.window_ui = window
        self.setContentsMargins(28, 0, 28, 0)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.window_ui.video_path or self.width() < 120 or not self.text():
            return
        width = self.fontMetrics().horizontalAdvance(self.text())
        p = QPainter(self)
        action_icon("film").paint(p, (self.width() - width) // 2 - 26, (self.height() - 19) // 2, 19, 19)
        action_icon("down").paint(p, (self.width() + width) // 2 + 8, (self.height() - 14) // 2, 14, 14)

    def mouseReleaseEvent(self, event):
        ui = self.window_ui
        if event.button() != Qt.LeftButton or ui.worker or ui.probe:
            return
        if not ui.video_path:
            ui.choose_next()
            return
        menu = QMenu(self)
        parent = str(Path(ui.video_path).parent)
        menu.addAction("更换视频…", ui.choose_next)
        menu.addAction("载入已有成片对比…", ui.choose_review)
        menu.addAction("打开原片目录", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(parent)))
        menu.addAction("复制原片路径", lambda: QApplication.clipboard().setText(str(ui.video_path)))
        menu.exec_(event.globalPos())
        menu.deleteLater()


class SubmissionWindow(QMainWindow):
    def __init__(self, destination=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(1120, 660)
        self.settings = QSettings("DolbyWorkstationCommunity", "Dolby Workstation")
        self.remember_folder = destination is None
        remembered = self.settings.value("export/folder", "", type=str) if self.remember_folder else ""
        movies = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation) or Path.home() / "Videos"
        self.destination = Path(destination or (remembered if remembered and Path(remembered).is_dir()
                                                else Path(movies) / "弧光"))
        self.soundtrack = ""
        self.exported = None
        self.worker = None
        self.closing = False
        self.started_at = 0
        self.live_estimate = None
        self.error_text = ""
        self.drag_heading = None
        self.preview_process = None
        self.video_path = ""
        self.prepared_video = ""
        self.info = self.audio_info = None
        self.resources = ExitStack()
        self.probe = None
        self.overview = None
        self.resume_overview = False
        self.shot_times = []
        self.preview_exe = self.thumbnail_process = self.pending_seek = None
        self.preview_stream = "V:0"
        self.preview_duration = self.preview_end = 0.
        self.fps_value = 24.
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
        canvas = QWidget()
        canvas.setObjectName("canvas")
        scroll.setWidget(canvas)
        page = QVBoxLayout(canvas)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self.header, row = bar("header", 14, 8)
        page.addWidget(self.header)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(31, 31))
        row.addWidget(logo)
        self.brand = label(APP_NAME, "brand")
        row.addWidget(self.brand)
        self.header_rule = line(True)
        row.addWidget(self.header_rule)
        self.primary = button("open", "导入", "导入视频（Ctrl+O）", self.choose_video, "import")
        row.addWidget(self.primary)
        self.next_video = button("open", "下一个视频", "导入下一个视频", self.choose_next, "import")
        self.next_video.hide()
        row.addWidget(self.next_video)
        self.frame_caption = FileCaption(self)
        self.frame_caption.setObjectName("filename")
        self.frame_caption.setAlignment(Qt.AlignCenter)
        self.frame_caption.setTextFormat(Qt.PlainText)
        self.frame_caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.frame_caption, 1)
        self.panes = {}
        for target, glyph, desc in (("shots", "library", "镜头列表"), ("timeline", "layout", "时间线"),
                                    ("inspector", "view", "导出设置")):
            toggle = button(glyph, "", "显示或隐藏" + desc, self.reflow, size=18)
            toggle.setCheckable(True)
            toggle.setProperty("panel", True)
            toggle.setChecked(True)
            self.panes[target] = toggle
            row.addWidget(toggle)
        row.addWidget(line(True))
        self.export_button = button("send", "开始导出", "开始导出", self.start_export, "export")
        row.addWidget(self.export_button)
        self.stop = button("close", "取消导出", "取消导出", self.stop_work, "import")
        row.addWidget(self.stop)
        self.stop.hide()

        self.workspace = QBoxLayout(QBoxLayout.LeftToRight)
        self.workspace.setSpacing(1)
        page.addLayout(self.workspace, 1)
        self.sidebar = QWidget()
        self.sidebar.setObjectName("panel")
        stack = QVBoxLayout(self.sidebar)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(7)
        self.shot_bar, row = bar()
        self.shot_title = label("镜头", "section")
        row.addWidget(self.shot_title)
        self.count_label = label("0", "muted")
        row.addWidget(self.count_label)
        row.addStretch()
        self.shot_mode = button("rows", "", "在镜头与等距采样之间切换", self.switch_shots)
        self.shot_mode.setCheckable(True)
        row.addWidget(self.shot_mode)
        stack.addWidget(self.shot_bar)
        self.shots = ShotList()
        self.shots.jump.connect(self.seek_preview)
        stack.addWidget(self.shots, 1)
        self.workspace.addWidget(self.sidebar)

        self.viewer = QWidget()
        self.viewer.setMinimumWidth(0)
        view = QVBoxLayout(self.viewer)
        view.setContentsMargins(0, 0, 0, 0)
        view.setSpacing(0)
        self.monitor_bar, row = bar("viewerBar")
        self.make_review_controls(row)
        row.addWidget(line(True))
        self.source_meta = label("", "muted")
        self.source_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.source_meta, 1)
        self.load_result = button("", "对比…", "载入已有成片，与当前原片同步对比", self.choose_review, "flat")
        self.load_result.hide()
        row.addWidget(self.load_result)
        self.view_scale = self.choice("预览缩放", {"1": "适应窗口", "1.5": "放大 1.5 倍", "2": "放大 2 倍"})
        self.view_scale.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.view_scale.setFixedWidth(93)
        self.view_scale.currentIndexChanged.connect(self.scale_view)
        row.addWidget(self.view_scale)
        row.addWidget(line(True))
        self.expand = button("full", "", "仅显示预览，按 Esc 退出", self.reflow)
        self.expand.setCheckable(True)
        row.addWidget(self.expand)
        view.addWidget(self.monitor_bar)
        self.stage = GlassStage()
        self.stage.setAccessibleName("视频预览，按住放大")
        self.stage.importRequested.connect(self.choose_next)
        view.addWidget(self.stage, 1)
        self.workspace.addWidget(self.viewer, 1)
        self.make_status()
        self.make_inspector()
        self.workspace.addWidget(self.inspector)
        self.make_timeline(page)
        self.footer, foot = bar("footer", 20, 10)
        self.change_folder = button("folder", "保存到", "更改保存位置", self.choose_folder, "flat")
        self.folder = button("folder", "打开文件夹", "打开成片目录", self.open_folder, "flat")
        foot.addWidget(self.change_folder)
        foot.addWidget(self.folder)
        self.save_label = PathLabel()
        self.save_label.setObjectName("value")
        self.save_label.setTextFormat(Qt.PlainText)
        self.save_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        foot.addWidget(self.save_label, 1)
        self.summary = label("", "summary")
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        foot.addWidget(self.summary, 2)
        page.addWidget(self.footer)
        self.player = PreviewPlayer(self)
        self.player.frameReady.connect(self.preview_frame)
        self.player.ended.connect(self.pause_preview)
        self.player.failed.connect(self.preview_failed)
        self.player.notice.connect(self.preview_notice)
        self.stage.toggle.connect(self.toggle_play)
        self.stage.step.connect(self.step_preview)
        self.stage.transport.volume.valueChanged.connect(lambda v: self.player.setVolume(v / 100))
        self.player.setVolume(self.stage.transport.volume.value() / 100)
        self.open_shortcut = QShortcut(QKeySequence.Open, self)
        self.open_shortcut.activated.connect(self.choose_next)
        QShortcut(QKeySequence("Esc"), self).activated.connect(self.exit_focus)
        self.setTabOrder(self.primary, self.preset)
        self.setTabOrder(self.preset, self.resolution)
        self.setStyleSheet(STUDIO_STYLE)
        self.reflow()

    def make_review_controls(self, row):
        self.source_title = label("原片", "field")
        row.addWidget(self.source_title)
        self.mode_bar = QFrame()
        self.mode_bar.setObjectName("reviewTabs")
        self.mode_bar.setFixedHeight(29)
        layout = QHBoxLayout(self.mode_bar)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(1)
        self.review_group = QButtonGroup(self.mode_bar)
        self.modes = {}
        for i, (key, title) in enumerate((("source", "原片"), ("split", "并排对比"), ("output", "成片"))):
            item = button("", title, f"{title}（Alt+{i + 1}）",
                          lambda _, mode=key: self.switch_review(mode), "review")
            item.setCheckable(True)
            item.setFocusPolicy(Qt.NoFocus)
            self.review_group.addButton(item)
            self.modes[key] = item
            layout.addWidget(item)
            QShortcut(QKeySequence(f"Alt+{i + 1}"), self).activated.connect(item.click)
        self.modes["source"].setChecked(True)
        row.addWidget(self.mode_bar)
        self.mode_bar.hide()
        self.cuda_unavailable = False
        self.proxy = PreviewProxy(self)
        self.proxy.progress.connect(self.proxy_progress)
        self.proxy.ready.connect(self.proxy_ready)
        self.proxy.failed.connect(self.proxy_failed)
        self.mode = "source"
        self.next_labels = ()
        self.review_file = None
        self.review_info = {}
        self.review_fps = 24.
        self.resume_play = False
        self.proxy_failed_once = False

    def choose_review(self):
        if self.worker or self.probe or not self.prepared_video:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择与原片对照的成片", str(self.destination),
                                              "视频 (*.mp4 *.mov *.mkv *.webm *.m4v *.avi);;所有文件 (*)")
        if path:
            self.open_review(path)

    def open_review(self, path):
        if not self.prepared_video or self.worker or self.probe:
            return
        self.pause_preview()
        self.set_input_enabled(False)
        self.preview_notice("正在读取成片…")
        self.probe = ReviewProbe(path, self)
        self.probe.finished.connect(self.review_probed)
        self.probe.start()

    def review_probed(self):
        probe, self.probe = self.probe, None
        probe.deleteLater()
        if self.closing:
            self.close()
            return
        self.set_input_enabled(True)
        if probe.error:
            self.preview_notice(probe.error)
            return
        if abs((probe.info.get("duration") or 0) - self.preview_duration) > max(.15, 2 / self.fps_value):
            self.preview_notice("片长不符，请选择与原片时长相同的成片")
            return
        self.attach_review(probe.path, probe.info)

    @staticmethod
    def video_label(info):
        width = info.get("display_width") or info.get("width")
        height = info.get("display_height") or info.get("height")
        fps = float(info.get("fps") or Fraction(info.get("fps_fraction") or "24"))
        return f"{width} × {height}   ·   {fps:g} fps"

    def attach_review(self, path, info):
        self.pause_preview()
        self.stop_still()
        self.proxy.cancel()
        self.proxy_failed_once = False
        self.review_file = Path(path)
        self.review_info = info
        self.proxy_percent = 0
        self.review_fps = float(info.get("fps") or Fraction(info.get("fps_fraction") or "24"))
        self.source_title.hide()
        self.mode_bar.show()
        self.load_result.hide()
        self.show_dock(False)
        self.switch_review("split", force=True)

    def drop_review(self):
        self.pause_preview()
        self.stop_still()
        self.proxy.cancel()
        self.review_file = None
        self.review_info = {}
        self.stage.split_labels = self.next_labels = ()
        self.mode = "source"
        self.modes["source"].setChecked(True)
        self.mode_bar.hide()
        self.source_title.show()
        self.timeline.end = self.preview_end

    @staticmethod
    def hdr_type(info):
        if info.get("color_transfer") == "smpte2084":
            return "pq"
        if info.get("color_transfer") == "arib-std-b67" or info.get("dv_compatibility") == 4:
            return "hlg"
        return ""

    def preview_inputs(self, *, exact=False):
        """Video comes from a single shared FFmpeg clock. Never sum both audio tracks."""
        split = self.mode == "split"
        source = self.mode == "source"
        proxy = not source and self.proxy.path and not exact
        result = self.proxy.path if proxy else str(self.review_file or "")
        output_hdr = "" if proxy else self.hdr_type(self.review_info)
        output_fps = self.proxy.fps if proxy else self.review_fps
        info = self.info if source else self.review_info
        path = str(self.prepared_video) if source or split else result
        stream = self.preview_stream if source or split else "V:0"
        audio = (self.soundtrack if source and not self.review_file else "") or (
            str(self.prepared_video) if source else str(self.review_file))
        muted = not (info.get("audio_streams") or info.get("audio_codec") not in (None, "", "none")
                     or (source and not self.review_file and self.soundtrack))
        params = dict(compare_path=result if split else "",
                      hdr=self.hdr_type(self.info) if source or split else output_hdr,
                      compare_hdr=output_hdr,
                      source_fps=self.fps_value if source or split else output_fps,
                      compare_fps=output_fps if split else None,
                      fps=min(60., self.fps_value if source else output_fps))
        return path, stream, str(audio), muted, params

    def update_monitor(self):
        if not self.info:
            return
        if self.mode == "source":
            note = self.video_label(self.info)
        elif self.proxy.busy:
            return
        else:
            note = self.video_label(self.review_info) if self.mode == "output" else "同步播放"
            if self.proxy.path:
                note += f"    ·    预览 {self.proxy.fps:g} fps"
        self.source_meta.setText(note)
        self.source_meta.setToolTip(note if self.mode == "source" else f"{self.review_file}\n{note}")

    def switch_review(self, mode, *, force=False):
        if not self.review_file or self.worker or self.probe:
            self.modes[self.mode].setChecked(True)
            return
        if self.mode == mode and not force:
            return
        resume = self.player.playing or self.resume_play
        self.pause_preview()
        self.stop_still()
        self.mode = mode
        self.modes[mode].setChecked(True)
        self.next_labels = (("原片    " + self.video_label(self.info),
                             "成片    " + self.video_label(self.review_info)) if mode == "split" else ())
        rate = self.fps_value if mode == "source" else self.review_fps
        self.timeline.end = max(0., self.preview_duration - 1 / rate)
        self.timeline.setPosition(self.timeline.confirmed)
        self.timeline.confirmed = self.timeline.position
        self.update_time(self.timeline.position)
        self.update_monitor()
        if mode != "source":
            width, height = (self.review_info.get(k) or 0 for k in ("width", "height"))
            if (not self.proxy.path and not self.proxy.busy and not self.proxy_failed_once
                    and width * height * self.review_fps > 3840 * 2160 * 30):
                self.proxy_progress(0)
                self.proxy.prepare(str(self.review_file), self.preview_duration,
                                   hdr=self.hdr_type(self.review_info), fps=min(60., self.review_fps),
                                   directory=self.destination if self.destination.is_dir() else None)
            elif self.proxy.busy:
                self.proxy_progress(getattr(self, "proxy_percent", 0))
        self.resume_play = resume
        self._read_preview(self.timeline.position)

    def proxy_progress(self, percent):
        self.proxy_percent = percent
        if self.mode != "source":
            self.preview_notice(f"准备流畅预览   {percent}%")

    def proxy_ready(self, path):
        if not self.review_file or self.mode == "source" or self.worker or self.probe:
            return
        self.update_monitor()
        if not self.player.playing:
            self.stop_still()
            self._read_preview(self.timeline.position)

    def proxy_failed(self, reason):
        self.proxy_failed_once = True
        if self.mode != "source":
            self.preview_notice(reason + "，使用原文件预览")
            if self.resume_play and not self.preview_process:
                self.resume_play = False
                self.toggle_play()

    def stop_still(self):
        self.pending_seek = None
        process = self.preview_process or self.thumbnail_process
        self.preview_process = self.thumbnail_process = None
        if process is not None:
            process.kill()
            process.waitForFinished(800)

    def make_status(self):
        self.stage.dock.installEventFilter(self.stage)
        box = QVBoxLayout(self.stage.dock)
        box.setContentsMargins(18, 13, 18, 13)
        box.setSpacing(8)
        self.heading = info_label("heading")
        self.message = info_label("message", PathLabel)
        for text in (self.heading, self.message):
            text.setAlignment(Qt.AlignCenter)
            box.addWidget(text)
        self.import_here = button("plus", "选择视频", "选择视频", self.choose_next, "import")
        box.addWidget(self.import_here, 0, Qt.AlignCenter)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("导出进度")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        self.timing = label("", "timing")
        self.timing.setAlignment(Qt.AlignCenter)
        box.addWidget(self.bar)
        box.addWidget(self.timing)
        self.timing.hide()
        self.bar.hide()

    def make_inspector(self):
        self.inspector = QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setFrameShape(QFrame.NoFrame)
        self.inspector.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inspector.setMinimumWidth(0)
        panel = QWidget()
        panel.setObjectName("panel")
        self.inspector.setWidget(panel)
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.settings_bar, row = bar("panelBar", 20)
        row.addWidget(label("导出设置", "section"))
        row.addStretch()
        self.reset = button("reset", "", "恢复 8K 120 帧双杜比和自动模型", self.reset_settings)
        row.addWidget(self.reset)
        column.addWidget(self.settings_bar)
        self.controls = QVBoxLayout()
        self.controls.setContentsMargins(20, 14, 20, 9)
        self.controls.setSpacing(5)
        column.addLayout(self.controls)
        titles = {key: preset.title for key, preset in PRESETS.items()}
        self.preset = self.choice("参数预设", {**titles, "custom": "自定义"})
        self.preset.setObjectName("preset")
        self.preset.setFixedHeight(32)
        for key, preset in PRESETS.items():
            self.preset.setItemData(self.preset.findData(key), preset.description, Qt.ToolTipRole)
        self.controls.addWidget(self.preset)
        self.recommendation = None
        self.suggestion = QWidget()
        suggest = QGridLayout(self.suggestion)
        suggest.setContentsMargins(2, 3, 0, 1)
        suggest.setColumnStretch(0, 1)
        suggest.setVerticalSpacing(1)
        suggest.setHorizontalSpacing(5)
        self.recommend_title = label("", "recommendTitle")
        self.recommend_reason = info_label("recommendReason")
        self.recommend_button = button("", "应用", "只应用推荐的分辨率和帧率", self.apply_recommendation, "apply")
        suggest.addWidget(self.recommend_title, 0, 0)
        suggest.addWidget(self.recommend_reason, 1, 0, 1, 2)
        suggest.addWidget(self.recommend_button, 0, 1)
        self.controls.addWidget(self.suggestion)
        self.parameters = QWidget()
        self.groups = QVBoxLayout(self.parameters)
        self.groups.setContentsMargins(0, 5, 0, 0)
        self.groups.setSpacing(3)
        self.controls.addWidget(self.parameters)
        self.sections = []
        self.resolution = self.choice("分辨率", {
            "8k": "8K   ·   7680 × 4320", "4k": "4K   ·   3840 × 2160",
            "1440p": "1440p   ·   2560 × 1440", "1080p": "1080p   ·   1920 × 1080",
            "720p": "720p   ·   1280 × 720", "source": "跟随原片", "custom": "自定义尺寸…",
        })
        self.resolution.setToolTip("所选尺寸为上限，实际输出按原片比例计算，尺寸会自动适配横竖屏。")
        self.aspect = self.choice("画幅", {"source": "沿用原片比例", "canvas": "固定画布 · 补边"})
        self.aspect.setToolTip("沿用原片比例不加黑边。固定画布会等比缩放并居中补边。")
        self.fps = self.choice("帧率", {
            "120": "120 fps", "120000/1001": "119.88 fps", "100": "100 fps", "60": "60 fps",
            "60000/1001": "59.94 fps", "50": "50 fps", "48": "48 fps", "48000/1001": "47.952 fps",
            "30": "30 fps",
            "30000/1001": "29.97 fps", "25": "25 fps", "24": "24 fps", "24000/1001": "23.976 fps",
            "source": "跟随原片", "custom": "自定义帧率…",
        })
        self.interpolation = self.choice("插帧模型", {
            "auto": "自动 · 按片源选择", "rife425": "RIFE 4.25 · 动画 / 快速运动",
            "rife425_lite": "RIFE 4.25 Lite · 长片 / 低算力",
            "rife426": "RIFE 4.26 · 运动细节对照",
            "rife46": "RIFE 4.6 · 轻量插帧 / 动画预览",
            "mci": "FFmpeg MCI · 实拍 / 常规运动",
        })
        self.interpolation.setToolTip("提高帧率时生效。RIFE 估计物体运动，MCI 使用 FFmpeg 运动补偿。")
        self.sr = self.choice("画面超分", {
            "auto": "自动 · 按片源选择", "animesr_v2": "AnimeSR v2 · 二维动画 / 线稿",
            "realesr_animevideo_v3": "AnimeVideo v3 · 番剧 / 快速放大",
            "realesrgan_x4plus_anime": "ESRGAN Anime · 插画 / 动画单帧",
            "realcugan_se": "Real-CUGAN SE · 动画 / 保留噪点",
            "realcugan_se_conservative": "CUGAN 保守 · 轻度修复 / 纹理",
            "realesrgan_x4plus": "Real-ESRGAN · 实拍 / 三维",
            "off": "关闭 · 仅缩放，保留原有质感",
        })
        for field in (self.interpolation, self.sr):
            field.setObjectName("model")
        self.sr.setToolTip("AnimeSR v2 利用相邻帧恢复线条。AnimeVideo v3 支持 2、3、4 倍推理。"
                           "两种 Real-CUGAN 模型固定 2 倍推理。Real-ESRGAN x4plus 的动画版和通用版均为逐帧 4 倍放大。")
        for key in ("realcugan_se", "realcugan_se_conservative"):
            self.sr.setItemData(self.sr.findData(key), "固定 2 倍推理，再适配输出尺寸。", Qt.ToolTipRole)
        self.audio_mode = self.choice("音频方式", AUDIO_LABELS)
        self.dimensions = QWidget()
        dims = QHBoxLayout(self.dimensions)
        dims.setContentsMargins(0, 0, 0, 0)
        dims.setSpacing(4)
        self.pixel_width, self.pixel_height = QSpinBox(), QSpinBox()
        for field, title, lower, initial in ((self.pixel_width, "宽度", 64, 1920), (self.pixel_height, "高度", 48, 1080)):
            field.setAccessibleName(title)
            field.setRange(lower, 7680)
            field.setValue(initial)
            field.setSingleStep(2)
            field.valueChanged.connect(self.settings_edited)
            dims.addWidget(field, 1)
        dims.insertWidget(1, label("×", "muted"))
        self.custom_fps = QDoubleSpinBox()
        self.custom_fps.setAccessibleName("自定义帧率")
        self.custom_fps.setDecimals(3)
        self.custom_fps.setRange(.001, 240)
        self.custom_fps.setValue(120)
        self.custom_fps.setSuffix(" fps")
        self.custom_fps.valueChanged.connect(self.settings_edited)
        self.bitrate = self.choice("音频码率", {})
        self.bitrate_label = label("码率", "caption")
        self.bitrate.currentIndexChanged.connect(self.settings_edited)
        self.resolution.setObjectName("resolution")
        self.audio_label = PathLabel()
        self.audio_label.setObjectName("value")
        self.audio_label.setTextFormat(Qt.PlainText)
        self.audio_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.add_sound = button("", "原片音轨", "添加独立音轨", self.choose_sound, "track")
        self.model_hint = info_label("modelHint")
        self.detail = info_label("detail")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.video_grid = self.section("视频", "HEVC 10-bit   ·   Dolby Vision 8.4")
        self.model_grid = self.section("画面增强")
        self.sound_grid = self.section("音频")
        for grid, row, title, widget in (
                (self.video_grid, 0, "分辨率", self.resolution), (self.video_grid, 2, "画幅", self.aspect),
                (self.video_grid, 3, "帧率", self.fps),
                (self.model_grid, 0, "插帧", self.interpolation), (self.model_grid, 1, "超分", self.sr),
                (self.sound_grid, 1, "输出", self.audio_mode)):
            grid.addWidget(label(title, "caption"), row, 0)
            grid.addWidget(widget, row, 1)
            widget.currentIndexChanged.connect(self.settings_edited)
        self.video_grid.addWidget(self.dimensions, 1, 1)
        self.video_grid.addWidget(self.custom_fps, 4, 1)
        self.make_tuning()
        self.model_grid.addWidget(self.model_hint, 5, 0, 1, 2)
        self.sound_grid.addWidget(label("音轨", "caption"), 0, 0)
        track = QHBoxLayout()
        track.setSpacing(4)
        track.addWidget(self.audio_label, 1)
        track.addWidget(self.add_sound)
        self.sound_grid.addLayout(track, 0, 1)
        self.sound_grid.addWidget(self.bitrate_label, 2, 0)
        self.sound_grid.addWidget(self.bitrate, 2, 1)
        self.controls.addWidget(self.detail)
        self.resolve_audio = button("", "", "应用建议的音频设置", self.use_source_audio, "import")
        self.controls.addWidget(self.resolve_audio, 0, Qt.AlignLeft)
        self.copy_error = button("", "复制错误详情", "复制错误详情",
                                 lambda: QApplication.clipboard().setText(self.error_text), "import")
        self.controls.addWidget(self.copy_error, 0, Qt.AlignLeft)
        column.addStretch()
        self.preset.currentIndexChanged.connect(self.apply_preset)

    def make_tuning(self):
        strip = QFrame()
        strip.setObjectName("reviewTabs")
        row = QHBoxLayout(strip)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(1)
        self.performance_group = QButtonGroup(strip)
        self.performance_buttons = {}
        for key, title, hint in (
                ("speed", "速度", "动画自动优先轻量模型，手选模型不变。x265 veryfast · CRF 20"),
                ("balanced", "均衡", "根据画面变化和放大倍率选模型。x265 fast · CRF 18"),
                ("quality", "画质", "AnimeVideo v3 使用 4 倍推理，编码更精细。x265 medium · CRF 16")):
            item = button("", title, hint, self.settings_edited, "review")
            item.setCheckable(True)
            item.setProperty("mode", key)
            self.performance_group.addButton(item)
            self.performance_buttons[key] = item
            row.addWidget(item, 1)
        self.performance_buttons["balanced"].setChecked(True)
        self.model_grid.addWidget(label("性能", "caption"), 2, 0)
        self.model_grid.addWidget(strip, 2, 1)

        def amount(row, title, hint):
            box = QWidget()
            line = QHBoxLayout(box)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(5)
            caption = label(title, "caption")
            caption.setFixedWidth(53)
            slider = StrengthSlider(title, hint)
            value = label("100%", "strengthValue")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setFixedWidth(36)
            slider.sliderMoved.connect(lambda n: value.setText(f"{n}%"))
            slider.valueChanged.connect(lambda n: value.setText(f"{n}%"))
            slider.valueChanged.connect(self.settings_edited)
            line.addWidget(caption)
            line.addWidget(slider, 1)
            line.addWidget(value)
            box.setToolTip(slider.toolTip())
            self.model_grid.addWidget(box, row, 0, 1, 2)
            return box, slider, value

        self.strength_row, self.strength, self.strength_value = amount(
            3, "超分强度", "0% 跳过模型，100% 完全使用模型结果，中间值保留部分原片质感。")
        self.pan_row, self.pan_strength, self.pan_value = amount(
            4, "慢移修正", "二维动画使用 RIFE 插至三倍帧率以上时，修正慢速平移的节奏。0% 关闭修正。")
        self.pan_row.hide()

    def section(self, title, note=""):
        self.groups.addWidget(line())
        body = QWidget()
        grid = QGridLayout(body)
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(0, 49)
        grid.setContentsMargins(19, 0, 0, 5)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)

        def toggle(checked):
            body.setVisible(checked)
            section.setIcon(action_icon("down" if checked else "up"))

        section = button("down", title, "展开或折叠" + title, toggle, "section", 14)
        section.setCheckable(True)
        section.setChecked(True)
        if note:
            meta = label(note, "readonly")
            meta.setAttribute(Qt.WA_TransparentForMouseEvents)
            header = QHBoxLayout(section)
            header.setContentsMargins(58, 0, 6, 0)
            header.addWidget(meta, 1, Qt.AlignRight | Qt.AlignVCenter)
        self.groups.addWidget(section)
        self.groups.addWidget(body)
        self.sections.append((section, body))
        return grid

    def make_timeline(self, page):
        self.tools, row = bar("timelineTools", 20, 10)
        self.tool_title = label("时间线", "section")
        cut = QLabel()
        cut.setPixmap(action_icon("cut").pixmap(21, 21))
        row.addWidget(cut)
        row.addWidget(self.tool_title)
        row.addWidget(line(True))
        self.wave = button("waveform", "", "显示或隐藏音频波形", self.wave_toggle)
        self.wave.setCheckable(True)
        self.wave.setChecked(True)
        row.addWidget(self.wave)
        row.addStretch(1)
        self.current = label("", "current")
        self.total = label("", "timing")
        row.addWidget(self.current)
        row.addWidget(self.total)
        row.addStretch(1)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setFixedWidth(81)
        self.zoom.setRange(0, 35)
        self.zoom.setAccessibleName("时间线缩放")
        self.timeline = EditTimeline()
        self.timeline.seekRequested.connect(self.seek_preview)
        self.timeline.hovered.connect(self.stage.show_sample)
        self.zoom.valueChanged.connect(lambda n: self.timeline.setZoom(1 + n / 5))
        self.zoom_out = button("minus", "", "缩小时间线", lambda: self.zoom.setValue(self.zoom.value() - 5), size=17)
        self.zoom_in = button("plus", "", "放大时间线", lambda: self.zoom.setValue(self.zoom.value() + 5), size=17)
        row.addWidget(self.zoom_out)
        row.addWidget(self.zoom)
        row.addWidget(self.zoom_in)
        row.addWidget(line(True))
        row.addWidget(button("controls", "", "时间线显示设置", self.timeline_menu))
        page.addWidget(self.tools)
        page.addWidget(self.timeline)
        self.update_time(0.)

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

    def wave_toggle(self, active):
        self.timeline.setWaveVisible(active)

    def timeline_menu(self):
        menu = QMenu(self)
        action = menu.addAction("显示音频波形")
        action.setCheckable(True)
        action.setChecked(self.wave.isChecked())
        action.triggered.connect(self.wave.click)
        menu.addAction("显示完整时间线", lambda: self.zoom.setValue(0))
        menu.addAction("回到片头", lambda: self.seek_preview(0.))
        menu.exec_(QCursor.pos())
        menu.deleteLater()

    def reset_settings(self):
        for section, body in self.sections:
            if not section.isChecked():
                section.click()
        if self.preset.currentData() == "master":
            self.apply_preset()
        else:
            self.preset.setCurrentIndex(self.preset.findData("master"))

    def scale_view(self):
        self.stage.zoom = float(self.view_scale.currentData())
        self.stage.update()
        self.stage.transport.update()

    def exit_focus(self):
        self.expand.setChecked(False)
        self.reflow()

    def reflow(self, *_):
        w, h = self.width(), self.height()
        focus = self.expand.isChecked()
        small, short = w < 810, h < 820
        self.header.layout().setContentsMargins(8 if small else 14, 0, 8 if small else 14, 0)
        self.header.layout().setSpacing(4 if small else 8)
        self.header.setFixedHeight(45 if short else 50)
        self.total.setVisible(not small)
        self.tools.layout().setSpacing(5 if small else 10)
        self.controls.setContentsMargins(12 if short else 16, 6 if short else 10, 12 if short else 16, 5)
        self.controls.setSpacing(2 if short else 4)
        self.groups.setSpacing(1 if short else 2)
        for section, body in self.sections:
            body.layout().setVerticalSpacing(0 if short else 2)
            section.setFixedHeight(23 if short else 26)
        for field in (self.resolution, self.aspect, self.fps, self.interpolation, self.sr, self.audio_mode, self.bitrate):
            field.setMinimumHeight(23 if short else 26)
        self.footer.setFixedHeight(32 if short else 37)
        self.brand.setVisible(w >= 750)
        self.header_rule.setVisible(w >= 750)
        self.summary.setVisible(w >= 740)
        self.panes["shots"].setVisible(w >= 980)
        self.sidebar.setVisible(w >= 980 and self.panes["shots"].isChecked() and not focus)
        self.sidebar.setFixedWidth(max(165, min(226, round(w * .126))))
        self.inspector.setVisible(not focus and self.panes["inspector"].isChecked())
        self.workspace.setDirection(QBoxLayout.TopToBottom if small else QBoxLayout.LeftToRight)
        self.inspector.setMinimumWidth(0 if small else min(352, max(285, round(w * .202))))
        self.inspector.setMaximumWidth(16777215 if small else self.inspector.minimumWidth())
        self.inspector.setMinimumHeight(530 if small else 220)
        self.viewer.setMinimumHeight((260 if small else 210) if not focus else 240)
        self.viewer.setMaximumHeight(max(260, int(w * .55) + 48) if small and not focus else 16777215)
        for bar_widget in (self.settings_bar, self.shot_bar, self.monitor_bar, self.tools):
            bar_widget.setFixedHeight(35 if short else 39)
        self.tool_title.setVisible(not small)
        self.tools.layout().setContentsMargins(10 if small else 20, 0, 10 if small else 20, 0)
        for control in (self.zoom_in, self.zoom_out, self.zoom):
            control.setVisible(not small)
        self.tools.setVisible(not focus and self.panes["timeline"].isChecked())
        self.timeline.setVisible(not focus and self.panes["timeline"].isChecked())
        self.timeline.setFixedHeight(max(100, min(174, round(h * .156))) if not short else 106)
        self.footer.setVisible(not focus)
        self.stage.place_dock()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "footer"):
            self.reflow()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not event.modifiers():
            self.toggle_play()
        elif event.key() in (Qt.Key_Left, Qt.Key_Right) and not event.modifiers():
            self.step_preview(1 if event.key() == Qt.Key_Right else -1)
        else:
            super().keyPressEvent(event)

    def update_time(self, seconds):
        fps = self.fps_value if self.mode == "source" else self.review_fps
        self.current.setText(timecode(seconds, fps))
        self.total.setText(" /   " + timecode(self.timeline.duration, fps))

    def preview_frame(self, image, seconds):
        self.stage.split_labels = self.next_labels
        self.stage.setFrame(image)
        self.timeline.setPosition(seconds)
        self.timeline.confirmed = self.timeline.position
        self.shots.select_time(self.timeline.position)
        self.update_time(self.timeline.position)

    def pause_preview(self):
        self.resume_play = False
        self.player.stop()
        self.stage.transport.set_playing(False)

    def toggle_play(self):
        if self.worker or self.probe or not self.stage.fit_frame or not self.prepared_video:
            return
        if self.player.playing or self.resume_play:
            self.pause_preview()
            return
        if self.preview_process or (self.mode != "source" and self.proxy.busy):
            self.resume_play = True
            self.stage.transport.set_playing(True)
            return
        self.pending_seek = None
        start = self.timeline.confirmed
        if self.preview_duration and start >= self.timeline.end - .0001:
            start = 0.
        path, stream, audio, muted, params = self.preview_inputs()
        self.stage.transport.set_playing(True)
        self.player.play(path, start, self.preview_duration, stream, audio, muted, **params)

    def step_preview(self, direction):
        fps = self.fps_value if self.mode == "source" else self.review_fps
        tick = int(self.timeline.position * fps + 1e-6) + direction
        self.seek_preview(tick / fps, exact=True)

    def preview_notice(self, reason):
        self.source_meta.setToolTip(reason)
        self.source_meta.setText(reason)

    def preview_failed(self, reason):
        self.pause_preview()
        self.preview_notice(reason)

    def switch_shots(self, *_):
        samples = self.shot_mode.isChecked()
        self.shot_mode.setIcon(action_icon("cut" if samples else "rows"))
        self.shot_title.setText("采样" if samples else "镜头")
        times = self.shot_times
        if samples and self.preview_duration:
            times = [self.preview_duration * i / self.timeline.count for i in range(self.timeline.count)]
        self.shots.load(times, self.fps_value, self.preview_exe, self.prepared_video, self.preview_stream)
        self.shots.select_time(self.timeline.confirmed)
        self.count_label.setText(str(len(times)))

    def set_shots(self, times):
        if self.sender() is not self.overview:
            return
        self.shot_times = times
        if len(times) == 1 and self.preview_duration > 180:
            self.shot_mode.setChecked(True)
        self.timeline.setShots(times)
        self.switch_shots()

    def set_waveform(self, samples):
        if self.sender() is self.overview:
            self.timeline.setWaveform(samples)
            self.wave.setToolTip("显示或隐藏音频波形" if samples else "没有可用的预览波形")

    def overview_done(self):
        work = self.sender()
        if self.overview is work:
            self.overview = None
        work.deleteLater()

    def stop_overview(self):
        work, self.overview = self.overview, None
        if work is not None:
            work.cancel()
            work.wait()

    def start_overview(self):
        self.stop_overview()
        if not self.prepared_video or not self.preview_exe:
            return
        self.overview = MediaOverview(self.prepared_video, self.info, self.soundtrack, self)
        self.overview.shotsReady.connect(self.set_shots)
        self.overview.waveReady.connect(self.set_waveform)
        self.overview.finished.connect(self.overview_done)
        self.overview.start()

    def load_preview(self, path):
        """Prioritize the first frame. Never scan an entire film for the strip."""
        self.preview_path = Path(path)
        self.frame_caption.setPath(f"{Path(self.video_path).name} · 预览加载中")
        try:
            self.preview_exe = find_tool("ffmpeg")
        except (OSError, RuntimeError):
            self.preview_exe = None
        if not isinstance(self.preview_exe, (str, Path)):
            self.frame_caption.setPath(f"{Path(self.video_path).name} · 预览不可用")
            return
        info = self.info or {}
        self.preview_duration = max(0., float(info.get("duration") or 0))
        self.preview_end = max(0., self.preview_duration - 1 / float(info.get("fps") or 24))
        self.fps_value = max(.001, float(info.get("fps") or 24))
        self.preview_stream = (info.get("stream") or {}).get("index", "V:0")
        self.thumbnail_process = self.pending_seek = None
        self.next_thumbnail = 1
        self.timeline.reset(self.preview_duration, self.preview_end)
        self.update_time(0.)
        self.shot_times = [0.]
        self.switch_shots()
        self._read_preview(0., 0)

    def seek_preview(self, seconds, *, exact=False):
        if not getattr(self, "preview_duration", 0) or self.worker or self.probe:
            return
        self.pause_preview()
        seconds = min(self.timeline.end, max(0., seconds))
        self.timeline.setPosition(seconds)
        self.update_time(seconds)
        if self.preview_process or self.thumbnail_process:
            # Coalesce a drag into the latest position. Keep the first frame for tile 0.
            self.pending_seek = (seconds, exact)
            if self.thumbnail_process:
                self.thumbnail_process.kill()
            return
        self._read_preview(seconds, exact=exact)

    def _read_preview(self, seconds, index=None, *, exact=False, cpu=False):
        """Decode a single frame. Index 0 doubles as the first full-size preview."""
        process = QProcess(self)
        if index:
            self.thumbnail_process = process
        else:
            self.preview_process = process
        timeout = QTimer(process)
        timeout.setSingleShot(True)
        timeout.timeout.connect(process.kill)
        direct = (self.mode != "source" and not index and (exact or not self.proxy.path)
                  and (self.review_info.get("width") or 0) * (self.review_info.get("height") or 0) >= 3840 * 2160)
        cuda = direct and not cpu and not self.cuda_unavailable
        timeout.start(45000 if direct else 10000)

        def finish(*_):
            timeout.stop()
            process.deleteLater()
            if process not in (self.preview_process, self.thumbnail_process):
                return  # Closed or replaced while decoding.
            self.preview_process = self.thumbnail_process = None
            image = QImage.fromData(bytes(process.readAllStandardOutput()), "PNG")
            if (image.isNull() and cuda and self.pending_seek is None and not self.worker and not self.closing):
                self.cuda_unavailable = True
                self._read_preview(seconds, index, exact=exact, cpu=True)
                return
            if not index:
                if not image.isNull():
                    self.preview_frame(image, seconds)
                    self.frame_caption.setPath(Path(self.video_path).name)
                else:
                    self.timeline.restorePosition()
                    self.update_time(self.timeline.confirmed)
                    note = "跳转失败" if self.stage.fit_frame else "预览不可用"
                    self.frame_caption.setPath(f"{Path(self.video_path).name} · {note}")
            if index is not None and self.preview_duration and not image.isNull():
                tile = image.scaled(192, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.timeline.setThumbnail(index, tile)
                self.next_thumbnail = index + 1
            if self.worker or self.closing:
                self.pending_seek = None
                return
            if self.pending_seek is not None:
                target, self.pending_seek = self.pending_seek, None
                self._read_preview(target[0], exact=target[1])
            elif self.resume_play and not index and not (self.mode != "source" and self.proxy.busy):
                self.resume_play = False
                self.toggle_play()
            elif not image.isNull():
                self.continue_thumbnails()

        process.finished.connect(finish)
        process.errorOccurred.connect(lambda err: finish() if err == QProcess.FailedToStart else None)
        if not index:
            path, stream, _, _, params = self.preview_inputs(exact=exact)
            args = preview_command(path, seconds, stream, still=True, width=1440, height=900, cuda=cuda, **params)
            process.start(str(args[0]), [str(v) for v in args[1:]])
            return
        size = "192:128"
        process.start(str(self.preview_exe), [
            "-nostdin", "-v", "error", "-ss", f"{seconds:.6f}", "-threads", "2", "-i", str(self.preview_path),
            "-map", f"0:{self.preview_stream}", "-frames:v", "1", "-filter_threads", "1", "-vf",
            f"scale={size}:force_original_aspect_ratio=decrease", "-threads", "1", "-pix_fmt", "rgb24",
            "-c:v", "png", "-f", "image2pipe", "pipe:1"])

    def continue_thumbnails(self):
        if not self.preview_duration or self.preview_process or self.thumbnail_process:
            return
        i = self.next_thumbnail
        if i < self.timeline.count:
            self._read_preview(min(self.preview_end, i * self.preview_duration / self.timeline.count), i)

    def clear_preview(self):
        self.pause_preview()
        self.drop_review()
        self.stop_overview()
        self.shots.load([])
        self.shot_times = []
        self.shot_mode.setChecked(False)
        self.preview_duration = 0
        self.timeline.reset(0)
        self.stage.setFrame()
        self.frame_caption.setText("")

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
            self.pause_preview()
            self.soundtrack, self.audio_info = "", None
            self.start_overview()
            self.refresh_settings()
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择要配入的音轨")
        if path:
            self.start_files([path], as_audio=True)

    def apply_recommendation(self):
        rec = self.recommendation
        if self.worker or self.probe or not rec:
            return
        # Keep the selected models, soundtrack, codec, bitrate and destination intact.
        with (QSignalBlocker(self.resolution), QSignalBlocker(self.fps),
              QSignalBlocker(self.pixel_width), QSignalBlocker(self.pixel_height)):
            size = self.resolution.findData(rec["resolution"])
            if size < 0:
                size = self.resolution.findData("custom")
                self.pixel_width.setValue(rec["width"])
                self.pixel_height.setValue(rec["height"])
            self.resolution.setCurrentIndex(size)
            self.fps.setCurrentIndex(self.fps.findData(rec["fps"]))
        self.settings_edited()

    def show_recommendation(self):
        rec = self.recommendation
        self.suggestion.setVisible(bool(rec))
        if not rec:
            return
        rate = float(Fraction(rec["target_fps"]))
        title = f"推荐   {rec['width']} × {rec['height']}  ·  {rate:.3f}".rstrip("0").rstrip(".") + " fps"
        self.recommend_title.setText(title)
        self.recommend_reason.setText(rec["reason"])
        self.suggestion.setToolTip(title + "\n" + rec["reason"] + "。仅调整尺寸和帧率。")
        options = self.desktop_options()
        matched = all(options[key] == rec[key] for key in ("resolution", "fps"))
        self.recommend_button.setText("已应用" if matched else "应用")
        self.recommend_button.setEnabled(not matched)

    def apply_preset(self):
        preset = PRESETS.get(self.preset.currentData())
        if preset:
            with QSignalBlocker(self.aspect):
                self.aspect.setCurrentIndex(0)
            self.performance_buttons["balanced"].setChecked(True)
            for slider, value_label in ((self.strength, self.strength_value), (self.pan_strength, self.pan_value)):
                with QSignalBlocker(slider):
                    slider.setValue(100)
                value_label.setText("100%")
            for name, value in preset.options().items():
                field = getattr(self, name)
                with QSignalBlocker(field):
                    field.setCurrentIndex(field.findData(value))
        self.refresh_settings()

    def settings_edited(self):
        if self.preset.currentData() != "custom":
            self.preset.setCurrentIndex(self.preset.findData("custom"))
        else:
            self.refresh_settings()

    def desktop_options(self):
        options = {name: getattr(self, name).currentData() for name in DEFAULTS}
        if options["resolution"] == "custom":
            options["resolution"] = f"{self.pixel_width.value()}x{self.pixel_height.value()}"
        if options["fps"] == "custom":
            options["fps"] = f"{self.custom_fps.value():.3f}".rstrip("0").rstrip(".")
        return options

    def job_options(self):
        options = self.desktop_options()
        mode = self.performance_group.checkedButton().property("mode")
        if mode != "balanced":
            options["performance"] = mode
        if self.strength.value() != 100 and options["sr"] != "off":
            options["strength"] = self.strength.value()
        if self.pan_strength.value() != 100:
            options["pan_strength"] = self.pan_strength.value()
        if self.resolution.currentData() == "custom" or self.aspect.currentData() == "canvas":
            options["fit_source"] = self.aspect.currentData() == "source"
        return options

    def export_plan(self):
        options = self.job_options()
        mode = options["audio_mode"]
        self.pan_row.hide()
        self.strength_row.setVisible(options["sr"] != "off" and options["resolution"] != "source")
        if not self.info:
            preset = PRESETS.get(self.preset.currentData())
            return preset.description if preset else "本机导出杜比视界 8.4。选择视频后可预览导出规格。"
        analysis = self.info.get("style_analysis") or {}
        cfg = make_desktop_job(self.info, self.prepared_video, output="preview.mp4",
                               audio=self.soundtrack, style_analysis=analysis, **options)
        plan = cfg["picture_plan"]
        style = STYLE_LABELS.get(analysis.get("style"), STYLE_LABELS["unknown"])
        if analysis.get("mixed_graphics"):
            style = "二维 / 三维待定"
        elif analysis.get("artwork"):
            style = "插画" if analysis["artwork"] == "illustration" else "漫画"
        motion = INTERP_NAMES[plan["interpolation"]]
        enhancement = SR_NAMES[plan["sr_method"]] if plan["resize"] != "native" else "原尺寸"
        notes = list(plan["model_notes"])
        self.pan_row.setVisible(plan["pan_available"])
        if not self.strength.value() and options["sr"] != "off" and plan["resize"] == "upscale":
            notes.append("强度为 0%，跳过超分模型")
        elif plan["sr_method"] == "native":
            self.strength_row.hide()
        if (plan["interpolation"] in RIFE_MODELS and plan["source_fps"] == "24000/1001"
                and plan["output_fps"] == "120"):
            notes.append("23.976 fps 原片选 119.88 fps 可用整倍数加速")
        for field, method in ((self.interpolation, motion), (self.sr, enhancement)):
            if field.currentData() == "auto":
                field.setItemText(0, "自动   ·   " + method)
        selected = f"{style}   ·   {motion}   /   {enhancement}"
        if "auto" in (options["interpolation"], options["sr"]) and analysis.get("samples"):
            parts = [style]
            if analysis.get("motion") in MOTION_LABELS:
                parts.append(MOTION_LABELS[analysis["motion"]])
            if plan.get("model_scale"):
                scale = plan["model_scale"]
                target = max(out / src for out, src in zip(plan["active_size"], plan["source_size"]))
                parts.append(f"{scale}× 推理" if target <= scale + .01 else f"{scale}× 后放至 {target:.3g}×")
            selected = " · ".join(parts)
            why = plan["auto_reasons"]
            if why and not notes:
                selected += "\n" + " · ".join(why[k] for k in ("interpolation", "sr") if k in why)
        if analysis.get("reason") and "auto" in (options["interpolation"], options["sr"]):
            notes.append(analysis["reason"])
        if notes:
            selected += "\n" + "。".join(notes)
        self.model_hint.setText(selected)
        samples = analysis.get("samples", 0)
        tip = analysis.get("reason") or f"本机抽取 {samples} 帧，{analysis.get('votes', 0)} 帧判断一致。"
        if "score" in analysis:
            tip += f" 最高类别平均分 {analysis['score']:.1%}。"
            if analysis.get("mixed_graphics"):
                tip += " 二维和三维分票，插帧按绘制画面处理，超分沿用通用方案。"
            elif analysis.get("style") == "unknown":
                tip += " 平均分低于 72% 或一致票不足 75%，使用保守方案。"
        if analysis.get("compared_pairs"):
            tip += f" 近静止帧对 {analysis.get('still_pairs', 0)} / {analysis['compared_pairs']}。"
        for key, name in (("interpolation", motion), ("sr", enhancement)):
            if key in plan["auto_reasons"]:
                tip += f"\n{name} · {plan['auto_reasons'][key]}"
        self.model_hint.setToolTip(tip + "\n手选模型优先。 " + plan["sr_detail"])
        self.model_hint.setVisible(bool(notes) or "auto" in (options["interpolation"], options["sr"]))
        source = self.audio_info if self.soundtrack else self.info
        if mode != "none" and not source.get("audio_streams"):
            raise ValueError("素材没有音轨。请添加独立音轨，或将音频设为「静音」。")
        if mode == "copy" and source["audio_streams"][0].get("codec_name") not in MP4_COPY_CODECS:
            raise ValueError("此音轨不能直接复制到 MP4，请选择 AAC 或 E-AC-3 编码")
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
        self.estimate = RenderEstimate(cfg, self.info.get("duration"), self.settings)
        rate = float(Fraction(cfg["target_fps"]))
        return f"{cfg['width']} × {cfg['height']} · {rate:g} fps · 杜比视界 8.4\n{sound}"

    def use_source_audio(self):
        if self.worker or self.probe or not self.info:
            return
        source = self.audio_info if self.soundtrack else self.info
        if self.audio_mode.currentData() == "copy" and source.get("audio_streams"):
            mode = "aac"
        else:
            mode = "copy" if source.get("audio_streams") else "none"
        self.audio_mode.setCurrentIndex(self.audio_mode.findData(mode))

    def show_dock(self, visible):
        self.import_here.setVisible(visible and not self.video_path and not self.probe)
        self.stage.dock.setVisible(visible)
        self.stage.place_dock()

    def refresh_settings(self):
        self.aspect.setEnabled(self.resolution.currentData() != "source")
        with QSignalBlocker(self.resolution):
            for index, (key, bounds) in enumerate(RESOLUTIONS.items()):
                w, h = bounds
                if self.info:
                    try:
                        (w, h), _ = _delivery_size(self.info, key, fit_source=self.aspect.currentData() == "source")
                    except ValueError:
                        pass
                self.resolution.setItemText(index, f"{key.upper() if key.endswith('k') else key}   ·   {w} × {h}")
        self.show_recommendation()
        self.dimensions.setVisible(self.resolution.currentData() == "custom")
        self.custom_fps.setVisible(self.fps.currentData() == "custom")
        mode = self.audio_mode.currentData()
        preset = PRESETS.get(self.preset.currentData())
        self.preset.setToolTip(preset.description if preset else "在下方自由调整参数，或点右上角恢复默认预设。")
        rates = AUDIO_BITRATES_KBPS.get(mode, ())
        self.bitrate.setVisible(bool(rates))
        self.bitrate_label.setVisible(bool(rates))
        if rates and self.bitrate.itemData(0) != rates[0]:
            with QSignalBlocker(self.bitrate):
                self.bitrate.clear()
                for rate in rates:
                    self.bitrate.addItem(f"{rate} kbps", rate)
                self.bitrate.setCurrentIndex(len(rates) - 1)
        if preset and preset.bitrate is not None:
            with QSignalBlocker(self.bitrate):
                self.bitrate.setCurrentIndex(self.bitrate.findData(preset.bitrate))
        self.exported = None
        self.error_text = ""
        self.primary.setText("导入")
        self.primary.setIcon(action_icon("open"))
        self.primary.setToolTip("选择视频预览（Ctrl+O）")
        self.next_video.hide()
        self.folder.hide()
        self.copy_error.hide()
        self.add_sound.setText("移除音轨" if self.soundtrack else "添加音轨" if not (self.info or {}).get("audio_streams") else "原片音轨")
        self.add_sound.setToolTip("移除独立音轨" if self.soundtrack else "添加独立音轨")
        self.add_sound.setLayoutDirection(Qt.RightToLeft)
        self.add_sound.setIconSize(QSize(14, 14))
        self.add_sound.setIcon(action_icon("two") if not self.soundtrack else action_icon("close"))
        self.add_sound.setEnabled(mode != "none")
        self.audio_label.setPath("静音" if mode == "none" else
                                 Path(self.soundtrack).name if self.soundtrack else "")
        if self.soundtrack and mode != "none":
            self.audio_label.setToolTip(self.soundtrack)
        self.change_folder.show()
        self.refresh_path()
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
            self.source_meta.setText(f"{width} × {height}     {rate:g} fps")
            self.source_meta.setToolTip(self.timeline.meta)
        elif self.soundtrack:
            self.message.setPath(f"已选音轨《{Path(self.soundtrack).name}》，请拖入视频。")
        else:
            self.message.setText("可同时拖入独立音轨，或导入离线视频 ZIP")
        self.problem = ""
        self.resolve_audio.hide()
        self.model_hint.hide()
        self.model_hint.clear()
        for field in (self.interpolation, self.sr):
            field.setItemText(0, "自动 · 按片源选择")
        self.load_result.setVisible(bool(self.video_path and not self.review_file))
        if self.review_file:
            self.update_monitor()
        self.detail.setStyleSheet("")
        self.detail.setToolTip("")
        self.estimate = None
        try:
            plan = self.export_plan()
            summary = plan.replace("\n", "   ·   ") if self.video_path else self.preset.currentText()
            self.summary.setText("输出     " + summary)
            self.summary.setToolTip(plan)
            detail = plan.split("\n")[-1] if self.video_path else plan
            if self.estimate:
                detail += "   ·   " + self.estimate.preview()
                self.detail.setToolTip("预估来自本机同类配置的已完成任务。导出期间按实际处理速度更新。")
            self.detail.setText(detail)
        except ValueError as exc:
            self.problem = str(exc)
            self.summary.setText("请检查导出设置")
            self.summary.setToolTip(self.problem)
            self.detail.setStyleSheet("color: #ffcf99")
            if self.problem.startswith(("未检测到 Atmos", "素材没有音轨")):
                silent = self.problem.startswith("素材没有音轨")
                self.resolve_audio.setText("改为静音" if silent else "改用原音轨")
                self.resolve_audio.show()
            elif self.problem.startswith("此音轨不能直接复制"):
                self.resolve_audio.setText("改用 AAC")
                self.resolve_audio.show()
            self.detail.setText(self.problem)
        self.export_button.setToolTip(self.problem or "开始导出")
        self.export_button.setEnabled(bool(self.video_path) and self.worker is None)
        self.export_button.setText("检查设置" if self.problem else "开始导出")
        self.export_button.setIcon(action_icon("send", dark=bool(self.video_path)))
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
            self.restore_dock = not self.stage.dock.isHidden()
            self.show_dock(True)
            self.stage.setDragActive(True)
            event.acceptProposedAction()

    def clear_drag(self):
        self.stage.setDragActive(False)
        if self.drag_heading is not None:
            self.heading.setText(self.drag_heading)
            self.drag_heading = None
            self.show_dock(self.restore_dock)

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
            elapsed = time.monotonic() - self.started_at
            percent = f"{self.bar.value()}%  ·  " if self.bar.maximum() else ""
            text = f"{percent}已用 {duration_label(int(elapsed))}"
            if self.live_estimate and not self.worker.cancel_event.is_set():
                text += "  ·  " + self.live_estimate.remaining(elapsed, self.bar.value())
            self.timing.setText(text)

    def set_input_enabled(self, enabled):
        for field in (self.primary, self.next_video, self.parameters, self.preset, self.suggestion, self.change_folder,
                      self.timeline, self.shots, self.shot_mode, self.resolve_audio, self.reset, self.import_here,
                      self.load_result, self.mode_bar):
            field.setEnabled(enabled)
        self.add_sound.setEnabled(enabled and self.audio_mode.currentData() != "none")
        self.export_button.setEnabled(enabled and bool(self.video_path))

    def start_files(self, paths, *, as_audio=False):
        if self.worker or self.probe or not paths:
            return
        self.pause_preview()
        self.set_input_enabled(False)
        self.show_dock(True)
        self.import_here.hide()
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
                self.recommendation = recommend_picture(self.info)
                if self.exported and not probe.audio:
                    self.soundtrack, self.audio_info = "", None
                self.load_preview(probe.video)
            if probe.audio:
                self.soundtrack, self.audio_info = probe.audio, probe.audio_info
        probe.resources.close()
        self.set_input_enabled(True)
        if not probe.error:
            self.start_overview()
            self.shots.schedule()
        if probe.error:
            self.error(probe.error)
        else:
            self.refresh_settings()

    def start_export(self):
        if self.worker or self.probe or not self.video_path:
            return
        if self.problem:
            self.exit_focus()
            self.panes["inspector"].setChecked(True)
            self.reflow()
            self.error(self.problem)
            target = self.detail if self.resolve_audio.isHidden() else self.resolve_audio
            self.inspector.ensureWidgetVisible(target)
            self.centralWidget().ensureWidgetVisible(self.inspector)
            return
        self.pause_preview()
        if self.review_file:
            self.drop_review()
            self._read_preview(min(self.timeline.position, self.preview_end))
            self.load_result.show()
            self.update_monitor()
        self.resume_overview = self.overview is not None
        self.stop_overview()
        self.shots.stop()
        options = self.job_options()
        bitrate = self.bitrate.currentData() if self.audio_mode.currentData() in AUDIO_BITRATES_KBPS else None
        job = ExportThread(self.prepared_video, self.soundtrack, self.destination, self,
                           options=options, bitrate=bitrate,
                           style_analysis=self.info.get("style_analysis"))
        self.worker = job
        self.exported = None
        self.error_text = ""
        self.set_input_enabled(False)
        self.show_dock(True)
        self.import_here.hide()
        self.heading.setText("正在导出")
        self.message.setPath(Path(self.video_path).name)
        self.bar.setRange(0, 0)
        self.bar.reset()
        self.bar.show()
        self.timing.show()
        self.started_at = job.started_at
        self.live_estimate = self.estimate
        if self.live_estimate:
            self.live_estimate.reset(self.settings)
            job.stage_started.connect(self.live_estimate.stage, Qt.QueuedConnection)
            job.frame_processed.connect(self.live_estimate.frame, Qt.QueuedConnection)
        self.detail.setToolTip("")
        self.show_elapsed()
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
        if self.live_estimate and not self.worker.cancel_event.is_set():
            self.live_estimate.record(self.settings, report, time.monotonic() - self.started_at)
        self.model_hint.hide()
        self.show_dock(True)
        audio = self.audio_mode.currentData()
        self.heading.setText("导出完成")
        self.message.setPath(self.exported.name)
        detail = result_lines(report, audio == "atmos_auto", custom_audio=audio)
        self.detail.setStyleSheet("")
        self.detail.setText(detail)
        self.primary.setText("播放成片")
        self.primary.setIcon(action_icon("play"))
        self.primary.setToolTip("用默认播放器打开成片")
        self.next_video.show()
        self.change_folder.hide()
        self.folder.show()
        self.pending_result_info = report.get("media") or {}
        self.load_result.hide()

    def error(self, message):
        cancelled = self.worker is not None and self.worker.cancel_event.is_set()
        self.refresh_settings()
        self.show_dock(True)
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
        self.live_estimate = None
        self.timing.clear()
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
            return
        try:
            can_review = self.exported and self.preview_duration and self.exported.stat().st_size
        except OSError:
            can_review = False
        if can_review:
            info = self.pending_result_info
            if info.get("width") and info.get("fps"):
                self.attach_review(self.exported, info)
            else:
                self.open_review(self.exported)
        # An immediate export may have interrupted the first pass over the media.
        if self.resume_overview:
            self.resume_overview = False
            self.start_overview()
        self.shots.schedule()
        self.continue_thumbnails()

    def stop_work(self):
        if self.worker:
            self.worker.cancel()
            self.show_elapsed()
            self.stop.setEnabled(False)
            self.message.setText("正在结束本次导出…")

    def closeEvent(self, event):
        if self.probe:
            self.closing = True
            self.probe.cancel_event.set()
            event.ignore()
        elif self.worker:
            self.closing = True
            self.stop_work()
            event.ignore()
        else:
            self.clear_preview()
            self.resources.close()
            event.accept()


def main(argv=None):
    opts = argparse.ArgumentParser(description=APP_NAME)
    opts.add_argument("files", nargs="*")
    opts.add_argument("--output-dir")
    opts.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = opts.parse_args(argv)
    import PyQt5
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    plugins = Path(PyQt5.__file__).resolve().parent / "Qt5" / "plugins"
    if plugins.is_dir():
        QApplication.setLibraryPaths([str(plugins)])
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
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
