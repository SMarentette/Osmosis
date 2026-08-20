---
name: osmosis-openstudio
description: Generate Python code using Osmosis, a Pythonic wrapper around the OpenStudio SDK for building energy modeling (OpenStudio/EnergyPlus). Use this when the user asks to create, edit, query, or visualize OpenStudio models (.osm files) — air loops, plant loops, thermal zones, spaces, HVAC coils/fans, zone HVAC equipment, schedules, setpoint managers, additional properties — or to convert HVAC cutsheet values (cfm, MBh, hp, in H2O, EER/IEER, F) into the SI units OpenStudio/EnergyPlus expect. Osmosis replaces SWIG boilerplate (getX().get(), setX(), positional constructors) with snake_case attribute access.
---

# Osmosis — writing OpenStudio model code

Osmosis is a thin Pythonic layer over the OpenStudio SDK Python bindings. It removes SWIG
boilerplate: instead of `model.getThermalZones()`, `zone.getName().get()`, and positional
constructors, you write `model.thermal_zones`, `zone.name`, and keyword-based `.create(...)`.

This skill is a reference for generating user code with the library — not for modifying
Osmosis itself.

## Setup

```python
import osmosis as osmo
from osmosis import Model, Convert

model = Model.new()                       # blank model
model = Model.load("building.osm")        # load (runs the VersionTranslator)
model.save("building.osm", overwrite=True)
model.save_as("new.osm")                  # RuntimeError if the file already exists
```

## The core mental model

Every object you touch is an `OsmObject` wrapper. Three rules cover ~90% of usage:

1. **Read a property** with snake_case attribute access. Returns a plain Python value or
   `None` (SWIG optionals are unwrapped automatically — never call `.get()`).
   ```python
   zone.name            # "Core Zone"   (str|None, also callable as zone.name())
   coil.rated_cop       # 3.5 or None
   space.floor_area     # float, m2
   ```
2. **Write a property** by assignment — maps to the SDK `setX()` call.
   ```python
   space.name = "Executive Office"
   fan.maximum_flow_rate = "autosize"          # string "autosize" calls autosizeX()
   terminal.reheat_coil = hw_coil              # wrapped objects are unwrapped for you
   ```
3. **Create / iterate** a type via `model.<snake_name>` (a `ComponentManager`).
   ```python
   coil   = model.coil_heating_electric.create(name="Backup", efficiency=1.0)
   for c in model.coil_heating_electric:       # iterate all of that type
       print(c.name)
   all_coils = model.coil_heating_electric.all()
   ```

`.create(name=None, **kwargs)` sets the name then applies every other kwarg as a setter, so
any settable SDK property can be passed inline. Use `value="autosize"` for autosizable fields.

Escape hatch: `obj.raw` returns the underlying SWIG object for anything not yet wrapped.
`OsmObject.unwrap(x)` returns `x.raw` if wrapped else `x`.

### Naming: snake_case → SDK names

Osmosis converts `snake_case` to the SDK's camelCase/PascalCase, including acronym casing
(`cop`→`COP`, `dx`→`DX`, `hvac`→`HVAC`, `vav`→`VAV`, `doas`→`DOAS`, `eer`→`EER`,
`eir`→`EIR`, `erv`→`ERV`, `iplv`→`IPLV`, `piu`→`PIU`, `bipvt`→`BIPVT`) and lowercase connector words
(`setpoint_at_outdoor_low_temperature` → `setSetpointatOutdoorLowTemperature`). If a setter
seems to silently no-op, the underlying SDK method name is the thing to double-check.

## Collections

```python
model.spaces                 # list[Space]
model.thermal_zones          # list[ThermalZone]
model.air_loops              # list[AirLoopHVAC]
model.plant_loops            # list[PlantLoop]
model.zone_hvacs             # list of all ZoneHVACComponents
model.schedule_sets          # list[DefaultScheduleSet]
# any registered type: model.<snake_name> iterates and .all() lists
```

## Recipes

### Spaces, zones, space types

```python
office = model.add_space_type("Open Office")
zone   = model.add_thermal_zone("Core Zone")
space  = model.add_space("Office 101")
space.set_space_type(office)
space.set_thermal_zone(zone)

zone.add_space(space)
zone.set_sizing_supply_air_temperatures(cooling=12.8, heating=43.0)
zone.configure_dedicated_outdoor_air_sizing(
    low_setpoint_temperature=14.0, high_setpoint_temperature=22.0,
    control_strategy="ColdSupplyAir", heating_maximum_air_flow_fraction=1.0,
)
```

### Air loop (method chaining; add_* return self)

```python
fan = model.fan_system_model.create(name="Supply Fan")
htg = model.coil_heating_electric.create(name="Elec Heat")
clg = model.coil_cooling_dx_single_speed.create(name="DX Clg")

loop = (
    model.air_loop_hvac.create(name="VAV Loop")
    .add_to_supply(fan, htg, clg)        # inserted upstream of the supply outlet
    .add_branch(*model.thermal_zones)    # auto-creates no-reheat terminals
    .add_outdoor_air(oa_system, controller_oa, controller_mech_vent)
    .add_manager(spm)                    # to supply outlet node (or node=...)
)
loop.add_erv(sensible_effectiveness=0.75, latent_effectiveness=0.68)  # needs OS >= 3.8

# branches with terminals
loop.add_branch(*zones, terminal=shared_terminal)
loop.add_branch_with_terminal(zone, terminal)

# accessors
loop.supply_outlet_node, loop.demand_inlet_node
loop.coils, loop.fans, loop.supply_components, loop.setpoint_managers
loop.show()                              # interactive Mermaid diagram in Jupyter
```

> Multi-speed DX coils can't go directly on the supply side — wrap them in
> `model.air_loop_hvac_unitary_system` first.

### Plant loop

```python
loop = model.plant_loop.create(name="Hot Water Loop")
loop.add_supply(boiler).add_pump(pump).add_demand(coil1, coil2).add_manager(spm)
loop.supply_outlet_node, loop.loop_temperature_setpoint_node
loop.show()
```

### Coils

```python
hw = model.coil_heating_water.create(name="HW Coil")
hw.configure_water_coil_controller(control_variable="Temperature", action="Normal")

dx = model.coil_cooling_dx_single_speed.create(name="DX", rated_cop=Convert.eer_to_cop(10.6))
```

### Condenser heat reclaim (desuperheater)

A desuperheater rejects heat into a **water heater tank**, and that tank is what goes on the
plant loop — the coil itself never joins a loop. `setpoint_temperature=` (C) builds the
Temperature-limited schedule the SDK constructor demands (default 60 C); pass
`setpoint_temperature_schedule=` instead to control it hourly.

```python
tank = model.water_heater_mixed.create(
    name="Pool Tank", setpoint_temperature_schedule=loop_setpoint_sched  # 27 C
)
pool_loop.add_supply(tank)

desuper = model.coil_water_heating_desuperheater.create(
    name="Pool Water Desuperheater",
    heating_source=dx,                # DX coil whose condenser heat is reclaimed
    heat_rejection_target=tank,       # or desuper.add_to_heat_rejection_target(tank)
    setpoint_temperature=35.0,        # cut-in 30 C, clear of the tank's 27 C
)
desuper.setpoint_temperature = 34.0   # rewrites the constant schedule in place
```

Two E+ rules worth knowing, both of which fail quietly:

- Reclaim runs only below the coil's **cut-in** (setpoint minus the 5 K default dead band).
  A tank setpoint at or above that cut-in disables the coil for the whole run — osmosis
  warns at `create()` when it can prove this from constant schedules.
- A tank with `heater_maximum_capacity=0` is dropped from the loop's auto-generated
  operation scheme, and E+ fatals on the empty `PlantEquipmentOperationSchemes`. For a
  reclaim-only loop, declare the scheme yourself:

```python
scheme = model.plant_equipment_operation_heating_load.create(name="Reclaim Only")
scheme.raw.addEquipment(tank.raw)
pool_loop.raw.setPlantEquipmentOperationHeatingLoad(scheme.raw)
```

### Zone HVAC equipment

`.create()` requires the constructor components; `availability_schedule=` is optional
(defaults to alwaysOn). After creating, attach with `equip.add_to_thermal_zone(zone)`.

| Type (`model.<snake>`) | Required kwargs |
|---|---|
| `zone_hvac_unit_heater` | `fan`, `heating_coil` |
| `zone_hvac_four_pipe_fan_coil` | `fan`, `cooling_coil`, `heating_coil` |
| `zone_hvac_packaged_terminal_air_conditioner` | `fan`, `heating_coil`, `cooling_coil` |
| `zone_hvac_packaged_terminal_heat_pump` | `fan`, `heating_coil`, `cooling_coil`, `supplemental_heating_coil` |
| `zone_hvac_water_to_air_heat_pump` | `fan`, `heating_coil`, `cooling_coil`, `supplemental_heating_coil` |

```python
fc = model.zone_hvac_four_pipe_fan_coil.create(fan=fan, cooling_coil=cc, heating_coil=hc)
fc.add_to_thermal_zone(zone)
zone.set_sequential_cooling_fraction(fc, 0.5)
```

### Sizing runs and design days

EnergyPlus refuses to autosize without both the SimulationControl sizing switches and at
least one design day ("a zone sizing run must be done"), and plenty of models arrive with
neither. `add_design_days()` reads the ASHRAE numbers out of the EPW's own
`DESIGN CONDITIONS` header, so it works without the matching `.ddy` file.

```python
model.set_weather_file(epw_path)
model.enable_sizing_calculations()             # zone / system / plant, pass False to skip one
model.add_design_days()                        # 99.6% heating + 0.4% cooling, from the EPW
model.add_design_days(other_epw, clear_existing=True)   # or name the EPW; replace what's there
```

### Schedules

```python
model.create_constant_schedule("HW Setpoint", 60.0, unit_type="Temperature")
model.create_ruleset_schedule("Occupancy", default_value=0.0)
model.create_daily_schedule("Lights 10h", hours=10)   # fractional 1.0/0.0, starts 06:00

rs   = model.schedule_ruleset.create(name="Occ")
rule = rs.add_rule(name="Summer Rule")
```

### Setpoint managers

```python
for spm in model.setpoint_manager_outdoor_air_resets:
    spm.setpoint_at_outdoor_low_temperature = 28
    spm.setpoint_at_outdoor_high_temperature = 12
```

### On-site generation (PV / PVT / electric load center)

`GeneratorPhotovoltaic` has no plain constructor, so `model.generator_photovoltaic.create()`
builds it through the SDK `.simple()` factory (attaches a `PhotovoltaicPerformanceSimple`).
`add_generator()` wraps the SDK's `addGenerator` (returns self for chaining).

```python
pv = model.generator_photovoltaic.create(surface=surface)

inverter = model.electric_load_center_inverter_simple.create()
elcd = model.electric_load_center_distribution.create(
    electrical_buss_type="DirectCurrentWithInverter",
    inverter=inverter,
)
elcd.add_generator(pv)                    # one or more; chainable

# BIPVT photovoltaic-thermal collector on an outdoor-air intake
oscm = model.surface_property_other_side_conditions_model.create()
perf = model.solar_collector_performance_photovoltaic_thermal_bipvt.create(
    boundary_conditions_model=oscm,
    effective_plenum_gap_thickness_behind_pv_modules=0.1,
)
pvt = model.solar_collector_flat_plate_photovoltaic_thermal.create(
    surface=surface,
    generator_photovoltaic=pv,
    solar_collector_performance=perf,     # create perf before pvt that references it
)
air_loop.add_to_outdoor_air_intake(pvt)
```

### Additional properties (custom metadata on any object)

```python
props = space.additional_properties
props.hvac_system = "VAV-1"          # type inferred (str/float/int/bool)
props.power_factor = 0.95
value = props.get("hvac_system", default=None)
"hvac_system" in props               # bool
del props.power_factor

# model-level helpers
model.additional_space_properties()                          # {key: sorted unique values}
groups = model.group_zones_by_additional_space_property("hvac_system")
groups("VAV-1")                       # list[ThermalZone], case-insensitive
```

## Unit conversions — `Convert`

OpenStudio/EnergyPlus take **SI** inputs; cutsheets are **IP**. `Convert` has paired
constants (`X_TO_Y`) and `x_to_y()` methods. Use it whenever feeding cutsheet numbers in.

```python
Convert.cfm_to_m3_per_second(6000)        # airflow -> m3/s
Convert.mbh_to_w(184.59)                   # capacity (MBh) -> W
Convert.ton_to_w(5)                        # tons -> W
Convert.hp_to_w(2.9)                       # motor hp -> W
Convert.kw_to_w(17.28)                     # kW -> W
Convert.in_h2o_to_pa(0.6)                  # static pressure -> Pa (fan pressure rise)
Convert.f_to_c(80.0)                       # temperature -> C
Convert.eer_to_cop(10.6)                   # EER  -> cooling COP (dimensionless)
Convert.ieer_to_cop(13.5)                  # IEER -> COP
Convert.ft_to_m(7.25); Convert.ft2_to_m2(120)
Convert.w_per_cfm_to_w_per_m3_per_second(0.8)   # fan power index
```

Every conversion has an inverse (`w_to_mbh`, `pa_to_in_h2o`, `cop_to_eer`, `c_to_f`, ...).

**Cutsheet → SI cheat sheet**

| Cutsheet field | Convert call | E+ target |
|---|---|---|
| Design Airflow (cfm) | `cfm_to_m3_per_second` | m3/s |
| Gross/Net Capacity (MBh) | `mbh_to_w` | W |
| Compressor / System Power (kW) | `kw_to_w` | W |
| Supply Motor (hp) | `hp_to_w` | W |
| Design/Total ESP (in H2O) | `in_h2o_to_pa` | Pa |
| Entering/Leaving temps (F) | `f_to_c` | C |
| EER @ AHRI | `eer_to_cop` | cooling COP |
| IEER @ AHRI | `ieer_to_cop` | COP |

> EER/IEER convert to a **cooling** COP. A cutsheet's "AHRI COP @ 47 F / 17 F" rows are
> already dimensionless **heating** COPs — use them directly, don't run them through Convert.

## Pitfalls to honor when generating code

- Don't call `.get()` / `.is_initialized()` — Osmosis already unwraps optionals to `None`.
- Don't touch `obj._os_obj`; use `obj.raw` if you genuinely need the SWIG object.
- `model.save_as(path)` raises if the file exists — use `model.save(path, overwrite=True)`.
- `addToNode` / branch additions return booleans in the SDK; Osmosis raises a descriptive
  error when they fail (component already connected, wrong loop type, etc.).
- `.show()` renders only in Jupyter/notebook HTML contexts.
- Prefer passing wrapped objects to `.create()`/`add_*` — raw SWIG objects are accepted too.
