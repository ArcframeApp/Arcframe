"""Exercise Arcframe import, settings and local export with encoding held at a gate."""
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave


ROOT = Path(__file__).resolve().parents[1]


def exercise(case, directory):
    sys.path.insert(0, str(ROOT))
    import consumer_app as ui
    from PyQt5.QtCore import QMimeData, QPoint, QPointF, QTimer, Qt, QUrl
    from PyQt5.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QTabBar

    source = directory / "无声视频.mp4"
    audio = directory / ("配乐.m4a" if case in ("audio_first", "native") else "配乐.wav")
    output = directory / ("output-" + case)
    output.mkdir()
    gate = threading.Event()
    entered = threading.Event()
    calls = []
    failure = []
    preset = {"picker": "standard", "drop_pair": "standard", "audio_first": "standard",
              "native": "native", "cancel_retry": "light", "custom": "master"}[case]

    def wait_for(predicate):
        until = time.monotonic() + 12
        while not predicate():
            if time.monotonic() >= until:
                raise AssertionError(f"Timed out in {case}")
            QApplication.processEvents()
            QTest.qWait(5)

    class GatePipeline:
        def __init__(self, cfg, stage, progress):
            self.cfg, self.stage, self.progress = cfg, stage, progress
            self.cancelled = threading.Event()

        def cancel(self):
            self.cancelled.set()
            gate.set()

        def run(self):
            calls.append(self.cfg)
            self.stage("1/6 测试处理", 1, 6)
            self.progress(27)
            entered.set()
            if not gate.wait(12):
                raise AssertionError("Test worker timed out")
            if self.cancelled.is_set():
                raise ui.PipelineCancelled("cancelled")
            result = Path(self.cfg["output"])
            # Only the M4A fixture is stream-copied. The WAV needs an explicit encode.
            mode = self.cfg["audio_mode"]
            codec = "aac" if mode == "copy" else mode
            report = {"media": {"dv_profile": 8, "dv_compatibility": 4, "width": self.cfg["width"],
                                "height": self.cfg["height"], "fps": float(Fraction(self.cfg["target_fps"])),
                                "audio_codec": codec},
                      "export": {"picture_plan": self.cfg["picture_plan"], "audio_mode": mode}}
            result.touch()
            Path(str(result) + ".quality.json").write_text(json.dumps(report), encoding="utf-8")
            return result

    def drop(window, paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(window, enter)
        if not enter.isAccepted():
            return False
        QApplication.sendEvent(window, QDragMoveEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        release = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(window, release)
        return release.isAccepted()

    def select(control, value):
        index = control.findData(value)
        assert index >= 0, value
        control.setCurrentIndex(index)
        assert control.currentData() == value

    def ready(window, path):
        wait_for(lambda: window.probe is None and window.video_path and Path(window.video_path) == path)
        assert window.worker is None and not calls and not list(output.glob("*.mp4"))
        assert window.export_button.isVisible() and window.export_button.isEnabled()

    def enter_number(field, text):
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, text.replace(".", field.locale().decimalPoint()))
        field.interpretText()

    def apply_recommendation(w):
        recommendation = w.recommendation
        assert w.recommend_button.isVisible() and w.recommend_button.isEnabled()
        assert w.recommend_reason.isVisible() and w.recommend_reason.text().strip()
        picture = {name: recommendation[name] for name in ("resolution", "fps")}
        before = w.desktop_options()
        QTest.mouseClick(w.recommend_button, Qt.LeftButton)
        assert w.preset.currentData() == "custom"
        options = w.desktop_options()
        assert options == {**before, **picture}
        # The 96 × 64 fixture doubles without padding. The menu stores "custom",
        # while the two spin boxes provide the actual export dimensions.
        assert w.resolution.currentData() == "custom" and w.dimensions.isVisible()
        assert options["resolution"] == recommendation["resolution"] == "192x128"
        assert (w.pixel_width.value(), w.pixel_height.value()) == (recommendation["width"],
                                                                  recommendation["height"]) == (192, 128)
        assert w.fps.currentData() == options["fps"] == recommendation["fps"]
        rate = w.info["fps_fraction"] if options["fps"] == "source" else options["fps"]
        assert Fraction(rate) == Fraction(recommendation["target_fps"])
        assert Path(w.soundtrack) == audio
        assert w.destination == output and Path(w.save_label.toolTip()) == output
        assert w.worker is None and not calls and not list(output.glob("*.mp4"))

    def scenario(w):
        assert w.isVisible() and w.isMaximized() and not w.isFullScreen()
        assert w.windowTitle() == "弧光 Arcframe"
        assert not w.windowFlags() & Qt.FramelessWindowHint and not w.grab().isNull()
        assert not w.findChildren(QTabBar)
        controls = (w.preset, w.resolution, w.fps, w.interpolation, w.sr, w.audio_mode)
        defaults = ("master", "8k", "120", "auto", "auto", "atmos_auto")
        assert tuple(control.currentData() for control in controls) == defaults
        assert w.preset.isVisible() and w.preset.parentWidget().rect().contains(w.preset.geometry())
        expected = source
        if case != "custom":
            assert not w.export_button.isEnabled()
            assert w.recommendation is None and not w.recommend_button.isVisible()
            select(w.preset, preset)
        if case == "custom":
            # The shell/command-line entry also imports without kicking off an export.
            ready(w, source)
            expected = directory / "替换视频.mp4"
            shutil.copyfile(source, expected)
            assert drop(w, [expected])
            ready(w, expected)
            wait_for(lambda: all(frame is not None for frame in w.timeline.frames))
            assert w.timeline.isVisible() and w.stage.fit_frame and not w.stage.dock.isVisible()
            first = w.stage.source
            QTest.mouseClick(w.timeline, Qt.LeftButton, pos=QPoint(w.timeline.width() // 2, 20))
            wait_for(lambda: w.preview_process is None)
            assert .45 < w.timeline.confirmed < .55 and first != w.stage.source
            QTest.keyClick(w.timeline, Qt.Key_Home)
            wait_for(lambda: w.preview_process is None)
            assert w.timeline.confirmed == 0 and w.stage.source == first
            assert not calls and w.worker is None
            transport = w.stage.transport
            assert transport.isVisible() and transport.play.isVisible()
            QTest.mouseClick(transport.sound, Qt.LeftButton)
            wait_for(lambda: transport.volume.isVisible())
            transport.volume.setValue(0)
            QTest.mouseClick(transport.play, Qt.LeftButton)
            wait_for(lambda: w.timeline.confirmed > .04)
            QTest.mouseClick(transport.play, Qt.LeftButton)
            assert not w.player.playing
            QTest.mouseClick(transport.sound, Qt.LeftButton)
            wait_for(lambda: not transport.volume.isVisible())
            w.shot_mode.click()
            assert w.shots.count() == 10 and w.timeline.duration == 1.
            w.shots.choose(w.shots.item(3))
            wait_for(lambda: w.preview_process is None)
            assert abs(w.timeline.confirmed - .3) < .01 and not calls
            w.zoom.setValue(35)
            assert w.timeline.zoom == 8.
            w.zoom.setValue(0)
            w.expand.click()
            assert not w.inspector.isVisible()
            w.exit_focus()
            assert w.inspector.isVisible()
            QTest.mouseClick(w.export_button, Qt.LeftButton)
            wait_for(lambda: w.worker is None)
            assert w.error_text and not calls and Path(w.video_path) == expected
            assert w.audio_mode.currentData() == "atmos_auto"
            assert w.resolve_audio.isVisible()
            QTest.mouseClick(w.resolve_audio, Qt.LeftButton)
            assert w.audio_mode.currentData() == "none" and not w.problem and not calls

            for field, value in ((w.fps, "48"), (w.audio_mode, "none")):
                select(w.preset, "standard")
                select(field, value)
                assert w.preset.currentData() == "custom"
                w.reset.click()
                assert tuple(control.currentData() for control in controls) == defaults

            select(w.audio_mode, "none")
            select(w.fps, "custom")
            enter_number(w.custom_fps, "240")
            assert "像素速率" in w.problem
            QTest.mouseClick(w.export_button, Qt.LeftButton)
            assert w.worker is None and not calls and Path(w.video_path) == expected
            select(w.resolution, "custom")
            enter_number(w.pixel_width, "1344")
            enter_number(w.pixel_height, "756")
            enter_number(w.custom_fps, "47.625")
            assert not w.problem and w.desktop_options()["resolution"] == "1344x756"
            assert w.desktop_options()["fps"] == "47.625"
            select(w.audio_mode, "aac")
            w.showNormal()
            w.resize(520, 570)
            QTest.qWait(50)
            fields = [w.resolution, w.dimensions, w.fps, w.custom_fps, w.interpolation, w.sr,
                      w.model_hint, w.audio_mode, w.bitrate]
            visible = [widget.rect().translated(widget.mapTo(w.parameters, QPoint()))
                       for widget in fields if widget.isVisible()]
            assert all(a.bottom() < b.top() for a, b in zip(visible, visible[1:])), visible
            assert w.centralWidget().horizontalScrollBar().maximum() == 0
            w.showMaximized()

            select(w.resolution, "720p")
            select(w.fps, "60")
            assert "动画" in w.interpolation.itemText(w.interpolation.findData("rife425"))
            assert "二维" in w.sr.itemText(w.sr.findData("animesr_v2"))
            select(w.interpolation, "mci")
            select(w.sr, "off")
            assert "MCI" in w.model_hint.text()
            select(w.audio_mode, "aac")
            assert w.bitrate.isVisible()
            select(w.bitrate, 192)
            with patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(audio), "")):
                QTest.mouseClick(w.add_sound, Qt.LeftButton)
            wait_for(lambda: w.probe is None and w.soundtrack and Path(w.soundtrack) == audio)
            assert w.preset.currentData() == "custom"
        elif case == "picker":
            mixed = QMimeData()
            mixed.setUrls([QUrl.fromLocalFile(str(source)), QUrl("https://example.invalid/video.mp4")])
            release = QDropEvent(QPointF(20, 20), Qt.CopyAction, mixed, Qt.LeftButton, Qt.NoModifier)
            w.dropEvent(release)
            assert not release.isAccepted() and w.worker is None
            with patch.object(ui.QFileDialog, "getOpenFileNames", return_value=([str(source)], "")):
                QTest.mouseClick(w.primary, Qt.LeftButton)
        elif case == "drop_pair":
            assert drop(w, [audio, source])
        elif case == "audio_first":
            assert drop(w, [audio])
            wait_for(lambda: w.probe is None and w.soundtrack and Path(w.soundtrack) == audio)
            assert not calls and not w.export_button.isEnabled()
            assert w.recommendation is None and not w.recommend_button.isVisible()
            assert drop(w, [source])
        else:
            with patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(audio), "")):
                QTest.mouseClick(w.add_sound, Qt.LeftButton)
            wait_for(lambda: w.probe is None and w.soundtrack and Path(w.soundtrack) == audio)
            assert not calls
            if case == "native":
                assert "移除" in w.add_sound.text()
                assert drop(w, [source, source])
                wait_for(lambda: w.probe is None)
                assert "两个视频" in w.error_text and Path(w.soundtrack) == audio and not calls
                QTest.mouseClick(w.add_sound, Qt.LeftButton)
                assert not w.soundtrack and "添加" in w.add_sound.text()
                with patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(audio), "")):
                    QTest.mouseClick(w.add_sound, Qt.LeftButton)
                wait_for(lambda: w.probe is None and w.soundtrack)
            assert drop(w, [source])

        ready(w, expected)
        if case == "audio_first":
            # Applying a suggestion from a named preset must also enter custom mode.
            assert w.preset.currentData() == preset and w.recommend_button.isVisible()
            apply_recommendation(w)
            assert w.audio_mode.currentData() == "copy"
            select(w.preset, preset)
        if case in ("picker", "drop_pair"):
            # Missing sound and incompatible PCM should both stop before the worker starts.
            assert w.preset.currentData() == "standard" and w.audio_mode.currentData() == "copy"
            assert w.problem and ("音轨" in w.problem if case == "picker" else "AAC" in w.problem)
            QTest.mouseClick(w.export_button, Qt.LeftButton)
            assert w.error_text and w.worker is None and not calls
            assert w.audio_mode.currentData() == "copy"
            if case == "picker":
                select(w.audio_mode, "none")
            else:
                assert w.audio_info["audio_streams"][0]["codec_name"] == "pcm_s24le"
                assert w.resolve_audio.isVisible()
                QTest.mouseClick(w.resolve_audio, Qt.LeftButton)
                assert w.preset.currentData() == "custom" and w.audio_mode.currentData() == "aac"
                assert not w.problem and not calls
                select(w.resolution, "8k")
                select(w.fps, "30")
                select(w.interpolation, "mci")
                select(w.sr, "off")
                select(w.bitrate, 256)
                apply_recommendation(w)
                assert w.bitrate.currentData() == 256
                QTest.mouseClick(w.reset, Qt.LeftButton)
                assert w.preset.currentData() == "master" and w.desktop_options() == ui.DEFAULTS
                assert w.worker is None and not calls
                select(w.preset, "light")
        assert not w.problem, w.problem
        QTest.mouseClick(w.export_button, Qt.LeftButton)
        wait_for(lambda: entered.is_set() and w.bar.value() == 27)
        assert len(calls) == 1 and Path(calls[0]["video"]) == expected
        cfg = calls[0]
        assert cfg["desktop_export"] and cfg["delivery"] == "general" and not cfg["bili_one_click"]
        assert not cfg["require_atmos"] and Path(cfg["workspace"]).parent == output
        if case == "picker":
            assert not cfg["audio"] and cfg["audio_mode"] == "none"
        else:
            assert Path(cfg["audio"]) == audio
        if case in ("drop_pair", "cancel_retry", "custom"):
            assert cfg["audio_mode"] == "aac" and cfg["audio_bitrate_kbps"] == 192
            plan = cfg["picture_plan"]
            if case == "custom":
                assert plan["sr_method"] == "native" and plan["interpolation"] == "mci"
            else:
                # Verify the requested policy independently of the local model inventory.
                assert plan["sr_preference"] == plan["interpolation_preference"] == "auto"
                assert plan["sr_method"] in ("realesrgan_x4plus", "animesr_v2")
                assert plan["interpolation"] in ("mci", "rife425")
        elif case in ("native", "audio_first"):
            assert cfg["audio_mode"] == "copy" and "audio_bitrate_kbps" not in cfg
            assert w.audio_info["audio_streams"][0]["codec_name"] == "aac"
        if case == "custom":
            target = (1080, 720, "60")
        elif case in ("drop_pair", "cancel_retry"):
            target = (1620, 1080, "60")
        elif case == "native":
            target = (96, 64, "24")
        else:
            target = (3240, 2160, "60")
        assert (cfg["width"], cfg["height"], cfg["target_fps"]) == target
        assert w.stop.isVisible()
        for control in (*controls, w.bitrate, w.primary, w.add_sound, w.change_folder, w.export_button,
                        w.recommend_button):
            assert not control.isVisible() or not control.isEnabled()
        assert not drop(w, [source]) and len(calls) == 1, "busy window started a duplicate export"
        if case == "cancel_retry":
            w.set_progress(89)
            QTest.mouseClick(w.stop, Qt.LeftButton)
            wait_for(lambda: w.worker is None)
            assert w.exported is None and not list(output.glob("*.mp4"))
            assert w.primary.isVisible() and not w.bar.isVisible()
            assert Path(w.video_path) == source and Path(w.soundtrack) == audio
            assert w.export_button.isEnabled() and w.preset.currentData() == preset
            assert w.bitrate.currentData() == 192
            wait_for(lambda: all(frame is not None for frame in w.timeline.frames))
            gate.clear()
            QTest.mouseClick(w.export_button, Qt.LeftButton)
            w.set_progress(5)
            assert w.bar.value() == 5
            wait_for(lambda: len(calls) == 2)
            for key in ("video", "audio", "width", "height", "target_fps", "audio_mode", "audio_bitrate_kbps"):
                assert calls[1][key] == cfg[key], key
        gate.set()
        wait_for(lambda: w.worker is None and w.exported is not None)
        assert w.exported.parent == output and w.exported.exists()
        assert w.folder.isVisible() and not w.stop.isVisible() and not w.bar.isVisible()
        assert f"{target[2]} fps" in w.detail.text() and "8.4" in w.detail.text()
        assert "投稿" not in w.detail.text()
        if case == "picker":
            assert "无音轨" in w.detail.text()
            wait_for(lambda: all(frame is not None for frame in w.timeline.frames))
            saved, detail = w.exported, w.detail.text()
            with patch.object(ui.QFileDialog, "getOpenFileNames", return_value=([], "")) as picker:
                QTest.keyClick(w, Qt.Key_O, Qt.ControlModifier)
                picker.assert_called_once()
            assert w.exported == saved and w.detail.text() == detail
            assert w.primary.text() == "播放成片" and w.folder.isVisible()
            w.showNormal()
            w.resize(520, 450)
            long_name = "a" * 180 + ".mp4"
            w.done(str(output / long_name), {})
            viewport = w.centralWidget()
            # A vertical scrollbar can resize the viewport on the next Qt layout pass.
            wait_for(lambda: viewport.widget().width() == viewport.viewport().width())
            assert w.preset.parentWidget().rect().contains(w.preset.geometry())
            assert w.message.toolTip() == long_name and w.message.text().endswith(".mp4")
            assert "…" in w.message.text()
        else:
            assert "AAC" in w.detail.text() and "已校验 Atmos" not in w.detail.text()

    class Window(ui.SubmissionWindow):
        def __init__(self, *args):
            super().__init__(*args)
            QTimer.singleShot(80, self.check)

        def check(self):
            try:
                scenario(self)
            except BaseException:
                import traceback
                failure.append(traceback.format_exc())
            finally:
                gate.set()
                if self.probe:
                    self.probe.cancel_event.set()
                    wait_for(lambda: self.probe is None)
                if self.worker:
                    self.worker.cancel()
                    wait_for(lambda: self.worker is None)
                self.close()

    args = ["--output-dir", str(output)]
    if case == "custom":
        args.append(str(source))
    with (patch.object(ui, "SubmissionWindow", Window), patch.object(ui, "Pipeline", GatePipeline),
          patch.dict(os.environ, DOLBY_DEE_PATH="", DOLBY_DEE_PROFILE="")):
        result = ui.main(args)
    if failure:
        raise AssertionError(failure[0])
    return result


@unittest.skipUnless(importlib.util.find_spec("PyQt5") and shutil.which("ffmpeg") and
                     shutil.which("ffprobe"), "requires PyQt5 and FFmpeg")
class ConsumerInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.folder = Path(holder.name).resolve()
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=96x64:rate=24:duration=1", "-c:v", "libx264",
                        str(cls.folder / "无声视频.mp4")], check=True, timeout=30)
        with wave.open(str(cls.folder / "配乐.wav"), "wb") as wav:
            wav.setparams((2, 3, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(48000 * 6))
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-i", str(cls.folder / "配乐.wav"),
                        "-c:a", "aac", str(cls.folder / "配乐.m4a")], check=True, timeout=30)

    def test_overview_limits_and_reaps_cancelled_decoder(self):
        from edit_timeline import MediaOverview

        worker = MediaOverview("", {})
        args = ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "0.1", "-f", "s16le", "-"]
        self.assertEqual(worker._decode(args, 5, 1600), bytes(1600))
        self.assertEqual(worker._decode(args, 5, 1599), b"")

        # Cancel immediately after launch, as when dropping a replacement clip.
        popen = subprocess.Popen
        children = []

        def launch(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            worker.cancel()
            return child

        with patch("edit_timeline.subprocess.Popen", side_effect=launch):
            self.assertEqual(worker._decode(args, 5, 1600), b"")
            self.assertEqual(worker._decode(args, 5, 1600), b"")
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)

    def test_startup_import_busy_and_result(self):
        for case in ("picker", "drop_pair", "audio_first", "native", "cancel_retry", "custom"):
            with self.subTest(case=case):
                try:
                    completed = subprocess.run(
                        [sys.executable, __file__, case, str(self.folder)], cwd=ROOT,
                        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
                except subprocess.TimeoutExpired as exc:
                    trace = (exc.stderr or b"").decode("utf-8", errors="replace")
                    self.fail(f"{case} exceeded 40 seconds\n{trace[-6000:]}")
                self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])

    def test_remember_explicit_folder_and_respect_launch_override(self):
        import consumer_app as ui
        from PyQt5.QtCore import QSettings
        from PyQt5.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        settings = QSettings(str(self.folder / "prefs.ini"), QSettings.IniFormat)
        saved = self.folder / "saved"
        saved.mkdir()
        with patch.object(ui, "QSettings", return_value=settings):
            first = ui.SubmissionWindow()
            movies = ui.QStandardPaths.writableLocation(ui.QStandardPaths.MoviesLocation) or Path.home() / "Videos"
            self.assertEqual(first.destination, Path(movies) / "弧光")
            self.assertEqual(first.save_label.toolTip(), str(first.destination))
            with patch.object(ui.QFileDialog, "getExistingDirectory", return_value=str(saved)):
                first.choose_folder()
            second = ui.SubmissionWindow()
            self.assertEqual(second.destination, saved)
            override = ui.SubmissionWindow(self.folder)
            self.assertEqual(override.destination, self.folder)
            with patch.object(ui.QFileDialog, "getExistingDirectory", return_value=str(self.folder)):
                override.choose_folder()
            self.assertEqual(settings.value("export/folder"), str(saved))
            for window in (first, second, override):
                window.close()
            app.processEvents()


if __name__ == "__main__" and len(sys.argv) == 3:
    import faulthandler

    # Preserve all thread stacks before the parent enforces the 40 s limit.
    faulthandler.dump_traceback_later(25)
    sys.exit(exercise(sys.argv[1], Path(sys.argv[2])))
