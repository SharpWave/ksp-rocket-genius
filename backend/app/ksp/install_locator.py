"""Locate the user's KSP1 install."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "ksp_rocket_genius"
CONFIG_FILE = CONFIG_DIR / "config.json"


def _windows_candidates() -> list[Path]:
    return [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Kerbal Space Program"),
        Path(r"C:\Program Files\Steam\steamapps\common\Kerbal Space Program"),
        Path(r"D:\Steam\steamapps\common\Kerbal Space Program"),
        Path(r"E:\Steam\steamapps\common\Kerbal Space Program"),
    ]


def _macos_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / "Library/Application Support/Steam/steamapps/common/Kerbal Space Program",
    ]


def _linux_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".steam/steam/steamapps/common/Kerbal Space Program",
        home / ".local/share/Steam/steamapps/common/Kerbal Space Program",
    ]


def _platform_candidates() -> list[Path]:
    if sys.platform.startswith("win"):
        return _windows_candidates()
    if sys.platform == "darwin":
        return _macos_candidates()
    return _linux_candidates()


def _is_valid_install(path: Path) -> bool:
    return path.is_dir() and (path / "GameData" / "Squad").is_dir()


def get_saved_path() -> Path | None:
    if not CONFIG_FILE.exists():
        return None
    try:
        data = json.loads(CONFIG_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    p = data.get("ksp_path")
    return Path(p) if p else None


def save_path(path: Path) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({"ksp_path": str(path)}, indent=2))


def find_install() -> Path | None:
    """Return the first valid KSP install path we can find, else None."""
    env = os.environ.get("KSP_PATH")
    if env:
        p = Path(env)
        if _is_valid_install(p):
            return p
    saved = get_saved_path()
    if saved and _is_valid_install(saved):
        return saved
    for p in _platform_candidates():
        if _is_valid_install(p):
            return p
    return None
