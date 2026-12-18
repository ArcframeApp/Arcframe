# AnimeSR v2

The desktop app runs TencentARC's recurrent 4× video model on decoded RGB frames. The model consumes three consecutive frames, the previous unquantized super-resolved frame and a 64-channel hidden state. The workstation resets both histories at supplied cut indices and clamps the lookahead to each shot. It pads to multiples of four, then removes the generated border. Large images use overlapping tiles with 32 source pixels of context on internal edges.

## DirectML inference

For at most four 320 × 512 input tiles (including overlap), the app can run the same tile operations together and keep the feedback and hidden state in GPU memory between frames. It sends only a separate rounded RGB output back to the encoder. The grid depends on the padded input dimensions, regardless of export resolution. A 960 × 402 source uses four tiles. A 1280 × 720 source uses nine and keeps the histories in system memory to limit peak GPU memory.

For larger grids DirectML runs one tile at a time, with one CPU worker stitching the completed tile and staging the next. This starts on the second frame and reuses two input buffers (at most 151.25 MiB in total). A failed buffer allocation keeps sequential copying. CPU and CUDA providers retain the original path.

The first frame also runs on the original path. Both floating-point arrays and the rounded pixels must match exactly before enabling device state. An incompatible driver, a missing [schema](../onnx/README.md) or a mismatch leaves the original path active. Cuts discard both histories. A device error after startup stops the render to avoid restarting partway through a shot with empty state.

Check `export.video_super_resolution.state_transport` in the quality report for `directml` or `host`. On the host path `tile_prefetch` indicates whether the worker ran. Set `DOLBY_ANIMESR_REFERENCE=1` before launching the app to force the original implementation for comparisons or troubleshooting. The model, full three-frame window, 32-pixel context and encoder settings stay the same.

## Install or rebuild

The portable app looks for `tools/models/AnimeSR_v2.onnx`. Set `DOLBY_ANIMESR_MODEL` to use a different location for this same verified graph. The runtime uses PyQt5 and ONNX Runtime. DirectML graph assembly also uses protobuf and the bundled ONNX schema. Only the conversion step requires PyTorch and the full ONNX package.

1. Download [AnimeSR_v2.pth](https://huggingface.co/kadirnar/AnimeSR_v2/blob/main/AnimeSR_v2.pth). This community mirror labels the checkpoint Apache-2.0. The upstream project links its [model folder](https://drive.google.com/drive/folders/1gwNTbKLUjt5FlgT6PQQnBz5wFzmNUX8g). The build used the mirror and checked the full hash against the published file metadata.
2. In a separate build environment, use CPython 3.12, PyTorch 2.13.0+cpu and ONNX 1.16.0. Run these commands from the repository root.

```powershell
python third_party/animesr/export_onnx.py AnimeSR_v2.pth tools/models/AnimeSR_v2.onnx
Get-FileHash tools/models/AnimeSR_v2.onnx -Algorithm SHA256
```

3. Confirm both SHA-256 digests before deploying. Exporter versions change graph serialization. The runtime accepts the exact verified graph only.

| File | SHA-256 |
| --- | --- |
| AnimeSR_v2.pth | `d0f29c8966b53718828bd424bbdc306e7ff0cbf6350beadaf8b5b2500b108548` |
| AnimeSR_v2.onnx | `0dc81b8f748838d6627fef0e89ea145d6ade398b3b624af4acdc39434b2181e5` |

The exporter uses the same 64 features, 5/3/2 residual blocks and 4× pixel shuffle as [upstream inference](https://github.com/TencentARC/AnimeSR/blob/80a24bf7a5270907c703158ff6affb3248bf0dc2/animesr/utils/inference_base.py). The local [architecture](vsr_arch.py) adapts [TencentARC/AnimeSR](https://github.com/TencentARC/AnimeSR/blob/80a24bf7a5270907c703158ff6affb3248bf0dc2/animesr/archs/vsr_arch.py) for a single exported recurrent step. It preserves the trained parameters, removes the training registry and sequence loop, and uses native PyTorch operators for pixel unshuffle and the two-convolution residual block. The application streams the sequence and handles shot boundaries outside the graph.

Copyright (C) 2022 THL A29 Limited, a Tencent company. See the upstream [license and third-party notices](LICENSE).
