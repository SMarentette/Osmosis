"""Panel-based spreadsheet editor over a live OpenStudio model.

Entry point: build_panel(model, **kw) → pn.viewable.Viewable
"""
from __future__ import annotations

from .reader import ModelReader, TOPOLOGY
from .columns import build_column_config
from .writeback import WriteBack
from .detail import format_idf_block
from .units import apply_unit_conversion


def build_panel(
    model,
    *,
    object_type: str | None = None,
    types: list[str] | None = None,
    units: str = "SI",
    live: bool = True,
    height: int = 640,
    page_size: int | None = None,
    show_topology: bool = False,
):
    try:
        import panel as pn
    except ImportError:
        raise ImportError(
            "model.panel() needs panel>=1.9 — pip install 'osmosis[panel]'"
        )
    pn.extension("tabulator")
    app = PanelApp(
        model,
        object_type=object_type,
        types=types,
        units=units,
        live=live,
        height=height,
        page_size=page_size,
        show_topology=show_topology,
    )
    return app.build()


class PanelApp:
    def __init__(
        self,
        model,
        *,
        object_type: str | None = None,
        types: list[str] | None = None,
        units: str = "SI",
        live: bool = True,
        height: int = 640,
        page_size: int | None = None,
        show_topology: bool = False,
    ):
        self.model = model
        self._types = types
        self._show_topology = show_topology
        self._initial_type = object_type
        self.units = units
        self.live = live
        self.height = height
        self.page_size = page_size
        self.pending: dict = {}
        self.table = None
        self.columns: dict = {}
        self.current_type: str | None = None
        self._jump_target: str | None = None  # handle pending a jump
        self._nav_history: list[tuple[str, str | None]] = []  # (type option, focus handle)
        self._content_col = None
        self._table_slot = 2
        self.reader = ModelReader(model, types=types, show_topology=show_topology)
        self.writeback = WriteBack(self)

        # UI widgets — populated in build()
        self._all_type_options: dict[str, str] = {}
        self.type_search = None
        self.type_select = None
        self.sidebar_toggle = None
        self._sidebar_col = None
        self.unit_toggle = None
        self.jump_btn = None
        self.back_btn = None
        self.copy_btn = None
        self.copy_buffer = None
        self.paste_btn = None
        self.paste_buffer = None
        self.paste_catcher = None
        self.top_scroll = None
        self.save_btn = None
        self.revert_btn = None
        self.delete_btn = None
        self.detail = None
        self.status = None
        self.status_close = None
        self._status_bar = None

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def build(self):
        import panel as pn

        counts = self.reader.type_counts()
        if not counts:
            return pn.pane.Markdown("No objects found in model.")

        # Options map a display label ("OS:Type  (n)") to the bare type name.
        # The widget's *value* is the type name, so it round-trips through the
        # browser untouched — encoding the count in the value (via whitespace)
        # broke selection because the listbox normalizes the value on the way
        # back, and the mismatched string was silently dropped.
        options = self._build_options(counts)
        type_names = list(options.values())
        initial = type_names[0]
        if self._initial_type and self._initial_type in type_names:
            initial = self._initial_type

        self._all_type_options = options

        self.type_search = pn.widgets.TextInput(
            placeholder="Search types…",
            sizing_mode="stretch_width",
            margin=(0, 0, 4, 0),
        )
        # Watch ``value_input`` (fires on every keystroke) rather than ``value``
        # (only fires on Enter/blur) so the list filters live as the user types.
        self.type_search.param.watch(self._filter_types, "value_input")

        self.type_select = pn.widgets.Select(
            name="",
            options=options,
            value=initial,
            size=24,
            sizing_mode="stretch_height",
        )
        self.type_select.param.watch(self._switch_type, "value")

        self.unit_toggle = pn.widgets.ToggleGroup(
            name="Units", options=["SI", "IP"], value=self.units, behavior="radio"
        )
        self.unit_toggle.param.watch(self._switch_units, "value")

        self.sidebar_toggle = pn.widgets.Button(
            name="◀", width=36, height=30, button_type="light", margin=(0, 4, 0, 0)
        )
        self.sidebar_toggle.on_click(self._toggle_sidebar)

        self.back_btn = pn.widgets.Button(
            name="← Back", button_type="light", visible=False,
            width=90, align="center",
        )
        self.back_btn.on_click(self._go_back)

        self.jump_btn = pn.widgets.Button(
            name="Jump to →", button_type="light", disabled=True,
            width=170, align="center",
        )
        self.jump_btn.on_click(self._do_jump)

        # Hidden buffer holding the grid as TSV; the Copy button copies it to
        # the clipboard in the browser (Python can't reach the clipboard).
        self.copy_buffer = pn.widgets.TextAreaInput(visible=False, height=0, width=0)
        self.copy_btn = pn.widgets.Button(
            name="Copy", button_type="light", width=80, align="center",
        )
        self.copy_btn.on_click(self._on_copy)
        self.copy_btn.js_on_click(
            args={"buf": self.copy_buffer},
            code="""
            const text = buf.value;
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text);
            } else {
                const ta = document.createElement('textarea');
                ta.value = text;
                ta.style.position = 'fixed';
                document.body.appendChild(ta);
                ta.focus(); ta.select();
                try { document.execCommand('copy'); } finally { document.body.removeChild(ta); }
            }
            """,
        )

        # Paste: a hidden buffer the browser fills from the clipboard, watched in
        # Python so the grid updates once the (async) clipboard read resolves. A
        # leading nonce guarantees the value changes — so re-pasting identical
        # clipboard contents still fires the watcher.
        self.paste_buffer = pn.widgets.TextAreaInput(visible=False, height=0, width=0)
        self.paste_buffer.param.watch(self._on_paste, "value")
        self.paste_btn = pn.widgets.Button(
            name="Paste Grid", button_type="light", width=100, align="center",
        )
        self.paste_btn.js_on_click(
            args={"buf": self.paste_buffer},
            code="""
            const stamp = Date.now() + "\\u001f";
            if (navigator.clipboard && navigator.clipboard.readText) {
                navigator.clipboard.readText()
                    .then(function(text) { buf.value = stamp + text; })
                    .catch(function(err) { buf.value = stamp + "\\u0002" + err; });
            } else {
                buf.value = stamp + "\\u0002insecure-context";
            }
            """,
        )

        # Column paste-down: a single-line cell editor collapses Excel's newlines
        # into spaces, so we catch the browser paste event directly (where the
        # newline-delimited text is still intact) and fan it down the column.
        self.paste_catcher = _build_paste_catcher(pn)
        self.paste_catcher.param.watch(self._on_paste_down, "payload")

        # A horizontal scrollbar mirrored above the grid (Tabulator only puts
        # one at the bottom of the body).
        self.top_scroll = _build_top_scrollbar(pn)

        self.save_btn = pn.widgets.Button(name="Save .osm", button_type="primary")
        self.revert_btn = pn.widgets.Button(name="Revert")
        self.delete_btn = pn.widgets.Button(name="Delete selected", button_type="danger")
        self.save_btn.on_click(self._save)
        self.revert_btn.on_click(self._revert)
        self.delete_btn.on_click(self._delete)

        self.detail = pn.pane.Markdown("", sizing_mode="stretch_width", height=180)
        self.status = pn.pane.Alert(
            "", alert_type="danger", sizing_mode="stretch_width",
            margin=(0, 0, 0, 0),
        )
        self.status_close = pn.widgets.Button(
            name="✕", width=36, button_type="light",
            margin=(0, 0, 0, 4), align="start",
        )
        self.status_close.on_click(lambda *_: self._clear_status())
        # Dismissable status bar (hidden until a message is shown).
        self._status_bar = pn.Row(
            self.status, self.status_close,
            sizing_mode="stretch_width", visible=False, margin=(0, 0, 6, 0),
        )

        self._switch_type()     # populate grid for the initial type

        toolbar = pn.Row(
            self.sidebar_toggle,
            self.unit_toggle,
            self.back_btn,
            self.jump_btn,
            pn.Spacer(sizing_mode="stretch_width"),
            self.copy_btn,
            self.paste_btn,
            self.save_btn,
            self.revert_btn,
            self.delete_btn,
        )

        self._sidebar_col = pn.Column(
            self.type_search,
            self.type_select,
            width=220,
            sizing_mode="stretch_height",
        )

        # Keep a handle to the content column and the table's slot so we can
        # swap in a freshly built Tabulator on type switch (mutating columns
        # in place leaves the frontend holding stale model refs → crashes).
        self._table_slot = 3
        self._content_col = pn.Column(
            toolbar, self._status_bar, self.top_scroll, self.table, self.detail,
            self.copy_buffer, self.paste_buffer, self.paste_catcher,
            sizing_mode="stretch_width",
        )
        self._refresh_copy_buffer()
        return pn.Row(
            self._sidebar_col,
            self._content_col,
            sizing_mode="stretch_both",
        )

    # ------------------------------------------------------------------
    # Type / unit switching
    # ------------------------------------------------------------------

    @staticmethod
    def _build_options(counts) -> dict[str, str]:
        """Map display label ``"OS:Type  (n)"`` → bare type name (the value)."""
        return {f"{t}  ({n})": t for t, n in counts}

    def _switch_type(self, *_):
        if not self.type_select or not self.type_select.value:
            return
        self.current_type = self.type_select.value
        self._render()
        self._clear_status()

    def _switch_units(self, *_):
        if self.unit_toggle is None:
            return
        value = self.unit_toggle.value
        if isinstance(value, list):
            value = value[0] if value else "SI"
        if value == self.units or self.current_type is None:
            self.units = value
            return
        self.units = value
        self._render()

    def _render(self):
        """Build a fresh table for the current type/units and swap it in.

        A new widget (rather than in-place column mutation) avoids the
        frontend ``UnknownReferenceError`` that occurs when the column schema
        changes underneath an existing Tabulator model.
        """
        import panel as pn

        otype = self.current_type
        meta = self.reader._meta_by_type[otype]
        df = self.reader.dataframe(otype)
        if self.units == "IP":
            df = apply_unit_conversion(df, meta, "SI", "IP")
        cfg = build_column_config(meta, self.reader, units=self.units)
        self.columns = cfg

        table = pn.widgets.Tabulator(df, **self._table_kwargs(cfg))
        table.on_edit(self.writeback.on_edit)
        table.on_click(self._on_click)
        self.table = table
        if self._content_col is not None:
            self._content_col[self._table_slot] = table
        self._refresh_copy_buffer()

    # ------------------------------------------------------------------
    # Click → detail pane + jump-to-reference
    # ------------------------------------------------------------------

    def _on_click(self, event):
        df = self.table.value
        if event.row >= len(df):
            return
        handle = df.iat[event.row, df.columns.get_loc("object_id")]
        obj = self.reader._by_handle.get(handle)
        if obj is None:
            return
        self.detail.object = format_idf_block(obj)

        # Reference cells: arm the explicit Jump button instead of navigating
        # away on click (auto-jump made reference cells impossible to edit).
        col = event.column
        if col in self.columns.get("ref_options", {}) and event.value:
            h = self.reader.handle_for_name(event.value)
            tgt = self.reader._by_handle.get(h) if h else None
            if tgt is not None:
                self._jump_target = h
                self.jump_btn.name = f"Jump to → {event.value}"[:40]
                self.jump_btn.disabled = False
                return
        self._jump_target = None
        self.jump_btn.name = "Jump to →"
        self.jump_btn.disabled = True

    def _do_jump(self, *_):
        h = self._jump_target
        if not h:
            return
        tgt = self.reader._by_handle.get(h)
        if tgt is None:
            return
        opt = self._option_for(tgt.iddObject().name())
        if opt:
            # Remember where we came from so the user can hop back.
            self._nav_history.append(
                (self.type_select.value, self._current_focus_handle())
            )
            self._update_back_btn()
            self._goto_type(opt, focus_handle=h)
        self._jump_target = None
        self.jump_btn.name = "Jump to →"
        self.jump_btn.disabled = True

    def _go_back(self, *_):
        if not self._nav_history:
            return
        otype, focus = self._nav_history.pop()
        self._update_back_btn()
        self._goto_type(otype, focus_handle=focus)

    def _goto_type(self, opt: str, *, focus_handle: str | None = None):
        """Navigate the sidebar to a type (the bare type name) and select a row."""
        if self.type_search is not None and (
            self.type_search.value or self.type_search.value_input
        ):
            self.type_search.value = ""
            self.type_search.value_input = ""
        self.type_select.value = opt          # triggers _switch_type → _render
        if focus_handle:
            self._select_handle(focus_handle)

    def _update_back_btn(self):
        if self.back_btn is not None:
            self.back_btn.visible = bool(self._nav_history)

    def _current_focus_handle(self) -> str | None:
        if self.table is None or not self.table.selection:
            return None
        df = self.table.value
        irow = self.table.selection[0]
        if irow < len(df):
            return df.iat[irow, df.columns.get_loc("object_id")]
        return None

    def _select_handle(self, handle: str):
        if self.table is None:
            return
        df = self.table.value
        idxs = list(df.index[df["object_id"] == handle])
        if idxs:
            self.table.selection = [int(idxs[0])]

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    def _delete(self, *_):
        if self.table is None:
            return
        df = self.table.value
        refused = []
        for irow in sorted(self.table.selection, reverse=True):
            handle = df.iat[irow, df.columns.get_loc("object_id")]
            obj = self.reader._by_handle.get(handle)
            if obj is None:
                continue
            if obj.iddObject().name() in TOPOLOGY:
                refused.append(obj.nameString() or handle)
                continue
            obj.remove()
        self.reader = ModelReader(
            self.model, types=self._types, show_topology=self._show_topology
        )
        self._nav_history.clear()
        self._update_back_btn()
        self._refresh_type_select()
        self._switch_type()     # clears status
        if refused:
            self._toast(
                f"Refused: {', '.join(refused)} — topology objects must be removed "
                "by deleting the owning HVAC component.",
                alert_type="warning",
            )

    # ------------------------------------------------------------------
    # Save / Revert
    # ------------------------------------------------------------------

    def _save(self, *_):
        path = getattr(self.model, "_path", None)
        if path is None:
            self._toast(
                "Cannot save: model has no file path. Call model.save(path) manually.",
                alert_type="warning",
            )
            return
        if not self.live:
            self.writeback.commit()
        try:
            self.model.save(path, overwrite=True)
        except Exception as exc:
            self._show_error(f"**Save failed**\n\n{exc}")
            return
        self.pending.clear()
        self._toast(f"Saved to {path}", alert_type="success")

    def _revert(self, *_):
        path = getattr(self.model, "_path", None)
        if path is None:
            self._toast("Cannot revert: model has no file path.")
            return
        from ..model import Model
        self.model = Model.load(path)
        self.pending.clear()
        self.reader = ModelReader(
            self.model, types=self._types, show_topology=self._show_topology
        )
        self._nav_history.clear()
        self._update_back_btn()
        self._refresh_type_select()
        self._switch_type()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _table_kwargs(self, cfg: dict) -> dict:
        # "checkbox" gives the visible selection column. selectableRowsRangeMode
        # "click" makes Tabulator wire shift+click range selection onto the
        # checkboxes (its default "drag" does not), so we get an obvious
        # checkbox AND shift/ctrl range selection, synced back via selection.
        kwargs: dict = dict(
            selectable="checkbox",
            configuration={"selectableRowsRangeMode": "click"},
            show_index=False,
            frozen_columns=["object_name"],
            header_filters=True,
            layout="fit_data_fill",
            height=self.height,
            titles=cfg["titles"],
            editors=cfg["editors"],
            formatters=cfg["formatters"],
            widths=cfg["widths"],
            hidden_columns=["object_id", "field_0"],
            sizing_mode="stretch_width",
        )
        if self.page_size is not None:
            kwargs["page_size"] = self.page_size
            kwargs["pagination"] = "local"
        return kwargs

    # ------------------------------------------------------------------
    # Status bar + cell helpers (used by WriteBack)
    # ------------------------------------------------------------------

    def _show_status(self, msg: str, alert_type: str):
        if self.status is None:
            return
        self.status.alert_type = alert_type
        self.status.object = msg
        if self._status_bar is not None:
            self._status_bar.visible = True

    def _show_error(self, msg: str):
        self._show_status(msg, "danger")

    def _show_info(self, msg: str):
        self._show_status(msg, "success")

    def _clear_status(self):
        if self.status is not None:
            self.status.object = ""
        if self._status_bar is not None:
            self._status_bar.visible = False

    # ------------------------------------------------------------------
    # Copy to clipboard (Excel-pasteable TSV)
    # ------------------------------------------------------------------

    def _visible_columns(self) -> list[str]:
        """Grid columns in display order, excluding the hidden key/handle cols."""
        if self.table is None:
            return []
        hidden = {"object_id", "field_0"}
        return [c for c in self.table.value.columns if c not in hidden]

    def _build_tsv(self) -> str:
        """Serialize the current grid as tab-separated values with a header row."""
        if self.table is None:
            return ""
        df = self.table.value
        cols = self._visible_columns()
        titles = self.columns.get("titles", {})

        def clean(v) -> str:
            s = "" if v is None else str(v)
            return s.replace("\t", " ").replace("\r", " ").replace("\n", " ")

        header = "\t".join(clean(titles.get(c, c)) for c in cols)
        lines = [header]
        for _, row in df.iterrows():
            lines.append("\t".join(clean(row[c]) for c in cols))
        return "\n".join(lines)

    def _refresh_copy_buffer(self):
        if self.copy_buffer is not None:
            self.copy_buffer.value = self._build_tsv()

    def _on_copy(self, *_):
        # Ensure the buffer is current, then let the button's JS do the copy.
        self._refresh_copy_buffer()
        nrows = len(self.table.value) if self.table is not None else 0
        self._toast(f"Copied {nrows} rows to clipboard — paste into Excel.",
                    alert_type="success")

    # ------------------------------------------------------------------
    # Paste from clipboard (round-trip from Excel)
    # ------------------------------------------------------------------

    def _on_paste(self, event):
        """Watcher on the hidden paste buffer the browser fills from clipboard.

        The buffer value is ``<nonce>\\x1f<clipboard text>``; ``\\x02`` after the
        separator flags a clipboard-read failure reported by the browser.
        """
        raw = event.new or ""
        sep = ""
        if sep not in raw:
            return
        payload = raw.split(sep, 1)[1]
        if payload.startswith(""):
            self._toast(
                "Couldn't read the clipboard. Allow clipboard access for this "
                "page (and use https/localhost), then try again.",
                alert_type="warning",
            )
            return
        self._apply_paste(payload)

    def _apply_paste(self, text: str):
        if self.table is None:
            return
        df = self.table.value
        cols = self._visible_columns()

        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.split("\n")
        if lines and lines[-1] == "":      # Excel appends a trailing newline
            lines = lines[:-1]
        if not lines:
            self._toast("Clipboard is empty — nothing to paste.", alert_type="warning")
            return

        # Drop the header row if it matches the grid's copied header. (Pasting a
        # bare data block without a header is also accepted.)
        titles = self.columns.get("titles", {})
        expected_header = "\t".join(self._clean_cell(titles.get(c, c)) for c in cols)
        if lines[0] == expected_header:
            lines = lines[1:]

        if len(lines) != len(df):
            self._toast(
                f"Paste size mismatch — clipboard has {len(lines)} data row(s), "
                f"the grid has {len(df)}. No changes made.",
                alert_type="warning",
            )
            return

        ncols = len(cols)
        rows = [line.split("\t") for line in lines]
        if any(len(r) > ncols for r in rows):
            self._toast(
                f"Paste shape mismatch — clipboard has more than {ncols} column(s). "
                "No changes made.",
                alert_type="warning",
            )
            return

        patches_by_col: dict[str, list[tuple[int, object]]] = {}
        errors: list[str] = []
        changed = 0
        for irow, cells in enumerate(rows):
            for cidx, col in enumerate(cols):
                if not col.startswith("field_"):
                    continue            # object_name / object_type are read-only
                new_val = cells[cidx] if cidx < len(cells) else ""
                current = self._clean_cell(df.iat[irow, df.columns.get_loc(col)])
                if new_val == current:
                    continue
                field_index = int(col.removeprefix("field_"))
                ok, err, display = self.writeback._set_cell(
                    irow, col, field_index, new_val, df
                )
                if ok:
                    patches_by_col.setdefault(col, []).append((irow, display))
                    changed += 1
                else:
                    label = self.writeback._row_label(irow, df)
                    errors.append(f"{label} [{titles.get(col, col)}]: {err}")

        for col, updates in patches_by_col.items():
            self._patch_cells(col, updates)
        self._refresh_copy_buffer()

        if errors:
            head = errors[0] if len(errors) == 1 else f"{len(errors)} pasted cells rejected"
            detail = "\n".join(f"- {e}" for e in errors)
            note = f" {changed} other cell(s) updated." if changed else ""
            self._show_error(f"**{head}**{note}\n\n{detail}")
        elif changed:
            self._toast(f"Pasted {changed} changed cell(s) into the grid.",
                        alert_type="success")
        else:
            self._toast("Clipboard matched the grid — no values changed.",
                        alert_type="primary")

    @staticmethod
    def _clean_cell(v) -> str:
        s = "" if v is None else str(v)
        return s.replace("\t", " ").replace("\r", " ").replace("\n", " ")

    def _on_paste_down(self, event):
        """Browser paste over an editing cell — fill the column downward.

        Payload is ``<nonce>\\x1f<field>\\x1f<row name>\\x1f<clipboard text>``,
        set by the paste catcher when a multi-line value is pasted into a cell.
        """
        raw = event.new or ""
        parts = raw.split("\x1f", 3)
        if len(parts) < 4:
            return
        _, col, name, text = parts
        if self.table is None or not col.startswith("field_"):
            return

        df = self.table.value
        matches = list(df.index[df["object_name"] == name])
        if not matches:
            self._toast(
                "Couldn't locate the pasted row — paste into a named object's "
                "cell, or use Paste Grid for a full-grid paste.",
                alert_type="warning",
            )
            return

        written, rejected = self.writeback.paste_column(col, int(matches[0]), text)
        # On rejection, paste_column already showed the error; don't clobber it.
        if written and not rejected:
            self._toast(f"Filled {written} row(s) down the column.",
                        alert_type="success")

    def _revert_cell(self, irow: int, col: str, old):
        self._patch_cells(col, [(irow, old)])

    def _patch_cells(self, col: str, updates: list[tuple[int, object]]):
        """Write values into grid cells without re-triggering on_edit."""
        if self.table is None or not updates:
            return
        try:
            self.table.patch({col: list(updates)})
        except Exception:
            df = self.table.value
            cidx = df.columns.get_loc(col)
            for irow, value in updates:
                df.iat[irow, cidx] = value
            self.table.value = df

    def _option_for(self, otype: str) -> str | None:
        """The selectable value for a type name, or None if it isn't listed."""
        return otype if otype in self.type_select.options.values() else None

    def _refresh_type_select(self):
        """Rebuild the type sidebar after structural changes (delete, revert)."""
        options = self._build_options(self.reader.type_counts())
        self._all_type_options = options
        current = self.type_select.value
        # Re-apply the active search filter if any.
        query = self._search_query()
        filtered = (
            {l: v for l, v in options.items() if query in l.lower()}
            if query else options
        )
        self.type_select.options = filtered
        values = list(filtered.values())
        if current not in values:
            self.type_select.value = values[0] if values else None

    def _toggle_sidebar(self, *_):
        expanded = self._sidebar_col.visible
        self._sidebar_col.visible = not expanded
        self.sidebar_toggle.name = "▶" if expanded else "◀"

    def _search_query(self) -> str:
        """Current search text (live ``value_input``, falling back to ``value``)."""
        if self.type_search is None:
            return ""
        text = self.type_search.value_input or self.type_search.value or ""
        return text.strip().lower()

    def _filter_types(self, *_):
        query = self._search_query()
        if query:
            filtered = {
                l: v for l, v in self._all_type_options.items() if query in l.lower()
            }
        else:
            filtered = dict(self._all_type_options)
        current = self.type_select.value
        self.type_select.options = filtered
        values = list(filtered.values())
        if values:
            # When a search is active, jump to the first match so typing navigates
            # the list. When clearing the search, restore the previous selection.
            if query:
                self.type_select.value = values[0]
            else:
                self.type_select.value = current if current in values else values[0]

    def _toast(self, msg: str, alert_type: str = "primary"):
        self._show_status(msg, alert_type)


def _build_paste_catcher(pn):
    """Invisible component that forwards Excel-style column pastes to Python.

    A single document-level ``paste`` listener (installed once) inspects the
    cell being edited: if a multi-line value is pasted, it grabs the raw
    newline-delimited text — before the single-line ``<input>`` collapses the
    newlines into spaces — together with the cell's field and the row's Name,
    and writes them into ``payload``. The app watches ``payload`` and fills the
    column downward from that row.
    """
    import param

    class PasteCatcher(pn.reactive.ReactiveHTML):
        payload = param.String(default="")

        _template = '<div id="catcher" style="display:none"></div>'
        _scripts = {
            "render": r"""
            const SEP = '';
            if (!window.__osmosisPasteData) {
                document.addEventListener('paste', function(e) {
                    const d = window.__osmosisPasteData;
                    if (!d) return;
                    const active = document.activeElement;
                    if (!active || !active.closest) return;
                    const cell = active.closest('.tabulator-cell');
                    if (!cell) return;
                    const field = cell.getAttribute('tabulator-field');
                    if (!field || field.indexOf('field_') !== 0) return;
                    const cd = e.clipboardData || window.clipboardData;
                    const text = cd ? cd.getData('text') : '';
                    if (!text || !/[\r\n]/.test(text)) return;  // single value: native
                    e.preventDefault();
                    const row = cell.closest('.tabulator-row');
                    let name = '';
                    if (row) {
                        const nc = row.querySelector(
                            ".tabulator-cell[tabulator-field='object_name']");
                        if (nc) name = nc.textContent;
                    }
                    d.payload = Date.now() + SEP + field + SEP + name + SEP + text;
                    if (active.blur) active.blur();
                }, true);
            }
            window.__osmosisPasteData = data;
            """,
        }

    return PasteCatcher(width=0, height=0, margin=0)


def _build_top_scrollbar(pn):
    """A slim horizontal scrollbar that mirrors the grid's bottom one, on top.

    Tabulator only renders its horizontal scrollbar at the bottom of the body,
    so on a tall grid you must scroll all the way down to pan sideways. This
    component sits just above the table and stays scroll-synced with the
    Tabulator body (``.tabulator-tableholder``), in both directions. It re-binds
    on every type switch (the body element is replaced) and hides itself when
    the grid isn't wider than its viewport.
    """
    class TopScrollbar(pn.reactive.ReactiveHTML):
        _template = (
            '<div id="bar" class="osm-topscroll" '
            'style="overflow-x:auto;overflow-y:hidden;height:14px;width:100%">'
            '<div id="inner" style="height:1px"></div></div>'
        )
        _scripts = {
            "render": r"""
            // Panel renders each component in its own shadow root, so a plain
            // document query can't see the Tabulator body. Walk shadow roots.
            function deepFindHolder() {
                let found = null;
                (function walk(root) {
                    if (found) return;
                    const hit = root.querySelector('.tabulator-tableholder');
                    if (hit) { found = hit; return; }
                    root.querySelectorAll('*').forEach(function(e) {
                        if (!found && e.shadowRoot) walk(e.shadowRoot);
                    });
                })(document);
                return found;
            }
            let holder = null;
            function onHolderScroll() {
                if (holder && bar.scrollLeft !== holder.scrollLeft) {
                    bar.scrollLeft = holder.scrollLeft;
                }
            }
            function bindAndSync() {
                // Re-locate only when the body is gone (initial load, or the
                // table was swapped out on a type switch) — cheap on every tick.
                if (!holder || !holder.isConnected) {
                    holder = deepFindHolder();
                    if (holder) holder.addEventListener('scroll', onHolderScroll);
                }
                if (holder) {
                    inner.style.width = holder.scrollWidth + 'px';
                    const overflow = holder.scrollWidth > holder.clientWidth + 1;
                    bar.style.display = overflow ? 'block' : 'none';
                } else {
                    bar.style.display = 'none';
                }
            }
            bar.addEventListener('scroll', function() {
                if (holder && holder.scrollLeft !== bar.scrollLeft) {
                    holder.scrollLeft = bar.scrollLeft;
                }
            });
            setInterval(bindAndSync, 350);
            bindAndSync();
            """,
        }

    return TopScrollbar(sizing_mode="stretch_width", height=14, margin=(0, 0, 0, 0))
