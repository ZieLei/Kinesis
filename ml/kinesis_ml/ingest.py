"""Turns a drop folder of product photos into dataset folders and inventory rows.

You give it:   ml/data/incoming/<product name>/<any images>
It does, per product folder:
  1. drops unreadable, tiny and near-duplicate images (and logs why);
  2. finds the product in the inventory by name, or creates it (with
     FABRICATED price, category and stock: this is for a test database only);
  3. splits the images into `clean` (plain bright background, like a catalogue
     photo) and `others` (everything else) so evaluation has two sessions;
  4. copies them to ml/data/pilot/<product id>/clean|others/ and records the
     name -> id mapping in ml/data/products.csv.

Creating products needs an administrator login, so run this yourself and type
the password when asked; it is never stored or logged.

    cd ml
    .venv/bin/python -m kinesis_ml.ingest --dry-run      # plan only, no login
    .venv/bin/python -m kinesis_ml.ingest                # for real
"""

from __future__ import annotations

import argparse
import csv
import difflib
import getpass
import hashlib
import http.cookiejar
import json
import re
import shutil
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .dataset import IMAGE_EXTENSIONS, ML_ROOT, load_image

INCOMING = ML_ROOT / "data" / "incoming"
PILOT = ML_ROOT / "data" / "pilot"
PRODUCTS_CSV = ML_ROOT / "data" / "products.csv"
DEFAULT_SERVER = "https://kinesis.local:9444"
DEFAULT_CA = Path.home() / ".local/share/kinesis-host/pki/root-ca.crt"

MIN_SIDE = 200  # smaller images are too blurry to compare
DUPLICATE_BITS = 5  # perceptual-hash distance at or below this = near-duplicate
NEAR_NAME_RATIO = 0.88  # similar (not identical) names need a human decision
MIN_IMAGES = 2  # a product needs two images to have two groups
SEED_NOTE = "Fabricated test product seeded for the Counter Scanner dataset."

# Border rule for "clean" (catalogue-style) photos. On the first 166 labelled
# photos it was right for 90% of images but found only ~57% of the clean ones,
# so products where it finds none are flagged and given their best candidate.
CLEAN_MIN_BRIGHTNESS = 200
CLEAN_MAX_SPREAD = 65


# ---------------------------------------------------------------- images


@dataclass
class ImageInfo:
    path: Path
    width: int
    height: int
    dhash: int
    border_mean: float
    border_std: float

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def clean_score(self) -> float:
        """Higher = more like a plain bright catalogue background."""
        return self.border_mean - self.border_std

    @property
    def looks_clean(self) -> bool:
        return self.border_mean > CLEAN_MIN_BRIGHTNESS and self.border_std < CLEAN_MAX_SPREAD


def analyse(path: Path) -> ImageInfo:
    image = load_image(path)
    width, height = image.size

    small = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    dhash = int("".join("1" if bit else "0" for bit in bits), 2)

    thumb = image.copy()
    thumb.thumbnail((160, 160))
    pixels = np.asarray(thumb, dtype=float)
    edge = max(2, int(min(pixels.shape[:2]) * 0.06))
    ring = np.concatenate(
        [
            pixels[:edge].reshape(-1, 3),
            pixels[-edge:].reshape(-1, 3),
            pixels[:, :edge].reshape(-1, 3),
            pixels[:, -edge:].reshape(-1, 3),
        ]
    ).mean(axis=1)

    return ImageInfo(path, width, height, dhash, float(ring.mean()), float(ring.std()))


def curate(
    paths: list[Path], known: list[ImageInfo] | None = None
) -> tuple[list[ImageInfo], list[tuple[Path, str]]]:
    """Returns (kept, dropped). `known` are images already in the dataset."""
    dropped: list[tuple[Path, str]] = []
    infos: list[ImageInfo] = []

    for path in paths:
        try:
            info = analyse(path)
        except Exception as error:  # unreadable or corrupt file
            dropped.append((path, f"unreadable ({type(error).__name__})"))
            continue

        if min(info.width, info.height) < MIN_SIDE:
            dropped.append((path, f"too small ({info.width}x{info.height})"))
            continue

        infos.append(info)

    kept: list[ImageInfo] = []
    seen = [item.dhash for item in (known or [])]

    # Largest first, so the sharpest copy of a duplicate is the one kept.
    for info in sorted(infos, key=lambda item: item.area, reverse=True):
        if any(bin(info.dhash ^ other).count("1") <= DUPLICATE_BITS for other in seen):
            dropped.append((info.path, "near-duplicate of another image"))
            continue

        kept.append(info)
        seen.append(info.dhash)

    return kept, dropped


def split_groups(kept: list[ImageInfo]) -> tuple[list[ImageInfo], list[ImageInfo], str | None]:
    """(clean, others, warning). Both groups are always non-empty."""
    ranked = sorted(kept, key=lambda item: item.clean_score, reverse=True)
    clean = [item for item in ranked if item.looks_clean]
    warning = None

    if not clean:
        clean = ranked[:1]
        warning = "no catalogue-style photo found; the most plain-background image was used as clean"
    elif len(clean) == len(ranked):
        clean = ranked[: max(1, len(ranked) // 2)]
        warning = "every image looked catalogue-style; the plainest half was used as clean"

    others = [item for item in ranked if item not in clean]
    return clean, others, warning


# ---------------------------------------------------------- fake details

# Keyword -> category. Existing inventory categories are reused when one matches.
CATEGORY_KEYWORDS = [
    (("brake", "caliper", "rotor", "disc pad"), "Brakes"),
    (("oil", "lube", "grease", "coolant"), "Oils & Fluids"),
    (("pulley", "clutch", "belt", "cvt", "roller", "sprocket", "chain", "gear"), "Drive"),
    (("spark", "plug", "ignition", "coil", "battery", "bulb", "light", "switch", "cdi"), "Electrical"),
    (("tire", "tyre", "tube", "rim", "wheel"), "Wheels & Tires"),
    (("filter",), "Filters"),
    (("cable", "lever", "grip", "handle", "mirror", "throttle"), "Controls"),
    (("piston", "cylinder", "gasket", "valve", "bore", "crank", "carb"), "Engine"),
    (("shock", "fork", "suspension", "spring"), "Suspension"),
]


def fabricate_details(name: str, existing_categories: list[str]) -> dict:
    """Plausible made-up values, stable for a given name. Test data only."""
    digest = hashlib.sha256(name.strip().lower().encode()).digest()
    lowered = name.lower()

    label = next(
        (category for words, category in CATEGORY_KEYWORDS if any(word in lowered for word in words)),
        "Parts",
    )
    category = next((c for c in existing_categories if c.lower() == label.lower()), label)

    price = 80 + int.from_bytes(digest[:2], "big") % 2400
    price = int(round(price / 5) * 5)
    stock = 5 + digest[2] % 36
    cost = round(price * (0.55 + digest[3] % 20 / 100), 2)

    return {"category": category, "price": price, "stock": stock, "unit_cost": cost}


def normalise_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


# ----------------------------------------------------------------- server


class ApiError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status


class AdminClient:
    """Minimal administrator API client (cookie session + CSRF token)."""

    def __init__(self, base: str, ca: Path | None):
        self.base = base.rstrip("/")
        self.csrf: str | None = None
        context = ssl.create_default_context(cafile=str(ca) if ca and ca.exists() else None)
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=context),
        )

    def request(self, method: str, path: str, body: dict | None = None):
        headers = {"Accept": "application/json", "Origin": self.base}
        data = None

        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"

        if method != "GET" and self.csrf:
            headers["X-CSRF-Token"] = self.csrf

        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)

        try:
            with self.opener.open(request, timeout=30) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")
            try:
                detail = json.loads(text).get("detail", text)
            except ValueError:
                detail = text
            raise ApiError(error.code, str(detail)[:300]) from None

    def login(self, username: str, password: str) -> None:
        body = {"username": username, "password": password}

        try:
            session = self.request("POST", "/api/auth/login", body)
        except ApiError as error:
            if error.status != 428:
                raise
            body["otp"] = input("Authenticator code: ").strip()
            session = self.request("POST", "/api/auth/login", body)

        self.csrf = session["csrf_token"]

    def all_products(self) -> tuple[list[dict], list[str]]:
        """Every product (active and archived) and the active categories."""
        products: list[dict] = []
        categories: list[str] = []

        for archived in ("false", "true"):
            offset = 0
            while True:
                page = self.request(
                    "GET",
                    f"/api/admin/inventory/products?limit=100&offset={offset}"
                    f"&sort=name&direction=asc&archived={archived}",
                )
                products.extend(page["items"])
                if archived == "false":
                    categories = page.get("categories", categories)
                offset += len(page["items"])
                if not page["items"] or offset >= page["total"]:
                    break

        return products, categories

    def create_product(self, name: str, details: dict) -> dict:
        return self.request(
            "POST",
            "/api/admin/products",
            {
                "name": name,
                "category": details["category"],
                "price": details["price"],
                "initial_stock": details["stock"],
                "initial_unit_cost": details["unit_cost"],
                "note": SEED_NOTE,
            },
        )


# --------------------------------------------------------------- the job


def list_images(folder: Path) -> list[Path]:
    return sorted(
        p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS and not p.name.startswith(".")
    )


def existing_images(product_id: int) -> list[ImageInfo]:
    folder = PILOT / str(product_id)
    infos = []
    for path in list_images(folder) if folder.is_dir() else []:
        try:
            infos.append(analyse(path))
        except Exception:
            pass
    return infos


def copy_into_dataset(product_id: int, clean: list[ImageInfo], others: list[ImageInfo]) -> None:
    for group, items in (("clean", clean), ("others", others)):
        target = PILOT / str(product_id) / group
        target.mkdir(parents=True, exist_ok=True)
        number = len(list(target.iterdir()))
        for item in items:
            number += 1
            shutil.copy2(item.path, target / f"{number:03d}{item.path.suffix.lower()}")


def write_sheet(name: str, clean: list[ImageInfo], others: list[ImageInfo], folder: Path) -> Path:
    """One picture per product for eyeballing the split before trusting it."""
    cell, cols = 150, 8
    rows = [("clean", clean), ("others", others)]
    height = sum(18 + ((len(items) + cols - 1) // cols) * cell for _, items in rows)
    sheet = Image.new("RGB", (cols * cell, max(height, 40)), "white")

    from PIL import ImageDraw

    draw = ImageDraw.Draw(sheet)
    y = 0
    for label, items in rows:
        draw.text((4, y + 3), f"{name}: {label} ({len(items)})", fill="black")
        y += 18
        for index, item in enumerate(items):
            thumb = load_image(item.path)
            thumb.thumbnail((cell - 4, cell - 4))
            sheet.paste(thumb, ((index % cols) * cell + 2, y + (index // cols) * cell + 2))
        y += ((len(items) + cols - 1) // cols) * cell

    folder.mkdir(parents=True, exist_ok=True)
    out = folder / (re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") + ".png")
    sheet.save(out)
    return out


def record_product(product_id: int, name: str, details: dict | None) -> None:
    PRODUCTS_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not PRODUCTS_CSV.exists()
    with PRODUCTS_CSV.open("a", newline="") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(["id", "name", "category", "price", "stock", "note"])
        writer.writerow(
            [product_id, name]
            + ([details["category"], details["price"], details["stock"], "fabricated"] if details else ["", "", "", "existing"])
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=ML_ROOT / "data",
                        help="folder holding incoming/, pilot/ and products.csv (default ml/data)")
    parser.add_argument("--incoming", type=Path, help="drop folder (default <data-dir>/incoming)")
    parser.add_argument("--server", default=DEFAULT_SERVER, help="admin console address")
    parser.add_argument("--ca", type=Path, default=DEFAULT_CA, help="shop root certificate")
    parser.add_argument("--dry-run", action="store_true", help="plan only: no login, nothing created or copied")
    parser.add_argument("--sheets", type=Path, help="write a check picture per product to this folder")
    parser.add_argument("--username", help="admin username (asked if omitted)")
    args = parser.parse_args()

    global PILOT, PRODUCTS_CSV
    PILOT = args.data_dir / "pilot"
    PRODUCTS_CSV = args.data_dir / "products.csv"
    args.incoming = args.incoming or args.data_dir / "incoming"

    folders = sorted(p for p in args.incoming.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))) if args.incoming.is_dir() else []
    if not folders:
        print(f"Nothing to do: put product folders in {args.incoming}/<product name>/")
        return 0

    client: AdminClient | None = None
    inventory: list[dict] = []
    categories: list[str] = []

    if not args.dry_run:
        client = AdminClient(args.server, args.ca)
        username = args.username or input("Admin username: ").strip()
        try:
            client.login(username, getpass.getpass("Admin password: "))
            inventory, categories = client.all_products()
        except (ApiError, urllib.error.URLError, ssl.SSLError, OSError) as error:
            print(f"Could not log in / read the inventory: {error}")
            return 1
        print(f"Logged in. Inventory has {len(inventory)} products.\n")

    by_name = {normalise_name(item["name"]): item for item in inventory}
    dropped_log: list[tuple[str, Path, str]] = []
    needs_attention: list[str] = []
    created = reused = 0

    for folder in folders:
        name = " ".join(folder.name.split())
        images = list_images(folder)

        match = by_name.get(normalise_name(name))
        known = existing_images(match["id"]) if match else []
        kept, dropped = curate(images, known)
        dropped_log += [(name, path, reason) for path, reason in dropped]

        print(f"- {name}: {len(images)} images, {len(kept)} kept, {len(dropped)} dropped")

        if len(kept) < MIN_IMAGES and not (match and known):
            needs_attention.append(f"{name}: only {len(kept)} usable image(s); need at least {MIN_IMAGES}. Skipped.")
            continue

        clean, others, warning = split_groups(kept) if len(kept) >= MIN_IMAGES else (kept, [], None)
        print(f"    clean {len(clean)}, others {len(others)}" + (f"  [check: {warning}]" if warning else ""))
        if warning:
            needs_attention.append(f"{name}: {warning}.")

        if args.sheets:
            print(f"    check picture: {write_sheet(name, clean, others, args.sheets)}")

        details = fabricate_details(name, categories)

        if args.dry_run:
            print(f"    would create (if new): {details}")
            continue

        if match is None:
            close = [
                item["name"]
                for key, item in by_name.items()
                if difflib.SequenceMatcher(None, key, normalise_name(name)).ratio() >= NEAR_NAME_RATIO
            ]
            if close:
                needs_attention.append(
                    f"{name}: looks like existing product(s) {close}. Rename the folder to the exact existing name to add photos to it, or tell me it is different. Skipped."
                )
                continue

            try:
                product = client.create_product(name, details)  # type: ignore[union-attr]
            except ApiError as error:
                needs_attention.append(f"{name}: could not create the product ({error}). Skipped.")
                continue

            product_id = int(product["id"])
            by_name[normalise_name(name)] = {"id": product_id, "name": name}
            record_product(product_id, name, details)
            created += 1
            print(f"    created product id {product_id} ({details['category']}, ₱{details['price']}, stock {details['stock']})")
        else:
            product_id = int(match["id"])
            record_product(product_id, name, None)
            reused += 1
            print(f"    existing product id {product_id}: adding photos")

        copy_into_dataset(product_id, clean, others)

        done = args.incoming / "_done"
        done.mkdir(exist_ok=True)
        shutil.move(str(folder), str(done / folder.name))

    if dropped_log:
        log = args.data_dir / "ingest-dropped.csv"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", newline="") as handle:
            writer = csv.writer(handle)
            for name, path, reason in dropped_log:
                writer.writerow([name, path.name, reason])
        print(f"\nDropped images are listed in {log}")

    print(f"\nDone{' (dry run)' if args.dry_run else ''}: {created} created, {reused} existing.")
    if needs_attention:
        print("\nNeeds your attention:")
        for line in needs_attention:
            print(f"  - {line}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
