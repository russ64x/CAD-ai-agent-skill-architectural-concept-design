"""Read a DXF floor plan into a neutral Drawing, in metres.

Roles come from layer names. The defaults cover the AIA / NCS names (A-WALL, A-DOOR, A-GLAZ,
A-FLOR-STRS, A-AREA-IDEN) and common plain names (WALLS, DOORS, WINDOWS, STAIRS, ROOM NAMES).
Extra rules from the command line are tried first, as `role=regex`.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from .drawing import ROLES, Arc, Drawing, Label

# $INSUNITS code -> (name, metres per unit)
INSUNITS = {1: ("in", 0.0254), 2: ("ft", 0.3048), 4: ("mm", 0.001), 5: ("cm", 0.01), 6: ("m", 1.0),
            14: ("dm", 0.1)}
UNIT_NAMES = {"in": 0.0254, "ft": 0.3048, "mm": 0.001, "cm": 0.01, "m": 1.0, "dm": 0.1}

# (role, pattern) tried in order; "ignore" drops the entity
DEFAULT_RULES = [
    ("ignore", r"dim|patt|hatch|poche|furn|fixt|equip|grid|ttlb|title|border|frame|nplt|defpoints|elev|sect"
               r"|site|plnt|roof|ceil|elec|plmb|hvac|mech|struct|revc|viewport"),
    ("door", r"door|^a-dr\b|tuer|porte|puert"),
    ("window", r"glaz|window|wind|wndw|fenst|fenet|ventan"),
    ("stair", r"strs|stair|treppe|escal"),
    ("wall", r"wall|wand|\bmur|muro|cloison"),
    ("text", r"iden|room|name|text|anno|label|tag|area"),
]
BLOCK_RULES = [("door", r"door|dr\d|porte|tuer"), ("window", r"window|wind|wndw|glaz|fenst"),
               ("stair", r"stair|strs")]


class Classifier:
    def __init__(self, extra=None):
        self.rules = [(role, re.compile(pat, re.I)) for role, pat in (extra or [])]
        self.rules += [(role, re.compile(pat, re.I)) for role, pat in DEFAULT_RULES]
        self.blocks = [(role, re.compile(pat, re.I)) for role, pat in BLOCK_RULES]
        self.seen = {}

    def layer(self, name):
        if name not in self.seen:
            self.seen[name] = next((role for role, pat in self.rules if pat.search(name)), "other")
        return self.seen[name]

    def role(self, layer, block=None):
        role = self.layer(layer)
        if role == "other" and block:
            role = next((r for r, pat in self.blocks if pat.search(block)), "other")
        return role


def parse_rules(items):
    """`role=regex` strings from the command line."""
    rules = []
    for item in items or []:
        role, _, pat = item.partition("=")
        role = role.strip().lower()
        if role not in ROLES + ("ignore",) or not pat:
            raise ValueError(f"--layer {item!r}: use ROLE=PATTERN with ROLE one of "
                             f"{', '.join(ROLES + ('ignore',))}")
        rules.append((role, pat))
    return rules


def _open(path):
    import ezdxf
    from ezdxf import recover
    try:
        return ezdxf.readfile(path), []
    except ezdxf.DXFStructureError:
        doc, auditor = recover.readfile(path)
        return doc, [f"the DXF had structure errors; read it in recovery mode ({len(auditor.fixes)} fixes)"]


def _guess_scale(doc):
    """Units for a unitless drawing, from the size of the modelspace extents."""
    from ezdxf import bbox
    box = bbox.extents(doc.modelspace(), fast=True)
    if not box.has_data:
        return "m", 1.0
    span = max(box.size.x, box.size.y)
    # a house plan is about 5 to 80 m across
    for name in ("mm", "cm", "in", "m"):
        if 4 <= span * UNIT_NAMES[name] <= 120:
            return name, UNIT_NAMES[name]
    return "m", 1.0


def _axis_rect(points):
    """The rectangle of a closed four-corner axis-aligned outline, else None."""
    pts = [(round(p[0], 9), round(p[1], 9)) for p in points]
    if len(pts) == 5 and pts[0] == pts[-1]:
        pts = pts[:4]
    if len(pts) != 4:
        return None
    for a, b in zip(pts, pts[1:] + pts[:1]):
        if abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6:
            return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    r = (min(xs), min(ys), max(xs), max(ys))
    return r if r[2] > r[0] and r[3] > r[1] else None


def _label_center(e):
    from ezdxf import bbox
    try:
        box = bbox.extents([e], fast=False)
        if box.has_data:
            return (box.center.x, box.center.y)
    except Exception:            # pragma: no cover - depends on fonts
        pass
    p = e.dxf.insert
    return (p.x, p.y)


def read(path, units=None, rules=None, window=None):
    """Read a DXF file. `units` overrides the file's units; `window` (x0, y0, x1, y1, in the
    file's own units) keeps only what lies inside it."""
    path = Path(path)
    doc, notes = _open(str(path))
    cls = Classifier(rules)
    code = doc.header.get("$INSUNITS", 0)
    if units:
        name, k = units, UNIT_NAMES[units]
        notes.append(f"units set to {name} on the command line")
    elif code in INSUNITS:
        name, k = INSUNITS[code]
        notes.append(f"units {name}, from the file header")
    else:
        name, k = _guess_scale(doc)
        notes.append(f"the file declares no units; guessed {name} from the drawing size (use --units to set them)")
    dr = Drawing(source=path.name, units=name, scale=k, notes=notes, imperial=name in ("in", "ft"))
    skipped = {}

    def inside(*pts):
        if window is None:
            return True
        return all(window[0] <= p[0] <= window[2] and window[1] <= p[1] <= window[3] for p in pts)

    def P(v):
        return (v[0] * k, v[1] * k)

    def add_arc(e, role):
        try:
            pts = [P(v) for v in e.flattening(0.01 / k)]
        except Exception:
            return
        if len(pts) < 3 or not inside(*[(p[0] / k, p[1] / k) for p in pts]):
            return
        if e.dxftype() == "ARC":
            c = P(e.ocs().to_wcs(e.dxf.center))
        else:
            c = P(e.dxf.center)
        r = math.dist(c, pts[0])
        dr.arcs.append(Arc(c, r, pts, role))

    def visit(e, role_layer, block=None, depth=0):
        t = e.dxftype()
        layer = e.dxf.get("layer", "0")
        if layer == "0" and role_layer is not None:
            layer = role_layer
        role = cls.role(layer, block)
        if t == "INSERT":
            name = e.dxf.name
            for a in e.attribs:
                visit(a, layer, name, depth + 1)
            if depth > 8:
                return
            try:
                for sub in e.virtual_entities():
                    visit(sub, layer, name, depth + 1)
            except Exception:
                skipped["INSERT (could not explode)"] = skipped.get("INSERT (could not explode)", 0) + 1
            return
        if role == "ignore":
            return
        if t == "LINE":
            a, b = e.dxf.start, e.dxf.end
            if inside(a, b) and (a.x, a.y) != (b.x, b.y):
                dr.segments.append((*P(a), *P(b), role))
        elif t in ("LWPOLYLINE", "POLYLINE"):
            if t == "POLYLINE" and not (e.is_2d_polyline or e.is_3d_polyline):
                skipped[f"{t} mesh"] = skipped.get(f"{t} mesh", 0) + 1
                return
            pts = [(v[0], v[1]) for v in (e.get_points("xy") if t == "LWPOLYLINE" else
                                          [vx.dxf.location for vx in e.vertices])]
            bulges = e.has_arc if t == "LWPOLYLINE" else any(vx.dxf.bulge for vx in e.vertices)
            closed = e.closed if t == "LWPOLYLINE" else e.is_closed
            if closed and not bulges and (r := _axis_rect(pts)) and inside(r[:2], r[2:]):
                dr.rects.append(((r[0] * k, r[1] * k, r[2] * k, r[3] * k), role))
                return
            for sub in e.virtual_entities():
                visit(sub, layer, block, depth + 1)
        elif t in ("ARC", "ELLIPSE"):
            add_arc(e, role)
        elif t == "HATCH" and role == "wall":
            from ezdxf import path as zpath
            for p in zpath.from_hatch(e):
                pts = [(v.x, v.y) for v in p.flattening(0.01 / k)]
                if (r := _axis_rect(pts)) and inside(r[:2], r[2:]):
                    dr.rects.append(((r[0] * k, r[1] * k, r[2] * k, r[3] * k), role))
                else:
                    for a, b in zip(pts, pts[1:]):
                        if inside(a, b) and a != b:
                            dr.segments.append((*P(a), *P(b), role))
        elif t in ("TEXT", "MTEXT", "ATTRIB"):
            text = e.plain_text() if t != "MTEXT" else e.plain_text(split=False)
            text = (text or "").strip()
            at = _label_center(e)
            if text and inside(at):
                dr.labels.append(Label(text, P(at), role, layer))
        elif t in ("DIMENSION", "HATCH", "POINT", "VIEWPORT", "LEADER", "MLEADER"):
            return
        else:
            skipped[t] = skipped.get(t, 0) + 1

    for e in doc.modelspace():
        visit(e, None)
    dr.layers = dict(sorted(cls.seen.items()))
    if skipped:
        dr.notes.append("skipped " + ", ".join(f"{n} {t}" for t, n in sorted(skipped.items())))
    return dr
