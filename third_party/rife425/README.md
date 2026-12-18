# RIFE v4 for Windows

The desktop uses the [TNTwise 20250112 NCNN runner](https://github.com/TNTwise/rife-ncnn-vulkan/tree/20250112) for all four models. The older RIFE executable in the advanced workstation remains independent.

- **4.25** is the general-purpose default. **4.25 Lite** targets a lower compute budget. **4.26** is another option for comparing motion detail. **4.6** provides an older baseline.
- [Practical-RIFE lists its trained models under MIT](https://github.com/hzwer/Practical-RIFE#trained-model). Test a representative shot before a long export. [Users have reported artifacts](https://github.com/hzwer/Practical-RIFE/issues/112) on some clips with Lite and 4.26.

## Files

Create `tools/rife425` under the application directory or set `DOLBY_RIFE425_DIR` to a folder with this layout. The path must point to the directory containing the executable.

- Copy `rife-ncnn-vulkan.exe` and `vcomp140.dll` from the [20250112 Windows release](https://github.com/TNTwise/rife-ncnn-vulkan/releases/download/20250112/windows.zip).
- Copy [flownet.bin](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25/flownet.bin) and [flownet.param](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25/flownet.param) into the `rife-v4.25` subfolder. Keep the original LF line endings for all TNTwise parameter files.
- For 4.25 Lite, copy [flownet.bin](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25-lite/flownet.bin) and [flownet.param](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25-lite/flownet.param) into the sibling folder `rife-v4.25-lite`.
- For 4.26, copy [flownet.bin](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.26/flownet.bin) and [flownet.param](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.26/flownet.param) into the sibling folder `rife-v4.26`.
- For RIFE 4.6, copy `flownet.bin` and `flownet.param` from the `rife-v4.6` folder in the [20221029 Windows release](https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-windows.zip) into `tools/rife-v4.6`, alongside `tools/rife425`. Keep the Windows CRLF line endings for the 4.6 parameter file.
- The app checks the SHA-256 hashes in `rife425_engine.RUNTIME` and `rife425_engine.WEIGHTS` at export. 4.25 and 4.26 have equal-size weight files with different hashes. Keep the exact folder names because the [runner selects input padding from the path](https://github.com/TNTwise/rife-ncnn-vulkan/blob/20250112/src/main.cpp#L656-L692).

## Timing

The engine expects progressive 8-bit SDR input at a stable frame rate. It preserves original samples, holds the last frame at the end of the timeline, and uses the workstation's detected cut positions to suppress cross-shot motion. It requires a working Vulkan driver. The default Windows runtime uses the first available Vulkan device.

The directory CLI samples at `input_count / output_count` intervals. The wrapper uses overlapping batches with a right anchor and aligns each batch to a whole number of cadence cycles. For long fractional cycles that do not fit the bounded working set, it uses the CLI's exact per-pair time-step mode. This path starts more processes and is slower.

## Notices

See [LICENSE.ncnn](LICENSE.ncnn) for the NCNN-Vulkan wrapper (MIT, nihui) and [LICENSE.rife](LICENSE.rife) for Practical-RIFE (MIT, hzwer). The [Windows package](https://github.com/TNTwise/rife-ncnn-vulkan/releases/tag/20250112) also uses Microsoft Visual C++ OpenMP runtime components, which retain their respective licenses.
