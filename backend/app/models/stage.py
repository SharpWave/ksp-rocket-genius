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
    """One symmetric radial booster group attached to the central stage.

    Each "pair" actually represents `group_size` identical boosters mounted
    in symmetric rotation around the central stack — `group_size=2` is the
    classic asparagus pair, `group_size=3` a trio (KSP 3-fold symmetry),
    and so on. `pair_count` then says how many such groups stack inside
    each other (one inside the next), each dropping in turn.

    Each booster is one engine (`engine_part_id`) plus its own tank stack.
    All booster instances in this BoosterPair are identical.

    When `asparagus` is True, all engines (center + every booster) fire
    from t=0, and outer groups feed center via crossfeed: group K's tanks
    supply group K's engines plus all inner-group engines plus the center
    engine. Group K is jettisoned when its tanks empty, then group K-1
    becomes the active fuel source, and so on. After the last group drops
    the center stage burns its own fuel alone.
    """

    engine_part_id: str
    mode_id: str | None = None
    tanks: list[TankGroup] = Field(default_factory=list)
    pair_count: int = Field(ge=1)        # number of groups (each `group_size` boosters)
    group_size: int = Field(default=2, ge=2)  # boosters per group; 2=pair, 3=trio, etc.
    asparagus: bool = True               # default v1: asparagus crossfeed

    # Optional: each booster sub-stack can itself carry a radial cluster of
    # smaller surface-attached engines (e.g. a Reliant booster with 4 Thuds
    # strapped to its tank). All engines on one booster instance — bottom +
    # radials — share that booster's tank stack and drop together.
    radial_engine_part_id: str | None = None
    radial_mode_id: str | None = None
    radial_count: int = Field(default=0, ge=0)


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
    # Pre-launch drain of resources the engines don't consume — the canonical
    # case is "Nerv on a stock LFO tank, drain the Oxidizer." When True,
    # un-consumed resources contribute zero mass; when False (default) they
    # stay in the tank as dead weight (matches a player who forgot to drain).
    drain_unused_resources: bool = False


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
