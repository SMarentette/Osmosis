from osmosis.base import OsmObject


class FakeOptional:
    def __init__(self, value):
        self._value = value

    def is_initialized(self):
        return self._value is not None

    def get(self):
        return self._value


class FakeSchedule:
    pass


FakeSchedule.__module__ = "openstudio.fake"


class FakeThermostat:
    def getHeatingSchedule(self):
        return FakeOptional(FakeSchedule())


def test_snake_case_can_resolve_get_camel_case_methods():
    thermostat = OsmObject(FakeThermostat())

    heating_schedule = thermostat.heating_schedule

    assert isinstance(heating_schedule, OsmObject)


class FakeLowercaseConnector:
    def accountforDedicatedOutdoorAirSystem(self):
        return True

    def setAccountforDedicatedOutdoorAirSystem(self, value):
        self.value = value


def test_snake_case_preserves_lowercase_for_connector_word():
    obj = OsmObject(FakeLowercaseConnector())

    assert obj.account_for_dedicated_outdoor_air_system is True

    obj.account_for_dedicated_outdoor_air_system = False

    assert obj.raw.value is False


class FakeModelObject:
    def __init__(self, n):
        self._n = n


FakeModelObject.__module__ = "openstudio.openstudiomodelhvac"


class FakeEquipmentVector:
    """Stand-in for a SWIG ``*Vector`` return: iterable but not a list/tuple."""

    def __init__(self, items):
        self._items = list(items)

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)


FakeEquipmentVector.__module__ = "openstudio.openstudiomodelhvac"


class FakeSpaceLikeLoads:
    def waterUseEquipment(self):
        return FakeEquipmentVector([FakeModelObject("a"), FakeModelObject("b")])


def test_sdk_vector_return_is_wrapped_as_list():
    # A SWIG "*Vector" accessor returns a wrapped list, not one opaque object.
    obj = OsmObject(FakeSpaceLikeLoads())

    loads = obj.water_use_equipment

    assert isinstance(loads, list)
    assert len(loads) == 2
    assert all(isinstance(item, OsmObject) for item in loads)


class FakeLowercaseAtConnector:
    def setpointatOutdoorLowTemperature(self):
        return 28

    def setSetpointatOutdoorLowTemperature(self, value):
        self.value = value


def test_snake_case_preserves_lowercase_at_connector_word():
    obj = OsmObject(FakeLowercaseAtConnector())

    assert obj.setpoint_at_outdoor_low_temperature == 28

    obj.setpoint_at_outdoor_low_temperature = 12

    assert obj.raw.value == 12


class FakeLowercaseInConnector:
    def allOutdoorAirinCooling(self):
        return False

    def setAllOutdoorAirinCooling(self, value):
        self.value = value


def test_snake_case_can_fall_back_to_lowercase_in_connector_word():
    obj = OsmObject(FakeLowercaseInConnector())

    assert obj.all_outdoor_air_in_cooling is False

    obj.all_outdoor_air_in_cooling = True

    assert obj.raw.value is True


class FakeMultiConnector:
    # Mirrors a real OpenStudio field: "Fraction of Input Converted to Radiant
    # Energy" -> setFractionofInputConvertedtoRadiantEnergy (connector words
    # "of"/"to" stay lowercase, with no clean rule to derive that).
    def fractionofInputConvertedtoRadiantEnergy(self):
        return 0.3

    def setFractionofInputConvertedtoRadiantEnergy(self, value):
        self.value = value


def test_resolves_multiple_lowercase_connector_words():
    obj = OsmObject(FakeMultiConnector())

    assert obj.fraction_of_input_converted_to_radiant_energy == 0.3

    obj.fraction_of_input_converted_to_radiant_energy = 0.6

    assert obj.raw.value == 0.6


class FakeAutosizable:
    def setMaximumAirFlowRate(self, value):
        self.value = value

    def autosizeMaximumAirFlowRate(self):
        self.value = "autosized"


def test_autosize_string_routes_to_autosizer():
    obj = OsmObject(FakeAutosizable())

    obj.maximum_air_flow_rate = "autosize"

    assert obj.raw.value == "autosized"


class FakeRemovable:
    def __init__(self):
        self.removed = False

    def remove(self):
        self.removed = True
        return ("removed",)


def test_remove_is_callable_wrapper_method():
    raw = FakeRemovable()
    obj = OsmObject(raw)

    result = obj.remove()

    assert raw.removed is True
    assert result == ("removed",)


class FakeLookup:
    """Mirrors Model, whose getSurface(handle) needs an argument."""

    def getSurface(self, t_handle):
        return f"surface {t_handle}"

    def getSurfaces(self):
        return []


def test_arg_requiring_getter_is_returned_uncalled():
    obj = OsmObject(FakeLookup())

    assert obj.surface("h1") == "surface h1"


def test_arg_requiring_getter_does_not_answer_the_plural_fallback():
    class OnlySingular:
        def getZone(self, t_handle):
            return t_handle

    obj = OsmObject(OnlySingular())

    try:
        obj.zones
    except AttributeError as exc:
        assert "zones" in str(exc)
    else:
        raise AssertionError("Expected AttributeError")


class FakeRejectingSetter:
    """An SDK object whose setters report failure by returning False."""

    def __init__(self):
        self.applied = {}

    def nameString(self):
        return "Rejector"

    def setGoodField(self, value):
        self.applied["good"] = value
        return True

    def setVoidField(self, value):
        self.applied["void"] = value  # returns None, like a void SDK setter

    def setBadField(self, value):
        return False

    def setChoiceField(self, value):
        return False

    def choiceFieldValues(self):
        return ["Constant", "Scheduled"]


def test_setter_returning_false_raises_instead_of_silently_no_opping():
    obj = OsmObject(FakeRejectingSetter())

    try:
        obj.bad_field = 1.0
    except ValueError as exc:
        assert "bad_field" in str(exc)
        assert "unchanged" in str(exc)
    else:
        raise AssertionError("Expected ValueError for a rejected setter")


def test_rejected_choice_setter_lists_the_valid_choices():
    obj = OsmObject(FakeRejectingSetter())

    try:
        obj.choice_field = "NotAThing"
    except ValueError as exc:
        assert "Constant, Scheduled" in str(exc)
    else:
        raise AssertionError("Expected ValueError for a rejected choice")


def test_successful_and_void_setters_still_apply():
    raw = FakeRejectingSetter()
    obj = OsmObject(raw)

    obj.good_field = 2.0
    obj.void_field = 3.0

    assert raw.applied == {"good": 2.0, "void": 3.0}
