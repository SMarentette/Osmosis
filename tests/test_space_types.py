import os

import osmosis as osmo


def test_space_type_copies_from_another_model(tmp_path):
    source = osmo.Model.new()
    template = source.add_space_type("Open Office")

    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    model = osmo.Model.load(path)
    space = model.spaces[0]
    space.space_type = model.add_space_type(template=template)

    assert space.space_type.name == "Open Office"

    out = tmp_path / "out.osm"
    model.save(out)
    reloaded = osmo.Model.load(out)
    assert reloaded.get_by_name("space_type", "Open Office") is not None
