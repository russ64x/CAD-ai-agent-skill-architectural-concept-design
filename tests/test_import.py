"""The plan importer: DXF floor plans become design models that load and pass the checks."""
import json

import pytest
from conftest import EXAMPLE, ROOT, SKILL, TEMPLATE
from plan_fixtures import DOORS, SLIDING, WINDOWS, make_plan, make_plan_pdf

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


def test_dwg_gets_a_clear_message(tmp_path):
    with pytest.raises(ValueError, match="DXF"):
        import_plan(tmp_path / "plan.dwg")


# ------------------------------------------------------------------------------------- PDF
def test_vector_pdf_without_layers(tmp_path):
    design, report = import_plan(make_plan_pdf(tmp_path / "plan.pdf"))
    level = design["levels"][0]
    assert any("1:50, read from the page text" in n for n in report.notes)
    assert design["building"]["exterior_wall"] == 0.25
    assert report.counts["footprint_m2"] == 84.0
    # without layers a sliding door looks like glazing: it comes back as a window
    expected = sorted([("door", list(r), h, o) for r, h, o in DOORS]
                      + [("window", list(r), None, None) for r in WINDOWS + SLIDING])
    assert _openings(level) == expected
    names = {r["name"]: r["use"] for r in level["rooms"]}
    assert names["Living Room"] == "living" and names["Kitchen / Dining"] == "kitchen"
    assert "Bedroom 1" in names and "Bath" in names
    assert not [f for f in rules.run(parse(design)) if f.severity == "error"]


def test_pdf_with_an_architects_scale(tmp_path):
    plan = make_plan_pdf(tmp_path / "plan.pdf", scale=48, title_scale="SCALE: 1/4\" = 1'-0\"")
    design, report = import_plan(plan)
    assert any("1:48" in n for n in report.notes)
    assert report.counts["footprint_m2"] == 84.0


def test_pdf_without_a_scale_asks_for_one(tmp_path):
    plan = make_plan_pdf(tmp_path / "plan.pdf", with_text=False)
    with pytest.raises(ValueError, match="--scale"):
        import_plan(plan)
    design, report = import_plan(plan, scale="1:50")
    assert report.counts["doors"] == 5 and report.counts["named_rooms"] == 0


def test_the_engines_own_pdf_sheet(tmp_path):
    """The engine's plan sheets keep their CAD layers in the PDF, so roles come from those."""
    out = tmp_path / "out"
    assert cli.main(["build", str(TEMPLATE), "--out", str(out), "--skip-model"]) == 0
    sheet = out / "drawings" / "pdf" / "A-101_ground-floor-plan.pdf"
    design, report = import_plan(sheet, scale="1:50")
    source = json.loads(TEMPLATE.read_text(encoding="utf-8"))["levels"][0]
    level = design["levels"][0]
    assert abs(report.counts["footprint_m2"] - 8.4 * 6.0) < 0.3
    assert [o[0] for o in _openings(level)] == [o[0] for o in _openings(source)]
    for got, want in zip(_openings(level), _openings(source)):
        assert all(abs(a - b) <= 0.02 for a, b in zip(got[1], want[1])), (got, want)


def test_scanned_pdf_is_refused(tmp_path):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(tmp_path / "scan.pdf")
    with pytest.raises(ValueError, match="scanned"):
        import_plan(tmp_path / "scan.pdf")


@pytest.mark.parametrize("text,ratio", [("1:100", 100), ("1/50", 50), ("200", 200),
                                        ("1/4\"=1'-0\"", 48), ("1/8\" = 1'-0\"", 96), ("3/16\"=1'", 64)])
def test_scales(text, ratio):
    from conceptdesign.importer.pdf_reader import parse_scale
    assert parse_scale(text) == ratio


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


@pytest.mark.parametrize("text, name", [
    ("9' - 0\" CLG\nPRIMARY BEDROOM", "Primary Bedroom"),
    ("OUTDOOR\nLIVING\n9' - 0\" CLG", "Outdoor Living"),
    ("OPT.\nGOURMET\nKITCHEN", "Gourmet Kitchen"),
    ("W.C.", "W.C."),
    ("2-CAR GARAGE", "2-Car Garage"),
    ("Bed 1", "Bed 1"),
])
def test_revit_room_labels(text, name):
    assert clean_name(text) == name


@pytest.mark.parametrize("text", ["B1", "1R1S", "36x60", "A1.500", "OPT. 2868", "16080 OGD", "8' - 0\" CLG"])
def test_tags_and_ceiling_notes_are_not_room_names(text):
    assert clean_name(text) is None


def test_door_swing_drawn_as_straight_lines():
    import math
    from conceptdesign.importer.drawing import Drawing
    from conceptdesign.importer.pdf_reader import _dedupe, _polyline_arcs
    dr = Drawing()
    pts = [(0.9 * math.cos(math.radians(a)), 0.9 * math.sin(math.radians(a))) for a in range(0, 91, 9)]
    for a, b in zip(pts, pts[1:]):
        dr.segments += [(*a, *b, "other"), (*a, *b, "other")]     # Revit plots each line twice
    dr.segments.append((5.0, 0.0, 5.2, 0.0, "other"))              # an unrelated short line stays
    _dedupe(dr)
    assert _polyline_arcs(dr) == 1
    assert abs(dr.arcs[0].radius - 0.9) < 0.01
    assert dr.segments == [(5.0, 0.0, 5.2, 0.0, "other")]


def test_imperial_plan_defaults_to_imperial_take_off(tmp_path):
    plan = make_plan_pdf(tmp_path / "plan.pdf", scale=48, title_scale="SCALE: 1/4\" = 1'-0\"")
    design, _ = import_plan(plan)
    assert design["quantities"] == {"units": "imperial"}
    assert all(op["head"] == 2.032 for op in design["levels"][0]["openings"] if op["type"] == "door")
    metric, _ = import_plan(make_plan(tmp_path / "plan.dxf"))
    assert "quantities" not in metric
