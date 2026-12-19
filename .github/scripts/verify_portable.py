"""Exercise a release ZIP using the Python and media tools shipped inside it."""
import hashlib
import json
import os
import runpy
from pathlib import Path
import subprocess
import sys


def probe(ffprobe, video):
    data = subprocess.check_output(
        [ffprobe, "-v", "error", "-count_frames", "-show_streams", "-of", "json", video],
        timeout=60,
    )
    return json.loads(data)["streams"]


def verify_animation_models(bundle, source):
    """Validate the optional set against the release tag, even on a host without Vulkan."""
    expected = runpy.run_path(str(source / "packaging/build_portable.py"))["ANIMATION_FILES"]
    tools = bundle / "app" / "tools"
    sources = json.loads((bundle / "licenses/sources.json").read_text("utf-8"))
    if "Animation models" not in sources and not any((tools / name).exists() for name in expected):
        return
    if sources.get("Animation models", {}).get("files") != expected:
        raise ValueError("Animation model inventory differs from release tag")
    for name, digest in expected.items():
        if hashlib.sha256((tools / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Packaged model failed SHA-256 verification: {name}")


def main(bundle, source, result):
    result.mkdir(parents=True, exist_ok=False)
    app = bundle / "app"
    # Check text after normalizing checkout line endings on Windows.
    for filename in ("cli.py", "consumer_app.py", "glass_ui.py", "consumer_picture.py", "pipeline.py", "ai_audio.py",
                     "app_identity.py", "assets/app.svg", "preview_player.py", "edit_timeline.py",
                     "studio_controls.py", "media_style.py", "video_sr.py", "rife425_engine.py", "animesr_engine.py",
                     "render_eta.py", "animesr_device.py", "third_party/onnx/README.md"):
        if (app / filename).read_text("utf-8") != (source / filename).read_text("utf-8"):
            raise ValueError(f"Packaged source differs from release tag: {filename}")
    verify_animation_models(bundle, source)
    for filename, digest in runpy.run_path(str(source / "packaging/build_portable.py"))["ONNX_SCHEMA"].items():
        if hashlib.sha256((app / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected ONNX schema or license: {filename}")
    # Exercise the isolated Qt bindings even on Windows CI hosts without an audio endpoint.
    audio = bundle / "runtime/site-packages/PyQt5/Qt5/plugins/audio"
    for plugin in ("qtaudio_windows.dll", "qtaudio_wasapi.dll"):
        if not (audio / plugin).is_file():
            raise ValueError(f"Missing audio plugin: {plugin}")
    subprocess.run([bundle / "runtime" / "python.exe", "-B", "-c",
                    "from PyQt5.QtMultimedia import QAudioOutput; "
                    "from third_party.onnx.onnx_ml_pb2 import ModelProto; "
                    "ModelProto.FromString(ModelProto().SerializeToString())"],
                   cwd=result, check=True, timeout=60)

    # Ordinary double-click entry, including native Qt platform and embedded Python.
    launcher = bundle / "弧光.exe"
    if not launcher.is_file():
        # Previous releases also named the launcher after their extracted directory.
        launcher = bundle / (bundle.name + ".exe")
    subprocess.run([launcher, "--smoke"], cwd=result, check=True, timeout=90)
    original = app / "assets" / "preview-24fps.mp4"
    output = result / "成片.mp4"
    child_env = dict(os.environ, PYTHONUTF8="1")
    subprocess.run(
        [bundle / "runtime" / "python.exe", "-B", "-X", "utf8", app / "cli.py",
         "--route", "transcode", "--color", "dv84", "--rpu-mode", "auto",
         "--preset", "ultrafast", "--audio-mode", "copy",
         "--workspace", result / "work", "-i", original, "-o", output],
        cwd=result, env=child_env, check=True, timeout=300,
    )

    ffprobe = app / "tools" / "ffprobe.exe"
    before, after = probe(ffprobe, original), probe(ffprobe, output)
    src = next(stream for stream in before if stream["codec_type"] == "video")
    video = next(stream for stream in after if stream["codec_type"] == "video")
    audio = next(stream for stream in after if stream["codec_type"] == "audio")
    dv = next(record for record in video["side_data_list"] if record.get("dv_profile") == 8)
    if not (video["codec_name"] == "hevc" and dv["dv_bl_signal_compatibility_id"] == 4 and
            dv["rpu_present_flag"] == 1 and audio["codec_name"] == "aac" and
            int(video["nb_read_frames"]) > 0 and
            all(src[key] == video[key] for key in ("width", "height", "avg_frame_rate", "nb_read_frames"))):
        raise ValueError(f"Unexpected output streams: {after}")
    report = json.loads(Path(str(output) + ".quality.json").read_text("utf-8"))
    if report["status"] != "pass":
        raise ValueError(f"Export verification failed: {report['summary']}")
    print(f"Verified native launch, {video['width']}x{video['height']}, {video['avg_frame_rate']} fps, "
          f"{video['nb_read_frames']} frames, Dolby Vision 8.4 RPU and AAC.")


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
