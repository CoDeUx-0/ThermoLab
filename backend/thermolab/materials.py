"""Built-in material library.

Each entry carries a ``basis``:
- ``reference`` — value taken from the cited handbook table (Incropera et al., 7th ed.,
  Appendix A, at 300 K unless a temperature table is given).
- ``typical``   — representative value for a class of products whose properties vary
  widely by grade/manufacturer. **Illustrative only**; replace with datasheet values.

Emissivity is a *surface* property, strongly dependent on finish and oxidation; the values
below are indicative defaults and should be overridden per design.
"""

from __future__ import annotations

from .model import Material

INCROPERA_A1 = "Incropera et al., Fundamentals of Heat and Mass Transfer, 7th ed., Table A.1 (300 K)"
INCROPERA_A2 = "Incropera et al., Fundamentals of Heat and Mass Transfer, 7th ed., Table A.2 (300 K)"
INCROPERA_A11 = "Emissivity: Incropera 7th ed., Table A.11 (finish dependent)"

LIBRARY: list[Material] = [
    Material(
        id="al-pure", name="Aluminium, pure", category="metal",
        conductivity_w_mk=237.0, density_kg_m3=2702.0, specific_heat_j_kgk=903.0,
        emissivity=0.05,
        conductivity_table=[(100.0, 302.0), (200.0, 237.0), (300.0, 237.0), (400.0, 240.0), (600.0, 231.0)],
        basis="reference", source=f"{INCROPERA_A1}; {INCROPERA_A11} (polished ~0.04-0.06)",
    ),
    Material(
        id="al-2024-t6", name="Aluminium alloy 2024-T6", category="metal",
        conductivity_w_mk=177.0, density_kg_m3=2770.0, specific_heat_j_kgk=875.0,
        emissivity=0.08,
        conductivity_table=[(100.0, 65.0), (200.0, 163.0), (300.0, 177.0), (400.0, 186.0), (600.0, 186.0)],
        basis="reference", source=f"{INCROPERA_A1}; emissivity typical for unfinished alloy",
    ),
    Material(
        id="al-6061-t6", name="Aluminium alloy 6061-T6", category="metal",
        conductivity_w_mk=167.0, density_kg_m3=2700.0, specific_heat_j_kgk=896.0,
        emissivity=0.09,
        basis="typical",
        source="Typical datasheet values (ASM Handbook Vol. 2 range); emissivity of bare mill finish, illustrative",
    ),
    Material(
        id="al-6061-anodised", name="Aluminium 6061-T6, black anodised", category="metal",
        conductivity_w_mk=167.0, density_kg_m3=2700.0, specific_heat_j_kgk=896.0,
        emissivity=0.85,
        basis="typical",
        source="Bulk as 6061-T6 (typical); anodised emissivity 0.8-0.9 (Incropera Table A.11 lists 0.82 for anodised Al)",
    ),
    Material(
        id="cu-pure", name="Copper, pure", category="metal",
        conductivity_w_mk=401.0, density_kg_m3=8933.0, specific_heat_j_kgk=385.0,
        emissivity=0.03,
        conductivity_table=[(100.0, 482.0), (200.0, 413.0), (300.0, 401.0), (400.0, 393.0), (600.0, 379.0)],
        basis="reference", source=f"{INCROPERA_A1}; {INCROPERA_A11} (polished)",
    ),
    Material(
        id="ss-304", name="Stainless steel AISI 304", category="metal",
        conductivity_w_mk=14.9, density_kg_m3=7900.0, specific_heat_j_kgk=477.0,
        emissivity=0.17,
        conductivity_table=[(100.0, 9.2), (200.0, 12.6), (300.0, 14.9), (400.0, 16.6), (600.0, 19.8)],
        basis="reference", source=f"{INCROPERA_A1}; emissivity for cleaned surface (Table A.11), illustrative",
    ),
    Material(
        id="steel-carbon", name="Carbon steel, plain (Mn <= 1 %, Si <= 0.1 %)", category="metal",
        conductivity_w_mk=60.5, density_kg_m3=7854.0, specific_heat_j_kgk=434.0,
        emissivity=0.6,
        conductivity_table=[(300.0, 60.5), (400.0, 56.7), (600.0, 48.0)],
        basis="reference", source=f"{INCROPERA_A1}; emissivity for lightly oxidised steel, illustrative",
    ),
    Material(
        id="silicon", name="Silicon", category="semiconductor",
        conductivity_w_mk=148.0, density_kg_m3=2330.0, specific_heat_j_kgk=712.0,
        emissivity=None,
        conductivity_table=[(100.0, 884.0), (200.0, 264.0), (300.0, 148.0), (400.0, 98.9), (600.0, 61.9)],
        basis="reference", source=INCROPERA_A1,
    ),
    Material(
        id="graphite-pyro-inplane", name="Graphite, pyrolytic (in-plane)", category="carbon",
        conductivity_w_mk=1950.0, density_kg_m3=2210.0, specific_heat_j_kgk=709.0,
        emissivity=None, basis="reference",
        source=f"{INCROPERA_A2}. Strongly anisotropic: through-plane k is ~5.7 W/(m K)",
    ),
    Material(
        id="graphite-pyro-through", name="Graphite, pyrolytic (through-plane)", category="carbon",
        conductivity_w_mk=5.70, density_kg_m3=2210.0, specific_heat_j_kgk=709.0,
        emissivity=None, basis="reference", source=INCROPERA_A2,
    ),
    Material(
        id="alumina", name="Aluminium oxide (alumina), polycrystalline", category="ceramic",
        conductivity_w_mk=36.0, density_kg_m3=3970.0, specific_heat_j_kgk=765.0,
        emissivity=None, basis="reference", source=INCROPERA_A2,
    ),
    Material(
        id="aln", name="Aluminium nitride", category="ceramic",
        conductivity_w_mk=170.0, density_kg_m3=3260.0, specific_heat_j_kgk=740.0,
        emissivity=None, basis="typical",
        source="Typical substrate datasheet range 140-180 W/(m K); illustrative",
    ),
    Material(
        id="fr4", name="FR-4 laminate (through-plane, no copper)", category="pcb",
        conductivity_w_mk=0.30, density_kg_m3=1850.0, specific_heat_j_kgk=1100.0,
        emissivity=0.9, basis="typical",
        source="Typical laminate datasheet values; illustrative. Real PCBs with copper planes have much "
               "higher effective in-plane conductivity (often 10-50 W/(m K))",
    ),
    Material(
        id="pcb-effective", name="PCB, effective (FR-4 + copper planes, in-plane)", category="pcb",
        conductivity_w_mk=20.0, density_kg_m3=2100.0, specific_heat_j_kgk=1000.0,
        emissivity=0.9, basis="typical",
        source="Illustrative effective in-plane value for a multilayer board with copper planes; "
               "depends strongly on copper coverage and layer count",
    ),
    Material(
        id="mold-compound", name="Epoxy mould compound (IC package)", category="polymer",
        conductivity_w_mk=0.8, density_kg_m3=1900.0, specific_heat_j_kgk=900.0,
        emissivity=0.9, basis="typical", source="Typical package datasheet range 0.6-1.0 W/(m K); illustrative",
    ),
    Material(
        id="abs", name="ABS plastic", category="polymer",
        conductivity_w_mk=0.17, density_kg_m3=1050.0, specific_heat_j_kgk=1400.0,
        emissivity=0.9, basis="typical", source="Typical datasheet values; illustrative",
    ),
    Material(
        id="pc", name="Polycarbonate", category="polymer",
        conductivity_w_mk=0.20, density_kg_m3=1200.0, specific_heat_j_kgk=1200.0,
        emissivity=0.9, basis="typical", source="Typical datasheet values; illustrative",
    ),
    Material(
        id="tim-pad", name="Thermal gap pad (silicone, ~3 W/(m K))", category="tim",
        conductivity_w_mk=3.0, density_kg_m3=3000.0, specific_heat_j_kgk=1000.0,
        emissivity=None, basis="typical",
        source="Typical gap-filler datasheet class 1-6 W/(m K); illustrative. Bulk k excludes contact resistance",
    ),
    Material(
        id="tim-grease", name="Thermal grease (~4 W/(m K))", category="tim",
        conductivity_w_mk=4.0, density_kg_m3=2500.0, specific_heat_j_kgk=800.0,
        emissivity=None, basis="typical",
        source="Typical thermal compound class; illustrative. Bond-line thickness dominates performance",
    ),
    Material(
        id="li-ion-effective", name="Li-ion cell, effective (through-stack)", category="battery",
        conductivity_w_mk=1.0, density_kg_m3=2500.0, specific_heat_j_kgk=1000.0,
        emissivity=None, basis="typical",
        source="Illustrative effective lumped values; real cells are anisotropic (in-plane 20-30 W/(m K))",
    ),
]

LIBRARY_BY_ID = {m.id: m for m in LIBRARY}
