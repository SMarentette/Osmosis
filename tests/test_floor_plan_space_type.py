import os

import pytest

import osmosis as osmo
from osmosis.floor_plan import _ESM, render_floor_plan


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_payload_exposes_space_types():
    m = _model()
    fp = render_floor_plan(m.raw)
    payload = fp._build_payload()
    assert "space_types" in payload
    assert payload["space_types"] == fp.model.space_types


def test_viewer_js_offers_space_type_assignment():
    # The viewer JS builds a Space Type assign dropdown and wires it to the
    # kernel handler.
    assert "fp-type-edit" in _ESM
    assert "function assignSpaceType" in _ESM
    assert "fp_set_space_type" in _ESM


def test_set_space_type_reassigns_space():
    m = _model()                       # keep the model alive for the test
    fp = render_floor_plan(m.raw)
    target_sp = fp.model.spaces[0]
    candidates = [
        t for t in fp.model.space_types
        if t not in (target_sp.space_type, "(Unassigned)")
    ]
    if not candidates:
        pytest.skip("model has only one space type to assign")
    target_type = candidates[0]

    fp._apply_set_space_type({"cid": target_sp.cid, "value": target_type})

    # Live OpenStudio model updated...
    st = target_sp.raw.spaceType()
    assert st.is_initialized()
    assert st.get().nameString().strip() == target_type
    # ...and the extracted model mirrors it for re-renders/recolor.
    assert target_sp.space_type == target_type


def test_clear_space_type():
    m = _model()                       # keep the model alive for the test
    fp = render_floor_plan(m.raw)
    sp = next((s for s in fp.model.spaces if s.space_type != "(Unassigned)"), None)
    if sp is None:
        pytest.skip("no space has a space type to clear")

    fp._apply_set_space_type({"cid": sp.cid, "value": ""})

    assert not sp.raw.spaceType().is_initialized()
    assert sp.space_type == "(Unassigned)"
