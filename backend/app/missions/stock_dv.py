"""Stock KSP delta-v map.

Numbers come from the KSP wiki cheat sheet (the canonical reference KSP
players use). All values are m/s. We collapse some idealized intermediate
parking orbits (e.g. \"low Mun orbit\" = 14km) into the standard burns.

Each leg has a default TWR-min hint:
  - launch: 1.3 (Kerbin ascent)
  - land/ascend: 1 / surface gravity ratio (handled by env, ~1.5 for safety)
  - transfer/capture/dock/deorbit: 0.5 (vacuum, slow burns are fine)
"""

from __future__ import annotations

from app.models.mission import Leg, LegAction, MissionTemplate

# Actions that need fine throttle control. SRBs (throttle-locked, ignite-once)
# are excluded from candidate generation when a stage covers any of these.
_THROTTLE_REQUIRED_ACTIONS: set[LegAction] = {
    "land", "ascend", "dock", "redock", "deorbit",
}


def _l(**kwargs) -> Leg:
    """Construct a Leg, defaulting requires_throttle from action."""
    if "requires_throttle" not in kwargs:
        kwargs["requires_throttle"] = kwargs["action"] in _THROTTLE_REQUIRED_ACTIONS
    return Leg(**kwargs)

# --- Atomic legs (referenced by templates) ---------------------------------

LEGS: dict[str, Leg] = {
    # Kerbin
    "kerbin_launch_to_lko": _l(
        id="kerbin_launch_to_lko",
        action="launch",
        body="kerbin",
        dv_required=3400,
        environment="atm_to_vac",
        twr_min=1.3,
        label="Kerbin surface → LKO",
    ),
    "kerbin_aerocapture": _l(
        id="kerbin_aerocapture",
        action="return",
        body="kerbin",
        dv_required=0,  # aerobraking
        environment="vac",
        twr_min=0,
        label="Kerbin reentry (aerobrake)",
    ),
    # Mun
    "lko_to_mun_transfer": _l(
        id="lko_to_mun_transfer",
        action="transfer",
        body="kerbin",
        dv_required=860,
        environment="vac",
        twr_min=0.4,
        label="LKO → Mun transfer",
    ),
    "mun_capture": _l(
        id="mun_capture",
        action="capture",
        body="mun",
        dv_required=310,
        environment="vac",
        twr_min=0.4,
        label="Mun capture (low orbit)",
    ),
    "mun_orbit_to_surface": _l(
        id="mun_orbit_to_surface",
        action="land",
        body="mun",
        dv_required=580,
        environment="vac",
        twr_min=1.5,
        label="Mun orbit → surface",
    ),
    "mun_surface_to_orbit": _l(
        id="mun_surface_to_orbit",
        action="ascend",
        body="mun",
        dv_required=580,
        environment="vac",
        twr_min=1.5,
        label="Mun surface → low orbit",
    ),
    "mun_to_kerbin_transfer": _l(
        id="mun_to_kerbin_transfer",
        action="return",
        body="mun",
        dv_required=310,
        environment="vac",
        twr_min=0.4,
        label="Mun → Kerbin transfer",
    ),
    # Minmus
    "lko_to_minmus_transfer": _l(
        id="lko_to_minmus_transfer",
        action="transfer",
        body="kerbin",
        dv_required=930,
        environment="vac",
        twr_min=0.4,
        label="LKO → Minmus transfer",
    ),
    "minmus_capture": _l(
        id="minmus_capture",
        action="capture",
        body="minmus",
        dv_required=160,
        environment="vac",
        twr_min=0.4,
        label="Minmus capture (low orbit)",
    ),
    "minmus_orbit_to_surface": _l(
        id="minmus_orbit_to_surface",
        action="land",
        body="minmus",
        dv_required=180,
        environment="vac",
        twr_min=1.5,
        label="Minmus orbit → surface",
    ),
    "minmus_surface_to_orbit": _l(
        id="minmus_surface_to_orbit",
        action="ascend",
        body="minmus",
        dv_required=180,
        environment="vac",
        twr_min=1.5,
        label="Minmus surface → low orbit",
    ),
    "minmus_to_kerbin_transfer": _l(
        id="minmus_to_kerbin_transfer",
        action="return",
        body="minmus",
        dv_required=340,
        environment="vac",
        twr_min=0.4,
        label="Minmus → Kerbin transfer",
    ),
    # Duna
    "kerbin_to_duna_transfer": _l(
        id="kerbin_to_duna_transfer",
        action="transfer",
        body="kerbin",
        dv_required=1060,
        environment="vac",
        twr_min=0.4,
        label="LKO → Duna transfer",
    ),
    "duna_capture": _l(
        id="duna_capture",
        action="capture",
        body="duna",
        dv_required=250,  # aerocapture-assisted
        environment="vac",
        twr_min=0.4,
        label="Duna capture",
    ),
    "duna_orbit_to_surface": _l(
        id="duna_orbit_to_surface",
        action="land",
        body="duna",
        dv_required=360,  # parachutes do most of the work
        environment="vac",
        twr_min=1.2,
        label="Duna orbit → surface",
    ),
    "duna_surface_to_orbit": _l(
        id="duna_surface_to_orbit",
        action="ascend",
        body="duna",
        dv_required=1300,
        environment="atm_to_vac",
        twr_min=1.5,
        label="Duna surface → low orbit",
    ),
    "duna_to_kerbin_transfer": _l(
        id="duna_to_kerbin_transfer",
        action="return",
        body="duna",
        dv_required=610,
        environment="vac",
        twr_min=0.4,
        label="Duna → Kerbin transfer",
    ),
    # Dres
    "kerbin_to_dres_transfer": _l(
        id="kerbin_to_dres_transfer",
        action="transfer",
        body="kerbin",
        dv_required=1140,
        environment="vac",
        twr_min=0.4,
        label="LKO → Dres transfer",
    ),
    "dres_capture": _l(
        id="dres_capture",
        action="capture",
        body="dres",
        dv_required=1010,
        environment="vac",
        twr_min=0.4,
        label="Dres capture",
    ),
    "dres_orbit_to_surface": _l(
        id="dres_orbit_to_surface",
        action="land",
        body="dres",
        dv_required=430,
        environment="vac",
        twr_min=1.5,
        label="Dres orbit → surface",
    ),
    "dres_surface_to_orbit": _l(
        id="dres_surface_to_orbit",
        action="ascend",
        body="dres",
        dv_required=430,
        environment="vac",
        twr_min=1.5,
        label="Dres surface → low orbit",
    ),
    "dres_to_kerbin_transfer": _l(
        id="dres_to_kerbin_transfer",
        action="return",
        body="dres",
        dv_required=610,
        environment="vac",
        twr_min=0.4,
        label="Dres → Kerbin transfer",
    ),
    # Eve (the hard one)
    "kerbin_to_eve_transfer": _l(
        id="kerbin_to_eve_transfer",
        action="transfer",
        body="kerbin",
        dv_required=1090,
        environment="vac",
        twr_min=0.4,
        label="LKO → Eve transfer",
    ),
    "eve_capture": _l(
        id="eve_capture",
        action="capture",
        body="eve",
        dv_required=80,  # aerobrake
        environment="vac",
        twr_min=0.4,
        label="Eve capture (aerobrake)",
    ),
    # Generic events
    "stay": _l(id="stay", action="stay", body="?", dv_required=0, label="Stay (mission ends)"),
    "drop_subvehicle": _l(
        id="drop_subvehicle",
        action="drop_subvehicle",
        body="?",
        dv_required=0,
        label="Detach sub-vehicle",
    ),
    "redock": _l(
        id="redock",
        action="redock",
        body="?",
        dv_required=0,
        label="Sub-vehicle redocks",
    ),
}


# --- Mission templates -----------------------------------------------------

TEMPLATES: list[MissionTemplate] = [
    MissionTemplate(
        id="kerbin_orbit",
        name="Kerbin orbit and return",
        description="Reach low Kerbin orbit, then aerobrake home. The textbook first mission.",
        legs=[LEGS["kerbin_launch_to_lko"], LEGS["kerbin_aerocapture"]],
    ),
    MissionTemplate(
        id="mun_orbit_return",
        name="Mun orbit and return",
        description="Capture into low Mun orbit, transfer back to Kerbin, aerobrake home.",
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["lko_to_mun_transfer"],
            LEGS["mun_capture"],
            LEGS["mun_to_kerbin_transfer"],
            LEGS["kerbin_aerocapture"],
        ],
    ),
    MissionTemplate(
        id="mun_land_return",
        name="Mun landing and return",
        description="Land on the Mun, ascend back to orbit, transfer home.",
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["lko_to_mun_transfer"],
            LEGS["mun_capture"],
            LEGS["mun_orbit_to_surface"],
            LEGS["mun_surface_to_orbit"],
            LEGS["mun_to_kerbin_transfer"],
            LEGS["kerbin_aerocapture"],
        ],
    ),
    MissionTemplate(
        id="minmus_land_stay",
        name="Minmus landing (one-way / colony)",
        description="Land on Minmus and stay. No return mass required.",
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["lko_to_minmus_transfer"],
            LEGS["minmus_capture"],
            LEGS["minmus_orbit_to_surface"],
            LEGS["stay"],
        ],
    ),
    MissionTemplate(
        id="minmus_land_return",
        name="Minmus landing and return",
        description="The cheapest crewed return mission in the game.",
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["lko_to_minmus_transfer"],
            LEGS["minmus_capture"],
            LEGS["minmus_orbit_to_surface"],
            LEGS["minmus_surface_to_orbit"],
            LEGS["minmus_to_kerbin_transfer"],
            LEGS["kerbin_aerocapture"],
        ],
    ),
    MissionTemplate(
        id="duna_orbit_return",
        name="Duna orbit and return",
        description="Capture into Duna orbit, return home.",
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["kerbin_to_duna_transfer"],
            LEGS["duna_capture"],
            LEGS["duna_to_kerbin_transfer"],
            LEGS["kerbin_aerocapture"],
        ],
    ),
    MissionTemplate(
        id="dres_orbit_with_lander",
        name="Dres orbit with separate lander",
        description=(
            "Transfer ship enters Dres orbit; a separate lander descends, returns, "
            "and redocks; transfer ship returns to Kerbin. Requires defining a "
            "sub-vehicle covering the land+ascend+redock legs."
        ),
        legs=[
            LEGS["kerbin_launch_to_lko"],
            LEGS["kerbin_to_dres_transfer"],
            LEGS["dres_capture"],
            LEGS["drop_subvehicle"],
            LEGS["dres_orbit_to_surface"],
            LEGS["dres_surface_to_orbit"],
            LEGS["redock"],
            LEGS["dres_to_kerbin_transfer"],
            LEGS["kerbin_aerocapture"],
        ],
    ),
]


def template_by_id(tid: str) -> MissionTemplate | None:
    for t in TEMPLATES:
        if t.id == tid:
            return t
    return None
