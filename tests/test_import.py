"""The plan importer: DXF floor plans become design models that load and pass the checks."""
import json

import pytest
from conftest import EXAMPLE, ROOT, SKILL, TEMPLATE
from plan_fixtures import DOORS, SLIDING, WINDOWS, make_plan

from conceptdesign import cli, rules
from conceptdesign.importer import import_plan
from conceptdesign.importer.recognise import clean_name, room_use
from conceptdesign.model import parse


def _drawn(design_path, tmp_path):
    """Build a design's drawings and return the path of its true-size DXF."""
    out = tmp_path / "out"
    assert cli.main(["build", str(design_path), "--out", str(out), "--skip-model"]) == 0
    return out / "drawings" / "model_1to1_metres.dxf"


def _shifted(rect, dx, dy):
    return [round(rect[0] + dx, 3), round(rect[1] + dy, 3), round(rect[2] + dx, 3), round(rect[3] + dy, 3)]


def _openings(level, dx=0.0, dy=0.0):
    return sorted((o["type"], _shifted(o["at"], dx, dy), o.get("hinge"), o.get("opens")) for o in level["openings"])


def test_round_trip_of_the_template(tmp_path):
    source = json.loads(TEMPLATE.read_text(encoding="utf-8"))["levels"][0]
    design, report = import_plan(_drawn(TEMPLATE, tmp_path))
    level = design["levels"][0]
    assert level["footprint"] == source["footprint"]
    assert sorted(level["walls"]) == sorted(source["walls"])
    # windows come back with default sills: compare where and what, not the heights
    assert _openings(level) == _openings(source)
    assert sorted(r["name"] for r in level["rooms"]) == sorted(r["name"] for r in source["rooms"])
    assert sorted(r["rect"] for r in level["rooms"]) == sorted(r["rect"] for r in source["rooms"])
    assert not [f for f in rules.run(parse(design)) if f.severity == "error"]


@pytest.mark.slow
def test_round_trip_of_the_example_ground_floor(tmp_path):
    source = json.loads(EXAMPLE.read_text(encoding="utf-8"))["levels"][0]
    design, report = import_plan(_drawn(EXAMPLE, tmp_path))
    level = design["levels"][0]
    # the true-size DXF and the importer both put the plan's corner at 0,0
    dx, dy = -source["footprint"][0][0], -source["footprint"][0][1]
    assert [_shifted(r, dx, dy) for r in source["footprint"]] == level["footprint"]
    assert sorted(_shifted(w, dx, dy) for w in source["walls"]) == sorted(level["walls"])
    assert _openings(source, dx, dy) == _openings(level)
    assert {r["name"] for r in level["rooms"]} == {r["name"] for r in source["rooms"]}
    assert report.stairs and any("separate" in w for w in report.warnings)


def test_hand_drafted_plan_in_millimetres(tmp_path):
    design, report = import_plan(make_plan(tmp_path / "plan.dxf"))
    level = design["levels"][0]
    assert design["building"]["exterior_wall"] == 0.25
    assert report.counts["footprint_m2"] == 84.0
    expected = sorted([("door", list(r), h, o) for r, h, o in DOORS] + [("window", list(r), None, None) for r in WINDOWS]
                      + [("sliding", list(r), None, None) for r in SLIDING])
    assert _openings(level) == expected
    names = {r["name"]: r["use"] for r in level["rooms"]}
    assert names["Living Room"] == "living" and names["Bedroom 1"] == "bedroom"
    assert names["Kitchen / Dining"] == "kitchen" and names["Bath"] == "bath"
    assert "Space 1" in names and "Sofa" not in str(names)
    model = parse(design)
    assert not [f for f in rules.run(model) if f.severity == "error"]


def test_units_are_guessed_for_a_unitless_file(tmp_path):
    design, report = import_plan(make_plan(tmp_path / "plan.dxf", units_code=0))
    assert any("guessed mm" in n for n in report.notes)
    assert design["building"]["exterior_wall"] == 0.25


def test_cli_writes_the_design_and_the_report(tmp_path, capsys):
    plan = make_plan(tmp_path / "plan.dxf")
    out = tmp_path / "project" / "design.json"
    assert cli.main(["import", str(plan), "--out", str(out), "--title", "Test house"]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["project"]["title"] == "Test house"
    assert json.loads((out.parent / "design.import.json").read_text(encoding="utf-8"))["counts"]["doors"] == 5
    assert cli.main(["check", str(out)]) == 0
    assert cli.main(["import", str(plan), "--out", str(out)]) == 2          # will not overwrite
    assert cli.main(["import", str(plan), "--add-to", str(out), "--level-id", "F1", "--elevation", "3.0"]) == 0
    design = json.loads(out.read_text(encoding="utf-8"))
    assert [lv["id"] for lv in design["levels"]] == ["G", "F1"]


def test_pdf_and_dwg_get_a_clear_message(tmp_path):
    for name in ("plan.pdf", "plan.dwg"):
        with pytest.raises(ValueError):
            import_plan(tmp_path / name)


@pytest.mark.parametrize("text,name,use", [
    ("MASTER BEDROOM\n14.2 m²", "Master Bedroom", "bedroom"),
    ("Kitchen", "Kitchen", "kitchen"),
    ("WC", "WC", "wc"),
    ("En-suite", "En-suite", "bath"),
    ("Living + kitchen", "Living + kitchen", "living"),
])
def test_room_names_and_uses(text, name, use):
    assert clean_name(text) == name
    assert room_use(name) == use


@pytest.mark.parametrize("text", ["12.5 m²", "3600 x 4200", "±0.00", "FFL +0.15", "UP"])
def test_numbers_are_not_room_names(text):
    assert clean_name(text) is None
