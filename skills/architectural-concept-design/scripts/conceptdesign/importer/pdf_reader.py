"""Read a vector PDF floor plan into a neutral Drawing, in metres.

A PDF has no units and usually no layers, so two things have to be recovered:

- **Scale.** From `--scale` (`1:100`, `1/4"=1'-0"`), else from the page text: a ratio like
  `1:100` or an architect's scale like `1/4" = 1'-0"`. PDF points are 1/72 inch.
- **Roles.** When the PDF keeps CAD layers (optional content), their names are classified like DXF
  layers. Otherwise lines are sorted by stroke weight: the heaviest weight that carries a real
  share of the drawing is the wall weight. Curves become arcs, which can be door swings wherever
  they are. Thin lines that run along a wall gap count as glazing.

Scanned PDFs (a picture of a plan) have no lines to read and are refused with a clear message.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from .drawing import Arc, Drawing, Label
from .dxf_reader import Classifier

PT = 0.0254 / 72          # metres per PDF point on paper


def parse_scale(text):
    """`1:100`, `1/100`, `100` or an architect's scale such as `1/4"=1'-0"` -> the ratio (100.0)."""
    s = text.strip().replace(" ", "").replace("’", "'").replace("”", '"').replace("''", '"')
    m = re.fullmatch(r"(?:1[:/])?(\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(\d+(?:/\d+)?|\d+-\d+/\d+)\"=1'(?:-0\"?)?", s)
    if m:
        part = m.group(1)
        if "-" in part:
            whole, frac = part.split("-")
            inches = int(whole) + Fraction(frac)
        else:
            inches = Fraction(part)
        return float(12 / inches)
    raise ValueError(f"cannot read the scale {text!r}: use a ratio like 1:100 or an architect's scale "
                     "like 1/4\"=1'-0\"")


RATIO = re.compile(r"(?<![\d.])1\s*:\s*(\d{1,4})(?![\d.])")
IMPERIAL = re.compile(r"(\d+(?:/\d+)?|\d+-\d+/\d+)\s*[\"”]\s*=\s*1\s*['’]\s*-?\s*0?\s*[\"”]?")


def scales_in(text):
    found = [float(m) for m in RATIO.findall(text) if 10 <= int(m) <= 1000]
    for m in IMPERIAL.finditer(text):
        try:
            found.append(parse_scale(m.group(1) + "\"=1'-0\""))
        except ValueError:
            pass
    return found


def _bezier(p0, p1, p2, p3, n=8):
    out = []
    for k in range(n + 1):
        t = k / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def _circle(a, b, c):
    """The circle through three points, or None when they are in a line."""
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-12:
        return None
    sa, sb, sc = a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2
    ux = (sa * (b[1] - c[1]) + sb * (c[1] - a[1]) + sc * (a[1] - b[1])) / d
    uy = (sa * (c[0] - b[0]) + sb * (a[0] - c[0]) + sc * (b[0] - a[0])) / d
    return (ux, uy), math.dist((ux, uy), a)


def _square(a, b, tol=0.02):
    dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
    return dy <= tol * dx or dx <= tol * dy


def read(path, page=1, scale=None, rules=None, window=None, wall_width=None):
    """Read one page of a PDF. `window` is (x0, y0, x1, y1) in points from the page's top left."""
    import pymupdf

    path = Path(path)
    doc = pymupdf.open(str(path))
    if not 1 <= page <= doc.page_count:
        raise ValueError(f"{path.name} has {doc.page_count} page(s); --page {page} does not exist")
    pg = doc[page - 1]
    notes = []
    if doc.page_count > 1:
        notes.append(f"read page {page} of {doc.page_count} (use --page for another)")
    paths = pg.get_drawings()
    if not paths:
        if pg.get_images():
            raise ValueError("this page is a scanned image, not vector lines. Scanned plans are not read yet: "
                             "export the plan to PDF or DXF from the CAD program that drew it")
        raise ValueError("the page has no drawing on it")
    text = pg.get_text()
    if scale:
        ratio = parse_scale(str(scale))
        notes.append(f"scale 1:{ratio:g}, from the command line")
    else:
        found = scales_in(text)
        if not found:
            raise ValueError("found no drawing scale on the page: give it with --scale, for example --scale 1:100 "
                             "or --scale 1/4\"=1'-0\"")
        counts = Counter(found)
        ratio = counts.most_common(1)[0][0]
        notes.append(f"scale 1:{ratio:g}, read from the page text" +
                     (f" (it also names {', '.join(f'1:{v:g}' for v in counts if v != ratio)}; use --scale if "
                      "the plan is drawn at another)" if len(counts) > 1 else ""))
    k = PT * ratio
    height = pg.rect.height
    dr = Drawing(source=path.name, units="pt", scale=k, notes=notes, glazing_from_other=True)
    dr.imperial = bool(re.search(r"[\"”']", str(scale))) if scale else bool(IMPERIAL.search(text))

    def P(p):
        return (p[0] * k, (height - p[1]) * k)

    def inside(*pts):
        return window is None or all(window[0] <= p[0] <= window[2] and window[1] <= p[1] <= window[3] for p in pts)


    cls = Classifier(rules)
    layered = any(p.get("layer") for p in paths)
    if layered:
        notes.append("roles come from the PDF's layers")

    # stroke weight of the walls: the heaviest weight that carries at least 10% of square line length
    weight = Counter()
    for p in paths:
        if p.get("color") is None or not p.get("width"):
            continue
        for item in p["items"]:
            if item[0] == "l" and _square(item[1], item[2]):
                weight[round(p["width"], 2)] += math.dist(item[1], item[2])
            elif item[0] in ("re", "qu"):
                r = item[1].rect if item[0] == "qu" else item[1]
                weight[round(p["width"], 2)] += 2 * (r.width + r.height)
    total = sum(weight.values()) or 1
    if wall_width:
        wall_w = float(wall_width)
        notes.append(f"walls are the lines of {wall_w:g} pt and heavier, from the command line")
    else:
        heavy = [w for w, n in weight.items() if n >= 0.1 * total]
        wall_w = max(heavy) * 0.85 if heavy else 0.0
        if not layered:
            notes.append(f"walls are the lines of {max(heavy) if heavy else 0:g} pt, the heaviest common weight "
                         "(use --wall-width to change it)")

    for p in paths:
        width = p.get("width") or 0.0
        stroked = p.get("color") is not None
        fill = p.get("fill")
        if layered and p.get("layer"):
            role = cls.layer(p["layer"])
        elif stroked and width >= wall_w:
            role = "wall"
        else:
            role = "other"
        if role == "ignore":
            continue
        if not stroked and fill is not None and role != "wall":
            # filled shapes: dark rectangles are solid wall poche; other fills are text glyphs and symbols
            if sum(fill) / 3 > 0.6 or any(it[0] not in ("re", "qu") for it in p["items"]):
                continue
            role = "wall"
        curve = []
        for item in p["items"] + [("end",)]:
            if item[0] == "c":
                pts = _bezier(*item[1:5])
                if curve and math.dist(curve[-1], pts[0]) < 0.5:
                    curve += pts[1:]
                else:
                    if len(curve) > 2:
                        _arc(dr, curve, P, role, inside)
                    curve = pts
                continue
            if len(curve) > 2:
                _arc(dr, curve, P, role, inside)
            curve = []
            if item[0] == "l":
                a, b = item[1], item[2]
                if inside(a, b) and a != b:
                    dr.segments.append((*P(a), *P(b), role))
            elif item[0] in ("re", "qu"):
                r = item[1].rect if item[0] == "qu" else item[1]
                if item[0] == "qu" and not _is_axis_quad(item[1]):
                    q = item[1]
                    for a, b in ((q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul)):
                        if inside(a, b):
                            dr.segments.append((*P(a), *P(b), role))
                    continue
                if inside((r.x0, r.y0), (r.x1, r.y1)) and r.width > 0 and r.height > 0:
                    x0, y1 = P((r.x0, r.y0))
                    x1, y0 = P((r.x1, r.y1))
                    dr.rects.append(((x0, y0, x1, y1), role))

    for block in pg.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        lines = [" ".join(s["text"] for s in ln["spans"]).strip() for ln in block["lines"]]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        x0, y0, x1, y1 = block["bbox"]
        at = ((x0 + x1) / 2, (y0 + y1) / 2)
        if inside(at):
            dr.labels.append(Label("\n".join(lines), P(at), "text", ""))
    if not dr.labels and text.strip() == "":
        notes.append("the PDF has no selectable text (its text is drawn as shapes), so rooms are not named")
    dr.layers = dict(sorted(cls.seen.items())) if layered else {}
    _dedupe(dr)
    found = _polyline_arcs(dr)
    if found:
        notes.append(f"{found} door swing(s) drawn as short straight lines were read as arcs")
    _rebase(dr)
    return dr


def _dedupe(dr):
    """Drop segments drawn twice (Revit plots many lines twice, once per view layer)."""
    seen, out = set(), []
    for sg in dr.segments:
        a, b = (round(sg[0], 4), round(sg[1], 4)), (round(sg[2], 4), round(sg[3], 4))
        key = (min(a, b), max(a, b), sg[4])
        if key not in seen:
            seen.add(key)
            out.append(sg)
    dr.segments = out


def _polyline_arcs(dr, max_seg=0.4, min_segs=4):
    """Some CAD programs (Revit among them) plot a door swing as a chain of short straight lines
    instead of a curve. Chain short non-wall segments end to end and keep each chain that lies on
    a circle and turns through 45 to 190 degrees as an arc. Returns how many were found."""
    def key(p):
        return (round(p[0], 3), round(p[1], 3))

    short = [i for i, sg in enumerate(dr.segments)
             if sg[4] != "wall" and 1e-4 < math.dist(sg[:2], sg[2:4]) <= max_seg]
    ends = defaultdict(list)
    for i in short:
        sg = dr.segments[i]
        ends[key(sg[:2])].append(i)
        ends[key(sg[2:4])].append(i)
    used, remove, found = set(), set(), 0
    for i in short:
        if i in used:
            continue
        # walk both ways from segment i through points shared by exactly two short segments
        chain = [i]
        used.add(i)
        sg = dr.segments[i]
        pts = [sg[:2], sg[2:4]]
        for forward in (True, False):
            while True:
                tip = pts[-1] if forward else pts[0]
                nxt = [j for j in ends[key(tip)] if j not in used]
                if len(ends[key(tip)]) != 2 or len(nxt) != 1:
                    break
                j = nxt[0]
                used.add(j)
                chain.append(j)
                s2 = dr.segments[j]
                other = s2[2:4] if key(s2[:2]) == key(tip) else s2[:2]
                if forward:
                    pts.append(other)
                else:
                    pts.insert(0, other)
        if len(chain) < min_segs:
            continue
        fit = _circle(pts[0], pts[len(pts) // 2], pts[-1])
        if fit is None:
            continue
        center, radius = fit
        if not 0.3 <= radius <= 2.0:
            continue
        if not all(abs(math.dist(center, p) - radius) <= 0.04 * radius for p in pts):
            continue
        turn = 0.0
        for a, b in zip(pts, pts[1:]):
            da = math.atan2(b[1] - center[1], b[0] - center[0]) - math.atan2(a[1] - center[1], a[0] - center[0])
            turn += (da + math.pi) % (2 * math.pi) - math.pi
        if not 45 <= abs(math.degrees(turn)) <= 190:
            continue
        dr.arcs.append(Arc(center, radius, [tuple(p) for p in pts], "other"))
        remove.update(chain)
        found += 1
    dr.segments = [sg for i, sg in enumerate(dr.segments) if i not in remove]
    return found


def _rebase(dr):
    """Move the walls' lower left corner to 0,0. Page coordinates are rarely round numbers in
    metres, and snapping to the grid is only consistent from a round origin."""
    xs = [v for sg in dr.segments if sg[4] == "wall" for v in (sg[0], sg[2])] + \
         [v for r, role in dr.rects if role == "wall" for v in (r[0], r[2])]
    ys = [v for sg in dr.segments if sg[4] == "wall" for v in (sg[1], sg[3])] + \
         [v for r, role in dr.rects if role == "wall" for v in (r[1], r[3])]
    if not xs:
        return
    ox, oy = min(xs), min(ys)
    dr.segments = [(a - ox, b - oy, c - ox, d - oy, role) for a, b, c, d, role in dr.segments]
    dr.rects = [((r[0] - ox, r[1] - oy, r[2] - ox, r[3] - oy), role) for r, role in dr.rects]
    for arc in dr.arcs:
        arc.center = (arc.center[0] - ox, arc.center[1] - oy)
        arc.points = [(x - ox, y - oy) for x, y in arc.points]
    for lb in dr.labels:
        lb.at = (lb.at[0] - ox, lb.at[1] - oy)


def _is_axis_quad(q):
    return q.is_rectangular and (abs(q.ul.y - q.ur.y) < 1e-6 or abs(q.ul.x - q.ur.x) < 1e-6)


def _arc(dr, pts, P, role, inside):
    if not inside(pts[0], pts[-1]):
        return
    pts = [P(p) for p in pts]
    fit = _circle(pts[0], pts[len(pts) // 2], pts[-1])
    if fit is None:
        return
    center, radius = fit
    if all(abs(math.dist(center, p) - radius) <= 0.03 * radius for p in pts):
        dr.arcs.append(Arc(center, radius, pts, "other" if role == "wall" else role))
