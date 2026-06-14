"""SpaceType wrapper"""
from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper


# Additional-property key used to persist the NECB service-hot-water load
# (W per person) on the SpaceType in the .osm.
_DHW_FEATURE = "dhw_w_per_person"


@register_custom_wrapper('SpaceType')
class SpaceType(OsmObject):
    """Pythonic wrapper for openstudio.model.SpaceType"""

    @property
    def dhw_load(self) -> float | None:
        """Domestic hot water load in W per person.

        NECB program types carry a service-hot-water value (``dhw_w_per_occ``).
        :meth:`Model.load_space_template` stores it as an additional property on
        the SpaceType so it round-trips through the .osm; this exposes it as a
        plain number.  Returns ``None`` when no value is set.  Assigning
        ``None`` clears it.
        """
        value = self.additional_properties.get(_DHW_FEATURE)
        return float(value) if value is not None else None

    @dhw_load.setter
    def dhw_load(self, value: float | None) -> None:
        props = self.additional_properties
        if value is None:
            if _DHW_FEATURE in props:
                delattr(props, _DHW_FEATURE)
            return
        setattr(props, _DHW_FEATURE, float(value))

    def reset_default_schedule_set(self) -> None:
        self._os_obj.resetDefaultScheduleSet()

    def reset_standards_template(self) -> None:
        self._os_obj.resetStandardsTemplate()

    def reset_standards_space_type(self) -> None:
        self._os_obj.resetStandardsSpaceType()

    def _repr_html_(self) -> str:
        try:
            return f"<strong>SpaceType:</strong> {self.name}"
        except Exception:
            return super()._repr_html_()
