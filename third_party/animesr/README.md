# AnimeSR v2

The desktop app runs TencentARC's recurrent 4× video model on decoded RGB frames. The model consumes three consecutive frames, the previous unquantized super-resolved frame and a 64-channel hidden state. The workstation resets both histories at supplied cut indices and clamps the lookahead to each shot. It pads to multiples of four, then removes the generated border. Large images use overlapping tiles with 32 source pixels of context on internal edges.

## Install or rebuild

The portable app looks for `tools/models/AnimeSR_v2.onnx`. Set `DOLBY_ANIMESR_MODEL` to use a different location for this same verified graph. The runtime uses PyQt5 and ONNX Runtime. Only the conversion step uses PyTorch and ONNX.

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
