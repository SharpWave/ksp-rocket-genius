"""Tests for the KSP .cfg parser.

KSP's cfg format is line-based: each `key = value` assignment runs to end of line,
and `{` / `}` are typically on their own lines. Tests reflect this.
"""

import os
from pathlib import Path

import pytest

from app.ksp.cfg_parser import parse, parse_file


def test_parse_empty():
    assert parse("") == []
    assert parse("   \n\n   ") == []


def test_parse_simple_node():
    nodes = parse(
        """
        PART
        {
            name = foo
            mass = 1.5
        }
        """
    )
    assert len(nodes) == 1
    n = nodes[0]
    assert n.name == "PART"
    assert n.get_one("name") == "foo"
    assert n.get_float("mass") == 1.5


def test_strips_line_comments():
    nodes = parse(
        """
        PART
        {
            name = foo  // this is the name
            mass = 0.25 // = 0.5
            // entirely a comment
            cost = 100
        }
        """
    )
    n = nodes[0]
    assert n.get_one("name") == "foo"
    assert n.get_float("mass") == 0.25
    assert n.get_float("cost") == 100


def test_repeated_keys_become_lists():
    nodes = parse(
        """
        MODULE
        {
            atmosphereCurve
            {
                key = 0 320
                key = 1 250
                key = 6 0.001
            }
        }
        """
    )
    curve = nodes[0].find_first("atmosphereCurve")
    assert curve is not None
    assert curve.values["key"] == ["0 320", "1 250", "6 0.001"]


def test_nested_nodes():
    nodes = parse(
        """
        PART
        {
            name = liquidEngine2
            MODULE
            {
                name = ModuleEngines
                maxThrust = 215
                PROPELLANT
                {
                    name = LiquidFuel
                    ratio = 0.9
                }
                PROPELLANT
                {
                    name = Oxidizer
                    ratio = 1.1
                }
                atmosphereCurve
                {
                    key = 0 320
                }
            }
        }
        """
    )
    part = nodes[0]
    eng = part.find_first("MODULE")
    assert eng is not None
    assert eng.get_one("name") == "ModuleEngines"
    assert eng.get_float("maxThrust") == 215
    props = eng.find_all("PROPELLANT")
    assert len(props) == 2
    assert props[0].get_one("name") == "LiquidFuel"
    assert props[0].get_float("ratio") == 0.9


def test_multiple_top_level_nodes():
    nodes = parse(
        """
        PART
        {
            name = a
        }
        PART
        {
            name = b
        }
        RESOURCE_DEFINITION
        {
            name = LiquidFuel
            density = 0.005
        }
        """
    )
    assert [n.name for n in nodes] == ["PART", "PART", "RESOURCE_DEFINITION"]
    assert nodes[2].get_float("density") == 0.005


def test_value_with_internal_spaces():
    nodes = parse(
        """
        PART
        {
            title = LV-T45 "Swivel" Liquid Fuel Engine
        }
        """
    )
    assert nodes[0].get_one("title") == 'LV-T45 "Swivel" Liquid Fuel Engine'


def test_mm_patch_syntax_kept_as_node_name():
    nodes = parse(
        """
        @PART[liquidEngine2]:NEEDS[!RealFuels]
        {
            @mass = 1.6
        }
        """
    )
    assert len(nodes) == 1
    assert nodes[0].name.startswith("@PART")


def test_autoLOC_comment_after_value():
    # Real LV-T45 has: title = #autoLOC_500442 //#autoLOC_500442 = LV-T45 "Swivel" ...
    nodes = parse(
        """
        PART
        {
            title = #autoLOC_500442 //#autoLOC_500442 = LV-T45 "Swivel" Liquid Fuel Engine
        }
        """
    )
    assert nodes[0].get_one("title") == "#autoLOC_500442"


# --- Integration tests against the real KSP install ---

KSP_PATH = Path(os.environ.get("KSP_PATH", r"C:\Program Files (x86)\Steam\steamapps\common\Kerbal Space Program"))
SQUAD = KSP_PATH / "GameData" / "Squad"
HAS_KSP = SQUAD.exists()

ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install at expected path")


@ksp_only
def test_real_lvt45():
    nodes = parse_file(SQUAD / "Parts/Engine/liquidEngineLV-T45_v2/liquidEngineLV-T45_v2.cfg")
    parts = [n for n in nodes if n.name == "PART"]
    assert len(parts) == 1
    p = parts[0]
    assert p.get_one("name") == "liquidEngine2_v2"
    assert p.get_float("mass") == 1.5
    assert p.get_float("cost") == 1200
    # Find the ModuleEngines block.
    mods = [m for m in p.find_all("MODULE") if m.get_one("name") == "ModuleEngines"]
    assert len(mods) == 1
    eng = mods[0]
    assert eng.get_float("maxThrust") == 215
    curve = eng.find_first("atmosphereCurve")
    assert curve is not None
    assert curve.values["key"] == ["0 320", "1 250", "6 0.001"]


@ksp_only
def test_real_rapier_multimode():
    nodes = parse_file(SQUAD / "Parts/Engine/rapierEngine/rapierEngine.cfg")
    parts = [n for n in nodes if n.name == "PART"]
    assert len(parts) == 1
    p = parts[0]
    assert p.get_one("name") == "RAPIER"
    # MultiModeEngine + 2 ModuleEnginesFX with different engineIDs.
    mm = [m for m in p.find_all("MODULE") if m.get_one("name") == "MultiModeEngine"]
    assert len(mm) == 1
    fx = [m for m in p.find_all("MODULE") if m.get_one("name") == "ModuleEnginesFX"]
    assert len(fx) == 2
    ids = sorted(m.get_one("engineID") for m in fx)
    assert ids == ["AirBreathing", "ClosedCycle"]


@ksp_only
def test_real_bacc_srb():
    nodes = parse_file(SQUAD / "Parts/Engine/solidBoosterBACC/solidBoosterBACC.cfg")
    p = [n for n in nodes if n.name == "PART"][0]
    assert p.get_one("name") == "solidBooster1-1"
    # SRBs have a built-in SolidFuel RESOURCE node at the PART level.
    res = [r for r in p.find_all("RESOURCE") if r.get_one("name") == "SolidFuel"]
    assert len(res) == 1
    assert res[0].get_float("amount") == 820
    eng = [m for m in p.find_all("MODULE") if m.get_one("name") == "ModuleEngines"][0]
    assert eng.get_one("throttleLocked") == "True"


@ksp_only
def test_real_flt400_tank():
    nodes = parse_file(SQUAD / "Parts/FuelTank/Size1_Tanks/fuelTankT400.cfg")
    p = [n for n in nodes if n.name == "PART"][0]
    assert p.get_one("name") == "fuelTank"
    assert p.get_float("mass") == 0.25
    res = {r.get_one("name"): r.get_float("amount") for r in p.find_all("RESOURCE")}
    assert res == {"LiquidFuel": 180.0, "Oxidizer": 220.0}
