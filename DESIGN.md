# ThermoLab — Design System

Precise, technical, approachable. A workspace, not a dashboard. Colour carries meaning; chrome stays quiet.

## Principles
1. **Data is the hero.** Neutral chrome; saturated colour is reserved for temperature data and status.
2. **Inputs vs. outputs are always distinguishable.** Inputs are editable fields; calculated values are read-only, tabular, and carry a `calc` affordance (mono numerals, no field border).
3. **Every number has a unit.** Units sit beside values in `fg-muted`, never omitted.
4. **Density without noise.** 13 px base, 4 px grid, 1 px hairlines; no cards-in-cards, no shadows except overlays.
5. **Honesty in visuals.** Lumped model → component-level colour fills only. No interpolated heat maps.

## Tokens (defined in `frontend/src/index.css` `@theme`)
| Token | Value | Use |
|---|---|---|
| `bg` | `#0d0f12` | app background, canvas |
| `panel` | `#14171c` | side panels, top bar |
| `panel-2` | `#1a1e24` | inputs, table headers, hover rows |
| `raised` | `#232831` | menus, tooltips, pressed buttons |
| `line` | `#262b33` | hairline dividers |
| `line-strong` | `#363c47` | input borders, focusable outlines at rest |
| `fg` | `#e7e9ed` | primary text (14.8:1 on panel) |
| `fg-muted` | `#a3aab6` | labels, units (7.7:1 on panel) |
| `fg-subtle` | `#858d9b` | tertiary text, never for essential info (5.4:1 on panel) |
| `accent` | `#5b9bff` | selection, primary action, focus ring (6.5:1 on panel) |
| `accent-strong` | `#2f6fe0` | primary button fill (text `#fff` 4.7:1); hover `#2a63cc`, active `#2559bb` (darken, never lighten) |
| `ok` | `#45c08f` | within limit |
| `warn` | `#e8a640` | approaching limit, warnings |
| `danger` | `#f06464` | exceeded limit, errors |
| `info` | `#7fb2ff` | info messages |

Radius: `2px` fields/buttons, `4px` menus/popovers. Nothing larger.
Type: system UI stack (Segoe UI Variable / Inter / system-ui); numerals `tabular-nums`; mono stack (Cascadia Code / JetBrains Mono / Consolas) for ids and hashes.
Scale: 11 (micro labels, uppercase +0.06em), 12 (secondary), 13 (base), 14 (section titles), 16 (page title).

## Thermal scale
Sequential, perceptually ordered, distinguishable on dark: `#2b4c9b → #2f86c9 → #3fb8a8 → #a8d05a → #f2c14e → #ef7d3c → #d9342b`.
Range = min/max over ambient, component bodies and wall surface nodes (`thermalRange()` in `lib/thermal.ts`, shared by 2D and 3D so legends always agree; legend always visible with °C ticks). Exceeded limits additionally get a dashed `danger` outline + ⚠ glyph so status never depends on colour alone.

## Components
- **NumberField**: label · value · unit. Commits on Enter/blur, Esc reverts, ↑/↓ steps (Shift ×10). Invalid → `danger` border + message below, `aria-invalid`.
- **Button**: `primary` (accent-strong fill), `default` (panel-2 + line-strong border), `ghost`. States: hover (+1 surface step), focus-visible (2 px accent ring, 1 px offset), active (raised), disabled (40 % opacity, no pointer), loading (spinner replaces icon, label kept).
- **Segmented control**: mode switch Design / Simulate / Analyze.
- **Panel header**: 11 px uppercase micro label + optional actions, 32 px tall.
- **Status chip**: dot + text (ok / approaching / exceeded / not evaluated / no limit).

## 3D viewport
- Fourth canvas view (`Top · Front · Side · 3D`, keys 1–4); the view choice is shared by Design and Analyze.
- Wall display: **Cutaway** (default; walls between camera and cavity ghosted to 6 % so the interior is visible; walls show their *inner* surface node), **X-ray** (all walls 16 %), **Solid** (opaque shell, *outer* surface node; interior overlays — labels, connections, fan arrows — are hidden so nothing appears to float through solid walls).
- Flat Lambert shading with strong ambient (0.72) + soft key light (0.34) so thermal colours stay close to the legend.
- Edges carry state: accent = selected (drawn through geometry), danger = overlap / limit exceeded, warn = adiabatic face, hover = `#c4d3ea`.
- Labels are DOM (CSS2D), decluttered in screen space each frame: selected → exceeded → hottest/most powerful keep their label.
- Picking: a connection line wins over what it crosses, except the parts it connects; opaque walls block what is behind them.
- WebGL colours are read from the CSS tokens at runtime (`lib/tokens.ts`), never duplicated.

## Cooling elements (Phase 4)
- **Heat sinks** draw as base + individual fins (2D projected boxes, 3D meshes), neutral `raised` fill with `fg-subtle` edges; in results they take the thermal colour of their base node, so the legend range includes sink bases. A name tag sits above the sink because a component-mounted sink covers its component in the top view.
- **Vents** draw in `info`: a slab cut into the wall (edge-on views) or a dashed outline (face-on view); in 3D a dark slab with grille bars.
- **Fan curve editor**: point table (flow unit switch CFM / m³/h) + live operating-point chart (`XYChart`): fan curve `accent`, system curve `warn`, operating point `fg` dot with a drop line, stall region (< 25 % free-air flow) as a `warn` 8 % band. States: computing (spinner in the section header), invalid curve (inline `danger` list), no flow path (`danger` message from the engine), disabled fan (dashed curve).
- **Resistance chain** bar (contact · interface · base · spreading · convection) uses `fg-subtle`, `info`, `ok`, `warn`, `accent`; values are listed beside the bar, so colour is never the only carrier.

## Spatial field (Phase 5)
- **Field map**:
  - Heat map in the thermal scale over the field's **own** min–max range, so detail is visible. A vertical legend sits beside the map.
  - Isotherms are `bg` at 55 % opacity at nice-tick intervals; their spacing is stated under the map.
  - Footprints: dashed `fg` with a `bg` halo, label in `fg` with a halo.
  - Hot spot: ring in `fg` with a `bg` halo.
- **Probe**: hover, or focus the map and use the arrow keys (Shift moves ×5, Home jumps to the hot spot, Esc clears). The readout is in an `aria-live` line, so no information depends on hover alone.
- **Canvas overlay**: only for a current field. It replaces the uniform colour of that one plate in the top view. The shared legend range is extended to include the field, and the legend note names the plate that shows a solved field. Every other part keeps its lumped colour (spec §7.3).
- **States**:
  - No steady run, or steady results out of date: Solve is disabled, with an inline `warn` notice and a Run steady button.
  - Solving: button spinner; the previous field is dimmed with `aria-busy`.
  - Error: `danger` alert.
  - Stale field: `warn` line, and the field is hidden on the canvas.
  - No eligible part: explanatory text.
- **Grid badge**: `ok` when the estimated error is ≤ 0.5 K, otherwise `warn`.
- **3D block** results:
  - **Model**: a segmented control (2D plate / 3D block), shown only when both apply. When only the block applies, it is static text.
  - **Heat input**: a select labelled "(required)" when the part has R_jc. Until a face is chosen it shows "Choose…", Solve is disabled, and the button title gives the reason. A one-line explanation sits under the controls.
  - **Slice switcher**: a segmented control (Top · Mid · Bottom · x–z · y–z) with the slice label beside it. All slices share the block's min–max range.
  - **Footprints and hot spot**: footprints are drawn only on the layer of the face they lie on. The hot-spot ring is drawn only on the slice that contains it; the legend and the Home key follow.
  - Coupling shows "One-way only" with a tooltip that gives the reason.
  - **Grid**: for 3D the presets are cell budgets (20k · 60k · 150k), so the label is the real size.
  - **Internal layers**: a bordered fieldset titled "Internal layers · from the <face> face inward", shown when the heat enters through a face.
    - Row columns, fixed so rows align: name · thickness (mm) · k · Heat toggle · remove.
    - The Heat toggle is an `aria-pressed` button, `warn`-tinted when on. Only one layer can be heated.
    - Under the rows: a running total vs the part depth. It turns into a `danger` alert when the stack is too thick, and Solve is then disabled with that reason.
    - Empty state: one line explaining what layers add.
    - Add layer: a select of typical-property presets. A footnote says thicknesses come from the package drawing.
    - Heated area: % field with the hint "Centred patch, same aspect ratio as the face".
- **Cut-outs** (removed cells): transparent in the field image over a `bg` diagonal hatch, so a hole never reads as a cold temperature. The map legend adds a hatched "cut-out" swatch, and the probe reads "cut-out" there.
- **Transient field** (boards, plates and heat-sink bases):
  - **Analysis**: a Steady / Transient segmented control, shown for every part the plate model applies to, heat-sink bases included. In transient mode the Model control is replaced by **Time steps (max)** (150 · 300 · 600), the grid presets are 40 / 60 / 100 cells, and the button reads **Solve over time** (one-way) or **Solve coupled over time** (two-way). Coupling is One-way / Two-way for boards and plates; heat-sink bases read "One-way only" (tooltip: the base already carries a spreading resistance in the network).
  - **Blocked**: no current, converged transient run gives a `warn` notice with a **Run transient** button; Solve is disabled with the reason.
  - **Solving** (background job): a progress card replaces the spinner. When a previous field is shown dimmed, the card sits above it.
    - Row: phase text (`fg`, in an `aria-live="polite"` span, so phase changes are announced, not every percent) · percentage (`fg-muted`, tabular) · ghost **Cancel** button.
    - Bar: `role="progressbar"` with `aria-valuenow` 0–100 and `aria-valuetext` "NN % of simulated time"; `raised` track, `accent` fill.
    - Footer (`fg-subtle`, 11 px, tabular): "Elapsed 6 s" and "About 9 s left". The estimate is linear in simulated time and appears only after 5 % and 1 s ("Estimating time left…" before).
    - Queued: "Waiting for a free solver…", no estimate.
    - Cancelling: text "Cancelling: stopping at the next time step…", bar turns `fg-subtle`, footer "Nothing will be stored". The button reads "Cancelling" with `aria-disabled` (it stays focusable, so focus is not lost).
    - Cancelled: a `role="status"` line "Solve cancelled. Nothing was stored."; the previous field, if any, is shown again undimmed.
    - Failed: the job's message in the `danger` alert. Validation errors (409 / 422) arrive before a job starts and use the same alert.
    - Leaving the project stops polling and cancels the job.
  - Steady fields stay synchronous (button spinner, dimmed previous field): they take about 0.1–3 s, under the point where a progress bar helps.
  - **Corrected peaks block** (transient two-way): under the footprint table, same pattern as Corrected temperatures. Columns Component · Network peak · Coupled peak · Δ · at time · Status; the network-peak time is in the cell title. Δ is `danger` when hotter, `ok` when cooler; status is the labelled `StatusChip`. Header states rounds to convergence (`warn` when not converged) and that the stored transient run is unchanged. Empty state: "No component peak changes by more than 0.05 K." A footnote lists each added resistance and the footprint's peak heat one-way → coupled. Component names are buttons with a focus ring that select the part.
  - **Player**: Play/Pause button (label changes; no `aria-pressed`), a range slider with `aria-valuetext` ("t = 11.4 min, plate max 114.6 °C"), a readout of the time and plate max, and a ghost **Peak** button (disabled at the peak). Playback stops at the last frame; Play from the end restarts.
  - **Map**: one colour range for all frames (the run's min–max), so frames compare. The hot-spot ring follows the hottest cell of the frame shown.
  - **Chart**: plate max (`danger`), plate mean (`accent`) and the lumped node (`fg-muted`, dashed) vs time, with an `accent` cursor at the frame shown. Clicking the chart seeks the map. The time unit follows the run length: s up to 10 min, min up to 2 h, then h.
  - **Badges**: grid error and **time-step error**, each `ok` at ≤ 0.5 K, otherwise `warn` with a matching warning line.
  - Transient fields are not drawn on the canvas, which has no single time to show.
- **Transient 3D block** (thick parts):
  - **Analysis** is shown for every component, including block-only parts. In transient mode the Model control stays, beside **Time steps (max)**. For a block that is 50 · 100 · 200, and the grid presets are 20k · 60k (default 20k).
  - **Heat input and internal layers**: the same controls and validation as the steady block. The layer rows gain a ρc_p column (MJ/m³·K, placeholder "body"; empty means the component material's). A footnote says the block total is scaled to the lumped capacity.
  - **Solving**: spinner with "Solving the 3D field at every time step…"; the button title says it can take up to a minute.
  - **Result**: the slice switcher (Top · Mid · Bottom · x–z · y–z) sits above the player, which works as for plates. Sections pass through the hot spot at the peak.
  - **Colour range**: one range across all frames and slices, so any two views compare. The ring marks the hottest cell of the slice shown at the time shown.
  - **Chart**: block max (`danger`), block mean (`accent`) and the lumped node (`fg-muted`, dashed). With a heated layer it adds the layer max (`warn`) and the lumped junction (`info`, dashed).
  - **Stats**: peak and time, 3D hot spot, lumped at peak, and final values. With a heated layer, its peak vs the lumped junction peak with their times and the difference. Then time steps, energy balance and solve time.
  - Empty result (no frames): one line of text.
- **Coupling control**:
  - A segmented One-way / Two-way control. Heat-sink bases show "One-way only" with a tooltip explaining why.
  - The primary button reads "Solve coupled" in two-way mode.
- **Corrected temperatures block**: sits under the map. Each component shows network vs coupled temperature; Δ is `danger` when hotter and `ok` when cooler. Status uses the labelled `StatusChip`, so colour is never the only carrier. The block states that the steady run is unchanged.

## Cut-outs editor (Inspector)
- Section "Cut-outs · n" with two ghost actions: **+ Hole** (Ø 3.2 mm mounting hole, 4 mm in from the front-left corner) and **+ Rect** (10 × 10 mm, centred).
- Empty state: one line on what cut-outs change.
- Each cut-out is a bordered row: title, Circle/Rect segmented control, remove icon button (labelled "Remove cut-out n"). Fields: centre from left, centre from front, then diameter, or width and height.
- Error: the row border turns `danger` and an `role="alert"` line gives the reason (size not positive, or entirely outside the part). The backend rejects the same cases.
- Summary: solid area vs the full footprint in mm² and %. It turns `danger` below 5 %. It also says the 3D block model is unavailable for parts with cut-outs.
- **Canvas (top view):** cut-outs are drawn as openings onto the cavity floor, clipped to the part, with an outline in the part's stroke (accent when selected). Part labels keep a halo in the part's fill so a hole under the text does not break it. Hover over a hole reads "cut-out".
- **3D:** the part is extruded from its outline (polygon difference), so holes and notches show in every mode.

## Layout
Top bar 44 px · left sidebar 264 px · right inspector 320 px · bottom panel 220 px (resizable, collapsible). Canvas fills the rest.

## Decisions log
- 2026-11-28 — Dark neutral workspace, single blue accent; colour saturation reserved for thermal data. Rationale: engineering tools are used for long sessions; data must stand out from chrome.
- 2026-11-28 — No charting dependency: charts are hand-built SVG for precise axis/unit control and zero bundle cost.
- 2026-11-28 — Primary fill darkened to `#2f6fe0` (was `#3b7cf0`, 3.9:1 with white — failed AA). Hover/active darken.
- 2026-11-28 — Analyze layout uses a container query (`@4xl`), not a viewport breakpoint: available width depends on sidebar sizes.
- 2026-11-28 — Thermal legend is a horizontal bar, bottom-right of the canvas, so it never collides with the canvas toolbar.
- 2026-11-28 — 3D view added as a lazily loaded chunk (three.js ≈148 kB gzip, only fetched on first use). Rationale: most sessions stay in 2D; first paint must not pay for WebGL.
- 2026-11-28 — 3D colours one flat value per component and per wall face; no interpolated surfaces, consistent with the lumped model (principle 5).
- 2026-11-28 — Floating canvas toolbars wrap instead of overflowing in narrow panes (Analyze); segmented labels never break.
- 2026-11-28 — New charts and canvas overlays reference colour tokens through CSS variables (`var(--color-*)`) instead of hex literals. Older chart code still has hex literals and should be migrated.
- 2026-11-28 — The fan curve chart is computed live from the unsaved document (`POST /api/airflow`, debounced 250 ms), so editing a curve or a vent gives immediate feedback without running the thermal solve.
- 2026-11-28 — Toggle knob positioned with `left-0` (it drifted past the track because the button centres its content).
- 2026-11-28 — Field map uses its own colour range, while the canvas overlay uses the shared range. Rationale: the map is for reading gradients; the canvas is for comparing parts.
- 2026-11-28 — Two-way coupling results live in the spatial run, not the steady run. Rationale: the inputs are identical, so overwriting the steady run would break the input-hash contract and make the headline numbers depend on which part was last refined.
- 2026-11-28 — A spatial field is shown only when it was solved from the steady run on screen and the inputs are unchanged (spec §7.3). Fields are never interpolated from lumped nodes.
- 2026-11-28 — Internal layers and the heated patch are sub-model inputs stored with the spatial run request, not component properties. Rationale: they are a refinement study of one part; keeping them out of the project leaves the steady input hash and every other result unchanged.
- 2026-11-28 — Cut-outs are component geometry (stored with the part and part of the input hash), not a sub-model input. Rationale: they change the lumped areas and mass, so every result depends on them. Empty lists are dropped from the hash so older runs stay current.
- 2026-11-28 — Transient fields re-solve the lumped transient and step with it, instead of interpolating stored output samples. Rationale: the boundary data then matches the lumped model exactly at every step, and with k → ∞ the field reproduces the lumped curve.
- 2026-11-28 — A transient field is never shown on the canvas. Rationale: the canvas shows one state of the design; a frame from a time series there would read as the steady result.
- 2026-11-28 — Removed cells are shown as hatched openings, never coloured. Rationale: a hole has no temperature; colouring it with the scale's low end would read as a cold spot.
- 2026-11-28 — Transient two-way coupling uses one constant spreading resistance per feeding footprint, the least-squares fit of its rise history weighted by q² over the times it feeds heat. Rationale: a series resistance cannot vary in time; the weighting favours the high-heat periods that set the peaks and stays defined at t = 0.
- 2026-11-28 — Transient two-way results report corrected peaks and their times, not curves, inside the spatial run. Rationale: same input-hash contract as steady two-way; the stored transient run stays the headline.
- 2026-11-28 — The fins' heat capacity of a heat-sink base is spread over the base in proportion to the fin-side conductance. Rationale: it keeps the total equal to the lumped capacitance (k → ∞ = lumped history) and stores the fin metal where the fins exchange heat.
- 2026-11-28 — The heat-input face of a 3D block with R_jc is a required user choice, never a default. Rationale: the lumped model does not know where the case reference surface is, and a volumetric default overstated internal rises by up to 39 K in the demo.
- 2026-11-28 — Transient fields solve as background jobs with progress, a time-left estimate and Cancel; steady fields stay synchronous. Rationale: transient fields take 5–20 s, long enough that people need to see progress and be able to stop; steady fields finish in about 0.1–3 s, and a job round-trip would add latency without information. Progress is the lumped model's share of simulated time, the one measure that is exact. Cancelling stores nothing, and leaving the project cancels.
- 2026-11-28 — Report transient field maps (early, peak, final) share one colour range, stated above the maps. Rationale: the maps are read side by side to see the plate heat up; separate ranges would make an early map look as hot as the final one.
- 2026-11-28 — Transient field steps restart at one lumped step after start-up and every schedule change, then grow with the time since the change. Rationale: a coarse step across a power step gave a 2.2 K time-step error; the ramp brings it to 0.4 K for 25 % more steps.
- 2026-11-28 — Transient frames are stored as 16-bit codes (step ≤ 0.01 K), the peak field as plain values. Rationale: about 3.7× smaller stored runs, and the quantisation is far below the colour-scale resolution.
- 2026-11-28 — In charts where a reference curve can coincide with a result, the reference is drawn last, dashed, in the foreground colour with a panel-coloured halo. Rationale: the lumped node vanished under the plate mean where they agreed.
- 2026-11-28 — Transient 3D block fields use one colour range across every frame and slice, and the sections are fixed through the hot spot at the peak, not re-cut per frame. Rationale: frames and slices must compare directly, and a moving section would hide where the peak builds. The heated-layer peak is shown beside the lumped junction peak, never in its place, because the lumped junction is massless.
- 2026-11-29 — Report (white paper) uses light equivalents of the semantic tokens, each ≥ 4.5:1 on white: accent `#2563eb` 5.17, danger `#dc2626` 4.83, ok `#047857` 5.48, warn `#b45309` 5.02, info `#0e7490` 5.36, muted `#4b5563` 7.56 (axes `#6b7280` 4.83). Chart series keep the app roles (max danger, mean accent, lumped muted dashed, heated layer warn, junction info dashed); series names sit in a label column right of the plot so line ends and the peak mark never collide. Footprint names that do not fit inside their outline become numbers with a key under the map. Section 9 sub-sections are numbered when the report is built (9a, 9b, … always consecutive). Rationale: #059669 / #d97706 / #0891b2 (3.2–3.8:1) failed AA for 10 px labels; long labels ran past the plate edge; omitted sections left numbering gaps.
