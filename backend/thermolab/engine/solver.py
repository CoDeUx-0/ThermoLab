"""Steady-state and transient solvers for a :class:`ThermalNetwork`.

Steady state
    Energy balance at each unknown node i:  sum_j G_ij (T_i - T_j) = Q_i
    -> linear system  A T = b, solved directly (LU, numpy.linalg.solve).
    Nonlinear conductors (natural convection, radiation, k(T)) are handled by Picard
    (successive substitution) iteration: evaluate G at the current temperatures, solve
    the linear system, under-relax, repeat until max |dT| < tolerance.

Transient (lumped capacitance)
    C_i dT_i/dt = Q_i - sum_j G_ij (T_i - T_j)
    Backward (implicit) Euler: (C/dt + A) T^{n+1} = C/dt T^n + b(t^{n+1}),
    with Picard iteration inside each step for nonlinear conductors.
    Backward Euler is unconditionally stable and first-order accurate in time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .errors import Issue, ModelError, SolverError
from .network import Calc, ThermalNetwork


@dataclass
class SolverSettings:
    tolerance_k: float = 1e-6
    max_iterations: int = 200
    relaxation: float = 1.0
    initial_guess_k: float | None = None  # None -> mean boundary temperature + 10 K

    def validate(self) -> None:
        if not (self.tolerance_k > 0):
            raise ModelError("invalid_solver", "Solver tolerance must be positive")
        if self.max_iterations < 1:
            raise ModelError("invalid_solver", "Maximum iterations must be at least 1")
        if not (0 < self.relaxation <= 1):
            raise ModelError("invalid_solver", "Relaxation factor must lie in (0, 1]")


@dataclass
class EdgeState:
    id: str
    a: str
    b: str
    kind: str
    label: str
    conductance_w_k: float
    heat_flow_w: float  # positive a -> b
    calc: Calc
    meta: dict[str, Any]


@dataclass
class SteadyResult:
    converged: bool
    iterations: int
    temperatures_k: dict[str, float]
    edges: list[EdgeState]
    history: list[dict[str, float]]  # per-iteration max |dT| and energy residual
    generated_w: float
    removed_w: float
    max_node_residual_w: float
    condition_number: float
    issues: list[Issue] = field(default_factory=list)

    @property
    def energy_balance_error(self) -> float:
        return abs(self.generated_w - self.removed_w) / max(abs(self.generated_w), 1e-12)


class _Assembler:
    def __init__(self, net: ThermalNetwork):
        self.net = net
        self.unknown = net.unknown_ids
        self.index = {nid: i for i, nid in enumerate(self.unknown)}
        self.n = len(self.unknown)
        # vectorised assembly: conductor end indices (-1 for a fixed-temperature node) and the one-sided conductors
        ia = np.array([self.index.get(c.a, -1) for c in net.conductors], dtype=int)
        ib = np.array([self.index.get(c.b, -1) for c in net.conductors], dtype=int)
        self._a_in, self._b_in = np.flatnonzero(ia >= 0), np.flatnonzero(ib >= 0)
        self._ra, self._rb = ia[self._a_in], ib[self._b_in]
        self._both = np.flatnonzero((ia >= 0) & (ib >= 0))
        self._ba, self._bb = ia[self._both], ib[self._both]
        self._one = [(k, int(ia[k]), c.b) if ia[k] >= 0 else (k, int(ib[k]), c.a)
                     for k, c in enumerate(net.conductors) if (ia[k] >= 0) != (ib[k] >= 0)]

    def evaluate(self, T: dict[str, float], t: float | None) -> list[tuple[float, Calc]]:
        out = []
        cache = self.__dict__.setdefault("_const", {})
        for c in self.net.conductors:
            if not c.nonlinear and not c.time_dependent:
                if c.id not in cache:
                    cache[c.id] = c.evaluate(T[c.a], T[c.b], t)
                G, calc = cache[c.id]
            else:
                G, calc = c.evaluate(T[c.a], T[c.b], t)
            if not math.isfinite(G) or G < 0:
                raise SolverError("invalid_conductance", f"{c.label}: evaluated conductance {G} W/K is invalid")
            out.append((G, calc))
        return out

    def assemble(self, G: list[tuple[float, Calc]], T: dict[str, float], t: float | None):
        A = np.zeros((self.n, self.n))
        b = np.array([self.net.nodes[nid].heat_at(t) for nid in self.unknown], dtype=float).reshape(self.n)
        if not G:
            return A, b
        g = np.fromiter((gg for gg, _ in G), dtype=float, count=len(G))
        np.add.at(A, (self._ra, self._ra), g[self._a_in])
        np.add.at(A, (self._rb, self._rb), g[self._b_in])
        gb = g[self._both]
        np.add.at(A, (self._ba, self._bb), -gb)
        np.add.at(A, (self._bb, self._ba), -gb)
        for k, i, fixed in self._one:  # one end at a fixed temperature: it goes to the right-hand side
            b[i] += g[k] * T[fixed]
        return A, b

    def boundary_temperatures(self) -> dict[str, float]:
        return {nid: float(self.net.nodes[nid].fixed_temperature_k) for nid in self.net.boundary_ids}


def _solve_linear(A: np.ndarray, b: np.ndarray) -> np.ndarray:
    try:
        x = np.linalg.solve(A, b)
    except np.linalg.LinAlgError as exc:
        raise SolverError("singular", f"Conductance matrix is singular: {exc}") from exc
    if not np.all(np.isfinite(x)):
        raise SolverError("non_finite", "Linear solve produced non-finite temperatures")
    return x


def _edge_states(net: ThermalNetwork, G, T) -> list[EdgeState]:
    return [
        EdgeState(c.id, c.a, c.b, c.kind, c.label, g, g * (T[c.a] - T[c.b]), calc, c.meta)
        for c, (g, calc) in zip(net.conductors, G)
    ]


def solve_steady(net: ThermalNetwork, settings: SolverSettings | None = None) -> SteadyResult:
    settings = settings or SolverSettings()
    settings.validate()
    asm = _Assembler(net)
    if asm.n == 0:
        raise ModelError("no_unknowns", "The thermal model has no unknown temperatures to solve for.")

    Tb = asm.boundary_temperatures()
    guess = settings.initial_guess_k if settings.initial_guess_k is not None else float(np.mean(list(Tb.values()))) + 10.0
    T: dict[str, float] = {**Tb, **{nid: guess for nid in asm.unknown}}

    G = asm.evaluate(T, None)
    net.check_determinacy(active=lambda c, _g={id(c): g for c, (g, _) in zip(net.conductors, G)}: _g[id(c)] > 0)

    history: list[dict[str, float]] = []
    nonlinear = net.is_nonlinear
    max_iter = settings.max_iterations if nonlinear else 1
    converged = False
    cond = float("nan")
    x = np.array([T[nid] for nid in asm.unknown])

    for it in range(1, max_iter + 1):
        A, b = asm.assemble(G, T, None)
        x_new = _solve_linear(A, b)
        if it == 1:
            cond = float(np.linalg.cond(A))
        delta = float(np.max(np.abs(x_new - x)))
        x = x + settings.relaxation * (x_new - x) if nonlinear else x_new
        if np.any(x <= 0):
            raise SolverError("non_physical", "Iteration produced a non-positive absolute temperature")
        T.update(zip(asm.unknown, x.tolist()))
        G = asm.evaluate(T, None)
        A2, b2 = asm.assemble(G, T, None)
        residual = float(np.max(np.abs(A2 @ x - b2)))
        history.append({"iteration": it, "max_delta_k": delta, "max_residual_w": residual})
        if not nonlinear or delta < settings.tolerance_k:
            converged = True
            break

    edges = _edge_states(net, G, T)
    generated = sum(net.nodes[nid].heat_at(None) for nid in asm.unknown)
    removed = 0.0
    for e in edges:
        if net.nodes[e.b].is_boundary and not net.nodes[e.a].is_boundary:
            removed += e.heat_flow_w
        elif net.nodes[e.a].is_boundary and not net.nodes[e.b].is_boundary:
            removed -= e.heat_flow_w

    issues: list[Issue] = []
    if not converged:
        issues.append(Issue("error", "not_converged",
                            f"Nonlinear iteration did not converge within {settings.max_iterations} iterations "
                            f"(last max |dT| = {history[-1]['max_delta_k']:.3g} K). Results are not valid."))
    if cond > 1e12:
        issues.append(Issue("warning", "ill_conditioned",
                            f"Conductance matrix is ill-conditioned (cond = {cond:.2g}); "
                            "results may be sensitive to round-off. Check for extreme resistance ratios."))

    return SteadyResult(
        converged=converged, iterations=len(history), temperatures_k=T, edges=edges, history=history,
        generated_w=generated, removed_w=removed, max_node_residual_w=history[-1]["max_residual_w"],
        condition_number=cond, issues=issues,
    )


# --- Transient ---------------------------------------------------------------------------

@dataclass
class TransientSettings:
    duration_s: float
    time_step_s: float
    initial_temperature_k: float | dict[str, float]
    tolerance_k: float = 1e-5
    max_iterations: int = 50
    output_every: int = 1
    accuracy_nodes: list[str] | None = None  # nodes whose time constants govern the Δt accuracy check

    def validate(self) -> None:
        if not (self.duration_s > 0):
            raise ModelError("invalid_transient", "Simulation duration must be positive")
        if not (self.time_step_s > 0):
            raise ModelError("invalid_transient", "Time step must be positive")
        if self.time_step_s > self.duration_s:
            raise ModelError("invalid_transient", "Time step exceeds simulation duration")
        if self.duration_s / self.time_step_s > 200_000:
            raise ModelError("invalid_transient", "More than 200 000 time steps requested; increase the time step")
        if self.output_every < 1:
            raise ModelError("invalid_transient", "Output interval must be at least 1 step")


@dataclass
class TransientResult:
    times_s: list[float]
    temperatures_k: dict[str, list[float]]  # node id -> series
    heat_in_w: list[float]
    heat_out_w: list[float]
    stored_rate_w: list[float]
    fastest_time_constant_s: float
    steps: int
    max_picard_iterations: int
    issues: list[Issue] = field(default_factory=list)


def solve_transient(net: ThermalNetwork, settings: TransientSettings,
                    on_step: Callable[[float, float, dict, list], None] | None = None) -> TransientResult:
    """Backward Euler with Picard iteration per step. `on_step(t, h, T, G)` is called at t = 0 (h = 0) and after
    every converged step with the step size h, the node temperatures and the conductance set used (a sub-model
    can co-step with the network on exactly the same boundary data)."""
    settings.validate()
    asm = _Assembler(net)
    if asm.n == 0:
        raise ModelError("no_unknowns", "The thermal model has no unknown temperatures to solve for.")
    Tb = asm.boundary_temperatures()
    init = settings.initial_temperature_k
    T: dict[str, float] = dict(Tb)
    for nid in asm.unknown:
        T[nid] = init[nid] if isinstance(init, dict) else init
        if not (T[nid] > 0):
            raise ModelError("invalid_transient", "Initial temperature must be a positive absolute temperature")

    C = np.array([net.nodes[nid].capacitance_j_k for nid in asm.unknown])
    if np.any(C < 0):
        raise ModelError("invalid_capacitance", "Negative thermal capacitance")
    if not np.any(C > 0):
        raise ModelError("no_capacitance", "No node has thermal capacitance; a transient analysis is meaningless.")

    dt = settings.time_step_s
    nsteps = int(math.ceil(settings.duration_s / dt - 1e-9))
    issues: list[Issue] = []

    # Time-constant check at t = 0. Massless nodes (e.g. junctions) are eliminated first
    # (Schur complement) so that each capacitive node's time constant reflects the
    # conductance that actually drains its stored energy.
    G0 = asm.evaluate(T, 0.0)
    A0, _ = asm.assemble(G0, T, 0.0)
    cap = C > 0
    if np.all(cap):
        A_eff = A0
    else:
        Acc, Acm, Amm = A0[np.ix_(cap, cap)], A0[np.ix_(cap, ~cap)], A0[np.ix_(~cap, ~cap)]
        A_eff = Acc - Acm @ np.linalg.solve(Amm, Acm.T)
    cap_ids = [nid for nid, c in zip(asm.unknown, cap) if c]
    diag = dict(zip(cap_ids, np.diag(A_eff)))
    Cmap = dict(zip(asm.unknown, C))
    watch = [n for n in (settings.accuracy_nodes or cap_ids) if n in diag and diag[n] > 0]
    taus = {n: Cmap[n] / diag[n] for n in watch}
    tau_node = min(taus, key=taus.get) if taus else None
    tau_min = float(taus[tau_node]) if tau_node else float("inf")
    if dt > tau_min:
        issues.append(Issue("warning", "coarse_time_step",
                            f"Time step {dt:g} s is not small compared with the time constant of "
                            f"{net.nodes[tau_node].label} ({tau_min:.3g} s). Backward Euler remains stable, but its "
                            f"fast response will be smoothed; use Δt ≤ {0.5 * tau_min:.2g} s to resolve it."))

    def record(t, G):
        # G is the conductance set from the final Picard iterate (within tolerance of T).
        times.append(t)
        for nid in net.nodes:
            series[nid].append(T[nid])
        edges = _edge_states(net, G, T)
        qin = sum(net.nodes[nid].heat_at(t) for nid in asm.unknown)
        qout = 0.0
        for e in edges:
            if net.nodes[e.b].is_boundary and not net.nodes[e.a].is_boundary:
                qout += e.heat_flow_w
            elif net.nodes[e.a].is_boundary and not net.nodes[e.b].is_boundary:
                qout -= e.heat_flow_w
        heat_in.append(qin)
        heat_out.append(qout)
        stored.append(qin - qout)

    times: list[float] = []
    series: dict[str, list[float]] = {nid: [] for nid in net.nodes}
    heat_in: list[float] = []
    heat_out: list[float] = []
    stored: list[float] = []
    record(0.0, G0)
    if on_step:
        on_step(0.0, 0.0, dict(T), G0)

    x_old = np.array([T[nid] for nid in asm.unknown])
    x_prev, h_prev = None, None
    max_picard = 0
    nonlinear = net.is_nonlinear or any(c.time_dependent for c in net.conductors)
    for step in range(1, nsteps + 1):
        t = min(step * dt, settings.duration_s)
        h = t - (step - 1) * dt
        x = x_old.copy()
        if net.is_nonlinear and x_prev is not None:
            # first Picard iterate: linear extrapolation of the last two steps (the converged answer is the same
            # fixed point to within the tolerance; it typically saves one conductance evaluation per step)
            xp = x_old + (x_old - x_prev) * (h / h_prev)
            if np.all(xp > 0):
                x = xp
                T.update(zip(asm.unknown, x.tolist()))
        converged = False
        G = G0
        for it in range(1, (settings.max_iterations if nonlinear else 1) + 1):
            G = asm.evaluate(T, t)
            A, b = asm.assemble(G, T, t)
            M = A + np.diag(C / h)
            rhs = b + C / h * x_old
            x_new = _solve_linear(M, rhs)
            delta = float(np.max(np.abs(x_new - x)))
            x = x_new
            T.update(zip(asm.unknown, x.tolist()))
            max_picard = max(max_picard, it)
            if not net.is_nonlinear or delta < settings.tolerance_k:
                converged = True
                break
        if not converged:
            raise SolverError("not_converged",
                              f"Picard iteration did not converge at t = {t:g} s (max |dT| = {delta:.3g} K). "
                              "Reduce the time step.")
        if np.any(x <= 0):
            raise SolverError("non_physical", f"Non-positive absolute temperature at t = {t:g} s")
        x_prev, h_prev, x_old = x_old, h, x
        if on_step:
            on_step(t, h, dict(T), G)
        if step % settings.output_every == 0 or step == nsteps:
            record(t, G)

    return TransientResult(
        times_s=times, temperatures_k=series, heat_in_w=heat_in, heat_out_w=heat_out,
        stored_rate_w=stored, fastest_time_constant_s=tau_min, steps=nsteps,
        max_picard_iterations=max_picard, issues=issues,
    )
