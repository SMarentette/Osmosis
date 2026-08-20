"""
Model-scoped component manager — provides Django-objects-style access to
OpenStudio component types via model.<snake_case_type>.create(...).
"""
from __future__ import annotations
from typing import TYPE_CHECKING, Generic, Iterator, TypeVar

if TYPE_CHECKING:
    from .base import OsmObject

T = TypeVar("T", bound="OsmObject")


class ComponentManager(Generic[T]):
    """
    Lazily constructed manager attached to a Model for one SDK type.

    Usage
    -----
    coil  = model.coil_heating_electric.create(name="Backup Coil")
    coils = list(model.coil_heating_electric)   # all in model
    """

    def __init__(self, raw_model, os_cls, wrapper_cls):
        self._raw_model = raw_model
        self._os_cls = os_cls
        self._wrapper_cls = wrapper_cls

    def create(self, name: str | None = None, **kwargs) -> T:
        """
        Construct a new SDK object, optionally set its name and apply
        snake_case kwargs as SDK setters, and return it wrapped.

        Raises AttributeError if the SDK object lacks a matching setter.
        """
        from .base import OsmObject

        kwargs = dict(kwargs)
        raw = self._create_raw(name=name, kwargs=kwargs)

        try:
            if name is not None:
                raw.setName(name)

            # Match kwargs against the setters that actually exist on the SDK
            # object by normalizing both sides (lowercase, no underscores),
            # rather than predicting OpenStudio's IDD-derived capitalization.
            _, setters, autosizers = OsmObject._method_maps(raw)
            aliases = getattr(self._wrapper_cls, '_kwarg_aliases', {})
            for key, val in kwargs.items():
                # Accept wrapped Osmosis objects as setter values (e.g.
                # schedule=<ScheduleRuleset>, space=<Space>) by handing the SDK
                # the underlying raw object.
                val = OsmObject.unwrap(val)
                # Allow wrapper classes to hard-code the exact SDK setter name
                # for kwargs whose camelCase transform is ambiguous (e.g. POW, TIMES).
                if key in aliases:
                    setter = aliases[key]
                    if _is_autosize_value(val):
                        autosizer = 'autosize' + setter[3:]
                        if hasattr(raw, autosizer):
                            getattr(raw, autosizer)()
                            continue
                    getattr(raw, setter)(val)
                    continue
                norm = OsmObject._normalize(key)
                if _is_autosize_value(val) and norm in autosizers:
                    getattr(raw, autosizers[norm])()
                    continue
                setter = setters.get(norm)
                if setter is None:
                    raise AttributeError(
                        f"{self._os_cls.__name__} has no setter for kwarg '{key}'. "
                        f"Check the OpenStudio SDK docs for the correct method name."
                    )
                getattr(raw, setter)(val)
        except Exception:
            raw.remove()
            raise

        return self._wrapper_cls(raw)

    def all(self) -> list[T]:
        """Return all instances of this type in the model, wrapped."""
        return list(self)

    def get_by_name(self, name: str, *, case_sensitive: bool = True) -> T | None:
        """Return the first object with a matching name, or None."""
        for obj in self:
            obj_name = getattr(obj, "name", None)
            if _names_match(obj_name, name, case_sensitive=case_sensitive):
                return obj
        return None

    def require_by_name(self, name: str, *, case_sensitive: bool = True) -> T:
        """Return the named object, raising KeyError when it is missing."""
        obj = self.get_by_name(name, case_sensitive=case_sensitive)
        if obj is None:
            raise KeyError(f"{self._os_cls.__name__} named {name!r} was not found")
        return obj

    def __iter__(self) -> Iterator[T]:
        from .registry import wrap_collection

        getter_name = f"get{self._os_cls.__name__}s"
        getter = getattr(self._raw_model, getter_name, None)
        if getter is None:
            return
        yield from wrap_collection(getter())

    def __repr__(self) -> str:
        return f"<ComponentManager [{self._os_cls.__name__}]>"

    def _create_raw(self, name: str | None = None, kwargs: dict | None = None):
        from .base import OsmObject

        custom_create = getattr(self._wrapper_cls, "_create_raw_for_manager", None)
        if custom_create is not None:
            return custom_create(self._raw_model, name, kwargs if kwargs is not None else {})

        kwargs = kwargs if kwargs is not None else {}

        try:
            return self._os_cls(self._raw_model)
        except TypeError as original_error:
            tried: list[str] = []

            # (Model, <object>) is the common second constructor form: a Schedule for
            # most HVAC types, but also a Surface (SwimmingPoolIndoor), a Curve, a
            # tank. Try whatever objects the caller named — SWIG rejects one of the
            # wrong type anyway, and the always-on fallback below cannot stand in for
            # a field that wants something else, or a schedule with different type
            # limits (CoilWaterHeatingDesuperheater's Temperature setpoint, the
            # low-temp radiant coils' control temperature).
            for key in _model_object_kwarg_keys(kwargs):
                raw_arg = OsmObject.unwrap(kwargs[key])
                result = _try_construct(self._os_cls, self._raw_model, raw_arg)
                tried.append(f"{key}=")
                if result is not None:
                    # Leave the kwarg in place when the object has a matching
                    # setter, so a value meant for a different field than the
                    # constructor's still lands where the caller asked for it.
                    _, setters, _ = OsmObject._method_maps(result)
                    if OsmObject._normalize(key) not in setters:
                        kwargs.pop(key)
                    return result

            if hasattr(self._raw_model, "alwaysOnDiscreteSchedule"):
                tried.append("availability_schedule=Always On Discrete")
                result = _try_construct(
                    self._os_cls,
                    self._raw_model,
                    self._raw_model.alwaysOnDiscreteSchedule(),
                )
                if result is not None:
                    return result

            # Some SDK types (e.g. ElectricEquipment, Lights, People,
            # WaterUseEquipment) require a Definition object as their sole
            # constructor argument rather than a Model.  If the caller supplied a
            # 'definition' kwarg (or one ending in '_definition'), unwrap it and
            # try using it as the constructor argument.  Pop it from kwargs so the
            # create() loop won't redundantly call its setter.
            for key in list(kwargs.keys()):
                if key == "definition" or key.endswith("_definition"):
                    raw_defn = OsmObject.unwrap(kwargs[key])
                    tried.append(f"{key}=")
                    result = _try_construct(self._os_cls, raw_defn)
                    if result is not None:
                        kwargs.pop(key)
                        return result

            raise TypeError(
                f"{self._os_cls.__name__} could not be constructed from the "
                f"arguments given (tried: {', '.join(tried) or 'Model only'}). "
                "Pass the object the SDK constructor requires as a kwarg — usually a "
                "schedule (e.g. setpoint_temperature_schedule=..., whose type limits "
                "must match the field it fills), sometimes another model object such "
                "as a surface or a definition.\n\n"
                f"{original_error}"
            ) from original_error


def _is_autosize_value(value) -> bool:
    return isinstance(value, str) and value.lower() == "autosize"


def _names_match(candidate, expected: str, *, case_sensitive: bool = True) -> bool:
    if candidate is None:
        return False

    candidate = str(candidate)
    if case_sensitive:
        return candidate == expected
    return candidate.casefold() == expected.casefold()


def _model_object_kwarg_keys(kwargs: dict) -> list[str]:
    """Kwarg names holding a model object, ordered by how likely each is the arg.

    Schedules come first (``schedule``, then ``*_schedule``) because that is by far
    the most common constructor argument, then everything else in caller order.
    Only real SDK objects qualify — a ``*_schedule=None`` kwarg, used to leave a
    field defaulted, must never be handed to a constructor.
    """
    import openstudio

    from .base import OsmObject

    def rank(key: str) -> int:
        if key == "schedule":
            return 0
        return 1 if key.endswith("_schedule") else 2

    keys = [
        key
        for key, value in kwargs.items()
        if isinstance(OsmObject.unwrap(value), openstudio.model.ModelObject)
    ]
    keys.sort(key=rank)
    return keys


def _try_construct(os_cls, *args):
    """Call an SDK constructor, returning None when it rejects the arguments.

    OpenStudio checks constructor arguments in C++ and throws on a bad one, which
    SWIG surfaces as TypeError for a wrong overload but as SystemError (wrapping a
    RuntimeError) when the object itself refuses the value — e.g. a schedule whose
    type limits don't fit the field. Both mean "try the next candidate".
    """
    try:
        return os_cls(*args)
    except Exception:
        return None
