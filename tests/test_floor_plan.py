import os

import osmosis as osmo
from osmosis import VentilationStandard, VentilationTemplate
from osmosis.floor_plan import (
    extract_floor_plan,
    render_floor_plan,
    _osmosis_fp_apply,
    _FP_STORE,
)


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_extract_collects_outdoor_air_targets():
    model = _model()
    model.load_ventilation_template(
        VentilationStandard.ASHRAE_62_1_2019,
        VentilationTemplate.OFFICES_OFFICE_SPACE,
        name="OA Office",
    )
    fp = extract_floor_plan(model.raw)
    assert "OA Office" in fp.all_outdoor_air


def test_floor_plan_html_exposes_outdoor_air_controls():
    model = _model()
    html = render_floor_plan(model.raw)._repr_html_()
    assert ">Outdoor Air<" in html          # Color By option
    assert "fp-selectall-btn" in html        # bulk select-all button
    assert "all_outdoor_air" in html         # assign dropdown source


def test_bulk_outdoor_air_assignment_applies_to_spaces():
    model = _model()
    model.load_ventilation_template(
        VentilationStandard.ASHRAE_62_1_2019,
        VentilationTemplate.OFFICES_OFFICE_SPACE,
        name="OA Office",
    )
    fp = render_floor_plan(model.raw)
    wid = "test-fp-viewer"
    fp._register_store(wid)
    spaces = _FP_STORE[wid]["spaces"]

    changes = [{"cid": cid, "outdoor_air": "OA Office"} for cid in spaces]
    applied = _osmosis_fp_apply({"viewer_id": wid, "changes": changes})

    assert applied == len(spaces)
    for sp in spaces.values():
        dsoa = sp.designSpecificationOutdoorAir()
        assert dsoa.is_initialized()
        assert dsoa.get().nameString() == "OA Office"
