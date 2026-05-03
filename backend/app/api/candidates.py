"""Per-stage candidate generation endpoint."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.models.stage import StageEvaluation, StageInput
from app.optimizer.candidates import (
    MaxDvRequirements,
    StageRequirements,
    generate_candidates,
    generate_max_dv_candidates,
)
from app.state import get_catalog

router = APIRouter()


class CandidateRequest(BaseModel):
    payload_t: float = Field(ge=0)
    dv_required: float = Field(gt=0)
    twr_min: float = 0.0
    environment: Literal["atm", "vac", "atm_to_vac"] = "vac"
    body: str = "kerbin"
    allowed_engines: list[str] | None = None  # None = all
    allowed_tanks: list[str] | None = None
    forbid_throttle_locked: bool = False
    top_caliber_m: float = 0.0  # 0 = no caliber constraint
    is_landing: bool = False
    allow_asparagus: bool = False
    # Default: minimize wet mass, with tiny cost/parts tiebreakers.
    # Hard constraints (dV, TWR, caliber, aspect) are enforced separately.
    objective_weights: dict[str, float] = Field(
        default_factory=lambda: {"mass": 1.0, "cost": 0.001, "parts": 0.05}
    )
    top_k: int = 5


class CandidateResponse(BaseModel):
    spec: StageInput
    evaluation: StageEvaluation
    score: float


@router.post("/candidates", response_model=list[CandidateResponse])
def post_candidates(req: CandidateRequest) -> list[CandidateResponse]:
    catalog = get_catalog()
    cands = generate_candidates(
        StageRequirements(
            payload_t=req.payload_t,
            dv_required=req.dv_required,
            twr_min=req.twr_min,
            environment=req.environment,
            body=req.body,
            forbid_throttle_locked=req.forbid_throttle_locked,
            top_caliber_m=req.top_caliber_m,
            is_landing=req.is_landing,
            allow_asparagus=req.allow_asparagus,
        ),
        catalog,
        allowed_engines=set(req.allowed_engines) if req.allowed_engines is not None else None,
        allowed_tanks=set(req.allowed_tanks) if req.allowed_tanks is not None else None,
        objective_weights=req.objective_weights,
        top_k=req.top_k,
    )
    return [CandidateResponse(spec=c.spec, evaluation=c.evaluation, score=c.score) for c in cands]


# ---- Max-ΔV mode ----------------------------------------------------------
# Mirrors the spreadsheet workflow: instead of "minimize wet mass for a given
# ΔV target", this endpoint finds engine configs that MAXIMIZE achievable ΔV
# given (payload, TWR min, caliber, env, body). The user reads each candidate's
# ΔV and decides if it's enough for the mission.


class MaxDvRequest(BaseModel):
    payload_t: float = Field(ge=0)
    twr_min: float = Field(ge=0)
    environment: Literal["atm", "vac", "atm_to_vac"] = "vac"
    body: str = "kerbin"
    allowed_engines: list[str] | None = None
    allowed_tanks: list[str] | None = None
    forbid_throttle_locked: bool = False
    top_caliber_m: float = 0.0
    is_landing: bool = False
    allow_asparagus: bool = False
    dv_min: float = Field(default=0.0, ge=0)  # 0 = no floor; otherwise drop candidates below this ΔV
    top_k: int = 5


class MaxDvResponse(BaseModel):
    spec: StageInput
    evaluation: StageEvaluation
    dv_per_wet: float


@router.post("/max_dv_candidates", response_model=list[MaxDvResponse])
def post_max_dv_candidates(req: MaxDvRequest) -> list[MaxDvResponse]:
    catalog = get_catalog()
    cands = generate_max_dv_candidates(
        MaxDvRequirements(
            payload_t=req.payload_t,
            twr_min=req.twr_min,
            environment=req.environment,
            body=req.body,
            forbid_throttle_locked=req.forbid_throttle_locked,
            top_caliber_m=req.top_caliber_m,
            is_landing=req.is_landing,
            allow_asparagus=req.allow_asparagus,
            dv_min=req.dv_min,
        ),
        catalog,
        allowed_engines=set(req.allowed_engines) if req.allowed_engines is not None else None,
        allowed_tanks=set(req.allowed_tanks) if req.allowed_tanks is not None else None,
        top_k=req.top_k,
    )
    return [
        MaxDvResponse(spec=c.spec, evaluation=c.evaluation, dv_per_wet=c.dv_per_wet)
        for c in cands
    ]
