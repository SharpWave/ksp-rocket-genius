"""Per-stage candidate generation endpoint."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.models.stage import StageEvaluation, StageInput
from app.optimizer.candidates import StageRequirements, generate_candidates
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
