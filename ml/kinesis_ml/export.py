"""Builds the files the Counter Scanner loads in the browser.

Writes to <out> (default ../public/counter-scanner):
  model.onnx        the image model; photo in, unit-length vector out
  references.bin    one float32 vector per reference photo (rows x dim)
  references.json   which product each row belongs to, plus the model settings
                    the page must follow (size, padding colour, normalisation)

Reference vectors are produced by the exported ONNX model itself, with the same
steps the browser applies, so the browser compares like with like.

Run from ml/:
    .venv/bin/python -m kinesis_ml.export --data data/pilot
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
import timm
import torch
from PIL import Image

from .dataset import ML_ROOT, load_image, scan_dataset

BACKBONE = "vit_small_patch14_dinov2.lvd142m"
SIZE = 336
PAD_COLOUR = (124, 116, 104)
MEAN = [0.485, 0.456, 0.406]
STD = [0.229, 0.224, 0.225]


class _Embedder(torch.nn.Module):
    def __init__(self, backbone: torch.nn.Module):
        super().__init__()
        self.backbone = backbone

    def forward(self, pixels: torch.Tensor) -> torch.Tensor:
        return torch.nn.functional.normalize(self.backbone(pixels), dim=1)


def load_backbone_weights(backbone: torch.nn.Module, weights: Path | None) -> torch.nn.Module:
    """Optionally load fine-tuned weights (a state dict of only the tuned layers, see finetune.py)."""
    if weights is not None:
        state = torch.load(weights, map_location="cpu")
        result = backbone.load_state_dict(state, strict=False)
        if result.unexpected_keys:
            raise SystemExit(f"{weights} does not fit the model: unexpected keys {result.unexpected_keys[:3]}")
    return backbone


def export_model(path: Path, weights: Path | None = None) -> None:
    backbone = timm.create_model(BACKBONE, pretrained=True, num_classes=0, img_size=SIZE).eval()
    backbone = load_backbone_weights(backbone, weights).eval()
    dummy = torch.zeros(1, 3, SIZE, SIZE)
    torch.onnx.export(
        _Embedder(backbone).eval(),
        dummy,
        str(path),
        input_names=["pixels"],
        output_names=["embedding"],
        opset_version=17,
        dynamo=False,
    )


def quantize(source: Path, target: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(str(source), str(target), weight_type=QuantType.QUInt8)


def preprocess(image: Image.Image) -> np.ndarray:
    """Pad to a square, resize, normalise: the same steps as the browser."""
    side = max(image.size)
    canvas = Image.new("RGB", (side, side), PAD_COLOUR)
    canvas.paste(image.convert("RGB"), ((side - image.width) // 2, (side - image.height) // 2))
    canvas = canvas.resize((SIZE, SIZE), Image.BICUBIC)
    array = np.asarray(canvas, dtype=np.float32) / 255.0
    array = (array - np.array(MEAN, dtype=np.float32)) / np.array(STD, dtype=np.float32)
    return array.transpose(2, 0, 1)[None]


def embed(session: ort.InferenceSession, paths: list[str]) -> np.ndarray:
    vectors = []
    for index, path in enumerate(paths):
        vectors.append(session.run(None, {"pixels": preprocess(load_image(path))})[0][0])
        if (index + 1) % 100 == 0:
            print(f"  {index + 1}/{len(paths)}", flush=True)
    return np.stack(vectors).astype(np.float32)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default=str(ML_ROOT / "data" / "pilot"))
    parser.add_argument("--out", default=str(ML_ROOT.parent / "public" / "counter-scanner"))
    parser.add_argument("--min-score", type=float, default=0.4,
                        help="below this similarity the scanner says it found no match (0.4 answers 97%% of photos)")
    parser.add_argument("--no-quantize", action="store_true", help="ship the full-size float model")
    parser.add_argument("--weights", type=Path, default=None,
                        help="fine-tuned weights from kinesis_ml.finetune (default: the original pretrained model)")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # Fine-tuned exports get their own work folder so they never reuse the original float model.
    work = ML_ROOT / "data" / "export" if args.weights is None else args.weights.resolve().parent / "export-work"
    work.mkdir(parents=True, exist_ok=True)

    full = work / "model-fp32.onnx"
    if not full.exists():
        print("Exporting the model...")
        export_model(full, args.weights)

    model = out / "model.onnx"
    if args.no_quantize:
        model.write_bytes(full.read_bytes())
    else:
        print("Quantising to 8-bit...")
        quantize(full, model)
    print(f"Model: {model.stat().st_size / 1e6:.1f} MB")

    photos, _ = scan_dataset(args.data)
    print(f"Embedding {len(photos)} reference photos...")
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    vectors = embed(session, photos["path"].tolist())

    (out / "references.bin").write_bytes(vectors.tobytes())
    (out / "references.json").write_text(
        json.dumps(
            {
                "backbone": BACKBONE,
                **({"finetunedWeights": args.weights.name} if args.weights else {}),
                "size": SIZE,
                "dim": int(vectors.shape[1]),
                "padColour": list(PAD_COLOUR),
                "mean": MEAN,
                "std": STD,
                "products": [int(p) for p in photos["product"]],
                "minScore": args.min_score,
            }
        )
    )
    print(f"Wrote {len(vectors)} reference vectors for {photos['product'].nunique()} products to {out}")


if __name__ == "__main__":
    main()
