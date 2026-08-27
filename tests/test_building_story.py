import os

import osmosis as osmo


def _load_model():
    base = os.path.dirname(__file__)
    path = os.path.join(base, "data", "Model.osm")
    return osmo.Model.load(path)


def _exterior_surfaces(story):
    return [
        surface
        for space in story.spaces
        for surface in space.raw.surfaces()
        if surface.outsideBoundaryCondition() == "Outdoors"
    ]


def test_make_underground_converts_exterior_surfaces_to_ground():
    model = _load_model()
    story = model.spaces[0].story
    assert isinstance(story, osmo.BuildingStory)

    exterior_before = _exterior_surfaces(story)
    assert exterior_before, "test model should have exterior surfaces on this story"

    converted = story.make_underground()

    assert len(converted) == len(exterior_before)
    assert _exterior_surfaces(story) == []
    for surface in converted:
        assert surface.raw.outsideBoundaryCondition() == "Ground"
        assert surface.raw.sunExposure() == "NoSun"
        assert surface.raw.windExposure() == "NoWind"
        assert list(surface.raw.subSurfaces()) == []


def test_make_underground_leaves_interior_surfaces_alone():
    model = _load_model()
    story = model.spaces[0].story

    interior_before = {
        surface.nameString()
        for space in story.spaces
        for surface in space.raw.surfaces()
        if surface.outsideBoundaryCondition() == "Surface"
    }

    story.make_underground()

    interior_after = {
        surface.nameString()
        for space in story.spaces
        for surface in space.raw.surfaces()
        if surface.outsideBoundaryCondition() == "Surface"
    }
    assert interior_after == interior_before


def test_make_underground_is_idempotent():
    model = _load_model()
    story = model.spaces[0].story

    story.make_underground()
    assert story.make_underground() == []
