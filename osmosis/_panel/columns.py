"""IDD-driven column titles, editors, formatters, and widths for Tabulator."""
from __future__ import annotations

from .reader import FieldMeta, ModelReader

# A reference field whose candidate list is broader than this gets a plain text
# editor instead of a dropdown. A "list" editor here makes Tabulator build a
# header-filter ``<select>`` with one ``<option>`` per candidate the moment the
# grid renders; for a generic reference resolving to every named object (e.g.
# OS:AdditionalProperties' "Object Name" → thousands of entries) that locks up
# the browser on load. Jump-to-reference still works via ``ref_options``.
MAX_DROPDOWN_OPTIONS = 500


def build_column_config(
    meta: dict[int, FieldMeta],
    reader: ModelReader,
    *,
    units: str = "SI",
) -> dict:
    titles: dict[str, str] = {}
    editors: dict[str, object] = {}
    formatters: dict[str, object] = {}
    widths: dict[str, int] = {}
    ref_options: dict[str, list[str]] = {}

    titles["object_name"] = "Name"
    titles["object_type"] = "Type"

    for i, m in sorted(meta.items()):
        col = f"field_{i}"
        unit_label = _unit_label(m, units)
        titles[col] = f"{m.label}{unit_label}"
        widths[col] = max(128, min(260, len(m.label) * 8))

        if m.is_reference:
            names = reader.candidate_names_for(m)
            ref_options[col] = names
            if len(names) <= MAX_DROPDOWN_OPTIONS:
                editors[col] = {
                    "type": "list",
                    "values": names,
                    "autocomplete": True,
                    "clearable": True,
                }
            else:
                # Too many candidates for a usable dropdown — a list editor here
                # would freeze the browser building the header-filter options.
                editors[col] = "input"
            formatters[col] = {"type": "plaintext"}
        elif _is_numeric_unit(m):
            editors[col] = {"type": "number", "step": 0.001}
            formatters[col] = {"type": "plaintext"}
        else:
            editors[col] = "input"
            formatters[col] = {"type": "plaintext"}

    # Fixed columns: read-only in the grid (rename via field_1 if desired).
    editors["object_name"] = None
    editors["object_type"] = None

    return dict(
        titles=titles,
        editors=editors,
        formatters=formatters,
        widths=widths,
        ref_options=ref_options,
    )


def _is_numeric_unit(m: FieldMeta) -> bool:
    return m.si_unit is not None or m.ip_unit is not None


def _unit_label(m: FieldMeta, units: str) -> str:
    if units == "IP" and m.ip_unit:
        return f" [{m.ip_unit}]"
    if m.si_unit:
        return f" [{m.si_unit}]"
    return ""
