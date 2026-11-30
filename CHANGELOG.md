# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- PDF import without layers: an inside gap with thin lines and no swing is a sliding door
  (pocket, bypass, bifold) or a wide opening, not a window; a wide gap in a garage wall is the
  garage door; a door from a porch or patio counts as the entrance; room labels never sit inside
  a wall; side-by-side duplicate doors merge when they share 60% of their width.
- PDF import of Revit plan sets: door swings plotted as chains of straight lines are read as
  arcs; lines plotted twice are read once; dimension lines through a door gap no longer make a
  window; duplicate openings from walls plotted as two bands become one; openings that cut no
  wall are left out, so the model loads; room names skip ceiling notes, tags and sheet
  references and join names split over two lines; porches and patios become outside terraces.

### Added

- Imperial take-offs: `quantities.units: "imperial"` in design.json, or `--units imperial` on
  `quantities` and `build`, gives lengths in LF, areas in SF, opening sizes in feet and inches and
  drywall in 4 x 8 ft boards. `import` sets it for plans drawn in feet and inches.
- `concept.py import` reads vector PDF plans too. It reads the scale from the page (`1:100` or
  `1/4" = 1'-0"`) or from `--scale`, and roles from the PDF's layers or, without layers, from line
  weight. Door swings come from curves and room names from the text. New options: `--scale`,
  `--page` and `--wall-width`. Scanned PDFs get a clear message.
- Material quantities (`conceptdesign/quantities.py`): wall lengths, door and window counts by
  size, drywall wall and ceiling board with a sheet count, flooring by finish, cladding and roof
  area, each with a waste factor and an order quantity. `build` writes `quantities.md` and
  `quantities.csv` next to the area schedule; the new `quantities` command prints them as
  Markdown, CSV or JSON. Waste factors are set in the optional `quantities.waste` block of
  `design.json` or with `--waste`.
- `concept.py import`: reads an existing DXF floor plan into a design model, so the rule checks,
  drawing set, 3D model and area schedule run on plans drawn elsewhere. It finds walls, doors
  (with hinge and swing), windows, sliding doors, openings, the footprint, rooms and their names,
  and the entrance. `--add-to` stacks further levels. See `references/importing.md`, which also
  covers PDF import as well.
- A 52-second overview video of the example project (`docs/media/overview.mp4`), linked from the
  README.

## [1.0.1] - 2026-11-08

### Added

- `agents/openai.yaml`, which supplies the skill's display name, description and default prompt
  in Codex.
- A root `plugin.json` (Agent Plugins 1.0.0) for agents that install plugins from a repository.
- Install instructions for agents that read `.agents/skills/`: Codex, GitHub Copilot, Cursor,
  Gemini CLI, OpenCode, Goose and Amp. Also `gh skill install` and the one-command Claude Code
  install.

### Changed

- CI validates the skill with the official `skills-ref`, installed from the Agent Skills
  repository.
- Claude apps upload location updated to Customize > Skills.

## [1.0.0] - 2026-11-08

### Added

- `architectural-concept-design` skill following the Agent Skills specification: a workflow from
  brief to checked concept design, five reference guides, and templates for the brief,
  specification and design model.
- Concept design engine (`scripts/concept.py`) with `init`, `check`, `build`, `schedule` and
  `render`.
- Design model in JSON, with a JSON Schema: site, levels, partitions, typed openings, rooms with
  cutouts, straight and U stairs, 30 furniture types, gable and flat roofs, and footprints that
  are unions of rectangles.
- Design rules:
  - errors: reachability, door-swing clearance, furniture clashes, area limits, site boundary
    and setbacks
  - warnings: daylight ratio, door widths, bedroom size, stair comfort and width, rooms drawn
    over walls
- Drawing set:
  - an A3 cover with an exact area schedule, a site plan with the buildable zone, a plan per
    level, four elevations and section A-A
  - each sheet as DXF R2018 on AIA / NCS layers, PDF and PNG, with an audit of every DXF
  - a true-size DXF of every plan
- Furnished 3D model as one offline HTML file (three.js r147): cutaway levels, the whole
  building with roof and site, deep links, and headless renders.
- Evaluation cases in the `claude plugin eval` layout, an engine test suite, CI, and an example
  project.

[Unreleased]: https://github.com/Mhrnqaruni/ai-agent-skill-architectural-concept-design/compare/v1.0.1...HEAD
[1.0.1]: https://github.com/Mhrnqaruni/ai-agent-skill-architectural-concept-design/releases/tag/v1.0.1
[1.0.0]: https://github.com/Mhrnqaruni/ai-agent-skill-architectural-concept-design/releases/tag/v1.0.0
