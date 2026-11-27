"""
Counter Scanner management.

Administrator console (/api/admin/ml/...): see which products the scanner
knows, add or remove reference photos, and re-embed photos after a model
change. Added photos are embedded here with the scanner's own model file
(scanner_engine.py) and stored with their vectors in ``scanner_photos``.

POS terminals (/api/inventory/scanner-references): the scanner worker loads
these extra vectors next to the built-in ones from the web build.
"""

import base64
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import scanner_engine
from admin_inventory_routes import require_admin_actor
from database import get_db
from models import Product, ScannerPhoto
from terminal_routes import require_admin_or_terminal


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/ml", tags=["Admin machine learning"])
pos_router = APIRouter(prefix="/api/inventory", tags=["Counter Scanner"])


# --------------------------------------------------
# Response models
# --------------------------------------------------


class EngineStatus(BaseModel):
    available: bool
    detail: str | None


class ModelStatus(BaseModel):
    present: bool
    sha256: str | None
    size_bytes: int | None
    backbone: str | None
    input_size: int | None
    dimension: int | None
    min_score: float | None


class BaselineStatus(BaseModel):
    photos: int
    products: int


class AddedStatus(BaseModel):
    photos: int
    products: int
    stale: int


class ScannerStatus(BaseModel):
    engine: EngineStatus
    model: ModelStatus
    baseline: BaselineStatus
    added: AddedStatus


class ScannerProduct(BaseModel):
    id: int
    name: str
    sku: str | None
    category: str
    has_image: bool
    baseline_photos: int
    added_photos: int


class ScannerProductList(BaseModel):
    items: list[ScannerProduct]


class ScannerPhotoItem(BaseModel):
    id: int
    product_id: int
    created_at: str
    created_by: str | None
    stale: bool


class ScannerPhotoList(BaseModel):
    items: list[ScannerPhotoItem]


class ReembedResult(BaseModel):
    reembedded: int
    failed: int


# --------------------------------------------------
# Helpers
# --------------------------------------------------


def _photo_item(photo: ScannerPhoto, current_sha: str | None) -> ScannerPhotoItem:
    return ScannerPhotoItem(
        id=photo.id,
        product_id=photo.product_id,
        created_at=photo.created_at.isoformat(),
        created_by=photo.created_by,
        stale=photo.model_sha256 != current_sha,
    )


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)

    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")

    return product


# --------------------------------------------------
# Status and product list
# --------------------------------------------------


@router.get("/status", response_model=ScannerStatus)
def scanner_status(
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> ScannerStatus:
    sha = scanner_engine.model_sha256()
    meta = scanner_engine.baseline_metadata() or {}
    baseline = scanner_engine.baseline_counts()
    problem = scanner_engine.engine_problem()

    path = scanner_engine.model_path()
    size = path.stat().st_size if path.is_file() else None

    added_photos, added_products = db.execute(
        select(func.count(ScannerPhoto.id), func.count(func.distinct(ScannerPhoto.product_id)))
    ).one()

    stale = 0

    if sha is not None:
        stale = db.scalar(
            select(func.count(ScannerPhoto.id)).where(ScannerPhoto.model_sha256 != sha)
        ) or 0
    else:
        stale = added_photos

    return ScannerStatus(
        engine=EngineStatus(available=problem is None, detail=problem),
        model=ModelStatus(
            present=sha is not None,
            sha256=sha,
            size_bytes=size,
            backbone=meta.get("backbone"),
            input_size=meta.get("size"),
            dimension=meta.get("dim"),
            min_score=meta.get("minScore"),
        ),
        baseline=BaselineStatus(photos=sum(baseline.values()), products=len(baseline)),
        added=AddedStatus(photos=added_photos, products=added_products, stale=stale),
    )


@router.get("/products", response_model=ScannerProductList)
def scanner_products(
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> ScannerProductList:
    baseline = scanner_engine.baseline_counts()
    added = dict(
        db.execute(
            select(ScannerPhoto.product_id, func.count(ScannerPhoto.id)).group_by(
                ScannerPhoto.product_id
            )
        ).all()
    )

    products = db.scalars(
        select(Product).where(Product.archived_at.is_(None)).order_by(func.lower(Product.name))
    ).all()

    return ScannerProductList(
        items=[
            ScannerProduct(
                id=product.id,
                name=product.name,
                sku=product.sku,
                category=product.category,
                has_image=bool(product.image_path),
                baseline_photos=baseline.get(product.id, 0),
                added_photos=added.get(product.id, 0),
            )
            for product in products
        ]
    )


# --------------------------------------------------
# Photos
# --------------------------------------------------


@router.get("/products/{product_id}/photos", response_model=ScannerPhotoList)
def list_photos(
    product_id: int,
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> ScannerPhotoList:
    _get_product(db, product_id)
    sha = scanner_engine.model_sha256()

    photos = db.scalars(
        select(ScannerPhoto)
        .where(ScannerPhoto.product_id == product_id)
        .order_by(ScannerPhoto.id.desc())
    ).all()

    return ScannerPhotoList(items=[_photo_item(photo, sha) for photo in photos])


@router.post(
    "/products/{product_id}/photos",
    response_model=ScannerPhotoItem,
    status_code=status.HTTP_201_CREATED,
)
async def add_photo(
    product_id: int,
    file: UploadFile = File(...),
    admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> ScannerPhotoItem:
    product = _get_product(db, product_id)

    if product.archived_at is not None:
        await file.close()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"'{product.name}' is archived. Restore it before adding photos.",
        )

    try:
        data = await file.read(scanner_engine.MAX_PHOTO_BYTES + 1)
    finally:
        await file.close()

    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The uploaded photo is empty.")

    if len(data) > scanner_engine.MAX_PHOTO_BYTES:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "A photo must be 5 MiB or smaller."
        )

    detected = scanner_engine.detect_format(data)

    if detected is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Only JPEG, PNG and WebP photos are supported.",
        )

    existing = db.scalar(
        select(func.count(ScannerPhoto.id)).where(ScannerPhoto.product_id == product_id)
    ) or 0

    if existing >= scanner_engine.PHOTOS_PER_PRODUCT:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A product can have at most {scanner_engine.PHOTOS_PER_PRODUCT} added photos.",
        )

    problem = scanner_engine.engine_problem()

    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)

    try:
        vector, sha = await run_in_threadpool(scanner_engine.embed, data)
    except scanner_engine.ScannerEngineError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    extension, _media = detected
    filename = f"{uuid4().hex}{extension}"
    path = scanner_engine.PHOTO_DIRECTORY / filename

    try:
        scanner_engine.PHOTO_DIRECTORY.mkdir(parents=True, exist_ok=True)

        with path.open("xb") as handle:
            handle.write(data)
    except OSError as exc:
        logger.exception("Could not store scanner photo.")
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "The photo could not be stored."
        ) from exc

    photo = ScannerPhoto(
        product_id=product_id,
        filename=filename,
        embedding=vector,
        model_sha256=sha,
        created_by=getattr(admin, "username", None),
    )

    try:
        db.add(photo)
        db.commit()
        db.refresh(photo)
    except SQLAlchemyError as exc:
        db.rollback()
        path.unlink(missing_ok=True)
        logger.exception("Could not save scanner photo.")
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "The photo could not be saved."
        ) from exc

    return _photo_item(photo, scanner_engine.model_sha256())


@router.delete("/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_photo(
    photo_id: int,
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> None:
    photo = db.get(ScannerPhoto, photo_id)

    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Photo not found.")

    filename = photo.filename

    try:
        db.delete(photo)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Could not delete scanner photo.")
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "The photo could not be deleted."
        ) from exc

    try:
        scanner_engine.resolve_photo(filename).unlink(missing_ok=True)
    except (OSError, scanner_engine.ScannerEngineError):
        logger.exception("Scanner photo file could not be removed.")


@router.get("/photos/{photo_id}/image")
def photo_image(
    photo_id: int,
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> FileResponse:
    photo = db.get(ScannerPhoto, photo_id)

    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Photo not found.")

    try:
        path = scanner_engine.resolve_photo(photo.filename)
    except scanner_engine.ScannerEngineError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(exc)) from exc

    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The photo file is missing.")

    detected = scanner_engine.detect_format(path.read_bytes()[:16])
    media_type = detected[1] if detected else "application/octet-stream"

    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/reembed", response_model=ReembedResult)
async def reembed(
    _admin: object = Depends(require_admin_actor),
    db: Session = Depends(get_db),
) -> ReembedResult:
    """Re-embed photos whose vector came from a different model file."""

    problem = scanner_engine.engine_problem()

    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)

    sha = scanner_engine.model_sha256()
    stale = db.scalars(select(ScannerPhoto).where(ScannerPhoto.model_sha256 != sha)).all()
    done = failed = 0

    for photo in stale:
        try:
            path = scanner_engine.resolve_photo(photo.filename)
            vector, new_sha = await run_in_threadpool(scanner_engine.embed, path.read_bytes())
            photo.embedding = vector
            photo.model_sha256 = new_sha
            done += 1
        except (OSError, scanner_engine.ScannerEngineError):
            logger.warning("Could not re-embed scanner photo %s.", photo.id)
            failed += 1

    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Could not save re-embedded photos.")
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "The new vectors could not be saved."
        ) from exc

    return ReembedResult(reembedded=done, failed=failed)


# --------------------------------------------------
# POS: extra reference vectors for the scanner worker
# --------------------------------------------------


@pos_router.get("/scanner-references")
def scanner_references(
    _authorized: object = Depends(require_admin_or_terminal),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """
    Vectors of admin-added photos made by the model file currently deployed.
    Photos embedded by a different model are left out until re-embedded.
    """

    sha = scanner_engine.model_sha256()
    products: list[int] = []
    blob = bytearray()

    if sha is not None:
        rows = db.execute(
            select(ScannerPhoto.product_id, ScannerPhoto.embedding)
            .where(ScannerPhoto.model_sha256 == sha)
            .order_by(ScannerPhoto.id)
        ).all()

        for product_id, embedding in rows:
            products.append(product_id)
            blob += embedding

    dimension = (scanner_engine.baseline_metadata() or {}).get("dim")

    return JSONResponse(
        {
            "modelSha256": sha,
            "dim": dimension,
            "products": products,
            "vectors": base64.b64encode(bytes(blob)).decode("ascii"),
        },
        headers={"Cache-Control": "no-store"},
    )
