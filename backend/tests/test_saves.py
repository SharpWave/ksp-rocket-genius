"""Tests for the KSP save-file unlocked-parts reader."""

import os
from pathlib import Path

import pytest

from app.ksp.install_locator import find_install
from app.ksp.saves import list_saves, load_unlocked_parts

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_SAVES = (
    INSTALL is not None
    and (INSTALL / "saves").is_dir()
    and any((p / "persistent.sfs").is_file() for p in (INSTALL / "saves").iterdir() if p.is_dir())
)
saves_only = pytest.mark.skipif(not HAS_SAVES, reason="No KSP saves found")


@saves_only
def test_list_saves_returns_at_least_one():
    saves = list_saves(INSTALL)
    assert len(saves) > 0
    assert "training" not in saves
    assert "scenarios" not in saves


@saves_only
def test_load_unlocked_parts_returns_a_set():
    saves = list_saves(INSTALL)
    if not saves:
        pytest.skip("No saves to test")
    unlocked = load_unlocked_parts(INSTALL, saves[0])
    # Either None (sandbox) or a set; if set, must be non-empty for a started career.
    assert unlocked is None or isinstance(unlocked, set)
    if isinstance(unlocked, set) and unlocked:
        # The starting parts should always be there.
        assert "mk1pod.v2" in unlocked or "mk1pod" in unlocked or any("pod" in p.lower() for p in unlocked)


@saves_only
def test_load_unlocked_parts_unknown_save_raises():
    with pytest.raises(FileNotFoundError):
        load_unlocked_parts(INSTALL, "nonexistent_save_xyz")
