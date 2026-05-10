"""Tank waste-factor lookup keyed on stack diameter / spaceplane profile.

The engine sweep uses a continuous-fuel model: given a target wet mass for
the fuel tank, it derives the dry component as `wet / waste_factor`. Stock
KSP rocketry tanks all share a 9:1 wet:dry ratio at 1.25m through 2.5m,
slightly better at 3.75m, and worse for spaceplane fuselages.

Values are sourced from the user's `Kerbal rocket calculator v2.xlsx`
"tank waste factor" header and validated against stock part stats.
"""

from __future__ import annotations

from app.models.part import Engine
from app.physics.calibers import diameter_for_part

# Wet/dry ratio per stack diameter. Higher is better (more fuel per ton of tank).
TANK_WASTE_FACTOR_BY_DIAMETER: dict[float, float] = {
    0.625: 9.0,
    1.25:  9.0,
    1.875: 9.0,
    2.5:   9.0,
    3.75:  10.1,
    5.0:   10.1,   # Kerbodyne S4 series tracks 3.75m ratios
}

# Spaceplane fuselages (Mk2, Mk3) are heavier per ton of fuel.
TANK_WASTE_FACTOR_BY_PROFILE: dict[str, float] = {
    "mk2": 8.0,
    "mk3": 8.0,
}

DEFAULT_WASTE_FACTOR = 9.0


def waste_factor_for_diameter(diameter_m: float) -> float:
    """Closest match in the diameter table; falls back to the default."""
    if diameter_m <= 0:
        return DEFAULT_WASTE_FACTOR
    nearest = min(
        TANK_WASTE_FACTOR_BY_DIAMETER.keys(),
        key=lambda d: abs(d - diameter_m),
    )
    return TANK_WASTE_FACTOR_BY_DIAMETER[nearest]


def waste_factor_for_engine(engine: Engine) -> float:
    """Pick the waste factor implied by the engine's bulkhead profile.

    Spaceplane profiles (`mk2`, `mk3`) take precedence over the diameter
    lookup since they share diameters with rocketry sizes but have worse
    mass fractions in the user's table.
    """
    for profile in engine.bulkhead_profiles:
        if profile in TANK_WASTE_FACTOR_BY_PROFILE:
            return TANK_WASTE_FACTOR_BY_PROFILE[profile]
    return waste_factor_for_diameter(diameter_for_part(engine.bulkhead_profiles))
