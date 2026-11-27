"""Counter Scanner management: admin photos, embeddings and the POS feed."""

import base64
import io
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

import scanner_engine
from models import Product, ScannerPhoto
from tests.conftest import ADMIN_ORIGIN, requires_database
from tests.helpers import bearer, pair_native
from tests.test_pos_auth import admin_client
from tests.test_product_archiving import add_product


pytestmark = requires_database

BASE = "/api/admin/ml"


@pytest.fixture(autouse=True)
def photo_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner_engine, "PHOTO_DIRECTORY", tmp_path / "scanner")


@pytest.fixture()
def admin(client_factory, db_session):
    client, csrf = admin_client(client_factory, db_session)
    return client, {"Origin": ADMIN_ORIGIN, "X-CSRF-Token": csrf}


@pytest.fixture()
def engine_ready():
    problem = scanner_engine.engine_problem()

    if problem:
        pytest.skip(problem)


def photo_bytes(colour=(180, 40, 40), size=(120, 80), fmt="JPEG") -> bytes:
    from PIL import Image

    image = Image.new("RGB", size, colour)
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def upload(admin, product_id, data=None, name="part.jpg", mime="image/jpeg"):
    client, headers = admin
    return client.post(
        f"{BASE}/products/{product_id}/photos",
        headers=headers,
        files={"file": (name, photo_bytes() if data is None else data, mime)},
    )


# --------------------------------------------------
# Access
# --------------------------------------------------


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", f"{BASE}/status"),
        ("get", f"{BASE}/products"),
        ("get", f"{BASE}/products/1/photos"),
        ("get", f"{BASE}/photos/1/image"),
        ("delete", f"{BASE}/photos/1"),
        ("post", f"{BASE}/reembed"),
    ],
)
def test_admin_routes_require_an_administrator(client_factory, method, path):
    client = client_factory()

    assert getattr(client, method)(path).status_code == 401


def test_pos_feed_requires_a_terminal(client_factory):
    client = client_factory()

    assert client.get("/api/inventory/scanner-references").status_code == 401


# --------------------------------------------------
# Status and listing
# --------------------------------------------------


def test_status_reports_model_and_counts(admin, db_session, engine_ready):
    client, headers = admin
    product = add_product(db_session)
    assert upload(admin, product.id).status_code == 201

    body = client.get(f"{BASE}/status", headers=headers).json()

    assert body["engine"] == {"available": True, "detail": None}
    assert body["model"]["present"] is True
    assert len(body["model"]["sha256"]) == 64
    assert body["added"] == {"photos": 1, "products": 1, "stale": 0}


def test_status_says_why_photos_cannot_be_added(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setattr(scanner_engine, "engine_problem", lambda: "No model here.")

    body = client.get(f"{BASE}/status", headers=headers).json()

    assert body["engine"] == {"available": False, "detail": "No model here."}


def test_product_list_counts_photos_and_skips_archived(admin, db_session, engine_ready, monkeypatch):
    client, headers = admin
    first = add_product(db_session, name="Air filter", sku="AF-1")
    second = add_product(db_session, name="Brake pad", sku="BP-1")
    gone = add_product(db_session, name="Old part", sku="OP-1")
    gone.archived_at = datetime.now(timezone.utc)
    db_session.commit()

    monkeypatch.setattr(
        scanner_engine, "baseline_counts", lambda: __import__("collections").Counter({first.id: 7})
    )
    assert upload(admin, first.id).status_code == 201
    assert upload(admin, first.id).status_code == 201

    items = client.get(f"{BASE}/products", headers=headers).json()["items"]
    by_name = {item["name"]: item for item in items}

    assert "Old part" not in by_name
    assert by_name["Air filter"]["baseline_photos"] == 7
    assert by_name["Air filter"]["added_photos"] == 2
    assert by_name["Brake pad"]["baseline_photos"] == 0
    assert by_name["Brake pad"]["added_photos"] == 0
    assert [item["name"] for item in items] == ["Air filter", "Brake pad"]
    assert second.id == by_name["Brake pad"]["id"]


# --------------------------------------------------
# Adding and removing photos
# --------------------------------------------------


def test_add_photo_stores_file_and_unit_vector(admin, db_session, engine_ready):
    product = add_product(db_session)

    response = upload(admin, product.id)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["product_id"] == product.id
    assert body["created_by"] == "admin"
    assert body["stale"] is False

    row = db_session.get(ScannerPhoto, body["id"])
    assert (scanner_engine.PHOTO_DIRECTORY / row.filename).is_file()
    assert row.filename.endswith(".jpg")

    import numpy as np

    vector = np.frombuffer(row.embedding, dtype=np.float32)
    assert vector.shape[0] == (scanner_engine.baseline_metadata() or {}).get("dim", vector.shape[0])
    assert abs(float(np.linalg.norm(vector)) - 1.0) < 1e-3
    assert row.model_sha256 == scanner_engine.model_sha256()


def test_similar_photos_embed_closer_than_different_ones(engine_ready):
    import numpy as np

    def vec(data):
        return np.frombuffer(scanner_engine.embed(data)[0], dtype=np.float32)

    red = vec(photo_bytes((200, 30, 30)))
    red_again = vec(photo_bytes((205, 35, 30)))
    blue = vec(photo_bytes((20, 30, 210), size=(60, 160)))

    assert float(red @ red_again) > float(red @ blue)


def test_png_and_webp_are_accepted(admin, db_session, engine_ready):
    product = add_product(db_session)

    assert upload(admin, product.id, photo_bytes(fmt="PNG"), "a.png", "image/png").status_code == 201
    webp = upload(admin, product.id, photo_bytes(fmt="WEBP"), "a.webp", "image/webp")
    assert webp.status_code == 201


@pytest.mark.parametrize(
    "data,expected",
    [
        (b"", 400),
        (b"GIF89a....", 415),
        (b"not an image at all", 415),
        (b"\xff\xd8\xff" + b"garbage" * 10, 422),
    ],
)
def test_bad_uploads_are_rejected(admin, db_session, engine_ready, data, expected):
    product = add_product(db_session)

    assert upload(admin, product.id, data).status_code == expected
    assert db_session.scalars(select(ScannerPhoto)).all() == []


def test_oversized_upload_is_rejected(admin, db_session, engine_ready):
    product = add_product(db_session)
    data = b"\xff\xd8\xff" + b"0" * (scanner_engine.MAX_PHOTO_BYTES + 1)

    assert upload(admin, product.id, data).status_code == 413


def test_unknown_and_archived_products(admin, db_session, engine_ready):
    assert upload(admin, 9999).status_code == 404

    product = add_product(db_session)
    product.archived_at = datetime.now(timezone.utc)
    db_session.commit()

    assert upload(admin, product.id).status_code == 409


def test_per_product_limit(admin, db_session, engine_ready, monkeypatch):
    monkeypatch.setattr(scanner_engine, "PHOTOS_PER_PRODUCT", 2)
    product = add_product(db_session)

    assert upload(admin, product.id).status_code == 201
    assert upload(admin, product.id).status_code == 201
    assert upload(admin, product.id).status_code == 409


def test_upload_needs_the_engine(admin, db_session, monkeypatch):
    product = add_product(db_session)
    monkeypatch.setattr(scanner_engine, "engine_problem", lambda: "Libraries missing.")

    response = upload(admin, product.id)

    assert response.status_code == 503
    assert "Libraries missing." in response.text
    assert db_session.scalars(select(ScannerPhoto)).all() == []


def test_list_view_and_delete(admin, db_session, engine_ready):
    client, headers = admin
    product = add_product(db_session)
    first = upload(admin, product.id).json()
    second = upload(admin, product.id, photo_bytes((10, 200, 10))).json()

    listed = client.get(f"{BASE}/products/{product.id}/photos", headers=headers).json()["items"]
    assert [item["id"] for item in listed] == [second["id"], first["id"]]

    image = client.get(f"{BASE}/photos/{first['id']}/image", headers=headers)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert image.content[:3] == b"\xff\xd8\xff"

    filename = db_session.get(ScannerPhoto, first["id"]).filename
    path = scanner_engine.PHOTO_DIRECTORY / filename
    assert path.is_file()

    assert client.delete(f"{BASE}/photos/{first['id']}", headers=headers).status_code == 204
    assert not path.exists()
    assert client.get(f"{BASE}/photos/{first['id']}/image", headers=headers).status_code == 404
    assert client.delete(f"{BASE}/photos/{first['id']}", headers=headers).status_code == 404


def test_deleting_a_product_removes_its_photo_rows(admin, db_session, engine_ready):
    product = add_product(db_session)
    upload(admin, product.id)

    db_session.delete(db_session.get(Product, product.id))
    db_session.commit()

    assert db_session.scalars(select(ScannerPhoto)).all() == []


# --------------------------------------------------
# POS feed and re-embedding
# --------------------------------------------------


def terminal_headers(client_factory, db_session):
    client = client_factory()
    token = pair_native(client, db_session)["session_token"]
    return client, bearer(token)


def test_pos_feed_returns_added_vectors(client_factory, admin, db_session, engine_ready):
    product = add_product(db_session)
    other = add_product(db_session, name="Spark plug", sku="SP-1")
    upload(admin, product.id)
    upload(admin, other.id, photo_bytes((10, 200, 10)))

    pos, headers = terminal_headers(client_factory, db_session)
    body = pos.get("/api/inventory/scanner-references", headers=headers).json()

    assert body["products"] == [product.id, other.id]
    assert body["modelSha256"] == scanner_engine.model_sha256()

    import numpy as np

    vectors = np.frombuffer(base64.b64decode(body["vectors"]), dtype=np.float32)
    dimension = len(vectors) // len(body["products"])
    assert dimension * len(body["products"]) == len(vectors)
    assert dimension == (scanner_engine.baseline_metadata() or {}).get("dim", dimension)


def test_pos_feed_is_empty_without_photos(client_factory, db_session):
    pos, headers = terminal_headers(client_factory, db_session)
    body = pos.get("/api/inventory/scanner-references", headers=headers).json()

    assert body["products"] == []
    assert body["vectors"] == ""


def test_photos_from_another_model_are_held_back_until_reembedded(
    client_factory, admin, db_session, engine_ready
):
    client, headers = admin
    product = add_product(db_session)
    photo_id = upload(admin, product.id).json()["id"]

    row = db_session.get(ScannerPhoto, photo_id)
    row.model_sha256 = "0" * 64
    row.embedding = bytes(len(row.embedding))
    db_session.commit()

    status = client.get(f"{BASE}/status", headers=headers).json()
    assert status["added"]["stale"] == 1
    listed = client.get(f"{BASE}/products/{product.id}/photos", headers=headers).json()["items"]
    assert listed[0]["stale"] is True

    pos, pos_headers = terminal_headers(client_factory, db_session)
    assert pos.get("/api/inventory/scanner-references", headers=pos_headers).json()["products"] == []

    result = client.post(f"{BASE}/reembed", headers=headers)
    assert result.status_code == 200
    assert result.json() == {"reembedded": 1, "failed": 0}

    db_session.expire_all()
    row = db_session.get(ScannerPhoto, photo_id)
    assert row.model_sha256 == scanner_engine.model_sha256()
    assert any(row.embedding)
    assert pos.get("/api/inventory/scanner-references", headers=pos_headers).json()["products"] == [
        product.id
    ]


def test_reembed_counts_missing_files_as_failed(client_factory, admin, db_session, engine_ready):
    client, headers = admin
    product = add_product(db_session)
    photo_id = upload(admin, product.id).json()["id"]

    row = db_session.get(ScannerPhoto, photo_id)
    row.model_sha256 = "1" * 64
    db_session.commit()
    (scanner_engine.PHOTO_DIRECTORY / row.filename).unlink()

    assert client.post(f"{BASE}/reembed", headers=headers).json() == {"reembedded": 0, "failed": 1}
