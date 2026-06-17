import os

import pytest

import osmosis as osmo
from osmosis.floor_plan import _ESM, extract_floor_plan, render_floor_plan


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_extract_collects_outdoor_air_specs():
    m = _model()
    fp = extract_floor_plan(m.raw)
    # Every DesignSpecificationOutdoorAir in the model is an assignable target.
    raw_names = sorted(
        d.nameString().strip() for d in m.raw.getDesignSpecificationOutdoorAirs()
    )
    assert fp.outdoor_air_specs == raw_names


def test_payload_and_html_expose_outdoor_air():
    m = _model()
    fp = render_floor_plan(m.raw)
    payload = fp._build_payload()
    assert payload["outdoor_air_specs"] == fp.model.outdoor_air_specs
    assert all("outdoor_air" in info for info in payload["info"].values())
    # "Outdoor Air" is a Color by option.
    assert ">Outdoor Air<" in fp._inner_html()


def test_viewer_js_offers_outdoor_air_assignment():
    assert "fp-oa-edit" in _ESM
    assert "function assignOutdoorAir" in _ESM
    assert "fp_set_outdoor_air" in _ESM


def test_assign_outdoor_air_to_space():
    m = _model()
    fp = render_floor_plan(m.raw)
    if not fp.model.outdoor_air_specs:
        pytest.skip("model has no DesignSpecificationOutdoorAir to assign")
    target = fp.model.outdoor_air_specs[0]
    sp = fp.model.spaces[0]

    fp._apply_set_outdoor_air({"cid": sp.cid, "value": target})

    dsoa = sp.raw.designSpecificationOutdoorAir()
    assert dsoa.is_initialized()
    assert dsoa.get().nameString().strip() == target
    assert sp.outdoor_air == target


def test_clear_outdoor_air():
    m = _model()
    fp = render_floor_plan(m.raw)
    if not fp.model.outdoor_air_specs:
        pytest.skip("model has no DesignSpecificationOutdoorAir to assign")
    sp = fp.model.spaces[0]
    fp._apply_set_outdoor_air({"cid": sp.cid, "value": fp.model.outdoor_air_specs[0]})

    fp._apply_set_outdoor_air({"cid": sp.cid, "value": ""})

    assert not sp.raw.designSpecificationOutdoorAir().is_initialized()
    assert sp.outdoor_air == ""


def test_viewer_js_has_space_type_list_mode():
    # Left list can toggle Spaces <-> Space Types; type rows select all spaces.
    assert "fp-listmode" in _ESM or "fp-lm-btn" in _ESM
    assert "function buildTypeList" in _ESM
    assert "function selectSpacesOfType" in _ESM


def test_inner_html_has_list_toggle():
    fp = render_floor_plan(_model().raw)
    html = fp._inner_html()
    assert 'data-lm="space"' in html
    assert 'data-lm="type"' in html
    assert "fp-typelist" in html
