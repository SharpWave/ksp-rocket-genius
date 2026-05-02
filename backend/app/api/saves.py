"""Save-file unlocked-parts endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.ksp.install_locator import find_install
from app.ksp.saves import list_saves, load_unlocked_parts
from app.state import get_catalog

router = APIRouter()


class SaveSummary(BaseModel):
    name: str


class UnlockedParts(BaseModel):
    save_name: str
    sandbox: bool                     # True if save has no R&D scenario
    engine_part_ids: list[str]        # restricted to parts present in catalog
    tank_part_ids: list[str]
    raw_unlocked: list[str]           # everything the save listed (for debug)


def _install() -> Path:
    inst = find_install()
    if inst is None:
        raise HTTPException(status_code=404, detail="No KSP install found")
    return inst


@router.get("/saves", response_model=list[SaveSummary])
def get_saves() -> list[SaveSummary]:
    return [SaveSummary(name=n) for n in list_saves(_install())]


@router.get("/saves/{save_name}/unlocked", response_model=UnlockedParts)
def get_unlocked(save_name: str) -> UnlockedParts:
    inst = _install()
    try:
        parts = load_unlocked_parts(inst, save_name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    catalog = get_catalog()
    if parts is None:
        return UnlockedParts(
            save_name=save_name,
            sandbox=True,
            engine_part_ids=[e.part_id for e in catalog.engines],
            tank_part_ids=[t.part_id for t in catalog.tanks],
            raw_unlocked=[],
        )
    eng = sorted(e.part_id for e in catalog.engines if e.part_id in parts)
    tank = sorted(t.part_id for t in catalog.tanks if t.part_id in parts)
    return UnlockedParts(
        save_name=save_name,
        sandbox=False,
        engine_part_ids=eng,
        tank_part_ids=tank,
        raw_unlocked=sorted(parts),
    )
