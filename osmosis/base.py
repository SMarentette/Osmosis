"""Base wrapper for all OpenStudio model objects"""

from __future__ import annotations
import inspect
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from .space import Space
    from .space_type import SpaceType
    from .thermal_zone import ThermalZone
    from .plant_loop import PlantLoop
    from .air_loop import AirLoopHVAC
    from .schedule_ruleset import ScheduleRuleset
    from .building_story import BuildingStory
    from .planar_surface import PlanarSurface

_T = TypeVar("_T", bound="OsmObject")


class _CastDescriptor:
    """Dual-mode cast: supports both ``obj.cast(Space)`` and ``Space.cast(obj)``.

    Instance form: ``obj.cast(Space)`` — returns *obj* typed as ``Space``;
    raises ``TypeError`` when the types don't match.

    Class form: ``Space.cast(obj)`` — Optional-aware; returns ``None`` when
    *obj* is ``None``, otherwise returns *obj* typed as ``Space``.
    """

    def __get__(self, obj: "OsmObject | None", objtype: type | None = None):
        if obj is None:
            # Accessed on the class: Space.cast(target)
            cls = objtype

            def class_cast(target: "OsmObject | None"):
                if target is None:
                    return None
                if not isinstance(target, cls):
                    raise TypeError(
                        f"{type(target).__name__!r} is not a {cls.__name__!r}"
                    )
                return target

            return class_cast
        else:
            # Accessed on an instance: obj.cast(Space)
            instance = obj

            def instance_cast(cls: type):
                if not isinstance(instance, cls):
                    raise TypeError(
                        f"{type(instance).__name__!r} is not a {cls.__name__!r}"
                    )
                return instance

            return instance_cast


class NameString(str):
    """String value that also supports SDK-style name() calls."""

    def __call__(self) -> str:
        return str(self)


class OsmObject:
    """
    Base class providing Pythonic access to OpenStudio SDK objects.

    This class wraps OpenStudio SDK objects and provides:
    - Automatic getter/setter mapping (no .get() or setName() needed)
    - Optional value unwrapping
    - Clean repr for debugging
    - Jupyter notebook HTML display support
    """
    __slots__ = ("_os_obj",)
    # Per-SDK-type maps from a normalized name (lowercased, no underscores) to
    # the actual method name on the object. Built once per type from dir().
    _getter_maps: dict[type, dict[str, str]] = {}
    _setter_maps: dict[type, dict[str, str]] = {}
    _autosize_maps: dict[type, dict[str, str]] = {}
    # Per-SDK-type map from a method name to whether calling it needs arguments.
    _arg_required_maps: dict[type, dict[str, bool]] = {}

    if TYPE_CHECKING:
        # Wrapper-class references attached in osmosis/__init__.py so readable
        # type tokens like ``OsmObject.Space`` resolve for type checkers, e.g.
        # ``model.collect_by_name(OsmObject.Space, [...])``.
        Space: type[Space]
        SpaceType: type[SpaceType]
        ThermalZone: type[ThermalZone]
        PlantLoop: type[PlantLoop]
        AirLoopHVAC: type[AirLoopHVAC]
        ScheduleRuleset: type[ScheduleRuleset]
        BuildingStory: type[BuildingStory]
        PlanarSurface: type[PlanarSurface]

    def __init__(self, os_obj: Any):
        """
        Initialize with an OpenStudio SDK object.

        Args:
            os_obj: The underlying OpenStudio SDK object
        """
        object.__setattr__(self, "_os_obj", os_obj)

    @classmethod
    def unwrap(cls, obj):
        """Return the raw SDK object from either a wrapped or raw input."""
        if isinstance(obj, cls):
            return obj._os_obj
        return obj

    @property
    def raw(self) -> Any:
        """Return the underlying SWIG object"""
        return self._os_obj

    cast = _CastDescriptor()

    if TYPE_CHECKING:
        # Expose typed overloads for type checkers.
        # Instance form: obj.cast(Space) → Space
        # Class form:    Space.cast(obj) → Space | None  (Optional-aware)
        def cast(self, cls: "type[_T]") -> "_T": ...  # type: ignore[misc]

    def add_to_node(self, node) -> "OsmObject":
        """Connect this component to a loop node. Returns self for chaining."""
        self._os_obj.addToNode(OsmObject.unwrap(node))
        return self

    def add_to_thermal_zone(self, zone) -> "OsmObject":
        """Add this component to a thermal zone. Returns self for chaining."""
        if not hasattr(self._os_obj, "addToThermalZone"):
            raise AttributeError(f"Cannot add '{type(self).__name__}' to a thermal zone")
        self._os_obj.addToThermalZone(OsmObject.unwrap(zone))
        return self

    def add_generator(self, *generators) -> "OsmObject":
        """Add one or more generators to this object. Returns self for chaining.

        Wraps the SDK's ``addGenerator`` (e.g. on
        ``ElectricLoadCenterDistribution``). Each generator may be a wrapped
        Osmosis object or a raw SDK object.
        """
        if not hasattr(self._os_obj, "addGenerator"):
            raise AttributeError(
                f"Cannot add a generator to '{type(self).__name__}'"
            )
        for generator in generators:
            if not self._os_obj.addGenerator(OsmObject.unwrap(generator)):
                raise ValueError(
                    f"OpenStudio rejected adding the generator to "
                    f"'{type(self).__name__}'."
                )
        return self

    @property
    def is_zone_hvac_component(self) -> bool:
        """True when this object is any ZoneHVAC equipment type.

        Uses the SDK's ``to_ZoneHVACComponent`` cast, so it recognizes every
        zone HVAC type — not only those with a registered custom wrapper.
        """
        cast = getattr(self._os_obj, "to_ZoneHVACComponent", None)
        if cast is None:
            return False
        try:
            return cast().is_initialized()
        except Exception:
            return False

    @property
    def inlet_node(self) -> "OsmObject | None":
        """Wrapped inlet node, or None when this object has not been connected."""
        return self._first_node(
            "inletModelObject",
            "airInletModelObject",
            "waterInletModelObject",
            "inletNode",
        )

    @property
    def outlet_node(self) -> "OsmObject | None":
        """Wrapped outlet node, or None when this object has not been connected."""
        return self._first_node(
            "outletModelObject",
            "airOutletModelObject",
            "waterOutletModelObject",
            "outletNode",
        )

    @property
    def air_inlet_node(self) -> "OsmObject | None":
        """Wrapped air inlet node, or None when no air inlet node exists yet."""
        return self._first_node("airInletModelObject")

    @property
    def air_outlet_node(self) -> "OsmObject | None":
        """Wrapped air outlet node, or None when no air outlet node exists yet."""
        return self._first_node("airOutletModelObject")

    @property
    def water_inlet_node(self) -> "OsmObject | None":
        """Wrapped water inlet node, or None when no water inlet node exists yet."""
        return self._first_node("waterInletModelObject")

    @property
    def water_outlet_node(self) -> "OsmObject | None":
        """Wrapped water outlet node, or None when no water outlet node exists yet."""
        return self._first_node("waterOutletModelObject")

    @property
    def name(self) -> str | None:
        """Typed access to an object's name when the SDK object exposes one."""
        if not hasattr(self._os_obj, "name"):
            return None

        result = self._unwrap(self._os_obj.name())
        if result is None:
            return None

        value = str(result).strip()
        return NameString(value) if value else None

    @name.setter
    def name(self, value: str) -> None:
        if not hasattr(self._os_obj, "setName"):
            raise AttributeError(f"Cannot set 'name' on '{type(self).__name__}'")

        self._os_obj.setName(value)

    @property
    def handle(self) -> str | None:
        """Typed access to an object's OpenStudio handle."""
        if not hasattr(self._os_obj, "handle"):
            return None

        value = str(self._os_obj.handle()).strip()
        if not value:
            return None

        return value.strip("{}").lower() or None

    @property
    def additional_properties(self):
        """Access additional properties for custom key-value storage"""
        from .registry import wrap
        return wrap(self._os_obj.additionalProperties())

    def remove(self) -> Any:
        """Remove this object from the OpenStudio model."""
        if not hasattr(self._os_obj, "remove"):
            raise AttributeError(f"Cannot remove '{type(self).__name__}'")

        return self._os_obj.remove()

    def autosize_all(self) -> int:
        """Set every autosizable field on this object to Autosize.

        Calls each ``autosizeX()`` method the SDK object exposes (capacities,
        flow rates, etc.). Returns the number of fields switched to autosize.
        """
        _, _, autosizers = OsmObject._method_maps(self._os_obj)
        count = 0
        for method_name in set(autosizers.values()):
            try:
                getattr(self._os_obj, method_name)()
                count += 1
            except Exception:
                continue
        return count

    def clone(self, model) -> "OsmObject | None":
        """Clone this object into *model* and return the wrapped copy.

        Args:
            model: The target model (an Osmosis ``Model`` or a raw SDK Model).

        Returns:
            The cloned object, wrapped as its concrete Osmosis type, or ``None``
            when the SDK does not produce a usable copy.
        """
        from .registry import wrap

        cloned = self._os_obj.clone(OsmObject.unwrap(model))
        return wrap(cloned)

    def __getattr__(self, name: str) -> Any:
        """
        Map attribute access to SDK getter methods.

        Rather than predicting the SDK's spelling from the snake_case name,
        both sides are normalized (lowercased, underscores removed) and matched
        against the methods that actually exist on the object. This sidesteps
        OpenStudio's IDD-derived capitalization quirks (e.g. connector words
        like "of"/"to"/"at" kept lowercase: setFractionofInputConvertedto...).
        """
        if name.startswith("_"):
            raise AttributeError(f"'{type(self).__name__}' "
                                 f"has no attribute '{name}'")

        getters, _, _ = OsmObject._method_maps(self._os_obj)
        method_name = getters.get(self._normalize(name))
        if method_name is not None:
            member = getattr(self._os_obj, method_name)
            # A getter that still needs arguments (model.surface ->
            # Model.getSurface(handle)) is not a value accessor: hand back the
            # bound method so the caller can pass them, rather than calling it
            # here and raising a confusing TypeError.
            if callable(member) and self._requires_positional_args(
                self._os_obj, method_name
            ):
                return member
            result = self._call_or_value(member)
            return self._unwrap(result, name)

        if name.endswith("s"):
            singular = name[:-1]
            singular_method = getters.get(self._normalize(singular))
            if singular_method is not None and self._requires_positional_args(
                self._os_obj, singular_method
            ):
                raise AttributeError(f"'{type(self).__name__}' "
                                     f"has no attribute '{name}'")
            singular_result = self.__getattr__(singular)
            if singular_result is None:
                return []
            if isinstance(singular_result, list):
                return singular_result
            return [singular_result]

        raise AttributeError(f"'{type(self).__name__}' "
                             f"has no attribute '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        """
        Map attribute setting to SDK setter methods.

        Maps: space.x_y = value -> space._os_obj.setXY(value), matched by
        normalizing both the attribute name and the object's real setter names
        (see __getattr__ for why prediction is avoided). The string "autosize"
        routes to an autosizeX() method when one exists.

        Most OpenStudio setters return a bool rather than raising, so a
        rejected value (out-of-range choice, incompatible ScheduleTypeLimits,
        wrong object type) would otherwise leave the field silently unchanged.
        A ``False`` return is raised as a ValueError instead.
        """
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return

        descriptor = getattr(type(self), name, None)
        if descriptor is not None and hasattr(descriptor, "__set__"):
            descriptor.__set__(self, value)
            return

        if isinstance(value, OsmObject):
            value = value.raw

        _, setters, autosizers = OsmObject._method_maps(self._os_obj)
        target = self._normalize(name)

        if (
            isinstance(value, str)
            and value.lower() == "autosize"
            and target in autosizers
        ):
            getattr(self._os_obj, autosizers[target])()
            return

        setter_name = setters.get(target)
        if setter_name is not None:
            result = getattr(self._os_obj, setter_name)(value)
            # Setters that return void give None; only an explicit False is a
            # rejection. Anything else (bool True, an object) is a success.
            if result is False:
                raise ValueError(self._setter_rejected_message(name, setter_name, value))
            return

        raise AttributeError(f"Cannot set '{name}' on '{type(self).__name__}'")

    def _setter_rejected_message(self, name: str, setter_name: str, value: Any) -> str:
        """Explain a setter that returned False, with the likeliest cause."""
        try:
            owner = f"'{self._os_obj.nameString()}'"
        except Exception:
            owner = f"a {type(self).__name__}"

        # value has already been unwrapped to the raw SDK object; a bare SWIG
        # repr is unreadable, so show "<IddType 'name'>" for model objects.
        shown = repr(value)
        if hasattr(value, "iddObjectType"):
            try:
                shown = f"<{value.iddObjectType().valueName()} '{value.nameString()}'>"
            except Exception:
                shown = f"<{type(value).__name__}>"

        hint = ""
        to_schedule = getattr(value, "to_Schedule", None)
        if to_schedule is not None:
            hint = (
                " The most common cause for a schedule field is incompatible "
                "ScheduleTypeLimits — check the schedule's unit_type, "
                "lower_limit_value and upper_limit_value against what this "
                "field expects."
            )
        elif isinstance(value, str):
            choices = getattr(self._os_obj, f"{setter_name[3].lower()}{setter_name[4:]}Values", None)
            if callable(choices):
                try:
                    hint = f" Valid choices: {', '.join(choices())}."
                except Exception:
                    hint = ""

        return (
            f"OpenStudio rejected {name}={shown} on {type(self).__name__} "
            f"{owner} (via {setter_name}); the field is unchanged.{hint}"
        )

    @staticmethod
    def _unwrap(result: Any, attr_name: str | None = None) -> Any:
        """
        Handle SWIG Optional<T> types.

        OpenStudio uses boost::optional which SWIG wraps with:
        - .is_initialized() - check if value exists
        - .get() - get the actual value

        Returns None if not initialized, otherwise the unwrapped value.
        """
        optional_result = OsmObject._optional_value(result)
        if optional_result is None:
            return None
        result = optional_result
        return OsmObject._wrap_sdk_result(result, attr_name)

    @staticmethod
    def _normalize(name: str) -> str:
        """Casing/underscore-insensitive key used to match method names."""
        return name.replace("_", "").lower()

    @classmethod
    def _method_maps(
        cls, os_obj: Any
    ) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """
        Build (and cache) normalized name -> real method name maps for an object.

        Three maps are returned: getters, setters (setX), and autosizers
        (autosizeX). Keys are normalized with ``_normalize`` so a snake_case
        attribute can be matched without reconstructing the SDK's exact casing.
        Maps are built from ``dir(os_obj)`` and cached per concrete type.
        """
        os_type = type(os_obj)
        getters = cls._getter_maps.get(os_type)
        if getters is not None:
            return getters, cls._setter_maps[os_type], cls._autosize_maps[os_type]

        getters = {}
        setters = {}
        autosizers = {}
        for attr in dir(os_obj):
            if attr.startswith("_"):
                continue
            if attr.startswith("set") and len(attr) > 3 and attr[3].isupper():
                setters.setdefault(attr[3:].lower(), attr)
                continue
            if attr.startswith("autosize") and len(attr) > 8 and attr[8].isupper():
                autosizers.setdefault(attr[8:].lower(), attr)
                continue
            # Direct getter (e.g. spaces(), name()); registered first so a
            # "get"-prefixed variant below can take precedence when both exist.
            getters.setdefault(attr.lower(), attr)
            if attr.startswith("get") and len(attr) > 3 and attr[3].isupper():
                key = attr[3:].lower()
                existing = getters.get(key)
                # Prefer the "get"-prefixed accessor (the historical default),
                # but never let an arg-requiring getX() shadow a no-arg field
                # accessor like flowperExteriorSurfaceArea() — that variant is
                # the one attribute access can actually call.
                if (
                    existing is None
                    or not cls._requires_positional_args(os_obj, attr)
                    or cls._requires_positional_args(os_obj, existing)
                ):
                    getters[key] = attr

        cls._getter_maps[os_type] = getters
        cls._setter_maps[os_type] = setters
        cls._autosize_maps[os_type] = autosizers
        return getters, setters, autosizers

    @staticmethod
    def _requires_positional_args(os_obj: Any, attr_name: str) -> bool:
        """True when calling os_obj.attr_name() needs positional arguments.

        Distinguishes a no-arg IDD field accessor (flowperExteriorSurfaceArea())
        from a same-named computed method that takes arguments
        (getFlowPerExteriorSurfaceArea(floorArea, ...)). Falls back to False
        when the signature can't be introspected, preserving prior behavior.
        Answers are cached per SDK type: attribute access consults this on
        every hit, and signature introspection is far too slow for that.
        """
        cache = OsmObject._arg_required_maps.setdefault(type(os_obj), {})
        cached = cache.get(attr_name)
        if cached is not None:
            return cached

        member = getattr(os_obj, attr_name, None)
        if not callable(member):
            required = False
        else:
            try:
                parameters = inspect.signature(member).parameters.values()
            except (ValueError, TypeError):
                required = False
            else:
                required = any(
                    p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
                    and p.default is p.empty
                    for p in parameters
                )

        cache[attr_name] = required
        return required

    @staticmethod
    def _call_or_value(member: Any) -> Any:
        if callable(member):
            return member()
        return member

    @staticmethod
    def _wrap_sdk_result(result: Any, attr_name: str | None = None) -> Any:
        """Wrap OpenStudio SDK objects while leaving Python scalars intact."""
        if isinstance(result, OsmObject):
            return result

        if isinstance(result, (list, tuple)):
            items = [OsmObject._wrap_sdk_result(item) for item in result]
            if attr_name and not OsmObject._is_plural_attribute(attr_name):
                if not items:
                    return None
                return items[0]
            return items

        module_name = getattr(type(result), "__module__", "")
        if module_name.startswith("openstudio."):
            # Some SDK accessors return a SWIG container (e.g.
            # WaterUseEquipmentVector) rather than a Python tuple. A "*Vector"
            # is unambiguously a collection, so wrap each element into a list
            # instead of treating the whole vector as one opaque object.
            if type(result).__name__.endswith("Vector"):
                return [OsmObject._wrap_sdk_result(item) for item in result]
            from .registry import wrap
            return wrap(result)

        return result

    def _first_node(self, *method_names: str) -> "OsmObject | None":
        for method_name in method_names:
            method = getattr(self._os_obj, method_name, None)
            if method is None:
                continue

            try:
                node = self._node_from_model_object(method())
            except Exception:
                continue

            if node is not None:
                return node

        return None

    @staticmethod
    def _node_from_model_object(model_object: Any) -> "OsmObject | None":
        model_object = OsmObject._optional_value(model_object)
        if model_object is None:
            return None

        to_node = getattr(model_object, "to_Node", None)
        if to_node is not None:
            try:
                node = OsmObject._optional_value(to_node())
            except Exception:
                return None
            if node is None:
                return None
            return OsmObject._wrap_sdk_result(node)

        if type(model_object).__name__ == "Node":
            return OsmObject._wrap_sdk_result(model_object)

        return None

    @staticmethod
    def _optional_value(value: Any) -> Any:
        if value is None:
            return None

        if hasattr(value, "empty"):
            try:
                if value.empty():
                    return None
                return value.get()
            except Exception:
                return value

        if hasattr(value, "is_initialized"):
            try:
                if value.is_initialized():
                    return value.get()
                return None
            except Exception:
                return value

        return value

    @staticmethod
    def _is_plural_attribute(name: str) -> bool:
        """Best-effort check for whether an attribute name expects a collection."""
        return name.endswith("s")

    def __repr__(self) -> str:
        """
        Clean representation showing the object
        type and name if available
        """
        try:
            name = self.name
            return f"{type(self).__name__}(name={name!r})"
        except AttributeError:
            return f"{type(self).__name__}()"

    def _repr_html_(self) -> str:
        """Jupyter notebook display support"""
        try:
            name = self.name
            return f"<strong>{type(self).__name__}:</strong> {name}"
        except AttributeError:
            return f"<strong>{type(self).__name__}</strong>"
