"""Build a resource density table from KSP's resource definition cfgs."""

from __future__ import annotations

from pathlib import Path

from .cfg_parser import parse_file


def load_resource_densities(gamedata: Path) -> dict[str, float]:
    """Walk GameData and collect every RESOURCE_DEFINITION's density.

    Returns a dict: resource name -> mass per unit (tons per unit).
    """
    densities: dict[str, float] = {}
    for cfg in gamedata.rglob("*.cfg"):
        try:
            nodes = parse_file(cfg)
        except Exception:
            continue
        for n in nodes:
            if n.name != "RESOURCE_DEFINITION":
                continue
            name = n.get_one("name")
            density = n.get_float("density")
            if name and density is not None:
                # First definition wins; mods rarely redefine stock densities.
                densities.setdefault(name, density)
    return densities
