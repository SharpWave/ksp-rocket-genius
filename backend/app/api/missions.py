"""Mission template endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.missions.stock_dv import LEGS, TEMPLATES, template_by_id
from app.models.mission import Leg, MissionTemplate

router = APIRouter()


@router.get("/missions/templates", response_model=list[MissionTemplate])
def list_templates() -> list[MissionTemplate]:
    return TEMPLATES


@router.get("/missions/templates/{template_id}", response_model=MissionTemplate)
def get_template(template_id: str) -> MissionTemplate:
    t = template_by_id(template_id)
    if t is None:
        raise HTTPException(status_code=404, detail=f"No template '{template_id}'")
    return t


@router.get("/missions/legs", response_model=list[Leg])
def list_legs() -> list[Leg]:
    """All atomic legs the user can pick from when building a mission free-form."""
    return list(LEGS.values())
