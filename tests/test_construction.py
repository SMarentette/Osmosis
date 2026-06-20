import os

import osmosis as osmo
from osmosis import Construction


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_add_opaque_construction_single_massless_layer():
    m = _model()
    c = m.add_opaque_construction("QECB Wall U-0.278", thermal_resistance=3.6)
    assert isinstance(c, Construction)
    assert str(c.name) == "QECB Wall U-0.278"
    layers = c.layers
    assert len(layers) == 1
    # MasslessOpaqueMaterial -> OS:Material:NoMass; identify by its R-only field.
    assert layers[0].thermal_resistance == 3.6


def test_add_glazing_construction_single_simple_glazing_layer():
    m = _model()
    c = m.add_glazing_construction("QECB Window U-2.0", u_factor=2.0, shgc=0.4)
    layers = c.layers
    assert len(layers) == 1
    assert layers[0].u_factor == 2.0
    assert layers[0].solar_heat_gain_coefficient == 0.4


def test_assign_to_sets_construction_on_surface():
    m = _model()
    surface = next(
        s for s in m.surfaces
        if s.surface_type == "Wall" and s.outside_boundary_condition == "Outdoors"
    )
    c = m.add_opaque_construction("QECB Wall", thermal_resistance=3.6)
    assert c.assign_to(surface) is True
    assert str(surface.construction.name) == "QECB Wall"


def test_climate_zone_values_returns_list():
    m = _model()
    values = m.climate_zone_values()
    assert isinstance(values, list)
