# <img src="assets/app.svg" alt="" width="40" height="40" align="middle"> 弧光 Arcframe

弧光是一款 Windows 视频增强工具。导入视频，预览镜头，在同一窗口选择插帧、超分和音频参数，最高可导出 8K 120 帧 MP4。成片旁的质量报告记录实测帧率、切镜、杜比视界和音轨。

**[下载 Windows x64 便携版](https://github.com/a13718434469/Arcframe/releases/latest/download/Arcframe-Windows-x64.zip)** · [SHA-256](https://github.com/a13718434469/Arcframe/releases/latest/download/Arcframe-Windows-x64.zip.sha256) · [v4.0.0 发布说明](https://github.com/a13718434469/Arcframe/releases/tag/v4.0.0) · [English](README.en.md)

完整解压 `Arcframe-Windows-x64.zip`，双击 `弧光\弧光.exe` 即可启动。便携版已包含 Python 运行环境、FFmpeg 和视频增强模型。使用 GPU 加速时，请先更新显卡驱动。

**拖入视频或按 Ctrl+O 导入，确认右侧参数后点「开始导出」。** 默认输出 8K、120 fps、杜比视界 8.4 和杜比全景声。全景声需要合规的 E-AC-3 JOC 音轨或已配置的授权编码器。普通音轨可点「改用原音轨」保留原声。

![弧光导出后的原片、并排对比和成片播放](docs/desktop/workstation.gif)

录制画面节选自 [《Hero》](https://studio.blender.org/projects/hero/)，© 2018 Blender Foundation / Daniel Martínez Lara，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。示例经截取、缩放、调整帧率、插帧和预览色调映射。

- 点左侧镜头或拖动下方时间线定位原片。超过 3 分钟的素材会自动切换到等距采样。未检测到切镜时，也可点击「镜头」旁的按钮切换到采样视图。定位和缩放不影响导出范围。
- 用画面下方的播放条播放、暂停或逐帧查看。点扬声器展开音量条，只调整试听音量。右上角可放大画面，按 Esc 退出专注预览。
- 右侧「导出设置」可直接选预设。改动任一参数会切到「自定义」并保留其他设置。点标题旁的重置按钮可恢复默认预设。

## 导出后对比

导出完成会打开「并排对比」。左侧是原片，右侧是成片，共用播放、暂停、逐帧和时间线定位。点击预览上方的「原片」「并排对比」「成片」或按 Alt+1、Alt+2、Alt+3 切换，保留当前位置。并排时只播放成片的声音。要复看以前的导出，先导入原片，点「对比…」选择同一时间线上的成片。文件名菜单也可以换一个成片。

高负载的成片会在本机生成临时预览文件，切换素材或关闭窗口时释放。内置播放最高 60 fps，HDR 会映射到 SDR 显示。逐帧检查可以读取成片本身。检查原始 120 fps 和杜比视界效果，请用支持相应规格的播放器和显示设备打开实际成片。

「画幅」默认沿用原片比例。例如 960 × 402 的宽银幕素材选 8K 时输出 7680 × 3216。需要 7680 × 4320 时选「固定画布 · 补边」，上下各加 552 像素黑边。两种模式均保留完整画面，最终尺寸按偶数像素对齐。

## 素材推荐

导入后，「导出设置」下方会列出建议的分辨率、帧率和理由。点「应用」只改变这两项，保留手选模型、音频、码率和保存目录。建议不会自动开始导出。如果保留的模型或音轨与素材不兼容，仍需按界面提示调整。

- 分辨率以画面比例和处理能力为依据。可超分的 8-bit SDR 素材优先选每边接近 2 倍的画布，非标准比例按原比例放大。HDR、高位深或超过模型输入范围的画面优先保留原尺寸。
- 帧率优先考虑原始节奏。适用的 23.976、24、25、29.97 和 30 fps 素材建议精确倍频到 47.952、48、50、59.94 和 60 fps。隔行片源可按场频去隔行。高帧率、时间基准不稳定或不适合插帧时优先沿用原帧率。
- 对安装了风格模型的版本，抽样时还会比较每个位置最多 6 张连续画面，跳过差异很大的画面对。至少有 6 对有效样本且过半或恰好一半近似静止时，建议保留原帧率。短片或缺少模型时可仅按视频参数推荐。建议属于经验规则，混剪和局部快速运动仍需查看具体片段。

## 选择预设

| 预设 | 画面处理 | 音频 |
| --- | --- | --- |
| 8K 120 帧 · 双杜比（默认） | 自动匹配插帧和超分 | 杜比全景声 |
| 8K 120 帧 · 原声 | 自动匹配插帧和超分 | 原音轨 |
| 8K 原帧率 · 原声 | 保留帧率，自动超分 | 原音轨 |
| 4K 120 帧 · 原声 | 自动匹配插帧和超分 | 原音轨 |
| 4K 60 帧 · 双杜比 | 自动匹配插帧和超分 | 杜比全景声 |
| 4K 60 帧 · 原声 | 自动匹配插帧和超分 | 原音轨 |
| 4K 原帧率 · 原声 | 保留帧率，自动超分 | 原音轨 |
| 4K 原帧率 · 无损优先 | 保留帧率，自动超分 | Hi-Res 无损优先 |
| 1440p 60 帧 · 原声 | 自动匹配插帧和超分 | 原音轨 |
| 1080p 60 帧 · AAC | 自动匹配插帧和超分 | AAC 192 kbps |
| 720p 原帧率 · 预览 | 常规缩放，保留帧率 | AAC 128 kbps |
| 原尺寸 120 帧 · 原声 | 保留尺寸，自动插帧 | 原音轨 |
| 原尺寸原帧率 · 杜比视界 | 保留原尺寸与帧率，按需重新编码 | 原音轨 |

全部预设均在本机导出杜比视界 8.4。按交付规格选预设后，弧光会结合素材选择需要的模型。无法直接复制所选音轨时，可点「改用 AAC」或自行选择编码。

### 自定义参数

| 导出设置 | 可选参数 |
| --- | --- |
| 分辨率 | 8K、4K、1440p、1080p、720p、跟随原片或手动输入偶数宽高。尺寸是上限，实际分辨率随画幅和方向调整 |
| 帧率 | 120、60、59.94、23.976 等常用档位，跟随原片或自填数值。8K 最高 120 fps，较低分辨率最高 240 fps |
| 插帧 | 自动、RIFE 4.25（动画、快速运动）、4.25 Lite（长片、低算力）、4.26（运动细节对照）、4.6（轻量预览）、FFmpeg MCI（实拍、常规运动）。提高帧率时生效 |
| 超分 | 自动、AnimeSR v2（二维动画、线稿）、AnimeVideo v3（番剧、快速放大）、Real-CUGAN SE（保留噪点或保守修复）、ESRGAN Anime（插画、动画单帧）、Real-ESRGAN（实拍、三维渲染）或关闭 |
| 性能 | 速度、均衡（默认）、画质。保留手选模型、输出尺寸和帧率 |
| 超分强度 | 0% 跳过超分模型，100% 使用完整增强结果。中间值将同一帧的平滑缩放结果与超分结果混合，可减轻过锐的轮廓。双击滑块恢复 100% |
| 音频 | Atmos、复制原音轨、Hi-Res、AAC、E-AC-3 或静音。可替换独立音轨，AAC 和 E-AC-3 可调码率 |

全景声需要现有 E-AC-3 JOC 音轨，或已配置且获得授权的 Atmos 编码器。普通 AAC 素材可以改选「复制原音轨」保留原声。取消导出会保留素材和参数。

## 预估导出时间

选择素材和参数后，右侧会显示这台电脑以相同配置导出的预计用时。首次没有记录时，开始导出几帧后再估算。画面处理、杜比元数据分析和封装的速度不同，软件会分阶段更新剩余时间。首次显示的「画面约剩」只计算视频处理阶段。

预估使用本机的成功导出记录。按输入和输出尺寸、帧率、模型、性能档、混合方式和音频配置等分组，每组最多保留 5 条用时记录，最多 64 组。计时记录只保存配置摘要和耗时，不含文件名、路径或画面。首次加载模型、长静帧、分批推理、显卡温度和其他任务都会影响实际用时。

## 怎样选择画面模型

弧光使用 [deepghs MobileNetV3 v1.5 dist](third_party/style/NOTICE.md)，通过 ONNX Runtime 在本机 CPU 上识别。长片在约 10%、30%、50%、70%、90% 的位置取样，10 秒内的短片均匀采样。每组仅一张 384 × 384 RGB 画面参与分类，跳过接近纯色的样本。动画、漫画和插画的分数相加作为二维类别，另两类为三维渲染、实拍或非绘画。

至少需要 3 张有效样本，平均分最高类别的得分须达到 72%，且至少 75% 的样本投票一致。否则按「混合或未识别」处理。模型选择按整段视频生效，鼠标悬停可看采样与得分。混剪片可以分别手动指定插帧和超分模型。

弧光会复用分类时已解码的画面。每个位置最多取 6 张相邻帧，只在同一组内比较像素变化，跳过纯色帧和变化特别大的跳变。至少 2 组、6 对有效相邻帧才会判断画面变化。近静止帧对占比达到一半时标为静帧较多，其他情况按帧差中位数分为变化较小、连续运动和变化较大。帧差是运动的近似指标，闪光或镜头变化也会影响它。

| 片源 | 均衡档提高帧率 | 均衡档放大适用的 8-bit SDR |
| --- | --- | --- |
| 二维动画 | 变化较小或静帧较多用 RIFE 4.6，其他情况用 [RIFE 4.25](third_party/rife425/README.md) | 有效画面放大至 2× 内优先 [CUGAN 保守](third_party/realcugan/README.md)，超过 2× 至 3× 用 AnimeVideo v3，更大倍率优先 [AnimeSR v2](third_party/animesr/README.md) |
| 静帧较多的二维内容 | RIFE 4.6 | 超过 2× 时普通动画用 AnimeVideo v3，明确识别为插画或漫画时用 ESRGAN Anime |
| 三维渲染 | 变化较小或静帧较多用 RIFE 4.6，其他情况用 RIFE 4.25 | Real-ESRGAN x4plus |
| 实拍、混合或识别不确定 | FFmpeg MCI。如果投票在二维和三维间分散，但绘制画面合计得分足够高，插帧沿用三维策略 | Real-ESRGAN x4plus |

放大倍率按有效画面计算，不含黑边。相邻帧不足时，二维内容在均衡和画质档沿用 AnimeSR v2 与 RIFE 4.25。速度档偏向轻量模型，变化较大时，或连续运动且插至三倍以上时，优先 RIFE 4.25 Lite，其他绘制画面优先 RIFE 4.6。速度档的二维超分超过 2× 时优先 AnimeVideo v3。画质档对绘制画面优先 RIFE 4.25，超过 2× 的动态二维画面优先 AnimeSR v2。

切换输出规格或性能档会复用已取得的分析，手选模型仅锁定对应一项。模型按整段选择，导入时不试渲染。界面会显示自动选择的理由和缺失模型的替代方案，质量报告的 `export.picture_plan` 下可查看 `style_analysis`、`auto_reasons` 和 `model_notes`。

| 性能档 | AnimeVideo v3 推理倍率 | 需要重新编码时的 x265 设置 |
| --- | --- | --- |
| 速度 | 2× | veryfast · CRF 20 |
| 均衡 | 根据有效画面尺寸选 2×、3× 或 4× | fast · CRF 18 |
| 画质 | 4× | medium · CRF 16 |

画质档通常需要更长时间和更多存储空间。性能档不改变音频处理。想降低超分带来的锐化感，可先试 60%–80% 的超分强度。除 0% 外，降低强度仍需执行模型推理。

想比较插帧细节，可手选 RIFE 4.25 Lite 或 4.26，在运动较大的段落检查遮挡和细线。Real-CUGAN SE 提供不降噪和保守修复两种 2× 权重。可以先用同一段素材比较发丝、字幕边缘和暗部纹理，再决定是否换模型。手选结果只在模型可用时执行。

对低速平移的二维动画，RIFE 在三倍及以上插帧、原片不超过 1920 × 1080 像素总量时会显示「慢移修正」。0% 只关闭节奏修正，100% 沿用默认校正幅度。检测到时序偏差时，仅对合适的低变化区域做小幅修正。原始帧、硬切和明显遮挡区域保持原有处理，原片本身的静帧不会被强行改成运动。

- 新模型随完整模型包提供。[便携版构建说明](packaging/BUILD.md)列出可选文件。基础包缺少模型时，自动模式会提示并保留原有处理方式。手选模型不可用时会要求更换设置。
- Real-CUGAN SE 使用 2 倍推理，AnimeVideo v3 使用 2 至 4 倍，其余超分模型使用 4 倍，最后按所选画幅适配尺寸。高于 1080p 的输入和 HDR 等高精度画面沿用高精度缩放。低帧率 HDR 暂不支持运动插帧。
- 24 fps → 120 fps 生成四张中间帧。23.976 fps 片源选择 119.88 fps 可使用整倍数批处理。遇到检测出的切镜，保留原有剪辑时刻并重置 AnimeSR 时序状态。
- AnimeSR v2 在 100% 强度时直接传递无损 GBR 像素平面，部分强度的混合结果使用 RGB24 直接送入编码器。两种方式均省去中间 PNG 的二次压缩，保留原有模型、浮点时序状态和编码参数。
- DirectML 在输入画面最多拆成 4 块时，尝试将 AnimeSR 的浮点反馈和隐藏状态保留在显存中。首帧与原路径逐值核对，校验失败会自动回退。超过 4 块时，CPU 在显卡推理期间拼接上一块并准备下一块。是否启用取决于片源尺寸和运行环境，导出到 8K 也适用。详见 [AnimeSR 推理说明](third_party/animesr/README.md)。
- 质检报告的 `export.picture_plan` 记录风格判断和所选方案，`export.video_interpolation` 记录实际 RIFE 推理，`export.video_super_resolution` 记录超分模型、权重指纹、强度和帧数。`export.elapsed_seconds` 为质检完成时的累计用时，重新编码时 `export.encoder` 记录实际编码参数。

## 原片和 8K120 成片

《Big Buck Bunny》同一段 2.5 秒动画。左边是 640 × 359、24 fps 原片，右边是 7680 × 4320、120 fps 成片。下方为缩小、慢放的 SDR 预览，下载 MP4 可以按原速检查运动和 HDR。

![同一时刻的原片和成片，慢放观察硬切前后的画面](docs/comparison/big-buck-bunny.gif)

[下载原片](https://github.com/a13718434469/Arcframe/releases/download/v3.3.0/big-buck-bunny-source.mp4) · [下载 8K120 成片](https://github.com/a13718434469/Arcframe/releases/download/v3.3.0/big-buck-bunny-8k120.mp4) · [逐帧核验及复现方法](docs/comparison/README.md)

原片第 24 帧与成片第 120 帧同在 1.000 秒切镜。成片有 300 帧 Dolby Vision 8.4 亮度元数据，保留影片原始 AAC 音轨。对比动画 © 2008 Blender Foundation，节选、超分与色调映射由本项目完成。[素材授权与署名](docs/comparison/NOTICE.md)

**细线、遮挡和连续切镜**另有一段带 120 Hz 运动真值的测试片，可查看误差最大的插值帧，并对照两台机器的实测耗时、显存和临时空间。[运动测试与硬件实测](docs/comparison-lab/README.md) · [测试原片](https://github.com/a13718434469/Arcframe/releases/download/v3.3.0/motion-lab-source.mp4) · [8K120 输出](https://github.com/a13718434469/Arcframe/releases/download/v3.3.0/motion-lab-8k120.mp4)

## 开始制作

| 你想做什么 | 从哪里开始 | 得到什么 |
| --- | --- | --- |
| 先看自己的素材怎么处理 | `--master-8k120 --plan` | 读取片源后列出目标尺寸、帧率、插帧方式、缩放方式和 Atmos 要求，全程不渲染 |
| 制作本地 8K120 双杜比母版 | 桌面默认「8K 120 帧 · 双杜比」或用 `--master-8k120` | 桌面默认 120 fps，命令行可按片源匹配到 120000/1001 fps。视频为杜比视界 8.4，音频为 E-AC-3 JOC。需要现有 Atmos 或已配置的编码后端 |
| 保留常规音轨 | 选「8K 120 帧 · 原声」或「4K 60 帧 · 原声」 | 直接复制可封装进 MP4 的原音轨 |

**先试一次。** 电脑上已有 Python 3.10+ 和 FFmpeg 的 `ffprobe` 时，在本版源码目录运行下面的命令。随附的 1 秒示例由 FFmpeg 测试图和正弦音生成，预览只用 Python 标准库，无需下载模型。

```powershell
python cli.py --master-8k120 -i assets/preview-24fps.mp4 --plan
```

示例的 `output_fps` 应为 `120`，普通 AAC 音轨会显示 `encode_atmos`。换成自己的素材后，`copy_joc` 表示可复制已有 Atmos，`missing_audio` 表示需要另配音轨。

逐行 1080p24、8-bit SDR 素材可按运动轨迹插到 120 fps。24000/1001 fps 素材以 120000/1001 fps 输出。4K 源走高精度缩放，适合的低分辨率 SDR 会尝试 Real-ESRGAN。预览显示计划，成片报告记录实际结果。低帧率 HDR / 10-bit 素材可使用原帧率预设或高级转码流程。预设启用 FFmpeg 切镜检测，对需要逐帧对齐硬切的素材，请核对切点附近的合成帧。

**开始渲染。** 在 Windows x64 安装项目运行环境，然后指定片源和匹配的 Atmos 音轨。若 Atmos 就在视频中，省略 `--audio`。从普通音轨制作新的 JOC 需要配置编码后端。[Atmos 配置与验收](ATMOS_SETUP.md)

```powershell
.\setup.bat -CoreOnly
.\.venv\Scripts\python.exe cli.py --master-8k120 -i "clip.mp4" --audio "soundtrack.eac3" -o "master.mp4"
```

制作保留原声的画面对比时，显式使用 `--audio-mode copy`。这会复制所选音源的首条音轨；AAC 原声的成片仍为 AAC。母版插帧会先读取原片的切镜时间，在检测到的硬切前保持旧镜头，到达切点后的第一个 120 fps 时间刻度才显示新镜头。质检报告的 `export.cut_protection` 记录检测数量和受保护的输出帧数。

## 保存位置与本地导出

桌面版默认将成片放在系统「视频」目录下的 `弧光` 文件夹。底栏显示实际路径，点「保存到」后会记住所选目录。升级时保留已选目录。若目录失效，下次启动将恢复默认位置。`--output-dir` 只覆盖本次运行。完成后可播放成片或打开文件夹。

弧光桌面版的全部预设和自定义任务都在本机运行。需要使用自己的远端工作站时，可按[远端配对说明](remote_worker/README.md)使用独立的命令行工具提交和取回任务。

桌面预设按素材的显示比例和方向匹配输出尺寸。源素材决定能保留的真实细节，超分模型推测出的纹理可能与原始拍摄细节有差异。已调色的 HDR 和杜比视界素材使用高精度处理。

便携版包含 RIFE 4.25、AnimeSR v2、Real-CUGAN SE、Real-ESRGAN 等模型，以及 FFmpeg、dovi_tool 和 FlashSR。开发者可用 `run.bat` 打开单页导出界面，或用 `main.py` 打开高级工作站。

### 命令行兼容性

已有脚本仍可使用 `python cli.py --bili-one-click -i "原视频.mp4"`。该旧接口按片源决定帧率和音轨，保留原有处理与质检规则。

部分播放器或平台会再次转码。成片质量报告描述本地文件，实际播放规格需在目标设备另行确认。

### 高级工作站

高级工作站（`main.py`）可选择 **免费本地制作：杜比视界 + 按素材选音质**。拖入视频即可，也可另外拖入要使用的音频。已有 E-AC-3 JOC 时可保留 Atmos；有符合规格的无损母版时可交付 Hi-Res；只有普通 AAC / MP3 时保留原音。免费模式不需要杜比账号、商业编码器或 AWS。需要从普通音轨新编码 Atmos 时，可切换到独立的“双杜比”方案，见 [Atmos 安装与验收](ATMOS_SETUP.md)。

**2.4 验证状态：**音频母版、后端接入、严格质检、取消恢复和界面流程已经实现并完成本地回归；开发环境尚未配置可运行的授权 DEE 或 AWS 编码账户，**普通 PCM → 真正 JOC 尚未实跑，B站双标也尚未验收**。预制 Atmos 夹具证明的是保留、适配与校验，不代替新 Atmos 编码测试。本轮没有上传媒体、创建收费云任务或代用户发布投稿。

普通 SDR 的高光扩展采用独立、保色相的连续曲线；已有 HDR 不重复扩展。仅杜比视界、常规导出、原片保留和 AI 增强仍可手动选择；命令行旧默认仍为原片保留。

![Python](https://img.shields.io/badge/Python-3.10+-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![Desktop](https://img.shields.io/badge/Desktop-Windows-orange)

## 选择适合素材的方案

| 界面方案 | 路线 | 适用素材与行为 |
| --- | --- | --- |
| 免费本地制作（推荐） | 自动选择 `preserve` / `transcode` | 合规 8.4 画面保留，其他画面自动制作。音频优先保留现成 JOC，其次为 Hi-Res 规格无损，再按实际源音质输出 |
| B站双杜比 · 自动制作 | 自动选择 `preserve` / `transcode` | 画面目标为 8.4；已有 JOC 保留，普通音轨通过配置的真实编码器制作 Atmos。最终两种格式均须通过本地检查 |
| 原片保留（不重新编码） | `preserve` | 可直接封装为 MP4 的普通视频；保持视频码流，自带音轨直接使用，也可单独替换音频 |
| B站杜比 · 保留原片 | `preserve` | 已有合规 Dolby Vision 8.4 素材；保留视频编码、尺寸、帧率、位深和杜比数据，封装为 MP4。已有 E-AC-3 JOC / Atmos 可原码流复制 |
| 仅杜比视界 · 自动制作 | `transcode` | 从 SDR / HDR 素材制作 HLG 基础层，分析每个最终编码帧后生成 **8.4 RPU**；也可手动提供配套 RPU。此方案不要求 Atmos |
| 高质量常规导出 | `transcode` | 以源精度解码，按目标进行高精度色彩处理，最终编码为 10-bit HEVC；默认沿用源尺寸、帧率和 SDR / PQ / HLG 类型 |
| AI 增强 · 插帧与超分 | `enhance` | 按需使用 RIFE 插帧、Real-ESRGAN x4 超分和分批编码；面向 SDR，使用 8-bit RGB 工作帧 |

原片保留不会为了凑成 8K / 120fps 而重新编码。重新编码不保证与源文件完全一致，AI 超分和插帧也可能引入伪影。建议先检查短片，再处理长片。

### 免费制作与 Hi-Res 投稿

**想改善发闷的音乐或视频原声**，在免费方案的“声音处理”里选择“AI 音质增强 · 补充高频细节”。工作站检测源音轨的有效频带，用本地 NovaSR 模型预测高频，只把推测的高频成分加入原声，并保留左右声道。符合条件时输出 48 kHz、16-bit ALAC，报告注明 AI 重制。这一处理适用于单声道和立体声的带限素材；完整频带、高解析无损母带和现成 Atmos 等按检测结果保留。高频是估算值，效果可通过同音量试听判断。[NovaSR 作者的模型说明与音乐示例](https://huggingface.co/YatharthS/NovaSR)

常规 Windows 安装会准备音质增强模型。已有环境可运行 `.\.venv\Scripts\python.exe music_sr_backend.py` 安装，附加 `--verify-only` 只做本地校验。命令行在 `--auto-free` 或 `--audio-mode hires` 后添加 `--music-sr`。程序在本机处理音频，在输出前校验声道、样本数与最终封装。

**有底噪的对白**可在“声音处理”里另选“人声降噪 · 减轻对白底噪”。工作站会在本机运行 RNNoise 模型，压低人声之间的风扇声等背景噪声。适用于普通有损单声道和立体声录音。它会保留部分原声，处理结果按源采样率保存为 16-bit ALAC。

首次使用 AI 降噪可运行 `setup.bat -CoreOnly -WithAudioAI`。已有环境只需运行 `.\.venv\Scripts\python.exe install_audio_model.py` 安装约 298 KB 的模型；`--verify-only` 可离线校验模型。命令行在 `--auto-free` 或 `--audio-mode hires` 后添加 `--ai-denoise`。程序只在安装时从作者的固定版本下载模型并核对 SHA-256，之后可离线处理。参见 [RNNoise 模型来源](https://github.com/GregorR/rnnoise-models/tree/3eee541a283fd3b8f81b85b1748e3b9ccbefa04d/somnolent-hogwash-2018-09-01) 与 [FFmpeg arnndn 滤镜](https://ffmpeg.org/ffmpeg-filters.html#arnndn)。

[B站官方 Hi-Res 投稿须知](https://www.bilibili.com/blackboard/activity-m1vS5T9l2t.html)列出的音频门槛是支持的无损编码、至少 48 kHz、至少 24 bit；其中包含 ALAC、FLAC、PCM。说明将 48 至不足 96 kHz 和 96 kHz 及以上分作两个平台输出档位。Hi-Res 描述声音的采样和保存精度，区别于描述声场的 Dolby Atmos。

工作站不会把 16 bit、44.1 kHz 或有损音源升规格来取得标识。常见整数 PCM / FLAC 母版按源采样率输出为 ALAC；超过 ALAC 表达能力的精度或布局视素材保存为 PCM。导出后将最终音轨与按视频时间轴对齐的源音轨逐样本核对。它能验证文件和采样，无法证明来历未知的 WAV 在更早阶段是否曾被有损压缩。优先用自己的录音、工程直接导出的母版。

投稿时上传最终 MP4；若创作中心提供“Hi-Res 无损音质”，请勾选。等转码完成，在支持的播放器上分别查看“杜比视界”和“Hi-Res 无损”。没有 Atmos 的片子不用于测试“杜比全景声”。历史活动报名页不是账号或平台当下开放情况的证明。

### B站杜比与双标

- B站创作中心公开指引列出 **HLG、BT.2020、10-bit HEVC、Dolby Vision Profile 8.4、MP4 / MOV / M4V**。该页编辑于 **2021-11-22**，列出的尺寸 / 帧率为 3840×2160 / 60fps，建议码率约 30Mbps。应用将这些作为保守交付参考与提示，**不把旧文档当作当前平台的完整限制**；竖屏按相应长短边参考检查。[B站官方指引](https://www.bilibili.com/opus/560508706903943321)
- Dolby 的 **2024-03-26** 视频分享服务 FAQ 也说明应依据目标服务选择杜比配置，B站对应 Profile 8.4。PQ / Profile 8.1 不能通过改标签等同于 HLG / Profile 8.4。[Dolby 官方 FAQ](https://professionalsupport.dolby.com/s/article/Dolby-Vision-for-video-sharing-services-FAQs?language=en_US)
- 本地检查核实 Profile 8 / 基础层兼容 ID 4、HLG、BT.2020、4:2:0 10-bit、RPU / 基础层与单层声明，不能证明 RPU 与每个镜头的视觉匹配。
- “杜比视界 + 全景声双标”需要真实 Atmos 音轨。只有 FFprobe / 可选 MediaInfo 给出明确 JOC / Atmos 编码证据时，程序才确认 Atmos；普通 E-AC-3、多声道或音轨标题里的 “Atmos” 不作为证明。
- 优先复制已有 **E-AC-3 JOC / Atmos**。普通素材的自动 Atmos 路线使用 48kHz / 24-bit 空间 PCM 母版，经真实编码器生成 JOC；FFmpeg 自带普通 E-AC-3 编码器不能替代此步骤。TrueHD Atmos 会解码为受支持的声道素材重新制作，原对象信息不会直接保留。
- B站当前公开帮助列出 E-AC-3 Atmos、6（5.1）或 8（7.1）声道，推荐 48kHz，码率写作“320以上kbps”。本程序新生成音轨严格检查 48kHz、至少 320kbps、真实 JOC 证据和时长；AWS 请求使用 768kbps。[B站官方 Atmos 帮助](https://www.bilibili.com/blackboard/help.html#/?qid=300&pid=297)
- **本地格式通过不等于 B站已经认可。** 最终要等待创作中心转码，并在支持的回放环境中确认杜比视界 / 全景声选项及实际效果。报告默认始终记录 `platform_verified: false`；程序不会自动发布投稿。

## 安装与启动

自动安装脚本支持 Windows 10 / 11、**64 位 Python 3.10+**。原片保留 / 转码不需要 AI GPU。RIFE 和 Real-ESRGAN 使用 Vulkan，需要支持 Vulkan 的 GPU 与正常驱动，不要求 CUDA / PyTorch。

```powershell
git clone https://github.com/a13718434469/Arcframe.git
cd Arcframe

# 基础环境、FFmpeg、dovi_tool 与 Python 依赖
.\setup.bat -CoreOnly
.\run.bat

# 安装高级工作站依赖和基础模型
.\setup.bat -WithDovi

# 仅检查安装；或在已手动放好工具时仅装依赖并检查
.\setup.bat -VerifyOnly
.\setup.bat -SkipDownloads
```

`setup.bat` 不加参数会安装高级工作站依赖和基础模型。需要完整动画模型和 DirectML 运行环境时，可直接下载页首的便携版，或按[构建说明](packaging/BUILD.md)准备相应文件。安装器使用项目内 `.venv`，从原项目官方发行包下载，校验 FFmpeg 官方 SHA256，跳过已完整安装的工具。工具包下载最多等待 20 分钟，校验清单最多等待 2 分钟，失败后可重试或手动安装。首次运行 `run.bat` 缺少可用环境时，会安装基础环境。

Python 依赖包含 `boto3`。安装工作站不会获得 Dolby 商业编码器许可证，也不会创建 AWS 账户、存储桶或服务角色。自动生成 Atmos 需要按 [配置说明](ATMOS_SETUP.md) 选择可用后端；仅保留已有 JOC 不需要新编码器。

也可直接运行以下任一桌面入口。

```powershell
# 单页导出界面
.\.venv\Scripts\python.exe consumer_app.py

# 高级工作站
.\.venv\Scripts\python.exe main.py
```

### 高级工作站使用（`main.py`）

1. 把视频拖到窗口，或点击“添加文件”。整段视频直接使用原音；也可同时拖入一个视频与一个音频，或者先后添加。
2. 检查界面显示的导出方案与音轨。选免费方案即可本地制作。若您明确要把普通音轨编码为新的 Atmos，请切换到双杜比，再配置已授权 DEE 或 AWS。输出文件不会覆盖原文件。
3. 点击“开始处理”。如需替换音轨，将音频拖到音轨区域；该区域也可从另一视频容器读取音轨。“使用原音”可撤销替换。双杜比方案没有音轨时会要求添加音频；编码器未就绪时不会开始昂贵的视频处理。
4. 需要修改输出尺寸、色彩、AI 或杜比制作参数时再展开“调整设置”。8.4 默认自动生成逐帧元数据，无需手动寻找 RPU；8.1 仍需提供外部配套 RPU。若素材的实际帧仍缺少动态范围信息且带有 BT.2020 信号，先选择源动态范围（SDR / HLG / PQ）再开始。
5. 完成后打开输出目录，按需查看本地质检结果。

桌面默认正常最大化，保留系统标题栏和任务栏；使用标准窗口按钮可还原大小。界面使用较大字体与按钮，并适配高 DPI。高级参数、质检详情和日志默认收起，滚动不会意外改变下拉选项。

智能默认会保留已经合规的 8.4 画面；其他普通 SDR / HLG / PQ 素材使用 CPU 高精度自动制作，输出沿用源尺寸与帧率并保守限制在 4K / 60fps，不自动开启 AI。双杜比目标下，WAV、FLAC、AAC 等普通音轨进入 Atmos 制作；仅杜比视界或常规导出方案可使用 AAC。把音频改为普通编码或静音，不会取消双杜比的严格要求；需同时明确改选其他交付方案。一次只处理一个视频，多视频或无效文件会明确提示且保留当前输入。导入检查保持响应，开始处理后锁定素材，避免混用。

应用图标由 `assets/app.svg` 和 `app_identity.py` 提供，多尺寸本地渲染，无网络素材依赖。程序从实际 PyQt5 包位置设置插件目录，支持含中文的安装路径。

## 画质与色彩流程

**原片保留**直接复制视频码流，检查编码、尺寸、精度、色彩和杜比配置，并比较编码视频负载的 SHA256。它保留原有 RPU 及时序，避免重新调色或插帧后沿用不匹配的元数据。

**原生高精度转码**不先经过 8-bit PNG。以源精度解码，按 SDR / PQ / HLG 信息处理，必要时使用浮点工作格式，最终量化为 4:2:0 10-bit HEVC。HDR → SDR 使用明确色调映射；SDR → HDR 不会恢复原素材不存在的高光或色彩细节。

**AI 增强**按目标帧率计算 RIFE 输出，使用 Real-ESRGAN x4 模型并分批超分 / 编码。它仍使用 8-bit SDR RGB 工作帧，不能代替原生 HDR 母版流程；高于工作尺寸的源素材会缩小。优先保画质时应选择保留原片或原生转码。

**杜比重新制作**中，8.1 使用 PQ 基础层，8.4 使用 HLG 基础层。外部 RPU 必须对应最终画面的色彩、裁切、尺寸、镜头及时序，帧数须完全匹配。改变画面或帧率后不应直接沿用源 RPU；静态模板元数据不等于专业动态调色分析。

### 自动 HDR 重制与动态元数据

新版在最终 HLG 画面上逐帧测量亮度，再按检测到的镜头写入 Level 1 元数据。同一镜头使用稳定的映射参数，只在镜头起点设置刷新标志。复核时会从最终文件提取元数据，核对每帧的值以及刷新位置。这样能减少同一镜头里因元数据反复刷新引起的亮度波动；原片拍到的闪光和动画特效仍会保留。杜比也在[内容制作指南](https://professionalsupport.dolby.com/s/article/Dolby-Vision-Content-Creation-Best-Practices-Guide?language=en_US)中介绍按镜头分析。这里的分镜和聚合属于本项目的独立实现。

自动 8.4 流程只编码一次 HLG 基础层，再分析**最终编码后的每一帧**，因此元数据对应最终尺寸、帧率与画面。SDR 先转为浮点线性 BT.2020，采用整片固定、连续且保持 RGB 比例的高光扩展曲线（默认峰值目标 600nits，可设 100–1000）；HDR 源仅进行需要的色彩转换，不重复 SDR 扩展。该处理不会恢复源片已经剪掉的高光细节。Profile 5 的专用 IPT 色彩转换不在此 CPU 路线内，应先输出正确 HLG / PQ 母版；原码流保留不受影响。

分析器使用 NumPy 在 CPU 上流式处理原生 4:2:0 像素，从已安装 dovi_tool 取得实际 Profile 8.4 composer，按同一映射重建 PQ RGB，再测量逐帧 min / max / avg 并生成 L1。不会把通用 HLG 亮度统计直接套入另一套 RPU 映射。原始测量值与 CM4 合法范围夹限后的实写值同时保存；封装后再次提取全部 RPU，逐帧核对 L1 与数量。

这是**依据公开规范实现的独立分析**，不宣称等同 Dolby 原厂专有算法、长时窗分析、人工调色或平台认证。空间降采样、色度插值与暗场夹限的具体选择见 [分析方法与开源声明](DOLBY_ANALYSIS_NOTICE.md)。Atmos 音频走独立制作与编码链，见下节。

每帧解码与分析需要额外 CPU 时间；像素按帧和小块处理，不把整片展开成 RGB 文件。dovi_tool 会载入完整元数据列表，其内存用量随片长增长，长片仍须留出足够内存。最终核验覆盖全部帧 L1、帧数及首帧 composer，报告分别注明范围。默认清理媒体中间件，但保留任务目录 `auto-dolby/` 中的逐帧统计、RPU 和方法报告，便于复核。缓存绑定基础层与 RPU 哈希；损坏或改变时拒绝沿用。

x265 默认 CRF 为 18，数值更低通常产生更大文件。较慢预设可能以更多时间提高压缩效率。空间和耗时估算只作参考，不保证画质、精确文件大小或完成时间。

### 自动 Atmos 制作

普通音轨先生成 48kHz / 24-bit PCM：本地 DEE 为 5.1.4，AWS 为固定顺序的 9.1.6。立体声保留前方声像，以较轻的差分环境声补充空间；标准 5.1 / 7.1 保留主要声道关系，单声道保持中置，不凭空制造移动对象。此过程是**空间混音创作**，不会恢复原素材不存在的声音对象或真实高度信息。未知多声道顺序会被拒绝，避免错置声道。

随后由已配置的真实后端编码，工作站检查 JOC 证据、5.1 / 7.1 交付声道、48kHz、码率、时长及完整解码，再与画面无损封装。最终音频负载 SHA256 必须与验证后的音轨一致。任务缓存绑定源音频内容、混音、编码器及配置哈希；损坏或改变时拒绝沿用。后端退出成功、扩展名正确或“Atmos”标题均不足以通过。

时间对齐根据素材内音视频起点处理；外部替换音频按与视频零点配对。原片带有复杂剪辑列表、变速或人工偏移的素材，仍需用短片检查口型和声画同步。详见 [Atmos 制作范围与验收](ATMOS_SETUP.md)。

## 命令行

命令行不启动 GUI，与桌面共用核心。默认保留原视频与音轨，沿用源尺寸、帧率和色彩，AI / 插帧默认关闭。手机旋转素材在原生转码时按显示方向确定默认宽高，原片保留则保留编码尺寸与旋转信息：

```powershell
# 免费本地：使用视频自带音轨；有独立母带可追加 --audio "master.wav"
.\.venv\Scripts\python.exe cli.py -i "source.mp4" -o "free.mp4" --auto-free

# 双杜比：使用本机已授权 DEE 和匹配版本的命令配置
.\.venv\Scripts\python.exe cli.py -i "source.mp4" -o "dual.mp4" --auto-double-dolby --dee-path "C:\Dolby\dee_ddpjoc_encoder.exe" --dee-profile "C:\Dolby\workstation.dee-profile.json"

# 双杜比：已有真实 Atmos 音轨时直接保留，无需配置新编码器
.\.venv\Scripts\python.exe cli.py -i "source.mp4" -o "dual_from_existing.mp4" --auto-double-dolby --audio "matched_atmos.eac3"

# 仅杜比视界自动制作；不要求 Atmos
.\.venv\Scripts\python.exe cli.py -i "source.mp4" -o "automatic_dv84.mp4" --auto-dolby

# 同时配入已有真实Atmos音轨，并要求最终保留
.\.venv\Scripts\python.exe cli.py -i "source.mp4" -o "automatic_dual.mp4" --auto-dolby --audio "matched_atmos.eac3" --require-atmos

# 已有 B站 8.4 素材：原码流交付与本地检查
.\.venv\Scripts\python.exe cli.py -i "source_dv84.mp4" -o "delivery.mp4" --route preserve --delivery bilibili

# 要求明确存在且保留 Atmos，证据不足时拒绝继续
.\.venv\Scripts\python.exe cli.py -i "source_dv84_atmos.mp4" -o "delivery_dual.mp4" --route preserve --delivery bilibili --require-atmos

# 原生高精度转码，沿用源尺寸 / 帧率 / 色彩
.\.venv\Scripts\python.exe cli.py -i "master.mov" -o "high_quality.mp4" --route transcode --color source --preset slow --crf 18

# B站 8.4 制作：RPU 与最终 4K / 60fps HLG 画面配套
.\.venv\Scripts\python.exe cli.py -i "master.mov" -o "bili_dv84.mp4" --route transcode --delivery bilibili --color dv84 --size 3840x2160 --fps 60 --rpu "matched_P84_RPU.bin" --audio-mode copy

# 外部原始 E-AC-3 JOC 音轨，原码流复制并要求 Atmos 证据
.\.venv\Scripts\python.exe cli.py -i "source_dv84.mp4" -o "dual.mp4" --route preserve --delivery bilibili --audio "matched_atmos.eac3" --audio-mode copy --require-atmos

# SDR AI 增强，主动启用插帧与超分
.\.venv\Scripts\python.exe cli.py -i "sdr.mp4" -o "enhanced.mp4" --route enhance --ai --interp --work-size 1920x1080 --size 3840x2160 --fps 60 --color sdr

# 使用原任务完整参数恢复
.\.venv\Scripts\python.exe cli.py --resume --workspace "workspace"
.\.venv\Scripts\python.exe cli.py --help
```

| 参数 | 作用 |
| --- | --- |
| `-i, --input` / `-o, --output` | 输入 / 新的 MP4 输出路径 |
| `--route preserve\|transcode\|enhance` | 保留原片 / 原生转码 / AI 增强 |
| `--delivery general\|bilibili` | 常规交付 / 严格 B站杜比格式检查 |
| `--color source\|sdr\|hdr10\|hlg\|dv81\|dv84` | 沿用源色彩或明确输出类型 |
| `--size WIDTHxHEIGHT` / `--fps` | 可选尺寸 / 帧率，支持分数；原片保留沿用源值 |
| `--ai` / `--interp` | 在增强路线中启用超分 / 插帧 |
| `--no-ai` / `--no-interp` | 兼容旧命令的关闭选项 |
| `--work-size WIDTHxHEIGHT` / `--model` | AI 工作尺寸 / 模型 |
| `--rpu` | 与最终画面及时序匹配的 RPU |
| `--auto-dolby` | 自动选择合规 8.4 原片保留或 4K60 范围内的 8.4 制作 |
| `--auto-free` | 同样的画面目标，音频在本地优先保留已有 JOC、无损母版或普通原音 |
| `--auto-double-dolby` | 自动 8.4 画面 + `atmos_auto` 音频，并强制要求最终真正 Atmos；不能与 `--auto-dolby` 同用 |
| `--rpu-mode auto\|external` | 8.4 自动逐帧分析 / 手动配套 RPU；指定 `--rpu` 默认使用外部模式 |
| `--hdr-remaster auto\|off` / `--hdr-peak-nits` | SDR 高光扩展开关与 100–1000nits 峰值目标，HDR 源不重复扩展 |
| `--source-transfer auto\|bt709\|arib-std-b67\|smpte2084` | 自动识别或明确源素材的 SDR / HLG / PQ 解释 |
| `--audio` / `--audio-mode hires\|atmos_auto\|copy\|aac\|eac3\|none` | 外部音频 / 音轨方式；`hires` 选择免费本地音频路线，`atmos_auto` 保留已有 JOC 或调用真实后端生成 |
| `--require-atmos` | 要求最终存在真正 Atmos；单独使用不会自动选择编码后端 |
| `--atmos-backend dee\|aws` / `--dee-path` / `--dee-profile` | 选择音频后端 / 本地已授权编码程序 / 匹配安装版本的命令配置 |
| `--aws-region` / `--aws-bucket` / `--aws-role-arn` / `--aws-profile` / `--aws-prefix` | 云端区域、私有存储桶、服务角色、本机凭证配置名与临时目录；[详细设置](ATMOS_SETUP.md) |
| `--allow-cloud-upload` | 本次允许上传 PCM 母版并产生 AWS 费用；恢复云端任务也需要明确传入 |
| `--preset` / `--crf` | x265 速度与质量 |
| `--batch-size` | 增强路线批次帧数，范围 1–256 |
| `--keep-temp` | 保留中间文件 |
| `--workspace` / `--resume` | 工作目录 / 恢复原任务 |

原生转码改变帧率时执行恒定帧率重采样，不自动生成 AI 运动帧；RIFE 插帧需要增强路线。重新编码的输出宽高须为偶数，宽至少 64、高至少 48，均不超过 8192；缩放保持比例并按需补边。更小画面可原码流保留，避免部分 x265 版本的极小尺寸崩溃。所有路线都拒绝覆盖现有输出或源文件；原片保留不使用 AI、插帧或色彩重编码设置。

## 音轨、元数据与隐私

外部音频优先于内嵌音轨。免费模式在选定文件内按音质选择一条音轨；其他模式使用第一条音轨。纯静音视频可选“仅杜比视界”。直接复制的短音轨按原长保留，不截短视频。无损重编码、自动 Atmos 母版及普通 AAC / E-AC-3 重编码会补齐短音轨并按视频时长截取；普通 E-AC-3 最多保留 5.1 声道，更多声道会下混。

B站交付封装时移除容器附加元数据和章节。本地报告可能含文件名、路径和编码信息，应作为本地工作文件管理。字幕、附件、章节和额外音轨不在当前输出范围内。

仓库与源码包只应包含代码、测试、文档和必要配置。工具 / 模型、商业许可证、媒体、截图、断点、临时帧、虚拟环境、日志、Cookie、AWS 配置和密钥不应提交。默认本地处理；**只有明确启用 AWS 后才上传 PCM 音频母版**，画面仍在本地制作。云端流程使用指定私有 S3 临时目录并尝试清理本任务对象，失败会报告。AWS 上传与计费同意不保存在界面偏好中，凭证由系统 SDK 凭证链提供。

## 成片质检与平台验收

每次成功输出可生成同目录的 `成片.mp4.quality.json`，记录媒体参数、检测工具、目标路线、失败 / 提示项目及依据。`platform_verified` 始终为 `false`，平台实测证据应单独保存。

本地检查包含：

- 编码、尺寸、帧率、帧数、时长、精度和色彩信号。
- 完整视频和音频解码，避免只凭“封装成功”判断成片有效。整片计帧不使用短时元数据检测超时，仍可随时停止。
- 保留原片的视频负载 SHA256、杜比配置与色彩一致性。
- B站路线的 HLG / Profile 8.4、基础层 / RPU / 单层声明和 4:2:0 10-bit。
- Atmos 编码证据、声道、采样率、码率及生成音轨时长；可选 MediaInfo 补充 JOC 检测，未安装不会自动下载。
- Atmos 生成母版与编码缓存哈希、完整解码、最终封装音频负载的一致性。云端下载成功只证明传输完成，仍须通过这些本地音频检查。
- 自动制作的基础层哈希、实际测量/实写 L1、RPU 哈希、封装后的逐帧元数据一致性，以及实际执行的 HDR 重制方式。

技术检查不能自动评判所有 AI 伪影、镜头调色或 RPU 视觉匹配，也不替代真实播放器与平台转码。先用短片检查暗部、高光、色阶、运动边缘、音画同步及支持设备上的 HDR / Atmos 回放，再处理完整作品。

平台验收由用户自行进行：在 **WEB 创作中心**上传符合条件的短测试片，在 **高级设置 → 杜比音效**勾选音效选项。官方帮助说明全景声在稿件**开放浏览后**出现，因此仅草稿未出现标识不能判定失败。等待目标清晰度和音频转码完成，再在支持设备与对应账号回放权限下核对两个选项和实际效果；不要用未经确认可公开使用的第三方测试音轨发布。[B站官方上传说明](https://www.bilibili.com/blackboard/help.html#/?qid=300&pid=297)

## 暂停、停止与恢复

暂停在当前外部命令完成后的安全边界生效，当前编码 / 推理可能仍需一段时间。停止会终止正在执行的处理 / 质检子进程，保留已验证完成的阶段和分片。

任务有独立目录和原子清单，同一工作目录只允许一个写入者。恢复使用原参数与源文件指纹；输入或参数改变时需要新任务。未完成阶段 / 批次会重做，已验证分片继续复用。

云端任务另有本地 `downloaded.mp4.cloud-job.json` 记录。任务状态不确定、记录损坏或已下载结果不一致时，程序禁止自动再提交收费任务，须先去 AWS 确认原任务。完整、匹配哈希的本地下载可复用。恢复云任务需本次启用云上传与计费，CLI 使用 `--resume --workspace "workspace" --allow-cloud-upload`；不要删除记录来绕过重复计费保护。

```text
workspace/
├── checkpoint.json          # 最近未完成任务入口
├── .lock                    # 工作目录写入锁
└── jobs/<job_id>/
    ├── manifest.json        # 参数、源指纹、阶段与分片
    ├── native.mp4           # 原生转码中间结果
    ├── source/              # 增强路线工作帧
    ├── interpolated/        # 可选 RIFE 结果
    ├── chunks/              # 已验证的编码分片
    └── batch_*/             # 当前增强批次
```

清理只处理当前任务拥有的中间文件。增强路线仍可能保存完整帧序列，长片要预留大量空间；保留原片和原生转码不先展开整片 PNG。工作盘、输出盘都要保留空间，保守估算不是最终压缩文件大小。

## 手动安装与跨平台

程序优先查找 `tools/`，随后查找 `PATH`，AI 模型仍需放在项目目录。自动安装器仅支持 Windows；Linux / macOS 可手动安装相应平台程序与 Python 依赖，使用 CLI。跨平台测试不代表所有桌面环境或驱动都已验收。

- [FFmpeg](https://ffmpeg.org/download.html) / [Gyan Windows builds](https://github.com/GyanD/codexffmpeg/releases)：使用完整新版，需 ffmpeg / ffprobe、libx265、AAC、E-AC-3、`zscale` 和 `lut3d`。重新注入 DV 还需支持 `compression=0` 的 `dovi_rpu` 与 `setts`。
- [Real-ESRGAN Windows v0.2.5.0](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0)：程序与 `models/`。
- [RIFE ncnn Vulkan 20221029](https://github.com/nihui/rife-ncnn-vulkan/releases/tag/20221029)：程序与 `rife-v4.6/`。
- [dovi_tool 2.3.4](https://github.com/quietvoid/dovi_tool/releases/tag/2.3.4)：基础安装包含，自动生成/注入 RPU 时需要，保留原片不必重生成 RPU。
- [MediaInfo](https://mediaarea.net/en/MediaInfo)：可选命令行工具，补充 JOC / Atmos 证据。

```text
tools/
├── ffmpeg.exe / ffprobe.exe
├── realesrgan-ncnn-vulkan.exe
├── models/
│   ├── realesrgan-x4plus.bin / .param
│   ├── realesrgan-x4plus-anime.bin / .param
│   └── realesr-animevideov3-x4.bin / .param
├── rife-ncnn-vulkan.exe
├── rife-v4.6/flownet.bin / flownet.param
├── dovi_tool.exe             # 自动杜比制作必需
└── mediainfo.exe             # 可选
```

## 开发与验证

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

# 可选：真实 8K / 120fps HDR10 单帧编码，需额外内存
$env:DOLBY_RUN_8K_SMOKE = '1'
# 完整回归使用带画面的 MP4，时长至少 3 秒，首条音轨为 JOC
$env:DOLBY_ATMOS_FIXTURE = 'D:\Media\clip-with-atmos.mp4'
python -m unittest discover -s tests -p test_8k.py -v
```

测试覆盖真实 FFmpeg 文件、分数帧率、HDR / DV 元数据与帧数、音轨负载复制、原生精度、恢复 / 取消、原子输出、B站质检、Atmos 证据和 GUI 启动。2.4 新增真实 PCM 母版检查、普通 E-AC-3 拒绝、缓存篡改、最终音频被替换的负例，以及 AWS 请求模型、取消、清理和异常恢复的离线测试。原生 DV 测试需要本机 dovi_tool 及相应 FFmpeg 功能，工具缺失会明确跳过；预制 JOC 测试通过 `DOLBY_ATMOS_FIXTURE` 指定本地夹具。

**测试范围不包含本轮真实 DEE / AWS 新 JOC 编码或 B站识别。**预制 JOC 适配测试不会证明普通音轨已被编码成 Atmos，模拟 AWS 测试也不会证明服务端已接受请求。AI 替代推理测试不代替真实 GPU 与长片画质验收。部署者须完成 [真实编码及平台验收](ATMOS_SETUP.md) 后再据实声明支持情况。

GitHub Actions 在 Windows / Ubuntu、Python 3.10 / 3.12 上运行回归。入口是 `consumer_app.py`（单页导出）、`main.py`（高级工作站）、`cli.py`（命令行），核心是 `pipeline.py`（处理）、`quality.py`（交付检查）、`atmos_encoding.py`（PCM / DEE）与 `atmos_cloud.py`（云编码），安装逻辑在 `setup.ps1`。

## 许可证

项目代码采用 [MIT License](LICENSE)。FFmpeg、RIFE、Real-ESRGAN、dovi_tool、MediaInfo、boto3 和模型遵循各自许可证。DEE 由用户按 Dolby 授权条件取得，AWS 由用户按服务条款使用与付费；项目开源许可不授予第三方商业软件许可。第三方代码和模型的来源及许可见 [third_party](third_party/) 和便携版中的 `licenses` 目录。
