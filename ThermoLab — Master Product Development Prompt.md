# THERMOLAB
### Interactive Thermal Engineering Design & Simulation Platform

## 1. PRODUCT VISION

Build ThermoLab, a sophisticated, interactive thermal engineering application that enables users to design, analyse and optimise thermal management systems for mechanical, electrical and aerospace applications.

The software should bridge the gap between traditional engineering simulation software and modern product-design applications.

Traditional engineering software often has steep learning curves, complicated interfaces and fragmented workflows. ThermoLab should provide a more intuitive, visually interactive environment without compromising engineering accuracy.

The objective is not to create a simplified educational calculator. It is to create a technically sound engineering application with a credible computational foundation.

The software should eventually support applications such as:

- Electronic enclosure thermal management.
- Heat sink design and analysis.
- Battery thermal management.
- Electronic component cooling.
- Mechanical equipment cooling.
- HVAC and ventilation analysis.
- Aerospace thermal management.
- Industrial thermal systems.

## 2. CORE PRODUCT PRINCIPLES

Follow these principles throughout development.

### Engineering accuracy

All engineering calculations must be based on established physical principles and documented mathematical models.

Never generate arbitrary simulation results, fabricate engineering measurements or present approximations as experimentally validated results.

Every calculation should have:
- Clearly defined input parameters.
- Documented equations.
- Consistent physical units.
- Explicit assumptions.
- Defined operating conditions.
- Appropriate validation.
- Traceable numerical outputs.

### Visual interaction

The application should communicate engineering information visually.

Users should be able to manipulate physical parameters and immediately understand their impact on the thermal behaviour of a system.

Prefer interactive visualisations over unnecessarily complicated forms and tables.

### Progressive complexity

The application should accommodate both relatively simple thermal calculations and increasingly sophisticated engineering workflows.

Don't overwhelm users with advanced parameters immediately.

Expose additional engineering controls when users need them.

### Reproducibility

A simulation should be reproducible using its original design parameters, material properties, boundary conditions and solver configuration.

Users must be able to save, reopen, duplicate and compare simulation projects.

---

# 3. TARGET USERS

Design the application primarily for:

1. Mechanical engineers working with thermal systems.
2. Electrical engineers designing electronic cooling systems.
3. Aerospace engineering students and professionals.
4. Product designers working with heat-generating products.
5. Engineering researchers exploring thermal behaviour.
6. Engineering students learning heat transfer and thermodynamics.

The application should be technically useful to experienced engineers while remaining understandable to users who are relatively new to thermal simulation.

---

# 4. PRIMARY APPLICATION STRUCTURE

Create a professional engineering workspace rather than a generic SaaS dashboard.

The main application should contain the following sections.

### A. Projects

A central location for managing engineering projects.

Include:
- Create new project.
- Open existing project.
- Duplicate project.
- Rename project.
- Archive project.
- Recent projects.
- Project search.
- Project thumbnails.
- Last modified timestamps.

Each project should preserve its complete engineering configuration.

### B. Design Workspace

The primary environment for constructing thermal systems.

Users should be able to:
- Define an enclosure.
- Add heat-generating components.
- Configure materials.
- Specify component dimensions.
- Define heat sources.
- Position components.
- Configure cooling mechanisms.
- Establish thermal connections.
- Configure environmental conditions.

Provide a 2D layout editor and a 3D visualisation workspace.

The 2D workspace should support positioning and arranging components.

The 3D workspace should communicate physical dimensions, spatial arrangements and component relationships.

### C. Simulation

A dedicated environment for configuring and executing thermal simulations.

Users should be able to:
- Select simulation type.
- Configure boundary conditions.
- Define environmental parameters.
- Select numerical solver settings.
- Execute simulations.
- Monitor simulation progress.
- Inspect convergence.
- Review solver warnings.

### D. Analysis

A dedicated environment for understanding simulation results.

Include:
- Temperature analysis.
- Component temperature breakdown.
- Heat transfer analysis.
- Thermal resistance analysis.
- Temperature-versus-time graphs.
- Heat flow breakdown.
- Component comparison.
- Critical temperature identification.
- Engineering summary.

### E. Materials Library

A searchable engineering material database.

Include materials such as:

- Aluminium.
- Copper.
- Stainless steel.
- Carbon steel.
- Graphite.
- Silicon.
- FR-4.
- Common plastics.
- Ceramic materials.
- Thermal interface materials.

Each material should have relevant thermal properties:

- Thermal conductivity.
- Density.
- Specific heat capacity.
- Emissivity, where applicable.
- Temperature-dependent properties, when supported.

Allow users to create custom materials.

Every predefined property must have a documented source or be explicitly labelled as a typical illustrative value.

Never assume that a material has identical thermal properties under every operating condition.

---

# 5. CORE ENGINEERING CAPABILITIES

This is the most important part of the application.

The engineering engine must be developed independently of the user interface.

Use a modular computational architecture so that different numerical solvers can be introduced without redesigning the entire application.

## 5.1 Heat Transfer Calculations

Implement the three fundamental heat transfer mechanisms.

### Conduction

Implement Fourier's law:

Q = -kA(dT/dx)

For simplified one-dimensional conduction, support:

R_cond = L/(kA)

Where:

- Q = Heat transfer rate.
- k = Thermal conductivity.
- A = Cross-sectional area.
- L = Material thickness.
- R_cond = Thermal resistance.

Allow users to configure material properties, geometry and temperature boundary conditions.

Support multiple material layers connected in series.

### Convection

Implement Newton's law of cooling:

Q = hA(T_surface - T_fluid)

Calculate convection thermal resistance:

R_conv = 1/(hA)

Allow users to configure:

- Surface area.
- Heat transfer coefficient.
- Fluid temperature.
- Surface temperature.

Provide natural and forced convection as selectable modelling approaches.

Use appropriate documented correlations when calculating convection coefficients automatically.

Allow manual heat transfer coefficient input for cases where users have measured or independently calculated values.

Display the assumptions behind automatically estimated coefficients.

### Radiation

Support thermal radiation using the Stefan-Boltzmann relationship:

Q = εσA(T_surface^4 - T_surroundings^4)

Where:

- ε = Surface emissivity.
- σ = Stefan-Boltzmann constant.
- A = Surface area.

Use absolute temperatures in Kelvin.

Include radiation in the solver only when the necessary surface and environmental assumptions are defined.

## 5.2 Thermal Resistance Networks

Develop a thermal resistance network solver.

Users should be able to establish thermal relationships between components and environmental boundaries.

Support:
- Series thermal resistances.
- Parallel thermal resistances.
- Combined resistance networks.
- Component-to-case thermal resistance.
- Case-to-air thermal resistance.
- Interface thermal resistance.

Represent connections as a graph.

Nodes should represent thermal states or components.

Edges should represent heat transfer paths.

Calculate steady-state temperatures by solving the corresponding energy balance equations.

The solver should support networks with multiple heat sources and interconnected thermal paths.

## 5.3 Electronic Component Thermal Analysis

Users must be able to add heat-generating components to an enclosure.

Each component should support:

- Name.
- Dimensions.
- Material.
- Position.
- Heat generation in watts.
- Thermal mass.
- Surface area.
- Thermal connection properties.
- Maximum permissible operating temperature.

Examples of components:

- CPU.
- GPU.
- Voltage regulator.
- Battery cell.
- Power transistor.
- Motor controller.
- Electronic circuit board.

The software should calculate estimated component temperatures according to the defined thermal model.

Identify components approaching or exceeding their specified temperature limits.

Clearly distinguish between component temperature estimates and actual semiconductor junction temperatures. Junction temperature must only be calculated when the required junction-to-case and interface thermal parameters are supplied or explicitly modelled.

## 5.4 Thermal Enclosure Analysis

Allow users to construct a simplified electronic enclosure.

Parameters:

- Enclosure length.
- Enclosure width.
- Enclosure height.
- Wall thickness.
- Wall material.
- Ambient temperature.
- Internal air volume.
- Internal component placement.

Calculate enclosure wall conduction and external convection.

Support multiple enclosure surfaces with configurable boundary conditions.

The enclosure model should provide an estimate of the thermal behaviour of its internal components and surrounding air.

## 5.5 Cooling System Analysis

Introduce cooling mechanisms as individual engineering components.

Initially support:

**Passive cooling**
- Natural convection.
- Conductive cooling.
- Heat sinks.
- Thermal interface materials.

**Active cooling**
- Cooling fans.
- Ventilation openings.
- Air exchange.
- Forced convection.

For ventilation, calculate heat removal using:

Q = ρ × cp × V̇ × ΔT

Where:

- ρ = Air density.
- cp = Specific heat capacity of air.
- V̇ = Volumetric airflow rate.
- ΔT = Temperature difference.

Allow users to configure fan airflow and operating conditions.

Do not assume that a fan's rated free-air flow is necessarily its installed airflow. Pressure losses and the system operating point must be considered when estimating real airflow.

For the initial version, allow users to supply the estimated operating airflow manually.

More advanced fan-curve and system-resistance modelling can be implemented later.

---

# 6. SIMULATION ENGINE

Create two primary simulation modes.

## 6.1 Steady-State Simulation

Determine the thermal equilibrium of the configured system under constant operating conditions.

The solver should:

1. Read the complete engineering configuration.
2. Construct the thermal network.
3. Calculate thermal resistances and conductances.
4. Assemble the governing energy balance equations.
5. Solve for unknown temperatures.
6. Verify energy conservation.
7. Report numerical convergence and solver warnings.
8. Return results for visualisation.

Use suitable numerical methods such as matrix-based linear solvers for linear thermal networks.

Nonlinear radiation and temperature-dependent properties may require iterative numerical methods.

Do not report a successful simulation when the solver has failed or the model is underdetermined.

## 6.2 Transient Thermal Simulation

Calculate temperature changes over time.

Use the thermal capacitance relationship:

C = ρ × cp × V

Where:

- C = Thermal capacitance.
- ρ = Material density.
- cp = Specific heat capacity.
- V = Material volume.

Solve the transient energy balance:

C(dT/dt) = Q_in - Q_out

Support numerical time integration.

Use an appropriate time-stepping approach, such as backward Euler, for the initial transient solver.

Allow users to configure:

- Initial temperature.
- Simulation duration.
- Time-step size.
- Heat source activation.
- Environmental changes.
- Cooling system activation.

Present temperature-versus-time graphs for individual components.

Display thermal response and time required to reach specified temperature thresholds.

The solver must document its assumptions, including lumped thermal capacitance assumptions where applicable.

---

# 7. VISUALISATION SYSTEM

The visualisation experience should be a major differentiating feature.

Use interactive visual representations of engineering systems.

## 7.1 2D Design Canvas

Provide an interactive top-down workspace.

Include:

- Grid.
- Measurement guides.
- Coordinate system.
- Zoom and pan.
- Component placement.
- Component selection.
- Snap-to-grid.
- Alignment guides.
- Dimension annotations.

Users should be able to drag, position, resize and configure components.

The canvas should maintain correct geometric relationships with the underlying engineering model.

## 7.2 3D Visualisation

Implement a 3D viewer using Three.js.

The viewer should support:

- Orbit controls.
- Pan.
- Zoom.
- Component selection.
- Model rotation.
- Wireframe mode.
- Exploded-view presentation where supported.
- Dimension annotations.
- Component visibility controls.

Represent physical components using their actual dimensions.

Do not substitute arbitrary 3D illustrations for engineering geometry.

## 7.3 Thermal Results Visualisation

Present thermal results using clear visual representations.

Support:

- Component temperature colouring.
- Temperature legends.
- Interactive component inspection.
- Temperature labels.
- Temperature comparison.
- Thermal node inspection.

Important: Do not generate a continuous thermal heat map through simple interpolation of unrelated component temperatures.

A spatial thermal contour should only be displayed when a spatial thermal model or numerical field solution actually exists.

For the initial lumped thermal model, use component-level temperature colouring.

## 7.4 Engineering Graphs

Build interactive charts for:

- Temperature versus time.
- Heat input versus heat removal.
- Component temperature comparison.
- Thermal resistance breakdown.
- Cooling performance comparison.
- Simulation convergence.

Every chart should have labelled axes, engineering units and access to underlying numerical values.

---

# 8. DESIGN OPTIMISATION

Introduce an optimisation environment.

Users should be able to define engineering objectives and constraints.

Example:

Objective:
Minimise maximum component temperature.

Design variables:
- Enclosure dimensions.
- Wall thickness.
- Material selection.
- Cooling airflow.
- Component spacing.
- Heat sink parameters.

Constraints:
- Maximum component temperature.
- Maximum enclosure dimensions.
- Maximum system weight.
- Maximum power consumption.

Use suitable optimisation methods from SciPy initially.

Display:
- Original design.
- Optimised design.
- Parameter changes.
- Performance improvement.
- Constraint violations.
- Optimisation convergence.

Never claim to have found a global optimum unless the selected algorithm and problem formulation actually establish that result.

---

# 9. ENGINEERING REPORT GENERATION

Allow users to generate structured simulation reports.

A report should contain:

1. Project information.
2. Design configuration.
3. Material properties.
4. Boundary conditions.
5. Governing equations.
6. Simulation methodology.
7. Solver configuration.
8. Results.
9. Temperature distribution or component-level results, as appropriate.
10. Engineering observations.
11. Assumptions and limitations.

Support PDF export and data export.

Reports should distinguish calculated results from user-supplied assumptions and material data.

---

# 10. USER INTERFACE AND DESIGN DIRECTION

The interface must feel like professional engineering software built with modern product-design principles.

Avoid generic SaaS dashboard aesthetics.

### Visual direction

Take inspiration from:

- Figma's canvas interaction.
- Blender's technical workspace.
- Linear's interface hierarchy.
- Fusion's modelling environment.
- Modern scientific visualisation software.

The result should feel precise, technical, sophisticated and approachable.

### Layout architecture

Use a structured engineering workspace.

Recommended layout:

**Top navigation**
- Application logo.
- Project name.
- Save status.
- Undo and redo.
- Simulation controls.
- Export.

**Left sidebar**
- Project explorer.
- Component library.
- Material library.
- Design elements.

**Central workspace**
- 2D design canvas.
- 3D viewport.
- Simulation visualisation.

**Right inspector**
- Selected component properties.
- Dimensions.
- Material.
- Thermal parameters.
- Constraints.
- Engineering information.

**Bottom panel**
- Simulation logs.
- Warnings.
- Engineering calculations.
- Numerical results.

Panels should be resizable and collapsible.

Allow users to switch between design, simulation and analysis modes without losing their workspace context.

### Visual language

Use:
- Strong typographic hierarchy.
- Precise spacing.
- Restrained colours.
- Clear numerical formatting.
- Consistent engineering units.
- Subtle borders.
- Functional visual indicators.
- High-quality charts.
- Carefully designed component icons.

Avoid:
- Excessive gradients.
- Decorative glassmorphism.
- Unnecessary animations.
- Oversized dashboard cards.
- Excessive rounded corners.
- Decorative technical elements without functionality.

The interface should prioritise information density without becoming visually overwhelming.

### Interaction principles

- Every interactive control must have a clear purpose.
- Support keyboard shortcuts for common operations.
- Provide contextual tooltips.
- Validate inputs immediately.
- Communicate errors clearly.
- Show simulation progress.
- Preserve user configurations.
- Provide undo and redo for design modifications.

Engineering data must be easy to inspect without constantly opening separate dialogs.

---

# 11. TECHNICAL ARCHITECTURE

Build the application using a modular architecture.

Recommended stack:

### Frontend
- React.
- TypeScript.
- Vite.
- Tailwind CSS.
- Three.js.
- React Three Fiber.
- Recharts or another suitable charting library.

### Backend
- Python.
- FastAPI.
- Pydantic.
- NumPy.
- SciPy.
- SymPy where symbolic mathematical operations are useful.

### Data storage
- PostgreSQL for persistent project data.
- JSON-based engineering project configuration.
- Local development storage where appropriate.

### Numerical computation

Keep the engineering solver independent of the frontend and API layer.

Recommended separation:

1. Geometry engine.
2. Material property manager.
3. Thermal network builder.
4. Heat transfer calculation engine.
5. Steady-state solver.
6. Transient solver.
7. Optimisation engine.
8. Results processor.

Each module should have independent tests.

### API architecture

Create well-defined API endpoints for:

- Project management.
- Component management.
- Material management.
- Engineering configuration.
- Simulation execution.
- Simulation status.
- Results retrieval.
- Report generation.

Long-running simulations should be executed through background jobs rather than blocking normal API requests.

### Project data model

Every project should persist:

- Geometry.
- Components.
- Materials.
- Thermal connections.
- Heat sources.
- Environmental conditions.
- Boundary conditions.
- Solver settings.
- Simulation results.
- Project metadata.

Maintain a versioned project format to support future compatibility.

---

# 12. ENGINEERING VALIDATION AND TESTING

This section is mandatory.

The application must not sacrifice engineering reliability for visual presentation.

Create a dedicated engineering validation suite.

### Unit testing

Test individual calculations:

- Fourier conduction.
- Newton's law of cooling.
- Stefan-Boltzmann radiation.
- Thermal resistance.
- Thermal capacitance.
- Airflow heat removal.

### Solver validation

Test the solvers against analytical solutions for simple configurations.

Examples:

1. Single heat source connected to ambient through a known thermal resistance.
2. Multiple thermal resistances in series.
3. Parallel thermal resistance networks.
4. Multiple heat-generating components.
5. Simple transient heating and cooling systems.

### Dimensional validation

Ensure that:
- Length is represented consistently.
- Area and volume are correctly calculated.
- Temperatures use appropriate absolute or differential scales.
- Energy and power are not confused.
- Thermal conductivity uses correct dimensions.
- Numerical outputs are dimensionally consistent.

Use SI units internally.

Support convenient display units where appropriate.

### Failure handling

The software must detect:
- Missing parameters.
- Invalid geometry.
- Negative physical quantities where invalid.
- Zero or invalid thermal resistance.
- Undefined boundary conditions.
- Singular systems.
- Non-convergence.
- Unstable transient solutions.
- Physically inconsistent configurations.

Show understandable engineering error messages.

Never silently replace invalid values with arbitrary defaults.

---

# 13. DEVELOPMENT ROADMAP

Do not attempt to implement the entire product simultaneously.

Build it in clearly defined stages.

## PHASE 1 — Functional Foundation

Develop:

- Application shell.
- Project management.
- Design workspace.
- Material library.
- Component library.
- Basic enclosure configuration.
- Heat source configuration.
- Thermal resistance network.
- Steady-state thermal solver.

Deliverable:

A working application capable of modelling a simplified electronic enclosure containing multiple heat-generating components.

Users should be able to configure the enclosure, add components, define thermal properties and calculate estimated component temperatures.

## PHASE 2 — Dynamic Simulation

Implement:

- Transient thermal solver.
- Thermal capacitance.
- Time-dependent heat generation.
- Cooling activation.
- Temperature-versus-time graphs.
- Simulation history.

Deliverable:

Users can analyse how an enclosure responds to changing heat loads and cooling conditions over time.

## PHASE 3 — Advanced Visualisation

Implement:

- Interactive 3D enclosure.
- Component geometry.
- 2D positioning tools.
- Component-level thermal colouring.
- Interactive result inspection.
- Engineering graphs.
- Simulation comparison.

Deliverable:

A visually sophisticated thermal engineering workspace.

## PHASE 4 — Advanced Cooling Systems

Implement:

- Heat sink modelling.
- Improved convection correlations.
- Forced airflow estimation.
- Fan characteristics.
- Ventilation analysis.
- More advanced thermal connections.

Deliverable:

A more comprehensive thermal management design environment.

## PHASE 5 — Numerical Simulation Expansion

Introduce more sophisticated numerical methods.

Explore:
- Spatial 2D heat conduction.
- Finite difference methods.
- Finite volume methods.
- Finite Element Analysis.
- Computational Fluid Dynamics integration.

Investigate integration with established open-source simulation engines rather than rebuilding complex solvers unnecessarily.

## PHASE 6 — Intelligent Engineering Assistance

Introduce an engineering assistant capable of interpreting actual project configurations and simulation results.

Potential capabilities:

- Explain thermal bottlenecks.
- Identify components exceeding temperature constraints.
- Suggest possible design improvements.
- Compare cooling configurations.
- Explain simulation assumptions.
- Assist with optimisation configuration.
- Generate engineering summaries.

The assistant must reference actual project data and computed results.

It must never invent simulation outcomes.

---

# 14. INITIAL DEMONSTRATION SCENARIO

Use a realistic electronic enclosure as the initial demonstration project.

The example should contain:

- One aluminium enclosure.
- One CPU.
- One voltage regulator.
- One power transistor.
- One cooling fan.
- Multiple thermal connections.
- Ambient environmental conditions.

Allow users to configure:

- Component heat generation.
- Component material properties.
- Enclosure dimensions.
- Wall thickness.
- Natural or forced convection.
- Airflow rate.
- Ambient temperature.

The application should calculate the steady-state temperatures of the modelled thermal nodes.

Then allow users to:

1. Run the initial simulation.
2. Identify the hottest component.
3. Increase airflow.
4. Change enclosure material.
5. Modify enclosure dimensions.
6. Compare the resulting temperatures.
7. Run a transient simulation.
8. Generate an engineering report.

This demonstration should prove that the application is functional, not merely visually impressive.

All demonstration inputs must be clearly identified as illustrative engineering assumptions rather than experimentally measured values.

---

# 15. STRICT DEVELOPMENT INSTRUCTIONS

Follow these instructions throughout development.

1. Build functional software, not static mockups.
2. Do not create buttons that have no working functionality.
3. Do not fabricate simulation results.
4. Do not implement engineering formulas without understanding their assumptions.
5. Keep numerical computation separate from UI code.
6. Maintain clear type definitions and data contracts.
7. Write reusable, modular components.
8. Validate engineering inputs.
9. Test calculations against analytical reference cases.
10. Document every important engineering model.
11. Handle calculation failures gracefully.
12. Preserve project data across sessions.
13. Prioritise a fully working MVP over superficial feature completeness.
14. Avoid introducing unnecessary dependencies.
15. Keep the application architecture extensible.

Before implementing a new engineering capability, define its governing equations, required parameters, assumptions and validation cases.

When integrating third-party engineering software, investigate its actual capabilities, compatibility, licensing and integration requirements.

Do not claim that the application supports a particular simulation technique until that technique has actually been implemented and validated.

---

# 16. FIRST DEVELOPMENT TASK

Begin by inspecting the existing development environment and repository.

Determine whether an application already exists and identify its current architecture.

Then:

1. Establish the application structure.
2. Define the engineering data model.
3. Design the thermal calculation engine.
4. Implement the initial steady-state thermal resistance network solver.
5. Create automated engineering tests.
6. Build the initial design workspace.
7. Connect the interface to the actual calculation engine.
8. Implement the electronic enclosure demonstration scenario.

Do not spend the initial development cycle building every planned feature.

The first milestone is simple:

**A user must be able to construct a basic electronic enclosure, add heat-generating components, configure thermal properties, run a real engineering calculation and inspect the resulting temperatures through a well-designed interactive interface.**

Build this experience to a high standard before expanding the product.

---

## FINAL PRODUCT OBJECTIVE

ThermoLab should evolve into a professional thermal engineering environment where users can design physical systems, configure engineering parameters, execute numerical simulations, understand thermal behaviour and optimise their designs.

Its defining characteristic should be the combination of:

**Engineering credibility + Computational capability + Exceptional user experience.**

Build software that engineers can trust, not just software that engineers enjoy looking at.