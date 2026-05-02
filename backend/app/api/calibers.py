"""Standard caliber sizes endpoint for the UI dropdown."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.physics.calibers import STANDARD_CALIBERS_M

router = APIRouter()


class CaliberOption(BaseModel):
    diameter_m: float
    label: str


@router.get("/calibers", response_model=list[CaliberOption])
def list_calibers() -> list[CaliberOption]:
    return [
        CaliberOption(diameter_m=d, label=f"{d:g} m")
        for d in STANDARD_CALIBERS_M
    ]
