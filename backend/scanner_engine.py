"""
Counter Scanner model access for the backend.

The scanner model (model.onnx) normally runs in the cashier's browser. The
backend uses the same file to embed photos that an administrator adds, so
the new reference vectors are comparable with the built-in ones.

The recipe MUST match ml/kinesis_ml/export.py (``preprocess``) and
public/counter-scanner/worker.js (``toTensor``): pad to a square on a grey
canvas, resize, scale to 0-1, normalise with mean/std, channels first.

numpy, Pillow and onnxruntime are optional (backend/requirements-scanner.txt).
Without them the console still lists photos but cannot add new ones.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
from collections import Counter
from pathlib import Path

from config_paths import BACKEND_DIRECTORY, path_settings, resolve_data_path


SCANNER_DIRECTORY = resolve_data_path(
    path_settings.scanner_directory,
    str(BACKEND_DIRECTORY.parent / "public" / "counter-scanner"),
)

PHOTO_DIRECTORY = resolve_data_path(
    path_settings.scanner_photo_directory,
    "uploads/scanner",
)

MODEL_FILE = "model.onnx"
REFERENCES_FILE = "references.json"

MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 50_000_000
PHOTOS_PER_PRODUCT = 50

# The values export.py writes; used only if references.json lacks them.
DEFAULT_SETTINGS = {
    "size": 336,
    "padColour": [124, 116, 104],
    "mean": [0.485, 0.456, 0.406],
    "std": [0.229, 0.224, 0.225],
}

PHOTO_FORMATS = {
    b"\xff\xd8\xff": (".jpg", "image/jpeg"),
    b"\x89PNG\r\n\x1a\n": (".png", "image/png"),
    b"RIFF": (".webp", "image/webp"),
}


class ScannerEngineError(RuntimeError):
    """The model cannot be used; the message is safe to show to an admin."""


_lock = threading.Lock()
_session = None
_session_key: tuple | None = None
_hash_cache: tuple[tuple[int, int], str] | None = None
_meta_cache: tuple[tuple[int, int], dict] | None = None


def _stat_key(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None

    return (stat.st_mtime_ns, stat.st_size)


def model_path() -> Path:
    return SCANNER_DIRECTORY / MODEL_FILE


def model_sha256() -> str | None:
    """SHA-256 of model.onnx, cached until the file changes."""

    global _hash_cache

    path = model_path()
    key = _stat_key(path)

    if key is None:
        return None

    cached = _hash_cache

    if cached and cached[0] == key:
        return cached[1]

    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)

    _hash_cache = (key, digest.hexdigest())
    return _hash_cache[1]


def baseline_metadata() -> dict | None:
    """references.json of the built-in references, or None if it is absent."""

    global _meta_cache

    path = SCANNER_DIRECTORY / REFERENCES_FILE
    key = _stat_key(path)

    if key is None:
        return None

    cached = _meta_cache

    if cached and cached[0] == key:
        return cached[1]

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    _meta_cache = (key, data)
    return data


def baseline_counts() -> Counter:
    """Built-in reference photos per product id."""

    meta = baseline_metadata() or {}
    return Counter(int(p) for p in meta.get("products", []) if isinstance(p, int))


def settings() -> dict:
    meta = baseline_metadata() or {}
    return {key: meta.get(key, default) for key, default in DEFAULT_SETTINGS.items()}


def engine_problem() -> str | None:
    """Why photos cannot be embedded right now, or None when they can."""

    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as exc:
        return (
            f"The scanner libraries are not installed ({exc.name}). "
            "Install backend/requirements-scanner.txt and restart the backend."
        )

    if not model_path().is_file():
        return f"The scanner model was not found at {model_path()}."

    return None


def detect_format(data: bytes) -> tuple[str, str] | None:
    for signature, result in PHOTO_FORMATS.items():
        if data.startswith(signature):
            if signature == b"RIFF" and data[8:12] != b"WEBP":
                continue

            return result

    return None


def _load_session():
    global _session, _session_key

    problem = engine_problem()

    if problem:
        raise ScannerEngineError(problem)

    import onnxruntime as ort

    key = _stat_key(model_path())

    with _lock:
        if _session is None or _session_key != key:
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            _session = ort.InferenceSession(
                str(model_path()),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            _session_key = key

        return _session


def _preprocess(data: bytes):
    import numpy as np
    from PIL import Image, ImageOps

    config = settings()
    size = int(config["size"])

    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width * opened.height > MAX_PHOTO_PIXELS:
                raise ScannerEngineError("That photo has too many pixels.")

            image = ImageOps.exif_transpose(opened).convert("RGB")
    except ScannerEngineError:
        raise
    except Exception as exc:
        raise ScannerEngineError("That file could not be read as a photo.") from exc

    side = max(image.size)
    canvas = Image.new("RGB", (side, side), tuple(config["padColour"]))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    canvas = canvas.resize((size, size), Image.BICUBIC)

    array = np.asarray(canvas, dtype=np.float32) / 255.0
    array = (array - np.array(config["mean"], dtype=np.float32)) / np.array(
        config["std"], dtype=np.float32
    )

    return array.transpose(2, 0, 1)[None].astype(np.float32)


def embed(data: bytes) -> tuple[bytes, str]:
    """
    Embed one photo. Returns (float32 vector bytes, model sha-256).

    The sha is read before and after the run so a model swapped mid-way is
    never recorded against the wrong embedding.
    """

    import numpy as np

    sha = model_sha256()
    session = _load_session()
    pixels = _preprocess(data)

    output = session.run(None, {session.get_inputs()[0].name: pixels})[0][0]
    vector = np.asarray(output, dtype=np.float32)

    if not np.isfinite(vector).all():
        raise ScannerEngineError("The model returned an invalid result.")

    # The model already normalises; do it again so stored vectors are unit
    # length even if an unnormalised model is ever dropped in.
    norm = float(np.linalg.norm(vector))

    if norm > 0:
        vector = vector / norm

    if sha is None or model_sha256() != sha:
        raise ScannerEngineError("The scanner model changed while embedding; try again.")

    dimension = (baseline_metadata() or {}).get("dim")

    if isinstance(dimension, int) and vector.shape[0] != dimension:
        raise ScannerEngineError(
            f"The model produced {vector.shape[0]} numbers but the scanner expects {dimension}."
        )

    return vector.tobytes(), sha


def resolve_photo(filename: str) -> Path:
    root = PHOTO_DIRECTORY.resolve()
    candidate = (root / filename).resolve()

    if not candidate.is_relative_to(root):
        raise ScannerEngineError("The stored photo path is invalid.")

    return candidate
