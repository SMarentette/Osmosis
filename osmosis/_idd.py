"""Small IDD-type helpers shared by the loop wrappers."""

from __future__ import annotations


def _idd_type(raw) -> str:
    """IDD object name, e.g. ``"OS:Coil:Heating:Water"``."""
    return raw.iddObjectType().valueDescription()


def _is_node(raw) -> bool:
    return _idd_type(raw) == "OS:Node"


def _is_oa_system(raw) -> bool:
    return _idd_type(raw) == "OS:AirLoopHVAC:OutdoorAirSystem"


def _cast(raw, sdk_name: str):
    """Downcast *raw* to ``sdk_name``, or return it unchanged."""
    cast_fn = getattr(raw, f"to_{sdk_name}", None)
    if cast_fn is None:
        return raw
    opt = cast_fn()
    return opt.get() if opt.is_initialized() else raw
