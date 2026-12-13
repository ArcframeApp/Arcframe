# 8K Dolby Workstation

Upscale video, interpolate motion and deliver an 8K MP4 with a report of the decoded frame rate, Dolby Vision metadata and audio tracks.

**[Download for Windows x64](https://github.com/a13718434469/8K-Dolby-Workstation/releases/latest/download/8K-Dolby-Workstation-Windows-x64.zip)** · [SHA-256](https://github.com/a13718434469/8K-Dolby-Workstation/releases/latest/download/8K-Dolby-Workstation-Windows-x64.zip.sha256) · [Release v3.3.0](https://github.com/a13718434469/8K-Dolby-Workstation/releases/tag/v3.3.0) · [中文](README.md)

Extract the ZIP and launch **B站投稿助手.exe**. The capture below shows the current source build. The [v3.3.0 desktop recording](https://github.com/a13718434469/8K-Dolby-Workstation/releases/download/v3.3.0/workstation-ui.mp4) shows the earlier two-tab layout.

**Drop a video, review settings, then click 开始导出 (Start export).** Importing a file loads a preview. The default local export targets 8K at 120 fps with Dolby Vision 8.4 and Dolby Atmos. Atmos requires a verified E-AC-3 JOC track or a configured licensed encoder. Choose 复制原音轨 to retain ordinary source audio.

Use Ctrl+O to import a file. Select a shot or drag the timeline to seek through the source. Clips over three minutes switch to evenly spaced samples. If no cuts are detected, use the button beside 镜头 to switch to samples. Use the floating controls to play, pause and step through frames. Click the speaker to adjust preview volume. Press Esc to leave the expanded viewer. Seeking, zoom and preview volume leave the export unchanged.

The desktop app saves to `B站投稿` under the system Videos folder by default. Use 保存到 in the footer to remember another folder. An unavailable folder falls back to the default on launch. The `--output-dir` option only applies to the current session. The Bilibili preset produces a local file for manual submission.

![Browsing shots, expanding the volume control and adjusting output settings](docs/desktop/workstation.gif)

The desktop recording uses generated storyboard frames for a fictional film, 逆风, and a synthetic test track. The demo keeps the original audio.

- Choose a standard size, follow the source or enter even dimensions. Pick a frame rate or enter a custom value up to 240 fps within the pixel-rate limit (120 fps at 8K).
- Choose interpolation and super-resolution independently. The full model build classifies up to five samples locally. Automatic selection favors [RIFE 4.25](third_party/rife425/README.md) and [AnimeSR v2](third_party/animesr/README.md) for 2D animation, RIFE and Real-ESRGAN for 3D renders, and FFmpeg MCI and Real-ESRGAN for live action or uncertain footage.
- The [classifier](third_party/style/NOTICE.md) estimates one style for the clip. Hover over the plan for the sample count. Manual choices override that estimate. An unavailable manual selection blocks export. See [Windows packaging](packaging/BUILD.md) for the optional weights.
- Interpolation runs when increasing the frame rate of eligible SDR video. Neural upscaling accepts suitable 8-bit SDR sources up to 1080p. Both upscalers infer at 4× before adapting to the final canvas. The final report records the selected plan and actual models.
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

Run `.\\run.bat` to open the desktop app. The **B站投稿** preset uses automatic delivery rates and audio selection. Only this preset submits to a paired worker after you click Start export. Custom settings run locally. Once Bilibili finishes transcoding, inspect the actual playback stream to verify platform delivery.

## Development

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The application code is distributed under the [MIT license](LICENSE). External tools, models and encoders have their own licenses. [Processing methods](DOLBY_ANALYSIS_NOTICE.md) · [Windows packaging](packaging/BUILD.md)
