"""Build an isolated Windows x64 distribution from the project's build venv.

Run with CPython 3.12 x64 after installing requirements and onnxruntime 1.23.2.
The chosen FFmpeg folder must contain its matching release README and LICENSE.
No Python, compiler, GPU runtime or internet connection is needed by the user.
"""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = "弧光"
EMBED = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
EMBED_SHA = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
DOVI_LICENSE = "https://raw.githubusercontent.com/quietvoid/dovi_tool/2.3.4/LICENSE"
DOVI_SHA = "8cd1262b4edac2df219448d3450ff8e810c775e8025cdbe5e031d8f5efd55db8"
MODEL_SHA = "e255c76b227f16f7f392cc43677c38bd2c5aa129f042a2ba3eb03fb29e470c7a"
DML_SHA = "f2ecb68b7b7b259d2ef3112ae760149f9b5a1e7c0fbb73d539da6250a648a614"
ONNX_SCHEMA = {
    "third_party/onnx/onnx_ml_pb2.py": "eec80d60778be4d49524475b95fb05e5d1f917d67d815785a075dceeb29c1f53",
    "third_party/onnx/LICENSE": "3ddf9be5c28fe27dad143a5dc76eea25222ad1dd68934a047064e56ed2fa40c5",
}
ANIMATION_FILES = {
    "realcugan/models-se/up2x-conservative.bin": "91c72c136e7ff8556323d4449c5ceeff22d9829bf8463a01137cadb8d59b84a0",
    "realcugan/models-se/up2x-conservative.param": "91efac7489bf249f092faa3764e3a3d1d31ef290051e39f2afd2138c98ccce30",
    "realcugan/models-se/up2x-no-denoise.bin": "7f135a712830b16678cb8247b9517308c5f3858fca9b10e1c3ad5ef6e261de0c",
    "realcugan/models-se/up2x-no-denoise.param": "91efac7489bf249f092faa3764e3a3d1d31ef290051e39f2afd2138c98ccce30",
    "realcugan/realcugan-ncnn-vulkan.exe": "af5a36b124c993c77d0e69e42f640cdc108060874ed060d34ceef66d52c77a9d",
    "realcugan/vcomp140.dll": "54fe6b087528b33c2969143d811eb62f1bd49071d37de9db0745fc079764d698",
    "models/style.onnx": "ea8f4497b0e3ee86f43b6a6fd38884e25f960979a1debb5c4e1ee6a22e80d111",
    "models/AnimeSR_v2.onnx": "0dc81b8f748838d6627fef0e89ea145d6ade398b3b624af4acdc39434b2181e5",
    "models/realesr-animevideov3-x2.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "models/realesr-animevideov3-x2.param": "b88ff4f00ebf019a7fdac17fdd45a7fd3665d37509efc5baf2e4da2e24420a04",
    "models/realesr-animevideov3-x3.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "models/realesr-animevideov3-x3.param": "d1a5755008791d09b57e3425fc9dd0bd26b00fdf79c606210bc0e693f8230881",
    "models/realesr-animevideov3-x4.bin": "548a36f9c3f4ab8da56cd3b13badf23968bee207b396dad14d04b830e5f2ab2d",
    "models/realesr-animevideov3-x4.param": "850a248e7c14c27e5bd8cf7265113a9441036a7db63963bb8aa5169d788a435e",
    "models/realesrgan-x4plus-anime.bin": "fe01c269cfd10cdef8e018ab66ebe750cf79c7af4d1f9c16c737e1295229bacc",
    "models/realesrgan-x4plus-anime.param": "2b8fb6e0ae4d2d85704ca08c119a2f5ea40add4f2ecd512eb7f4cd44b6127ed4",
    "rife425/rife-v4.25-lite/flownet.bin": "350a15e464bea5ad378e06c0fb43996e90a0d35653d5a6ef6bc980d832538fb7",
    "rife425/rife-v4.25-lite/flownet.param": "e55b76f197b89637dc824ce89e64878df419214d3cf6a10aea0283c61b93a908",
    "rife425/rife-v4.26/flownet.bin": "94d58e30b75d7c7609cfa6f3bdad524deddd14f5f75e85c36d2f827ef5c64731",
    "rife425/rife-v4.26/flownet.param": "79f16c28903f93f8308f0c4c947f8c7e0c17d99a57b85473e5f298dd578d137b",
    "rife-v4.6/flownet.bin": "f334ed2260149ce0188a6dcf049844e8b0cdd912e01cbcfb63553157d2508958",
    "rife-v4.6/flownet.param": "28df14d57a225725ee5386f52eba422488450d37c9f40800ed4f62e8ba846692",
    "rife425/rife-ncnn-vulkan.exe": "ddee627a5342e6ac4456625921b8d5ff52c2b459102c1c220106623ae358725a",
    "rife425/vcomp140.dll": "036b9b3f7ece8dfd48aeccd77113721c5305043aaa9c64d1e72812252727aa7c",
    "rife425/rife-v4.25/flownet.bin": "10de487a095e61cb2971c39e3b5e17005a70fba6201c77fb96e063f4423b583f",
    "rife425/rife-v4.25/flownet.param": "6ba231fb00e4ae82b120f938d9b2df91db32fbf322bd110f29450efaf61848d6",
}
ESRGAN_RELEASE = "https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0"
ESRGAN_FILES = {
    "realesrgan-ncnn-vulkan.exe": {"07e49f7cbb4ede01ae4dd4c399d3a7e5846e3d2085c3128eff881e55cb7b1a0c"},
    "models/realesrgan-x4plus.bin": {"713ee713b0353afaa27976f0563a64a5043bd70b9bd8936c2e26e25ebcdbcddf"},
    "models/realesrgan-x4plus.param": {"35330ececcea33b6c397a72548e788d5d53becee4734c50b7fada36e89f10a86"},
    # Both supported upstream Windows bundles ship the Microsoft OpenMP runtime.
    "vcomp140.dll": {"8f72ef2e483465444b2059fc6744d6cb22cd8d8a27f6fa56befd2a42dcd0f78b",
                     "54fe6b087528b33c2969143d811eb62f1bd49071d37de9db0745fc079764d698"},
}
APP_FILES = (
    "bili_archive.py", "remote_delivery.py", "remote_worker/__init__.py", "remote_worker/worker.py",
    "remote_worker/client.py", "remote_worker/README.md", "anime_render.py", "anime_finish.py", "assets/anime-profile/NOTICE.txt",
    "assets/anime-profile/Anime4K_Upscale_CNN_x2_M.glsl", "assets/anime-profile/Anime4K_Upscale_CNN_x2_S.glsl",
    "consumer_app.py", "glass_ui.py", "consumer_audio.py", "consumer_picture.py", "pipeline.py", "quality.py", "app_identity.py", "cli.py", "dolby_analysis.py",
    "hdr_remaster.py", "hires_audio.py", "atmos_cloud.py", "atmos_encoding.py", "flashsr_official.py",
    "ai_audio.py", "install_audio_model.py", "music_sr.py", "music_sr_backend.py", "dolby_opencl.py",
    "video_sr.py", "assets/app.svg", "docs/desktop/workstation.gif",
    "preview_player.py", "edit_timeline.py", "studio_controls.py", "render_eta.py",
    "animesr_device.py", "third_party/onnx/onnx_ml_pb2.py", "third_party/onnx/LICENSE", "third_party/onnx/README.md",
    "third_party/realcugan/LICENSE.ncnn", "third_party/realcugan/LICENSE.realcugan",
    "third_party/realcugan/README.md",
    "media_style.py", "rife425_engine.py", "animesr_engine.py", "third_party/style/NOTICE.md",
    "third_party/animesr/LICENSE", "third_party/animesr/README.md", "third_party/animesr/vsr_arch.py",
    "third_party/animesr/export_onnx.py", "third_party/rife425/LICENSE.ncnn",
    "third_party/rife425/LICENSE.rife", "third_party/rife425/README.md",
    "docs/comparison/README.md", "docs/comparison/NOTICE.md", "docs/comparison/big-buck-bunny.gif",
    "docs/comparison/bird-detail.png", "examples/animation_comparison.py",
    "LICENSE", "README.md", "DOLBY_ANALYSIS_NOTICE.md", "NOVASR_NOTICE.txt", "FLASHSR_NOTICE.txt", "REAL_ESRGAN_NOTICE.txt",
    "main.py", "ATMOS_SETUP.md", "README.en.md", "assets/master120-result.png", "assets/preview-24fps.mp4",
    "requirements.txt", "run.bat", "setup.bat", "setup.ps1",
)
PACKAGES = (
    "numpy", "onnxruntime", "boto3", "botocore", "s3transfer", "python-dateutil", "jmespath", "six", "urllib3",
    "PyQt5", "PyQt5-Qt5", "PyQt5-sip", "coloredlogs", "humanfriendly", "flatbuffers", "packaging",
    "protobuf", "sympy", "mpmath", "pyopencl", "pytools", "platformdirs", "siphash24", "typing_extensions",
)
QT_MODULES = {"__init__.py", "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "QtSvg.pyd",
              "QtNetwork.pyd", "QtMultimedia.pyd", "sip.pyd"}
QT_DLLS = {x + ".dll" for x in (
    "Qt5Core", "Qt5Gui", "Qt5Widgets", "Qt5Svg", "Qt5PrintSupport", "Qt5Network", "Qt5Multimedia",
    "libEGL", "libGLESv2",
    "d3dcompiler_47", "opengl32sw", "msvcp140", "msvcp140_1", "msvcp140_2", "vcruntime140", "vcruntime140_1",
)}


def sha(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def fetch(cache, filename, url, checksum):
    output = cache / filename
    if output.is_file() and sha(output) == checksum:
        return output
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as stream:
        staging = Path(stream.name)
    try:
        with urlopen(url, timeout=180) as response, staging.open("wb") as file:
            shutil.copyfileobj(response, file)
        if sha(staging) != checksum:
            raise ValueError(f"Checksum mismatch: {filename}")
        os.replace(staging, output)
    finally:
        staging.unlink(missing_ok=True)
    return output


def include_part(relative):
    parts = relative.parts
    if ".." in parts or relative.is_absolute() or {"__pycache__", "tests", "test"} & set(parts):
        return False
    if relative.name in ("direct_url.json", "RECORD", "INSTALLER", "REQUESTED") or relative.suffix in (".pyc", ".pdb"):
        return False
    if parts[0] == "PyQt5":
        if len(parts) == 2:
            return parts[1] in QT_MODULES or (parts[1].startswith("sip.") and relative.suffix == ".pyd")
        if parts[:3] == ("PyQt5", "Qt5", "bin"):
            return relative.name in QT_DLLS
        if parts[:3] == ("PyQt5", "Qt5", "plugins"):
            return (parts[3] in ("imageformats", "iconengines", "styles", "audio")
                    or relative.name in ("qwindows.dll", "qoffscreen.dll", "qminimal.dll"))
        if parts[:3] == ("PyQt5", "Qt5", "translations"):
            return relative.name in ("qt_zh_CN.qm", "qtbase_zh_CN.qm")
        return False
    if parts[0] == "onnxruntime" and len(parts) >= 2:
        return len(parts) == 2 or parts[1] in ("capi", "backend")
    return True


def copy_package(name, target):
    dist = metadata.distribution(name)
    if not dist.files:
        raise RuntimeError(f"Missing installed wheel inventory: {name}")
    for item in dist.files:
        relative = Path(str(item))
        if include_part(relative):
            copy(dist.locate_file(item), target / relative)
    return dist.version


def install_directml(out, wheel):
    """Install the pinned CPython 3.12 wheel into the isolated runtime only."""
    if sha(wheel) != DML_SHA:
        raise RuntimeError("Expected the official onnxruntime-directml 1.24.4 cp312-win_amd64 wheel")
    site = out / "runtime" / "site-packages"
    if any(site.glob("onnxruntime-*.dist-info")):
        raise RuntimeError("A CPU runtime already exists. Build DirectML into a new output directory.")
    with zipfile.ZipFile(wheel) as archive:
        for item in archive.infolist():
            if not item.is_dir() and include_part(Path(item.filename)):
                archive.extract(item, site)
    marker = out / "licenses" / "sources.json"
    sources = json.loads(marker.read_text(encoding="utf-8"))
    packages = sources["Python packages"]
    packages.pop("onnxruntime", None)
    packages["onnxruntime-directml"] = "https://pypi.org/project/onnxruntime-directml/1.24.4/#files"
    sources["DirectML wheel SHA256"] = DML_SHA
    marker.write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8")


def populate_runtime(out, cache, ffbin, directml=False):
    runtime = out / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(fetch(cache, "python-3.12.10-embed-amd64.zip", EMBED, EMBED_SHA)) as archive:
        archive.extractall(runtime)
    # _pth disables registry, user site, PYTHONPATH and system Python discovery.
    (runtime / "python312._pth").write_text("python312.zip\n.\nsite-packages\n../app\n", encoding="ascii")
    versions = {name: copy_package(name, runtime / "site-packages") for name in PACKAGES
                if not (directml and name == "onnxruntime")}
    # ORT can be imported before Qt. Keep the MSVC runtime shipped by the Qt
    # wheel in the executable search directory as well, even on a clean PC.
    qt_bin = runtime / "site-packages" / "PyQt5" / "Qt5" / "bin"
    for item in qt_bin.glob("msvcp140*.dll"):
        copy(item, runtime / item.name)
    # The pinned Qt5 wheel carries an older VC++ standard library than ORT
    # requires. Use the compatible runtime distributed in the NumPy wheel.
    bundled_msvcp, = (runtime / "site-packages" / "numpy.libs").glob("msvcp140-*.dll")
    copy(bundled_msvcp, runtime / "msvcp140.dll")
    for name in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        copy(runtime / name, qt_bin / name)
    for name in ("pyreadline3", "tzdata"):
        try:
            versions[name] = copy_package(name, runtime / "site-packages")
        except metadata.PackageNotFoundError:
            pass
    if not directml and versions["onnxruntime"] != "1.23.2":
        raise RuntimeError("Validate the ONNX runtime version before changing the portable build.")
    lic = out / "licenses"
    copy(runtime / "LICENSE.txt", lic / "Python.txt")
    ffroot = ffbin.parent
    copy(ffroot / "LICENSE", lic / "FFmpeg-GPLv3.txt")
    copy(ffroot / "README.txt", lic / "FFmpeg-build-source.txt")
    copy(ffroot / "LICENSE", lic / "PyQt5-GPLv3.txt")
    copy(fetch(cache, "Qt-LGPL-3.0.txt", "https://www.gnu.org/licenses/lgpl-3.0.txt",
               "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118"), lic / "Qt-LGPLv3.txt")
    copy(fetch(cache, "dovi-LICENSE", DOVI_LICENSE,
               "e9d76c149b1176de4aa0202cfb6a4a266a0c4cb71959f429d670c3a857f95e52"), lic / "dovi_tool-MIT.txt")
    tool_dir = out / "app" / "tools"
    for tool in ("ffmpeg.exe", "ffprobe.exe"):
        copy(ffbin / tool, tool_dir / tool)
    dovi = ROOT / "tools" / "dovi_tool.exe"
    if sha(dovi) != DOVI_SHA:
        raise RuntimeError("Use the verified official dovi_tool 2.3.4 Windows x64 binary for this build.")
    copy(dovi, tool_dir / "dovi_tool.exe")
    sources = {
        "Python": {"version": "3.12.10", "binary": EMBED, "sha256": EMBED_SHA,
                   "source": "https://www.python.org/ftp/python/3.12.10/Python-3.12.10.tar.xz"},
        "ffmpeg": {"source": (ffroot / "README.txt").read_text(encoding="utf-8").split("Source Code: ")[1].splitlines()[0],
                   "build": "https://www.gyan.dev/ffmpeg/builds/", "sha256": sha(tool_dir / "ffmpeg.exe"),
                   "ffprobe_sha256": sha(tool_dir / "ffprobe.exe")},
        "dovi_tool": {"source": "https://github.com/quietvoid/dovi_tool/tree/2.3.4", "sha256": DOVI_SHA},
        "Qt": {"source": "https://download.qt.io/archive/qt/5.15/5.15.2/single/"},
        "Python packages": {n: f"https://pypi.org/project/{n}/{v}/#files" for n, v in versions.items()},
        "FlashSR": {"source": "https://huggingface.co/YatharthS/FlashSR", "sha256": MODEL_SHA},
    }
    (lic / "sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8")


def install_models(out, model_dir, sources):
    tools = out / "app" / "tools"
    if model_dir is None:
        if any((tools / name).exists() for name in ANIMATION_FILES):
            raise RuntimeError("This output already contains animation models. Specify --model-dir or use a new directory.")
        return
    for name, expected in ANIMATION_FILES.items():
        if not (model_dir / name).is_file() or sha(model_dir / name) != expected:
            raise RuntimeError(f"Missing or unverified animation model component: {name}")
    for name in ANIMATION_FILES:
        copy(model_dir / name, tools / name)
    sources["Animation models"] = {
        "files": ANIMATION_FILES,
        "style": "https://huggingface.co/deepghs/anime_classification/tree/5ee62e06f5f4cd68a1c2f3bc5dc9805e827d37df/mobilenetv3_v1.5_dist",
        "AnimeSR": "https://huggingface.co/kadirnar/AnimeSR_v2/blob/main/AnimeSR_v2.pth",
        "RIFE": "https://github.com/TNTwise/rife-ncnn-vulkan/releases/tag/20250112",
        "RIFE 4.6": "https://github.com/nihui/rife-ncnn-vulkan/releases/tag/20221029",
        "Real-ESRGAN animation models": ESRGAN_RELEASE,
        "Real-CUGAN SE": "https://github.com/nihui/realcugan-ncnn-vulkan/releases/tag/20220728",
    }


def windows_icon(path):
    """Render the same SVG artwork and sizes used by the Qt window and taskbar."""
    from PyQt5.QtCore import QBuffer, QIODevice
    from PyQt5.QtWidgets import QApplication

    sys.path.insert(0, str(ROOT))
    try:
        from app_identity import app_icon
    finally:
        sys.path.pop(0)

    # Keep the application alive for the lifetime of the pixmaps.
    _app = QApplication.instance() or QApplication(["build", "-platform", "offscreen"])
    icon = app_icon()
    sizes = sorted({s.width() for s in icon.availableSizes() if 0 < s.width() <= 256})
    if not {16, 32, 48, 256}.issubset(sizes):
        raise RuntimeError("Could not render the app icon from assets/app.svg")

    # ICO accepts PNG images. A zero width/height byte represents 256 pixels.
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    payload = bytearray()
    for size in sizes:
        image = icon.pixmap(size, size).toImage()
        if image.width() != size or image.height() != size:
            raise RuntimeError(f"Unexpected pixel size for the {size}px app icon")
        buffer = QBuffer()
        if not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "PNG"):
            raise RuntimeError(f"Could not encode the {size}px app icon")
        png = bytes(buffer.data())
        offset = 6 + 16 * len(sizes) + len(payload)
        directory.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset))
        payload.extend(png)
    path.write_bytes(directory + payload)


def install_app(out, icon, extra, model_dir=None):
    app = out / "app"
    for name, digest in ONNX_SCHEMA.items():
        if sha(ROOT / name) != digest:
            raise RuntimeError(f"Unexpected ONNX 1.16.0 schema or license: {name}")
    for name in APP_FILES:
        copy(ROOT / name, app / name)
    for name in extra:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or (path.suffix not in (".py", ".md", ".svg", ".txt") and path.name != "LICENSE"):
            raise ValueError(f"Unexpected release input: {name}")
        copy(ROOT / path, app / path)
    model = ROOT / "tools" / "flashsr" / "model.onnx"
    if sha(model) != MODEL_SHA:
        raise RuntimeError("Official FlashSR ONNX weights failed verification")
    copy(model, app / "tools" / "flashsr" / "model.onnx")
    images = {}
    for name, allowed in ESRGAN_FILES.items():
        src = ROOT / "tools" / name
        digest = sha(src)
        if digest not in allowed:
            raise RuntimeError(f"Real-ESRGAN distribution file failed verification: {name}")
        copy(src, app / "tools" / name)
        images[name] = digest
    sources_file = out / "licenses" / "sources.json"
    sources = json.loads(sources_file.read_text(encoding="utf-8"))
    sources["Real-ESRGAN"] = {"release": ESRGAN_RELEASE, "model": "realesrgan-x4plus", "files": images}
    sources["ONNX schema"] = {"source": "https://pypi.org/project/onnx/1.16.0/#files", "files": ONNX_SCHEMA}
    install_models(out, model_dir, sources)
    shaders = {"Anime4K_Upscale_CNN_x2_M.glsl": "716e02098a68f0d648761f2b96b4dd139e1cb09b174bb369fca3aa34328fff7e",
               "Anime4K_Upscale_CNN_x2_S.glsl": "4c53ec2e287908f7ee7bcb266b0170421626d663576468b7d7dafc62962649a4"}
    for name, expected in shaders.items():
        if sha(app / "assets" / "anime-profile" / name) != expected:
            raise RuntimeError("Anime4K shader failed verification: " + name)
    sources["Anime4K"] = {"source": "https://github.com/bloc97/Anime4K", "sha256": shaders}
    copy(app / "assets" / "anime-profile" / "NOTICE.txt", out / "licenses" / "Anime4K.txt")
    sources_file.write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8")
    copy(ROOT / "REAL_ESRGAN_NOTICE.txt", out / "licenses" / "Real-ESRGAN.txt")
    copy(HERE / "portable_start.py", app / "portable_start.py")
    for name in ("Launcher.cs", "portable_start.py", "build_portable.py", "windows-requirements.txt", "BUILD.md"):
        copy(HERE / name, app / "packaging" / name)
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    cmd = [str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/utf8output",
           "/reference:System.Windows.Forms.dll", "/out:" + str(out / (NAME + ".exe"))]
    cmd.append("/win32icon:" + str(icon.resolve()))
    subprocess.run([*cmd, str(HERE / "Launcher.cs")], check=True)
    (out / "使用说明.txt").write_text(
        f"弧光 Arcframe\n\n完整解压后双击“{NAME}.exe”。选择或拖入视频，再在右侧选择导出预设。\n"
        "默认预设为 8K 120 帧双杜比。全景声需要已有 Atmos（JOC）音轨或已配置的编码器。"
        "要保留原声，可选择 8K 120 帧原声预设。\n"
        "可分别调整分辨率、帧率、插帧、超分、性能、超分强度和音频。核对保存位置后点击“开始导出”。\n"
        "桌面预设均在本机运行。模型来源与许可见 app/third_party。\n"
        "app 和 runtime 是应用的一部分，请与启动程序放在同一文件夹。"
        "程序源码在 app 文件夹，第三方来源和许可证在 licenses 及 runtime/site-packages 中。\n",
        encoding="utf-8-sig")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output directory for Arcframe")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--ffmpeg-bin", type=Path, required=True)
    parser.add_argument("--icon", type=Path, help="Custom Windows ICO, defaults to assets/app.svg")
    parser.add_argument("--model-dir", type=Path, help="Optional tools directory with the complete animation model set")
    parser.add_argument("--directml-wheel", type=Path, help="Optional pinned DirectML wheel in place of CPU-only ONNX Runtime")
    parser.add_argument("--extra-source", action="append", default=[])
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--reuse-runtime", action="store_true")
    parser.add_argument("--zip", type=Path)
    args = parser.parse_args()
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        parser.error("Use the Windows CPython 3.12 x64 build environment.")
    out, cache = args.output.resolve(), args.cache.resolve()
    if out == ROOT or ROOT in out.parents or cache.is_relative_to(out) or (args.zip and args.zip.resolve().is_relative_to(out)):
        parser.error("Runtime, cache, ZIP and project must use separate paths.")
    marker = out / "licenses" / "sources.json"
    if args.reuse_runtime and not marker.is_file():
        parser.error("--reuse-runtime needs a completed build directory from this script")
    if not args.reuse_runtime and out.exists() and any(out.iterdir()):
        parser.error("Use a new empty output directory.")
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    if not args.reuse_runtime:
        populate_runtime(out, cache, args.ffmpeg_bin.resolve(), directml=bool(args.directml_wheel))
    if args.directml_wheel:
        install_directml(out, args.directml_wheel)
    if not args.prepare_only:
        with tempfile.TemporaryDirectory(dir=cache) as staging:
            icon = args.icon
            if icon is None:
                icon = Path(staging) / "arcframe.ico"
                windows_icon(icon)
            install_app(out, icon, args.extra_source, args.model_dir)
        if args.zip:
            checksum = args.zip.with_name(args.zip.name + ".sha256")
            if args.zip.exists() or checksum.exists():
                parser.error("ZIP or SHA-256 file already exists")
            with tempfile.NamedTemporaryFile(dir=args.zip.resolve().parent, delete=False) as pending:
                temp_zip = Path(pending.name)
            try:
                with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                    for file in sorted(out.rglob("*")):
                        if file.is_file():
                            archive.write(file, Path(NAME) / file.relative_to(out))
                os.rename(temp_zip, args.zip)
            finally:
                temp_zip.unlink(missing_ok=True)
            digest = sha(args.zip)
            with checksum.open("x", encoding="utf-8", newline="\n") as file:
                file.write(f"{digest}  {args.zip.name}\n")
            print(f"{args.zip}  SHA256 {digest}")
    print(out)


if __name__ == "__main__":
    main()
