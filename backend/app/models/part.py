"""Domain models for parsed KSP parts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EngineKind = Literal["LiquidFuel", "SolidBooster", "Turbine", "Electric", "Other"]


class IspKey(BaseModel):
    pressure_atm: float
    isp_s: float


class Propellant(BaseModel):
    name: str
    ratio: float
    ignore_for_isp: bool = False


class EngineMode(BaseModel):
    """One engine mode. Single-mode engines have exactly one of these."""

    mode_id: str = "default"  # e.g., "AirBreathing", "ClosedCycle"
    display_name: str | None = None
    max_thrust_kn: float
    isp_curve: list[IspKey]
    propellants: list[Propellant]
    engine_kind: EngineKind = "LiquidFuel"
    throttle_locked: bool = False

    def isp_at(self, pressure_atm: float) -> float:
        """Linear interpolation between bracketing keys.

        KSP itself uses Hermite splines; we accept ~1% error here for v1.
        """
        keys = sorted(self.isp_curve, key=lambda k: k.pressure_atm)
        if not keys:
            return 0.0
        if pressure_atm <= keys[0].pressure_atm:
            return keys[0].isp_s
        if pressure_atm >= keys[-1].pressure_atm:
            return keys[-1].isp_s
        for a, b in zip(keys, keys[1:]):
            if a.pressure_atm <= pressure_atm <= b.pressure_atm:
                t = (pressure_atm - a.pressure_atm) / (b.pressure_atm - a.pressure_atm)
                return a.isp_s + t * (b.isp_s - a.isp_s)
        return keys[-1].isp_s

    @property
    def is_air_breathing(self) -> bool:
        return any(p.name == "IntakeAir" for p in self.propellants)


class Engine(BaseModel):
    part_id: str
    title: str
    mass_t: float
    cost: float
    modes: list[EngineMode]
    # SRBs: built-in fuel as part of the engine itself.
    builtin_fuel: dict[str, float] = Field(default_factory=dict)
    # Stack-attach profiles (e.g. ["size1"], ["size2"]). Excludes 'srf'.
    # Most engines have one profile; multi-profile engines are unusual.
    bulkhead_profiles: list[str] = Field(default_factory=list)
    # Length along the stack axis (meters), from node_stack_top.y - node_stack_bottom.y.
    length_m: float = 0.0
    # True if the part can also surface-attach (relevant for radial boosters in Phase 5).
    surface_attachable: bool = False

    def total_mass_t(self, densities: dict[str, float]) -> float:
        """Engine mass including any built-in (SRB) fuel."""
        m = self.mass_t
        for r, amount in self.builtin_fuel.items():
            m += amount * densities.get(r, 0.0)
        return m


class Tank(BaseModel):
    part_id: str
    title: str
    dry_mass_t: float
    cost: float
    capacities: dict[str, float]  # {"LiquidFuel": 180, "Oxidizer": 220}
    # Stack-attach profiles. Tanks with 2+ entries are adapters that can
    # bridge between calibers (e.g. ["size1", "size2"] = 1.25m↔2.5m adapter).
    bulkhead_profiles: list[str] = Field(default_factory=list)
    length_m: float = 0.0
    surface_attachable: bool = False

    def wet_mass_t(self, densities: dict[str, float]) -> float:
        m = self.dry_mass_t
        for r, amount in self.capacities.items():
            m += amount * densities.get(r, 0.0)
        return m

    @property
    def is_adapter(self) -> bool:
        return len(self.bulkhead_profiles) >= 2


class EnginePlate(BaseModel):
    """Multi-engine cluster mount (Making History 'EP-*' parts).

    Engines mount on the bottom via dynamic nodes; the plate stacks under a
    tank above. The optimizer charges the plate's mass to the stage's
    effective payload when sweeping center-multi configs.
    """

    part_id: str
    title: str
    mass_t: float
    top_diameter_m: float                 # caliber the plate stacks under
    max_mounts: int                       # max engine count this plate can host
    bulkhead_profiles: list[str] = Field(default_factory=list)


class PartCatalog(BaseModel):
    engines: list[Engine]
    tanks: list[Tank]
    engine_plates: list[EnginePlate] = Field(default_factory=list)
    # Mass (tons) for every part in the install — engines, tanks, plates, and
    # everything else (pods, decouplers, parachutes, batteries, solar panels…).
    # Lets us sum up a real craft's payload mass when running parity tests.
    part_masses: dict[str, float] = Field(default_factory=dict)
    densities: dict[str, float]
    install_path: str
    parsed_at: datetime
    has_module_manager_patches: bool = False
