"""Caliber (stack-attach diameter) helpers.

KSP parts encode their stack-attach size via the `bulkheadProfiles` cfg
field. The standard mapping below is from the KSP wiki and confirmed
against stock parts. Spaceplane fuselages (mk1/mk2/mk3) share approximate
diameters with rocketry sizes for matching purposes.
"""

from __future__ import annotations

PROFILE_DIAMETER_M: dict[str, float] = {
    "size0": 0.625,
    "size1": 1.25,
    "size1p5": 1.875,
    "size2": 2.5,
    "size3": 3.75,
    "size4": 5.0,
    # Spaceplane equivalents — they don't stack-mix with rocketry but the
    # diameter is needed for height/aspect calculations.
    "mk1": 1.25,
    "mk2": 2.5,
    "mk3": 3.75,
}

# Standard caliber sizes the user can pick from in the UI dropdown.
STANDARD_CALIBERS_M: list[float] = [0.625, 1.25, 1.875, 2.5, 3.75, 5.0]


def diameter_for_profile(profile: str) -> float:
    """Return the diameter (m) for a known stack profile, or 0 if unknown."""
    return PROFILE_DIAMETER_M.get(profile, 0.0)


def diameter_for_part(profiles: list[str]) -> float:
    """Largest known stack diameter among the part's profiles, or 0."""
    diams = [diameter_for_profile(p) for p in profiles]
    return max(diams, default=0.0)


def profile_for_diameter(diameter_m: float, *, tol: float = 0.01) -> str | None:
    """Inverse: given a diameter, return the canonical profile name."""
    for p, d in PROFILE_DIAMETER_M.items():
        if p.startswith("mk"):
            continue  # prefer rocketry profiles
        if abs(d - diameter_m) < tol:
            return p
    return None
