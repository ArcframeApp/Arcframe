# Arcframe 弧光

Arcframe is a Windows desktop app for video upscaling, motion interpolation and Dolby Vision export up to 8K at 120 fps. Each MP4 comes with a report covering decoded frame rate, cuts, Dolby Vision metadata and audio.

**[Download for Windows x64](https://github.com/a13718434469/8K-Dolby-Workstation/releases/latest/download/8K-Dolby-Workstation-Windows-x64.zip)** · [SHA-256](https://github.com/a13718434469/8K-Dolby-Workstation/releases/latest/download/8K-Dolby-Workstation-Windows-x64.zip.sha256) · [Release v3.3.0](https://github.com/a13718434469/8K-Dolby-Workstation/releases/tag/v3.3.0) · [中文](README.md)

The capture below shows the current Arcframe source build. Extract the entire Arcframe ZIP and launch **弧光.exe**. The download above points to the latest published release. [Version 3.3.0](https://github.com/a13718434469/8K-Dolby-Workstation/releases/download/v3.3.0/workstation-ui.mp4) uses the previous name and two-tab layout.

**Drop a video, review settings, then click 开始导出 (Start export).** Importing a file loads a preview. The default local export targets 8K at 120 fps with Dolby Vision 8.4 and Dolby Atmos. Atmos requires a verified E-AC-3 JOC track or a configured licensed encoder. Choose 复制原音轨 to retain ordinary source audio.

Use Ctrl+O to import a file. Select a shot or drag the timeline to seek through the source. Clips over three minutes switch to evenly spaced samples. If no cuts are detected, use the button beside 镜头 to switch to samples. Use the floating controls to play, pause and step through frames. Click the speaker to adjust preview volume. Press Esc to leave the expanded viewer. Seeking, zoom and preview volume leave the export unchanged.

The desktop app saves to `弧光` under the system Videos folder by default. Use 保存到 in the footer to remember another folder. An unavailable folder falls back to the default on launch. The `--output-dir` option only applies to the current session. Upgrades retain a previously selected folder.

![Reviewing the original and the exported clip together and separately in Arcframe](docs/desktop/workstation.gif)

The recording uses an excerpt of [Hero](https://studio.blender.org/projects/hero/), © 2018 Blender Foundation / Daniel Martínez Lara, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Adaptations include trimming, resizing, retiming, interpolation and preview tone mapping.

## Review an export

The viewer opens a synchronized comparison when export finishes. Switch between the original, side-by-side comparison and output with Alt+1, Alt+2 and Alt+3. Both panes share a playhead. Only output audio plays in comparison mode. For an earlier export, import the original and choose 对比… to load the matching result.

Heavy exports use a temporary local preview that is released on source change or close. Playback is limited to 60 fps with SDR tone mapping. Use the actual file and a capable player and display to evaluate native 120 fps and Dolby Vision.

Desktop presets fit the source aspect ratio inside the selected bounds. A 960 × 402 clip at 8K becomes 7680 × 3216. Select 固定画布 · 补边 to pad to 7680 × 4320. The RIFE path also checks for uneven motion in slow animation pans at 3× interpolation and above. Corrections target low-change areas in synthesized frames and leave original timestamps and cuts intact.

## Source recommendations

After import, review the suggested resolution, frame rate and reason. Click 应用 (Apply) to update just those two settings. This keeps model overrides, audio settings and the output folder. Review any remaining warnings before starting export.

Arcframe aims for roughly 2× per edge on eligible SDR material and preserves unusual aspect ratios. High bit depth, HDR and inputs above the neural upscaling range generally keep their original size. Eligible 23.976, 24, 25, 29.97 and 30 fps footage can use exact doubling. High frame rates and unstable timing favor the source rate. On builds with the style model, Arcframe compares adjacent frames in bursts of up to six images. With at least six valid pairs and at least half near-static, it favors the original cadence. These are heuristics. Sparse samples can miss motion elsewhere in a clip.

## Export presets

| Preset | Picture | Audio |
| --- | --- | --- |
| 8K120 dual Dolby (default) | Automatic | Dolby Atmos |
| 8K120 original audio | Automatic | Copy |
| 8K at source rate | Automatic upscaling | Copy |
| 4K120 original audio | Automatic | Copy |
| 4K60 dual Dolby | Automatic | Dolby Atmos |
| 4K60 original audio | Automatic | Copy |
| 4K at source rate | Automatic upscaling | Copy |
| 4K at source rate, lossless preferred | Automatic upscaling | Hi-Res preferred |
| 1440p60 | Automatic | Copy |
| 1080p60 | Automatic | AAC 192 kbps |
| 720p preview | Conventional scaling at source rate | AAC 128 kbps |
| 120 fps at source size | Automatic interpolation | Copy |
| Dolby Vision at source size and rate | Re-encode only when needed | Copy |

All presets target Dolby Vision 8.4. For audio that cannot be copied directly to MP4, choose 改用 AAC or select another encoder. Editing any parameter switches to 自定义 (Custom) while keeping the other settings. Reset returns to the default.

## Custom settings

- Choose a standard size, follow the source or enter even dimensions. Pick a frame rate or enter a custom value up to 240 fps within the pixel-rate limit (120 fps at 8K).
- Choose interpolation and super-resolution independently. Auto reuses the same local samples from up to five points. It compares adjacent frames within each burst, excluding flat frames and large jumps. With at least six valid pairs from two or more groups, it uses the share of near-still frames and the median pixel change as motion cues. A flash or edit can affect these cues.
- For 2D material with motion data, Balanced favors [Real-CUGAN conservative](third_party/realcugan/README.md) up to 2× active-picture enlargement, AnimeVideo v3 up to 3× and [AnimeSR v2](third_party/animesr/README.md) beyond that. For mostly held animation above 2×, it uses AnimeVideo v3, or ESRGAN Anime for confidently identified illustrations and comics. With insufficient motion data it retains AnimeSR v2.
- Balanced uses RIFE 4.6 for gentle or often-held animation and 3D footage, and [RIFE 4.25](third_party/rife425/README.md) otherwise. Live action and uncertain footage use FFmpeg MCI. A strong combined 2D/3D vote can still select RIFE without forcing animation restoration. 3D, live action and uncertain footage use Real-ESRGAN x4plus. One choice per stage covers the entire video. The inspector and the quality report show the rationale and any substitutions.
- The [MobileNetV3 classifier](third_party/style/NOTICE.md) runs locally with ONNX Runtime on the CPU. It estimates a single style from up to five RGB frames at 384 × 384. It groups animation, illustration and comics together. It needs at least three usable frames, a winning mean score of at least 72% and at least 75% of the votes. Low agreement triggers the fallback for mixed footage. Hover over the plan for the sample count. Manual choices override that estimate. An unavailable manual selection blocks export. See [Windows packaging](packaging/BUILD.md) for the optional weights.
- Interpolation runs when increasing the frame rate of eligible SDR video. Neural upscaling accepts suitable 8-bit SDR sources up to 1080p. For individual drawings, choose ESRGAN Anime (realesrgan-x4plus-anime). For quick animation previews, try AnimeVideo v3 (realesr-animevideov3). Real-CUGAN SE offers two 2× models for animation, one without denoising and one for conservative restoration. The remaining upscalers infer at 4× before resizing. You can also select RIFE 4.25 Lite or 4.26 manually. Compare them on occlusions and moving edges.
- Speed prefers RIFE 4.25 Lite for high changes or sustained motion at 3× the source frame rate and above, and RIFE 4.6 for other drawn footage. It favors AnimeVideo v3 above 2× for animation. Quality favors RIFE 4.25 for drawn footage and AnimeSR v2 for moving animation above 2×. Manual model selections, final dimensions and frame rate stay fixed. AnimeVideo v3 uses 2× on Speed, 2×–4× based on the active picture on Balanced and 4× on Quality. Re-encoding uses x265 veryfast/CRF 20, fast/CRF 18 and medium/CRF 16 respectively.
- Super-resolution strength mixes the enhanced frame with the same input frame resized smoothly. Use 0% to skip neural upscaling or 100% for full enhancement. A separate slow-pan adjustment is available for 2D animation with RIFE at ≥3× frame rate and up to 1920 × 1080 source pixels. It only adjusts eligible predictions. Double-click either slider to restore 100%. The quality report records the selected plan, actual models, encoding settings and elapsed time.
- The first export calibrates the estimate from processed frames and shows separate picture and metadata estimates. Later exports with matching settings show a total estimate before export and update the remaining time while running. Local history contains only configuration hashes and phase durations per frame, up to five measurements for each of 64 profiles. Startup costs, held frames and GPU load can affect accuracy.
- Full-strength AnimeSR v2 now pipes the same quantized pixels directly to FFmpeg as planar GBR. Partial-strength blends use packed RGB24 without another PNG compression round. Model precision, temporal state, cadence and encoder settings are unchanged.
- With up to four input tiles, DirectML can keep AnimeSR's floating-point feedback and hidden state on the GPU. The first frame must match the original path exactly. For larger grids the CPU prepares the next tile and stitches the last while the GPU processes the current tile. Eligibility depends on the source size and runtime, including for 8K exports. See [AnimeSR inference](third_party/animesr/README.md).
- Use an embedded or external soundtrack. Select Atmos, source copy, Hi-Res, AAC, E-AC-3 or silence. AAC and E-AC-3 support selectable bitrates.

## Original and 8K120 output

![Slow-motion comparison of the original Big Buck Bunny excerpt and the 8K120 output](docs/comparison/big-buck-bunny.gif)

The 2.5-second excerpt has 60 source frames and 300 output frames. The cut is at 1.000 seconds in both. The output contains Dolby Vision Profile 8.4 video and the original AAC soundtrack. The animated comparison displays the HLG base layer in SDR. Animation © 2008 Blender Foundation, CC BY 3.0. [Attribution](docs/comparison/NOTICE.md)

[Original clip](https://github.com/a13718434469/8K-Dolby-Workstation/releases/download/v3.3.0/big-buck-bunny-source.mp4) · [8K120 MP4](https://github.com/a13718434469/8K-Dolby-Workstation/releases/download/v3.3.0/big-buck-bunny-8k120.mp4) · [Frame verification](docs/comparison/README.md) · [Motion ground truth and hardware measurements](https://github.com/a13718434469/8K-Dolby-Workstation/blob/v3.3.0/docs/comparison-lab/README.md)

## Preview your first clip

If Python 3.10+ and FFmpeg's `ffprobe` are on your PATH, open a terminal in the source directory. The included one-second clip contains an FFmpeg test pattern and a sine tone. Preview mode uses the Python standard library and does not download any models.

```powershell
python cli.py --master-8k120 -i assets/preview-24fps.mp4 --plan
```

The preview prints JSON without starting an encode. For the included clip, look for `motion_interpolation`, an output rate of `120` and an audio action of `encode_atmos` for its AAC tone. Try your own clip next. A 24000/1001 fps source targets `120000/1001`, and an existing JOC track can yield `copy_joc`. Actual model use and bitstream checks appear in the final report. For frame-accurate editing, check the synthetic frames around hard cuts.

## Export a master

On Windows with 64-bit Python 3.10+, install the render dependencies. Use a video with an existing E-AC-3 JOC soundtrack, or pass a matching soundtrack separately. Producing a new Atmos stream from ordinary audio requires a configured encoder. The master preset requires a verified Atmos track. [Audio setup](ATMOS_SETUP.md)

```powershell
.\setup.bat -CoreOnly
.\.venv\Scripts\python.exe cli.py --master-8k120 -i "clip.mp4" --audio "soundtrack.eac3" -o "master.mp4"
```

For a picture comparison with the source soundtrack, explicitly add `--audio-mode copy`. This copies the first audio stream from the selected audio source. A source AAC soundtrack remains AAC. During motion interpolation the workstation holds the preceding shot until the first output tick at or after a detected hard cut. The report records the number of detected cuts and protected output frames under `export.cut_protection`.

Open `master.mp4.quality.json` to check the video dimensions, frame rate, Dolby Vision configuration, audio format and processing evidence. Use a compatible playback device to evaluate motion, grading and the spatial mix. A lower-rate HDR or high-bit-depth clip needs the native transcode workflow until high-precision motion interpolation is available.

Run `run.bat` to open Arcframe. All desktop presets and custom exports run locally. The [remote worker CLI](remote_worker/README.md) remains available for explicit remote jobs.

## Development

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The application code is distributed under the [MIT license](LICENSE). External tools, models and encoders have their own licenses. [Processing methods](DOLBY_ANALYSIS_NOTICE.md) · [Windows packaging](packaging/BUILD.md)
