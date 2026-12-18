# 构建弧光 Arcframe Windows 便携版

开发机使用 64 位 Windows 和 CPython 3.12。使用者只需解压整个 ZIP，双击 `弧光\弧光.exe`。

1. 用构建虚拟环境安装 `python -m pip install --only-binary=:all: -r packaging/windows-requirements.txt`。
2. 预备静态 Windows x64 FFmpeg / FFprobe 发行目录。此构建使用 [Gyan git full 2026-04-19 de18feb0f0](https://www.gyan.dev/ffmpeg/builds/)。请保留该构建的 `bin`、`README.txt` 和 `LICENSE`，选择支持 `minterpolate`、`zscale`、`libx265` 和 `dovi_rpu` 的版本。
3. 将 [dovi_tool 2.3.4](https://github.com/quietvoid/dovi_tool/releases/tag/2.3.4) Windows x64 可执行文件放入项目 `tools`。使用项目的 `flashsr_official.py` 安装/校验官方 ONNX 模型，在 `tools/flashsr/model.onnx` 保留未改动文件。
4. 从 [Real-ESRGAN v0.2.5.0 官方发行包](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0) 准备 Windows ncnn Vulkan 运行程序、运行库与通用 x4plus 权重，放入项目 `tools` 下相应位置。构建器会核对发行文件的 SHA-256 并附上许可。
5. 执行以下命令。输出目录和 ZIP 选新路径，独立于源码和缓存。脚本使用 Windows 自带的 .NET Framework C# 编译器生成启动文件，并随包写入版本和第三方来源清单。

```powershell
.\.venv\Scripts\python.exe packaging\build_portable.py --output "..\dist\弧光" --cache "..\build-cache" --ffmpeg-bin "C:\ffmpeg\bin" --zip "..\dist\Arcframe-Windows-x64.zip"
```

打包后会在 ZIP 旁生成同名 `.sha256` 校验文件。本地文件名为 `Arcframe-Windows-x64.zip`。为保持已有的 GitHub 直接下载链接有效，发布时可将上面命令中的 `--zip` 文件名改为 `8K-Dolby-Workstation-Windows-x64.zip`。两种名称都能通过便携包工作流验收，每次发布只需上传一份 ZIP 及其对应的校验文件。

构建器默认从 `assets/app.svg` 生成多尺寸 Windows 图标。要覆盖启动程序图标，可用 `--icon` 指定 ICO 文件。复用运行环境（`--reuse-runtime`）前请确认已包含 PyQt5 的 QtMultimedia 和 QtNetwork 模块、对应的 DLL 和 Qt 的 `plugins/audio` 目录。旧版运行环境缺少这些组件时请在新目录完整构建。

发行包内 `app` 存放可读的应用源码与工具，`runtime` 是隔离的 Windows Python 运行环境，`licenses` 列出依赖来源及许可证。应用采用独立子进程执行视频工具。重新构建后，在新目录解压 ZIP 并启动 `弧光.exe --smoke`，再用带音轨的短视频从图形界面实际导出。

1080p24 双级超分使用仓库随附的 Anime4K M/S 着色器。构建器校验资源并附上许可。用于该路线的 FFmpeg 还需提供 Vulkan libplacebo、HEVC NVENC、CUDA 解码和 scale_cuda。远端工作站可解压同一个包，见 [配对与验证](../remote_worker/README.md)。

AnimeSR 读取计算图时使用运行环境已有的 `protobuf` 和仓库内的 [ONNX 1.16.0 协议定义](../third_party/onnx/README.md)。构建器会核对协议文件与许可证的 SHA-256。请保留两份文件的原始换行符，无需安装完整的 `onnx` 包。

## 可选的动画模型和 DirectML

基础构建继续使用 ONNX Runtime CPU 1.23.2。只在提供 `--model-dir` 时才随包收录下面的权重和程序。把它指向包含 `models`、`rife425`、`rife-v4.6`、`realcugan` 四个子目录的文件夹，构建器按 `ANIMATION_FILES` 中的 SHA-256 逐项核验。缺少任何一项或文件不匹配都会中止构建。

| 功能 | 相对路径 | 上游来源和许可 |
| --- | --- | --- |
| 素材分类 | `models/style.onnx` | [风格分类器](../third_party/style/NOTICE.md) |
| AnimeSR v2 | `models/AnimeSR_v2.onnx` | [权重来源与 ONNX 导出方式](../third_party/animesr/README.md) |
| RealESR AnimeVideo v3 | `models/realesr-animevideov3-x2`、`-x3`、`-x4` 各自对应的 `.bin` 和 `.param` | [第 4 步的 Windows 发行包](../REAL_ESRGAN_NOTICE.txt) |
| Real-ESRGAN x4plus anime | `models/realesrgan-x4plus-anime.bin` 和同名 `.param` | [第 4 步的 Windows 发行包](../REAL_ESRGAN_NOTICE.txt) |
| Real-CUGAN SE 2× | `realcugan/realcugan-ncnn-vulkan.exe`、同目录 `vcomp140.dll`，以及 `realcugan/models-se/` 下的 `up2x-no-denoise` 和 `up2x-conservative` 两组 `.bin`、`.param` | [Windows 20220728 发行包和许可](../third_party/realcugan/README.md) |
| RIFE 4.6 | `rife-v4.6/flownet.bin` 和 `flownet.param`，与 4.25 共用推理程序 | [Windows 20221029 发行包](https://github.com/nihui/rife-ncnn-vulkan/releases/tag/20221029)（保留 CRLF） · [许可](../third_party/rife425/README.md) |
| RIFE 4.25 | `rife425/rife-ncnn-vulkan.exe`、`rife425/vcomp140.dll`、`rife425/rife-v4.25/flownet.bin` 和 `flownet.param` | [程序和权重说明](../third_party/rife425/README.md) |
| RIFE 4.25 Lite、4.26 | `rife425/rife-v4.25-lite/` 和 `rife425/rife-v4.26/` 下的 `flownet.bin` 与 `flownet.param`，共用 4.25 推理程序 | [原始模型与许可](../third_party/rife425/README.md) |

Real-CUGAN 的两个 `.param` 文件保留 Windows 发行包中的 CRLF，RIFE 4.25、4.25 Lite 和 4.26 的 `.param` 文件保留上游 LF。不要把三个 NCNN 程序目录中的 `vcomp140.dll` 相互覆盖。

`--directml-wheel` 是独立选项。它将 [ONNX Runtime DirectML 1.24.4](https://pypi.org/project/onnxruntime-directml/1.24.4/#files) 的 CPython 3.12 Windows x64 发行包校验后放进便携运行时，替代 CPU 专用包，同时保留 CPU 执行提供程序。构建机的 Python 环境不受影响。若要从已有 CPU 构建切换到 DirectML，请使用新的输出目录。

```powershell
python -m pip download --only-binary=:all: --no-deps --dest ..\build-cache onnxruntime-directml==1.24.4
python packaging\build_portable.py --output "..\dist-animation\弧光" --cache "..\build-cache" --ffmpeg-bin "C:\ffmpeg\bin" --model-dir ".\tools" --directml-wheel "..\build-cache\onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl" --zip "..\dist-animation\Arcframe-Windows-x64.zip"
```

验收时在独立目录解压，先检查 `licenses/sources.json` 的模型清单，然后用 `runtime\python.exe -c "import onnxruntime as ort; print(ort.get_available_providers())"` 查看运行时。用一段带音轨的二维短片实跑自动选择与手选导出，读取成片旁的质量报告确认实际执行的模型。公开分发前还需核对第三方权重、二进制和运行库的各项许可。
