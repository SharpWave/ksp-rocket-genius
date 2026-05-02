"""Parts catalog endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.part import PartCatalog
from app.state import get_catalog, refresh_catalog

router = APIRouter()


@router.get("/parts", response_model=PartCatalog)
def get_parts() -> PartCatalog:
    try:
        return get_catalog()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/parts/refresh", response_model=PartCatalog)
def post_parts_refresh() -> PartCatalog:
    try:
        return refresh_catalog()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
