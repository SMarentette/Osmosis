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
    def lighting_power_density(self) -> float:
        """Lighting power density (W/m²) resolved across this type's loads.

        0.0 when the type carries no lighting. (SpaceType's SDK getter returns an
        optional; this unwraps it to a plain float.)
        """
        return self._density(self._os_obj.lightingPowerPerFloorArea())

    @lighting_power_density.setter
    def lighting_power_density(self, value: float) -> None:
        """Replace this type's lighting with a single Lights load at ``value`` W/m²."""
        if not self._os_obj.setLightingPowerPerFloorArea(float(value)):
            raise ValueError(
                f"Could not set lighting power density to {value!r} "
                f"on space type {self.name!r}."
            )

    @property
    def equipment_power_density(self) -> float:
        """Electric equipment power density (W/m²) across this type's loads.

        0.0 when the type carries no electric equipment.
        """
        return self._density(self._os_obj.electricEquipmentPowerPerFloorArea())

    @equipment_power_density.setter
    def equipment_power_density(self, value: float) -> None:
        """Replace this type's electric equipment with a single load at ``value`` W/m²."""
        if not self._os_obj.setElectricEquipmentPowerPerFloorArea(float(value)):
            raise ValueError(
                f"Could not set equipment power density to {value!r} "
                f"on space type {self.name!r}."
            )

    @property
    def occupancy_density(self) -> float:
        """Occupancy density (people/m²) across this type's People loads.

        0.0 when the type carries no people.
        """
        return self._density(self._os_obj.peoplePerFloorArea())

    @staticmethod
    def _density(optional) -> float:
        """Unwrap a SpaceType density OptionalDouble to a plain float (0.0 if unset)."""
        value = OsmObject._optional_value(optional)
        return float(value) if value is not None else 0.0

    @occupancy_density.setter
    def occupancy_density(self, value: float) -> None:
        """Replace this type's People with a single load at ``value`` people/m²."""
        if not self._os_obj.setPeoplePerFloorArea(float(value)):
            raise ValueError(
                f"Could not set occupancy density to {value!r} "
                f"on space type {self.name!r}."
            )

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
