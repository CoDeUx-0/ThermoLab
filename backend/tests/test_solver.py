"""Solver validation against analytical solutions."""

import math

import numpy as np
import pytest

from thermolab.engine.constants import SIGMA
from thermolab.engine.errors import ModelError
from thermolab.engine.heat_transfer import radiation_conductance
from thermolab.engine.network import Conductor, Node, ThermalNetwork
from thermolab.engine.solver import SolverSettings, TransientSettings, solve_steady, solve_transient

T_AMB = 298.15


def _net(nodes, edges):
    net = ThermalNetwork()
    net.add_node(Node("amb", "Ambient", "boundary", fixed_temperature_k=T_AMB))
    for nid, q, c in nodes:
        net.add_node(Node(nid, nid, "component", heat_w=q, capacitance_j_k=c))
    for i, (a, b, R) in enumerate(edges):
        net.add_conductor(Conductor.constant(f"e{i}", a, b, "resistance", f"e{i}", 1 / R, {}))
    return net


def test_single_source_single_resistance():
    res = solve_steady(_net([("n", 10.0, 0)], [("n", "amb", 2.5)]))
    assert res.converged and res.iterations == 1
    assert res.temperatures_k["n"] == pytest.approx(T_AMB + 25.0, abs=1e-10)
    assert res.removed_w == pytest.approx(10.0)


def test_series_resistances():
    # source -> R1 -> m -> R2 -> amb
    res = solve_steady(_net([("s", 5.0, 0), ("m", 0.0, 0)], [("s", "m", 1.0), ("m", "amb", 3.0)]))
    assert res.temperatures_k["s"] == pytest.approx(T_AMB + 5 * 4.0)
    assert res.temperatures_k["m"] == pytest.approx(T_AMB + 5 * 3.0)


def test_parallel_resistances():
    res = solve_steady(_net([("s", 8.0, 0)], [("s", "amb", 2.0), ("s", "amb", 2.0), ("s", "amb", 4.0)]))
    R = 1 / (1 / 2 + 1 / 2 + 1 / 4)
    assert res.temperatures_k["s"] == pytest.approx(T_AMB + 8 * R)
    flows = sorted(e.heat_flow_w for e in res.edges)
    assert flows == pytest.approx(sorted([8 * R / 2, 8 * R / 2, 8 * R / 4]))


def test_multiple_sources_superposition():
    # Two sources sharing a common node: a -R1- c -R3- amb, b -R2- c
    Qa, Qb, R1, R2, R3 = 3.0, 7.0, 1.5, 0.5, 2.0
    res = solve_steady(_net([("a", Qa, 0), ("b", Qb, 0), ("c", 0, 0)], [("a", "c", R1), ("b", "c", R2), ("c", "amb", R3)]))
    Tc = T_AMB + (Qa + Qb) * R3
    assert res.temperatures_k["c"] == pytest.approx(Tc)
    assert res.temperatures_k["a"] == pytest.approx(Tc + Qa * R1)
    assert res.temperatures_k["b"] == pytest.approx(Tc + Qb * R2)
    assert res.energy_balance_error < 1e-12


def test_bridge_network_against_direct_matrix():
    # Wheatstone-bridge style network with interconnected paths, compared with a hand-assembled system.
    edges = [("a", "b", 1.0), ("a", "c", 2.0), ("b", "c", 0.5), ("b", "amb", 3.0), ("c", "amb", 1.5)]
    res = solve_steady(_net([("a", 4.0, 0), ("b", 1.0, 0), ("c", 2.0, 0)], edges))
    idx = {"a": 0, "b": 1, "c": 2}
    A = np.zeros((3, 3)); rhs = np.array([4.0, 1.0, 2.0])
    for a, b, R in edges:
        g = 1 / R
        A[idx[a], idx[a]] += g
        if b == "amb":
            rhs[idx[a]] += g * T_AMB
        else:
            A[idx[b], idx[b]] += g; A[idx[a], idx[b]] -= g; A[idx[b], idx[a]] -= g
    x = np.linalg.solve(A, rhs)
    for k, i in idx.items():
        assert res.temperatures_k[k] == pytest.approx(x[i], abs=1e-9)


def test_underdetermined_model_is_rejected():
    net = _net([("a", 1.0, 0), ("island", 1.0, 0)], [("a", "amb", 1.0)])
    with pytest.raises(ModelError) as exc:
        solve_steady(net)
    assert exc.value.code == "underdetermined"
    assert "island" in exc.value.refs


def test_zero_resistance_is_rejected():
    with pytest.raises(ModelError):
        Conductor.constant("e", "a", "b", "resistance", "bad", 0.0, {})


def test_radiation_only_nonlinear():
    eps, A, Q, Tsur = 0.9, 0.05, 20.0, 300.0
    net = ThermalNetwork()
    net.add_node(Node("sur", "Surroundings", "boundary", fixed_temperature_k=Tsur))
    net.add_node(Node("p", "Plate", "component", heat_w=Q))
    net.add_conductor(Conductor("r", "p", "sur", "radiation", "rad",
                                lambda Ta, Tb, t: (radiation_conductance(eps, A, Ta, Tb), {}), nonlinear=True))
    res = solve_steady(net, SolverSettings(tolerance_k=1e-9))
    exact = (Q / (eps * SIGMA * A) + Tsur**4) ** 0.25
    assert res.converged and res.iterations > 1
    assert res.temperatures_k["p"] == pytest.approx(exact, abs=1e-6)


def test_non_convergence_is_reported_not_hidden():
    eps, A, Q, Tsur = 0.9, 0.05, 20.0, 300.0
    net = ThermalNetwork()
    net.add_node(Node("sur", "S", "boundary", fixed_temperature_k=Tsur))
    net.add_node(Node("p", "P", "component", heat_w=Q))
    net.add_conductor(Conductor("r", "p", "sur", "radiation", "rad",
                                lambda Ta, Tb, t: (radiation_conductance(eps, A, Ta, Tb), {}), nonlinear=True))
    res = solve_steady(net, SolverSettings(tolerance_k=1e-12, max_iterations=2))
    assert not res.converged
    assert any(i.code == "not_converged" and i.severity == "error" for i in res.issues)


def test_transient_rc_matches_exact_backward_euler_and_analytic():
    Q, R, C = 10.0, 2.0, 500.0  # tau = 1000 s
    tau, dT_inf = R * C, Q * R
    net = _net([("n", Q, C)], [("n", "amb", R)])
    dt = 10.0
    res = solve_transient(net, TransientSettings(duration_s=5000.0, time_step_s=dt, initial_temperature_k=T_AMB))
    T = np.array(res.temperatures_k["n"]) - T_AMB
    n = np.arange(len(T))
    exact_be = dT_inf * (1 - (1 + dt / tau) ** (-n))
    assert T == pytest.approx(exact_be, abs=1e-9)
    analytic = dT_inf * (1 - np.exp(-np.array(res.times_s) / tau))
    assert np.max(np.abs(T - analytic)) < 0.02 * dT_inf  # first-order error at dt/tau = 0.01


def test_transient_cooling_and_energy_storage():
    R, C, T0 = 1.0, 200.0, T_AMB + 40.0
    net = _net([("n", 0.0, C)], [("n", "amb", R)])
    res = solve_transient(net, TransientSettings(duration_s=2000.0, time_step_s=1.0, initial_temperature_k=T0))
    T = np.array(res.temperatures_k["n"]) - T_AMB
    analytic = 40.0 * np.exp(-np.array(res.times_s) / (R * C))
    assert np.max(np.abs(T - analytic)) < 0.1
    # Discrete energy conservation of backward Euler: sum(Q_out^{n+1} dt) = C (T^0 - T^N) exactly.
    dt = 1.0
    released = C * (res.temperatures_k["n"][0] - res.temperatures_k["n"][-1])
    assert sum(q * dt for q in res.heat_out_w[1:]) == pytest.approx(released, rel=1e-9)


def test_transient_coarse_step_warning():
    net = _net([("n", 1.0, 10.0)], [("n", "amb", 1.0)])  # tau = 10 s
    res = solve_transient(net, TransientSettings(duration_s=100.0, time_step_s=50.0, initial_temperature_k=T_AMB))
    assert any(i.code == "coarse_time_step" for i in res.issues)


def test_transient_rejects_invalid_settings():
    net = _net([("n", 1.0, 10.0)], [("n", "amb", 1.0)])
    with pytest.raises(ModelError):
        solve_transient(net, TransientSettings(duration_s=10.0, time_step_s=0.0, initial_temperature_k=T_AMB))


def test_nonlinear_transient_predictor_converges_to_the_same_steps():
    """The first Picard iterate of each step is extrapolated from the last two steps: the accepted temperatures are
    the same backward-Euler fixed point (checked against a run converged far tighter) at fewer evaluations."""
    eps, A, Q = 0.9, 0.05, 20.0
    calls = [0]

    def rad(Ta, Tb, t):
        calls[0] += 1
        return radiation_conductance(eps, A, Ta, Tb), {}

    def run(tol):
        net = ThermalNetwork()
        net.add_node(Node("sur", "Surroundings", "boundary", fixed_temperature_k=300.0))
        net.add_node(Node("p", "Plate", "component", heat_w=Q, capacitance_j_k=400.0))
        net.add_conductor(Conductor("r", "p", "sur", "radiation", "rad", rad, nonlinear=True))
        calls[0] = 0
        res = solve_transient(net, TransientSettings(duration_s=3000.0, time_step_s=5.0, initial_temperature_k=300.0,
                                                     tolerance_k=tol, max_iterations=60))
        return np.array(res.temperatures_k["p"]), calls[0]

    T, n = run(1e-5)
    T_ref, _ = run(1e-11)
    assert np.max(np.abs(T - T_ref)) < 1e-5
    assert n <= 2.1 * 600  # two evaluations per step here (about three without the predictor: 1792)
