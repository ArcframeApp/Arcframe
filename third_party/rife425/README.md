# RIFE 4.25 and 4.6 for Windows

This integration uses the standard [Practical-RIFE 4.25 model](https://github.com/hzwer/Practical-RIFE#trained-model) converted to NCNN by the [TNTwise fork](https://github.com/TNTwise/rife-ncnn-vulkan/tree/20250112/models/rife-v4.25).
Its version and model directory determine the input padding. Use this engine and these weights together. The older RIFE executable in the advanced workstation remains independent.

## Files

Create `tools/rife425` under the application directory or set `DOLBY_RIFE425_DIR` to a folder with this layout. The path must point to the directory containing the executable.

- Copy `rife-ncnn-vulkan.exe` and `vcomp140.dll` from the [20250112 Windows release](https://github.com/TNTwise/rife-ncnn-vulkan/releases/download/20250112/windows.zip).
- Copy [flownet.bin](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25/flownet.bin) and [flownet.param](https://raw.githubusercontent.com/TNTwise/rife-ncnn-vulkan/20250112/models/rife-v4.25/flownet.param) into the `rife-v4.25` subfolder. Keep the original LF line endings in the parameter file.
- For RIFE 4.6, copy `flownet.bin` and `flownet.param` from the `rife-v4.6` folder in the [20221029 Windows release](https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-windows.zip) into `tools/rife-v4.6`, alongside `tools/rife425`. Keep the Windows CRLF line endings for the 4.6 parameter file. Both desktop models use the same 20250112 executable and runtime.
- The app checks the SHA-256 hashes in `rife425_engine.RUNTIME` and `rife425_engine.WEIGHTS` at export. Model variants such as Heavy and Lite have different networks. The app never substitutes those weights.

## Timing

The engine expects progressive 8-bit SDR input at a stable frame rate. It preserves original samples, holds the last frame at the end of the timeline, and uses the workstation's detected cut positions to suppress cross-shot motion. It requires a working Vulkan driver. The default Windows runtime uses the first available Vulkan device.

The directory CLI samples at `input_count / output_count` intervals. The wrapper uses overlapping batches with a right anchor and aligns each batch to a whole number of cadence cycles. For long fractional cycles that do not fit the bounded working set, it uses the CLI's exact per-pair time-step mode. This path starts more processes and is slower.

## Notices

See [LICENSE.ncnn](LICENSE.ncnn) for the NCNN-Vulkan wrapper (MIT, nihui) and [LICENSE.rife](LICENSE.rife) for Practical-RIFE (MIT, hzwer). The [Windows package](https://github.com/TNTwise/rife-ncnn-vulkan/releases/tag/20250112) also uses Microsoft Visual C++ OpenMP runtime components, which retain their respective licenses.
