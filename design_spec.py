"""Lightweight design-spec dataclasses used to describe a generated asset.

These were extracted from the retired ``structured_generation`` module. Only the
data carriers survive: the TRELLIS pipeline constructs a ``DesignSpec`` purely for
result metadata and serialization (``to_dict``); the old OpenSCAD/DSL builders that
once consumed them have been removed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class PartSpec:
    name: str
    role: str
    backend: str
    export_name: str
    material_assumption: str = "PLA"
    transform: Dict[str, List[float]] = field(
        default_factory=lambda: {
            "translation": [0.0, 0.0, 0.0],
            "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
        }
    )
    mating_features: List[str] = field(default_factory=list)
    clearance_mm: float = 0.30
    color: str = "#60a5fa"
    print_orientation_hint: str = "flat_base_down"
    params: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


@dataclass
class DesignSpec:
    domain: str
    object_type: str
    style: str
    primary_use: str
    print_goal: str
    target_mm: float
    manufacturing: Dict[str, Any]
    assembly: Dict[str, Any]
    parts: List[PartSpec]
    constraints: Dict[str, Any]
    symmetry: str
    base_requirement: str
    hollowing: str
    notes_for_compiler: List[str] = field(default_factory=list)
    planner: str = "heuristic_planner_v1"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
