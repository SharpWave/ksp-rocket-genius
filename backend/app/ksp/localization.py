"""Build a localization dictionary mapping #autoLOC_xxxx → English name.

KSP localization cfgs live at GameData/<mod>/Localization/<lang>.cfg with
structure:

    Localization
    {
      en-us
      {
        #autoLOC_xxxxx = Some English String
      }
    }

We parse all of them and merge en-us entries.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .cfg_parser import parse_file

log = logging.getLogger(__name__)


def load_localizations(gamedata: Path, lang: str = "en-us") -> dict[str, str]:
    """Walk GameData and build a #autoLOC_xxxx → string dict for `lang`."""
    out: dict[str, str] = {}
    # Localization files only live under */Localization/*.cfg.
    for cfg in gamedata.rglob("Localization/*.cfg"):
        try:
            nodes = parse_file(cfg)
        except Exception as e:
            log.debug("Failed to parse loc %s: %s", cfg, e)
            continue
        for top in nodes:
            if top.name != "Localization":
                continue
            lang_node = top.find_first(lang)
            if lang_node is None:
                continue
            for k, vals in lang_node.values.items():
                if not k.startswith("#autoLOC_") or not vals:
                    continue
                # First definition wins (Squad before mods).
                out.setdefault(k, vals[0])
    return out


def resolve(loc: dict[str, str], value: str | None) -> str | None:
    """If value is a #autoLOC_ token, look it up; else return as-is."""
    if value is None:
        return None
    v = value.strip()
    if v.startswith("#autoLOC_") and v in loc:
        return loc[v]
    return value
