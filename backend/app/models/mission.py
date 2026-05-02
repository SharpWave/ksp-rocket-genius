"""Mission, leg, and vehicle models.

A *mission* is a sequence of *legs*. A leg is one propulsive maneuver (or
non-propulsive event) at a particular body in a particular environment.
Each leg has a delta-v requirement, a TWR-min hint, and a tag describing
what kind of action it represents (so the UI can render it with a verb
like \"land\" or \"transfer to\").

A *vehicle* covers a contiguous range of legs. The simplest mission has
one vehicle that covers every leg. Multi-vehicle missions (e.g., a
separate lander) declare *sub-vehicles* that cover a sub-range of legs;
the parent vehicle carries the sub-vehicle's wet mass during the legs
they share, then drops it at the start of the sub-vehicle's first leg.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .stage import Environment

LegAction = Literal[
    "launch",         # surface to low orbit (atm_to_vac, TWR>1)
    "transfer",       # leave one orbit, intercept another (vac, low TWR ok)
    "capture",        # circularize at destination (vac, low TWR ok)
    "land",           # descend from orbit to surface (vac, TWR>1 in destination gravity)
    "ascend",         # surface to low orbit (vac, TWR>1)
    "dock",           # rendezvous and dock (vac, ~50 m/s)
    "deorbit",        # plane change / phasing (vac, low)
    "return",         # transfer back to home + capture/aerobrake
    "stay",           # mission ends here, no return needed
    "drop_subvehicle",  # event: sub-vehicle separates from parent
    "redock",         # event: sub-vehicle re-docks with parent
]


class Leg(BaseModel):
    """One leg of a mission.

    Most legs are propulsive (dv > 0). Some are pure events (dv = 0):
    `drop_subvehicle`, `redock`, `stay`.
    """

    id: str
    action: LegAction
    body: str
    dv_required: float = 0.0
    environment: Environment = "vac"
    twr_min: float = 0.0
    label: str | None = None  # human-readable label, e.g. "LKO → Mun transfer"
    # True for maneuvers that need fine throttle control (landing, docking,
    # final orbit insertion). When any leg in a stage requires throttle,
    # the candidate generator skips throttle-locked engines (SRBs) — those
    # are ignite-once, burn-to-completion and unusable for these legs.
    requires_throttle: bool = False


class Mission(BaseModel):
    name: str
    description: str
    legs: list[Leg]


class MissionTemplate(BaseModel):
    id: str
    name: str
    description: str
    legs: list[Leg]


class SubVehicleSpec(BaseModel):
    """A named sub-vehicle that covers a contiguous range of legs.

    `start_leg_id` is where the sub-vehicle separates from its parent.
    `end_leg_id` is its last propulsive leg (after which the parent
    aborts it, or it redocks via a separate `redock` event).
    `payload_t` is the mass of the sub-vehicle's own irreducible payload
    (e.g. lander capsule + science).
    """

    name: str
    payload_t: float = Field(ge=0)
    start_leg_id: str
    end_leg_id: str
    parent: str = "main"  # name of parent vehicle; "main" by default
    redocks: bool = False  # if True, sub-vehicle's wet mass after end_leg rejoins parent
