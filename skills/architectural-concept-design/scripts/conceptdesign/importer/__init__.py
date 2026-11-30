"""Import an existing floor plan into a design model, so the rule checks and the drawing set run
on it. DXF and vector PDF readers both produce the neutral Drawing in drawing.py, and one
recogniser turns that into a level.
"""
from __future__ import annotations

import json
from pathlib import Path

from .drawing import Drawing
from .recognise import Options, recognise

__all__ = ["Drawing", "Options", "import_plan", "read_source", "dumps"]


def read_source(path, units=None, rules=None, window=None, page=1, scale=None, wall_width=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".dxf":
        from . import dxf_reader
        return dxf_reader.read(path, units=units, rules=rules, window=window)
    if suffix == ".pdf":
        from . import pdf_reader
        return pdf_reader.read(path, page=page, scale=scale, rules=rules, window=window, wall_width=wall_width)
    if suffix == ".dwg":
        raise ValueError("DWG is a closed format: save the plan as DXF from your CAD program "
                         "(or convert it with the free ODA File Converter), then import the DXF")
    raise ValueError(f"cannot import {path.suffix or 'this'} files: give a .dxf or vector .pdf floor plan")


def import_plan(path, *, title=None, level_id="G", level_name="Ground floor", elevation=0.0, height=3.0,
                units=None, rules=None, window=None, options=None, base=None, page=1, scale=None,
                wall_width=None):
    """Read a plan and return (design dict, report). With `base`, a design dict, the plan is
    added to it as a new level on top instead of starting a new model."""
    drawing = read_source(path, units=units, rules=rules, window=window, page=page, scale=scale,
                          wall_width=wall_width)
    level, building, report = recognise(drawing, options or Options(), level_id=level_id)
    if drawing.imperial:
        # US doors are 6'-8" high, not the metric 2.1 m
        for op in level["openings"]:
            if op["type"] in ("door", "sliding", "opening"):
                op["head"] = 2.032
    level.update({"id": level_id, "name": level_name, "elevation": elevation, "height": height})
    if base is None:
        design = {
            "schema_version": 1,
            "project": {"title": title or Path(path).stem.replace("_", " ").replace("-", " ").strip().title(),
                        "subtitle": f"Imported from {Path(path).name}",
                        "stage": "Existing plan, imported for review"},
            "building": {**building, "roof": {"type": "flat", "parapet": 0.5}},
            "levels": [level],
        }
        if drawing.imperial:
            design["quantities"] = {"units": "imperial"}
            report.notes.append("the plan is drawn in feet and inches, so take-offs default to LF and SF "
                                "(quantities.units)")
    else:
        design = base
        ids = {lv.get("id") for lv in design.get("levels", [])}
        if level_id in ids:
            raise ValueError(f"the design already has a level {level_id!r}: pick another --level-id")
        if any(lv.get("entrance") for lv in design.get("levels", [])):
            # only one entrance is needed; upper floors start at the stairs
            level.pop("entrance", None)
        design.setdefault("levels", []).append(level)
        design["levels"].sort(key=lambda lv: lv.get("elevation", 0.0))
        report.notes.append("added as a new level; its plan was moved so its footprint corner sits at 0,0. "
                            "Check that it lines up with the level below")
    return design, report


def dumps(design):
    """JSON with short lists of numbers kept on one line, like the templates."""
    def compact(v):
        if isinstance(v, list) and v and all(isinstance(a, (int, float)) and not isinstance(a, bool) for a in v):
            return True
        if isinstance(v, list) and v and all(compact(a) for a in v) and len(v) <= 4:
            return True
        return False

    def render(v, ind):
        pad = "  " * ind
        if isinstance(v, dict):
            if not v:
                return "{}"
            if ind >= 2 and all(not isinstance(a, dict) and (not isinstance(a, list) or compact(a)) for a in v.values()):
                return "{" + ", ".join(f"{json.dumps(k)}: {render(a, ind + 1)}" for k, a in v.items()) + "}"
            body = ",\n".join(f"{pad}  {json.dumps(k)}: {render(a, ind + 1)}" for k, a in v.items())
            return "{\n" + body + "\n" + pad + "}"
        if isinstance(v, list):
            if not v:
                return "[]"
            if compact(v):
                return json.dumps(v, ensure_ascii=False)
            body = ",\n".join(f"{pad}  {render(a, ind + 1)}" for a in v)
            return "[\n" + body + "\n" + pad + "]"
        return json.dumps(v, ensure_ascii=False)

    return render(design, 0) + "\n"
