"""Stage and rocket models for the designer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Environment = Literal["atm", "vac", "atm_to_vac"]


EngineLayout = Literal[
    "bottom_node",   # one engine bolted to the bottom node of the stack
    "cluster_mount", # 2+ engines mounted on a stack node (use an engine plate)
    "radial_strut",  # 2+ engines surface-attached to the stack via struts/cubics
]


class EngineGroup(BaseModel):
    """N copies of one engine, optionally with a selected multi-mode mode."""

    engine_part_id: str
    mode_id: str | None = None  # None means "use the first/only mode"
    count: int = Field(ge=1)
    # How the engines are physically mounted. Auto-derived from count and
    # engine.surface_attachable when not explicitly set.
    layout: EngineLayout = "bottom_node"


class TankGroup(BaseModel):
    """N copies of one tank."""

    tank_part_id: str
    count: int = Field(ge=1)


class BoosterPair(BaseModel):
    """One radial booster pair attached to the central stage.

    Each `pair_count` represents two identical boosters mounted symmetrically
    on either side of the central stack. Each booster is one engine
    (`engine_part_id`) plus its own tank stack (`tanks`). All pairs in a
    stage are identical.

    When `asparagus` is True, all engines (center + every booster) fire
    from t=0, and outer pairs feed center via crossfeed: pair K's tanks
    supply pair K's engines plus all inner-pair engines plus the center
    engine. Pair K is jettisoned when its tanks empty, then pair K-1
    becomes the active fuel source, and so on. After the last pair drops
    the center stage burns its own fuel alone.
    """

    engine_part_id: str
    mode_id: str | None = None
    tanks: list[TankGroup] = Field(default_factory=list)
    pair_count: int = Field(ge=1)        # number of *pairs* (2 boosters each)
    asparagus: bool = True               # default v1: asparagus crossfeed


class StageInput(BaseModel):
    """A user-built stage spec the analyzer evaluates."""

    name: str = "Stage"
    engines: list[EngineGroup]
    tanks: list[TankGroup] = Field(default_factory=list)
    boosters: list[BoosterPair] = Field(default_factory=list)
    payload_t: float = Field(ge=0)
    environment: Environment = "vac"
    body: str = "kerbin"
    twr_min: float = 0.0


class StackElementKind(BaseModel):
    """One labeled element of the stack (rendered top→bottom in the UI)."""

    kind: Literal["payload", "tank", "adapter", "engine"]
    title: str
    count: int
    part_id: str | None = None     # None for payload
    diameter_m: float = 0.0
    length_m: float = 0.0


class StageEvaluation(BaseModel):
    """Computed stats for a stage."""

    name: str
    payload_t: float
    dry_mass_t: float        # engines (with SRB built-in fuel) + tanks dry
    wet_mass_t: float        # dry + tank fuel + payload
    fuel_mass_t: float       # usable fuel (LF+Ox in tanks, or SRB built-in)
    total_thrust_kn: float
    isp_eff_s: float         # thrust-weighted at the stage's environment
    dv_m_s: float
    twr_at_ignition: float
    twr_at_burnout: float
    burn_time_s: float
    cost: float
    # Phase 4: dimensional stats
    length_m: float = 0.0           # total stack length (engine + all tanks)
    top_diameter_m: float = 0.0     # diameter at the top attach point
    bottom_diameter_m: float = 0.0  # diameter at the engine's outflow
    aspect_ratio: float = 0.0       # length / max(top, bottom) diameter
    stack: list[StackElementKind] = Field(default_factory=list)  # top→bottom
    warnings: list[str] = Field(default_factory=list)
