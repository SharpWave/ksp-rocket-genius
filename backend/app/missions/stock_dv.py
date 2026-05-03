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
    "kerbin_propulsive_capture": _l(
        id="kerbin_propulsive_capture",
        action="return",
        body="kerbin",
        dv_required=950,  # propulsive capture into LKO from interplanetary intercept
        environment="vac",
        twr_min=0.4,
        label="Kerbin propulsive capture into LKO",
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
        label="Duna capture (aerobrake)",
    ),
    "duna_propulsive_capture": _l(
        id="duna_propulsive_capture",
        action="capture",
        body="duna",
        dv_required=610,
        environment="vac",
        twr_min=0.4,
        label="Duna propulsive capture (no aerobrake)",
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
    "eve_propulsive_capture": _l(
        id="eve_propulsive_capture",
        action="capture",
        body="eve",
        dv_required=1330,
        environment="vac",
        twr_min=0.4,
        label="Eve propulsive capture (no aerobrake)",
    ),
    "eve_orbit_to_surface": _l(
        id="eve_orbit_to_surface",
        action="land",
        body="eve",
        dv_required=80,  # parachutes do most of the work
        environment="vac",
        twr_min=1.5,
        label="Eve orbit → surface (parachute-assisted)",
    ),
    "eve_surface_to_orbit": _l(
        id="eve_surface_to_orbit",
        action="ascend",
        body="eve",
        dv_required=8000,  # the famous Eve ascent
        environment="atm_to_vac",
        twr_min=1.5,
        label="Eve surface → low orbit",
    ),
    "eve_to_kerbin_transfer": _l(
        id="eve_to_kerbin_transfer",
        action="return",
        body="eve",
        dv_required=1330,
        environment="vac",
        twr_min=0.4,
        label="Eve → Kerbin transfer",
    ),
    # Gilly (Eve's tiny moon — surface gravity 0.049 m/s²)
    "eve_to_gilly_transfer": _l(
        id="eve_to_gilly_transfer",
        action="transfer",
        body="eve",
        dv_required=60,  # intra-Eve SOI
        environment="vac",
        twr_min=0.4,
        label="Eve LO → Gilly transfer",
    ),
    "gilly_capture": _l(
        id="gilly_capture",
        action="capture",
        body="gilly",
        dv_required=410,
        environment="vac",
        twr_min=0.4,
        label="Gilly capture (low orbit)",
    ),
    "gilly_orbit_to_surface": _l(
        id="gilly_orbit_to_surface",
        action="land",
        body="gilly",
        dv_required=30,
        environment="vac",
        twr_min=0.1,  # tiny gravity
        label="Gilly orbit → surface",
    ),
    "gilly_surface_to_orbit": _l(
        id="gilly_surface_to_orbit",
        action="ascend",
        body="gilly",
        dv_required=30,
        environment="vac",
        twr_min=0.1,
        label="Gilly surface → low orbit",
    ),
    "gilly_to_eve_transfer": _l(
        id="gilly_to_eve_transfer",
        action="return",
        body="gilly",
        dv_required=60,
        environment="vac",
        twr_min=0.4,
        label="Gilly → Eve LO",
    ),
    # Moho
    "kerbin_to_moho_transfer": _l(
        id="kerbin_to_moho_transfer",
        action="transfer",
        body="kerbin",
        dv_required=2520,  # plane change makes Moho expensive
        environment="vac",
        twr_min=0.4,
        label="LKO → Moho transfer",
    ),
    "moho_capture": _l(
        id="moho_capture",
        action="capture",
        body="moho",
        dv_required=2410,  # high orbital velocity, no atm
        environment="vac",
        twr_min=0.4,
        label="Moho capture (low orbit)",
    ),
    "moho_orbit_to_surface": _l(
        id="moho_orbit_to_surface",
        action="land",
        body="moho",
        dv_required=870,
        environment="vac",
        twr_min=1.5,
        label="Moho orbit → surface",
    ),
    "moho_surface_to_orbit": _l(
        id="moho_surface_to_orbit",
        action="ascend",
        body="moho",
        dv_required=870,
        environment="vac",
        twr_min=1.5,
        label="Moho surface → low orbit",
    ),
    "moho_to_kerbin_transfer": _l(
        id="moho_to_kerbin_transfer",
        action="return",
        body="moho",
        dv_required=760,
        environment="vac",
        twr_min=0.4,
        label="Moho → Kerbin transfer",
    ),
    # Ike (Duna's moon)
    "duna_to_ike_transfer": _l(
        id="duna_to_ike_transfer",
        action="transfer",
        body="duna",
        dv_required=30,
        environment="vac",
        twr_min=0.4,
        label="Duna LO → Ike transfer",
    ),
    "ike_capture": _l(
        id="ike_capture",
        action="capture",
        body="ike",
        dv_required=180,
        environment="vac",
        twr_min=0.4,
        label="Ike capture (low orbit)",
    ),
    "ike_orbit_to_surface": _l(
        id="ike_orbit_to_surface",
        action="land",
        body="ike",
        dv_required=390,
        environment="vac",
        twr_min=1.5,
        label="Ike orbit → surface",
    ),
    "ike_surface_to_orbit": _l(
        id="ike_surface_to_orbit",
        action="ascend",
        body="ike",
        dv_required=390,
        environment="vac",
        twr_min=1.5,
        label="Ike surface → low orbit",
    ),
    "ike_to_duna_transfer": _l(
        id="ike_to_duna_transfer",
        action="return",
        body="ike",
        dv_required=30,
        environment="vac",
        twr_min=0.4,
        label="Ike → Duna LO",
    ),
    # Jool (gas giant — can't land; capture is into elliptical or low orbit)
    "kerbin_to_jool_transfer": _l(
        id="kerbin_to_jool_transfer",
        action="transfer",
        body="kerbin",
        dv_required=1980,
        environment="vac",
        twr_min=0.4,
        label="LKO → Jool transfer",
    ),
    "jool_capture": _l(
        id="jool_capture",
        action="capture",
        body="jool",
        dv_required=160,  # aerocapture into elliptical orbit
        environment="vac",
        twr_min=0.4,
        label="Jool capture (aerobrake)",
    ),
    "jool_propulsive_capture": _l(
        id="jool_propulsive_capture",
        action="capture",
        body="jool",
        dv_required=2810,  # propulsive into low Jool orbit
        environment="vac",
        twr_min=0.4,
        label="Jool propulsive capture (no aerobrake)",
    ),
    "jool_to_kerbin_transfer": _l(
        id="jool_to_kerbin_transfer",
        action="return",
        body="jool",
        dv_required=2810,
        environment="vac",
        twr_min=0.4,
        label="Jool → Kerbin transfer",
    ),
    # Laythe (Jool's atmospheric moon)
    "jool_to_laythe_transfer": _l(
        id="jool_to_laythe_transfer",
        action="transfer",
        body="jool",
        dv_required=930,
        environment="vac",
        twr_min=0.4,
        label="Jool LO → Laythe transfer",
    ),
    "laythe_capture": _l(
        id="laythe_capture",
        action="capture",
        body="laythe",
        dv_required=0,  # full aerocapture
        environment="vac",
        twr_min=0.4,
        label="Laythe capture (aerobrake)",
    ),
    "laythe_propulsive_capture": _l(
        id="laythe_propulsive_capture",
        action="capture",
        body="laythe",
        dv_required=1070,
        environment="vac",
        twr_min=0.4,
        label="Laythe propulsive capture (no aerobrake)",
    ),
    "laythe_orbit_to_surface": _l(
        id="laythe_orbit_to_surface",
        action="land",
        body="laythe",
        dv_required=0,  # parachutes
        environment="vac",
        twr_min=0,
        label="Laythe orbit → surface (parachute)",
    ),
    "laythe_surface_to_orbit": _l(
        id="laythe_surface_to_orbit",
        action="ascend",
        body="laythe",
        dv_required=2900,
        environment="atm_to_vac",
        twr_min=1.5,
        label="Laythe surface → low orbit",
    ),
    "laythe_to_jool_transfer": _l(
        id="laythe_to_jool_transfer",
        action="return",
        body="laythe",
        dv_required=930,
        environment="vac",
        twr_min=0.4,
        label="Laythe → Jool LO",
    ),
    # Vall (Jool's icy moon)
    "jool_to_vall_transfer": _l(
        id="jool_to_vall_transfer",
        action="transfer",
        body="jool",
        dv_required=620,
        environment="vac",
        twr_min=0.4,
        label="Jool LO → Vall transfer",
    ),
    "vall_capture": _l(
        id="vall_capture",
        action="capture",
        body="vall",
        dv_required=910,
        environment="vac",
        twr_min=0.4,
        label="Vall capture (low orbit)",
    ),
    "vall_orbit_to_surface": _l(
        id="vall_orbit_to_surface",
        action="land",
        body="vall",
        dv_required=860,
        environment="vac",
        twr_min=1.5,
        label="Vall orbit → surface",
    ),
    "vall_surface_to_orbit": _l(
        id="vall_surface_to_orbit",
        action="ascend",
        body="vall",
        dv_required=860,
        environment="vac",
        twr_min=1.5,
        label="Vall surface → low orbit",
    ),
    "vall_to_jool_transfer": _l(
        id="vall_to_jool_transfer",
        action="return",
        body="vall",
        dv_required=620,
        environment="vac",
        twr_min=0.4,
        label="Vall → Jool LO",
    ),
    # Tylo (Jool's largest moon — Earth-like gravity, no atmosphere)
    "jool_to_tylo_transfer": _l(
        id="jool_to_tylo_transfer",
        action="transfer",
        body="jool",
        dv_required=400,
        environment="vac",
        twr_min=0.4,
        label="Jool LO → Tylo transfer",
    ),
    "tylo_capture": _l(
        id="tylo_capture",
        action="capture",
        body="tylo",
        dv_required=1100,
        environment="vac",
        twr_min=0.4,
        label="Tylo capture (low orbit)",
    ),
    "tylo_orbit_to_surface": _l(
        id="tylo_orbit_to_surface",
        action="land",
        body="tylo",
        dv_required=2270,  # high gravity, no atmosphere — expensive
        environment="vac",
        twr_min=2.0,
        label="Tylo orbit → surface",
    ),
    "tylo_surface_to_orbit": _l(
        id="tylo_surface_to_orbit",
        action="ascend",
        body="tylo",
        dv_required=2270,
        environment="vac",
        twr_min=2.0,
        label="Tylo surface → low orbit",
    ),
    "tylo_to_jool_transfer": _l(
        id="tylo_to_jool_transfer",
        action="return",
        body="tylo",
        dv_required=400,
        environment="vac",
        twr_min=0.4,
        label="Tylo → Jool LO",
    ),
    # Bop (small Jool moon)
    "jool_to_bop_transfer": _l(
        id="jool_to_bop_transfer",
        action="transfer",
        body="jool",
        dv_required=220,
        environment="vac",
        twr_min=0.4,
        label="Jool LO → Bop transfer",
    ),
    "bop_capture": _l(
        id="bop_capture",
        action="capture",
        body="bop",
        dv_required=900,
        environment="vac",
        twr_min=0.4,
        label="Bop capture (low orbit)",
    ),
    "bop_orbit_to_surface": _l(
        id="bop_orbit_to_surface",
        action="land",
        body="bop",
        dv_required=230,
        environment="vac",
        twr_min=1.0,
        label="Bop orbit → surface",
    ),
    "bop_surface_to_orbit": _l(
        id="bop_surface_to_orbit",
        action="ascend",
        body="bop",
        dv_required=230,
        environment="vac",
        twr_min=1.0,
        label="Bop surface → low orbit",
    ),
    "bop_to_jool_transfer": _l(
        id="bop_to_jool_transfer",
        action="return",
        body="bop",
        dv_required=220,
        environment="vac",
        twr_min=0.4,
        label="Bop → Jool LO",
    ),
    # Pol (smallest Jool moon)
    "jool_to_pol_transfer": _l(
        id="jool_to_pol_transfer",
        action="transfer",
        body="jool",
        dv_required=160,
        environment="vac",
        twr_min=0.4,
        label="Jool LO → Pol transfer",
    ),
    "pol_capture": _l(
        id="pol_capture",
        action="capture",
        body="pol",
        dv_required=820,
        environment="vac",
        twr_min=0.4,
        label="Pol capture (low orbit)",
    ),
    "pol_orbit_to_surface": _l(
        id="pol_orbit_to_surface",
        action="land",
        body="pol",
        dv_required=130,
        environment="vac",
        twr_min=1.0,
        label="Pol orbit → surface",
    ),
    "pol_surface_to_orbit": _l(
        id="pol_surface_to_orbit",
        action="ascend",
        body="pol",
        dv_required=130,
        environment="vac",
        twr_min=1.0,
        label="Pol surface → low orbit",
    ),
    "pol_to_jool_transfer": _l(
        id="pol_to_jool_transfer",
        action="return",
        body="pol",
        dv_required=160,
        environment="vac",
        twr_min=0.4,
        label="Pol → Jool LO",
    ),
    # Eeloo (the lonely outermost dwarf)
    "kerbin_to_eeloo_transfer": _l(
        id="kerbin_to_eeloo_transfer",
        action="transfer",
        body="kerbin",
        dv_required=1140,
        environment="vac",
        twr_min=0.4,
        label="LKO → Eeloo transfer",
    ),
    "eeloo_capture": _l(
        id="eeloo_capture",
        action="capture",
        body="eeloo",
        dv_required=1370,
        environment="vac",
        twr_min=0.4,
        label="Eeloo capture (low orbit)",
    ),
    "eeloo_orbit_to_surface": _l(
        id="eeloo_orbit_to_surface",
        action="land",
        body="eeloo",
        dv_required=620,
        environment="vac",
        twr_min=1.5,
        label="Eeloo orbit → surface",
    ),
    "eeloo_surface_to_orbit": _l(
        id="eeloo_surface_to_orbit",
        action="ascend",
        body="eeloo",
        dv_required=620,
        environment="vac",
        twr_min=1.5,
        label="Eeloo surface → low orbit",
    ),
    "eeloo_to_kerbin_transfer": _l(
        id="eeloo_to_kerbin_transfer",
        action="return",
        body="eeloo",
        dv_required=1330,
        environment="vac",
        twr_min=0.4,
        label="Eeloo → Kerbin transfer",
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
