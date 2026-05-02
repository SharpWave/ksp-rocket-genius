"""Design / evaluate endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.stage import StageEvaluation, StageInput
from app.physics.stage_eval import evaluate_stage
from app.state import get_catalog

router = APIRouter()


@router.post("/evaluate", response_model=StageEvaluation)
def post_evaluate(spec: StageInput) -> StageEvaluation:
    try:
        return evaluate_stage(spec, get_catalog())
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
