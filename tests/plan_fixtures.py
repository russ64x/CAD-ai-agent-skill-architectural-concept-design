"""A hand-drafted style DXF floor plan for the importer tests.

It is drawn the way people draft in CAD, not the way the engine draws: wall faces as plain lines
in millimetres, doors and windows as blocks on layer 0 inserted on DOORS and WINDOWS (some
mirrored), MTEXT room names with an area line, a dimension and furniture that must be ignored.

The plan is an L: a 8 x 8 m block with a 4 x 5 m wing to the east, 250 mm outside walls and
100 mm partitions, with a T junction, a cross junction, an L corner and an unnamed closet.
"""
import ezdxf

from conceptdesign import geometry as g

T = 0.25
FOOTPRINT = [(0.0, 0.0, 8.0, 8.0), (8.0, 0.0, 12.0, 5.0)]
PARTITIONS = [
    (5.0, 0.25, 5.1, 7.75),     # north-south through the middle
    (5.1, 4.0, 11.75, 4.1),     # east of the middle wall, a T into the wing
    (0.25, 4.0, 5.0, 4.1),      # west of it: with the one above, a cross junction
    (2.5, 6.0, 2.6, 7.75),      # closet side
    (0.25, 5.9, 2.6, 6.0),      # closet front: an L corner with the side
]
# (rect, kind, hinge point, x scale, y scale, rotation) for doors
DOORS = [
    ((1.0, 0.0, 1.9, 0.25), "W", "N"),       # entrance
    ((4.2, 4.0, 5.0, 4.1), "E", "N"),        # living -> bedroom, against the middle wall
    ((5.0, 1.0, 5.1, 1.9), "N", "W"),        # kitchen -> living, mirrored block
    ((6.0, 4.0, 6.8, 4.1), "W", "N"),        # kitchen -> bath
    ((1.0, 5.9, 1.7, 6.0), "W", "S"),        # closet
]
WINDOWS = [(2.5, 0.0, 4.5, 0.25), (7.0, 0.0, 9.0, 0.25), (1.0, 7.75, 2.0, 8.0)]
SLIDING = [(11.75, 1.0, 12.0, 3.0)]
ROOMS = [("LIVING ROOM", (2.5, 2.0)), ("KITCHEN / DINING", (8.5, 2.2)), ("BEDROOM 1", (3.8, 5.8)),
         ("BATH", (6.4, 6.0))]


def door_insert(rect, hinge, opens):
    """Insert point, scales and rotation of a unit door block (hinge at 0,0, closed along +x,
    opening towards +y) for a door in the design model's terms."""
    x0, y0, x1, y1 = rect
    w = g.length(rect)
    if g.is_horizontal(rect):
        hx = x1 if hinge == "E" else x0
        hy = y1 if opens == "N" else y0
        return (hx, hy), (-w if hinge == "E" else w), (w if opens == "N" else -w), 0
    hy = y1 if hinge == "N" else y0
    hx = x0 if opens == "W" else x1
    # rotated 90 degrees: +x -> +y (closed along the wall), +y -> -x (opens west)
    return (hx, hy), (-w if hinge == "N" else w), (w if opens == "W" else -w), 90


def make_plan(path, units_code=4, k=1000.0):
    doc = ezdxf.new("R2018", units=units_code)
    doc.header["$INSUNITS"] = units_code
    for name in ("WALLS", "DOORS", "WINDOWS", "ROOM NAMES", "DIMS", "FURNITURE"):
        doc.layers.add(name)
    door = doc.blocks.new("DOOR")
    door.add_line((0, 0), (0, 1))
    door.add_arc((0, 0), 1, 0, 90)
    win = doc.blocks.new("WIN")
    for y in (0, 0.5, 1):
        win.add_line((0, y), (1, y))
    msp = doc.modelspace()

    ext = [w for w, _ in g.exterior_walls(FOOTPRINT, T)]
    cuts = [d[0] for d in DOORS] + WINDOWS + SLIDING
    pieces = [p for w in ext + PARTITIONS for p in g.split_rect(w, cuts)]
    for side, fixed, a, b in g.outline_edges(pieces):
        if side in ("N", "S"):
            msp.add_line((a * k, fixed * k), (b * k, fixed * k), dxfattribs={"layer": "WALLS"})
        else:
            msp.add_line((fixed * k, a * k), (fixed * k, b * k), dxfattribs={"layer": "WALLS"})
    for rect, hinge, opens in DOORS:
        (hx, hy), sx, sy, rot = door_insert(rect, hinge, opens)
        msp.add_blockref("DOOR", (hx * k, hy * k), dxfattribs={
            "layer": "DOORS", "xscale": sx * k, "yscale": sy * k, "rotation": rot})
    for x0, y0, x1, y1 in WINDOWS:
        msp.add_blockref("WIN", (x0 * k, y0 * k), dxfattribs={
            "layer": "WINDOWS", "xscale": (x1 - x0) * k, "yscale": (y1 - y0) * k})
    for x0, y0, x1, y1 in SLIDING:
        xm = (x0 + x1) / 2
        msp.add_line(((xm - 0.03) * k, y0 * k), ((xm - 0.03) * k, (y0 + 1.1) * k), dxfattribs={"layer": "DOORS"})
        msp.add_line(((xm + 0.03) * k, (y1 - 1.1) * k), ((xm + 0.03) * k, y1 * k), dxfattribs={"layer": "DOORS"})
    for name, (x, y) in ROOMS:
        msp.add_mtext(name + "\\P12.3 m²", dxfattribs={"layer": "ROOM NAMES", "char_height": 0.2 * k,
                                                       "insert": (x * k, y * k), "attachment_point": 5})
    msp.add_lwpolyline([(6000, 2500), (7800, 2500), (7800, 3400), (6000, 3400)], close=True,
                       dxfattribs={"layer": "FURNITURE"})
    msp.add_text("SOFA", dxfattribs={"layer": "FURNITURE", "height": 150, "insert": (6500, 2900)})
    dim = msp.add_linear_dim(base=(0, -1000), p1=(0, 0), p2=(12000, 0), dxfattribs={"layer": "DIMS"})
    dim.render()
    doc.saveas(path)
    return path


def make_plan_pdf(path, scale=50, title_scale="SCALE 1:50", with_text=True):
    """The same plan as a vector PDF without layers, the way a CAD program plots it: walls in a
    heavy pen, doors as a thin leaf and a Bezier quarter arc, glazing in thin lines, room names
    and a title block as real text, and dimensions and furniture that must not be read as walls."""
    import pymupdf

    k = 1000.0 / scale / 0.3528                     # points per metre on paper
    ox, oy = 60.0, 500.0                            # plan origin on the page, y down
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)     # A3 landscape
    sh = page.new_shape()

    def P(x, y):
        return pymupdf.Point(ox + x * k, oy - y * k)

    ext = [w for w, _ in g.exterior_walls(FOOTPRINT, T)]
    cuts = [d[0] for d in DOORS] + WINDOWS + SLIDING
    pieces = [p for w in ext + PARTITIONS for p in g.split_rect(w, cuts)]
    for side, fixed, a, b in g.outline_edges(pieces):
        if side in ("N", "S"):
            sh.draw_line(P(a, fixed), P(b, fixed))
        else:
            sh.draw_line(P(fixed, a), P(fixed, b))
    sh.finish(color=(0, 0, 0), width=1.4)
    c = 0.5523
    for rect, hinge, opens in DOORS:
        x0, y0, x1, y1 = rect
        w = g.length(rect)
        if g.is_horizontal(rect):
            hx, hy = (x1 if hinge == "E" else x0), (y1 if opens == "N" else y0)
            ux, vy = (-1 if hinge == "E" else 1, 0), (0, 1 if opens == "N" else -1)
        else:
            hx, hy = (x0 if opens == "W" else x1), (y1 if hinge == "N" else y0)
            ux, vy = (0, -1 if hinge == "N" else 1), (-1 if opens == "W" else 1, 0)
        closed = (hx + ux[0] * w, hy + ux[1] * w)
        leaf = (hx + vy[0] * w, hy + vy[1] * w)
        sh.draw_line(P(hx, hy), P(*leaf))
        sh.draw_bezier(P(*closed), P(closed[0] + vy[0] * w * c, closed[1] + vy[1] * w * c),
                       P(leaf[0] + ux[0] * w * c, leaf[1] + ux[1] * w * c), P(*leaf))
    for x0, y0, x1, y1 in WINDOWS:
        ym = (y0 + y1) / 2
        for y in (y0, ym, y1):
            sh.draw_line(P(x0, y), P(x1, y))
    for x0, y0, x1, y1 in SLIDING:
        xm = (x0 + x1) / 2
        sh.draw_line(P(xm - 0.03, y0), P(xm - 0.03, y0 + 1.1))
        sh.draw_line(P(xm + 0.03, y1 - 1.1), P(xm + 0.03, y1))
    sh.draw_rect(pymupdf.Rect(P(6.0, 3.4), P(7.8, 2.5)))                        # a sofa
    sh.draw_line(P(0, -1.0), P(12.0, -1.0))                                      # a dimension line
    sh.draw_rect(pymupdf.Rect(20, 20, 1170, 822))                                # the sheet border
    sh.finish(color=(0, 0, 0), width=0.35)
    sh.commit()
    if with_text:
        for name, (x, y) in ROOMS:
            p = P(x, y)
            page.insert_text(pymupdf.Point(p.x - 30, p.y), name, fontsize=8)
            page.insert_text(pymupdf.Point(p.x - 30, p.y + 10), "12.3 m2", fontsize=7)
        page.insert_text(pymupdf.Point(900, 780), "GROUND FLOOR PLAN", fontsize=12)
        page.insert_text(pymupdf.Point(900, 800), title_scale, fontsize=10)
        page.insert_text(pymupdf.Point(ox + 5.5 * k, oy + 1.0 * k + 12), "12000", fontsize=7)
    doc.save(path)
    return path
