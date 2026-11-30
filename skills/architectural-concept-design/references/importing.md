# Importing an existing floor plan

`import` reads a DXF floor plan and writes a `design.json`, so `check`, `build` and `schedule`
run on a plan someone already drew. One DXF gives one level.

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
- [PDF plans: the planned path](#pdf-plans-the-planned-path)

## Options

| Option | Default | Use |
|---|---|---|
| `--out` | `<plan>.design.json` | the design file to write; `--force` overwrites |
| `--add-to design.json` | | add the plan as a new level of an existing design |
| `--level-id`, `--level-name` | `G`, Ground floor | the level's id and name |
| `--elevation`, `--height` | 0.0, 3.0 | finished floor level and floor-to-floor height in metres; plans do not carry them |
| `--units` | from the file | `mm`, `cm`, `dm`, `m`, `in` or `ft` when the file's header is missing or wrong |
| `--layer ROLE=REGEX` | | extra layer rule, tried before the defaults; repeat it. Roles: `wall`, `door`, `window`, `stair`, `text`, `other`, `ignore` |
| `--window x0,y0,x1,y1` | whole drawing | import one plan from a sheet that holds several, in the drawing's own units |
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

## PDF plans: the planned path

PDF is not read yet. The importer is built so a PDF reader only has to produce the same neutral
drawing (`scripts/conceptdesign/importer/drawing.py`): segments, rectangles, arcs and labels in
metres, each with a role. The recognition steps above then run unchanged. The work splits by kind
of PDF:

1. **Vector PDFs exported from CAD.** PyMuPDF, already a dependency, returns every line, curve
   and text span with its stroke width, colour and dash pattern (`page.get_drawings()`,
   `page.get_text("dict")`). What is missing is scale and layers:
   - **Scale.** Read it from the title block text (`1:100`), from a scale bar, or from a
     dimension string next to its dimension line; else ask for `--scale 1:100` or for one known
     length. PDF points convert at 0.3528 mm each.
   - **Roles.** Some CAD exports keep layers as optional content groups, which map like DXF
     layers. Without them, roles come from style: the heaviest strokes are walls, thin quarter
     arcs at gaps are doors, blue or thin triple lines are glazing, text inside spaces is labels.
     Wall pairing already rejects most furniture, because furniture outlines are rarely 5-50 cm
     apart and parallel along their whole length.
2. **Scanned or image PDFs.** These need vectorising first: threshold the page, thin the wall
   mass, and fit lines (OpenCV Hough or a line segment detector), with OCR for room names. Accuracy
   drops a lot, so this path should always show the result over the scan for a person to correct.

A vector-PDF reader with scale detection is the next step; scans come after it.
