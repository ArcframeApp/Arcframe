# Real-CUGAN SE on Windows

Arcframe uses two 2× networks from the [Real-CUGAN NCNN Vulkan 20220728 Windows release](https://github.com/nihui/realcugan-ncnn-vulkan/releases/download/20220728/realcugan-ncnn-vulkan-20220728-windows.zip). Extract these files unchanged into `tools/realcugan`, keeping the original filenames, directory layout and Windows CRLF line endings in both `.param` files.

- `realcugan-ncnn-vulkan.exe` and `vcomp140.dll`
- `models-se/up2x-no-denoise.bin` and `models-se/up2x-no-denoise.param`
- `models-se/up2x-conservative.bin` and `models-se/up2x-conservative.param`

With `-m models-se -s 2`, the [pinned CLI implementation](https://github.com/nihui/realcugan-ncnn-vulkan/blob/20220728/src/main.cpp) maps `-n 0` to the no-denoise network and `-n -1` to the conservative network. The two networks have different binary weights. The Microsoft OpenMP DLL stays next to this executable to avoid collisions with other NCNN tools.

The [upstream Real-CUGAN project](https://github.com/bilibili/ailab/tree/main/Real-CUGAN) is distributed under the [MIT license from bilibili](LICENSE.realcugan). The [NCNN Vulkan implementation](https://github.com/nihui/realcugan-ncnn-vulkan/tree/20220728) is distributed under the [MIT license from nihui](LICENSE.ncnn). Microsoft runtime components remain subject to their own licensing terms.
