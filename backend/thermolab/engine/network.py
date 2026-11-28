"""Thermal network graph.

Nodes hold a temperature state. A node is either *unknown* (solved for) or a *boundary*
with a prescribed temperature. Conductors (edges) carry heat between two nodes:

    Q_ab = G_ab(T_a, T_b, t) * (T_a - T_b)

A conductor may be linear (constant G), nonlinear (G depends on temperature, e.g.
natural convection, radiation, temperature-dependent conductivity) and/or time-dependent
(e.g. a fan switched on during a transient run).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import ModelError

Calc = dict[str, Any]
EvalFn = Callable[[float, float, float | None], tuple[float, Calc]]


@dataclass
class Node:
    id: str
    label: str
    kind: str  # junction | component | air | wall_inner | wall_outer | boundary
    fixed_temperature_k: float | None = None
    heat_w: float = 0.0
    heat_schedule: Callable[[float], float] | None = None  # transient override, W at time t
    capacitance_j_k: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def is_boundary(self) -> bool:
        return self.fixed_temperature_k is not None

    def heat_at(self, t: float | None) -> float:
        if t is not None and self.heat_schedule is not None:
            return self.heat_schedule(t)
        return self.heat_w


@dataclass
class Conductor:
    id: str
    a: str
    b: str
    kind: str  # conduction | convection | radiation | advection | resistance | junction
    label: str
    evaluate: EvalFn
    nonlinear: bool = False
    time_dependent: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def constant(id: str, a: str, b: str, kind: str, label: str, G: float, calc: Calc, **meta: Any) -> "Conductor":
        if not (G > 0):
            raise ModelError(
                "invalid_conductance",
                f"{label}: conductance must be positive (got {G} W/K, i.e. resistance "
                f"{'infinite' if G == 0 else 1 / G} K/W)",
            )
        calc = {**calc, "conductance_w_k": G}
        return Conductor(id, a, b, kind, label, lambda Ta, Tb, t: (G, calc), meta=meta)


class ThermalNetwork:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.conductors: list[Conductor] = []

    def add_node(self, node: Node) -> Node:
        if node.id in self.nodes:
            raise ModelError("duplicate_node", f"Duplicate thermal node id '{node.id}'")
        self.nodes[node.id] = node
        return node

    def add_conductor(self, c: Conductor) -> Conductor:
        for end in (c.a, c.b):
            if end not in self.nodes:
                raise ModelError("unknown_node", f"{c.label}: references unknown node '{end}'")
        if c.a == c.b:
            raise ModelError("self_loop", f"{c.label}: both ends attach to the same node '{c.a}'")
        self.conductors.append(c)
        return c

    @property
    def unknown_ids(self) -> list[str]:
        return [n.id for n in self.nodes.values() if not n.is_boundary]

    @property
    def boundary_ids(self) -> list[str]:
        return [n.id for n in self.nodes.values() if n.is_boundary]

    @property
    def is_nonlinear(self) -> bool:
        return any(c.nonlinear for c in self.conductors)

    def check_determinacy(self, active: Callable[[Conductor], bool] = lambda c: True) -> None:
        """Every unknown node must be connected (through conductors) to at least one
        boundary node, otherwise its temperature is undetermined and the conductance
        matrix is singular."""
        if not self.boundary_ids:
            raise ModelError("no_boundary", "The thermal model has no temperature boundary (ambient or fixed).")
        adj: dict[str, list[str]] = {nid: [] for nid in self.nodes}
        for c in self.conductors:
            if active(c):
                adj[c.a].append(c.b)
                adj[c.b].append(c.a)
        seen = set(self.boundary_ids)
        queue = deque(self.boundary_ids)
        while queue:
            n = queue.popleft()
            for m in adj[n]:
                if m not in seen:
                    seen.add(m)
                    queue.append(m)
        floating = [self.nodes[n] for n in self.unknown_ids if n not in seen]
        if floating:
            names = ", ".join(n.label for n in floating)
            raise ModelError(
                "underdetermined",
                f"Model is underdetermined: no heat path from [{names}] to any temperature boundary. "
                "Add a thermal connection or convection path.",
                refs=[n.id for n in floating],
            )
