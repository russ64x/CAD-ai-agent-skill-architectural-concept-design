"""Recognise a floor plan in a neutral Drawing and turn it into one design-model level.

The steps, each kept simple so a wrong guess is easy to see in the report:

1. Wall faces become wall rectangles: parallel wall lines 5 to 50 cm apart pair up, and thin
   closed rectangles on wall layers are taken as they are.
2. Gaps along a wall, up to 4 m, become openings. A door swing arc of the right radius makes a
   door (with hinge and swing), door-layer lines without an arc make a sliding door, glazing
   lines make a window, and an empty gap between two pieces of one wall makes an opening.
3. The outside is flood-filled up to the walls and openings; what it cannot reach is the
   footprint. Walls that face the outside are the exterior walls, which the engine regenerates,
   so only the partitions are kept.
4. Each enclosed space becomes a room, named from the text inside it.
"""
from __future__ import annotations

import bisect
import math
import re
import statistics
from collections import defaultdict, deque
from dataclasses import dataclass, field

from .. import geometry as g


@dataclass
class Options:
    snap: float = 0.01          # coordinates are rounded to this grid, in metres
    t_min: float = 0.05         # thinnest wall
    t_max: float = 0.5          # thickest wall
    min_open: float = 0.35      # narrower gaps in a wall are closed up
    max_open: float = 4.0       # wider gaps are not openings
    angle_tol: float = 1.0      # degrees off square still read as square


@dataclass
class Report:
    notes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    shift: tuple = (0.0, 0.0)
    stairs: list = field(default_factory=list)

    def as_dict(self):
        return {"counts": self.counts, "notes": self.notes, "warnings": self.warnings,
                "shift": list(self.shift), "stairs": [list(r) for r in self.stairs]}


USES = [
    ("living", r"living|lounge|family|great room|sitting|salon|wohn|den\b"),
    ("bedroom", r"bed|br\d|chambre|schlaf|guest room|nursery|master"),
    ("bath", r"bath|ensuite|en-suite|shower|bad\b"),
    ("wc", r"\bwc\b|toilet|powder|lav\b|lavatory|w\.c"),
    ("kitchen", r"kitchen|kitchenette|cuisine|kueche|küche"),
    ("dining", r"dining|dinette"),
    ("study", r"study|office|library|work"),
    ("laundry", r"laundry|wash"),
    ("utility", r"utility|mud"),
    ("closet", r"closet|wardrobe|\bw\.?i\.?c\b|robe|dressing"),
    ("storage", r"stor|pantry|cupboard|cellar|attic"),
    ("garage", r"garage|carport"),
    ("plant", r"plant|mech|boiler|furnace|electric|server"),
    ("terrace", r"terrace|porch|deck|patio|balcon|veranda|loggia|outdoor"),
    ("corridor", r"corridor|passage|gallery|landing"),
    ("hall", r"hall|entry|foyer|lobby|vestibule|entrance"),
]
NOT_NAME = re.compile(r"\b(m2|m²|sq|ft|sf|sqft|mm|cm|m|x|ffl|ssl|fl|lvl|el|h|up|dn|down)\b")


def snap(v, s):
    return round(round(v / s) * s, 6)


def _merge_lines(lines, gap):
    """Merge collinear overlapping or touching intervals: {c: [(a0, a1)]} -> [(c, a0, a1)]."""
    out = []
    for c, spans in lines.items():
        spans.sort()
        cur = list(spans[0])
        for a0, a1 in spans[1:]:
            if a0 <= cur[1] + gap:
                cur[1] = max(cur[1], a1)
            else:
                out.append((c, *cur))
                cur = [a0, a1]
        out.append((c, *cur))
    return sorted(out)


def _subtract(spans, cut):
    out = []
    for a0, a1 in spans:
        if cut[1] <= a0 or cut[0] >= a1:
            out.append((a0, a1))
            continue
        if cut[0] > a0:
            out.append((a0, cut[0]))
        if cut[1] < a1:
            out.append((cut[1], a1))
    return out


def _pair(lines, o):
    """Pair parallel lines (c, a0, a1) into walls (a0, c_low, a1, c_high), nearest partner first.
    A line already used as the upper face of a wall is not used again as a lower face."""
    lines = sorted(lines)
    cs = [ln[0] for ln in lines]
    used_up = defaultdict(list)
    walls = []
    for i, (c, a0, a1) in enumerate(lines):
        free = [(a0, a1)]
        for cut in used_up[i]:
            free = _subtract(free, cut)
        if not free:
            continue
        lo = bisect.bisect_left(cs, c + o.t_min - 1e-9)
        hi = bisect.bisect_right(cs, c + o.t_max + 1e-9)
        for j in range(lo, hi):
            c2, b0, b1 = lines[j]
            nxt = []
            for f0, f1 in free:
                s, e = max(f0, b0), min(f1, b1)
                if e - s > 0.02:
                    walls.append((s, c, e, c2))
                    used_up[j].append((s, e))
                    nxt += _subtract([(f0, f1)], (s, e))
                else:
                    nxt.append((f0, f1))
            free = nxt
            if not free:
                break
    return walls


def _same_band(a, b, tol):
    """Two wall rectangles run the same way along the same line with the same thickness."""
    if g.is_horizontal(a) != g.is_horizontal(b):
        return False
    if g.is_horizontal(a):
        return abs(a[1] - b[1]) <= tol and abs(a[3] - b[3]) <= tol
    return abs(a[0] - b[0]) <= tol and abs(a[2] - b[2]) <= tol


def _merge_rects(rects, tol):
    """Join wall rectangles that continue one another, and drop ones inside others."""
    rects = sorted(set(rects))
    changed = True
    while changed:
        changed = False
        rects = [r for k, r in enumerate(rects)
                 if not any(k != m and g.contains_rect(s, r, tol) and (s != r or m < k) for m, s in enumerate(rects))]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if not _same_band(a, b, tol):
                    continue
                if g.is_horizontal(a):
                    touch = min(a[2], b[2]) - max(a[0], b[0]) >= -tol
                    m = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                else:
                    touch = min(a[3], b[3]) - max(a[1], b[1]) >= -tol
                    m = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                if touch:
                    rects[i] = m
                    del rects[j]
                    changed = True
                    break
            if changed:
                break
    return rects


def _corner_fill(rects, tol):
    """Two walls meeting in an L leave the square at the corner empty: stretch the north-south
    wall over it, so the corner closes."""
    hs = [r for r in rects if g.is_horizontal(r)]
    vs = [r for r in rects if not g.is_horizontal(r)]
    grown = {}
    for h in hs:
        for v in vs:
            end = abs(h[0] - v[2]) <= tol or abs(h[2] - v[0]) <= tol
            side = abs(v[3] - h[1]) <= tol or abs(v[1] - h[3]) <= tol
            if end and side:
                sq = (v[0], h[1], v[2], h[3])
                if any(g.overlap(sq, r, tol) for r in rects):
                    continue
                # a T: the east-west wall goes on past the corner, so the square is part of it
                beyond = v[2] if abs(h[2] - v[0]) <= tol else v[0]
                through = any(_same_band(h, r, tol) and (abs(r[0] - beyond) <= tol or abs(r[2] - beyond) <= tol)
                              for r in hs if r is not h)
                key = h if through else v
                grown[key] = g.bbox([grown.get(key, key), sq])
    return [grown.get(r, r) for r in rects]


# ------------------------------------------------------------------------------- grid helpers
class Grid:
    """Coordinate-compressed cells over a set of rectangles."""

    def __init__(self, rects, pad=1.0):
        xs = {round(v, 6) for r in rects for v in (r[0], r[2])}
        ys = {round(v, 6) for r in rects for v in (r[1], r[3])}
        b = g.bbox(rects)
        xs |= {round(b[0] - pad, 6), round(b[2] + pad, 6)}
        ys |= {round(b[1] - pad, 6), round(b[3] + pad, 6)}
        self.xs, self.ys = sorted(xs), sorted(ys)
        self.nx, self.ny = len(self.xs) - 1, len(self.ys) - 1

    def span(self, r):
        i0 = bisect.bisect_left(self.xs, round(r[0], 6) - 1e-9)
        i1 = bisect.bisect_left(self.xs, round(r[2], 6) - 1e-9)
        j0 = bisect.bisect_left(self.ys, round(r[1], 6) - 1e-9)
        j1 = bisect.bisect_left(self.ys, round(r[3], 6) - 1e-9)
        return i0, i1, j0, j1

    def mark(self, rects):
        cells = set()
        for r in rects:
            i0, i1, j0, j1 = self.span(r)
            cells.update((i, j) for i in range(i0, i1) for j in range(j0, j1))
        return cells

    def cell_at(self, p):
        i = bisect.bisect_right(self.xs, p[0]) - 1
        j = bisect.bisect_right(self.ys, p[1]) - 1
        return (i, j) if 0 <= i < self.nx and 0 <= j < self.ny else None

    def rect(self, i, j):
        return (self.xs[i], self.ys[j], self.xs[i + 1], self.ys[j + 1])

    def area(self, cells):
        return sum((self.xs[i + 1] - self.xs[i]) * (self.ys[j + 1] - self.ys[j]) for i, j in cells)

    def flood(self, start, blocked, allowed=None):
        seen, todo = {start}, deque([start])
        while todo:
            i, j = todo.popleft()
            for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if (0 <= n[0] < self.nx and 0 <= n[1] < self.ny and n not in seen and n not in blocked
                        and (allowed is None or n in allowed)):
                    seen.add(n)
                    todo.append(n)
        return seen

    def components(self, cells):
        left, out = set(cells), []
        while left:
            start = next(iter(left))
            comp = self.flood(start, set(), allowed=left)
            left -= comp
            out.append(comp)
        return out

    def rects_of(self, cells):
        """A set of cells as a short list of rectangles: column runs, then joined sideways."""
        cols = defaultdict(list)
        for i, j in sorted(cells):
            runs = cols[i]
            if runs and runs[-1][1] == j:
                runs[-1][1] = j + 1
            else:
                runs.append([j, j + 1])
        rects = []
        open_ = {}
        for i in range(self.nx + 1):
            runs = {tuple(r) for r in cols.get(i, [])}
            for run in list(open_):
                if run not in runs:
                    i0 = open_.pop(run)
                    rects.append((self.xs[i0], self.ys[run[0]], self.xs[i], self.ys[run[1]]))
            for run in runs:
                open_.setdefault(run, i)
        return rects


# ------------------------------------------------------------------------------- openings
def _gaps(walls, o):
    """Gaps beyond the ends of walls: (rect, horizontal, collinear) for gaps up to max_open."""
    found = {}
    fills = []
    for w in walls:
        hz = g.is_horizontal(w)
        a0, a1 = (w[0], w[2]) if hz else (w[1], w[3])
        c0, c1 = (w[1], w[3]) if hz else (w[0], w[2])
        t = c1 - c0
        for direction in (1, -1):
            end = a1 if direction > 0 else a0
            best, hit = None, None
            for r in walls:
                if r is w:
                    continue
                r0, r1 = (r[0], r[2]) if hz else (r[1], r[3])
                q0, q1 = (r[1], r[3]) if hz else (r[0], r[2])
                if min(c1, q1) - max(c0, q0) < 0.5 * t:
                    continue
                d = (r0 - end) if direction > 0 else (end - r1)
                if d < -1e-6:
                    if (direction > 0 and r1 > end) or (direction < 0 and r0 < end):
                        d = 0.0
                    else:
                        continue
                if best is None or d < best:
                    best, hit = d, r
            if best is None or best <= 1e-6 or best > o.max_open:
                continue
            s, e = (end, end + best) if direction > 0 else (end - best, end)
            rect = (s, c0, e, c1) if hz else (c0, s, c1, e)
            rect = tuple(round(v, 6) for v in rect)
            if best < o.min_open:
                fills.append((w, rect))
                continue
            collinear = _same_band(w, hit, o.snap * 1.5) or (
                g.is_horizontal(hit) == hz and abs(g.thickness(hit) - t) <= 0.02)
            key = rect
            found[key] = (rect, hz, collinear or found.get(key, (None, None, False))[2])
    return list(found.values()), fills


def _door_arc(gap, hz, arcs):
    """The swing arc of a door in a gap: its centre sits at one end of the gap, and its radius
    is the gap width (one leaf) or half of it (two leaves)."""
    x0, y0, x1, y1 = gap
    width = (x1 - x0) if hz else (y1 - y0)
    t = (y1 - y0) if hz else (x1 - x0)
    best = None
    for arc in arcs:
        if arc.role in ("text", "window", "stair"):
            continue
        cx, cy = arc.center
        a, c = (cx, cy) if hz else (cy, cx)
        lo, hi = (x0, x1) if hz else (y0, y1)
        b0, b1 = (y0, y1) if hz else (x0, x1)
        if not (b0 - 0.25 <= c <= b1 + 0.25):
            continue
        for end in (lo, hi):
            if abs(a - end) > max(0.2, t):
                continue
            for leaves, r_ok in ((1, 0.65 * width <= arc.radius <= 1.2 * width),
                                 (2, 0.35 * width <= arc.radius <= 0.62 * width)):
                if not r_ok:
                    continue
                score = abs(arc.radius - width / leaves) + abs(a - end)
                if best is None or score < best[0]:
                    best = (score, arc, end == hi, leaves)
    return best


def _inside_any(gap, pts, pad):
    r = g.expand(gap, pad)
    return any(g.contains(r, p) for p in pts)


def _glazed(gap, hz, dr, along):
    """Without layers, glazing is a thin line that lies within the gap and spans most of it.
    Dimension and extension lines that run on through the gap do not count."""
    width = (gap[2] - gap[0]) if hz else (gap[3] - gap[1])
    box = g.expand(gap, 0.15)
    for sg in dr.segments:
        if sg[4] != "other" or not along(sg, hz):
            continue
        if not (g.contains(box, sg[:2]) and g.contains(box, sg[2:4])):
            continue
        if math.dist(sg[:2], sg[2:4]) >= 0.5 * width:
            return True
    return False


def _classify(gaps, dr, walls, o):
    def along(seg, hz):
        """Midpoints of lines that run along the wall (sliding leaves, glazing)."""
        x0, y0, x1, y1 = seg[:4]
        return abs(y1 - y0) <= abs(x1 - x0) * 0.05 if hz else abs(x1 - x0) <= abs(y1 - y0) * 0.05

    def mids(role, hz):
        pts = [((sg[0] + sg[2]) / 2, (sg[1] + sg[3]) / 2) for sg in dr.segments if sg[4] == role and along(sg, hz)]
        return pts + [g.center(r) for r, rl in dr.rects if rl == role]
    out, glazing = [], set()
    for gap, hz, collinear in gaps:
        found = _door_arc(gap, hz, dr.arcs)
        thin = [w for w in walls if g.contains_rect(g.expand(gap, 0.02), w) and g.is_horizontal(w) == hz]
        op = {"rect": gap, "hz": hz}
        if found:
            _, arc, at_end, leaves = found
            mx, my = arc.mid
            op["type"] = "door"
            op["leaves"] = leaves
            if hz:
                op["hinge"] = "E" if at_end else "W"
                op["opens"] = "N" if my > (gap[1] + gap[3]) / 2 else "S"
            else:
                op["hinge"] = "N" if at_end else "S"
                op["opens"] = "E" if mx > (gap[0] + gap[2]) / 2 else "W"
        elif _inside_any(gap, mids("window", hz), 0.05) or thin or \
                (dr.glazing_from_other and _glazed(gap, hz, dr, along)):
            op["type"] = "window"
            glazing.update(thin)
        elif _inside_any(gap, mids("door", hz), 0.05):
            op["type"] = "sliding"
        elif collinear:
            op["type"] = "opening"
        else:
            continue
        out.append(op)
    return out, glazing


# ------------------------------------------------------------------------------- rooms
def room_use(name):
    low = name.lower()
    return next((use for use, pat in USES if re.search(pat, low)), "other")


CEILING = re.compile(r"\b(clg|ceiling|soffit|aff|typ|u\.?n\.?o)\b", re.I)
OPTION = re.compile(r"^(opt\.?|optional)\s*", re.I)


def _noise(line):
    """Lines in a room label that are not its name: ceiling heights, dimensions, tags such as
    B1, 1R1S, 36x60 or 2868, and sheet references such as A1.500."""
    if CEILING.search(line) or re.search(r"\d\s*['\u2019\"\u201d]", line):
        return True
    words = re.findall(r"[A-Za-z\u00c0-\u00ff]+", OPTION.sub("", line))
    if not words:
        return True
    if re.search(r"\d", line) and not any(len(w) >= 4 for w in words) and room_use(line) == "other":
        return True
    return False


def clean_name(text):
    """The room name in a label, or None for areas, dimensions and level marks. A name split
    over several lines (OUTDOOR / LIVING) is joined; ceiling notes and tags around it are skipped."""
    found = []
    for line in re.split(r"[\n\r]+|\\P", text):
        line = " ".join(line.split())
        if not line:
            if found:
                break
            continue
        rest = NOT_NAME.sub("", line.lower())
        if not re.search(r"[a-z\u00e0-\u00ff]", rest) or _noise(line):
            if found:
                break
            continue
        found.append(line)
        if len(found) == 3:
            break
    if not found:
        return None
    line = " ".join(found)
    if line.isupper() and len(line) > 3:
        line = " ".join(w if "." in w or (len(w) <= 3 and not w.isalpha()) else
                        w.title() if "-" in w else w.capitalize() for w in line.split())
        line = re.sub(r"\bWc\b", "WC", line)
    return line[:40]


# ------------------------------------------------------------------------------- main
def recognise(dr, o=None, level_id="G"):
    o = o or Options()
    rep = Report(notes=list(dr.notes))
    s = o.snap
    tan = math.tan(math.radians(o.angle_tol))

    # 1. wall lines and rectangles
    hlines, vlines = defaultdict(list), defaultdict(list)
    skew = 0.0
    rects = []
    segs = [sg[:4] for sg in dr.segments if sg[4] == "wall"]
    for r, role in dr.rects:
        if role != "wall":
            continue
        if o.t_min - 1e-6 <= g.thickness(r) <= o.t_max + 1e-6:
            rects.append(tuple(snap(v, s) for v in r))
        else:
            x0, y0, x1, y1 = r
            segs += [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
    for x0, y0, x1, y1 in segs:
        dx, dy = x1 - x0, y1 - y0
        if abs(dy) <= tan * abs(dx):
            y = snap((y0 + y1) / 2, s)
            a, b = sorted((snap(x0, s), snap(x1, s)))
            if b > a:
                hlines[y].append((a, b))
        elif abs(dx) <= tan * abs(dy):
            x = snap((x0 + x1) / 2, s)
            a, b = sorted((snap(y0, s), snap(y1, s)))
            if b > a:
                vlines[x].append((a, b))
        else:
            skew += math.hypot(dx, dy)
    if skew:
        rep.warnings.append(f"{skew:.1f} m of wall lines are not square to the axes and were left out "
                            "(the design model has orthogonal walls only)")
    hl = _merge_lines(hlines, s / 2) if hlines else []
    vl = _merge_lines(vlines, s / 2) if vlines else []
    rects += [(a0, c0, a1, c1) for a0, c0, a1, c1 in _pair(hl, o)]
    rects += [(c0, a0, c1, a1) for a0, c0, a1, c1 in _pair(vl, o)]
    rects = [tuple(round(v, 6) for v in r) for r in rects if g.area(r) > 1e-6]
    if not rects:
        raise ValueError("no walls found: no parallel wall lines 5-50 cm apart on wall layers. "
                         "Check the layer names with --layer wall=PATTERN, or the units with --units")
    walls = _merge_rects(rects, s * 1.5)
    walls = _merge_rects(_corner_fill(walls, s * 1.5), s * 1.5)

    # 2. gaps in walls: close the narrow ones by stretching the wall, then read the rest
    for _ in range(4):
        _, fills = _gaps(walls, o)
        if not fills:
            break
        grown = {}
        for w, gap in fills:
            base = grown.get(w, w)
            grown[w] = g.bbox([base, gap])
        walls = _merge_rects([grown.get(w, w) for w in walls], s * 1.5)
    gaps, _ = _gaps(walls, o)
    openings, glazing = _classify(gaps, dr, walls, o)
    walls = [w for w in walls if w not in glazing]

    # 3. footprint: whatever the outside cannot reach
    barriers = walls + [op["rect"] for op in openings]
    grid = Grid(barriers)
    blocked = grid.mark(barriers)
    outside = grid.flood((0, 0), blocked)
    inside = {(i, j) for i in range(grid.nx) for j in range(grid.ny)} - outside
    comps = sorted(grid.components(inside),
                   key=lambda c: (-round(grid.area(c), 1), min(c)))
    if not comps:
        raise ValueError("the walls do not enclose any space: the outline has a gap wider than "
                         f"{o.max_open} m, or the walls are not on wall layers")
    main = comps[0]
    if len(comps) > 1:
        others = [c for c in comps[1:] if grid.area(c) > 2.0]
        if others:
            rep.warnings.append(f"found {len(others) + 1} separate buildings or plans; imported the largest "
                                f"({grid.area(main):.1f} m2). Use --window to pick another")
    foot = grid.rects_of(main)
    fb = g.bbox(foot)
    walls = [w for w in walls if grid.mark([w]) & main]
    openings = [op for op in openings if grid.mark([op["rect"]]) & main]

    def touches_outside(r):
        x0, y0, x1, y1 = r
        e = s / 2
        pts = []
        for f in (0.1, 0.3, 0.5, 0.7, 0.9):
            pts += [(x0 + f * (x1 - x0), y0 - e), (x0 + f * (x1 - x0), y1 + e),
                    (x0 - e, y0 + f * (y1 - y0)), (x1 + e, y0 + f * (y1 - y0))]
        return any(grid.cell_at(p) in outside for p in pts)

    ext = [w for w in walls if touches_outside(w)]
    parts = [w for w in walls if w not in ext]
    if ext:
        weights = []
        for w in ext:
            weights += [round(g.thickness(w), 3)] * max(1, round(g.length(w) * 10))
        t = min(0.8, max(0.1, statistics.median(weights)))
        spread = {round(g.thickness(w), 2) for w in ext if g.length(w) > 1.0}
        if len(spread) > 1:
            rep.notes.append("exterior walls vary in thickness (" + ", ".join(f"{v:.2f}" for v in sorted(spread))
                             + f" m); the model uses one thickness, {t:.2f} m")
    else:
        t = 0.3
    t = round(t, 3)
    gen = [w for w, _ in g.exterior_walls(foot, t)]

    # 4. partitions run face to face with the regenerated exterior walls and through doors
    for op in openings:
        op["exterior"] = touches_outside(op["rect"])
    inner_gaps = [op["rect"] for op in openings if not op["exterior"]]
    parts = _merge_rects(parts + inner_gaps, s * 1.5)
    trimmed = []
    for w in parts:
        for piece in g.rect_minus(w, gen):
            if g.thickness(piece) >= o.t_min - 1e-6 and g.length(piece) > 0.05 and \
                    g.is_horizontal(piece) == g.is_horizontal(w):
                trimmed.append(piece)
    parts = _extend_ends(trimmed, gen, 0.25)
    parts = [p for p in parts if g.contains_rect(fb, p)]

    # exterior openings take the regenerated wall's thickness
    final_openings = []
    for op in openings:
        r = op["rect"]
        if op["exterior"]:
            fit = None
            for w in gen:
                if g.is_horizontal(w) != op["hz"]:
                    continue
                if op["hz"]:
                    along = min(r[2], w[2]) - max(r[0], w[0])
                    dist = abs((r[1] + r[3]) / 2 - (w[1] + w[3]) / 2)
                else:
                    along = min(r[3], w[3]) - max(r[1], w[1])
                    dist = abs((r[0] + r[2]) / 2 - (w[0] + w[2]) / 2)
                if along > 0.1 and dist <= t + 0.3 and (fit is None or dist < fit[0]):
                    fit = (dist, w)
            if fit is None:
                rep.warnings.append(f"an opening at {list(_r(r))} faces outside but no exterior wall runs there; "
                                    "left out")
                continue
            w = fit[1]
            r = (r[0], w[1], r[2], w[3]) if op["hz"] else (w[0], r[1], w[2], r[3])
            if op.get("type") == "opening":
                op["type"] = "window"
                rep.warnings.append(f"an empty gap in an outside wall at {list(_r(r))} was read as a window; "
                                    "check it")
        elif op["type"] == "window" and dr.glazing_from_other and not dr.layers:
            # without layers, thin lines in an inside gap are a door leaf with no swing drawn
            # (pocket, bypass or bifold), not glazing: houses rarely glaze inside walls
            op["type"] = "sliding" if g.length(r) <= 2.5 else "opening"
            op["inferred"] = True
        op["rect"] = r
        final_openings.append(op)
    # an opening must cut a wall of the model, and two openings must not cut the same spot:
    # keep the one that says most (door, sliding, window, opening), then the wider one
    rank = {"door": 0, "sliding": 1, "window": 2, "opening": 3}
    kept, dropped = [], 0
    for op in sorted(final_openings, key=lambda op: (rank[op["type"]], -g.length(op["rect"]))):
        r = op["rect"]
        # across the wall, look 15 cm either side: a wall plotted as two thin bands gives the
        # same door twice, side by side
        across = (r[0] + 0.005, r[1] - 0.15, r[2] - 0.005, r[3] + 0.15) if op["hz"] else \
                 (r[0] - 0.15, r[1] + 0.005, r[2] + 0.15, r[3] - 0.005)
        if not any(g.overlap(r, w, 0.01) for w in gen + parts):
            dropped += 1
            continue
        def shared(k):
            a, b = k["rect"], r
            run = (min(a[2], b[2]) - max(a[0], b[0])) if op["hz"] else (min(a[3], b[3]) - max(a[1], b[1]))
            return run >= 0.6 * max(g.length(a), g.length(b))
        twin = next((k for k in kept if k["hz"] == op["hz"] and g.overlap(across, k["rect"], 0.0)), None)
        if twin is not None and not shared(twin):
            twin = None
            if any(g.overlap(r, k["rect"], 0.005) for k in kept):
                dropped += 1
                continue
        if twin is not None:
            # the kept opening cuts through both bands
            both = g.bbox([twin["rect"], r])
            if g.thickness(both) <= o.t_max and g.is_horizontal(both) == op["hz"]:
                twin["rect"] = both
            dropped += 1
            continue
        kept.append(op)
    if dropped:
        rep.notes.append(f"{dropped} opening(s) that cut no wall, or repeat another opening, were left out")
    final_openings = kept
    for op in final_openings:
        if op.get("leaves") == 2:
            rep.notes.append(f"a double door at {list(_r(op['rect']))} became one door: the model has single leaves")

    # 5. rooms
    all_walls = gen + parts
    rgrid = Grid(all_walls + foot)
    in_foot = rgrid.mark(foot)
    free = in_foot - rgrid.mark(all_walls)
    spaces = [c for c in rgrid.components(free) if rgrid.area(c) >= 0.3]
    labels = [lb for lb in dr.labels if lb.role in ("text", "other") and clean_name(lb.text)]
    by_space = defaultdict(list)
    unplaced = 0
    for lb in labels:
        cell = rgrid.cell_at(lb.at)
        k = next((k for k, c in enumerate(spaces) if cell in c), None)
        if k is None:
            if g.in_union(foot, lb.at):
                unplaced += 1
            continue
        by_space[k].append(lb)
    if unplaced:
        rep.notes.append(f"{unplaced} label(s) inside the plan sit on a wall and were not used")
    rooms, unnamed = [], 0
    for k, cells in enumerate(spaces):
        names = []
        for lb in sorted(by_space.get(k, []), key=lambda lb: (room_use(clean_name(lb.text)) == "other",)):
            n = clean_name(lb.text)
            if n not in names:
                names.append(n)
        if names:
            name = " + ".join(names[:3])
            use = next((u for n in names if (u := room_use(n)) != "other"), "other")
        else:
            unnamed += 1
            name, use = f"Space {unnamed}", "other"
        box = g.bbox([rgrid.rect(i, j) for i, j in cells])
        corners = ((box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3]))
        if all(g.in_union(foot, c) for c in corners):
            groups = [cells]
        else:
            # the room's box pokes outside an L or U footprint: a room is one box less cutouts, so
            # split it into boxes that fit
            groups = sorted((rgrid.mark([r]) & cells for r in rgrid.rects_of(cells)), key=rgrid.area, reverse=True)
            rep.notes.append(f"{name!r} wraps a corner of the building and is split into {len(groups)} rooms")
        lbs = by_space.get(k, [])
        for n, part in enumerate(groups):
            box = g.bbox([rgrid.rect(i, j) for i, j in part])
            i0, i1, j0, j1 = rgrid.span(box)
            holes = {(i, j) for i in range(i0, i1) for j in range(j0, j1)} - part
            room = {"name": name if n == 0 else f"{name} ({n + 1})", "rect": box, "use": use, "cells": part}
            if holes:
                room["cutouts"] = rgrid.rects_of(holes)
            for lb in lbs:
                p = tuple(round(v, 2) for v in lb.at)
                if rgrid.cell_at(p) in part and not any(g.contains(g.expand(w, 0.05), p) for w in all_walls):
                    room["label_at"] = p
                    break
            if "label_at" not in room and (rgrid.cell_at(g.center(box)) not in part or
                                           any(g.contains(g.expand(w, 0.05), g.center(box)) for w in all_walls)):
                biggest = max(rgrid.rects_of(part), key=g.area)
                room["label_at"] = tuple(round(v, 2) for v in g.center(biggest))
            rooms.append(room)
    if unnamed:
        rep.warnings.append(f"{unnamed} enclosed space(s) had no name inside; they are called 'Space N' with use "
                            "'other'. Rename them and set their use")

    def sides(op):
        """The rooms on either side of an opening."""
        r, out = op["rect"], []
        cx, cy = g.center(r)
        pts = ((cx, r[3] + 0.2), (cx, r[1] - 0.2)) if op["hz"] else ((r[2] + 0.2, cy), (r[0] - 0.2, cy))
        for p in pts:
            cell = rgrid.cell_at(p)
            out.append(next((rm for rm in rooms if cell in rm["cells"]), None))
        return out

    inferred = sum(1 for op in final_openings if op.pop("inferred", False))
    if inferred:
        rep.notes.append(f"{inferred} inside gap(s) with thin lines and no swing were read as sliding doors "
                         "(pocket, bypass or bifold) or wide openings; check them")
    garage = 0
    for op in final_openings:
        if op["exterior"] and op["type"] in ("window", "opening") and g.length(op["rect"]) >= 2.1 and \
                any(rm and rm["use"] == "garage" for rm in sides(op)):
            op["type"] = "sliding"
            garage += 1
    if garage:
        rep.notes.append(f"{garage} wide gap(s) in a garage's outside wall were read as the garage door "
                         "(modelled as a sliding door)")
    # a door from a porch or patio inside the outline is an outside door
    for op in final_openings:
        if not op["exterior"] and op["type"] in ("door", "sliding"):
            a, b = sides(op)
            if a and b and (a["use"] == "terrace") != (b["use"] == "terrace"):
                op["entry"] = True

    # 6. entrance: just inside the widest outside door
    ext_doors = sorted((op for op in final_openings if (op["exterior"] or op.get("entry")) and
                        op["type"] in ("door", "sliding")),
                       key=lambda op: (not op.get("entry") and any(rm and rm["use"] == "garage" for rm in sides(op)),
                                       op["type"] != "door", -g.length(op["rect"])))
    entrance = None
    for op in ext_doors:
        cx, cy = g.center(op["rect"])
        r = op["rect"]
        for p in ((cx, r[3] + 0.35), (cx, r[1] - 0.35)) if op["hz"] else ((r[2] + 0.35, cy), (r[0] - 0.35, cy)):
            cell = rgrid.cell_at(p)
            if cell in free and not any(cell in rm["cells"] and rm["use"] == "terrace" for rm in rooms):
                entrance = p
                break
        if entrance:
            break
    if entrance is None:
        biggest = max(spaces, key=rgrid.area)
        entrance = g.center(max(rgrid.rects_of(biggest), key=g.area))
        rep.warnings.append("found no outside door; the entrance point is placed in the largest space. Set "
                            "levels[].entrance just inside the real entrance")
    else:
        rep.notes.append("the entrance is the widest outside door; move levels[].entrance if the main entrance "
                         "is another one")

    # 7. stairs: reported, not modelled (direction and the level above are not in one plan)
    stair_boxes = []
    for x0, y0, x1, y1, role in dr.segments:
        if role == "stair":
            stair_boxes.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    stair_boxes += [r for r, role in dr.rects if role == "stair"]
    stair_boxes = [r for r in stair_boxes if g.in_union(foot, g.center(r))]
    clusters = []
    for r in stair_boxes:
        r = g.expand(r, 0.01)
        for k, c in enumerate(clusters):
            if g.overlap(g.expand(c, 0.2), r):
                clusters[k] = g.bbox([c, r])
                break
        else:
            clusters.append(r)
    clusters = [c for c in clusters if g.area(c) > 1.0]

    # 8. move the footprint's corner to 0,0 and round
    dx, dy = -fb[0], -fb[1]
    rep.shift = (round(float(dx), 3), round(float(dy), 3))

    def R(r):
        return [round(float(r[0] + dx), 3), round(float(r[1] + dy), 3),
                round(float(r[2] + dx), 3), round(float(r[3] + dy), 3)]

    def Pt(p):
        return [round(float(p[0] + dx), 3), round(float(p[1] + dy), 3)]

    rep.stairs = [tuple(R(c)) for c in clusters]
    if clusters:
        rep.notes.append(f"{len(clusters)} stair(s) found at " + "; ".join(str(R(c)) for c in clusters)
                         + ". Stairs are not imported: add them to the level below the one they reach, with "
                         "their 'up' direction")
    level = {"id": level_id, "name": "Ground floor", "elevation": 0.0, "height": 3.0,
             "footprint": [R(r) for r in sorted(foot)], "entrance": Pt(entrance),
             "walls": [R(w) for w in sorted(parts)], "openings": [], "rooms": []}
    for op in sorted(final_openings, key=lambda op: (op["rect"][1], op["rect"][0])):
        d = {"type": op["type"], "at": R(op["rect"])}
        if op["type"] == "door":
            d["hinge"], d["opens"] = op["hinge"], op["opens"]
        elif op["type"] == "window":
            d["sill"], d["head"] = 0.9, 2.2
        level["openings"].append(d)
    for room in sorted(rooms, key=lambda r: (-r["rect"][3], r["rect"][0])):
        d = {"name": room["name"], "rect": R(room["rect"]), "use": room["use"]}
        if room["use"] == "terrace":
            d["access"] = "outside"     # a porch or patio inside the outline is reached from outside
        if room.get("cutouts"):
            d["cutouts"] = [R(c) for c in room["cutouts"]]
        if room.get("label_at"):
            d["label_at"] = Pt(room["label_at"])
        level["rooms"].append(d)
    kinds = defaultdict(int)
    for op in final_openings:
        kinds[op["type"]] += 1
    rep.counts = {"exterior_wall": t, "footprint_m2": round(g.union_area(foot), 2), "partitions": len(parts),
                  "doors": kinds["door"], "sliding": kinds["sliding"], "windows": kinds["window"],
                  "openings": kinds["opening"], "rooms": len(rooms), "named_rooms": sum(not r["name"].startswith("Space ") for r in rooms)}
    partition = statistics.median([g.thickness(p) for p in parts]) if parts else 0.1
    building = {"exterior_wall": t, "partition": round(min(0.4, max(0.05, partition)), 3)}
    return level, building, rep


def _r(r):
    return tuple(round(v, 2) for v in r)


def _extend_ends(parts, gen, tol):
    """Stretch partition ends across small gaps (up to tol) to the nearest wall face."""
    out = []
    walls = gen + parts
    for w in parts:
        x0, y0, x1, y1 = w
        hz = g.is_horizontal(w)
        for direction in (-1, 1):
            best = None
            for r in walls:
                if r is w:
                    continue
                if hz:
                    if min(y1, r[3]) - max(y0, r[1]) < (y1 - y0) * 0.99:
                        continue
                    d = (r[0] - x1) if direction > 0 else (x0 - r[2])
                else:
                    if min(x1, r[2]) - max(x0, r[0]) < (x1 - x0) * 0.99:
                        continue
                    d = (r[1] - y1) if direction > 0 else (y0 - r[3])
                if -1e-6 <= d <= tol and (best is None or d < best):
                    best = d
            if best and best > 1e-6:
                if hz:
                    x0, x1 = (x0, x1 + best) if direction > 0 else (x0 - best, x1)
                else:
                    y0, y1 = (y0, y1 + best) if direction > 0 else (y0 - best, y1)
        out.append((x0, y0, x1, y1))
    return out
