"""Engine sweep endpoint — top-3 per configuration class.

Replaces the spreadsheet's per-engine TWR-pinned efficiency calc with an
HTTP API. Returns up to 3 best engines per class, sorted by efficiency.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.optimizer.engine_classes import EngineClass
from app.physics.engine_sweep import EngineEfficiency, HybridEfficiency, class_sweep, hybrid_sweep
from app.state import get_catalog

router = APIRouter()


class EngineEfficiencyDTO(BaseModel):
    engine_part_id: str
    engine_title: str
    count: int
    eff: float
    dv: float
    fuel_wet_t: float
    tank_dry_t: float
    thrust_kn: float
    isp_s: float
    twr_kerbin_init: float
    twr_body_init: float | None
    body: str | None
    binding: Literal["kerbin", "body"]

    @classmethod
    def from_dataclass(cls, r: EngineEfficiency) -> "EngineEfficiencyDTO":
        return cls(
            engine_part_id=r.engine_part_id,
            engine_title=r.engine_title,
            count=r.count,
            eff=r.eff,
            dv=r.dv,
            fuel_wet_t=r.fuel_wet_t,
            tank_dry_t=r.tank_dry_t,
            thrust_kn=r.thrust_kn,
            isp_s=r.isp_s,
            twr_kerbin_init=r.twr_kerbin_init,
            twr_body_init=r.twr_body_init,
            body=r.body,
            binding=r.binding,
        )


class EngineSweepRequest(BaseModel):
    payload_t: float = Field(ge=0)
    twr_kerbin: float = Field(gt=0)
    twr_body: float | None = Field(default=None, ge=0)
    body: str = "kerbin"
    sweep_mode: Literal["vac_only", "atm_vac"] = "vac_only"
    plate_mass_t: float = Field(default=0.0, ge=0)
    plate_max_mounts: int = Field(default=1, ge=1)
    allowed_engines: list[str] | None = None
    top_k: int = Field(default=3, ge=1, le=10)


class HybridEfficiencyDTO(BaseModel):
    center_engine_part_id: str
    center_engine_title: str
    center_count: int
    radial_engine_part_id: str
    radial_engine_title: str
    radial_count: int
    eff: float
    dv: float
    fuel_wet_t: float
    tank_dry_t: float
    thrust_kn: float
    isp_eff_s: float
    twr_kerbin_init: float
    twr_body_init: float | None
    body: str | None
    binding: Literal["kerbin", "body"]

    @classmethod
    def from_dataclass(cls, r: HybridEfficiency) -> "HybridEfficiencyDTO":
        return cls(
            center_engine_part_id=r.center_engine_part_id,
            center_engine_title=r.center_engine_title,
            center_count=r.center_count,
            radial_engine_part_id=r.radial_engine_part_id,
            radial_engine_title=r.radial_engine_title,
            radial_count=r.radial_count,
            eff=r.eff,
            dv=r.dv,
            fuel_wet_t=r.fuel_wet_t,
            tank_dry_t=r.tank_dry_t,
            thrust_kn=r.thrust_kn,
            isp_eff_s=r.isp_eff_s,
            twr_kerbin_init=r.twr_kerbin_init,
            twr_body_init=r.twr_body_init,
            body=r.body,
            binding=r.binding,
        )


class EngineSweepResponse(BaseModel):
    center_single: list[EngineEfficiencyDTO]
    center_multi: list[EngineEfficiencyDTO]
    radial_only: list[EngineEfficiencyDTO]
    hybrid: list[HybridEfficiencyDTO]


@router.post("/engine_sweep", response_model=EngineSweepResponse)
def post_engine_sweep(req: EngineSweepRequest) -> EngineSweepResponse:
    catalog = get_catalog()
    allowed = set(req.allowed_engines) if req.allowed_engines is not None else None

    def sweep(cls: EngineClass) -> list[EngineEfficiencyDTO]:
        rows = class_sweep(
            catalog,
            cls,
            payload_t=req.payload_t,
            twr_kerbin=req.twr_kerbin,
            sweep=req.sweep_mode,
            plate_mass_t=req.plate_mass_t,
            plate_max_mounts=req.plate_max_mounts,
            allowed_engines=allowed,
            top_k=req.top_k,
            twr_body=req.twr_body,
            body=req.body,
        )
        return [EngineEfficiencyDTO.from_dataclass(r) for r in rows]

    hybrid_rows = hybrid_sweep(
        catalog,
        payload_t=req.payload_t,
        twr_kerbin=req.twr_kerbin,
        sweep=req.sweep_mode,
        plate_mass_t=req.plate_mass_t,
        plate_max_mounts=req.plate_max_mounts,
        allowed_engines=allowed,
        top_k=req.top_k,
        twr_body=req.twr_body,
        body=req.body,
    )

    return EngineSweepResponse(
        center_single=sweep(EngineClass.CENTER_SINGLE),
        center_multi=sweep(EngineClass.CENTER_MULTI),
        radial_only=sweep(EngineClass.RADIAL_ONLY),
        hybrid=[HybridEfficiencyDTO.from_dataclass(r) for r in hybrid_rows],
    )
