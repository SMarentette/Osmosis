import os

import osmosis as osmo
from osmosis.floor_plan import _DHW_FEATURE, render_floor_plan
from osmosis.standards.enums import SpaceTemplateStandards as S

# A NECB program type that carries a service-hot-water value (W/person).
_DHW_TEMPLATE = S.NECB_2020.AUDIENCE_SEATING_AREA_PERMANENT_AUDITORIUM
_DHW_VALUE = 30.0


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_assigning_space_type_in_gui_writes_dhw_to_space():
    m = _model()
    m.load_space_templates(templates=_DHW_TEMPLATE, name="DHW Type")
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]

    fp._apply_set_space_type({"cid": sp.cid, "value": "DHW Type"})

    feat = sp.raw.additionalProperties().getFeatureAsDouble(_DHW_FEATURE)
    assert feat.is_initialized()
    assert feat.get() == _DHW_VALUE


def test_space_dhw_w_per_person_resolves_from_own_property():
    m = _model()
    m.load_space_templates(templates=_DHW_TEMPLATE, name="DHW Type")
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]
    fp._apply_set_space_type({"cid": sp.cid, "value": "DHW Type"})

    wrapped = next(s for s in m.spaces if s.name == sp.raw.nameString())
    assert wrapped.dhw_w_per_person == _DHW_VALUE


def test_space_dhw_falls_back_to_space_type():
    # No GUI assignment: a space whose SpaceType carries DHW still resolves it.
    m = _model()
    st = m.load_space_templates(templates=_DHW_TEMPLATE, name="DHW Type")
    space = m.spaces[0]
    space.space_type = st                      # plain assignment, no GUI mirror

    assert _DHW_FEATURE not in space.additional_properties   # nothing on the space
    assert space.dhw_w_per_person == _DHW_VALUE              # resolved via type


def test_dhw_property_hidden_from_floor_plan_gui():
    m = _model()
    m.load_space_templates(templates=_DHW_TEMPLATE, name="DHW Type")
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]
    fp._apply_set_space_type({"cid": sp.cid, "value": "DHW Type"})

    payload = fp._build_payload()
    assert _DHW_FEATURE not in fp.model.additional_prop_names
    assert all(
        _DHW_FEATURE not in info.get("additional_props", {})
        for info in payload["info"].values()
    )


def test_clearing_space_type_clears_dhw():
    m = _model()
    m.load_space_templates(templates=_DHW_TEMPLATE, name="DHW Type")
    fp = render_floor_plan(m.raw)
    sp = fp.model.spaces[0]
    fp._apply_set_space_type({"cid": sp.cid, "value": "DHW Type"})

    fp._apply_set_space_type({"cid": sp.cid, "value": ""})

    assert not sp.raw.additionalProperties().getFeatureAsDouble(
        _DHW_FEATURE
    ).is_initialized()
    wrapped = next(s for s in m.spaces if s.name == sp.raw.nameString())
    assert wrapped.dhw_w_per_person is None
