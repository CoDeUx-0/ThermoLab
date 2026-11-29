"""HTML report: transient 3D block section, consecutive section numbering, chart colour contrast, map labels."""

import importlib
import os
import re

import pytest
from fastapi.testclient import TestClient

from thermolab.report import CHART_PALETTE, REPORT_COLORS, _svg_field, number_sections


@pytest.fixture()
def client(tmp_path):
    os.environ["THERMOLAB_DATA"] = str(tmp_path)
    import thermolab.api.app as app_module
    importlib.reload(app_module)
    return TestClient(app_module.app)


def _contrast(a: str, b: str = "#ffffff") -> float:
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _headings(html: str) -> list[str]:
    return re.findall(r"<h2 id='sec-(\w+)'>\1\. ", html)


def _assert_consecutive(nums: list[str]):
    main, sub = 0, 0
    for n in nums:
        m = re.fullmatch(r"(\d+)([a-z]?)", n)
        assert m, n
        if not m.group(2):
            assert int(m.group(1)) == main + 1, nums
            main, sub = main + 1, 0
        else:
            assert int(m.group(1)) == main and ord(m.group(2)) - 96 == sub + 1, nums
            sub += 1


def test_number_sections_is_consecutive_and_anchored():
    html = number_sections("<h2>§. A</h2><h2>§. B</h2><h2>§§. B1</h2><h2>§§. B2</h2><h2>§. C</h2><h2>§§. C1</h2>")
    assert _headings(html) == ["1", "2", "2a", "2b", "3", "3a"]
    assert "§" not in html


def test_chart_colours_pass_wcag_aa_on_the_report_background():
    for name, c in REPORT_COLORS.items():
        assert _contrast(c) >= 4.5, (name, c, _contrast(c))  # 10 px series labels are text: 4.5:1
    assert len(set(CHART_PALETTE)) == len(CHART_PALETTE)
    for old in ("#059669", "#d97706", "#0891b2"):  # 3.77, 3.19 and 3.68:1, failed AA
        assert old not in CHART_PALETTE


def test_long_footprint_labels_stay_inside_small_maps():
    T = [[300.0 + i + j for i in range(20)] for j in range(10)]
    s = {"name": "Plate", "temperature_k": T, "size_m": [0.1, 0.05], "origin_m": [0.0, 0.0], "plane_axes": ["x", "y"],
         "stats": {"min_k": 300.0, "max_k": 330.0, "hotspot_m": None},
         "footprints": [{"name": "A very long voltage regulator name", "rect_m": [0.08, 0.01, 0.095, 0.02]},
                        {"name": "CPU", "rect_m": [0.01, 0.01, 0.05, 0.04]}]}
    svg = _svg_field(s, width=200)
    W = 200.0
    xs = [(float(x), txt) for x, txt in re.findall(r"<text x='([\d.]+)' y='[\d.]+' font-size='10' fill='#16181d'[^>]*>"
                                                  r"<title>[^<]*</title>([^<]*)</text>", svg)]
    assert [t for _, t in xs] == ["1", "CPU"]  # the long name becomes a key number, the short one stays
    assert all(x + 6 * len(t) <= W for x, t in xs)  # inside the plate
    assert "class='fpkey'" in svg and "<b>1</b> A very long voltage regulator name" in svg


def test_report_includes_transient_block_field_and_numbers_consecutively(client):
    pid = client.post("/api/projects", json={"template": "demo_advanced"}).json()["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"].update(duration_s=120.0, time_step_s=4.0)
    assert client.put(f"/api/projects/{pid}", json=doc).status_code == 200
    steady = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    tr = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    body = {"target": "component:q1", "model": "block", "analysis": "transient", "max_cells": 1000, "field_steps": 60,
            "heat_input": "right",
            "layers": [{"name": "Die", "thickness_m": 0.0003, "k_w_mk": 150, "heated": True, "rho_cp_j_m3k": 1.63e6}]}
    res = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert res.status_code == 201, res.text
    field = res.json()
    url = f"/api/projects/{pid}/runs/{steady['id']}/report"
    rep = client.get(url, params={"transient": tr["id"], "transient_spatial": field["id"]})
    assert rep.status_code == 200, rep.text
    html = rep.text
    sec = re.search(r"<section><h2 id='sec-(\w+)'>\1\. Transient temperature field: Power transistor.*?</section>", html, re.S)
    assert sec, "3D transient section missing"
    s = sec.group(0)
    assert "3D block" in s and "Block max" in s and "Block mean" in s and "Lumped node" in s
    assert "Die max" in s and "Lumped junction" in s  # heated layer and lumped junction series
    assert s.count("<figure>") == 5 and "Shared colour scale for all slices" in s
    for v in field["result"]["slices"]:
        assert v["label"].split(" (")[0] in s
    assert "Heated layer (Die) peak max" in s and "Estimated time-step error" in s and "Sub-model assumptions" in s
    for w in field["result"]["warnings"]:
        assert w.split(":")[0] in s
    assert not re.search(r"\bnan\b|\binf\b", s, re.I)
    for old in ("#059669", "#d97706", "#0891b2"):
        assert old not in html
    # no steady field: numbering goes 9c (transient response) -> 9d (transient field), never skips a letter
    nums = _headings(html)
    _assert_consecutive(nums)
    assert "§" not in html and sec.group(1) == nums[nums.index("10") - 1]
    # with a steady field as well, both still number consecutively
    sf = client.post(f"/api/projects/{pid}/spatial", json={"target": "component:pcb", "cells_long": 30}).json()
    both = client.get(url, params={"spatial": sf["id"], "transient": tr["id"], "transient_spatial": field["id"]}).text
    _assert_consecutive(_headings(both))
    assert "Spatial temperature field" in both and "Transient temperature field: Power transistor" in both
