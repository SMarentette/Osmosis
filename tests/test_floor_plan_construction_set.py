import os

import pytest

import osmosis as osmo
from osmosis.floor_plan import _ESM, extract_floor_plan, render_floor_plan


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def _model_with_cs():
    m = _model()
    m.create_construction_set(
        prefix="Office",
        wall_r_value_ip=33,
        roof_r_value_ip=40,
        floor_r_value_ip=25,
        window_u_value_ip=0.30,
        window_shgc=0.40,
    )
    return m


def test_extract_collects_construction_sets():
    m = _model_with_cs()
    fp = extract_floor_plan(m.raw)
    raw_names = sorted(
        c.nameString().strip() for c in m.raw.getDefaultConstructionSets()
    )
    assert fp.construction_sets == raw_names
    assert "Office" in fp.construction_sets


def test_payload_exposes_construction_sets():
    m = _model_with_cs()
    fp = render_floor_plan(m.raw)
    assert fp._build_payload()["construction_sets"] == fp.model.construction_sets


def test_viewer_js_assigns_only_when_colored_by_cs():
    # The assign dropdown is gated on Color by == Construction Set.
    assert "fp-cs-edit" in _ESM
    assert "function assignConstructionSet" in _ESM
    assert "fp_set_construction_set" in _ESM
    assert "cbKey === 'construction_set'" in _ESM


def test_assign_construction_set_to_space():
    m = _model_with_cs()
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]

    fp._apply_set_construction_set({"cid": sp.cid, "value": "Office"})

    cs = sp.raw.defaultConstructionSet()
    assert cs.is_initialized()
    assert cs.get().nameString().strip() == "Office"
    assert sp.construction_set == "Office"


def test_clear_construction_set():
    m = _model_with_cs()
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]
    fp._apply_set_construction_set({"cid": sp.cid, "value": "Office"})

    fp._apply_set_construction_set({"cid": sp.cid, "value": ""})

    assert not sp.raw.defaultConstructionSet().is_initialized()
    assert sp.construction_set == ""
