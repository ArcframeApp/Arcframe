# ONNX model schema

Arcframe uses the generated Python definitions of the [ONNX 1.16.0 model format](https://github.com/onnx/onnx/blob/v1.16.0/onnx/onnx-ml.proto) to read and edit AnimeSR graphs with the existing `google.protobuf` runtime. Inference continues to use ONNX Runtime.

The ONNX Contributors publish this schema under the [Apache License 2.0](LICENSE). The wheel metadata lists `LICENSE` as the license file. Neither the wheel nor the upstream [v1.16.0 tree](https://github.com/onnx/onnx/tree/v1.16.0) ships a separate NOTICE file.

Both files were copied byte for byte, without edits or line-ending changes, from the [official Python 3.12 Windows x64 wheel](https://files.pythonhosted.org/packages/e9/a1/8aecec497010ad34e7656408df1868d94483c5c56bc991f4088c06150896/onnx-1.16.0-cp312-cp312-win_amd64.whl) listed on [PyPI](https://pypi.org/project/onnx/1.16.0/#files). The wheel's SHA-256 is `3e0860fea94efde777e81a6f68f65761ed5e5f3adea2e050d7fbe373a9ae05b3`.

| Wheel member | SHA-256 |
| --- | --- |
| `onnx/onnx_ml_pb2.py` | `eec80d60778be4d49524475b95fb05e5d1f917d67d815785a075dceeb29c1f53` |
| `onnx-1.16.0.dist-info/LICENSE` | `3ddf9be5c28fe27dad143a5dc76eea25222ad1dd68934a047064e56ed2fa40c5` |

For release checks, compare both hashes to the wheel's `onnx-1.16.0.dist-info/RECORD` and preserve the generated file and license exactly. No compiled ONNX wheel components are included.
