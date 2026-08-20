import pytest

import osmosis as osmo
from osmosis.design_day import read_design_conditions

# Vancouver Intl AP, 2025 ASHRAE header (81 fields — more than OpenStudio's own
# EpwFile.designConditions() will parse, which is why osmosis reads it directly).
EPW_HEADER = (
    "LOCATION,Test.City,BC,CAN,Custom-718920,718920,49.19,-123.18,-8.0,4.3\n"
    "DESIGN CONDITIONS,1,2025 ASHRAE Handbook,,"
    "Heating,12,-5.2,-2.9,-12.8,1.2,-3.2,-9.0,1.8,-1.7,13.1,7.0,11.4,6.9,3.1,100,0.565,"
    "Cooling,7,7.8,25.2,18.7,23.8,18.1,22.6,17.5,19.6,23.8,18.7,22.9,18.0,21.9,3.7,290\n"
)


@pytest.fixture
def epw(tmp_path):
    path = tmp_path / "test.epw"
    path.write_text(EPW_HEADER, encoding="latin-1")
    return path


def test_read_design_conditions_anchors_on_the_block_keywords(epw):
    conditions = read_design_conditions(epw)

    assert conditions["heating"]["dry_bulb_99_6"] == pytest.approx(-5.2)
    assert conditions["heating"]["month"] == 12
    assert conditions["cooling"]["dry_bulb_0_4"] == pytest.approx(25.2)
    assert conditions["cooling"]["wet_bulb_0_4"] == pytest.approx(18.7)
    assert conditions["cooling"]["dry_bulb_range"] == pytest.approx(7.8)
    assert conditions["cooling"]["month"] == 7


def test_add_design_days_creates_the_ashrae_pair(epw):
    model = osmo.Model.new()

    days = model.add_design_days(epw)

    assert len(days) == 2
    heating, cooling = (day.raw for day in days)
    assert heating.dayType() == "WinterDesignDay"
    assert heating.maximumDryBulbTemperature() == pytest.approx(-5.2)
    # Heating design day is at saturation, and has no daily swing.
    assert heating.wetBulbOrDewPointAtMaximumDryBulb().get() == pytest.approx(-5.2)
    assert heating.dailyDryBulbTemperatureRange() == pytest.approx(0.0)
    assert cooling.dayType() == "SummerDesignDay"
    assert cooling.maximumDryBulbTemperature() == pytest.approx(25.2)
    assert cooling.wetBulbOrDewPointAtMaximumDryBulb().get() == pytest.approx(18.7)
    assert cooling.dailyDryBulbTemperatureRange() == pytest.approx(7.8)
    # 4.3 m elevation, so essentially sea-level pressure.
    assert cooling.barometricPressure() == pytest.approx(101273, abs=5)


def test_add_design_days_can_select_one_and_clear_existing(epw):
    model = osmo.Model.new()

    model.add_design_days(epw, cooling=False)
    model.add_design_days(epw, cooling=False)
    assert len(model.raw.getDesignDays()) == 2  # stacked duplicates

    model.add_design_days(epw, clear_existing=True)
    assert len(model.raw.getDesignDays()) == 2  # replaced by the heating/cooling pair


def test_add_design_days_falls_back_to_the_models_weather_file(epw):
    # Exercised against the resolver rather than a live model, because
    # set_weather_file needs a complete EPW and this fixture is header-only.
    from osmosis.design_day import _resolve_epw_path

    class FakeWeatherFile:
        path = epw

    class FakeModel:
        weather_file = FakeWeatherFile()

    assert _resolve_epw_path(FakeModel(), None) == epw


def test_add_design_days_without_a_weather_file_says_what_to_pass():
    model = osmo.Model.new()

    with pytest.raises(ValueError, match="no readable weather file"):
        model.add_design_days()


def test_add_design_days_rejects_an_epw_without_design_conditions(tmp_path):
    path = tmp_path / "bare.epw"
    path.write_text("LOCATION,Nowhere,,,,,0,0,0,0\n", encoding="latin-1")
    model = osmo.Model.new()

    with pytest.raises(ValueError, match="no DESIGN CONDITIONS header"):
        model.add_design_days(path)


def test_enable_sizing_calculations_sets_all_three_switches():
    model = osmo.Model.new()
    control = model.raw.getSimulationControl()
    control.setDoZoneSizingCalculation(False)
    control.setDoSystemSizingCalculation(False)
    control.setDoPlantSizingCalculation(False)

    returned = model.enable_sizing_calculations()

    assert returned is model
    assert control.doZoneSizingCalculation()
    assert control.doSystemSizingCalculation()
    assert control.doPlantSizingCalculation()

    model.enable_sizing_calculations(plant=False)
    assert not control.doPlantSizingCalculation()
