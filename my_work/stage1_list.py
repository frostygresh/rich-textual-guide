"""Warframe Mod Searcher — Interactive Filterable SelectionList in Textual.

Displays Warframe mod records (``list[dict]``) in a two-column Textual
``SelectionList`` (mod name + mod type), with a top filter bar combining
live name search (``Input``) and mod-type filtering (``Select``), plus a
toggleable bottom debug log (``RichLog``).

Key Textual concepts used here:
- Subclassing ``textual.app.App[None]`` and loading external styles via ``CSS_PATH``
- Defining keyboard shortcuts with ``BINDINGS: ClassVar[list[BindingType]]``
- Composing nested layouts with ``Header``, ``Horizontal``, ``Vertical``,
  ``Input``, ``Select``, ``SelectionList``, ``RichLog``, and ``Footer``
- Populating ``Select`` options dynamically from record data (``_fields_options``)
- Combining multiple filter controls in one ``_apply_filter()`` method via
  stacked ``@on(...)`` event handlers while preserving checked items across filters

Run with:
    python my_work/stage1_list.py
"""

from __future__ import annotations

# Standard modules
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

# Modules needing to be installed via pip
import requests
from rich.console import Group, RenderableType
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Footer,
    Header,
    Input,
    RichLog,
    Select,
    SelectionList,
    Static,
)

# Splits raw WFCD stat strings on literal "\n", real newlines, or <LINE_SEPARATOR>.
SPLIT_LINE_REGEX = re.compile(r"(?:\\n|\n)+")
# Matches leading multiplier/value + optional unit + stat label
# (e.g., "+15% Damage", "+5m Loot Radar", "+2.5s Combo Duration", "x1.1 Damage to Grineer").
STAT_REGEX = re.compile(
    r"^(x)?([+-]?\d+(?:\.\d+)?)(%|m|s|x|/s)?\s+(.*)$",
    re.IGNORECASE,
)
# Matches Warframe icon/formatting tags like <DT_FIRE_COLOR> or <LOWER_IS_BETTER>.
TAG_REGEX = re.compile(r"<([^>]+)>")
# Matches standalone numeric tokens (with optional sign/unit) inside descriptive text
# so multi-rank descriptions can be grouped under one normalized template.
EMBEDDED_NUM_REGEX = re.compile(
    r"(?<!\w)[+-]?x?\d+(?:\.\d+)?(?:%|m|s|x|/s)?",
    re.IGNORECASE,
)

# Maps Warframe elemental/damage tags to Rich display styles for the detail panel.
# These color choices are best guess, so if you want different colors, change them here.
# https://rich.readthedocs.io/en/stable/appendix/colors.html
TAG_STYLES: dict[str, str] = {
    "DT_FIRE_COLOR": "orange1",
    "DT_FREEZE_COLOR": "cyan",
    "DT_ELECTRICITY_COLOR": "bright_magenta",
    "DT_POISON_COLOR": "green",
    "DT_CORROSIVE_COLOR": "chartreuse2",
    "DT_VIRAL_COLOR": "magenta",
    "DT_RADIATION_COLOR": "yellow",
    "DT_MAGNETIC_COLOR": "dodger_blue1",
    "DT_EXPLOSION_COLOR": "red1",
    "DT_GAS_COLOR": "spring_green3",
    "DT_SLASH_COLOR": "indian_red1",
    "DT_IMPACT_COLOR": "steel_blue1",
    "DT_PUNCTURE_COLOR": "khaki1",
    "DT_SENTIENT": "bright_cyan",
    "DT_RADIANT_COLOR": "bright_yellow",
}

# Type aliases for the scalar values and dictionary records in our list.
# These just make the code easier to read and understand.
# A single value that can be of type string, integer, float, or boolean.
FormValue = str | int | float | bool
# A dictionary representing a single mod.
FormRecord = dict[str, FormValue]


# Our main app class
class WarframeModSearchApp(App[None]):
    """Interactive Textual app to search, filter, and select mod records.

    Displays each record in a two-column ``SelectionList`` (name + type),
    filtered live by both a text search ``Input`` and a mod-type ``Select``
    dropdown. Subclasses ``textual.app.App[None]``, where ``None`` specifies
    the return type of ``App.run()``.

    Args:
        initial_records: Non-empty list of flat dictionaries mapping field
            names (``str``) to scalar values (``str | int | float | bool``).
            Copied internally so caller data is never mutated.

    Raises:
        ValueError: If ``initial_records`` is empty.

    Attributes:
        TITLE: Application title displayed in the ``Header`` widget.
        SUB_TITLE: Subtitle displayed next to ``TITLE`` in the ``Header``.
        CSS_PATH: External TCSS stylesheet loaded relative to this file.
        BINDINGS: Keyboard shortcuts displayed in ``Footer`` and the Command
            Palette.
    """

    TITLE = "Warframe Mod Searcher"
    SUB_TITLE = "Displaying a list of Warframe mods"
    CSS_PATH = "stage1_list.tcss"

    # keyboard shortcuts - this is how you define keyboard shortcuts in Textual
    # the first element is the key to press, the second element is the action to perform
    # the third element is the description of the action
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+d", "toggle_debug", "Debug"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, initial_records: list[FormRecord]) -> None:
        """Initialize the app with shallow copies of ``initial_records``.

        Args:
            initial_records: Non-empty list of dictionaries to display.

        Raises:
            ValueError: If ``initial_records`` is empty.
        """
        if not initial_records:
            raise ValueError("initial_records must contain at least one dictionary.")
        # Run the parent class initializer. Textual needs it to initialize itself.
        super().__init__()
        # create a copy of the initial records so we don't modify the original
        self._records: list[FormRecord] = [dict(rec) for rec in initial_records]
        # Maps visible SelectionList indexes to indexes in ``self._records``
        # Initially, all records are visible, so the filtered indices are just the range of the records.
        self._filtered_indices: list[int] = list(range(len(self._records)))
        # Track selected record indices (in ``self._records``)
        # Initially no records are selected. set() creates an empty set.
        self._selected_indices: set[int] = set()

    def compose(self) -> ComposeResult:
        """Build the widget tree: Header, filter bar, item list, debug log, and Footer.

        Yields:
            Top-level widgets in vertical display order (``Header``,
            ``#filter-bar``, ``#workspace``, ``#debug-log``, and ``Footer``).
        """
        yield Header(show_clock=True)

        # This is the filter bar at the top that allows us to type in a string to search on or to filter on
        # the available pulldowns.
        with Horizontal(id="filter-bar"):
            # Text input for live case-insensitive substring filtering by mod name.
            yield Input(
                placeholder="Filter items by any value (Ctrl+F)...",
                id="filter-input",
            )
            # Dropdown populated with all unique "type" values from `self._records`;
            # starts on "ALL" and disallows blank selection so a valid filter is always set.
            yield Select(
                self._fields_options("type", "All Types"),
                value="ALL",
                allow_blank=False,
                id="type-filter",
                classes="filter-select",
            )

        # Our main window that is broken into a left and right pane.
        with Horizontal(id="workspace"):
            # creates a list of tuples that can be added to the selection list
            # each tuple contains the label to display, the value to store, and whether it's checked
            items = [
                (self._record_label(i, rec), i, False)
                for i, rec in enumerate(self._records)
            ]
            # creates the selection list and sets the border title
            # Creates a SelectionList widget. The `*items` unpacks the list of tuples.
            # `id="record-list"` gives the widget a unique identifier.
            selection_list = SelectionList[int](*items, id="record-list")
            selection_list.border_title = f"Items ({len(self._records)}) — 0 selected"
            yield selection_list

            # Right column: stacks `#selected-view` (shown only when 1+ mods are
            # checked) directly above `#detail-view` (the highlighted mod).
            with Vertical(id="right-pane"):
                # This is the scrollable area for the selected mods.
                selected_view = VerticalScroll(id="selected-view")
                selected_view.border_title = "Selected Mods"
                with selected_view:
                    yield Static(id="selected-content")

                # Scrollable detail pane displaying the highlighted item's info.
                detail_view = VerticalScroll(id="detail-view")
                detail_view.border_title = "Details"
                with detail_view:
                    yield Static(id="detail-json")

        # Scrollable debug message bar at the bottom (right above Footer).
        # Call `self.debug("...")` anywhere in the app to print messages here.
        debug_log = RichLog(markup=True, highlight=True, id="debug-log")
        debug_log.border_title = "Debug"
        debug_log.display = False
        yield debug_log

        yield Footer()

    # Textual calls `on_mount()` automatically once every widget yielded by
    # `compose()` has been mounted into the DOM. It is needed because widgets
    # do not exist yet during `__init__()` (and aren't mounted yet during
    # `compose()`), so DOM lookups and initial keyboard focus must happen here.
    def on_mount(self) -> None:
        """Highlight and focus the first list item once the DOM is mounted."""
        # Look up the mounted SelectionList by its `#record-list` ID selector;
        # passing `SelectionList` verifies its type at runtime and in editors.
        selection_list = self.query_one("#record-list", SelectionList)
        # Pre-select the first row (0-based index) on startup.
        selection_list.highlighted = 0
        # Give the list keyboard focus so Up/Down arrows and Space (to check
        # items) work immediately without clicking or pressing Tab first.
        selection_list.focus()
        # Show the initially highlighted record's JSON in `#detail-view` and
        # hide `#selected-view` until at least one mod is checked.
        self._update_selected_view()
        self._show_detail(self._filtered_indices[0] if self._filtered_indices else None)
        self.debug(f"Loaded {len(self._records)} records.")

    def _record_label(self, index: int, record: FormRecord) -> Text:
        """Build a two-column label (name + type) for one row in ``SelectionList``.

        Args:
            index: Zero-based position of ``record`` in ``self._records``.
            record: Dictionary containing mod fields such as ``"name"`` and ``"type"``.

        Returns:
            Rich ``Text`` with a fixed-width name column followed by a dimmed
            ``type`` column.
        """
        # Use the name field of the dictionary if it exists, otherwise use f"Record {index + 1}"
        name = str(record.get("name") or f"Record {index + 1}")
        # The warframe mod type as a second column next to its name
        mod_type = str(record.get("type") or "")

        # Pad (and truncate if needed) the name so the type column aligns across rows.
        col_width = 32
        # If the screen isn't wide enough to display the full name, truncate it.
        if len(name) > col_width - 1:
            name = name[: col_width - 2] + "…"

        label = Text()
        # Create name column with a width of col_width that is left aligned.
        label.append(f"{name:<{col_width}}")
        # Create type column that is left aligned and styled with dim.S
        label.append(mod_type, style="dim")
        return label

    def _fields_options(self, field: str, all_label: str) -> list[tuple[str, str]]:
        """Build sorted ``(label, value)`` tuples for a filter ``Select`` widget.

        Args:
            field: Dictionary key on each record to collect distinct values from
                (for example, ``"type"``).
            all_label: Display label for the default ``"ALL"`` catch-all option.

        Returns:
            List of ``(label, value)`` pairs starting with ``(all_label, "ALL")``,
            followed by each unique non-empty value found in ``self._records``.
        """
        # Collect unique, non-empty string values for `field` across all records,
        # then sort them alphabetically so the dropdown is easy to scan.
        unique_values: set[str] = set()
        for rec in self._records:
            raw = rec.get(field)
            if raw is None:
                continue
            text = str(raw).strip()
            if text:
                unique_values.add(text)

        values = sorted(unique_values)
        # Textual's `Select` expects a list of `(display_label, option_value)`
        # 2-tuples. Start with the catch-all option, then append each value.
        # Initialize options with the ALL option first
        options: list[tuple[str, str]] = [(all_label, "ALL")]
        # Add each unique value to the options list
        for value in values:
            options.append((value, value))
        return options

    def debug(self, message: object) -> None:
        """Write a timestamped debug message to the bottom ``#debug-log`` bar.

        Args:
            message: String (Rich markup supported) or any Python object
                (dicts, lists, numbers, etc.) to inspect at runtime.
        """
        log = self.query_one("#debug-log", RichLog)
        ts = datetime.now().strftime("%H:%M:%S")
        if isinstance(message, str):
            log.write(f"[dim]{ts}[/] {message}")
        else:
            log.write(f"[dim]{ts}[/] {message!r}")

    def action_toggle_debug(self) -> None:
        """Show or hide the bottom debug bar (bound to ``Ctrl+D``)."""
        log = self.query_one("#debug-log", RichLog)
        log.display = not log.display

    # `@property` lets callers read `app.selected_records` like a regular
    # attribute instead of calling a method. It reads from `self._selected_indices`
    # (rather than `SelectionList.selected`) so items you checked before
    # filtering are still included even when hidden by `#filter-input` or `#type-filter`.
    @property
    def selected_records(self) -> list[FormRecord]:
        """Return all dictionaries currently checked in ``SelectionList``.

        Returns:
            List of selected dictionaries ordered by their original position
            in ``self._records`` (because ``sorted()`` puts the unordered
            ``self._selected_indices`` set back in index order).
        """
        return [self._records[i] for i in sorted(self._selected_indices)]

    def _show_detail(self, record_idx: int | None) -> None:
        """Render the highlighted record's metadata and parsed rank stats.

        Args:
            record_idx: Index into ``self._records`` for the item to display,
                or ``None`` when the filtered list is empty.
        """
        # Get references to the two detail widgets
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_json = self.query_one("#detail-json", Static)

        # If no record is selected, clear the detail view.
        if record_idx is None:
            detail_view.border_title = "Details"
            detail_json.update("[dim]No matching items.[/]")
            return

        # Get the currently selected record
        record = self._records[record_idx]
        name = record.get("name") or f"Record {record_idx + 1}"
        detail_view.border_title = f"Details — {name}"
        general_info = self.show_general_info(record)
        parsed_stats = parse_level_stats(record.get("levelStats"))
        breakdown_table = self.build_mods_breakdown_table(
            [(record, parsed_stats)], show_mod_column=False
        )
        detail_json.update(
            Group(
                general_info,
                "",
                Rule("Stat Breakdown", style="dim"),
                breakdown_table,
            )
        )
        detail_view.scroll_home(animate=False)

    def _update_selected_view(self) -> None:
        """Show and refresh ``#selected-view`` when 1+ mods are checked, else hide it."""
        selected_view = self.query_one("#selected-view", VerticalScroll)
        selected_mods = self.selected_records
        # If no mods selected, make the view disappear
        if not selected_mods:
            selected_view.display = False
            # Nothing to view in that panel, so just stop here
            return

        # Update the title of the panel to inclusde the mod select count
        selected_view.border_title = f"Selected Mods ({len(selected_mods)})"
        self.query_one("#selected-content", Static).update(
            self.build_selected_mods_view(selected_mods)
        )
        # We got one or more mods selected, so make the view visible.
        selected_view.display = True

    def build_selected_mods_view(
        self, selected_mods: list[FormRecord]
    ) -> RenderableType:
        """Build a Rich renderable summarizing the currently selected mods.

        Displays the names of all checked mods, a deduplicated summary of the
        affected stat names (highlighting overlaps with ``(xN)``), and a
        breakdown table listing each selected mod, its rank range, each
        affected stat/effect, and the stat change at every rank.

        Args:
            selected_mods: List of checked mod dictionaries from
                ``self.selected_records``.

        Returns:
            A Rich renderable displaying the selected mod names, affected stat
            summary, and per-mod rank breakdown table, or a dimmed ``None``
            placeholder when no mods are selected.
        """
        if not selected_mods:
            return Text.assemble(("Selected Mods: ", "bold"), ("None", "dim"))

        # Parse each selected mod's levelStats once and reuse for both the
        # affected-stats summary and the per-mod breakdown table.
        parsed_mods = [
            (mod, parse_level_stats(mod.get("levelStats"))) for mod in selected_mods
        ]

        selected_names = [str(mod.get("name") or "Unnamed") for mod, _ in parsed_mods]
        selected_line = Text.assemble(
            ("Selected Mods: ", "bold"),
            (", ".join(selected_names), "cyan"),
        )

        # Collect unique stat names across all selected mods in order, counting
        # how many selected mods affect each stat.
        stat_counts: dict[str, int] = {}
        for _, parsed in parsed_mods:
            for stat_name in parsed["stat_names"]:
                stat_counts[stat_name] = stat_counts.get(stat_name, 0) + 1

        if stat_counts:
            formatted_stats = [
                f"{stat} (x{count})" if count > 1 else stat
                for stat, count in stat_counts.items()
            ]
            stats_line = Text.assemble(
                ("Affected Stats: ", "bold"),
                (", ".join(formatted_stats), "green"),
            )
        else:
            stats_line = Text.assemble(
                ("Affected Stats: ", "bold"),
                ("None", "dim"),
            )

        table = self.build_mods_breakdown_table(parsed_mods, show_mod_column=True)

        return Group(
            selected_line,
            stats_line,
            "",
            Rule("Selected Mods Breakdown", style="dim"),
            table,
        )

    def build_mods_breakdown_table(
        self,
        parsed_mods: list[tuple[FormRecord, dict[str, Any]]],
        *,
        show_mod_column: bool = True,
    ) -> Table:
        """Build a Rich breakdown table for one or more parsed mods.

        Shared by ``build_selected_mods_view()`` (multiple checked mods, with
        the ``Mod`` column shown) and ``_show_detail()`` (the single
        highlighted mod, with ``show_mod_column=False`` since the mod name is
        already in the panel title and metadata grid).

        Args:
            parsed_mods: List of ``(mod_record, parsed_level_stats)`` pairs
                where ``parsed_level_stats`` comes from
                :func:`parse_level_stats`.
            show_mod_column: When ``True``, includes a leading ``Mod`` column;
                set to ``False`` for a single-mod breakdown view.

        Returns:
            A Rich ``Table`` listing each mod's applicable rank range, affected
            stat/effect names, and per-rank stat changes.
        """
        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            pad_edge=False,
            expand=True,
        )
        if show_mod_column:
            table.add_column("Mod", style="bold cyan", no_wrap=True)
        table.add_column("Ranks", style="dim", no_wrap=True)
        table.add_column("Stat", no_wrap=False)
        table.add_column("Stat Change by Rank", ratio=2)

        # Dynamic stats per mod
        for mod_idx, (mod, parsed) in enumerate(parsed_mods):
            mod_name = str(mod.get("name") or "Unnamed")
            has_ranks = bool(parsed["by_rank"])
            max_rank: int = parsed["max_rank"]
            ranks_label = (
                f"R0–R{max_rank}"
                if has_ranks and max_rank > 0
                else ("R0" if has_ranks else "—")
            )

            by_stat: dict[str, dict[str, Any]] = parsed["by_stat"]
            effects: list[dict[str, Any]] = parsed["effects"]

            mod_rows: list[tuple[Text, Text]] = []

            # 1. Numeric stats affected by this mod across each of its ranks.
            for stat_label, meta in by_stat.items():
                stat_cell = Text(stat_label, style=_style_for_tags(meta["tags"]))
                if meta["lower_is_better"]:
                    stat_cell.append(" ↓", style="dim")

                changes_cell = Text()
                # Output rank-by-rank, comma-separated
                for rank in range(max_rank + 1):
                    if rank > 0:
                        changes_cell.append(", ", style="dim")
                    changes_cell.append(f"R{rank}: ", style="dim")
                    val = meta["values"].get(rank)
                    if val is None:
                        changes_cell.append("—", style="dim")
                    else:
                        formatted = _format_stat_value(val, meta["unit"])
                        val_style = (
                            "yellow" if val < 0 and not meta["lower_is_better"] else ""
                        )
                        changes_cell.append(formatted, style=val_style)

                mod_rows.append((stat_cell, changes_cell))

            # 2. Descriptive or multi-scaling effects (e.g., augment mods).
            for effect in effects:
                effect_style = _style_for_tags(effect["tags"])
                stat_cell = Text(
                    effect["condition"] or "Effect",
                    style=effect_style or "italic",
                )
                rank_values: dict[int, list[str]] = effect["rank_values"]
                changes_cell = Text()
                if rank_values:
                    for pos, (rank, tokens) in enumerate(rank_values.items()):
                        if pos > 0:
                            changes_cell.append(", ", style="dim")
                        changes_cell.append(f"R{rank}: ", style="dim")
                        changes_cell.append(" / ".join(tokens), style=effect_style)
                else:
                    latest_rank = max(effect["by_rank"])
                    changes_cell.append(
                        effect["by_rank"][latest_rank], style=effect_style
                    )
                mod_rows.append((stat_cell, changes_cell))

            # 3. Fallback row if the mod has no parsed stats or effects.
            if not mod_rows:
                mod_rows.append(
                    (Text("—", style="dim"), Text("No rank stats", style="dim"))
                )

            is_last_mod = mod_idx == len(parsed_mods) - 1
            for row_idx, (stat_cell, changes_cell) in enumerate(mod_rows):
                row_values: list[str | Text] = []
                if show_mod_column:
                    row_values.append(mod_name if row_idx == 0 else "")
                row_values.extend(
                    [
                        ranks_label if row_idx == 0 else "",
                        stat_cell,
                        changes_cell,
                    ]
                )
                table.add_row(
                    *row_values,
                    end_section=(not is_last_mod and row_idx == len(mod_rows) - 1),
                )

        return table

    def build_stats_view(self, parsed_stats: dict[str, Any]) -> RenderableType:
        """Format parsed ``levelStats`` into Rich tables and effect summaries.

        Args:
            parsed_stats: Dictionary returned by :func:`parse_level_stats`.

        Returns:
            A Rich renderable containing a per-rank stat table (for numeric
            stats), an effects section (for augment/narrative lines), or a
            dimmed placeholder when the mod has no rank stats.
        """
        by_stat: dict[str, dict[str, Any]] = parsed_stats["by_stat"]
        effects: list[dict[str, Any]] = parsed_stats["effects"]
        max_rank: int = parsed_stats["max_rank"]

        if not by_stat and not effects:
            return Text("No rank stats available.", style="dim")

        sections: list[RenderableType] = []

        # 1. Numeric stats table: ranks as rows so 10-rank mods stay narrow and readable.
        if by_stat:
            sections.append(Rule("Stats by Rank", style="dim"))
            table = Table(
                show_header=True, header_style="bold", box=None, pad_edge=False
            )
            table.add_column("Rank", style="bold dim", justify="right")

            stat_items = list(by_stat.items())
            # Dynamic stat columns
            for stat_label, meta in stat_items:
                header = Text(stat_label, style=_style_for_tags(meta["tags"]))
                if meta["lower_is_better"]:
                    header.append(" ↓", style="dim")
                table.add_column(header, justify="left")

            # Dynamic rows per rank
            for rank in range(max_rank + 1):
                row_cells: list[str] = [f"R{rank}"]
                for _, meta in stat_items:
                    val = meta["values"].get(rank)
                    row_cells.append(
                        _format_stat_value(val, meta["unit"])
                        if val is not None
                        else "—"
                    )
                table.add_row(*row_cells)

            # Return a list of Rich types using unpacking
            sections.append(table)

        # 2. Descriptive / augment / multi-scaling effects grouped across ranks.
        if effects:
            if sections:
                sections.append("")
            sections.append(Rule("Effects", style="dim"))

            # Dynamic effects list
            for idx, effect in enumerate(effects):
                if idx > 0:
                    sections.append("")

                style = _style_for_tags(effect["tags"])
                # Display the highest-rank phrasing as the headline description.
                latest_rank = max(effect["by_rank"])
                desc_text = Text()
                if effect["condition"]:
                    desc_text.append(f"{effect['condition']}: ", style="bold")
                desc_text.append(effect["by_rank"][latest_rank], style=style)
                if effect["lower_is_better"]:
                    desc_text.append(" (lower is better)", style="dim")
                sections.append(desc_text)

                # If embedded values change across ranks, show a compact rank table.
                rank_values: dict[int, list[str]] = effect["rank_values"]
                if rank_values:
                    ef_table = Table(
                        show_header=True,
                        header_style="bold dim",
                        box=None,
                        pad_edge=False,
                    )
                    ef_table.add_column("Rank", style="bold dim", justify="right")
                    ef_table.add_column("Scaling")
                    for rank, tokens in rank_values.items():
                        ef_table.add_row(f"R{rank}", ", ".join(tokens))
                    sections.append(ef_table)

        return Group(*sections)

    def show_general_info(self, warframe_mod: dict[str, Any]) -> Table:
        """Build a two-column Rich grid summarizing a mod's core metadata.

        Includes ``Name``, ``Rarity``, ``Type``, ``Polarity``, and
        ``Description`` rows, omitting any field whose value is ``None``.

        Args:
            warframe_mod: Dictionary representing a single Warframe mod record.

        Returns:
            A borderless Rich ``Table`` grid with bold dimmed field labels in
            the left column and stringified values in the right column.
        """
        # `padding=(vertical, horizontal)` sets cell spacing inside the grid:
        # 0 lines above/below each row (compact rows) and 1 space left/right per
        # cell to separate the label and value columns (outer edges stay flush
        # because `Table.grid()` defaults to `pad_edge=False`).
        grid = Table.grid(padding=(0, 1))
        grid.add_column(style="bold dim")
        grid.add_column()

        fields = [
            ("Name", warframe_mod.get("name")),
            ("Rarity", warframe_mod.get("rarity")),
            ("Type", warframe_mod.get("type")),
            ("Polarity", warframe_mod.get("polarity")),
            ("Description", warframe_mod.get("description")),
            ("Compatiblity Type", warframe_mod.get("compatName")),
        ]
        for label, value in fields:
            if value is not None:
                grid.add_row(f"{label}:", str(value))
        return grid

    def _apply_filter(self) -> None:
        """Filter ``#record-list`` using both ``#filter-input`` and ``#type-filter``.

        Reads the current search text (case-insensitive substring match against
        each record's ``"name"`` field) and the selected mod type (exact match
        against ``"type"``, or ``"ALL"`` to include every type). Rebuilds
        ``#record-list`` with matching rows while preserving checked states from
        ``self._selected_indices``, then refreshes the border title counts.
        """
        # Read the current state of both filter controls directly from the DOM.
        filter_text = self.query_one("#filter-input", Input).value.strip().lower()
        selected_type = self.query_one("#type-filter", Select).value

        # Build the list of original `self._records` indices that pass BOTH filters.
        # Parentheses around the `or` clauses are required because `and` binds
        # tighter than `or` in Python.
        self._filtered_indices = [
            i
            for i, rec in enumerate(self._records)
            if (
                # Name filter: pass everything when empty, else match substring in "name".
                not filter_text or filter_text in str(rec.get("name") or "").lower()
            )
            and (
                # Type filter: pass everything on "ALL", else match exact "type" value.
                selected_type == "ALL"
                or str(rec.get("type") or "").strip() == selected_type
            )
        ]

        # Clear the list and rebuild the list from the filtered indices.
        # query_one, clear_options, add_options are all methods of the SelectionList widget
        # query_one finds the first widget that matches the selector
        selection_list = self.query_one("#record-list", SelectionList)
        # clear_options clears all options from the list
        selection_list.clear_options()
        # `add_options` repopulates the SelectionList from a list of 3-tuples:
        # `(label, value, initial_state)`, built here with a list comprehension.
        selection_list.add_options(
            [
                (
                    # 1. Label: text displayed on screen for this row (looks up
                    #    the record dict in `self._records` by its index `i`).
                    self._record_label(i, self._records[i]),
                    # 2. Value: stored identifier for this option — the record's
                    #    original index in `self._records` (not its filtered row
                    #    position), so `handle_selection_toggled` knows which
                    #    record was toggled.
                    i,
                    # 3. Initial state (`True`/`False`): checks the box if this
                    #    index is in `self._selected_indices`, restoring any
                    #    selections that `clear_options()` just removed.
                    i in self._selected_indices,
                )
                # Loop only over original indices of records that matched the filter.
                for i in self._filtered_indices
            ]
        )
        self.debug(f"Filtered to {len(self._filtered_indices)} records.")

        # Update the border title; show "shown/total" whenever either filter is active.
        total = len(self._records)
        shown = len(self._filtered_indices)
        selected_count = len(self._selected_indices)
        is_filtered = bool(filter_text) or selected_type != "ALL"
        count_text = f"{shown}/{total}" if is_filtered else f"{total}"
        selection_list.border_title = (
            f"Items ({count_text}) — {selected_count} selected"
        )
        # If there are any items in the list, highlight the first item and update
        # `#detail-view`; otherwise clear `#detail-view`.
        if self._filtered_indices:
            selection_list.highlighted = 0
            self._show_detail(self._filtered_indices[0])
        else:
            self._show_detail(None)

    # Event overrides section

    @on(SelectionList.SelectionHighlighted, "#record-list")
    def handle_selection_highlighted(
        self, event: SelectionList.SelectionHighlighted[int]
    ) -> None:
        """Update ``#detail-view`` whenever the highlighted row changes."""
        # Update the detail view to show the highlighted record.
        self._show_detail(event.selection.value)

    # `SelectionList.SelectionToggled` fires whenever the user checks or
    # unchecks a row (with Space, Enter, or a mouse click). Mirroring checked
    # indices in `self._selected_indices` keeps selections intact even when
    # `_apply_filter()` clears and rebuilds `#record-list`.
    @on(SelectionList.SelectionToggled, "#record-list")
    def handle_selection_toggled(
        self, event: SelectionList.SelectionToggled[int]
    ) -> None:
        """Sync ``self._selected_indices`` whenever a checkbox is toggled.

        Args:
            event: Textual ``SelectionList.SelectionToggled`` message exposing
                the toggled row (``event.selection``) and the list widget
                (``event.selection_list``).
        """
        # 1. Read the stored value (2nd element of the `(label, i, checked)`
        #    tuple), which is this item's real index in `self._records`.
        record_idx = event.selection.value
        # 2. Check whether the toggle turned the checkbox ON or OFF:
        #    `event.selection_list.selected` holds all currently checked values.
        is_selected = record_idx in event.selection_list.selected
        if is_selected:  # Toggled on
            self._selected_indices.add(record_idx)
        else:  # Toggled off
            # `discard()` removes the index safely (no KeyError if missing).
            self._selected_indices.discard(record_idx)

        # 3. Recalculate counts and check whether either filter (`#filter-input`
        #    or `#type-filter`) is active so the title shows "shown/total" vs "total".
        total = len(self._records)
        shown = len(self._filtered_indices)
        selected_count = len(self._selected_indices)
        filter_text = self.query_one("#filter-input", Input).value.strip()
        selected_type = self.query_one("#type-filter", Select).value
        is_filtered = bool(filter_text) or selected_type != "ALL"
        count_text = f"{shown}/{total}" if is_filtered else f"{total}"
        # 4. Refresh the SelectionList's top border title with the new count.
        event.selection_list.border_title = (
            f"Items ({count_text}) — {selected_count} selected"
        )
        # Log the toggle event to `#debug-log` using the plain mod name.
        state = "[green]selected[/]" if is_selected else "[yellow]deselected[/]"
        name = self._records[record_idx].get("name") or f"Record {record_idx + 1}"
        self.debug(f"Toggled [bold]{name}[/] to {state}")
        # Update the dedicated `#selected-view` pane (shows when 1+ mods checked).
        self._update_selected_view()

    # Stacking `@on` decorators routes both text edits and dropdown changes to the
    # same handler, which re-evaluates all active filters together in `_apply_filter()`.
    @on(Input.Changed, "#filter-input")
    @on(Select.Changed, "#type-filter")
    def handle_filter_changed(self) -> None:
        """Re-filter ``#record-list`` whenever the search text or type filter changes."""
        self._apply_filter()

    # Event that moves focus into the list when Enter is pressed in the filter
    @on(Input.Submitted, "#filter-input")
    def handle_filter_submitted(self) -> None:
        """Move focus into ``#record-list`` when Enter is pressed in the filter."""
        self.query_one("#record-list", SelectionList).focus()

    def action_focus_filter(self) -> None:
        """Focus the top filter input (bound to ``Ctrl+F``)."""
        self.query_one("#filter-input", Input).focus()


# Local cache file stored alongside this script (in the same folder).
MODS_CACHE_PATH = Path(__file__).resolve().parent / "Mods.json"


def fetch_all_mods(
    cache_path: Path = MODS_CACHE_PATH,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Load all Warframe mods from the local JSON cache or download them.

    On the first run (or when ``force_refresh=True``), downloads ``Mods.json``
    from the official WFCD repository and saves it to ``cache_path`` so later
    runs load immediately without hitting the network.

    Args:
        cache_path: Path to the local JSON cache file. Defaults to ``Mods.json``
            in the same folder as this script.
        force_refresh: If ``True``, bypass the cache and re-download fresh data.

    Returns:
        List of dictionaries containing raw mod data.
    """
    # Return the cached file immediately if it exists and is valid JSON.
    if not force_refresh and cache_path.exists():
        try:
            print(f"Loading cached mod database from {cache_path}...")
            with cache_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            print(f"Cache file {cache_path} is corrupted; re-downloading...")

    url = "https://raw.githubusercontent.com/WFCD/warframe-items/master/data/json/Mods.json"
    headers = {"User-Agent": "WarframeModSearcher/1.0"}

    print("Fetching complete mod database...")
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    mods = response.json()

    # Save formatted (pretty-printed) JSON to disk so subsequent runs load locally.
    with cache_path.open("w", encoding="utf-8") as f:
        json.dump(mods, f, indent=2, ensure_ascii=False)
    print(f"Cached mod database to {cache_path}")
    return mods


def _style_for_tags(tags: list[str]) -> str:
    """Return the first matching Rich color style for a list of Warframe tags."""
    for tag in tags:
        if tag in TAG_STYLES:
            return TAG_STYLES[tag]
    return ""


def _format_stat_value(value: float, unit: str) -> str:
    """Format a parsed numeric stat with its sign and unit (e.g., ``+15%``, ``x1.1``)."""
    num = f"{value:g}"
    if unit == "x":
        return f"x{num}"
    sign = "+" if value > 0 else ""
    return f"{sign}{num}{unit}"


def _extract_varying_tokens(
    rank_texts: dict[int, str],
) -> dict[int, list[str]]:
    """Extract only the embedded numeric tokens that change across ranks.

    Args:
        rank_texts: Mapping of 0-based rank index to cleaned effect text.

    Returns:
        Mapping of ``rank -> [changed_token, ...]``, or an empty dict if the
        text is identical across all ranks (or token counts differ).
    """
    if len(rank_texts) <= 1:
        return {}

    tokens_by_rank = {
        rank: EMBEDDED_NUM_REGEX.findall(text) for rank, text in rank_texts.items()
    }
    counts = {len(tokens) for tokens in tokens_by_rank.values()}
    if len(counts) != 1 or 0 in counts:
        return {}

    token_count = next(iter(counts))
    varying_positions = [
        pos
        for pos in range(token_count)
        if len({tokens[pos] for tokens in tokens_by_rank.values()}) > 1
    ]
    if not varying_positions:
        return {}

    return {
        rank: [tokens[pos] for pos in varying_positions]
        for rank, tokens in tokens_by_rank.items()
    }


def parse_level_stats(level_stats: list[dict[str, list[str]]] | None) -> dict[str, Any]:
    """Parse a Warframe mod's ``levelStats`` array into structured stats and effects.

    Handles real WFCD ``Mods.json`` quirks:
    - Splits multi-stat strings on literal ``\\n``, newlines, and ``<LINE_SEPARATOR>``
    - Tracks conditional trigger prefixes ending with ``:`` (e.g., ``When Damaged:``)
    - Captures numeric values with units (``%``, ``m``, ``s``, ``/s``) and ``x`` multipliers
    - Preserves Warframe tags (``<LOWER_IS_BETTER>``, ``<DT_*_COLOR>``) as metadata
    - Separates clean numeric progression rows (``by_stat``) from descriptive or
      multi-scaling augment effects (``effects``), avoiding per-rank key explosion

    Args:
        level_stats: Raw ``levelStats`` list from a WFCD mod record, where each
            element represents one 0-based mod rank and maps ``"stats"`` to a
            list of raw stat strings (e.g., ``[{"stats": ["+15% Damage"]}]``).
            May be ``None`` or empty for mods without rank-based stats.

    Returns:
        Dictionary summarizing the mod's stat progression with keys:
            - ``"max_rank"`` (``int``): Highest 0-based rank index
              (``len(level_stats) - 1``), or ``0`` if ``level_stats`` is empty
              or ``None``.
            - ``"stat_names"`` (``list[str]``): Unique numeric stat labels in
              order of first appearance.
            - ``"by_rank"`` (``dict[int, list[dict[str, Any]]]``): Maps each
              0-based rank to its list of parsed fragment dicts, each containing
              ``"stat"``, ``"value"``, ``"unit"``, ``"is_percent"``,
              ``"condition"``, ``"lower_is_better"``, ``"tags"``, ``"text"``,
              and ``"raw"``.
            - ``"by_stat"`` (``dict[str, dict[str, Any]]``): Pivoted mapping of
              each numeric stat label to ``{"unit", "lower_is_better", "tags",
              "values": {rank: float}}``.
            - ``"effects"`` (``list[dict[str, Any]]``): Grouped descriptive or
              multi-scaling effects, each containing ``"template"``,
              ``"condition"``, ``"lower_is_better"``, ``"tags"``,
              ``"by_rank"`` (``{rank: text}``), and ``"rank_values"``
              (``{rank: [varying_tokens]}``).
    """
    # Early return: if a mod has no `levelStats` (None or empty list), return a
    # consistent empty structure so callers never have to check for None.
    if not level_stats:
        return {
            "max_rank": 0,
            "stat_names": [],
            "by_rank": {},
            "by_stat": {},
            "effects": [],
        }

    # Stores parsed stat fragments grouped by 0-based rank (0 = R0, 1 = R1, ...).
    by_rank: dict[int, list[dict[str, Any]]] = {}

    # -------------------------------------------------------------------------
    # Pass 1: Split, clean, and parse every raw stat fragment for every rank.
    # -------------------------------------------------------------------------
    # Each element in `level_stats` corresponds to one mod rank (`rank` = 0, 1, ...).
    for rank, entry in enumerate(level_stats):
        parsed_lines: list[dict[str, Any]] = []

        for raw_line in entry.get("stats", []):
            # Split on <LINE_SEPARATOR> first and reset `active_condition` for
            # each section so trigger prefixes don't leak across sections.
            for section in raw_line.split("<LINE_SEPARATOR>"):
                active_condition: str | None = None

                # A single entry can contain multiple lines separated by real
                # newlines or literal "\n" sequences; parse each fragment separately.
                for fragment in SPLIT_LINE_REGEX.split(section):
                    # Extract Warframe markup tags (e.g., <DT_FIRE_COLOR> or
                    # <LOWER_IS_BETTER>) BEFORE stripping them from display text.
                    tags = TAG_REGEX.findall(fragment)
                    # <LOWER_IS_BETTER> is a semantic flag (e.g., recoil), not a color.
                    lower_is_better = "LOWER_IS_BETTER" in tags
                    meta_tags = [t for t in tags if t != "LOWER_IS_BETTER"]

                    # Strip all <...> tags and collapse extra whitespace into single spaces.
                    clean = " ".join(TAG_REGEX.sub("", fragment).strip().split())
                    if not clean:
                        continue

                    # Lines ending with ":" (e.g., "When Damaged:") are trigger
                    # headers, not stats—save them to attach to following lines.
                    if clean.endswith(":"):
                        active_condition = clean[:-1].strip()
                        continue

                    # Try to parse a leading numeric stat (e.g., "+15% Damage"
                    # or "x1.1 Damage to Grineer") into 4 regex capture groups.
                    match = STAT_REGEX.match(clean)
                    if match:
                        prefix_x, val_str, suffix_unit, stat_name = match.groups()
                        value: float | None = float(val_str)
                        # Prefer a suffix unit ("%", "m", "s", "/s"); otherwise
                        # fall back to a leading "x" multiplier (or "").
                        unit = (suffix_unit or (prefix_x or "")).lower()
                    else:
                        # No leading number: treat as a descriptive/augment effect.
                        value = None
                        unit = ""
                        stat_name = clean

                    parsed_lines.append(
                        {
                            "stat": stat_name,
                            "value": value,
                            "unit": unit,
                            "is_percent": unit == "%",
                            "condition": active_condition,
                            "lower_is_better": lower_is_better,
                            "tags": meta_tags,
                            "text": clean,
                            "raw": raw_line,
                        }
                    )

        by_rank[rank] = parsed_lines

    # -------------------------------------------------------------------------
    # Pre-check before Pass 2: Detect numeric lines whose *label* also changes.
    # -------------------------------------------------------------------------
    # Some mods scale a second number inside the stat description itself (e.g.,
    # Adaptation: R0 "+5% Resistance ... for 10s" -> R1 "+10% Resistance ... for 20s").
    # Replacing embedded numbers with "{#}" lets us group those labels together
    # under one template key `(condition, template)`. If a template produces
    # >1 distinct label across ranks, we route it to `effects` instead of
    # creating a separate `by_stat` row for every rank.
    numeric_label_variants: dict[tuple[str | None, str], set[str]] = {}
    for parsed_lines in by_rank.values():
        for rec in parsed_lines:
            if rec["value"] is not None:
                tmpl = EMBEDDED_NUM_REGEX.sub("{#}", rec["stat"])
                # `setdefault` initializes an empty set the first time we see
                # this `(condition, tmpl)` key, then `.add()` records the label.
                numeric_label_variants.setdefault((rec["condition"], tmpl), set()).add(
                    rec["stat"]
                )

    # Keep only templates whose stat label varied across ranks (2+ variants).
    varying_numeric_templates = {
        key for key, variants in numeric_label_variants.items() if len(variants) > 1
    }

    # -------------------------------------------------------------------------
    # Pass 2: Pivot clean numeric stats into `by_stat` and group descriptive or
    # multi-scaling lines into deduplicated `effects`.
    # -------------------------------------------------------------------------
    # `by_stat` flips rank-first data (`R0 -> [Damage, Accuracy]`) into
    # stat-first data (`Damage -> {values: {0: 15.0, 1: 30.0, ...}}`), which
    # makes displaying per-stat tables straightforward.
    by_stat: dict[str, dict[str, Any]] = {}
    effect_groups: dict[tuple[str | None, str], dict[str, Any]] = {}

    for rank, parsed_lines in by_rank.items():
        for rec in parsed_lines:
            stat_tmpl = EMBEDDED_NUM_REGEX.sub("{#}", rec["stat"])
            # A fragment is a clean numeric stat if it parsed a leading float
            # AND its label does not change across ranks.
            is_clean_numeric = (
                rec["value"] is not None
                and (rec["condition"], stat_tmpl) not in varying_numeric_templates
            )

            if is_clean_numeric:
                # Include any trigger condition in the stat key so conditional
                # bonuses stay distinct from unconditional ones.
                label = (
                    f"{rec['condition']}: {rec['stat']}"
                    if rec["condition"]
                    else rec["stat"]
                )
                # Create the stat's metadata entry once, or fetch the existing one.
                entry_meta = by_stat.setdefault(
                    label,
                    {
                        "unit": rec["unit"],
                        "lower_is_better": rec["lower_is_better"],
                        "tags": list(rec["tags"]),
                        "values": {},
                    },
                )
                # Record this rank's numeric value and merge flags/tags across ranks.
                entry_meta["values"][rank] = rec["value"]
                if rec["lower_is_better"]:
                    entry_meta["lower_is_better"] = True
                for tag in rec["tags"]:
                    if tag not in entry_meta["tags"]:
                        entry_meta["tags"].append(tag)
            else:
                # Normalize all numbers in the full text to "{#}" so all ranks
                # of the same descriptive/multi-scaling effect share one group.
                text_tmpl = EMBEDDED_NUM_REGEX.sub("{#}", rec["text"])
                group_key = (rec["condition"], text_tmpl)
                group = effect_groups.setdefault(
                    group_key,
                    {
                        "template": text_tmpl,
                        "condition": rec["condition"],
                        "lower_is_better": rec["lower_is_better"],
                        "tags": list(rec["tags"]),
                        "by_rank": {},
                    },
                )
                # Save this rank's cleaned phrasing and merge flags/tags.
                group["by_rank"][rank] = rec["text"]
                if rec["lower_is_better"]:
                    group["lower_is_better"] = True
                for tag in rec["tags"]:
                    if tag not in group["tags"]:
                        group["tags"].append(tag)

    # Enrich each effect group with `rank_values` (only the numeric tokens that
    # actually change across ranks). `{**group, ...}` copies `group`'s keys into
    # a new dict and adds `"rank_values"` alongside them.
    effects = [
        {**group, "rank_values": _extract_varying_tokens(group["by_rank"])}
        for group in effect_groups.values()
    ]

    # Assemble the final structured summary consumed by the UI builders.
    result = {
        "max_rank": len(level_stats) - 1,
        "stat_names": list(by_stat.keys()),
        "by_rank": by_rank,
        "by_stat": by_stat,
        "effects": effects,
    }

    # output_file = Path(__file__).with_name("level_stats_output.json")
    # output_file.write_text(json.dumps(result, indent=2), encoding="utf-8")

    return result


if __name__ == "__main__":
    # fetch all mods from the official WFCD repository.
    all_mods = fetch_all_mods()
    # display the mods in a textual app.
    app = WarframeModSearchApp(all_mods)
    app.run()
    print(json.dumps(app.selected_records, indent=2))
