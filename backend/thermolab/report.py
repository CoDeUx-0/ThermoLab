"""Engineering report (printable HTML). Every number comes from the stored run record:
inputs from the project snapshot, outputs from the solver result. Inputs and calculated
values are labelled separately."""

from __future__ import annotations

import base64
import struct
from html import escape

C0 = 273.15
FACE_ORDER = ["left", "right", "front", "back", "top", "bottom"]


def _c(k):
    return "—" if k is None else f"{k - C0:.1f}"


def _n(v, fmt="{:.3g}"):
    return "—" if v is None else fmt.format(v)


def _table(headers, rows, cls=""):
    th = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def _tag(kind):
    return {"in": '<span class="tag in">Input</span>', "calc": '<span class="tag calc">Calculated</span>',
            "lib": '<span class="tag lib">Library</span>'}[kind]


# Light-paper equivalents of the DESIGN.md semantic tokens (the app's are tuned for its dark panels). Every value
# reaches at least 4.5:1 on the white report background, so 10 px series labels in these colours pass WCAG 2.2 AA
# for text, and the 1.5 px lines pass the 3:1 non-text minimum with margin (ratios are checked in the tests).
REPORT_COLORS = {
    "accent": "#2563eb",  # 5.17:1
    "danger": "#dc2626",  # 4.83:1
    "ok": "#047857",      # 5.48:1 (was #059669, 3.77:1)
    "warn": "#b45309",    # 5.02:1 (was #d97706, 3.19:1)
    "info": "#0e7490",    # 5.36:1 (was #0891b2, 3.68:1)
    "violet": "#7c3aed",  # 5.70:1
    "pink": "#be185d",    # 6.04:1
    "muted": "#4b5563",   # 7.56:1, the lumped / reference curves
}
CHART_PALETTE = [REPORT_COLORS[k] for k in ("accent", "danger", "ok", "warn", "violet", "info", "pink", "muted")]


def number_sections(html: str) -> str:
    """Numbers the report's headings in document order, so they are always consecutive whichever optional
    sections are present: `<h2>§. ` is a main section (1, 2, …) and `<h2>§§. ` a sub-section of the main section
    before it (9a, 9b, …). Each heading gets a matching anchor id (sec-9a)."""
    import re
    main, sub = 0, 0

    def rep(m):
        nonlocal main, sub
        if m.group(1) == "§":
            main, sub = main + 1, 0
            num = str(main)
        else:
            sub += 1
            num = f"{main}{chr(96 + sub)}"
        return f"<h2 id='sec-{num}'>{num}. "

    return re.sub(r"<h2>(§§?)\. ", rep, html)


def render_report(run: dict, transient: dict | None = None, spatial: dict | None = None,
                  transient_spatial: dict | None = None) -> str:
    p = run["project_snapshot"]
    r = run["result"]
    env, enc = p["environment"], p["enclosure"]
    mm = lambda v: f"{v * 1e3:.1f}"
    parts: list[str] = []
    h = parts.append

    h(f"<header><div class='brand'>ThermoLab · Engineering report</div><h1>{escape(p['name'])}</h1>"
      f"<p class='meta'>Run <b>{escape(run['label'])}</b> · {escape(run['created_at'][:19].replace('T', ' '))} UTC · "
      f"engine {escape(run['engine_version'])} · input hash <code>{escape(run['input_hash'])}</code></p>")
    if p.get("illustrative"):
        h("<p class='notice'>All inputs in this project are <b>illustrative engineering assumptions</b>, not measured "
          "or datasheet values. Results demonstrate the method and must not be used as design data.</p>")
    h("</header>")

    if r["status"] != "converged":
        h(f"<section><h2>Run failed</h2><p>{escape(r.get('message', ''))}</p>")
        h(_table(["Severity", "Message"], [[escape(i["severity"]), escape(i["message"])] for i in r["issues"]]))
        h("</section>")
        return _wrap(p["name"], "".join(parts))

    # 1. Project information
    h("<section><h2>§. Project information</h2>")
    h(_table(["Field", "Value"], [["Name", escape(p["name"])], ["Description", escape(p.get("description") or "—")],
                                  ["Project id", f"<code>{escape(p['id'])}</code>"], ["Schema version", str(p["schema_version"])]]))
    h("</section>")

    # 2. Design configuration
    s = enc["size_m"]
    h("<section><h2>§. Design configuration</h2><h3>Enclosure " + _tag("in") + "</h3>")
    h(_table(["External size (mm)", "Wall thickness (mm)", "Wall material", "Outer emissivity"],
             [[f"{mm(s['x'])} × {mm(s['y'])} × {mm(s['z'])}", mm(enc["wall_thickness_m"]), escape(enc["material_id"]),
               _n(enc.get("outer_emissivity")) if enc.get("outer_emissivity") is not None else "material default"]]))
    h("<h3>Components " + _tag("in") + "</h3>")
    h(_table(["Name", "Kind", "Material", "Position (mm)", "Size (mm)", "Power (W)", "R_jc (K/W)", "Limit (°C)"],
             [[escape(c["name"]), c["kind"], escape(c["material_id"]),
               f"{mm(c['position_m']['x'])}, {mm(c['position_m']['y'])}, {mm(c['position_m']['z'])}",
               f"{mm(c['size_m']['x'])} × {mm(c['size_m']['y'])} × {mm(c['size_m']['z'])}",
               f"{c['power_w']:.2f}", _n(c.get("junction_to_case_k_w")),
               (f"{_c(c['temperature_limit_k'])} ({c['limit_basis']})" if c.get("temperature_limit_k") else "—")]
              for c in p["components"]]))
    if p["connections"]:
        h("<h3>Thermal connections " + _tag("in") + "</h3>")
        rows = []
        for cn in p["connections"]:
            m = cn["model"]
            if m["type"] == "resistance":
                desc = f"R = {m['resistance_k_w']:g} K/W"
            elif m["type"] == "heat_pipe":
                desc = f"Heat pipe: R = {m['resistance_k_w']:g} K/W" + (
                    f", Q_max = {m['max_heat_w']:g} W" if m.get("max_heat_w") is not None else ", Q_max not given")
            else:
                layers = " + ".join(f"{l['material_id']} {l['thickness_m'] * 1e3:g} mm" for l in m["layers"])
                desc = f"A = {m['area_m2'] * 1e6:.1f} mm²; {layers}; R''c = {m['contact_resistance_m2k_w']:g} m²K/W"
            rows.append([escape(cn["name"]), escape(cn["a"]), escape(cn["b"]), escape(desc)])
        h(_table(["Name", "From", "To", "Model"], rows))
    if p["fans"]:
        h("<h3>Cooling " + _tag("in") + "</h3>")
        h(_table(["Fan", "Enabled", "Inlet face", "Airflow input", "Rated free air (m³/h)", "Heat to air (W)"],
                 [[escape(f["name"]), "yes" if f["enabled"] else "no", f["face"],
                   (f"fan curve, {len(f.get('curve') or [])} points (ρ_ref {f.get('curve_density_kg_m3', 1.2):g} kg/m³)"
                    if f.get("airflow_mode") == "curve" else f"fixed {f['operating_airflow_m3_s'] * 3600:.2f} m³/h"),
                   _n(f["rated_free_air_flow_m3_s"] and f["rated_free_air_flow_m3_s"] * 3600, "{:.2f}"),
                   f"{f['heat_to_air_w']:g}"] for f in p["fans"]]))
    if p.get("vents"):
        h("<h3>Vent openings " + _tag("in") + "</h3>")
        h(_table(["Vent", "Face", "Size (mm)", "Free-area ratio", "Discharge coeff.", "Effective area (mm²)"],
                 [[escape(v["name"]), v["face"], f"{mm(v['width_m'])} × {mm(v['height_m'])}", f"{v['free_area_ratio']:g}",
                   f"{v['discharge_coefficient']:g}",
                   f"{v['width_m'] * v['height_m'] * v['free_area_ratio'] * v['discharge_coefficient'] * 1e6:.1f}"]
                  for v in p["vents"]]))
        af = p.get("airflow") or {}
        h(f"<p class='small'>Additional flow resistance K = {af.get('additional_resistance_pa_s2_m6', 0):g} Pa·s²/m⁶; "
          f"stack ventilation {'modelled' if af.get('stack_ventilation', True) else 'excluded'}.</p>")
    if p.get("heat_sinks"):
        h("<h3>Heat sinks " + _tag("in") + "</h3>")
        h(_table(["Heat sink", "Mount", "Material", "Base L × W × t (mm)", "Fins (N × H × t, mm)", "Channels along", "Interface"],
                 [[escape(hs["name"]), escape(hs["mount"]), escape(hs["material_id"]),
                   f"{mm(hs['length_m'])} × {mm(hs['width_m'])} × {mm(hs['base_thickness_m'])}",
                   f"{hs['fin_count']} × {mm(hs['fin_height_m'])} × {mm(hs['fin_thickness_m'])}", hs["fin_direction"],
                   escape((f"{hs['interface']['material_id']} {hs['interface']['thickness_m'] * 1e3:g} mm"
                           if hs["interface"].get("material_id") else "none")
                          + (f", R''c {hs['interface']['contact_resistance_m2k_w']:g} m²K/W"
                             if hs["interface"].get("contact_resistance_m2k_w") else ""))]
                  for hs in p["heat_sinks"]], "small"))
    h("</section>")

    # 3. Material properties
    h("<section><h2>§. Material properties " + _tag("lib") + "</h2>")
    h(_table(["Material", "k (W/m·K)", "ρ (kg/m³)", "cp (J/kg·K)", "ε", "Basis", "Source"],
             [[escape(m["name"]), f"{m['conductivity_w_mk']:g}" + (" (k(T) table)" if m.get("conductivity_table") else ""),
               f"{m['density_kg_m3']:g}", f"{m['specific_heat_j_kgk']:g}", _n(m.get("emissivity")),
               m["basis"], escape(m["source"])] for m in r["materials_used"]], "small"))
    h("</section>")

    # 4. Boundary conditions
    h("<section><h2>§. Boundary conditions " + _tag("in") + "</h2>")
    h(_table(["Quantity", "Value"], [
        ["Ambient temperature", f"{_c(env['ambient_temperature_k'])} °C"],
        ["Radiation surroundings", f"{_c(env['surroundings_temperature_k'])} °C" if env.get("surroundings_temperature_k") else "equal to ambient"],
        ["Pressure", f"{env['pressure_pa'] / 1000:.3f} kPa"],
        ["External air velocity", f"{env['external_air_velocity_m_s']:g} m/s"],
        ["External convection", env["external_convection"]["mode"] + (f" (h = {env['external_convection']['h_manual_w_m2k']} W/m²K)" if env["external_convection"]["mode"] == "manual" else "")],
        ["Internal convection", env["internal_convection"]["mode"] + (f" (h = {env['internal_convection']['h_manual_w_m2k']} W/m²K)" if env["internal_convection"]["mode"] == "manual" else "")],
        ["External radiation", "included" if env["radiation_enabled"] else "excluded"],
    ] + [[f"Face: {f}", enc["faces"][f]["type"] + (f" at {_c(enc['faces'][f]['temperature_k'])} °C" if enc["faces"][f]["type"] == "fixed_temperature" else "")] for f in FACE_ORDER]))
    h("</section>")

    # 5-7. Equations, methodology, solver
    h("""<section><h2>§. Governing equations</h2><ul class='eq'>
<li>Conduction (Fourier, 1-D): Q = −kA dT/dx, R<sub>cond</sub> = L/(kA)</li>
<li>Convection (Newton): Q = hA(T<sub>s</sub> − T<sub>f</sub>), R<sub>conv</sub> = 1/(hA), h = Nu·k/L</li>
<li>Radiation (Stefan–Boltzmann): Q = εσA(T<sub>s</sub><sup>4</sup> − T<sub>sur</sub><sup>4</sup>), temperatures in K</li>
<li>Ventilation: Q = ρ c<sub>p</sub> V̇ (T<sub>air</sub> − T<sub>inlet</sub>)</li>
<li>Fan operating point: p<sub>fan</sub>(V̇) = Δp<sub>sys</sub>(V̇) = (ρ/(2A<sub>eff</sub><sup>2</sup>) + K) V̇<sup>2</sup>, A<sub>eff</sub> = Σ C<sub>d</sub> φ A</li>
<li>Stack ventilation: V̇ = A* √(2 g H (T<sub>in</sub> − T<sub>out</sub>)/T<sub>in</sub>), 1/A*<sup>2</sup> = 1/A<sub>in</sub><sup>2</sup> + 1/A<sub>out</sub><sup>2</sup></li>
<li>Fins: η<sub>f</sub> = tanh(mL<sub>c</sub>)/(mL<sub>c</sub>), m = √(2h/(kt)); η<sub>o</sub> = 1 − (N A<sub>f</sub>/A<sub>t</sub>)(1 − η<sub>f</sub>); R<sub>conv</sub> = 1/(η<sub>o</sub> h A<sub>t</sub>)</li>
<li>Nodal energy balance (steady): Σ<sub>j</sub> G<sub>ij</sub>(T<sub>i</sub> − T<sub>j</sub>) = Q<sub>i</sub></li>
<li>Transient (lumped): C<sub>i</sub> dT<sub>i</sub>/dt = Q<sub>i</sub> − Σ<sub>j</sub> G<sub>ij</sub>(T<sub>i</sub> − T<sub>j</sub>), C = ρ c<sub>p</sub> V</li>
</ul></section>""")
    sv = r["solver"]
    h("<section><h2>§. Simulation methodology</h2><p>The enclosure is discretised into a lumped thermal-resistance "
      f"network of {sv['unknowns']} unknown nodes and {sv['conductors']} conductors (components, internal air, inner "
      "and outer surface of each wall face, ambient and radiation boundaries). Convection coefficients are evaluated "
      "from published correlations at the film temperature; nonlinear terms are resolved iteratively.</p></section>")
    h("<section><h2>§. Solver configuration</h2>")
    h(_table(["Setting", "Value"], [["Method", escape(sv["method"])], ["Tolerance", f"{sv['tolerance_k']:g} K"],
                                    ["Max iterations", str(sv["max_iterations"])], ["Relaxation", f"{sv['relaxation']:g}"],
                                    ["Iterations used", str(sv["iterations"])], ["Converged", "yes" if sv["converged"] else "NO"],
                                    ["Max nodal residual", f"{sv['max_node_residual_w']:.2e} W"],
                                    ["Condition number", f"{sv['condition_number']:.2e}"]]))
    h("</section>")

    # 8-9. Results
    sm = r["summary"]
    h("<section><h2>§. Results " + _tag("calc") + "</h2>")
    h(_table(["Quantity", "Value"], [
        ["Total heat generated", f"{sm['total_heat_w']:.3f} W"], ["Heat removed at boundaries", f"{sm['heat_removed_w']:.3f} W"],
        ["Energy balance error", f"{sm['energy_balance_error']:.2e}"], ["Internal air temperature", f"{_c(sm['air_temperature_k'])} °C"],
        ["Highest component (case) temperature", f"{_c(sm['max_component_temperature_k'])} °C"],
        ["Highest junction temperature", f"{_c(sm['max_junction_temperature_k'])} °C"],
    ]))
    h("<h3>Heat removal by path</h3>")
    h(_table(["Path", "Mechanism", "Heat (W)", "Share"],
             [[escape(x["label"]), x["mechanism"], f"{x['heat_w']:.3f}", f"{100 * x['heat_w'] / sm['total_heat_w']:.1f} %" if sm["total_heat_w"] else "—"]
              for x in sorted(r["heat_removal"], key=lambda x: -x["heat_w"])]))
    h("</section><section><h2>§. Component-level results " + _tag("calc") + "</h2>")
    h("<p class='small'>Component temperatures are lumped body (case) estimates. Junction temperatures are shown only "
      "where a junction-to-case resistance was supplied. No spatial temperature field is computed.</p>")
    h(_table(["Component", "Power (W)", "Case (°C)", "Junction (°C)", "Rise over ambient (K)", "Limit (°C)", "Margin (K)", "Status"],
             [[escape(c["name"]), f"{c['power_w']:.2f}", _c(c["case_temperature_k"]), _c(c["junction_temperature_k"]),
               f"{c['temperature_rise_k']:.1f}", f"{_c(c['limit_k'])} ({c['limit_basis']})" if c["limit_k"] else "—",
               _n(c["margin_k"], "{:.1f}"), f"<span class='st {c['status']}'>{c['status'].replace('_', ' ')}</span>"]
              for c in r["components"]]))
    h("</section>")

    if r.get("heat_sinks"):
        h("<section><h2>§§. Heat-sink results " + _tag("calc") + "</h2>")
        h("<p class='small'>Base temperature is the single sink node. h is the channel-averaged coefficient from the "
          "fin-channel correlation named in the regime; the resistance chain runs from the source through the interface, "
          "base conduction and spreading to the fins and into the fluid.</p>")
        rows = []
        for x in r["heat_sinks"]:
            rows.append([escape(x["name"]), _c(x["base_temperature_k"]), f"{x['heat_w']:.2f}", _n(x["h_w_m2k"]),
                         escape(x["regime"] or "—"), _n(x["fin_efficiency"]), _n(x["overall_efficiency"]),
                         f"{x['fin_spacing_m'] * 1e3:.2f}" + (f" (opt. {x['optimum_spacing_m'] * 1e3:.2f})" if x.get("optimum_spacing_m") else ""),
                         _n(x["channel_velocity_m_s"]),
                         " + ".join(f"{_n(x[k])}" for k in ("R_contact_k_w", "R_tim_k_w", "R_base_k_w", "R_spreading_k_w", "R_convection_k_w")),
                         "yes" if x["within_validity_range"] else "<b>no</b>"])
        h(_table(["Heat sink", "Base (°C)", "Heat (W)", "h (W/m²K)", "Regime", "η_f", "η_o", "Fin gap (mm)",
                  "Channel velocity (m/s)", "R contact + TIM + base + spreading + conv (K/W)", "In validity range"], rows, "small"))
        notes = [n for x in r["heat_sinks"] for n in x.get("notes", [])]
        if notes:
            h("<ul class='small'>" + "".join(f"<li>{escape(n)}</li>" for n in dict.fromkeys(notes)) + "</ul>")
        h("</section>")

    a = r.get("airflow") or {}
    if a.get("status") == "ok":
        h("<section><h2>§§. Airflow " + _tag("calc") + "</h2>")
        rows = [["Inlet air density", f"{a['rho_inlet_kg_m3']:.4f} kg/m³"],
                ["Vent effective area Σ Cd φ A", f"{a['vent_effective_area_m2'] * 1e6:.1f} mm²"],
                ["System coefficient C (Δp = C V̇²)", f"{a['system_coefficient_pa_s2_m6']:.4g} Pa·s²/m⁶"],
                ["Total fan airflow", f"{a['total_flow_m3_s'] * 3600:.2f} m³/h ({a['total_flow_m3_s'] / 4.71947e-4:.2f} CFM)"],
                ["Operating static pressure", f"{a['operating_pressure_pa']:.2f} Pa"]]
        if a.get("stack_flow_m3_s") is not None:
            rows.append(["Stack (buoyancy) airflow", f"{a['stack_flow_m3_s'] * 3600:.3f} m³/h"])
        h(_table(["Quantity", "Value"], rows))
        fr = [[escape(f["name"]), "yes" if f["enabled"] else "no", f["mode"], f"{f['flow_m3_s'] * 3600:.2f}",
               _n(f.get("free_air_flow_m3_s") and f["free_air_flow_m3_s"] * 3600, "{:.2f}"),
               (f"{100 * f['flow_m3_s'] / f['free_air_flow_m3_s']:.0f} %" if f.get("free_air_flow_m3_s") else "—"),
               ("<b>possible stall region</b>" if f.get("stalled") else "")] for f in a["fans"]]
        if fr:
            h(_table(["Fan", "Enabled", "Mode", "Installed flow (m³/h)", "Free-air flow (m³/h)", "Share of free air", ""], fr))
        for n in a.get("notes", []):
            h(f"<p class='small'>{escape(n)}</p>")
        h("</section>")

    if transient and transient["result"]["status"] == "converged":
        tr = transient["result"]
        h(f"<section><h2>§§. Transient response " + _tag("calc") + f"</h2><p class='small'>Run {escape(transient['label'])}: "
          f"{tr['solver']['method']}, Δt = {tr['solver']['time_step_s']:g} s, duration {tr['solver']['duration_s']:g} s.</p>")
        h(_svg_plot(tr))
        h(_table(["Node", "Final (°C)", "Peak (°C)", "Time to limit (s)", "Time to threshold (s)"],
                 [[escape(s["label"]), _c(s["final_k"]), _c(s["max_k"]), _n(s["time_to_limit_s"], "{:.0f}"),
                   _n(s["time_to_threshold_s"], "{:.0f}")] for s in tr["series"]]))
        h("</section>")

    if spatial and spatial["result"]["status"] == "converged":
        h(_spatial_section(spatial))

    if transient_spatial and transient_spatial["result"]["status"] == "converged":
        if transient_spatial["result"].get("model") == "block":
            h(_transient_block_section(transient_spatial, run))
        else:
            h(_transient_field_section(transient_spatial, run))

    # 10. Observations — derived only from computed values
    h("<section><h2>§. Engineering observations " + _tag("calc") + "</h2><ul>")
    for line in observations(r):
        h(f"<li>{escape(line)}</li>")
    h("</ul></section>")

    # 11. Assumptions & limitations
    h("<section><h2>§. Assumptions and limitations</h2><ul>")
    for a in r["assumptions"]:
        h(f"<li>{escape(a)}</li>")
    h("</ul>")
    if r["issues"]:
        h("<h3>Solver and model messages</h3>")
        h(_table(["Severity", "Message"], [[i["severity"], escape(i["message"])] for i in r["issues"]], "small"))
    h("</section>")
    return _wrap(p["name"], number_sections("".join(parts)))


def observations(r: dict) -> list[str]:
    out = []
    comps = r["components"]
    sm = r["summary"]
    if comps:
        key = lambda c: c["junction_temperature_k"] or c["case_temperature_k"]
        hot = max(comps, key=key)
        which = "junction" if hot["junction_temperature_k"] else "case"
        out.append(f"Hottest node: {hot['name']} at {key(hot) - C0:.1f} °C ({which}).")
        limited = [c for c in comps if c["margin_k"] is not None]
        if limited:
            tight = min(limited, key=lambda c: c["margin_k"])
            out.append(f"Smallest temperature margin: {tight['name']}, {tight['margin_k']:.1f} K to its {tight['limit_basis']} limit.")
        for c in comps:
            if c["status"] == "exceeded":
                out.append(f"{c['name']} exceeds its {c['limit_basis']} limit by {-c['margin_k']:.1f} K.")
        for c in comps:
            if c["power_w"] > 0 and c["heat_paths"]:
                main = max(c["heat_paths"], key=lambda p: p["heat_w"])
                out.append(f"{c['name']}: {100 * main['heat_w'] / c['power_w']:.0f} % of its heat leaves via “{main['label']}”.")
    if sm["total_heat_w"] > 0:
        by_mech: dict[str, float] = {}
        for x in r["heat_removal"]:
            by_mech[x["mechanism"]] = by_mech.get(x["mechanism"], 0) + x["heat_w"]
        share = ", ".join(f"{k} {100 * v / sm['total_heat_w']:.0f} %" for k, v in sorted(by_mech.items(), key=lambda kv: -kv[1]))
        out.append(f"Heat leaves the system by: {share}.")
    return out


def _svg_plot(tr: dict, peak: tuple[float, float, str] | None = None, label: str = "Temperature versus time") -> str:
    """Temperature-time chart. Series may set `color` and `dash`; `peak` = (time_s, temperature_k, text) marks a point."""
    W, H, pad = 680, 240, 40
    t = tr["times_s"]
    series = [s for s in tr["series"] if s["role"] != "air"] + [s for s in tr["series"] if s["role"] == "air"]
    allv = [v for s in series for v in s["temperature_k"]]
    lo, hi = min(allv) - C0, max(allv) - C0
    hi = hi + (hi - lo) * 0.05 + 1e-9
    # direct labels sit in a column right of the plot, so line ends, the peak mark and the labels never collide
    names = [sl["label"] if len(sl["label"]) <= 30 else sl["label"][:29] + "…" for sl in series]
    right = W - (max(len(n) for n in names) * LABEL_CHAR_W + 14)
    tx = lambda x: pad + (right - pad) * x / t[-1]
    ty = lambda y: H - 25 - (H - 35) * ((y - C0) - lo) / (hi - lo)
    colors = CHART_PALETTE
    lines = []
    col = [s.get("color") or colors[i % len(colors)] for i, s in enumerate(series)]
    # end labels at the final values, pushed apart so they never overlap (≥ 11 px)
    order = sorted(range(len(series)), key=lambda i: ty(series[i]["final_k"]))
    ly, prev = {}, -1e9
    for i in order:
        ly[i] = prev = max(ty(series[i]["final_k"]) - 3, prev + 11)
    for i, s in enumerate(series):
        pts = " ".join(f"{tx(x):.1f},{ty(y):.1f}" for x, y in zip(t, s["temperature_k"]))
        dash = f" stroke-dasharray='{s['dash']}'" if s.get("dash") else ""
        lines.append(f"<polyline fill='none' stroke='{col[i]}' stroke-width='1.5'{dash} points='{pts}'/>")
        lines.append(f"<text x='{right + 6:.1f}' y='{ly[i] + 3:.1f}' font-size='10' fill='{col[i]}'>"
                     f"<title>{escape(s['label'])}</title>{escape(names[i])}</text>")
    if peak:
        px, py = tx(peak[0]), ty(peak[1])
        anchor = "end" if px > right * 0.6 else "start"
        dx = -7 if anchor == "end" else 7
        lines.append(f"<circle cx='{px:.1f}' cy='{py:.1f}' r='4' fill='#fff' stroke='#16181d' stroke-width='1.5'/>"
                     f"<text x='{px + dx:.1f}' y='{max(py - 8, 12):.1f}' text-anchor='{anchor}' font-size='10' fill='#16181d' "
                     f"paint-order='stroke' stroke='#fff' stroke-width='3'>{escape(peak[2])}</text>")
    ticks = "".join(f"<text x='{pad - 4}' y='{ty(v + C0) + 3:.1f}' text-anchor='end' font-size='10'>{v:.0f}</text>"
                    for v in _nice_ticks(lo, hi))
    return (f"<svg viewBox='0 0 {W} {H}' width='100%' role='img' aria-label='{escape(label)}'>"
            f"<line x1='{pad}' y1='{H - 25}' x2='{right:.1f}' y2='{H - 25}' stroke='#6b7280'/>"
            f"<line x1='{pad}' y1='10' x2='{pad}' y2='{H - 25}' stroke='#6b7280'/>{ticks}"
            f"<text x='{(right + pad) / 2:.1f}' y='{H - 5}' text-anchor='middle' font-size='10'>Time (s), 0 – {t[-1]:g}</text>"
            f"<text x='10' y='{H / 2}' font-size='10' transform='rotate(-90 10 {H / 2})' text-anchor='middle'>°C</text>"
            + "".join(lines) + "</svg>")


LABEL_CHAR_W = 6.0  # conservative mean advance of a 10 px sans-serif glyph, in SVG units
THERMAL_STOPS = ["#2b4c9b", "#2f86c9", "#3fb8a8", "#a8d05a", "#f2c14e", "#ef7d3c", "#d9342b"]  # DESIGN.md thermal scale


def _thermal(f: float) -> str:
    rgb = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in THERMAL_STOPS]
    x = min(1.0, max(0.0, f)) * (len(rgb) - 1)
    i = min(len(rgb) - 2, int(x))
    t = x - i
    return "#%02x%02x%02x" % tuple(round(a + (b - a) * t) for a, b in zip(rgb[i], rgb[i + 1]))


FACE_NAMES = {"xmin": "left", "xmax": "right", "ymin": "front", "ymax": "back", "zmin": "bottom", "zmax": "top"}


def _spatial_section(run: dict) -> str:
    s = run["result"]
    st, g = s["stats"], s["grid_convergence"]
    block = s.get("model") == "block"
    cells = " × ".join(str(c) for c in (s["cells_3d"] if block else s["cells"]))
    out = [f"<section><h2>§§. Spatial temperature field: {escape(s['name'])} " + _tag("calc") + "</h2>"
           f"<p class='small'>Run {escape(run['label'])} · {'3D block' if block else '2D plate'} · {escape(s['method'])} · "
           f"{cells} cells · boundary conditions from steady run <code>{escape(s['base_run_id'])}</code>.</p>"]
    if block:
        hx, hy, hz = st["hotspot_3d_m"]
        for sid in ("top", "xz"):
            v = next(x for x in s["slices"] if x["id"] == sid)
            fps = [{**f, **ff} for f in s["footprints"] for ff in f["faces"] if v["face"] and ff["face"] == v["face"]]
            hot = [hx, hz] if sid == "xz" else None
            out.append(f"<h3>{escape(v['label'])}</h3>" + _svg_field({**s, **v, "footprints": fps,
                                                                       "stats": {**st, "hotspot_m": hot}}, gid=f"tg-{sid}"))
        hot_txt = f"x {hx * 1e3:.1f}, y {hy * 1e3:.1f}, z {hz * 1e3:.1f}"
    else:
        out.append(_svg_field(s))
        hot_txt = f"{s['plane_axes'][0]} {st['hotspot_m'][0] * 1e3:.1f}, {s['plane_axes'][1]} {st['hotspot_m'][1] * 1e3:.1f}"
    err = g.get("estimated_error_k")
    rows = [
        ["Minimum / mean / maximum (°C)", f"{_c(st['min_k'])} / {_c(st['mean_k'])} / {_c(st['max_k'])}"],
        ["Lumped node temperature (°C)", _c(st["lumped_temperature_k"])],
        ["Hot spot (mm)", hot_txt],
    ]
    if s.get("removed_cells"):
        rows.append(["Cut-out cell columns removed (through the height)" if block else "Cut-out cells removed",
                     f"{s['removed_cells']} of {s['cells'][0] * s['cells'][1]}"])
    if block:
        rows.append([f"Through-thickness difference, max across {st['thinnest_axis']} (K)", f"{st['through_thickness_max_k']:.2f}"])
        die = s.get("heated_layer")
        rows.append(["Heat input", _heat_input_text(s)])
        if die:
            rows.append(["Heated layer max / power-weighted mean (°C)", f"{_c(die['max_k'])} / {_c(die['mean_k'])}"])
            if die.get("lumped_junction_k"):
                rows.append(["Lumped junction, case + P·R_jc (°C)", _c(die["lumped_junction_k"])])
    rows += [
        ["Energy balance error", f"{st['energy_balance_error']:.1e}"],
        ["Estimated discretisation error (K)", _n(err, "{:.3f}") + (f" (vs {' × '.join(str(c) for c in g['coarse_cells'])} cells)" if g.get("coarse_cells") else "")],
    ]
    out.append(_table(["Quantity", "Value"], rows))
    if block:
        out.append(_layers_table(s))
    if s["footprints"]:
        body = "part" if block else "plate"
        out.append("<h3>Footprints</h3>")
        out.append(_table(["Part", "Face" if block else "Coupling", f"Heat into {body} (W)", "Mean (°C)", "Max (°C)",
                           f"Rise above {body} mean (K)", "Spreading R (K/W)"] + ([] if block else ["Lumped spreading R (K/W)"]),
                          [[escape(f["name"]),
                            ", ".join(FACE_NAMES[ff["face"]] for ff in f["faces"]) if block else
                            "imposed heat flow" if f["coupling"] == "heat_flow" else "lumped temperature",
                            _n(f["heat_in_w"], "{:.2f}"), _c(f["mean_temperature_k"]), _c(f["max_temperature_k"]),
                            _n(f["rise_above_plate_mean_k"], "{:.2f}"), _n(f["spreading_resistance_k_w"], "{:.3f}")]
                           + ([] if block else [_n(f.get("lumped_spreading_k_w"), "{:.3f}")]) for f in s["footprints"]]))
    cp = s.get("coupling") or {}
    if cp.get("mode") == "two_way":
        out.append(f"<h3>Two-way coupling: corrected network temperatures</h3><p class='small'>"
                   f"{'Converged' if cp['converged'] else 'Not converged'} in {cp['iterations']} iterations. The resolved "
                   "spreading resistance is added in series with each feeding connection and the network re-solved. "
                   "The stored steady run (sections 8–9) is unchanged.</p>")
        out.append(_table(["Connection", "Added R (K/W)", "R lumped → coupled (K/W)", "Heat lumped → coupled (W)"],
                          [[escape(e["label"]), _n(e["added_resistance_k_w"], "{:.3f}"),
                            f"{_n(e['lumped_resistance_k_w'], '{:.3f}')} → {_n(e['coupled_resistance_k_w'], '{:.3f}')}",
                            f"{e['lumped_heat_w']:.2f} → {e['coupled_heat_w']:.2f}"] for e in cp["edges"]]))
        out.append(_table(["Component", "Basis", "Lumped (°C)", "Coupled (°C)", "Δ (K)", "Limit (°C)", "Status"],
                          [[escape(c["name"]), c["basis"], _c(c["lumped_k"]), _c(c["coupled_k"]), f"{c['delta_k']:+.2f}",
                            _c(c["limit_k"]), f"<span class='st {c['status']}'>{escape(c['status'].replace('_', ' '))}</span>"]
                           for c in cp["components"]]))
    for n in s["notes"] + s["warnings"]:
        out.append(f"<p class='small'>{escape(n)}</p>")
    out.append(_assumptions(s) + "</section>")
    return "".join(out)


def _heat_input_text(s: dict) -> str:
    hi, frac, die = s.get("heat_input"), s.get("heat_area_fraction", 1.0), s.get("heated_layer")
    return ("none" if hi is None else "volumetric" if hi == "volume" and not die else
            (f"heated layer ({escape(die['name'])})" if die else f"{escape(hi)} face")
            + (f", centred patch {100 * frac:.0f} % of the face" if frac < 1 else ""))


def _layers_table(s: dict) -> str:
    if not s.get("layers"):
        return ""
    return (f"<h3>Internal layers (from the {escape(s['heat_input'] or '')} face inward)</h3>"
            + _table(["Layer", "Thickness (mm)", "k (W/m·K)", "Heat"],
                     [[escape(ly.get("name") or f"Layer {i + 1}"), f"{ly['thickness_m'] * 1e3:.3g}",
                       f"{ly['k_w_mk']:g}", "generated here" if ly.get("heated") else ""]
                      for i, ly in enumerate(s["layers"])]
                     + [["Component material (remainder)", "", "", ""]]))


def _assumptions(s: dict) -> str:
    return "<h3>Sub-model assumptions</h3><ul>" + "".join(f"<li>{escape(a)}</li>" for a in s["assumptions"]) + "</ul>"


def _curve(label: str, values_k: list[float], role: str, dash: bool = False) -> dict:
    """One series for _svg_plot, coloured by a REPORT_COLORS role."""
    return {"label": label, "temperature_k": values_k, "final_k": values_k[-1], "role": "x",
            "color": REPORT_COLORS[role], **({"dash": "5 3"} if dash else {})}


def _transient_head(run: dict, steady: dict, model: str, cells: list[int]) -> list[str]:
    s = run["result"]
    out = [f"<section><h2>§§. Transient temperature field: {escape(s['name'])} " + _tag("calc") + "</h2>"
           f"<p class='small'>Run {escape(run['label'])} · {model} · {escape(s['method'])} · "
           f"{' × '.join(str(c) for c in cells)} cells · boundary conditions from transient run "
           f"<code>{escape(s['base_run_id'])}</code>, re-solved step by step.</p>"]
    if run.get("input_hash") and run["input_hash"] != steady.get("input_hash"):
        out.append("<p class='notice'>This transient field was computed from a different project state than the "
                   "steady run reported above (input hashes differ). Compare the two with care.</p>")
    return out


def _transient_error_rows(s: dict) -> list[list[str]]:
    st, g, tc = s["stats"], s["grid_convergence"], s.get("time_convergence") or {}
    terr, gerr = tc.get("estimated_error_k"), g.get("estimated_error_k")
    if terr is None:
        terr_txt = "— (not estimated: too few field steps)"
    else:
        terr_txt = f"{terr:.3f}" + (f" (vs Δt = {tc['compared_step_s']:g} s)" if tc.get("compared_step_s") else "")
    return [
        ["Energy balance error (worst step)", f"{st['energy_balance_error']:.1e}"],
        ["Estimated discretisation error (K)", _n(gerr, "{:.3f}")
         + (f" (vs {' × '.join(str(c) for c in g['coarse_cells'])} cells)" if g.get("coarse_cells") else "")],
        ["Estimated time-step error (K)", terr_txt],
    ]


def _transient_tail(s: dict, block: bool = False) -> str:
    out = []
    if s["footprints"]:
        out.append("<h3>Footprints</h3>")
        out.append(_table(["Part"] + (["Face"] if block else []) + ["Peak max (°C)", "At time (s)", "Peak mean (°C)",
                                                                    "Final mean (°C)"],
                          [[escape(f["name"])]
                           + ([", ".join(FACE_NAMES.get(ff["face"], ff["face"]) for ff in f.get("faces", []))] if block else [])
                           + [_c(f["peak_max_k"]), _n(f["peak_time_s"], "{:g}"), _c(f["peak_mean_k"]),
                              _c(f["final_mean_k"])] for f in s["footprints"]]))
    for n in s.get("warnings", []):
        out.append(f"<p class='notice'>{escape(n)}</p>")
    for n in s.get("notes", []):
        out.append(f"<p class='small'>{escape(n)}</p>")
    out.append(_assumptions(s) + "</section>")
    return "".join(out)


def _frame_grid(result: dict, i: int) -> list[list[float | None]]:
    """Frame i of a transient field as a ny × nx list (None = removed cell). Handles plain frames
    ({"time_s", "temperature_k"}) and the encoded form (result["frames_encoding"] == "u16-base64":
    {"time_s", "lo_k", "scale_k", "q"}, q = base64 uint16 little-endian row-major, 65535 = removed,
    value = lo_k + q·scale_k)."""
    f = result["frames"][i]
    if result.get("frames_encoding") == "u16-base64":
        nx, ny = result["cells"]
        raw = base64.b64decode(f["q"])
        if len(raw) != 2 * nx * ny:
            raise ValueError(f"frame {i}: {len(raw)} bytes, expected {2 * nx * ny} for {nx} × {ny} cells")
        q = struct.unpack(f"<{nx * ny}H", raw)
        lo, sc = float(f["lo_k"]), float(f["scale_k"])
        return [[None if v == 65535 else lo + v * sc for v in q[j * nx:(j + 1) * nx]] for j in range(ny)]
    return f["temperature_k"]


def _transient_field_section(run: dict, steady: dict) -> str:
    s = run["result"]
    st, tm = s["stats"], s["time"]
    t, ser = s["times_s"], s["series"]
    out = _transient_head(run, steady, "2D plate", s["cells"])
    # time chart: plate max / mean and the lumped node, peak marked
    # same roles as the app chart (DESIGN.md): max danger, mean accent, lumped muted and dashed
    curves = [_curve("Plate max", ser["max_k"], "danger"), _curve("Plate mean", ser["mean_k"], "accent"),
              _curve("Lumped node", ser["lumped_k"], "muted", dash=True)]
    peak_txt = f"peak {_c(st['max_k'])} °C at {st['peak_time_s']:g} s"
    out.append("<h3>Plate temperature versus time</h3>")
    out.append(_svg_plot({"times_s": t, "series": curves}, peak=(st["peak_time_s"], st["max_k"], peak_txt),
                         label=f"{s['name']}: plate maximum, plate mean and lumped node temperature versus time, "
                               f"0 to {t[-1]:g} s; {peak_txt}"))
    # maps at three times on one colour range
    ft = [f["time_s"] for f in s["frames"]]
    final = len(ft) - 1
    peak = min(range(len(ft)), key=lambda i: abs(ft[i] - st["peak_time_s"]))
    early = next((i for i in range(len(ft)) if ft[i] > 0 and ft[i] >= 0.1 * t[-1]), min(1, final))
    picks = [(early, "Early")]
    if peak == final:
        mid = min(range(len(ft)), key=lambda i: abs(ft[i] - 0.5 * t[-1]))
        picks += [(mid, "Midway"), (final, "Peak and final")]
    else:
        picks += [(peak, "Peak"), (final, "Final")]
    sel, seen = [], set()
    for i, name in picks:
        if i not in seen:
            seen.add(i)
            sel.append((i, name))
    grids = {i: _frame_grid(s, i) for i, _ in sel}
    vals = [v for G in grids.values() for row in G for v in row if v is not None]
    lo, hi = min(vals), max(vals)
    out.append(f"<h3>Field maps</h3><p class='small'>Shared colour scale for all maps: {_c(lo)} – {_c(hi)} °C. "
               "Removed (cut-out) cells are left blank."
               + (" The plate maximum is reached at the end of the run." if peak == final else "") + "</p>")
    out.append("<div class='maps'>")
    for k, (i, name) in enumerate(sel):
        cap = f"{name}: t = {ft[i]:g} s"
        field = {**s, "temperature_k": grids[i],
                 "stats": {"min_k": lo, "max_k": hi, "hotspot_m": st["hotspot_m"] if i == peak else None}}
        out.append(f"<figure><figcaption>{escape(cap)}</figcaption>"
                   + _svg_field(field, max_cols=60, width=200, gid=f"tg-tf{k}",
                                label=f"{cap}: temperature field of {s['name']} on the shared scale")
                   + "</figure>")
    out.append("</div>")
    rows = [
        ["Duration / lumped step / field step (s)", f"{tm['duration_s']:g} / {tm['lumped_step_s']:g} / {tm['field_step_s']:g}"],
        ["Field steps", str(tm["field_steps"])],
        ["Peak plate maximum (°C)", f"{_c(st['max_k'])} at t = {st['peak_time_s']:g} s"],
        ["Final plate max / mean / lumped (°C)",
         f"{_c(st['final_max_k'])} / {_c(st['final_mean_k'])} / {_c(st['final_lumped_k'])}"],
        ["Largest plate mean − lumped (K)", f"{st['max_mean_minus_lumped_k']:+.2f} at t = {st['max_deviation_time_s']:g} s"],
    ]
    if s.get("removed_cells"):
        rows.append(["Cut-out cells removed", f"{s['removed_cells']} of {s['cells'][0] * s['cells'][1]}"])
    rows += _transient_error_rows(s)
    out.append(_table(["Quantity", "Value"], rows))
    out.append(_transient_tail(s))
    return "".join(out)


def _hottest_cell(sl: dict) -> list[float] | None:
    """Absolute plane coordinates (m) of the hottest cell of a slice (where the app puts its ring)."""
    best = None
    for j, row in enumerate(sl["temperature_k"]):
        for i, v in enumerate(row):
            if v is not None and (best is None or v > best[0]):
                best = (v, i, j)
    if best is None:
        return None
    return [sl["origin_m"][0] + sl["x_m"][best[1]], sl["origin_m"][1] + sl["y_m"][best[2]]]


def _transient_block_section(run: dict, steady: dict) -> str:
    """Transient 3D block field: chart of block max / mean, heated layer and lumped junction / body; the five
    slices stored at the peak on one shared colour range; key statistics; warnings, notes and assumptions."""
    s = run["result"]
    st, tm = s["stats"], s["time"]
    t, ser = s["times_s"], s["series"]
    die = s.get("heated_layer")
    out = _transient_head(run, steady, "3D block", s["cells_3d"])
    # same roles as the app chart (DESIGN.md)
    curves = [_curve("Block max", ser["max_k"], "danger"), _curve("Block mean", ser["mean_k"], "accent"),
              _curve("Lumped node", ser["lumped_k"], "muted", dash=True)]
    if ser.get("heated_max_k"):
        curves.append(_curve(f"{(die or {}).get('name') or 'Heated layer'} max", ser["heated_max_k"], "warn"))
    if ser.get("junction_k"):
        curves.append(_curve("Lumped junction", ser["junction_k"], "info", dash=True))
    peak_txt = f"peak {_c(st['max_k'])} °C at {st['peak_time_s']:g} s"
    names = ", ".join(c["label"] for c in curves)
    out.append("<h3>Block temperature versus time</h3>")
    out.append(_svg_plot({"times_s": t, "series": curves}, peak=(st["peak_time_s"], st["max_k"], peak_txt),
                         label=f"{s['name']}: {names} versus time, 0 to {t[-1]:g} s; {peak_txt}"))
    # the five slices at the peak (sections through the peak hot spot), one colour range
    sls = {v["id"]: v for v in s["slices"]}
    vals = [x for v in sls.values() for row in v["temperature_k"] for x in row if x is not None]
    lo, hi = min(vals), max(vals)
    out.append(f"<h3>Slices at the peak, t = {st['peak_time_s']:g} s</h3><p class='small'>Shared colour scale for "
               f"all slices: {_c(lo)} – {_c(hi)} °C. The vertical sections pass through the hottest cell at the peak; "
               "the ring marks the hottest cell of each slice. Top and bottom layers are seen from above.</p>")
    for row, width in ((("top", "mid", "bottom"), 200), (("xz", "yz"), 320)):
        out.append("<div class='maps'>")
        for sid in row:
            v = sls.get(sid)
            if v is None:
                continue
            fps = [{**f, **ff} for f in s["footprints"] for ff in f.get("faces", [])
                   if v.get("face") and ff["face"] == v["face"]]
            field = {**s, **v, "footprints": fps, "stats": {"min_k": lo, "max_k": hi, "hotspot_m": _hottest_cell(v)}}
            out.append(f"<figure><figcaption>{escape(v['label'])}</figcaption>"
                       + _svg_field(field, max_cols=60, width=width, gid=f"tg-tb-{sid}", max_h=180,
                                    label=f"{v['label']} of {s['name']} at t = {st['peak_time_s']:g} s on the shared scale")
                       + "</figure>")
        out.append("</div>")
    hx, hy, hz = st["hotspot_3d_m"]
    rows = [
        ["Duration / lumped step / field step (s)", f"{tm['duration_s']:g} / {tm['lumped_step_s']:g} / {tm['field_step_s']:g}"],
        ["Field steps", str(tm["field_steps"])],
        ["Peak block maximum (°C)", f"{_c(st['max_k'])} at t = {st['peak_time_s']:g} s"],
        ["Hot spot at the peak (mm)", f"x {hx * 1e3:.1f}, y {hy * 1e3:.1f}, z {hz * 1e3:.1f}"],
        ["Block mean / lumped node at the peak (°C)", f"{_c(st['mean_k'])} / {_c(st['lumped_temperature_k'])}"],
        ["Final block max / mean / lumped (°C)",
         f"{_c(st['final_max_k'])} / {_c(st['final_mean_k'])} / {_c(st['final_lumped_k'])}"],
        ["Largest block mean − lumped (K)", f"{st['max_mean_minus_lumped_k']:+.2f} at t = {st['max_deviation_time_s']:g} s"],
        [f"Through-thickness difference at the peak, max across {st['thinnest_axis']} (K)",
         f"{st['through_thickness_max_k']:.2f}"],
        ["Heat input", _heat_input_text(s)],
        ["Heat into the part at the peak (W)", _n(st.get("heat_in_w"), "{:.3f}")],
    ]
    if die:
        rows.append([f"Heated layer ({escape(die['name'])}) peak max (°C)",
                     f"{_c(die['max_k'])} at t = {die['peak_time_s']:g} s; final {_c(die['final_max_k'])}"])
        if die.get("lumped_junction_k") is not None:
            rows.append(["Lumped junction peak, case + P·R_jc (°C)",
                         f"{_c(die['lumped_junction_k'])} at t = {die['lumped_junction_peak_time_s']:g} s"])
    rows += _transient_error_rows(s)
    out.append(_table(["Quantity", "Value"], rows))
    out.append(_layers_table(s))
    out.append(_transient_tail(s, block=True))
    return "".join(out)


def _svg_field(s: dict, max_cols: int = 80, width: float = 600, gid: str = "tg", label: str | None = None,
               max_h: float | None = None) -> str:
    """Heat map of the cell field (block-averaged to at most max_cols columns), footprint outlines and legend.
    The colour range is s["stats"]["min_k"]..["max_k"] (pass a shared range to compare maps)."""
    T = s["temperature_k"]
    ny, nx = len(T), len(T[0])
    step = max(1, -(-nx // max_cols))
    lx, ly = s["size_m"]
    W = width
    H = W * ly / lx
    max_h = max_h or 0.633 * width  # tall parts: cap the height, narrow the map
    if H > max_h:
        H = max_h
        W = H * lx / ly
    lo, hi = s["stats"]["min_k"], s["stats"]["max_k"]
    span = max(hi - lo, 1e-9)
    cw, ch = W / nx, H / ny
    rects = []
    for j in range(0, ny, step):
        for i in range(0, nx, step):
            blk = [T[jj][ii] for jj in range(j, min(ny, j + step)) for ii in range(i, min(nx, i + step))
                   if T[jj][ii] is not None]
            if len(blk) * 2 < min(step, ny - j) * min(step, nx - i):
                continue  # cut out: left blank
            v = sum(blk) / len(blk)
            w, hh = cw * min(step, nx - i), ch * min(step, ny - j)
            # y up: row 0 at the bottom
            rects.append(f"<rect x='{i * cw:.2f}' y='{H - j * ch - hh:.2f}' width='{w + 0.3:.2f}' height='{hh + 0.3:.2f}' "
                         f"fill='{_thermal((v - lo) / span)}'/>")
    ox, oy = s["origin_m"]
    outl, keyed = [], []
    for f in s["footprints"]:
        x0, y0, x1, y1 = f["rect_m"]
        X0, X1 = (x0 - ox) / lx * W, (x1 - ox) / lx * W
        Y0, Y1 = H - (y1 - oy) / ly * H, H - (y0 - oy) / ly * H
        # the label stays inside the footprint and the plate: a name that does not fit becomes a number,
        # spelled out in the key under the map (and in the SVG title, for hover)
        name = f["name"]
        room = min(X1, W) - max(X0, 0) - 6
        if len(name) * LABEL_CHAR_W > room:
            keyed.append(name)
            text = str(len(keyed))
        else:
            text = name
        tw = len(text) * LABEL_CHAR_W
        tx = max(3.0, min(max(X0, 0) + 3, W - 3 - tw))
        ty = max(11.0, min(Y0 + 11, H - 3))
        outl.append(f"<rect x='{X0:.1f}' y='{Y0:.1f}' width='{X1 - X0:.1f}' height='{Y1 - Y0:.1f}' fill='none' "
                    f"stroke='#16181d' stroke-width='1' stroke-dasharray='4 2'/>"
                    f"<text x='{tx:.1f}' y='{ty:.1f}' font-size='10' fill='#16181d' paint-order='stroke' "
                    f"stroke='#fff' stroke-width='3'><title>{escape(name)}</title>{escape(text)}</text>")
    hot = ""
    if s["stats"].get("hotspot_m"):
        hx, hy = s["stats"]["hotspot_m"]
        HX, HY = (hx - ox) / lx * W, H - (hy - oy) / ly * H
        hot = (f"<circle cx='{HX:.1f}' cy='{HY:.1f}' r='4' fill='none' stroke='#fff' stroke-width='2'/>"
               f"<circle cx='{HX:.1f}' cy='{HY:.1f}' r='4' fill='none' stroke='#16181d' stroke-width='1'/>")
    lg_x = W + 24
    stops = "".join(f"<stop offset='{k / (len(THERMAL_STOPS) - 1):.3f}' stop-color='{c}'/>" for k, c in enumerate(THERMAL_STOPS))
    ticks = "".join(f"<text x='{lg_x + 16}' y='{H - (v + C0 - lo) / span * H + 3:.1f}' font-size='10'>{v:.1f}</text>"
                    for v in _nice_ticks(lo - C0, hi - C0))
    a0, a1 = s["plane_axes"]
    narrow = W < 320
    keys = (" · ○ hot spot" if hot else "") + (" · dashed: footprints" if outl else "")
    if narrow and keys:  # second caption line so it is not clipped
        keys = f"</text><text x='0' y='{H + 40}' font-size='10' fill='#5b616e'>{keys[3:]}"
    fp_key = ("" if not keyed else
              f"<p class='fpkey' style='max-width:{lg_x + 64:.0f}px'>Footprints: "
              + "; ".join(f"<b>{k + 1}</b> {escape(n)}" for k, n in enumerate(keyed)) + "</p>")
    return (f"<svg viewBox='-4 -4 {lg_x + 64} {H + ((56 if keys else 44) if narrow else 30)}' width='{lg_x + 64:.0f}' style='max-width:100%;height:auto' role='img' "
            f"aria-label='{escape(label or 'Temperature field of ' + s['name'])}, {_c(lo)} to {_c(hi)} °C'>"
            f"<defs><linearGradient id='{gid}' x1='0' y1='1' x2='0' y2='0'>{stops}</linearGradient></defs>"
            + "".join(rects) + "".join(outl) + hot +
            f"<rect x='0' y='0' width='{W:.1f}' height='{H:.1f}' fill='none' stroke='#5b616e'/>"
            f"<rect x='{lg_x}' y='0' width='12' height='{H:.1f}' fill='url(#{gid})'/>{ticks}"
            f"<text x='{lg_x}' y='{H + 14}' font-size='10'>°C</text>"
            f"<text x='0' y='{H + (28 if W < 320 else 14)}' font-size='10' fill='#5b616e'>{a0} →  {lx * 1e3:.1f} mm × {a1} ↑ {ly * 1e3:.1f} mm"
            + keys + "</text></svg>" + fp_key)


def _nice_ticks(lo, hi, n=5):
    import math
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / n)) if span > 0 else 1
    for m in (1, 2, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    v = math.ceil(lo / step) * step
    out = []
    while v <= hi:
        out.append(v)
        v += step
    return out


def _wrap(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ThermoLab report — {escape(title)}</title>
<style>
:root{{--ink:#16181d;--mute:#5b616e;--line:#d9dce1;--accent:#1d4ed8}}
*{{box-sizing:border-box}} body{{font:13px/1.5 Inter,system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);max-width:960px;margin:32px auto;padding:0 24px}}
h1{{font-size:22px;margin:4px 0}} h2{{font-size:15px;margin:28px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}}
h3{{font-size:13px;margin:16px 0 6px;color:var(--mute);font-weight:600}} .brand{{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute)}}
.meta{{color:var(--mute);margin:0}} code{{font:12px ui-monospace,Consolas,monospace}}
.notice{{border-left:3px solid #b45309;background:#fffbeb;padding:8px 12px;margin:12px 0}}
table{{border-collapse:collapse;width:100%;margin:6px 0 10px;font-variant-numeric:tabular-nums}}
th,td{{text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);vertical-align:top}} th{{font-weight:600;color:var(--mute);font-size:12px}}
table.small td{{font-size:12px}} .small{{font-size:12px;color:var(--mute)}}
.tag{{font-size:10px;font-weight:600;padding:1px 6px;border-radius:3px;vertical-align:middle;margin-left:6px;letter-spacing:.03em}}
.tag.in{{background:#eef2ff;color:#3730a3}} .tag.calc{{background:#ecfdf5;color:#065f46}} .tag.lib{{background:#f3f4f6;color:#374151}}
.st{{font-weight:600}} .st.exceeded{{color:#b91c1c}} .st.approaching{{color:#b45309}} .st.ok{{color:#047857}}
ul.eq li{{margin:3px 0}} .maps{{display:flex;flex-wrap:wrap;gap:12px}} figure{{margin:0}} figcaption{{font-size:12px;font-weight:600;margin-bottom:4px}} .fpkey{{font-size:11px;color:var(--mute);margin:2px 0 0}} @media print{{body{{margin:0;max-width:none}} section{{break-inside:avoid-page}}}}
</style></head><body>{body}</body></html>"""
