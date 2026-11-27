# Counter Scanner experiments

Offline experiments for the Counter Scanner (photo → inventory product). Nothing in this folder is used by the app, the backend or the installer, and its Python packages live in `ml/.venv`, never in the backend's venv.

## Idea in one paragraph

A pretrained image model turns every photo into a vector (an *embedding*). Photos of the same part land close together. To identify a part, compare its embedding to the embeddings of reference photos of every product and rank the products. There is no per-product training, so a new product only needs a few reference photos. Because many parts look alike, the result is a ranked list, and the cashier confirms.

## Setup (once)

```sh
python3 -m venv ml/.venv
ml/.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
ml/.venv/bin/pip install -r ml/requirements.txt
```

The first run downloads the pretrained weights from the model hub (needs internet once; the shop itself never does).

## Photo folder

`ml/data/` is gitignored. Put photos here:

```
ml/data/pilot/<product>/<session>/<photo>
```

- `<product>`: the product's SKU or id, the same on every photo of that product.
- `<session>`: one sitting (one place, one lighting, one day), e.g. `2026-11-16-counter-evening`. Evaluation never mixes one session between reference and test photos, so every product needs **at least two sessions**.
- Photos: JPG, PNG, WebP or iPhone HEIC. Rotation is handled.

## Pilot protocol

- About **20 products**: the best sellers plus a few look-alike pairs (front/rear, different sizes).
- About **20 photos per product**, across **at least 3 sessions**.
- Shoot on the shop owner's iPhone, on the real counter.
- Frame it like the scanner will: one item, centred, filling most of the frame. The app will crop to a guide box.
- Vary angle, distance and lighting between sessions. Include a few slightly blurry shots and some with a hand holding the part.
- Do not shoot 20 near-identical frames in a row. Move the part between shots.

## Commands

Run from `ml/` (or set `PYTHONPATH=ml`):

```sh
cd ml
.venv/bin/python -m kinesis_ml.dataset data/pilot      # check layout, list photos per session
.venv/bin/python -m kinesis_ml.evaluate --data data/pilot --out reports/baseline
```

Options: `--backbone` (see `SUGGESTED_BACKBONES` in `embeddings.py`), `--method max|prototype`, `--shots 1,3,5,10`.

Reports land in `ml/reports/<name>/` (gitignored):

| File | Meaning |
|---|---|
| `summary.json` | top-1 / top-3 / top-5 accuracy, mean reciprocal rank |
| `learning_curve.csv/.png` | accuracy against the number of reference photos per product (how well a new product with few photos does) |
| `per_product.csv` | accuracy per product, weakest first |
| `confusion_pairs.csv` | which products get mistaken for which |
| `reject_curve.csv/.png` | a "no confident match" threshold: share answered, accuracy when answered, share of not-in-inventory items correctly refused |
| `per_photo.csv` | every tested photo with its rank |

## Adding products from a folder of photos

Drop one folder per product, named after the product, into `ml/data/incoming/` (the images inside can be in any order and any mix). Then:

```sh
cd ml
.venv/bin/python -m kinesis_ml.ingest --dry-run --sheets reports/ingest-check   # plan + check pictures, no login
.venv/bin/python -m kinesis_ml.ingest                                           # for real
```

For each folder it drops unreadable, tiny and near-duplicate images (logged in `ml/data/ingest-dropped.csv`), finds the product in the inventory by name or creates it, splits the images into `clean` (plain background) and `others`, and files them under `ml/data/pilot/<product id>/`. The name-to-id mapping goes in `ml/data/products.csv`.

- **The product details are fabricated** (a made-up price, stock and a keyword-guessed category), and each product's opening-stock note says so. This is for a test database only. Do not run it against a real inventory.
- It needs an administrator login, asked on the command line (the password is not shown or stored). Run it yourself.
- Names that are close to, but not exactly, an existing product are skipped and reported, so duplicates are not created. Rename the folder to the exact existing name to add photos to that product.
- The `clean`/`others` split is a rule (plain bright border = clean). It matched 90% of your hand-labelled photos but finds only about half of the clean ones, so products where it found none are reported, and one image is still chosen as clean so both groups exist. Look at the `--sheets` pictures if it matters.
- Folders that were processed move to `ml/data/incoming/_done/`.

## Putting the model in the app

The Counter Scanner runs the model in the browser. Build its files from the photo folder (this also re-embeds every reference photo, about 4 minutes):

```sh
cd ml
.venv/bin/python -m kinesis_ml.export --data data/pilot
```

This writes `public/counter-scanner/model.onnx` (8-bit DINOv2-small, 336 px, padded to a square), `references.bin` and `references.json`. They are gitignored; build them before `expo export`. The ONNX Runtime files and the worker are committed (`node scripts/prepare-counter-scanner-assets.mjs` refreshes the runtime after a version change).

- The folder names under `data/pilot` must be the products' inventory ids; products not in the inventory are ignored at scan time.
- Re-run the export after adding or changing reference photos.
- `--min-score` (default 0.4) is the similarity below which the scanner reports no match.

## Adding photos from the admin console

The admin console has a **Machine Learning** tab. It lists the products the scanner knows (and, with the filter, all products), and lets an administrator add or remove reference photos per product without any retraining or rebuild.

- Photos added there are embedded by the backend with the same `model.onnx` and the same preprocessing as `export.py` (`backend/scanner_engine.py`), stored in the `scanner_photos` table (files in `<data dir>/uploads/scanner/`), and served to the scanner worker at `GET /api/inventory/scanner-references`. The scanner merges them with the built-in references each time the scanner screen opens.
- The built-in photos (the 458 from `export.py`) are only counted there: they are baked into `references.bin`, so they cannot be listed or removed individually.
- The backend needs `pip install -r backend/requirements-scanner.txt` (numpy, onnxruntime, Pillow) and `KINESIS_SCANNER_DIRECTORY` pointing at the folder with `model.onnx` and `references.json` (the folder the POS serves). Without the libraries the tab still shows status but cannot add photos.
- If `model.onnx` is replaced (a new export), added photos keep their image files but their old vectors are ignored until you press **Re-embed** in the tab.
- Re-running `export.py` replaces only the built-in references; added photos are kept.

## Reading the results

- Top-3 is the number that matters for the cashier UI, which shows ranked options.
- The learning curve shows whether more photos per product still help.
- Compare backbones and `--method` for an ablation table.
- Look at `confusion_pairs.csv`: pairs that are mistaken for each other are the ones needing extra photos, fine-tuning, or text reading (SKU on the part).
