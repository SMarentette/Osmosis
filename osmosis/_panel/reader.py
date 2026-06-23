"""ModelReader — one pass over model.raw to build per-type DataFrames."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from .units import ip_conversion

TOPOLOGY = {
    "OS:Node", "OS:Connection", "OS:Connector:Splitter", "OS:Connector:Mixer",
    "OS:PortList", "OS:AirLoopHVAC:ZoneSplitter", "OS:AirLoopHVAC:ZoneMixer",
    "OS:AirLoopHVAC:SupplyPlenum", "OS:AirLoopHVAC:ReturnPlenum",
}

# Label substring → type prefix(es) for candidate reference dropdowns.
REF_LABEL_TO_TYPES: dict[str, tuple[str, ...]] = {
    "schedule":     ("OS:Schedule:",),
    "construction": ("OS:Construction",),
    "material":     ("OS:Material",),
    "thermal zone": ("OS:ThermalZone",),
    "zone name":    ("OS:ThermalZone",),
    "space type":   ("OS:SpaceType",),
    "plant loop":   ("OS:PlantLoop",),
    "air loop":     ("OS:AirLoopHVAC",),
    "curve":        ("OS:Curve:",),
}


@dataclass
class FieldMeta:
    index: int
    label: str
    is_reference: bool
    si_unit: str | None
    ip_unit: str | None


class ModelReader:
    def __init__(self, model, *, types: list[str] | None = None, show_topology: bool = False):
        self.model = model
        self._types_filter = types
        self._show_topology = show_topology
        self._by_handle: dict[str, object] = {}
        self._rows_by_type: dict[str, list[dict]] = defaultdict(list)
        self._meta_by_type: dict[str, dict[int, FieldMeta]] = defaultdict(dict)
        self._name_by_handle: dict[str, str] = {}
        self._handle_by_name: dict[str, str] = {}
        self._df_cache: dict[str, pd.DataFrame] = {}
        self._read(types, show_topology)

    def _read(self, types, show_topology):
        objs = list(self.model.raw.getModelObjects())

        # First pass: build name↔handle maps for reference resolution.
        for o in objs:
            handle = str(o.handle())
            name = o.nameString() or ""
            self._name_by_handle[handle] = name
            if name:
                self._handle_by_name[name] = handle

        # Second pass: rows + per-type column metadata.
        for o in objs:
            otype = o.iddObject().name()
            if not show_topology and otype in TOPOLOGY:
                continue
            if types and otype not in types:
                continue

            handle = str(o.handle())
            self._by_handle[handle] = o
            row: dict = {
                "object_id":   handle,
                "object_name": o.nameString() or "",
                "object_type": otype,
            }
            meta = self._meta_by_type[otype]
            for i in range(o.numFields()):
                idf_field = o.iddObject().getField(i)
                label = idf_field.get().name() if idf_field.is_initialized() else f"Field {i}"
                target = o.getTarget(i)
                is_ref = target.is_initialized() or _is_object_list(idf_field)
                if is_ref:
                    value = (target.get().nameString() if target.is_initialized() else "") or ""
                else:
                    raw_str = o.getString(i)
                    value = raw_str.get() if raw_str.is_initialized() else ""
                row[f"field_{i}"] = value
                if i not in meta:
                    props = idf_field.get().properties() if idf_field.is_initialized() else None
                    si_unit = _opt(props.units) if props else None
                    # The IDD's ipUnits is empty for almost every field, so derive
                    # the IP display unit from our own SI→IP table instead.
                    conv = ip_conversion(si_unit, label)
                    meta[i] = FieldMeta(
                        index=i,
                        label=label,
                        is_reference=is_ref,
                        si_unit=si_unit,
                        ip_unit=conv[0] if conv else None,
                    )
            self._rows_by_type[otype].append(row)

    def dataframe(self, otype: str) -> pd.DataFrame:
        """Return a RangeIndex DataFrame for the given object type.

        The SI base frame is built once per type and cached; callers get a
        fresh copy so unit conversion / widget edits never mutate the cache.
        """
        if otype not in self._df_cache:
            cols = ["object_id", "object_name", "object_type"] + [
                f"field_{i}" for i in sorted(self._meta_by_type[otype])
            ]
            df = pd.DataFrame(self._rows_by_type[otype]).reindex(columns=cols).fillna("")
            self._df_cache[otype] = df.reset_index(drop=True)
        return self._df_cache[otype].copy()

    def set_cached_value(self, otype: str, handle: str, col: str, value) -> None:
        """Persist an edit into the cached SI frame so a type round-trip keeps it."""
        df = self._df_cache.get(otype)
        if df is None or col not in df.columns:
            return
        mask = df["object_id"] == handle
        if mask.any():
            df.loc[mask, col] = value

    def type_counts(self) -> list[tuple[str, int]]:
        return sorted((t, len(r)) for t, r in self._rows_by_type.items())

    def handle_for_name(self, name: str) -> str | None:
        return self._handle_by_name.get(name)

    def candidate_names_for(self, meta: FieldMeta) -> list[str]:
        """Return sorted target-object names for a reference field dropdown."""
        label_lower = meta.label.lower()
        prefixes: list[str] = []
        for key, type_prefixes in REF_LABEL_TO_TYPES.items():
            if key in label_lower:
                prefixes.extend(type_prefixes)

        if not prefixes:
            # No label match — fall back to all named objects (broad but correct).
            return sorted(n for n in self._name_by_handle.values() if n)

        names: list[str] = []
        for otype, rows in self._rows_by_type.items():
            if any(otype.startswith(p) for p in prefixes):
                for row in rows:
                    name = row.get("object_name", "")
                    if name:
                        names.append(name)
        return sorted(set(names))


def _is_object_list(opt_field) -> bool:
    if not opt_field.is_initialized():
        return False
    return len(opt_field.get().properties().objectLists) > 0


def _opt(boost_optional):
    return boost_optional.get() if boost_optional.is_initialized() else None
