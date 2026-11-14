"""Accuracy experiments on a fixed photo set (no new photos needed).

Each photo is embedded several times (its "views": the original, a mirror, a
zoom, a camera-like degraded copy, a rotation, a padded square). The views are
cached, then many ways of using them are scored with the same session-split
test as evaluate.py, so the numbers are comparable.

Run from ml/:
    .venv/bin/python -m kinesis_ml.experiments --data data/pilot
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import timm
import torch
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from timm.data import create_transform, resolve_data_config

from .dataset import ML_ROOT, load_image, scan_dataset
from .embeddings import _pad_to_square

VIEWS = ["orig", "flip", "zoom", "camera", "rotate", "pad"]


def _zoom(image: Image.Image) -> Image.Image:
    w, h = image.size
    side = int(min(w, h) * 0.8)
    left, top = (w - side) // 2, (h - side) // 2
    return image.crop((left, top, left + side, top + side))


def _camera(image: Image.Image) -> Image.Image:
    """Roughly what a phone photo of a part on a counter looks like: dimmer, flatter, slightly soft."""
    image = ImageEnhance.Brightness(image).enhance(0.78)
    image = ImageEnhance.Contrast(image).enhance(0.8)
    return image.filter(ImageFilter.GaussianBlur(1.2))


def _rotate(image: Image.Image) -> Image.Image:
    return image.rotate(9, resample=Image.BICUBIC, expand=False, fillcolor=(124, 116, 104))


MAKERS = {
    "orig": lambda im: im,
    "flip": ImageOps.mirror,
    "zoom": _zoom,
    "camera": _camera,
    "rotate": _rotate,
    "pad": _pad_to_square,
}


def _model(name: str, size: int | None):
    kwargs = {"img_size": size} if size and "vit" in name else {}
    model = timm.create_model(name, pretrained=True, num_classes=0, **kwargs).eval()
    config = resolve_data_config({"input_size": (3, size, size)} if size else {}, model=model)
    return model, create_transform(**config)


@torch.inference_mode()
def view_embeddings(photos: pd.DataFrame, name: str, size: int | None, cache_dir: Path) -> np.ndarray:
    """(photos x views x dim), L2-normalised, cached by file path."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / f"views-{name}-{size or 'native'}.npz"
    known: dict[str, np.ndarray] = {}
    if cache.exists():
        stored = np.load(cache, allow_pickle=False)
        known = {str(p): v for p, v in zip(stored["paths"], stored["vectors"])}

    paths = photos["path"].tolist()
    missing = [p for p in paths if p not in known]
    if missing:
        print(f"  embedding {len(missing)} photos x {len(VIEWS)} views with {name} @ {size or 'native'}", flush=True)
        model, transform = _model(name, size)
        for i, path in enumerate(missing):
            image = load_image(path)
            batch = torch.stack([transform(MAKERS[v](image)) for v in VIEWS])
            known[path] = torch.nn.functional.normalize(model(batch), dim=1).numpy()
            if (i + 1) % 100 == 0:
                print(f"    {i + 1}/{len(missing)}", flush=True)
        np.savez(cache, paths=np.array(list(known)), vectors=np.stack(list(known.values())))

    return np.stack([known[p] for p in paths]).astype(np.float32)


def _norm(x: np.ndarray) -> np.ndarray:
    return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-12)


def product_scores(q: np.ndarray, g: np.ndarray, gp: np.ndarray, n: int, method: str) -> np.ndarray:
    scores = np.full((len(q), n), -np.inf, dtype=np.float32)
    for p in np.unique(gp):
        sims = q @ g[gp == p].T
        if method == "max":
            scores[:, p] = sims.max(axis=1)
        elif method == "top3":
            k = min(3, sims.shape[1])
            scores[:, p] = np.sort(sims, axis=1)[:, -k:].mean(axis=1)
        elif method == "proto":
            proto = _norm(g[gp == p].mean(axis=0))
            scores[:, p] = q @ proto
        elif method == "blend":  # nearest photo and the average, equally weighted
            proto = _norm(g[gp == p].mean(axis=0))
            scores[:, p] = 0.5 * sims.max(axis=1) + 0.5 * (q @ proto)
    return scores


def evaluate(
    query: np.ndarray,
    gallery: np.ndarray,
    photos: pd.DataFrame,
    method: str = "max",
    return_ranks: bool = False,
):
    """query: (photos x dim). gallery: (photos x views x dim), every view is a reference vector."""
    names = sorted(photos["product"].unique())
    pidx = photos["product"].map({p: i for i, p in enumerate(names)}).to_numpy()
    sessions = photos["session"].to_numpy()
    ranks = []
    for session in np.unique(sessions):
        test = np.flatnonzero(sessions == session)
        ref = np.flatnonzero(sessions != session)
        g = gallery[ref].reshape(-1, gallery.shape[-1])
        gp = np.repeat(pidx[ref], gallery.shape[1])
        scores = product_scores(query[test], g, gp, len(names), method)
        for row, photo in enumerate(test):
            s = scores[row, pidx[photo]]
            if np.isfinite(s):
                ranks.append(1 + int((scores[row] > s).sum()))
    ranks = np.array(ranks)
    out = {"top1": (ranks <= 1).mean(), "top3": (ranks <= 3).mean(), "top5": (ranks <= 5).mean(), "n": len(ranks)}
    return (out, ranks) if return_ranks else out


def pick(emb: np.ndarray, views: list[str]) -> np.ndarray:
    """Average the chosen views of every photo into one vector (photos x dim)."""
    return _norm(emb[:, [VIEWS.index(v) for v in views]].mean(axis=1))


def keep(emb: np.ndarray, views: list[str]) -> np.ndarray:
    """Keep the chosen views separate (photos x views x dim)."""
    return emb[:, [VIEWS.index(v) for v in views]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=str(ML_ROOT / "data" / "pilot"))
    parser.add_argument("--out", default=str(ML_ROOT / "reports" / "experiments.csv"))
    parser.add_argument("--models", default="mobilenetv3_large_100.ra_in1k@224,mobilenetv3_large_100.ra_in1k@320,"
                                            "vit_small_patch14_dinov2.lvd142m@224,vit_small_patch14_dinov2.lvd142m@336")
    args = parser.parse_args()

    photos, _ = scan_dataset(args.data)
    cache = ML_ROOT / "data" / "cache"
    rows = []

    def record(model: str, change: str, result: dict) -> None:
        rows.append({"model": model, "change": change, **{k: result[k] for k in ("top1", "top3", "top5")}})
        print(f"  {change:<44} top1 {result['top1']:.1%}  top3 {result['top3']:.1%}  top5 {result['top5']:.1%}", flush=True)

    embeddings = {}
    for spec in args.models.split(","):
        name, _, size = spec.partition("@")
        print(spec, flush=True)
        emb = view_embeddings(photos, name, int(size) if size else None, cache)
        embeddings[spec] = emb

        orig = keep(emb, ["orig"])
        record(spec, "baseline: original, nearest photo", evaluate(pick(emb, ["orig"]), orig, photos))
        record(spec, "scoring: mean of 3 nearest photos", evaluate(pick(emb, ["orig"]), orig, photos, "top3"))
        record(spec, "scoring: average vector per product", evaluate(pick(emb, ["orig"]), orig, photos, "proto"))
        record(spec, "scoring: nearest + average blended", evaluate(pick(emb, ["orig"]), orig, photos, "blend"))
        record(spec, "padded square instead of centre crop", evaluate(pick(emb, ["pad"]), keep(emb, ["pad"]), photos))
        record(spec, "query: orig+flip averaged", evaluate(pick(emb, ["orig", "flip"]), orig, photos))
        record(spec, "query: orig+flip+zoom averaged", evaluate(pick(emb, ["orig", "flip", "zoom"]), orig, photos))
        record(spec, "references: + flip, zoom, camera, rotate", evaluate(pick(emb, ["orig"]), keep(emb, ["orig", "flip", "zoom", "camera", "rotate"]), photos))
        record(spec, "references: + camera only", evaluate(pick(emb, ["orig"]), keep(emb, ["orig", "camera"]), photos))
        record(
            spec,
            "both: query tta + augmented references",
            evaluate(pick(emb, ["orig", "flip", "zoom"]), keep(emb, ["orig", "flip", "zoom", "camera", "rotate"]), photos),
        )
        record(
            spec,
            "both + blend scoring",
            evaluate(pick(emb, ["orig", "flip", "zoom"]), keep(emb, ["orig", "flip", "zoom", "camera", "rotate"]), photos, "blend"),
        )

    # Ensembles: concatenating normalised vectors averages the two cosine similarities.
    specs = list(embeddings)
    if len(specs) >= 2:
        print("ensembles", flush=True)
        for i in range(len(specs)):
            for j in range(i + 1, len(specs)):
                a, b = embeddings[specs[i]], embeddings[specs[j]]
                joined = _norm(np.concatenate([a, b], axis=-1))
                record(f"{specs[i]} + {specs[j]}", "ensemble, original", evaluate(pick(joined, ["orig"]), keep(joined, ["orig"]), photos))
                record(
                    f"{specs[i]} + {specs[j]}",
                    "ensemble, both tta + aug refs",
                    evaluate(pick(joined, ["orig", "flip", "zoom"]), keep(joined, ["orig", "flip", "zoom", "camera", "rotate"]), photos),
                )

    table = pd.DataFrame(rows)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False)
    print(f"\nWritten to {args.out}")


if __name__ == "__main__":
    main()
