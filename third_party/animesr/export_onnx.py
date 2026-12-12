"""Build the AnimeSR v2 sliding window from the upstream PyTorch checkpoint."""
import argparse
import hashlib
from pathlib import Path

import onnx
import torch
from vsr_arch import MSRSWVSR


CHECKPOINT_SHA256 = "d0f29c8966b53718828bd424bbdc306e7ff0cbf6350beadaf8b5b2500b108548"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.checkpoint.read_bytes()).hexdigest() != CHECKPOINT_SHA256:
        parser.error("Expected AnimeSR_v2.pth. See README.md for the source and checksum.")
    model = MSRSWVSR().eval()
    model.load_state_dict(torch.load(args.checkpoint, map_location="cpu", weights_only=True), strict=True)
    sample = (torch.zeros(1, 9, 32, 48), torch.zeros(1, 3, 128, 192), torch.zeros(1, 64, 32, 48))
    lr, hr = {2: "h", 3: "w"}, {2: "h4", 3: "w4"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    with torch.inference_mode():
        torch.onnx.export(model, sample, str(args.output), export_params=True,
                          input_names=["frames", "feedback", "state"], output_names=["sr", "hidden"],
                          dynamic_axes={"frames": lr, "feedback": hr, "state": lr, "sr": hr, "hidden": lr},
                          opset_version=17, dynamo=False)
    onnx.checker.check_model(str(args.output))
    print(hashlib.sha256(args.output.read_bytes()).hexdigest(), args.output)


if __name__ == "__main__":
    main()
