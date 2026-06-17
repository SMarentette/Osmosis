import os

import pytest

import osmosis as osmo
from osmosis import VentilationStandard
from osmosis.floor_plan import extract_floor_plan, render_floor_plan

# These tests cover the static-HTML 3D viewer's live-assignment store
# (_osmosis_fp_apply / _FP_STORE). On the floor-plan-unify branch the viewer is
# the anywidget/PDF base; the 3D assignment API is re-added when the 3D viewer
# is ported in, at which point these tests apply again.
try:
    from osmosis.floor_plan import _osmosis_fp_apply, _FP_STORE
except ImportError:  # pragma: no cover - branch WIP
    pytest.skip(
        "3D viewer assignment API not present on this floor_plan build",
        allow_module_level=True,
    )


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_extract_collects_outdoor_air_targets():
    model = _model()
    model.load_ventilation_templates(
        VentilationStandard.ASHRAE_62_1_2019.OFFICE_BUILDINGS_OFFICE_SPACE,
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


def test_floor_plan_has_space_type_list_mode():
    import re

    model = _model()
    html = render_floor_plan(model.raw)._repr_html_()
    # Spaces | Space Types toggle + a separate type list.
    assert "fp-listmode" in html
    assert ">Space Types<" in html
    assert 'class="fp-typelist' in html

    # One row per distinct space type, selecting all its spaces on click.
    distinct_types = {sp.space_type for sp in extract_floor_plan(model.raw).spaces}
    rendered = re.findall(r'fp-trow" data-type="([^"]+)"', html)
    # Exclude the JS builder's template literal (data-type="' + attr(t) + '").
    rendered = [r for r in rendered if "+" not in r]
    assert len(rendered) == len(distinct_types)
    assert "function toggleType" in html      # type row -> select its spaces
    # The list also rebuilds live from the space data (reflects panel edits).
    assert "function buildTypeList" in html


def test_bulk_outdoor_air_assignment_applies_to_spaces():
    model = _model()
    model.load_ventilation_templates(
        VentilationStandard.ASHRAE_62_1_2019.OFFICE_BUILDINGS_OFFICE_SPACE,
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
