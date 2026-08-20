import pytest

import osmosis as osmo


def _model_with_coil():
    model = osmo.Model.new()
    coil = model.coil_heating_electric.create(name="Reheat Coil", nominal_capacity=2000.0)
    return model, coil


@pytest.mark.parametrize(
    "snake_name",
    [
        "air_terminal_single_duct_vav_reheat",
        "air_terminal_single_duct_constant_volume_reheat",
        "air_terminal_single_duct_vav_heat_and_cool_reheat",
    ],
)
def test_reheat_terminals_take_the_coil_their_constructor_requires(snake_name):
    # These SDK constructors are (Model, Schedule, coil) or (Model, coil) — the
    # generic manager can't assemble either from a plain Model.
    model, coil = _model_with_coil()

    terminal = getattr(model, snake_name).create(name="Terminal", reheat_coil=coil)

    assert terminal.name == "Terminal"
    assert terminal.reheat_coil.handle == coil.handle


def test_reheat_terminal_defaults_to_a_hot_water_coil():
    model = osmo.Model.new()

    terminal = model.air_terminal_single_duct_constant_volume_reheat.create(name="T")

    assert type(terminal.reheat_coil).__name__ == "CoilHeatingWater"
    assert terminal.reheat_coil.name == "T Reheat Coil"


def test_reheat_terminal_accepts_an_availability_schedule():
    model, coil = _model_with_coil()
    schedule = model.create_ruleset_schedule("Occupied Fan", default_value=1.0)

    terminal = model.air_terminal_single_duct_constant_volume_reheat.create(
        name="T", reheat_coil=coil, availability_schedule=schedule
    )

    assert terminal.raw.availabilitySchedule().handle() == schedule.raw.handle()
