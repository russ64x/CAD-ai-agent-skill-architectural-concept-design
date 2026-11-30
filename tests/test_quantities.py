"""The take-off: quantities hand-checked on the template, waste factors, and the CSV export."""
import json
import math

import pytest
from conftest import EXAMPLE, TEMPLATE

from conceptdesign import areas, quantities as q
from conceptdesign.cli import main
from conceptdesign.model import ModelError, load, parse


def find(rows, item, level="G", category=None):
    hits = [r for r in rows if r["level"] == level and r["item"].startswith(item)
            and (category is None or r["category"] == category)]
    assert len(hits) == 1, (item, level, hits)
    return hits[0]


def test_template_wall_lengths_are_centreline_and_as_drawn():
    rows = q.rows(load(TEMPLATE))
    assert find(rows, "Exterior wall length")["quantity"] == pytest.approx(2 * 8.1 + 2 * 5.7)
    assert find(rows, "Interior partition length")["quantity"] == pytest.approx(5.4 + 3.0)


def test_template_opening_counts():
    rows = q.rows(load(TEMPLATE))
    doors = [r for r in rows if r["level"] == "G" and r["item"].startswith("Door")]
    windows = [r for r in rows if r["level"] == "G" and r["item"].startswith("Window")]
    assert sum(r["quantity"] for r in doors) == 3
    assert sum(r["quantity"] for r in windows) == 5
    assert find(rows, "Door 0.90 x 2.10 m (exterior)")["quantity"] == 1
    assert find(rows, "Door 0.80 x 2.10 m (interior)")["quantity"] == 1


def test_template_drywall_matches_a_hand_take_off():
    model = load(TEMPLATE)
    h = 2.9                                                  # one storey, no slab above
    faces = (2 * (4.7 + 5.4) + 2 * (3.0 + 3.3) + 2 * (3.0 + 2.0)) * h
    # the front door has one indoor face; the two interior doors have two each
    doors = 0.9 * 2.1 + 2 * 0.8 * 2.1 + 2 * 0.7 * 2.1
    windows = 2.0 * 1.3 + 1.6 * 1.3 + 1.2 * 1.05 + 1.4 * 1.2 + 0.6 * 0.6
    wall, ceiling = q.drywall(model, model.levels[0])
    assert wall == pytest.approx(faces - doors - windows)
    assert ceiling == pytest.approx(4.7 * 5.4 + 3.0 * 3.3 + 3.0 * 2.0)
    sheets = find(q.rows(model), "Boards")
    assert sheets["order_quantity"] == math.ceil((wall + ceiling) * 1.12 / 2.88)


def test_template_cladding_and_flat_roof():
    model = load(TEMPLATE)
    rows = q.rows(model)
    holes = 0.9 * 2.1 + 2.0 * 1.3 + 1.6 * 1.3 + 1.2 * 1.05 + 1.4 * 1.2 + 0.6 * 0.6
    assert find(rows, "Facade")["quantity"] == pytest.approx(round(28.8 * 2.9 - holes, 2))
    roof = find(rows, "Flat roof membrane")
    assert roof["quantity"] == pytest.approx(50.4)
    assert roof["order_quantity"] == pytest.approx(55.44)


def test_flooring_adds_up_to_the_area_schedule():
    model = load(EXAMPLE)
    for lv in model.levels:
        s = areas.schedule(lv)
        expected = sum(a for _room, a in s["rooms"]) + s["circulation"]
        assert sum(q.flooring(lv).values()) == pytest.approx(expected)


def test_gable_roof_area_includes_overhangs():
    model = load(EXAMPLE)                     # 11.4 x 7.2, ridge along x, 35 degrees, 0.5 overhang
    slope, triangles = q.gable(model)
    assert slope == pytest.approx(2 * 12.4 * 4.1 / math.cos(math.radians(35)))
    assert triangles == pytest.approx(7.2 * 3.6 * math.tan(math.radians(35)))
    assert find(q.rows(model), "Pitched roof", level="F")["quantity"] == pytest.approx(round(slope, 2))


def test_upper_level_wall_height_stops_under_the_slab(example):
    model = parse(example)
    ground, first = model.levels
    assert q.clear_height(model, ground) == pytest.approx(ground.height - q.SLAB)
    assert q.clear_height(model, first) == pytest.approx(first.height)


def test_stair_well_has_no_ceiling(example):
    model = parse(example)
    ground = model.levels[0]
    _, ceiling = q.drywall(model, ground)
    s = areas.schedule(ground)
    floor = sum(a for _room, a in s["rooms"]) + s["circulation"] + s["stairs"]
    assert ceiling == pytest.approx(floor - sum((st.rect[2] - st.rect[0]) * (st.rect[3] - st.rect[1])
                                                for st in ground.stairs_up))


def test_outside_rooms_get_no_drywall(template):
    model = parse(template)
    wall, ceiling = q.drywall(model, model.levels[0])
    template["levels"][0]["rooms"][2]["access"] = "outside"          # the bathroom
    template["levels"][0]["rooms"][2]["finish"] = "deck"
    outside = parse(template)
    wall2, ceiling2 = q.drywall(outside, outside.levels[0])
    assert ceiling - ceiling2 == pytest.approx(6.0)
    assert wall - wall2 > 2 * (3.0 + 2.0) * 2.9 - 3.0                   # its four faces, less openings
    assert "Decking" in {r["item"] for r in q.rows(outside)}


def test_exposed_lower_floor_counts_as_flat_roof(template):
    upper = json.loads(json.dumps(template["levels"][0]))
    upper.update(id="F", name="First floor", elevation=3.0, footprint=[[0.0, 0.0, 5.1, 6.0]], walls=[],
                 openings=[{"type": "window", "at": [2.4, 0.0, 4.4, 0.3]}],
                 rooms=[{"name": "Studio", "rect": [0.3, 0.3, 4.8, 5.7], "use": "study"}], furniture=[])
    upper.pop("entrance")
    template["levels"].append(upper)
    template["levels"][0]["height"] = 3.0
    model = parse(template)
    lower = find(q.rows(model), "Flat roof membrane (lower roof)")
    assert lower["quantity"] == pytest.approx(8.4 * 6.0 - 5.1 * 6.0)
    assert find(q.rows(model), "Flat roof membrane", level="F")["quantity"] == pytest.approx(5.1 * 6.0)


def test_waste_factors_come_from_the_design_then_the_caller(template):
    template["quantities"] = {"waste": {"drywall": 0.2, "flooring_wood": 0.0}}
    model = parse(template)
    rows = q.rows(model)
    assert find(rows, "Wall board")["waste_pct"] == 20
    wood = find(rows, "Wood flooring")
    assert wood["order_quantity"] == wood["quantity"]
    assert find(q.rows(model, {"drywall": 0.05}), "Wall board")["waste_pct"] == 5


def test_waste_settings_are_validated(template):
    template["quantities"] = {"waste": {"drywall": 1.5}}
    with pytest.raises(ModelError, match="quantities.waste.drywall"):
        parse(template)
    template["quantities"] = {"waste": {"carpet": 0.1}}
    assert any("quantities.waste.carpet" in w for w in parse(template).warnings)


def test_totals_add_the_levels():
    rows = q.rows(load(EXAMPLE))
    for item in ("Exterior wall length", "Wall board", "Wood flooring"):
        per_level = sum(r["quantity"] for r in rows if r["level"] != "ALL" and r["item"].startswith(item))
        assert find(rows, item, level="ALL")["quantity"] == pytest.approx(per_level, abs=0.02)


def test_quantities_command_and_csv(capsys):
    assert main(["quantities", str(TEMPLATE), "--format", "csv", "--waste", "drywall=0.2"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == ",".join(q.COLUMNS)
    assert 'G,"Ground floor","Drywall","Wall board, net of openings",m2,107.95,20,129.54' in lines
    with pytest.raises(SystemExit):
        main(["quantities", str(TEMPLATE), "--waste", "carpet=0.1"])
    assert main(["quantities", str(TEMPLATE), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["category"] == "Walls"


def test_build_writes_quantities_next_to_the_area_schedule(tmp_path):
    out = tmp_path / "out"
    assert main(["build", str(TEMPLATE), "--out", str(out), "--skip-drawings", "--skip-model"]) == 0
    assert (out / "area-schedule.csv").exists()
    text = (out / "quantities.csv").read_text(encoding="utf-8")
    assert text.startswith("level,level_name,category,item,unit,quantity,waste_pct,order_quantity\n")
    assert "Roof" in text and (out / "quantities.md").exists()
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["outputs"]["quantities"] == str(out / "quantities.csv")


def test_take_off_of_an_imported_dxf_plan(tmp_path):
    from conceptdesign.importer import import_plan
    from plan_fixtures import DOORS, PARTITIONS, SLIDING, WINDOWS, make_plan
    design, _report = import_plan(make_plan(tmp_path / "plan.dxf"))
    model = parse(design)
    rows = q.rows(model)
    # an L of 12 x 8 m less a 4 x 3 m notch, 0.25 m walls: 40 m outside, 39 m on the centreline
    assert find(rows, "Exterior wall length")["quantity"] == pytest.approx(39.0)
    partitions = sum(max(r[2] - r[0], r[3] - r[1]) for r in PARTITIONS)
    assert find(rows, "Interior partition length")["quantity"] == pytest.approx(partitions)
    count = {kind: sum(r["quantity"] for r in rows if r["level"] == "G" and r["item"].startswith(kind))
             for kind in ("Door", "Window", "Sliding door")}
    assert count == {"Door": len(DOORS), "Window": len(WINDOWS), "Sliding door": len(SLIDING)}
    assert find(rows, "Flat roof membrane")["quantity"] == pytest.approx(84.0)
    lv = model.levels[0]
    _wall, ceiling = q.drywall(model, lv)
    assert sum(q.flooring(lv).values()) == pytest.approx(ceiling)        # one storey, no stairs


def test_imperial_take_off_in_lf_and_sf():
    model = load(TEMPLATE)
    metric, imperial = q.rows(model), q.rows(model, units="imperial")
    ext_m, ext_ft = find(metric, "Exterior wall length"), find(imperial, "Exterior wall length")
    assert ext_ft["unit"] == "LF" and ext_ft["quantity"] == pytest.approx(ext_m["quantity"] / 0.3048, abs=0.01)
    ceil_m, ceil_ft = find(metric, "Ceiling board"), find(imperial, "Ceiling board")
    assert ceil_ft["unit"] == "SF" and ceil_ft["quantity"] == pytest.approx(ceil_m["quantity"] / 0.3048 ** 2, abs=0.01)
    assert find(imperial, "Boards 4 x 8 ft")["unit"] == "sheets"
    assert find(imperial, "Door 2'-11\" x 6'-11\" (exterior)")["quantity"] == 1     # 0.90 x 2.10 m
    assert not any(r["unit"] in ("m", "m2") for r in imperial)


def test_units_come_from_the_design_and_are_validated(template):
    template["quantities"] = {"units": "imperial"}
    assert find(q.rows(parse(template)), "Ceiling board")["unit"] == "SF"
    template["quantities"] = {"units": "furlongs"}
    with pytest.raises(ModelError):
        parse(template)


def test_ft_in():
    assert q.ft_in(0.9144) == "3'-0\""
    assert q.ft_in(2.032) == "6'-8\""
