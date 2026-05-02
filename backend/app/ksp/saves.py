"""Read KSP save files (persistent.sfs) to extract unlocked parts.

A career-mode save's `SCENARIO { name = ResearchAndDevelopment }` block
contains one `Tech { id = X, state = Available, part = Y, part = Z, ... }`
node per researched tech tree node. Each `part = X` line is one
individually-purchased part. The union across all Tech blocks is the
player's full unlocked-parts list.

Sandbox mode saves omit ResearchAndDevelopment (everything is unlocked).
Science mode behaves like career for our purposes — same Tech blocks,
but typically the `part = X` lines list every part in each node.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .cfg_parser import parse_file

log = logging.getLogger(__name__)


def list_saves(install_path: Path) -> list[str]:
    """Return all save folder names that contain a persistent.sfs."""
    saves_dir = install_path / "saves"
    if not saves_dir.is_dir():
        return []
    out: list[str] = []
    for sub in sorted(saves_dir.iterdir()):
        if sub.is_dir() and (sub / "persistent.sfs").is_file():
            # Skip Squad's training/scenarios dirs.
            if sub.name in {"training", "scenarios"}:
                continue
            out.append(sub.name)
    return out


def load_unlocked_parts(install_path: Path, save_name: str) -> set[str] | None:
    """Return the set of part_ids the player has unlocked in `save_name`.

    Returns None if the save has no R&D scenario (sandbox mode) — meaning
    the caller should treat all parts as unlocked.
    """
    sfs = install_path / "saves" / save_name / "persistent.sfs"
    if not sfs.is_file():
        raise FileNotFoundError(f"No persistent.sfs at {sfs}")

    try:
        nodes = parse_file(sfs)
    except Exception as e:
        log.warning("Failed to parse %s: %s", sfs, e)
        return set()

    # Walk: GAME { SCENARIO { name = ResearchAndDevelopment ... } }
    rd = _find_rd_scenario(nodes)
    if rd is None:
        return None  # sandbox mode

    parts: set[str] = set()
    for tech in rd.find_all("Tech"):
        if (tech.get_one("state") or "").lower() != "available":
            continue
        for p in tech.values.get("part", []):
            # Save files write part ids with dots in place of underscores
            # (mk1pod.v2 vs mk1pod_v2). Normalize to the cfg convention.
            parts.add(p.replace(".", "_"))
    return parts


def _find_rd_scenario(nodes):
    """Walk the parsed save tree looking for the ResearchAndDevelopment scenario."""
    stack = list(nodes)
    while stack:
        n = stack.pop()
        if n.name == "SCENARIO" and n.get_one("name") == "ResearchAndDevelopment":
            return n
        stack.extend(n.children)
    return None
