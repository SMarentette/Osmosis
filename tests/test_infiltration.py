import os

import osmosis as osmo
from osmosis import InfiltrationStandard


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_infiltration_standard_enum():
    names = [s.name for s in InfiltrationStandard]
    assert "NECB_2020" in names and "ASHRAE_62_2_2013" in names
    assert len(names) == 7
    assert InfiltrationStandard.NECB_2020.label == "NECB 2020"
    assert InfiltrationStandard.NECB_2020.flow_exponent == 0.197
    assert InfiltrationStandard.NECB_2020.include_roofs is True


def test_set_infiltration_standard_applies_to_every_space():
    model = _model()
    n_spaces = len(model.spaces)

    result = model.set_infiltration_standard(InfiltrationStandard.NECB_2020)

    assert result["standard"] == "NECB 2020"
    assert result["flow_exponent"] == 0.197
    # NECB 2020 includes roofs -> leakage applied per exterior surface area.
    assert result["include_roofs"] is True
    assert result["openstudio_method"] == "Flow/ExteriorSurfaceArea"
    # headline metrics present
    for key in ("IAWG", "I75", "S", "A"):
        assert key in result
    assert result["I75"]["lps_per_m2"] == 1.5
    assert result["I75"]["cfm_per_ft2"] > 0

    assert result["spaces_updated"] == n_spaces
    assert len(model.raw.getSpaceInfiltrationDesignFlowRates()) == n_spaces


def test_reapplying_standard_replaces_not_duplicates():
    model = _model()
    model.set_infiltration_standard(InfiltrationStandard.NECB_2020)
    first = len(model.raw.getSpaceInfiltrationDesignFlowRates())
    model.set_infiltration_standard(InfiltrationStandard.STEP_CODE_COV_V2)
    second = len(model.raw.getSpaceInfiltrationDesignFlowRates())
    assert first == second


def test_adjusted_only_standard_uses_fixed_rate():
    model = _model()
    result = model.set_infiltration_standard(InfiltrationStandard.STEP_CODE_COV_V2)
    # Step Code CoV V2 defines a fixed adjusted (IAWG) rate of 0.20 L/s.m2
    assert result["IAWG"]["lps_per_m2"] == 0.20


def test_include_roofs_override_changes_method():
    model = _model()
    result = model.set_infiltration_standard(
        InfiltrationStandard.STEP_CODE_COV_V2, include_roofs=True
    )
    assert result["include_roofs"] is True
    assert result["openstudio_method"] == "Flow/ExteriorSurfaceArea"
