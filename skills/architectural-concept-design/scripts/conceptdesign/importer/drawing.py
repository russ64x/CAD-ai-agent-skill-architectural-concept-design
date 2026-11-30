"""A neutral plan drawing: what any source (DXF now, PDF later) is reduced to before recognition.

Everything is in metres in plan coordinates. Each item carries a role, decided by the reader from
layer names, block names or (for sources without layers) line styles:

    wall     wall faces, as segments or as thin rectangles
    door     door leaves and swings
    window   glazing lines
    stair    stair treads and arrows
    text     room names and other labels
    other    anything else that might still help (arcs on unknown layers can be door swings)
"""
from __future__ import annotations

from dataclasses import dataclass, field

ROLES = ("wall", "door", "window", "stair", "text", "other")


@dataclass
class Arc:
    center: tuple
    radius: float
    points: list          # sampled along the arc, start to end, in plan coordinates
    role: str = "other"

    @property
    def mid(self):
        return self.points[len(self.points) // 2]


@dataclass
class Label:
    text: str
    at: tuple             # the approximate centre of the text
    role: str = "text"
    layer: str = ""


@dataclass
class Drawing:
    segments: list = field(default_factory=list)   # (x0, y0, x1, y1, role)
    rects: list = field(default_factory=list)      # ((x0, y0, x1, y1), role): closed axis-aligned rectangles
    arcs: list = field(default_factory=list)       # Arc
    labels: list = field(default_factory=list)     # Label
    source: str = ""
    units: str = "m"
    scale: float = 1.0                            # source units -> metres
    notes: list = field(default_factory=list)      # what the reader assumed or skipped
    layers: dict = field(default_factory=dict)     # layer name -> role, for the report
    imperial: bool = False                         # drawn in feet and inches: take-offs default to LF / SF
    glazing_from_other: bool = False               # sources without layers: thin lines along a gap are glazing
