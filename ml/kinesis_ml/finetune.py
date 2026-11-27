"""Light fine-tuning of the scanner's image model, with an honest before/after test.

What it does, in plain English
------------------------------
The scanner uses a ready-made image model (DINOv2-small). It already knows what
objects look like in general, but it was never shown *our* parts. Here we nudge
only its very last layer (one of its 12 transformer blocks, about 8% of the
model) so that photos of the same product are pulled closer together and photos
of different products are pushed apart. Everything before that layer stays
frozen, so it cannot "forget" what it knows and it is cheap enough for a laptop
CPU.

To make that cheap, the frozen part is run once per photo and its output is
saved ("cached"); training then only replays the last layer on those saved
numbers. Each photo is cached twice (as is, and mirrored) so training sees a
little variety.

How it is tested (the important part)
--------------------------------------
Tiny data makes it easy to fool yourself, so every number comes from photos the
model was NOT trained on:

* Online check: train on the 'others' photos, then look up the 'clean'
  catalogue photos against the 'others' references.
* Shop check: the real photos taken at the shop are split in half per product
  (2 folds). Train on the online photos plus one half, test on the other half,
  then swap. Test photos are never used as references or for training.

The same references and the same test photos are used for the original model
and the tuned one, so the comparison is fair. With so few photos, a difference
of one or two photos is noise.

Commands (run from ml/)
-----------------------
    python -m kinesis_ml.finetune cache            # run the frozen part once per photo
    python -m kinesis_ml.finetune online           # the online check
    python -m kinesis_ml.finetune shop             # shop check + final candidate weights

Outputs: ml/reports/finetune/ (numbers, per-photo results, charts) and
ml/data/finetune/candidate/weights.pt (the tuned last layer).
Build the browser files from it with:
    python -m kinesis_ml.export --weights data/finetune/candidate/weights.pt --out data/finetune/candidate/export
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import timm  # noqa: E402
import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from PIL import ImageOps  # noqa: E402

from .dataset import ML_ROOT, load_image, scan_dataset  # noqa: E402
from .evaluate import product_scores  # noqa: E402
from .export import BACKBONE, SIZE, preprocess  # noqa: E402

LOWER = 11  # blocks 0..10 stay frozen; block 11 (the last) is tuned
VIEWS = ("pad", "flip")  # each photo is cached as-is and mirrored
WORK = ML_ROOT / "data" / "finetune"
CACHE = WORK / "cache"
REPORTS = ML_ROOT / "reports" / "finetune"
CANDIDATE = WORK / "candidate"

EPOCHS = 3
BATCH = 32
LR = 5e-5
SCALE = 20.0  # sharpness of the training loss


def log(message: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    status = Path("/tmp/claude-1000/-home-Adachi-Documents-web-projects-Kinesis/56a8970a-24c0-454f-9393-7b67b5065980/scratchpad/finetune_status.txt")
    try:
        with status.open("a") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ model


def base_model() -> torch.nn.Module:
    return timm.create_model(BACKBONE, pretrained=True, num_classes=0, img_size=SIZE).eval()


class Tuned(torch.nn.Module):
    """The trainable tail: last transformer block + final norm, on cached tokens."""

    def __init__(self, base: torch.nn.Module):
        super().__init__()
        import copy

        self.last = copy.deepcopy(base.blocks[LOWER:])
        self.norm = copy.deepcopy(base.norm)

    def forward(self, tokens: torch.Tensor) -> torch.Tensor:
        h = tokens.float()
        for block in self.last:
            h = block(h)
        return F.normalize(self.norm(h)[:, 0], dim=1)

    def full_state(self) -> dict[str, torch.Tensor]:
        """Keys named like the full model, so export.py can load them."""
        state = {}
        for key, value in self.last.state_dict().items():
            # slicing keeps the original block numbers ("11.attn..."), so the key is already right
            state[f"blocks.{key}"] = value.detach().clone()
        for key, value in self.norm.state_dict().items():
            state[f"norm.{key}"] = value.detach().clone()
        return state


# ------------------------------------------------------------------ cache


def _stamp(path: str) -> str:
    stat = Path(path).stat()
    return hashlib.sha1(f"{path}:{stat.st_size}:{int(stat.st_mtime)}".encode()).hexdigest()


def _file(path: str) -> Path:
    return CACHE / f"{_stamp(path)}.npy"


@torch.inference_mode()
def build_cache(paths: list[str], threads: int = 6) -> None:
    """Run the frozen lower blocks once per photo and view; save as float16."""
    CACHE.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(threads)
    missing = [p for p in paths if not _file(p).exists()]
    if not missing:
        return

    model = base_model()
    started = time.time()
    log(f"caching {len(missing)} photos x {len(VIEWS)} views")

    for index in range(0, len(missing), 3):
        chunk = missing[index:index + 3]
        batch = []
        for path in chunk:
            image = load_image(path)
            for view in VIEWS:
                shown = ImageOps.mirror(image) if view == "flip" else image
                batch.append(torch.from_numpy(preprocess(shown))[0])
        x = torch.stack(batch)
        h = model.norm_pre(model.patch_drop(model._pos_embed(model.patch_embed(x))))
        for block in model.blocks[:LOWER]:
            h = block(h)
        h = h.half().reshape(len(chunk), len(VIEWS), *h.shape[1:]).numpy()
        for path, tokens in zip(chunk, h):
            np.save(_file(path), tokens)
        done = index + len(chunk)
        if (done // 3) % 20 == 0 or done == len(missing):
            rate = (time.time() - started) / done
            log(f"  cached {done}/{len(missing)}  (~{rate * (len(missing) - done) / 60:.1f} min left)")


def load_tokens(paths: list[str]) -> torch.Tensor:
    """(photos, views, tokens, 384) float16."""
    return torch.from_numpy(np.stack([np.load(_file(p)) for p in paths]))


# ------------------------------------------------------------------ training


@torch.inference_mode()
def embed(model: Tuned, tokens: torch.Tensor, view: int = 0, batch: int = 64) -> np.ndarray:
    model.eval()
    out = [model(tokens[i:i + batch, view]).numpy() for i in range(0, len(tokens), batch)]
    return np.concatenate(out).astype(np.float32)


def train(
    base: torch.nn.Module,
    tokens: torch.Tensor,
    labels: np.ndarray,
    epochs: int = EPOCHS,
    seed: int = 0,
    on_epoch=None,
) -> tuple[Tuned, list[float]]:
    """Tune the last block so same-product photos cluster (normalised-softmax loss)."""
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = Tuned(base)
    classes = np.unique(labels)
    target = np.searchsorted(classes, labels)

    # One prototype per product, started at the average of its photos' current embeddings.
    start = embed(model, tokens)
    protos = np.stack([start[target == c].mean(axis=0) for c in range(len(classes))])
    prototypes = torch.nn.Parameter(F.normalize(torch.from_numpy(protos), dim=1))

    optimiser = torch.optim.AdamW(
        [{"params": model.parameters(), "lr": LR, "weight_decay": 0.01},
         {"params": [prototypes], "lr": 1e-3, "weight_decay": 0.0}]
    )
    steps = epochs * math.ceil(len(tokens) / BATCH)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser, lambda s: min(1.0, (s + 1) / 5) * 0.5 * (1 + math.cos(math.pi * s / steps))
    )

    losses = []
    for epoch in range(epochs):
        model.train()
        order = rng.permutation(len(tokens))
        total = 0.0
        for start_index in range(0, len(order), BATCH):
            ids = order[start_index:start_index + BATCH]
            views = rng.integers(0, len(VIEWS), size=len(ids))
            batch = torch.stack([tokens[i, v] for i, v in zip(ids, views)])
            logits = SCALE * model(batch) @ F.normalize(prototypes, dim=1).T
            loss = F.cross_entropy(logits, torch.from_numpy(target[ids]))
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            schedule.step()
            total += loss.item() * len(ids)
        losses.append(total / len(order))
        log(f"  epoch {epoch + 1}/{epochs} loss {losses[-1]:.3f}")
        if on_epoch:
            on_epoch(epoch, model)
    return model, losses


# ------------------------------------------------------------------ retrieval test


def ranks(
    model: Tuned,
    tokens: torch.Tensor,
    products: np.ndarray,
    ref_idx: np.ndarray,
    test_idx: np.ndarray,
) -> np.ndarray:
    """Rank of the true product for each test photo (1 = right). NaN if it has no reference."""
    vectors = embed(model, tokens)
    names = np.unique(products)
    index = np.searchsorted(names, products)
    scores = product_scores(vectors[test_idx], vectors[ref_idx], index[ref_idx], len(names), "max")
    out = np.full(len(test_idx), np.nan)
    for row, photo in enumerate(test_idx):
        true = scores[row, index[photo]]
        if np.isfinite(true):
            out[row] = 1 + int((scores[row] > true).sum())
    return out


def accuracy(r: np.ndarray) -> dict:
    r = r[~np.isnan(r)]
    if len(r) == 0:
        return {"n": 0, "top1": None, "top3": None, "top5": None}
    return {"n": int(len(r)), "top1": float((r <= 1).mean()), "top3": float((r <= 3).mean()), "top5": float((r <= 5).mean())}


# ------------------------------------------------------------------ stages


def _load(data: str):
    photos, _ = scan_dataset(data)
    photos["product"] = photos["product"].astype(int)
    return photos.reset_index(drop=True)


def stage_cache(data: str) -> None:
    photos = _load(data)
    build_cache(photos["path"].tolist())
    log(f"cache ready for {len(photos)} photos")


def stage_online(data: str) -> dict:
    photos = _load(data)
    photos = photos[photos["session"].isin(["clean", "others"])].reset_index(drop=True)
    build_cache(photos["path"].tolist())
    tokens = load_tokens(photos["path"].tolist())
    products = photos["product"].to_numpy()
    sessions = photos["session"].to_numpy()
    others, clean = np.flatnonzero(sessions == "others"), np.flatnonzero(sessions == "clean")
    base = base_model()
    original = Tuned(base)

    before = ranks(original, tokens, products, others, clean)
    log(f"online check, original model: {accuracy(before)}")

    curve = []

    def watch(epoch, model):  # for the chart only; epochs are fixed in advance, never chosen from this
        curve.append(accuracy(ranks(model, tokens, products, others, clean))["top1"])

    started = time.time()
    model, losses = train(base, tokens[others], products[others], on_epoch=watch)
    seconds = time.time() - started
    after = ranks(model, tokens, products, others, clean)
    log(f"online check, tuned model: {accuracy(after)}  ({seconds / 60:.1f} min)")

    result = {"protocol": "online (train: others, test: clean vs others references)",
              "train_photos": int(len(others)), "seconds": round(seconds),
              "original": accuracy(before), "tuned": accuracy(after),
              "loss": losses, "top1_per_epoch": curve}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "online.json").write_text(json.dumps(result, indent=2))
    pd.DataFrame({"path": photos["path"].iloc[clean].to_numpy(), "product": products[clean],
                  "rank_original": before, "rank_tuned": after}).to_csv(REPORTS / "online_per_photo.csv", index=False)
    torch.save(model.full_state(), WORK / "online-weights.pt")
    return result


def stage_shop(data: str, final: bool = True) -> dict:
    photos = _load(data)
    shop = photos["session"] == "shop"
    if not shop.any():
        raise SystemExit("No 'shop' session photos found under the pilot folder yet.")
    build_cache(photos["path"].tolist())
    tokens = load_tokens(photos["path"].tolist())
    products = photos["product"].to_numpy()
    online = np.flatnonzero(~shop.to_numpy())
    shop_idx = np.flatnonzero(shop.to_numpy())
    base = base_model()
    original = Tuned(base)

    # Split each product's shop photos in half; one-photo products are reference-only.
    rng = np.random.default_rng(0)
    fold = {}
    always_ref = []
    for product in np.unique(products[shop_idx]):
        mine = rng.permutation(shop_idx[products[shop_idx] == product])
        if len(mine) < 2:
            always_ref.extend(mine.tolist())
            continue
        for k, photo in enumerate(mine):
            fold[int(photo)] = k % 2
    log(f"shop photos {len(shop_idx)}: testable {len(fold)}, reference-only {len(always_ref)}")

    rows, results, losses_all = [], {}, []
    started = time.time()
    for test_fold in (0, 1):
        test = np.array([p for p, f in fold.items() if f == test_fold], dtype=int)
        train_shop = np.array(sorted([p for p, f in fold.items() if f != test_fold] + always_ref), dtype=int)
        train_idx = np.concatenate([online, train_shop])
        log(f"fold {test_fold}: train {len(train_idx)} photos, test {len(test)}")
        model, losses = train(base, tokens[train_idx], products[train_idx], seed=test_fold)
        losses_all.append(losses)
        before = ranks(original, tokens, products, train_idx, test)
        after = ranks(model, tokens, products, train_idx, test)
        log(f"  fold {test_fold} original {accuracy(before)}  tuned {accuracy(after)}")
        for photo, b, a in zip(test, before, after):
            rows.append({"fold": test_fold, "path": photos["path"].iloc[photo], "product": int(products[photo]),
                         "rank_original": b, "rank_tuned": a})

    table = pd.DataFrame(rows)
    results = {"protocol": "shop photos, 2-fold cross-validation (references: all online photos + the training half of the shop photos)",
               "shop_photos": int(len(shop_idx)), "reference_only_photos": len(always_ref),
               "original": accuracy(table["rank_original"].to_numpy()), "tuned": accuracy(table["rank_tuned"].to_numpy()),
               "seconds": round(time.time() - started), "loss": losses_all}
    REPORTS.mkdir(parents=True, exist_ok=True)
    table.to_csv(REPORTS / "shop_per_photo.csv", index=False)
    (REPORTS / "shop.json").write_text(json.dumps(results, indent=2))
    log(f"shop check: original {results['original']}  tuned {results['tuned']}")

    if final:
        log("final candidate: all online + all shop photos")
        model, losses = train(base, tokens, products, seed=7)
        CANDIDATE.mkdir(parents=True, exist_ok=True)
        torch.save(model.full_state(), CANDIDATE / "weights.pt")
        (CANDIDATE / "README.txt").write_text(
            "Last transformer block + final norm of DINOv2-small, fine-tuned on all online photos and all shop photos.\n"
            "Its honest accuracy is the cross-validated shop number in ml/reports/finetune/shop.json, not a number measured on this exact model.\n")
        results["candidate_loss"] = losses
        (REPORTS / "shop.json").write_text(json.dumps(results, indent=2))
    return results


def stage_report() -> None:
    online = json.loads((REPORTS / "online.json").read_text()) if (REPORTS / "online.json").exists() else None
    shop = json.loads((REPORTS / "shop.json").read_text()) if (REPORTS / "shop.json").exists() else None
    summary = {"model": BACKBONE, "tuned": f"last block (block {LOWER}) + final norm", "epochs": EPOCHS,
               "learning_rate": LR, "online": online and {k: online[k] for k in ("protocol", "train_photos", "original", "tuned", "seconds")},
               "shop": shop and {k: shop[k] for k in ("protocol", "shop_photos", "reference_only_photos", "original", "tuned", "seconds")}}
    (REPORTS / "summary.json").write_text(json.dumps(summary, indent=2))

    ink, blue, teal, amber = "#1f2933", "#2f6fbf", "#1f8a70", "#c07a0a"
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
    labels, o, t, n = [], [], [], []
    for name, block in (("Online check\n(catalogue photos)", online), ("Shop check\n(real counter photos)", shop)):
        if block:
            labels.append(name)
            o.append(block["original"])
            t.append(block["tuned"])
    x = np.arange(len(labels))
    for k, (key, colour) in enumerate((("top1", blue), ("top3", teal))):
        axs[0].bar(x + (k - 0.5) * 0.36 - 0.0, [v[key] * 100 for v in o], 0.17, color=colour, alpha=0.45, label=f"original {key.replace('top', 'top-')}")
        axs[0].bar(x + (k - 0.5) * 0.36 + 0.18, [v[key] * 100 for v in t], 0.17, color=colour, label=f"tuned {key.replace('top', 'top-')}")
    axs[0].set_xticks(x)
    axs[0].set_xticklabels([f"{l}\nn={a['n']}" for l, a in zip(labels, o)], fontsize=8)
    axs[0].set_ylabel("% of test photos correct")
    axs[0].set_ylim(0, 105)
    axs[0].legend(fontsize=7, frameon=False, loc="lower right", ncol=2)
    axs[0].set_title("Before and after fine-tuning", fontsize=10, color=ink)
    if online:
        axs[1].plot(range(1, len(online["loss"]) + 1), online["loss"], "o-", color=amber, label="training loss")
        axs[1].set_xlabel("epoch")
        axs[1].set_ylabel("loss", color=amber)
        twin = axs[1].twinx()
        twin.plot(range(1, len(online["top1_per_epoch"]) + 1), [v * 100 for v in online["top1_per_epoch"]], "s-", color=blue, label="test top-1 %")
        twin.set_ylabel("test top-1 (%)", color=blue)
        axs[1].set_title("Training (online check)", fontsize=10, color=ink)
    for a in axs:
        a.grid(alpha=0.3)
        a.spines["top"].set_visible(False)
    fig.tight_layout()
    fig.savefig(REPORTS / "finetune_results.png", dpi=170)
    log("report written")


def main() -> None:
    parser = argparse.ArgumentParser(description="Light fine-tuning of the scanner model with a held-out test.")
    parser.add_argument("stage", choices=["cache", "online", "shop", "report"])
    parser.add_argument("--data", default=str(ML_ROOT / "data" / "pilot"))
    args = parser.parse_args()
    torch.set_num_threads(int(os.environ.get("FT_THREADS", "6")))
    if args.stage == "cache":
        stage_cache(args.data)
    elif args.stage == "online":
        stage_online(args.data)
    elif args.stage == "shop":
        stage_shop(args.data)
    else:
        stage_report()


if __name__ == "__main__":
    main()
