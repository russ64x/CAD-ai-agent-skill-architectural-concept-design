"""Material quantities: a concept-stage take-off measured from the same geometry as the drawings.

Rows cover wall lengths, door and window counts, drywall, flooring, cladding and roofing. Each row
has a net quantity, a waste factor and an order quantity (net x (1 + waste), rounded up for items
bought by the piece). Quantities are in metres and square metres, or with `units="imperial"` (or
`"units": "imperial"` in the design's `quantities` block) in linear feet (LF) and square feet (SF),
with opening sizes in feet and inches and drywall counted in 4 x 8 ft boards.

How things are measured:

- Wall length is the length of each wall rectangle along its long axis. Exterior walls meet
  without overlaps, so their total is the centreline perimeter. Partitions are counted as drawn.
- Drywall covers every wall face that looks into an indoor room or circulation, from floor to
  ceiling, less the openings in it, plus the ceilings. Faces of terraces and other outside rooms
  are left out. Jambs, reveals and skirting are not measured.
- Flooring is the net room area from the area schedule, grouped by finish. Circulation takes the
  level's finish. Stairs are not floored.
- Cladding is the outside face of the exterior walls, storey height, less the openings, plus the
  gable triangles of a gable roof.
- Roofing is the sloped area of a gable roof including its overhangs, or the top floor's
  footprint for a flat roof. Parts of a lower floor that no upper floor covers count as flat roof.
"""
from __future__ import annotations

import math

from . import areas
from . import geometry as g

SLAB = 0.25                       # floor slab under an upper level (matches the drawings)
ROOF_T = 0.25
SHEET = (1.2, 2.4)                # drywall board, metres
SHEET_FT = (4, 8)                 # drywall board in imperial take-offs, feet
FT = 0.3048
UNITS = ("metric", "imperial")
DEFAULT_WASTE = {
    "drywall": 0.12,
    "flooring_wood": 0.10,
    "flooring_tile": 0.12,
    "flooring_stone": 0.10,
    "flooring_concrete": 0.05,
    "flooring_deck": 0.10,
    "cladding": 0.10,
    "roofing": 0.10,
}
FINISH_NAMES = {"wood": "Wood flooring", "tile": "Tile flooring", "stone": "Stone flooring",
                "concrete": "Concrete floor finish", "deck": "Decking"}
OPENING_NAMES = {"door": "Door", "sliding": "Sliding door", "opening": "Cased opening", "window": "Window"}
CATEGORIES = ("Walls", "Openings", "Drywall", "Flooring", "Cladding", "Roof")
_E = 1e-3                         # probe offset from a wall face


def waste_factors(model, overrides=None):
    """The default waste factors, then the design's `quantities.waste`, then explicit overrides."""
    out = dict(DEFAULT_WASTE)
    out.update(getattr(model, "waste", None) or {})
    out.update(overrides or {})
    return out


def clear_height(model, lv):
    """Floor to ceiling: an upper level's slab hangs inside the storey below it."""
    above = [b for b in model.levels if b.z > lv.z]
    return lv.height - SLAB if above else lv.height


def _hit(rects, p):
    return any(r[0] < p[0] < r[2] and r[1] < p[1] < r[3] for r in rects)


def _outdoor(room):
    return room.access == "outside" or room.use == "terrace"


def wall_faces(model, lv):
    """Indoor wall faces of one level: [(length, owner, opening or None)].

    `owner` is the room the face looks into, or None for circulation. A face is split wherever
    another wall, opening, room or footprint edge starts or ends, so each piece is uniform."""
    walls = lv.all_walls
    rooms = [(room, room.regions) for room in lv.rooms]
    cuts = walls + [o.rect for o in lv.openings] + list(lv.footprint) + [r for _, regs in rooms for r in regs]
    out = []
    for w in walls:
        for side in g.SIDES:
            if side in ("N", "S"):
                fixed, lo, hi, axis = (w[3] if side == "N" else w[1]), w[0], w[2], 0
                stops = [v for c in cuts for v in (c[0], c[2])]
            else:
                fixed, lo, hi, axis = (w[2] if side == "E" else w[0]), w[1], w[3], 1
                stops = [v for c in cuts for v in (c[1], c[3])]
            dx, dy = g.DIRS[side]
            pts = sorted({lo, hi, *(v for v in stops if lo < v < hi)})
            for a, b in zip(pts, pts[1:]):
                if b - a < 1e-6:
                    continue
                m = (a + b) / 2
                base = (m, fixed) if axis == 0 else (fixed, m)
                outside = (base[0] + dx * _E, base[1] + dy * _E)
                inside = (base[0] - dx * _E, base[1] - dy * _E)
                if not _hit(lv.footprint, outside) or _hit(walls, outside):
                    continue
                owner = next((room for room, regs in rooms if _hit(regs, outside)), None)
                if owner is not None and _outdoor(owner):
                    continue
                opening = next((o for o in lv.openings if _hit([o.rect], inside)), None)
                out.append((b - a, owner, opening))
    return out


def _cut_height(opening, h):
    return 0.0 if opening is None else max(0.0, min(opening.head, h) - opening.sill)


def drywall(model, lv):
    """(wall board area, ceiling area) in m² for one level, before waste."""
    h = clear_height(model, lv)
    wall = sum(length * (h - _cut_height(o, h)) for length, _owner, o in wall_faces(model, lv))
    s = areas.schedule(lv)
    floor = sum(a for room, a in s["rooms"] if not _outdoor(room)) + s["circulation"] + s["stairs"]
    void = sum(g.area(st.rect) for st in lv.stairs_up)          # open to the stair well above
    return wall, max(0.0, floor - void)


def flooring(lv):
    """Finish -> net floor area for one level."""
    s = areas.schedule(lv)
    out = {}
    for room, a in s["rooms"]:
        out[room.finish] = out.get(room.finish, 0.0) + a
    if s["circulation"] > 0:
        out[lv.finish] = out.get(lv.finish, 0.0) + s["circulation"]
    return out


def is_exterior(lv, opening):
    ext = [w for w, _ in lv.ext_walls]
    return any(g.overlap(opening.rect, w, 0.01) for w in ext)


def ft_in(m):
    """Metres as feet and whole inches: 0.914 -> 3'-0\"."""
    inches = round(m / 0.0254)
    return f"{inches // 12}'-{inches % 12}\""


def openings(lv, imperial=False):
    """(name, size label, exterior?) -> count, for one level."""
    out = {}
    for o in lv.openings:
        h = o.head - o.sill
        size = f"{ft_in(o.width)} x {ft_in(h)}" if imperial else f"{o.width:.2f} x {h:.2f} m"
        key = (OPENING_NAMES[o.kind], size, is_exterior(lv, o))
        out[key] = out.get(key, 0) + 1
    return out


def cladding(model, lv):
    """Outside face of the exterior walls in m², storey height, less openings."""
    above = [b for b in model.levels if b.z > lv.z]
    h = (min(b.z for b in above) - lv.z) if above else lv.height
    perimeter = sum(b - a for _side, _fixed, a, b in g.outline_edges(lv.footprint))
    holes = sum(o.width * (min(o.head, h) - o.sill) for o in lv.openings if is_exterior(lv, o))
    return max(0.0, perimeter * h - holes)


def gable(model):
    """(sloped roof area incl. overhangs, two gable triangles) in m² for a gable roof."""
    x0, y0, x1, y1 = model.bbox
    o = model.roof.get("overhang", 0.5)
    tan = math.tan(math.radians(model.roof.get("pitch", 30)))
    along, across = ((x1 - x0), (y1 - y0)) if model.roof["ridge"] == "x" else ((y1 - y0), (x1 - x0))
    half = across / 2
    slope = 2 * (along + 2 * o) * (half + o) / math.cos(math.atan(tan))
    triangles = across * half * tan            # two triangles, each across x rise / 2
    return slope, triangles


def roof_rows(model):
    """[(level, item, area)] for the main roof and exposed lower roofs."""
    rows = []
    top = model.top
    if model.roof["type"] == "gable":
        slope, _ = gable(model)
        rows.append((top, f"Pitched roof covering ({model.roof.get('pitch', 30):g}°, incl. overhangs)", slope))
    else:
        rows.append((top, "Flat roof membrane", top.built_area))
    for lv, above in zip(model.levels, model.levels[1:]):
        exposed = lv.built_area - g.union_area([i for r in lv.footprint for a in above.footprint
                                                 if (i := g.intersection(r, a))])
        if exposed > 0.01:
            rows.append((lv, "Flat roof membrane (lower roof)", exposed))
    return rows


def _row(lv, category, item, unit, qty, waste=0.0, whole=False):
    order = qty * (1 + waste)
    order = math.ceil(order - 1e-9) if whole else round(order, 2)
    return {"level": lv.id if lv else "ALL", "level_name": lv.name if lv else "All levels",
            "category": category, "item": item, "unit": unit, "quantity": round(qty, 2),
            "waste_pct": round(waste * 100, 1), "order_quantity": order}


def rows(model, waste=None, units=None):
    """Every take-off row, level by level, then totals for all levels."""
    units = units or getattr(model, "units", "metric") or "metric"
    if units not in UNITS:
        raise ValueError(f"units must be one of {', '.join(UNITS)}")
    imp = units == "imperial"
    LEN, AREA = ("LF", "SF") if imp else ("m", "m2")

    def ln(m):
        return m / FT if imp else m

    def ar(m2):
        return m2 / FT ** 2 if imp else m2

    w = waste_factors(model, waste)
    sheet = SHEET_FT[0] * SHEET_FT[1] * FT ** 2 if imp else SHEET[0] * SHEET[1]
    board = f"Boards {SHEET_FT[0]} x {SHEET_FT[1]} ft" if imp else f"Boards {SHEET[0]:g} x {SHEET[1]:g} m"
    thick = f'{model.exterior_wall / 0.0254:.1f}"'.replace('.0"', '"') if imp else f"{model.exterior_wall:g} m"
    out = []
    for lv in model.levels:
        ext = sum(g.length(r) for r, _ in lv.ext_walls)
        out.append(_row(lv, "Walls", f"Exterior wall length ({thick})", LEN, ln(ext)))
        if lv.walls:
            out.append(_row(lv, "Walls", "Interior partition length", LEN, ln(sum(g.length(r) for r in lv.walls))))
        labels = {f"{name} {size} ({'exterior' if ext else 'interior'})": n
                  for (name, size, ext), n in openings(lv, imp).items()}
        for label, n in sorted(labels.items()):
            out.append(_row(lv, "Openings", label, "ea", n, whole=True))
        wall, ceiling = drywall(model, lv)
        out.append(_row(lv, "Drywall", "Wall board, net of openings", AREA, ar(wall), w["drywall"]))
        out.append(_row(lv, "Drywall", "Ceiling board", AREA, ar(ceiling), w["drywall"]))
        out.append(_row(lv, "Drywall", board, "sheets", (wall + ceiling) / sheet, w["drywall"], whole=True))
        for finish, a in sorted(flooring(lv).items()):
            out.append(_row(lv, "Flooring", FINISH_NAMES[finish], AREA, ar(a), w[f"flooring_{finish}"]))
        clad = cladding(model, lv)
        if lv is model.top and model.roof["type"] == "gable":
            clad += gable(model)[1]
        out.append(_row(lv, "Cladding", f"Facade ({model.facade}), net of openings", AREA, ar(clad), w["cladding"]))
    for lv, item, a in roof_rows(model):
        out.append(_row(lv, "Roof", item, AREA, ar(a), w["roofing"]))
    # totals across levels, in the order the rows first appear
    totals = {}
    for r in out:
        key = (r["category"], r["item"], r["unit"])
        t = totals.setdefault(key, {"quantity": 0.0, "waste": r["waste_pct"] / 100, "whole": r["unit"] in ("ea", "sheets")})
        t["quantity"] += r["quantity"]
    order = {cat: k for k, cat in enumerate(CATEGORIES)}
    keys = sorted(enumerate(totals), key=lambda e: (order[e[1][0]], e[1][1] if e[1][0] == "Openings" else e[0]))
    for _, (cat, item, unit) in keys:
        t = totals[(cat, item, unit)]
        out.append(_row(None, cat, item, unit, t["quantity"], t["waste"], t["whole"]))
    return out


COLUMNS = ("level", "level_name", "category", "item", "unit", "quantity", "waste_pct", "order_quantity")


def _num(r):
    return f'{r["quantity"]:.0f}' if r["unit"] == "ea" else f'{r["quantity"]:.2f}'


def csv(model, waste=None, units=None):
    lines = [",".join(COLUMNS)]
    for r in rows(model, waste, units):
        item = r["item"].replace('"', '""')
        lines.append(f'{r["level"]},"{r["level_name"]}","{r["category"]}","{item}",{r["unit"]},'
                     f'{_num(r)},{r["waste_pct"]:g},{r["order_quantity"]:g}')
    return "\n".join(lines) + "\n"


def markdown(model, waste=None, units=None):
    lines = ["| Level | Category | Item | Unit | Net | Waste % | Order |", "|---|---|---|---|---:|---:|---:|"]
    for r in rows(model, waste, units):
        bold = "**" if r["level"] == "ALL" else ""
        lines.append(f'| {bold}{r["level_name"]}{bold} | {r["category"]} | {r["item"]} | {r["unit"]} | '
                     f'{_num(r)} | {r["waste_pct"]:g} | {r["order_quantity"]:g} |')
    lines.append("")
    lines.append("Concept-stage quantities measured from design.json. Check them against the final "
                 "construction drawings before ordering.")
    return "\n".join(lines) + "\n"
