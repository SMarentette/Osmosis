"""TableEditEvent → obj.setString, name→handle resolution, bulk fan-out.

Edits never raise out of the callback: a rejected ``setString`` is caught,
the cell is reverted in the grid, and a human-readable reason is shown in the
app status bar.
"""
from __future__ import annotations


class WriteBack:
    def __init__(self, app):
        self.app = app

    def on_edit(self, event):
        col = event.column
        if not col.startswith("field_"):
            return

        # Excel-style paste: a multi-line value dropped into one cell fills the
        # column downward, one line per row, until rows or lines run out.
        if isinstance(event.value, str) and ("\n" in event.value or "\r" in event.value):
            self._paste_down(event)
            return

        field_index = int(col.removeprefix("field_"))
        df = self.app.table.value       # unfiltered; event.row is iloc-safe
        targets = self._fan_out(event.row)

        errors: list[str] = []
        mirror_rows: list[int] = []     # fanned-out rows that succeeded

        for irow in targets:
            ok, err, _ = self._set_cell(irow, col, field_index, event.value, df)
            if not ok:
                errors.append(self._row_label(irow, df) + f": {err}")
                self.app._revert_cell(irow, col, event.old)
                continue
            if irow != event.row:
                mirror_rows.append(irow)

        # Mirror the new display value into the other fanned-out rows.
        if mirror_rows:
            self.app._patch_cells(col, [(r, event.value) for r in mirror_rows])

        self._report(errors)

    def _paste_down(self, event):
        # Fallback path: only reached when a multi-line value arrives through
        # on_edit (e.g. a textarea editor). Single-line input editors collapse
        # newlines to spaces, so column paste-down is driven from the browser
        # paste event via paste_column() instead.
        self.paste_column(event.column, event.row, event.value, old_first=event.old)

    def paste_column(self, col, start_row, text, *, old_first=None):
        """Fill a column downward from ``start_row`` with newline-split ``text``.

        One line per row until rows or lines run out; tab-separated extras are
        ignored (single-column fill). Returns ``(rows_written, rows_rejected)``.
        """
        if self.app.table is None or not col.startswith("field_"):
            return 0, 0
        field_index = int(col.removeprefix("field_"))
        df = self.app.table.value

        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.split("\n")
        if lines and lines[-1] == "":      # Excel appends a trailing newline
            lines = lines[:-1]

        errors: list[str] = []
        patches: list[tuple[int, object]] = []
        written = 0

        for offset, raw in enumerate(lines):
            irow = start_row + offset
            if irow >= len(df):
                break
            cell = raw.split("\t")[0]      # single-column fill; ignore stray cols
            ok, err, display = self._set_cell(irow, col, field_index, cell, df)
            if ok:
                patches.append((irow, display))
                written += 1
            else:
                errors.append(self._row_label(irow, df) + f": {err}")
                # Revert: the start row to its pre-paste value; others keep current.
                old = (
                    old_first if (irow == start_row and old_first is not None)
                    else df.iat[irow, df.columns.get_loc(col)]
                )
                patches.append((irow, old))

        self.app._patch_cells(col, patches)
        self._report(errors)
        return written, len(errors)

    def _set_cell(self, irow, col, field_index, raw, df):
        """Write one cell through the SDK. Returns (ok, error_or_None, display).

        ``raw`` is the value as shown to the user (display units). It is what
        the grid keeps; the model is always written the SI value. The SI base
        frame is cached so a unit/type round-trip stays correct.
        """
        handle = df.iat[irow, df.columns.get_loc("object_id")]
        try:
            value = self._to_si(raw, col)
            value = self._resolve_reference(col, value)
            value = "" if value is None else str(value)
        except Exception as exc:
            return False, str(exc), None

        if self.app.live:
            ok, reason = self._apply(handle, field_index, value, col)
            if not ok:
                return False, reason, None

        self.app.pending[(handle, field_index)] = value
        is_ref = col in self.app.columns.get("ref_options", {})
        cache_val = raw if is_ref else value   # SI base for numeric round-trips
        self.app.reader.set_cached_value(self.app.current_type, handle, col, cache_val)
        return True, None, raw

    def _report(self, errors: list[str]):
        # Keep the clipboard buffer in sync with the freshly edited grid.
        self.app._refresh_copy_buffer()
        if errors:
            n = len(errors)
            head = errors[0] if n == 1 else f"{n} edits rejected"
            detail = "\n".join(f"- {e}" for e in errors)
            self.app._show_error(f"**{head}**\n\n{detail}")
        else:
            self.app._clear_status()

    def _apply(self, handle: str, field_index: int, value: str, col: str):
        """Return (ok, reason). Never raises."""
        obj = self.app.reader._by_handle.get(handle)
        if obj is None:
            return False, "object no longer in model (try Revert)"
        try:
            ok = obj.setString(field_index, value)
        except Exception as exc:
            return False, str(exc)
        if not ok:
            return False, self._explain_failure(field_index, value, col)
        return True, ""

    def _explain_failure(self, field_index: int, value: str, col: str) -> str:
        meta = self.app.reader._meta_by_type.get(self.app.current_type, {})
        m = meta.get(field_index)
        label = m.label if m else f"field {field_index}"
        shown = value if value != "" else "(empty)"
        if col in self.app.columns.get("ref_options", {}):
            return (
                f"{shown!r} isn't a valid target for '{label}'. "
                "Pick an existing object from the dropdown (or paste its handle)."
            )
        if m and (m.si_unit or m.ip_unit):
            return f"{shown!r} isn't a valid number for '{label}'."
        return f"the model rejected {shown!r} for '{label}'."

    def _resolve_reference(self, col: str, value):
        """Map a chosen display name to its handle for object-list fields."""
        names = self.app.columns["ref_options"].get(col)
        if names is None or value in ("", None):
            return value or ""
        h = self.app.reader.handle_for_name(value)
        # Fall through to raw text if unmatched (lets users paste a UUID directly).
        return h or value

    def _to_si(self, value, col: str):
        """Convert an IP-mode edit value back to SI before setString."""
        if self.app.units == "SI":
            return value
        if value in ("", None):
            return value or ""
        field_index = int(col.removeprefix("field_"))
        meta = self.app.reader._meta_by_type.get(self.app.current_type, {})
        m = meta.get(field_index)
        if m is None or not m.si_unit or not m.ip_unit:
            return value
        try:
            from .units import to_si as _to_si
            return _to_si(float(value), m.si_unit, m.ip_unit)
        except (ValueError, TypeError):
            return value

    def _fan_out(self, edited_row: int) -> list[int]:
        """Rows an edit spreads to. Checkbox selection stays put during a cell
        edit, so the live selection is authoritative.
        """
        sel = list(self.app.table.selection)
        if len(sel) > 1 and edited_row in sel:
            return sel
        return [edited_row]

    def _row_label(self, irow: int, df) -> str:
        try:
            name = df.iat[irow, df.columns.get_loc("object_name")]
        except Exception:
            name = ""
        return name or f"row {irow}"

    def commit(self):
        """live=False path: flush all pending edits to the SDK."""
        errors: list[str] = []
        for (handle, fi), value in self.app.pending.items():
            ok, reason = self._apply(handle, fi, value, f"field_{fi}")
            if not ok:
                errors.append(f"{handle} [{fi}]: {reason}")
        if errors:
            self.app._show_error(
                "**Some staged edits were rejected on save**\n\n"
                + "\n".join(f"- {e}" for e in errors)
            )
