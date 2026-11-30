# Importing an existing floor plan

`import` reads a DXF floor plan, or a vector PDF plotted from CAD, and writes a `design.json`, so
`check`, `build` and `schedule` run on a plan someone already drew. One file (or PDF page) gives
one level. DXF is the better source: it carries units and layers, which a PDF usually does not.

```bash
python scripts/concept.py import plan.dxf --out project/design.json --title "Smith house"
python scripts/concept.py check project/design.json
python scripts/concept.py build project/design.json --renders
```

Next to the design it writes `design.import.json`: the counts, every assumption, the stairs it
found and the shift it applied. Read the printed notes and checks before you trust the model.

## Contents

- [Options](#options)
- [What it reads](#what-it-reads)
- [What to check after an import](#what-to-check-after-an-import)
- [Adding more levels](#adding-more-levels)
- [When the import goes wrong](#when-the-import-goes-wrong)
- [PDF plans](#pdf-plans)

## Options

| Option | Default | Use |
|---|---|---|
| `--out` | `<plan>.design.json` | the design file to write; `--force` overwrites |
| `--add-to design.json` | | add the plan as a new level of an existing design |
| `--level-id`, `--level-name` | `G`, Ground floor | the level's id and name |
| `--elevation`, `--height` | 0.0, 3.0 | finished floor level and floor-to-floor height in metres; plans do not carry them |
| `--units` | from the file | `mm`, `cm`, `dm`, `m`, `in` or `ft` when the file's header is missing or wrong |
| `--layer ROLE=REGEX` | | extra layer rule, tried before the defaults; repeat it. Roles: `wall`, `door`, `window`, `stair`, `text`, `other`, `ignore` |
| `--window x0,y0,x1,y1` | whole drawing | import one plan from a sheet that holds several: DXF in the drawing's own units, PDF in points from the page's top left |
| `--scale` | read from the page | PDF only: `1:100`, or an architect's scale such as `1/4"=1'-0"` |
| `--page` | 1 | PDF only: the page that holds the plan |
| `--wall-width` | heaviest common weight | PDF only: the stroke weight of wall lines, in points |
| `--max-wall` | 0.5 | the thickest wall in metres |
| `--max-opening` | 4.0 | the widest door or window in metres |

## What it reads

Layer names decide what each line is. The defaults match AIA / NCS names and plain English
ones, case-insensitive:

| Role | Layer names that match |
|---|---|
| wall | `A-WALL`, `WALLS`, anything with `wall`, `wand`, `mur` |
| door | `A-DOOR`, `DOORS`, anything with `door`, `porte` |
| window | `A-GLAZ`, `WINDOWS`, anything with `glaz`, `window`, `wndw` |
| stair | `A-FLOR-STRS`, anything with `stair`, `strs` |
| text | `A-AREA-IDEN`, `ROOM NAMES`, anything with `room`, `name`, `text`, `anno`, `iden`, `area` |
| ignored | dimensions, hatching, furniture, fixtures, grids, title blocks, elevations, sections, site, roof, services, structure |

Blocks are exploded. Lines on layer `0` inside a block take the layer of the block reference,
and a block named like `DOOR-900` or `WIN-1200` counts as a door or window when its layer says
nothing.

Then, in order:

1. **Walls.** Parallel wall lines 5 to 50 cm apart pair up into wall rectangles. Thin closed
   rectangles on a wall layer, and wall hatch outlines, are taken as they are. Lines that are not
   square to the axes are left out and reported.
2. **Gaps.** Gaps under 35 cm, such as wall junctions, close up. Wider gaps up to 4 m become:
   - a **door** when a swing arc sits at one end with a radius of about the gap width; the arc
     gives `hinge` and `opens`
   - a **window** when glazing lines lie in the gap
   - a **sliding** door when door-layer lines run along the gap and there is no arc
   - an **opening** when two pieces of the same wall have nothing between them
3. **Footprint.** Everything the outside cannot reach past walls and openings is the building.
   Walls that face the outside are exterior walls; the engine regenerates them at one thickness,
   the length-weighted median. The rest are partitions, trimmed or stretched to meet the
   regenerated walls.
4. **Rooms.** Each enclosed space is a room. Its name comes from the text inside it: area figures,
   dimensions, level marks and `UP`/`DN` are skipped, and all-capitals names become title case.
   The use (`bedroom`, `bath`, `kitchen` and so on) comes from the name. A space with no name is
   `Space N`. A room that wraps a corner of an L-shaped building is split, because a room is one
   box less cutouts.
5. **Entrance.** Just inside the widest outside door.
6. **Origin.** The footprint's south-west corner moves to 0,0.

## What to check after an import

- **Units and size.** The printed footprint area should match the drawing.
- **Window heights.** A plan has no sills or heads, so every window gets 0.9 and 2.2. Set the
  real ones, and high sills in bathrooms.
- **Level height and elevation.** Defaults are 3.0 and 0.0.
- **Entrance.** It picks the widest outside door. Move `entrance` if the main door is another.
- **Stairs.** They are found but not imported, because one plan shows neither the level above
  nor reliably the climbing direction. Their rectangles are in the notes; add each to the level
  it starts on with `up`, once the level above is imported.
- **Unnamed spaces and rooms split at corners.** Rename them, set `use`, or merge them by hand.
- **Empty gaps in outside walls** are read as windows and reported. Check each.
- **Double doors** become one door of the full width.
- **Furniture** is not imported. `check` then cannot test clearances; add the main pieces if the
  review needs them.

## Adding more levels

Import each floor from its own DXF, or from one DXF with `--window`, then add it:

```bash
python scripts/concept.py import ground.dxf --out project/design.json
python scripts/concept.py import first.dxf --add-to project/design.json --level-id F1 \
    --level-name "First floor" --elevation 3.0 --height 2.8
```

Each level is moved so its own footprint corner sits at 0,0. That lines levels up when they share
the south-west corner; otherwise shift the upper level's coordinates. Then add the stairs.

## When the import goes wrong

| Symptom | Likely cause and fix |
|---|---|
| `no walls found` | wall layers have other names: `--layer wall=MYWALLS`; or wrong units: `--units mm` |
| footprint far too small or `do not enclose any space` | the outline has a gap wider than `--max-opening` (a glazed wall), or a door with no arc on an outside wall: raise `--max-opening`, or check the layer of that glazing |
| `separate buildings or plans` | the sheet holds several plans: pick one with `--window` |
| rooms merge into one | a doorless gap wider than 4 m or a missing wall line; split the room in `design.json` |
| windows read as thin walls | glazing drawn on the wall layer: put windows on their own layer or add `--layer window=...` |
| many lines left out as not square | the plan is rotated: rotate it square in CAD before exporting |

DWG files must be saved as DXF first, from the CAD program or with the free ODA File Converter.

## PDF plans

```bash
python scripts/concept.py import plan.pdf --out project/design.json            # scale read from the page
python scripts/concept.py import set.pdf --page 3 --scale 1:100 --out project/design.json
```

A vector PDF, one plotted or exported from CAD, holds the same lines as the drawing. The PDF
reader turns them into the same neutral drawing as the DXF reader, and the steps above run
unchanged. Two things a PDF does not carry are recovered:

- **Scale.** `--scale` wins. Otherwise the page text is searched for a ratio (`1:100`) or an
  architect's scale (`1/4" = 1'-0"`). With several scales on the page, the most frequent is used
  and the others are named in the notes. With none, the import stops and asks for `--scale`.
- **What each line is.** If the PDF kept its CAD layers (many CAD programs export them as
  optional content), layer names decide, as for DXF. Otherwise:
  - walls are the heaviest line weight that makes up at least a tenth of the drawing; change it
    with `--wall-width`. Dark filled rectangles count as solid walls.
  - every curve that is a circular arc can be a door swing. Revit and some other programs plot a
    swing as a chain of short straight lines; a chain that lies on a circle and turns 45 to 190
    degrees counts as an arc too
  - thin lines that lie within a wall gap and span at least half of it are glazing. Dimension and
    extension lines that run on through the gap are ignored
  - real text is read for room names. Ceiling notes (`9'-0" CLG`), dimensions, tags such as `B1`,
    `1R1S` or `36x60`, and sheet references are skipped; a name over two lines is joined
  - lines plotted twice are read once. When a wall is plotted as two bands side by side, the same
    door found in both becomes one door through both, and openings that cut no wall are left out
  - rooms named porch, patio, deck or outdoor become terraces reached from outside

Limits on top of the DXF ones:

- Accuracy is about 1 cm at 1:100, from rounding in the PDF itself.
- A plan sheet with notes, schedules and a title block needs `--window` around the plan. A garage
  door wider than 4 m needs `--max-opening`.
- Doors in angled walls are not read (angled walls are left out), and a door with no swing drawn
  comes back as a window or an opening. Check the door count against the plan.
- Without layers, a sliding door looks like glazing and comes back as a window.
- Text drawn as shapes (outlined fonts, many SHX fonts) cannot be read, so rooms stay
  `Space N`. The notes say so.
- Scanned plans are refused: they hold a picture, not lines. Vectorising a scan (threshold, thin
  the wall mass, fit lines, read names by OCR) is the next step, and its result would always
  need checking against the scan by a person. Until then, ask for a PDF or DXF exported from the
  CAD program that drew the plan.
