"""Keep AnimeSR's recurrent outputs on the DirectML device across video frames."""
from __future__ import annotations

import numpy as np


def build_graph(path, height, width, tile, tiles):
    """Inline unchanged 4× tiles, then join only the same cores used by _step.

    The graph has one copy of the weights. All intermediate state remains
    float32. Only the separate presentation output is rounded to uint8.
    """
    from third_party.onnx import onnx_ml_pb2 as pb

    model = pb.ModelProto.FromString(path.read_bytes())
    graph = model.graph
    nodes = list(graph.node)
    weights = {item.name for item in graph.initializer}
    del graph.node[:]
    del graph.value_info[:]
    for value in (*graph.input, *graph.output):
        scale = 4 if value.name in ("sr", "feedback") else 1
        dims = value.type.tensor_type.shape.dim
        dims[2].dim_value = scale * height
        dims[3].dim_value = scale * width

    def constant(name, values, kind=pb.TensorProto.INT64):
        item = graph.initializer.add(name=name, data_type=kind)
        if kind == pb.TensorProto.FLOAT:
            item.float_data.append(values)
        else:
            item.dims.append(len(values))
            item.int64_data.extend(values)
        return name

    def op(kind, inputs, output, **attributes):
        node = graph.node.add(op_type=kind, name=output, input=inputs, output=[output])
        for key, value in attributes.items():
            node.attribute.add(name=key, type=pb.AttributeProto.INT, i=value)
        return output

    axes = constant("spatial", [2, 3])

    def crop(source, name, y, x, h, w, scale):
        lo = constant(name + "_lo", [scale * y, scale * x])
        hi = constant(name + "_hi", [scale * (y + h), scale * (x + w)])
        return op("Slice", [source, lo, hi, axes], name)

    th, tw = tile
    rows = {"sr": [], "hidden": []}
    for iy, (oy, sy, ey) in enumerate(tiles(height, th)):
        pieces = {name: [] for name in rows}
        for ix, (ox, sx, ex) in enumerate(tiles(width, tw)):
            prefix = f"t{iy}_{ix}/"
            for name in ("frames", "feedback", "state"):
                crop(name, prefix + name, oy, ox, th, tw, 4 if name == "feedback" else 1)
            for original in nodes:
                node = graph.node.add()
                node.CopyFrom(original)
                node.name = prefix + node.name
                for i, name in enumerate(node.input):
                    if name and name not in weights:
                        node.input[i] = prefix + name
                for i, name in enumerate(node.output):
                    if name:
                        node.output[i] = prefix + name
            for name, columns in pieces.items():
                core = crop(prefix + name, prefix + name + "_core", sy - oy, sx - ox,
                            ey - sy, ex - sx, 4 if name == "sr" else 1)
                columns.append(core)
        for name, columns in pieces.items():
            rows[name].append(op("Concat", columns, f"{name}_row{iy}", axis=3))
    for name, parts in rows.items():
        op("Concat", parts, name, axis=2)

    low = constant("low", 0., pb.TensorProto.FLOAT)
    high = constant("high", 1., pb.TensorProto.FLOAT)
    maximum = constant("mx", 255., pb.TensorProto.FLOAT)
    op("Clip", ["sr", low, high], "clipped")
    op("Mul", ["clipped", maximum], "scaled")
    op("Round", ["scaled"], "rounded")
    op("Cast", ["rounded"], "rgb", to=pb.TensorProto.UINT8)
    output = graph.output.add()
    output.CopyFrom(graph.output[0])
    output.name = "rgb"
    output.type.tensor_type.elem_type = pb.TensorProto.UINT8
    return model.SerializeToString()


class ResidentStep:
    """One synchronous Run per frame. OrtValues are owned by this session only."""

    def __init__(self, ort, path, height, width, tile, tiles):
        options = ort.SessionOptions()
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            build_graph(path, height, width, tile, tiles), sess_options=options,
            providers=["DmlExecutionProvider", "CPUExecutionProvider"])
        if self.session.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("DirectML session unavailable")
        self.history = None
        self.shape = height, width

    def run(self, window, *, reset=False, reference=None):
        h, w = self.shape
        if reset:
            self.history = None
        binding = self.session.io_binding()
        binding.bind_cpu_input("frames", np.concatenate(window, axis=1))
        if self.history is None:
            binding.bind_cpu_input("feedback", np.zeros((1, 3, 4*h, 4*w), np.float32))
            binding.bind_cpu_input("state", np.zeros((1, 64, h, w), np.float32))
        else:
            binding.bind_ortvalue_input("feedback", self.history[0])
            binding.bind_ortvalue_input("state", self.history[1])
        binding.bind_output("sr", "dml")
        binding.bind_output("hidden", "dml")
        binding.bind_output("rgb", "cpu")
        self.session.run_with_iobinding(binding)
        binding.clear_binding_inputs()
        sr, hidden, rgb = binding.get_outputs()
        self.history = sr, hidden
        pixels = rgb.numpy()[0]
        if reference is not None:
            self._check(binding, reference, pixels)
        return pixels

    @staticmethod
    def _check(binding, reference, pixels):
        """Read back the actual device-bound history once, before accepting it."""
        sr, hidden, rgb = binding.copy_outputs_to_cpu()
        if not (np.array_equal(sr, reference[0]) and np.array_equal(hidden, reference[1])):
            raise ArithmeticError("recurrent output mismatch")
        if not np.array_equal(rgb[0], pixels):
            raise ArithmeticError("bound output mismatch")
        # Compare conversion one band at a time to bound temporary memory.
        for y in range(0, sr.shape[2], 64):
            part = np.clip(sr[0, :, y:y+64], 0, 1)
            if not np.array_equal(np.rint(part * 255), pixels[:, y:y+64]):
                raise ArithmeticError("output quantization mismatch")
