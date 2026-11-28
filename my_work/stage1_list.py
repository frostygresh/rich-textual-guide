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

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import requests
from rich.console import Group
from rich.json import JSON
from rich.table import Table
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import (
    Footer,
    Header,
    Input,
    RichLog,
    Select,
    SelectionList,
    Static,
)

# Matches optional leading sign, integer/float, optional '%', and the stat label
STAT_REGEX = re.compile(r"^([+-]?\d+(?:\.\d+)?)(%?)\s+(.*)$")
# Matches Warframe icon/formatting tags like <DT_FIRE> or <LOWER_IS_BETTER>
TAG_REGEX = re.compile(r"<[^>]+>")

# Type aliases for the scalar values and dictionary records in our list.
# These just make the code easier to read and understand.
# A single value that can be of type string, integer, float, or boolean.
FormValue = str | int | float | bool
# A dictionary representing a single mod.
FormRecord = dict[str, FormValue]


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

            # Right-hand scrollable detail pane displaying the highlighted item's JSON.
            detail_view = VerticalScroll(id="detail-view")
            detail_view.border_title = "Details"
            with detail_view:
                yield Static(id="detail-json")

        # Scrollable debug message bar at the bottom (right above Footer).
        # Call `self.debug("...")` anywhere in the app to print messages here.
        debug_log = RichLog(markup=True, highlight=True, id="debug-log")
        debug_log.border_title = "Debug"
        yield debug_log

        yield Footer()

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
        mod_type = str(record.get("type") or "")

        # Pad (and truncate if needed) the name so the type column aligns across rows.
        col_width = 32
        if len(name) > col_width - 1:
            name = name[: col_width - 2] + "…"

        label = Text()
        label.append(f"{name:<{col_width}}")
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
        values = sorted(
            {
                text
                for rec in self._records
                if (raw := rec.get(field)) is not None and (text := str(raw).strip())
            }
        )
        return [(all_label, "ALL"), *((value, value) for value in values)]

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
        # Show the initially highlighted record's JSON in `#detail-view`.
        self._show_detail(self._filtered_indices[0] if self._filtered_indices else None)
        self.debug(f"Loaded {len(self._records)} records.")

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
        """Render the highlighted record's data as syntax-highlighted JSON.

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
        stats_table = parse_level_stats(record.get("levelStats"))
        detail_json.update(Group(general_info, "", JSON.from_data(stats_table)))
        detail_view.scroll_home(animate=False)

    def show_general_info(self, warframe_mod: dict[str, Any]) -> Table:
        grid = Table.grid(padding=(0, 1))
        grid.add_column(style="bold dim")
        grid.add_column()

        fields = [
            ("Name", warframe_mod.get("name")),
            ("Rarity", warframe_mod.get("rarity")),
            ("Type", warframe_mod.get("type")),
            ("Polarity", warframe_mod.get("polarity")),
            ("Description", warframe_mod.get("description")),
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


def parse_level_stats(level_stats: list[dict[str, list[str]]] | None) -> dict[str, Any]:
    """Parse a Warframe mod's ``levelStats`` array into a structured dictionary.

    Strips Warframe formatting tags, extracts leading numeric values and
    percentage flags, and groups the results both by rank and by stat name
    for reporting.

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
            - ``"stat_names"`` (``list[str]``): Unique parsed stat names (or
              cleaned descriptive text) in order of first appearance.
            - ``"by_rank"`` (``dict[int, list[dict[str, Any]]]``): Maps each
              0-based rank to its list of parsed stat dicts, each containing
              ``"stat"`` (``str``), ``"value"`` (``float | None``),
              ``"is_percent"`` (``bool``), and ``"raw"`` (``str``).
            - ``"by_stat"`` (``dict[str, dict[int, float | None]]``): Pivoted
              mapping of each stat name to ``{rank: value}`` across ranks
              (``value`` is ``None`` for non-numeric descriptive lines).
    """
    if not level_stats:
        return {
            "max_rank": 0,
            "stat_names": [],
            "by_rank": {},
            "by_stat": {},
        }

    by_rank: dict[int, list[dict[str, Any]]] = {}
    by_stat: dict[str, dict[int, float | None]] = {}

    for rank, entry in enumerate(level_stats):
        raw_lines = entry.get("stats", [])
        parsed_lines = []

        for raw_line in raw_lines:
            # 1. Strip Warframe formatting tags and normalize whitespace
            clean_line = TAG_REGEX.sub("", raw_line).strip()
            clean_line = " ".join(clean_line.split())

            # 2. Extract numeric value, percentage flag, and stat name
            match = STAT_REGEX.match(clean_line)
            if match:
                val_str, pct_flag, stat_name = match.groups()
                value: float | None = float(val_str)
                is_percent = pct_flag == "%"
            else:
                # Fallback for descriptive/conditional text without a leading number
                value = None
                is_percent = False
                stat_name = clean_line

            stat_record = {
                "stat": stat_name,
                "value": value,
                "is_percent": is_percent,
                "raw": raw_line,
            }
            parsed_lines.append(stat_record)

            # 3. Pivot data by stat name across ranks for easy progression reporting
            by_stat.setdefault(stat_name, {})[rank] = value

        by_rank[rank] = parsed_lines

    return {
        "max_rank": len(level_stats) - 1,
        "stat_names": list(by_stat.keys()),
        "by_rank": by_rank,
        "by_stat": by_stat,
    }


if __name__ == "__main__":
    # fetch all mods from the official WFCD repository.
    all_mods = fetch_all_mods()
    # display the mods in a textual app.
    app = WarframeModSearchApp(all_mods)
    app.run()
    print(json.dumps(app.selected_records, indent=2))
