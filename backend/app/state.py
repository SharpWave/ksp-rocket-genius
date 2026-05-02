"""Process-wide cached PartCatalog."""

from __future__ import annotations

from pathlib import Path

from app.ksp.catalog import build_catalog
from app.ksp.install_locator import find_install
from app.models.part import PartCatalog

_catalog: PartCatalog | None = None
_install_path: Path | None = None


def get_catalog() -> PartCatalog:
    """Lazily build and return the catalog. Cached after the first call."""
    global _catalog, _install_path
    if _catalog is not None:
        return _catalog
    install = find_install()
    if install is None:
        raise FileNotFoundError(
            "No KSP install found. Set the KSP_PATH environment variable to your KSP folder."
        )
    _install_path = install
    _catalog = build_catalog(install)
    return _catalog


def refresh_catalog() -> PartCatalog:
    """Force a re-walk of the install (bypassing the disk cache)."""
    global _catalog
    install = find_install()
    if install is None:
        raise FileNotFoundError("No KSP install found.")
    _catalog = build_catalog(install, use_cache=False)
    return _catalog
