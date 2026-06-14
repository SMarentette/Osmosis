"""Read-only access to the bundled NECB and ASHRAE standards databases.

All catalog reads funnel through here so the enum builder and the loader share
one normalized view of the data.  Numeric loads are normalized to a common
``SpaceRecord`` regardless of source:

- NECB rows carry their loads directly (``necb_YYYY`` columns).
- ASHRAE ``level_1_space_types`` rows carry no numbers; they reference named
  definitions, so loads are resolved by joining ``level_2_*`` (electric/gas EPD,
  ventilation) and ``level_3_*`` (lighting power density, versioned) tables.
"""
from __future__ import annotations

import functools
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ..convert import Convert

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
NECB_DB = _DATA_DIR / "necb_standards.db"
ASHRAE_DB = _DATA_DIR / "openstudio_standards.db"
SB10_JSON = _DATA_DIR / "SB10_LPD.json"

# W/ft² -> W/m² (multiply) and m²/ft² area ratio live in Convert.M2_TO_FT2.
_FT2_PER_M2 = Convert.M2_TO_FT2


def slugify(name: str | None) -> str:
    """Normalize a catalog name to a comparison/identifier token.

    ``"Storage room < 5 m2"`` -> ``"storage_room_5_m2"``.  Used both to match an
    enum member back to a database row and to mint the enum member name.
    """
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# --------------------------------------------------------------------------- #
# Normalized records
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SpaceRecord:
    """A space type's loads, normalized across standards.

    Power densities are stored in **W/ft²** and occupancy in **people per
    1000 ft²** (the database's native units); the loader converts to SI before
    calling the SDK.
    """

    source: str  # "NECB" or "ASHRAE"
    version: str  # "2020" or "90.1-2019"
    name: str
    people_per_1000ft2: float | None = None
    lighting_w_ft2: float | None = None
    plug_w_ft2: float | None = None
    gas_w_ft2: float | None = None
    dhw_w_per_person: float | None = None
    default_schedule_key: str | None = None  # NECB letter / ASHRAE schedule set


@dataclass(frozen=True)
class ScheduleRecord:
    """Identity of a schedule available in a catalog."""

    source: str  # "NECB" or "ASHRAE"
    name: str
    category: str | None = None


@dataclass
class _DaySchedule:
    day_types: frozenset[str]
    values: list[float]
    units: str | None = None


@dataclass(frozen=True)
class VentilationRecord:
    """An ASHRAE 62.1 ventilation rate for one (primary, secondary) space type.

    Rates are in the database's native imperial units; the loader converts to
    SI before calling the SDK.
    """

    year: str
    primary: str
    secondary: str
    rate_per_person_cfm: float | None = None
    rate_per_area: float | None = None
    rate_per_area_unit: str | None = None   # "cfm/ft2" or "cfm/room"
    occupancy_per_1000ft2: float | None = None

    @property
    def name(self) -> str:
        return f"{self.primary} - {self.secondary}"


# --------------------------------------------------------------------------- #
# NECB space types
# --------------------------------------------------------------------------- #
_NECB_VERSIONS = ("2011", "2015", "2017", "2020")


@functools.lru_cache(maxsize=None)
def necb_space_records(version: str) -> tuple[SpaceRecord, ...]:
    with _connect(NECB_DB) as conn:
        rows = conn.execute(
            f'SELECT template, people_occ_per_1000ft2, lighting_w_ft2, '
            f'plug_w_ft2, dhw_w_per_occ, default_sch '
            f'FROM "necb_{version}" ORDER BY LOWER(template)'
        ).fetchall()
    return tuple(
        SpaceRecord(
            source="NECB",
            version=version,
            name=r["template"],
            people_per_1000ft2=r["people_occ_per_1000ft2"],
            lighting_w_ft2=r["lighting_w_ft2"],
            plug_w_ft2=r["plug_w_ft2"],
            dhw_w_per_person=r["dhw_w_per_occ"],
            default_schedule_key=(r["default_sch"] or "").strip() or None,
        )
        for r in rows
    )


# --------------------------------------------------------------------------- #
# ASHRAE space types (level_1 + resolved level_2 / level_3 loads)
# --------------------------------------------------------------------------- #
def _existing_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _epd_lookup(conn, table: str, key_col: str) -> dict[str, float]:
    """name -> average EPD in W/ft² for a ``level_2`` equipment table."""
    out: dict[str, float] = {}
    for r in conn.execute(
        f"SELECT {key_col}, {table}_average_epd AS epd, "
        f"{table}_epd_unit AS unit FROM level_2_{table}"
    ):
        name, epd, unit = r[key_col], r["epd"], r["unit"]
        if name is None or epd is None:
            continue
        if unit and "m2" in unit.lower():
            epd = epd / _FT2_PER_M2
        out[name] = epd
    return out


@functools.lru_cache(maxsize=None)
def ashrae_space_records(version: str) -> tuple[SpaceRecord, ...]:
    with _connect(ASHRAE_DB) as conn:
        tables = _existing_tables(conn)

        electric = _epd_lookup(
            conn, "electric_equipment", "electric_equipment_space_type_name"
        )
        gas = _epd_lookup(
            conn, "natural_gas_equipment", "natural_gas_equipment_space_type_name"
        )

        # lighting pointer: space-type name -> (level_3 table, row id)
        lighting_ptr = {
            r["lighting_space_type_name"]: (
                r["level_3_lighting_code_definition_table"],
                r["level_3_lighting_code_definition_id"],
            )
            for r in conn.execute(
                "SELECT lighting_space_type_name, "
                "level_3_lighting_code_definition_table, "
                "level_3_lighting_code_definition_id "
                "FROM level_2_lighting_space_types"
            )
        }
        # ventilation pointer -> (level_3 table, row id), used for occupancy.
        vent_ptr = {
            r["ventilation_space_type_name"]: (
                r["level_3_ventilation_definition_table"],
                r["level_3_ventilation_definition_id"],
            )
            for r in conn.execute(
                "SELECT ventilation_space_type_name, "
                "level_3_ventilation_definition_table, "
                "level_3_ventilation_definition_id "
                "FROM level_2_ventilation_space_types"
            )
        }
        # requested version's lighting table (the support table is reliable here)
        version_lpd_table = {
            r["template"]: r["lighting_standard_table"]
            for r in conn.execute(
                "SELECT template, lighting_standard_table "
                "FROM support_standard_templates"
            )
        }.get(version)

        def lighting_w_ft2(name: str | None) -> float | None:
            ptr = lighting_ptr.get(name)
            if not ptr or ptr[1] is None:
                return None
            ptr_table, ptr_id = ptr
            for table in (version_lpd_table, ptr_table):
                if not table or table not in tables:
                    continue
                row = conn.execute(
                    f"SELECT lighting_power_density AS lpd, "
                    f"lighting_power_density_unit AS unit "
                    f"FROM {table} WHERE id = ?",
                    (ptr_id,),
                ).fetchone()
                if row and row["lpd"] is not None:
                    lpd, unit = row["lpd"], row["unit"]
                    if unit and "m2" in unit.lower():
                        lpd = lpd / _FT2_PER_M2
                    return lpd
            return None

        def people_per_1000ft2(name: str | None) -> float | None:
            ptr = vent_ptr.get(name)
            if not ptr or ptr[1] is None:
                return None
            table, row_id = ptr
            if not table or table not in tables:
                return None
            row = conn.execute(
                f"SELECT occupancy_per_area AS occ, "
                f"occupancy_per_area_unit AS unit FROM {table} WHERE id = ?",
                (row_id,),
            ).fetchone()
            if not row or row["occ"] is None:
                return None
            occ, unit = row["occ"], (row["unit"] or "").lower()
            # Native unit is "ppl/1000 ft2"; convert a per-m² rate if present.
            if "m2" in unit and "1000" not in unit:
                occ = occ * _FT2_PER_M2 * 1000.0 / 1000.0
            return occ

        rows = conn.execute(
            "SELECT space_type_name, lighting_space_type_name, "
            "ventilation_space_type_name, electric_equipment_space_type_name, "
            "natural_gas_equipment_space_type_name, schedule_set_name "
            "FROM level_1_space_types ORDER BY LOWER(space_type_name)"
        ).fetchall()

        records = tuple(
            SpaceRecord(
                source="ASHRAE",
                version=version,
                name=r["space_type_name"],
                people_per_1000ft2=people_per_1000ft2(
                    r["ventilation_space_type_name"]
                ),
                lighting_w_ft2=lighting_w_ft2(r["lighting_space_type_name"]),
                plug_w_ft2=electric.get(r["electric_equipment_space_type_name"]),
                gas_w_ft2=gas.get(r["natural_gas_equipment_space_type_name"]),
                default_schedule_key=(r["schedule_set_name"] or "").strip() or None,
            )
            for r in rows
        )
    return records


def space_records(source: str, version: str) -> tuple[SpaceRecord, ...]:
    if source == "NECB":
        return necb_space_records(version)
    return ashrae_space_records(version)


# --------------------------------------------------------------------------- #
# Schedules
# --------------------------------------------------------------------------- #
@functools.lru_cache(maxsize=1)
def schedule_records() -> tuple[ScheduleRecord, ...]:
    """All distinct schedules across both catalogs (for enum generation)."""
    out: list[ScheduleRecord] = []
    with _connect(NECB_DB) as conn:
        for r in conn.execute(
            "SELECT DISTINCT name, category FROM schedules "
            "WHERE name NOT LIKE '%*%' ORDER BY LOWER(name)"
        ):
            out.append(ScheduleRecord("NECB", r["name"], r["category"]))
    with _connect(ASHRAE_DB) as conn:
        for r in conn.execute(
            "SELECT DISTINCT name, category FROM support_schedules "
            "ORDER BY LOWER(name)"
        ):
            out.append(ScheduleRecord("ASHRAE", r["name"], r["category"]))
    return tuple(out)


def _split_day_types(day_types: str | None) -> frozenset[str]:
    return frozenset((day_types or "").split("|"))


def necb_schedule_days(name: str) -> list[_DaySchedule]:
    with _connect(NECB_DB) as conn:
        rows = conn.execute(
            "SELECT day_types, schedule_type, units, values_json "
            "FROM schedules WHERE name = ?",
            (name,),
        ).fetchall()
    days: list[_DaySchedule] = []
    for r in rows:
        values = [float(v) for v in json.loads(r["values_json"])]
        days.append(
            _DaySchedule(_split_day_types(r["day_types"]), values, r["units"])
        )
    return days


def ashrae_schedule_days(name: str) -> list[_DaySchedule]:
    hour_cols = ", ".join(f"hr_{h}" for h in range(1, 25))
    with _connect(ASHRAE_DB) as conn:
        rows = conn.execute(
            f"SELECT day_types, type, units, {hour_cols} "
            f"FROM support_schedules WHERE name = ?",
            (name,),
        ).fetchall()
    days: list[_DaySchedule] = []
    for r in rows:
        values = [float(r[f"hr_{h}"] or 0.0) for h in range(1, 25)]
        if (r["type"] or "").lower() == "constant":
            values = values[:1]
        days.append(
            _DaySchedule(_split_day_types(r["day_types"]), values, r["units"])
        )
    return days


def schedule_days(source: str, name: str) -> list[_DaySchedule]:
    if source == "NECB":
        return necb_schedule_days(name)
    return ashrae_schedule_days(name)


# --------------------------------------------------------------------------- #
# ASHRAE 62.1 ventilation
# --------------------------------------------------------------------------- #
VENTILATION_YEARS = ("1999", "2004", "2007", "2010", "2013", "2016", "2019", "2022")


@functools.lru_cache(maxsize=None)
def ventilation_records(year: str) -> tuple[VentilationRecord, ...]:
    table = f"level_3_ventilation_62_1_{year}"
    with _connect(ASHRAE_DB) as conn:
        rows = conn.execute(
            f"SELECT ventilation_primary_space_type, "
            f"ventilation_secondary_space_type, ventilation_rate_occupant, "
            f"ventilation_rate_area, ventilation_rate_area_unit, "
            f"occupancy_per_area "
            f"FROM {table} ORDER BY LOWER(ventilation_primary_space_type), "
            f"LOWER(ventilation_secondary_space_type)"
        ).fetchall()
    return tuple(
        VentilationRecord(
            year=year,
            primary=r["ventilation_primary_space_type"],
            secondary=r["ventilation_secondary_space_type"],
            rate_per_person_cfm=r["ventilation_rate_occupant"],
            rate_per_area=r["ventilation_rate_area"],
            rate_per_area_unit=(r["ventilation_rate_area_unit"] or "").strip()
            or None,
            occupancy_per_1000ft2=r["occupancy_per_area"],
        )
        for r in rows
    )
