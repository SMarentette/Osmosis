"""Simple utility-rate (tariff) authoring for OpenStudio's UtilityCost:* objects.

OpenStudio's Python bindings expose ``OS:UtilityCost:Tariff`` and its charge
objects (``OS:UtilityCost:Charge:Simple``, etc.) only as generic IDD objects —
there is no typed ``openstudio.model.UtilityCostTariff`` class to build them
from. This module writes those IDF objects directly so tariffs can be added
the same way as any other Osmosis wrapper::

    from osmosis import Utility, UtilityCost, UtilityType, UtilityUnits

    model.utility_costs = UtilityCost(
        Utility(utility_type=UtilityType.ELECTRICITY,
                simple_rate=0.12, units=UtilityUnits.DOLLAR_PER_KWH),

        Utility(utility_type=UtilityType.ELECTRICITY,
                demand_charge=6.03, demand_charge_units=UtilityUnits.DOLLAR_PER_KW,
                energy_charge=0.108, energy_charge_units=UtilityUnits.DOLLAR_PER_KWH,
                monthly_fixed_charge=10),

        Utility(utility_type=UtilityType.GAS,
                simple_rate=29.52, units=UtilityUnits.DOLLAR_PER_GJ),
    )

Each :class:`Utility` becomes its own ``UtilityCost:Tariff`` metered off the
utility's facility meter, with one ``UtilityCost:Charge:Simple`` per charge
component. EnergyPlus auto-generates the ``TotalEnergy``/``TotalDemand``
variables every tariff needs, so the charges just reference those by name.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

import openstudio

from .base import OsmObject

if TYPE_CHECKING:
    from .model import Model

_TARIFF_IDD = "OS_UtilityCost_Tariff"
_CHARGE_SIMPLE_IDD = "OS_UtilityCost_Charge_Simple"
# All UtilityCost:* IDD types, so a reassignment can clear a prior set cleanly.
_ALL_UTILITY_COST_IDDS = (
    _TARIFF_IDD,
    _CHARGE_SIMPLE_IDD,
    "OS_UtilityCost_Charge_Block",
    "OS_UtilityCost_Qualify",
    "OS_UtilityCost_Ratchet",
    "OS_UtilityCost_Variable",
    "OS_UtilityCost_Computation",
)


class UtilityType(Enum):
    """A metered utility, keyed to the E+ facility meter it draws from."""

    ELECTRICITY = ("Electricity:Facility", "Electricity")
    GAS = ("NaturalGas:Facility", "Natural Gas")
    WATER = ("Water:Facility", "Water")
    DISTRICT_HEATING = ("DistrictHeatingWater:Facility", "District Heating")
    DISTRICT_COOLING = ("DistrictCooling:Facility", "District Cooling")

    def __init__(self, meter_name: str, label: str):
        self.meter_name = meter_name
        self.label = label


class UtilityUnits(Enum):
    """Rate units for a charge. Energy units also set the tariff's E+
    ``Conversion Factor Choice``, which is what converts the meter's native
    Joules into the units the rate is priced in."""

    DOLLAR_PER_KWH = "kWh"
    DOLLAR_PER_THERM = "Therm"
    DOLLAR_PER_GJ = "GJ"
    DOLLAR_PER_MMBTU = "MMBtu"
    DOLLAR_PER_MJ = "MJ"
    DOLLAR_PER_KBTU = "kBtu"
    DOLLAR_PER_CCF = "CCF"
    DOLLAR_PER_MCF = "MCF"
    #: Demand charge unit; paired with an energy unit above (usually kWh) on
    #: the same tariff, since one Conversion Factor Choice drives both.
    DOLLAR_PER_KW = "kW"
    #: Flat charge unit; not tied to a meter, so it does not affect the
    #: tariff's Conversion Factor Choice.
    DOLLAR_PER_MONTH = "Month"


# UtilityUnits -> E+ "Conversion Factor Choice" (choice, energy factor, demand
# factor). OpenStudio's built-in choices don't include GJ, so it is written as
# "UserDefined" with an explicit Joules-per-GJ conversion factor instead.
_CONVERSION_CHOICES: dict[UtilityUnits, tuple[str, float | None, float | None]] = {
    UtilityUnits.DOLLAR_PER_KWH: ("kWh", None, None),
    UtilityUnits.DOLLAR_PER_THERM: ("Therm", None, None),
    UtilityUnits.DOLLAR_PER_MMBTU: ("MMBtu", None, None),
    UtilityUnits.DOLLAR_PER_MJ: ("MJ", None, None),
    UtilityUnits.DOLLAR_PER_KBTU: ("kBtu", None, None),
    UtilityUnits.DOLLAR_PER_CCF: ("CCF", None, None),
    UtilityUnits.DOLLAR_PER_MCF: ("MCF", None, None),
    # 1 GJ = 1e9 J; demand factor converts W to GJ/hr for consistency.
    UtilityUnits.DOLLAR_PER_GJ: ("UserDefined", 1e-9, 1e-9 * 3600),
}


@dataclass
class Utility:
    """One utility rate, becoming one ``UtilityCost:Tariff`` in the model.

    Either pass ``simple_rate``/``units`` for a flat rate, or the detailed
    ``energy_charge``/``demand_charge``/``monthly_fixed_charge`` fields for a
    rate with separate components. ``name`` overrides the auto-generated
    tariff name (e.g. "Electricity Tariff").
    """

    utility_type: UtilityType
    simple_rate: float | None = None
    units: UtilityUnits | None = None
    energy_charge: float | None = None
    energy_charge_units: UtilityUnits | None = None
    demand_charge: float | None = None
    demand_charge_units: UtilityUnits | None = None
    monthly_fixed_charge: float | None = None
    monthly_fixed_charge_units: UtilityUnits | None = None
    name: str | None = None

    def __post_init__(self):
        if self.simple_rate is not None and (
            self.energy_charge is not None or self.demand_charge is not None
        ):
            raise ValueError(
                "Utility: use either simple_rate or energy_charge/demand_charge, not both."
            )
        if (
            self.simple_rate is None
            and self.energy_charge is None
            and self.demand_charge is None
            and self.monthly_fixed_charge is None
        ):
            raise ValueError(
                "Utility needs at least one of simple_rate, energy_charge, "
                "demand_charge, or monthly_fixed_charge."
            )
        if self.simple_rate is not None and self.units is None:
            raise ValueError("Utility: simple_rate requires units.")
        if self.energy_charge is not None and self.energy_charge_units is None:
            raise ValueError("Utility: energy_charge requires energy_charge_units.")
        if self.demand_charge is not None and self.demand_charge_units is None:
            raise ValueError("Utility: demand_charge requires demand_charge_units.")

    @property
    def _conversion(self) -> tuple[str, float | None, float | None]:
        """(choice, energy factor, demand factor) for this utility's rates."""
        for units in (self.units, self.energy_charge_units):
            if units in _CONVERSION_CHOICES:
                return _CONVERSION_CHOICES[units]
        return ("kWh", None, None)


class UtilityCost:
    """A set of :class:`Utility` rates to write into a model as tariffs."""

    def __init__(self, *utilities: Utility):
        self.utilities: list[Utility] = list(utilities)

    def apply(self, model: "Model") -> list["OsmObject"]:
        """Write each utility as a tariff (+ its charges) into *model*.

        Removes any UtilityCost:* objects a previous call left behind, so
        re-running a notebook cell doesn't pile up duplicate tariffs. Returns
        the wrapped tariff objects.
        """
        os_model = model.raw if isinstance(model, OsmObject) else model
        self._clear_existing(os_model)

        tariffs: list[OsmObject] = []
        for tariff_name, utility in self._named_utilities():
            tariff = self._add_tariff(os_model, utility, tariff_name)
            tariffs.append(OsmObject(tariff))

            if utility.simple_rate is not None:
                self._add_charge(
                    os_model, tariff_name, "TotalEnergy", "EnergyCharges",
                    utility.simple_rate, f"{tariff_name} Energy Charge",
                )
            if utility.energy_charge is not None:
                self._add_charge(
                    os_model, tariff_name, "TotalEnergy", "EnergyCharges",
                    utility.energy_charge, f"{tariff_name} Energy Charge",
                )
            if utility.demand_charge is not None:
                self._add_charge(
                    os_model, tariff_name, "TotalDemand", "DemandCharges",
                    utility.demand_charge, f"{tariff_name} Demand Charge",
                )

        return tariffs

    def to_idf_text(self) -> str:
        """Render these tariffs as raw EnergyPlus IDF text.

        OpenStudio's ForwardTranslator does not carry ``OS:UtilityCost:*``
        objects through to the IDF it hands EnergyPlus (there is no
        translation code for them, unlike the similarly-named
        ``OS:UtilityBill``) — so :meth:`apply` alone documents the rate in the
        ``.osm`` but the simulation never sees it. Use this to get the same
        tariffs as plain ``UtilityCost:Tariff``/``UtilityCost:Charge:Simple``
        IDF objects, and append the text to the IDF EnergyPlus actually runs
        (e.g. via epout's ``idf_path`` run mode, or by inserting it into the
        translated ``in.idf`` before simulation).
        """
        lines: list[str] = []
        for tariff_name, utility in self._named_utilities():
            choice, energy_factor, demand_factor = utility._conversion
            lines.append(
                f"UtilityCost:Tariff,\n"
                f"  {tariff_name},                     !- Name\n"
                f"  {utility.utility_type.meter_name},  !- Output Meter Name\n"
                f"  {choice},                           !- Conversion Factor Choice\n"
                f"  {energy_factor if energy_factor is not None else ''},                        !- Energy Conversion Factor\n"
                f"  {demand_factor if demand_factor is not None else ''},                        !- Demand Conversion Factor\n"
                f"  ,                                   !- Time of Use Period Schedule Name\n"
                f"  ,                                   !- Season Schedule Name\n"
                f"  ,                                   !- Month Schedule Name\n"
                f"  ,                                   !- Demand Window Length\n"
                f"  {utility.monthly_fixed_charge if utility.monthly_fixed_charge is not None else ''},                        !- Monthly Charge or Variable Name\n"
                f"  ,                                   !- Minimum Monthly Charge or Variable Name\n"
                f"  ,                                   !- Real Time Pricing Charge Schedule Name\n"
                f"  ,                                   !- Customer Baseline Load Schedule Name\n"
                f"  ,                                   !- Group Name\n"
                f"  BuyFromUtility;                     !- Buy Or Sell\n"
            )

            if utility.simple_rate is not None:
                lines.append(self._charge_idf(
                    tariff_name, "TotalEnergy", "EnergyCharges",
                    utility.simple_rate, f"{tariff_name} Energy Charge",
                ))
            if utility.energy_charge is not None:
                lines.append(self._charge_idf(
                    tariff_name, "TotalEnergy", "EnergyCharges",
                    utility.energy_charge, f"{tariff_name} Energy Charge",
                ))
            if utility.demand_charge is not None:
                lines.append(self._charge_idf(
                    tariff_name, "TotalDemand", "DemandCharges",
                    utility.demand_charge, f"{tariff_name} Demand Charge",
                ))

        return "\n".join(lines)

    def _named_utilities(self) -> list[tuple[str, Utility]]:
        """Each utility paired with its tariff name (explicit or auto-generated)."""
        type_counts: dict[UtilityType, int] = {}
        named = []
        for utility in self.utilities:
            type_counts[utility.utility_type] = type_counts.get(utility.utility_type, 0) + 1
            index = type_counts[utility.utility_type]
            default_name = utility.utility_type.label + " Tariff"
            if index > 1:
                default_name += f" {index}"
            named.append((utility.name or default_name, utility))
        return named

    @staticmethod
    def _charge_idf(
        tariff_name: str, source_variable: str, category: str,
        cost_per_unit: float, charge_name: str,
    ) -> str:
        return (
            f"UtilityCost:Charge:Simple,\n"
            f"  {charge_name},                     !- Name\n"
            f"  {tariff_name},                      !- Tariff Name\n"
            f"  {source_variable},                  !- Source Variable\n"
            f"  ,                                   !- Season\n"
            f"  {category},                         !- Category Variable Name\n"
            f"  {cost_per_unit};                    !- Cost per Unit Value or Variable Name\n"
        )

    @staticmethod
    def _clear_existing(os_model) -> None:
        for idd_name in _ALL_UTILITY_COST_IDDS:
            for obj in list(os_model.getObjectsByType(openstudio.IddObjectType(idd_name))):
                obj.remove()

    @staticmethod
    def _add_tariff(os_model, utility: Utility, tariff_name: str):
        idf = openstudio.IdfObject(openstudio.IddObjectType(_TARIFF_IDD))
        idf.setString(1, tariff_name)
        idf.setString(2, utility.utility_type.meter_name)
        choice, energy_factor, demand_factor = utility._conversion
        idf.setString(3, choice)
        if energy_factor is not None:
            idf.setString(4, str(energy_factor))
        if demand_factor is not None:
            idf.setString(5, str(demand_factor))
        if utility.monthly_fixed_charge is not None:
            idf.setString(10, str(utility.monthly_fixed_charge))
        idf.setString(15, "BuyFromUtility")
        result = os_model.addObject(idf)
        if not result.is_initialized():
            raise ValueError(f"Could not add UtilityCost:Tariff '{tariff_name}' to the model.")
        return result.get()

    @staticmethod
    def _add_charge(
        os_model, tariff_name: str, source_variable: str, category: str,
        cost_per_unit: float, charge_name: str,
    ):
        idf = openstudio.IdfObject(openstudio.IddObjectType(_CHARGE_SIMPLE_IDD))
        idf.setString(1, charge_name)
        idf.setString(2, tariff_name)
        idf.setString(3, source_variable)
        idf.setString(5, category)
        idf.setString(6, str(cost_per_unit))
        result = os_model.addObject(idf)
        if not result.is_initialized():
            raise ValueError(f"Could not add UtilityCost:Charge:Simple '{charge_name}' to the model.")
        return result.get()
