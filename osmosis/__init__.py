"""
Osmosis - Pythonic wrappers for OpenStudio SDK
"""

import warnings

from .model import Model
from .base import OsmObject
from .convert import Convert
from .registry import wrap, wrap_collection, register_custom_wrapper
from .manager import ComponentManager

# Import custom wrappers to register them
from .space import Space
from .space_type import SpaceType
from .construction_set import DefaultConstructionSet
from .construction import (
    Construction,
    add_glazing_construction,
    add_opaque_construction,
)
from .thermal_zone import ThermalZone
from .building_story import BuildingStory
from .planar_surface import PlanarSurface
from .additional_properties import AdditionalProperties
from .default_schedule_set import DefaultScheduleSet
from .schedule_type_limits import ScheduleTypeLimits
from .schedule_day import ScheduleDay
from .schedule_rule import ScheduleRule
from .schedule_ruleset import ScheduleRuleset
from .schedule_constant import ScheduleConstant
from .people_definition import PeopleDefinition
from .lights_definition import LightsDefinition
from .electric_equipment_definition import ElectricEquipmentDefinition
from .people import People
from .lights import Lights
from .electric_equipment import ElectricEquipment
from .weather_file import WeatherFile
from .air_loop import AirLoopHVAC, SystemOutdoorAirMethod
from .controller_outdoor_air import ControllerOutdoorAir
from .air_terminal import AirTerminalSingleDuctVAVReheat
from .plant_loop import PlantLoop
from .setpoint_manager import SetpointManagerOutdoorAirReset, SetpointManagerScheduled
from .setpoint_manager_single_zone_reheat import SetpointManagerSingleZoneReheat
from .vrf import AirConditionerVariableRefrigerantFlow
from .zone_hvac import (
    ZoneHVACBaseboardConvectiveElectric,
    ZoneHVACBaseboardConvectiveWater,
    ZoneHVACBaseboardRadiantConvectiveElectric,
    ZoneHVACBaseboardRadiantConvectiveWater,
    ZoneHVACComponent,
    ZoneHVACCoolingPanelRadiantConvectiveWater,
    ZoneHVACDehumidifierDX,
    ZoneHVACEnergyRecoveryVentilator,
    ZoneHVACEvaporativeCoolerUnit,
    ZoneHVACFourPipeFanCoil,
    ZoneHVACHighTemperatureRadiant,
    ZoneHVACIdealLoadsAirSystem,
    ZoneHVACLowTempRadiantConstFlow,
    ZoneHVACLowTempRadiantVarFlow,
    ZoneHVACLowTemperatureRadiantElectric,
    ZoneHVACPackagedTerminalAirConditioner,
    ZoneHVACPackagedTerminalHeatPump,
    ZoneHVACTerminalUnitVariableRefrigerantFlow,
    ZoneHVACUnitHeater,
    ZoneHVACUnitVentilator,
    ZoneHVACWaterToAirHeatPump,
)
from .generator_photovoltaic import GeneratorPhotovoltaic
from .fan_system_model import FanSystemModel
from .curve_biquadratic import CurveBiquadratic
from .coil_cooling_dx_single_speed import CoilCoolingDXSingleSpeed
from .coil_heating_dx_single_speed import CoilHeatingDXSingleSpeed
from .coil_heating_electric import CoilHeatingElectric
from .coil_water_heating_desuperheater import CoilWaterHeatingDesuperheater
from .building import Building
from .water_coil import CoilCoolingWater, CoilHeatingWater
from .water_use_connections import WaterUseConnections
from .air_loop_hvac_unitary_system import AirLoopHVACUnitarySystem
from .air_loop_hvac_dedicated_outdoor_air_system import (
    AirLoopHVACDedicatedOutdoorAirSystem,
)
from .schedules import create_daily_schedule, create_ruleset_schedule
from .standards import (
    SpaceTemplateStandards,
    VentilationStandard,
    ScheduleTemplates,
)
from .infiltration import InfiltrationStandard
from .utility_cost import Utility, UtilityCost, UtilityType, UtilityUnits

# ---- Type namespace on OsmObject -------------------------------------------
# Allows readable type references in collect_by_name and get_by_name:
#   model.collect_by_name(OsmObject.Space, ["Room 1", "Room 2"])
OsmObject.Space = Space                                          # type: ignore[attr-defined]
OsmObject.SpaceType = SpaceType                                  # type: ignore[attr-defined]
OsmObject.ThermalZone = ThermalZone                              # type: ignore[attr-defined]
OsmObject.PlantLoop = PlantLoop                                  # type: ignore[attr-defined]
OsmObject.AirLoopHVAC = AirLoopHVAC                             # type: ignore[attr-defined]
OsmObject.ScheduleRuleset = ScheduleRuleset                      # type: ignore[attr-defined]
OsmObject.BuildingStory = BuildingStory                          # type: ignore[attr-defined]
OsmObject.PlanarSurface = PlanarSurface                          # type: ignore[attr-defined]
# ----------------------------------------------------------------------------

# Suppress SWIG memory leak warnings
warnings.filterwarnings("ignore", message="swig/python detected a memory leak")

__version__ = "0.1.0"

__all__ = [
    "Model",
    "OsmObject",
    "Convert",
    "ComponentManager",
    "Space",
    "SpaceType",
    "DefaultConstructionSet",
    "Construction",
    "add_opaque_construction",
    "add_glazing_construction",
    "ThermalZone",
    "BuildingStory",
    "PlanarSurface",
    "AdditionalProperties",
    "DefaultScheduleSet",
    "ScheduleTypeLimits",
    "ScheduleDay",
    "ScheduleRule",
    "ScheduleRuleset",
    "ScheduleConstant",
    "PeopleDefinition",
    "LightsDefinition",
    "ElectricEquipmentDefinition",
    "People",
    "Lights",
    "ElectricEquipment",
    "AirLoopHVAC",
    "SystemOutdoorAirMethod",
    "ControllerOutdoorAir",
    "AirTerminalSingleDuctVAVReheat",
    "PlantLoop",
    "SetpointManagerOutdoorAirReset",
    "SetpointManagerScheduled",
    "SetpointManagerSingleZoneReheat",
    "ZoneHVACBaseboardConvectiveElectric",
    "ZoneHVACBaseboardConvectiveWater",
    "ZoneHVACBaseboardRadiantConvectiveElectric",
    "ZoneHVACBaseboardRadiantConvectiveWater",
    "ZoneHVACComponent",
    "ZoneHVACCoolingPanelRadiantConvectiveWater",
    "ZoneHVACDehumidifierDX",
    "ZoneHVACEnergyRecoveryVentilator",
    "ZoneHVACEvaporativeCoolerUnit",
    "ZoneHVACFourPipeFanCoil",
    "ZoneHVACHighTemperatureRadiant",
    "ZoneHVACIdealLoadsAirSystem",
    "ZoneHVACLowTempRadiantConstFlow",
    "ZoneHVACLowTempRadiantVarFlow",
    "ZoneHVACLowTemperatureRadiantElectric",
    "ZoneHVACPackagedTerminalAirConditioner",
    "ZoneHVACPackagedTerminalHeatPump",
    "AirConditionerVariableRefrigerantFlow",
    "ZoneHVACTerminalUnitVariableRefrigerantFlow",
    "ZoneHVACUnitHeater",
    "ZoneHVACUnitVentilator",
    "ZoneHVACWaterToAirHeatPump",
    "GeneratorPhotovoltaic",
    "FanSystemModel",
    "CoilCoolingDXSingleSpeed",
    "CoilHeatingDXSingleSpeed",
    "CoilHeatingElectric",
    "CoilWaterHeatingDesuperheater",
    "Building",
    "CoilCoolingWater",
    "CoilHeatingWater",
    "WaterUseConnections",
    "AirLoopHVACUnitarySystem",
    "AirLoopHVACDedicatedOutdoorAirSystem",
    "create_daily_schedule",
    "create_ruleset_schedule",
    "SpaceTemplateStandards",
    "ScheduleTemplates",
    "VentilationStandard",
    "InfiltrationStandard",
    "Utility",
    "UtilityCost",
    "UtilityType",
    "UtilityUnits",
    "wrap",
    "wrap_collection",
    "register_custom_wrapper",
]
