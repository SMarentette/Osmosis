"""Central registry for OpenStudio object wrappers"""

import re

from .base import OsmObject

# Single registry: sdk_name wrapper class
# Custom wrappers (from @register_custom_wrapper) and auto-generated generics
# both live here. Custom wrappers are stored first and take priority.
_registry: dict[str, type] = {}

# sdk_name index, populated by @register_custom_wrapper
_snake_registry: dict[str, str] = {}

# IDD object name -> C++ class name, for the types whose names differ (e.g.
# ZoneHVACLowTemperatureRadiantVariableFlow -> ZoneHVACLowTempRadiantVarFlow).
# Populated by @register_custom_wrapper; used by _concrete to build the SWIG
# to_<Type>() cast, which is named after the C++ class, not the IDD name.
_idd_to_sdk: dict[str, str] = {}

_PASCAL_ACRONYMS = {
    "bipvt",
    "cop",
    "doas",
    "dx",
    "eer",
    "eir",
    "erv",
    "hvac",
    "iplv",
    "piu",
    "vav",
}


def _to_snake(name: str) -> str:
    """Convert CamelCase SDK class name to snake_case."""
    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', name)
    s = re.sub(r'([a-z\d])([A-Z])', r'\1_\2', s)
    return s.lower()


def _snake_to_sdk_name(snake: str) -> str:
    return "".join(
        w.upper() if w in _PASCAL_ACRONYMS else w.capitalize()
        for w in snake.split("_")
    )


def _idd_type_name(sdk_type_name: str) -> str | None:
    """Best-effort IDD ``valueDescription`` name for an SDK class, or None.

    OpenStudio's C++ class name can differ from the IDD object name it reports
    at runtime (e.g. ``ZoneHVACLowTempRadiantVarFlow`` ->
    ``ZoneHVACLowTemperatureRadiantVariableFlow``). ``wrap`` keys off the IDD
    name, so callers use this to reconcile the two.
    """
    try:
        import openstudio
        cls = getattr(openstudio.model, sdk_type_name, None)
        if cls is None:
            return None
        idd = cls.iddObjectType()
        return idd.valueDescription().removeprefix("OS:").replace(":", "")
    except Exception:
        return None


def register_custom_wrapper(sdk_type_name: str):
    """Decorator to register a custom wrapper class.

    Usage::

        @register_custom_wrapper('Space')
        class Space(OsmObject):
            ...
    """
    def decorator(cls):
        _registry[sdk_type_name] = cls
        _snake_registry[_to_snake(sdk_type_name)] = sdk_type_name
        # An object fetched from the model is wrapped by its IDD name (see
        # _concrete/wrap). When that differs from the C++ class name given
        # here, alias the wrapper under the IDD name too — otherwise fetched
        # objects get a generic wrapper and isinstance() against this class
        # fails. The snake alias points back at the constructible C++ name.
        idd_name = _idd_type_name(sdk_type_name)
        if idd_name and idd_name != sdk_type_name:
            _registry.setdefault(idd_name, cls)
            _snake_registry.setdefault(_to_snake(idd_name), sdk_type_name)
            _idd_to_sdk.setdefault(idd_name, sdk_type_name)
        return cls
    return decorator


def register_snake_alias(alias: str, sdk_type_name: str) -> None:
    """Register an extra snake_case alias for an SDK type.

    Lets a long type name be reached through a short model attribute, e.g.
    ``model.doas`` for AirLoopHVACDedicatedOutdoorAirSystem.
    """
    _snake_registry[alias] = sdk_type_name


def get_wrapper_class(sdk_type_name: str) -> type:
    """Return the wrapper class for an SDK type name.

    Returns a custom wrapper if one is registered, otherwise auto-generates
    and caches a generic OsmObject subclass.
    """
    if sdk_type_name in _registry:
        return _registry[sdk_type_name]
    cls = type(sdk_type_name, (OsmObject,), {
        '__module__': 'osmosis.registry',
        '__doc__': f'Pythonic wrapper for openstudio.model.{sdk_type_name}',
    })
    _registry[sdk_type_name] = cls
    return cls


def get_wrapper_for_snake(snake_name: str):
    """Return (sdk_name, wrapper_class) for a snake_case type name, or None.

    Checks the registry first, then attempts a live SDK lookup by converting
    snake_case to PascalCase and probing openstudio.model. Caches on hit.
    """
    import openstudio
    sdk_name = _snake_registry.get(snake_name)
    if sdk_name is None and "_" in snake_name:
        candidate = _snake_to_sdk_name(snake_name)
        if hasattr(openstudio.model, candidate):
            _snake_registry[snake_name] = candidate
            sdk_name = candidate
    if sdk_name is None:
        return None
    return sdk_name, get_wrapper_class(sdk_name)


# IDD object name -> C++ class name for every openstudio.model type, built once
# on first need. Covers types with no custom wrapper (e.g. coils), which the
# registration-time _idd_to_sdk map does not.
_idd_to_cpp_cache: dict[str, str] | None = None


def _resolve_cpp_name(idd_name: str) -> str | None:
    """C++ class name for an IDD object name, or None. Scans openstudio.model once."""
    global _idd_to_cpp_cache
    if _idd_to_cpp_cache is None:
        _idd_to_cpp_cache = {}
        try:
            import openstudio
            for cname in dir(openstudio.model):
                cls = getattr(openstudio.model, cname, None)
                if not isinstance(cls, type) or not hasattr(cls, "iddObjectType"):
                    continue
                try:
                    desc = cls.iddObjectType().valueDescription().removeprefix("OS:").replace(":", "")
                except Exception:
                    continue
                _idd_to_cpp_cache.setdefault(desc, cname)
        except Exception:
            pass
    return _idd_to_cpp_cache.get(idd_name)


# Normalized type name -> C++ class name for every openstudio.model type, built
# once on first need. Lets a loosely written type name reach the SDK class.
_type_name_cache: dict[str, str] | None = None


def _normalize_type_name(name: str) -> str:
    """Reduce a type name to alphanumerics so spellings compare equal.

    ``"OS:Surface"``, ``"Surface"`` and ``"surface"`` all normalize to
    ``"surface"``; ``"air_loop_hvac"`` matches ``"AirLoopHVAC"``.
    """
    name = name.strip()
    if name.upper().startswith("OS:"):
        name = name[3:]
    return "".join(ch for ch in name.lower() if ch.isalnum())


def resolve_sdk_class(type_name: str):
    """Return the ``openstudio.model`` class for a loose type name, or None.

    Accepts C++ class names ("Surface"), IDD names ("OS:Surface"), snake_case
    ("air_loop_hvac") and simple plurals ("Surfaces"), case-insensitively.
    Used to reach SDK types that have no Osmosis collection of their own.
    """
    global _type_name_cache
    if _type_name_cache is None:
        _type_name_cache = {}
        try:
            import openstudio
            for cname in dir(openstudio.model):
                cls = getattr(openstudio.model, cname, None)
                if not isinstance(cls, type) or not hasattr(cls, "iddObjectType"):
                    continue
                _type_name_cache.setdefault(_normalize_type_name(cname), cname)
                try:
                    desc = cls.iddObjectType().valueDescription()
                except Exception:
                    continue
                _type_name_cache.setdefault(_normalize_type_name(desc), cname)
        except Exception:
            pass

    normalized = _normalize_type_name(type_name)
    cpp_name = _type_name_cache.get(normalized)
    if cpp_name is None and normalized.endswith("s"):
        cpp_name = _type_name_cache.get(normalized[:-1])
    if cpp_name is None:
        return None

    import openstudio
    return getattr(openstudio.model, cpp_name, None)


def _concrete(os_obj):
    """Return the concrete SDK proxy and its class name.

    Uses iddObjectType() to find the real type, then casts via to_<Type>()
    so the returned proxy exposes all concrete methods (not just base class ones).
    Falls back to the original object if the cast isn't available.
    """
    try:
        sdk_name = os_obj.iddObjectType().valueDescription().removeprefix("OS:").replace(":", "")
    except Exception:
        return os_obj, type(os_obj).__name__

    # The SWIG cast is named after the C++ class, which can differ from the IDD
    # name (e.g. VariableFlow vs VarFlow); try the mapped C++ name as a fallback.
    cast_names = [sdk_name]
    cpp_name = _idd_to_sdk.get(sdk_name) or _resolve_cpp_name(sdk_name)
    if cpp_name and cpp_name != sdk_name:
        cast_names.append(cpp_name)
    for cast_name in cast_names:
        cast_fn = getattr(os_obj, f"to_{cast_name}", None)
        if not cast_fn:
            continue
        try:
            opt = cast_fn()
            if hasattr(opt, "is_initialized") and opt.is_initialized():
                return opt.get(), sdk_name
        except Exception:
            pass
    return os_obj, sdk_name


def wrap(os_obj):
    """Wrap an OpenStudio SDK object with the appropriate Osmosis wrapper."""
    if os_obj is None:
        return None
    concrete, sdk_name = _concrete(os_obj)
    return get_wrapper_class(sdk_name)(concrete)


def wrap_collection(collection) -> list:
    """Wrap a collection of OpenStudio SDK objects."""
    return [wrap(item) for item in collection] if collection else []
