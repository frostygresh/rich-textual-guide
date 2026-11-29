# Warframe Mod Searcher — Execution & Event Architecture

- **Application:** [`stage1_list.py`](./stage1_list.py)
- **Stylesheet:** [`stage1_list.tcss`](./stage1_list.tcss)
- **Run:** `python my_work/stage1_list.py` (or `textual run --dev my_work/stage1_list.py`)

This document outlines the startup execution flow, internal state, and Textual event routing in `WarframeModSearchApp`, showing exactly how each user action updates the panels on screen.

---

## 1. Screen Layout & Panel Map

```text
┌─────────────────────────── Header (Title + Clock) ───────────────────────────┐
│ [ #filter-input (2fr)                      ] [ #type-filter Select (1fr)   ] │  ← #filter-bar
├───────────────────────────┬──────────────────────────────────────────────────┤
│ ╭─ Items (N) — K selected ╮│ ╭─ Selected Mods (K) ──────────────────────────╮│  ← #selected-view
│ │ [X] Serration   Primary ││ │ Selected Mods / Affected Stats / Breakdown   ││    (hidden when K=0)
│ │ [ ] Vitality    Warframe││ ╰──────────────────────────────────────────────╯│
│ │ ...                     ││ ╭─ Details — Serration ────────────────────────╮│  ← #detail-view
│ │                         ││ │ General Info Grid + Parsed Level Stats JSON  ││    (#detail-json)
│ ╰─────────────────────────╯│ ╰──────────────────────────────────────────────╯│
├───────────────────────────┴──────────────────────────────────────────────────┤
│ ╭─ Debug ──────────────────────────────────────────────────────────────────╮ │  ← #debug-log
│ │ 21:30:01 Loaded 1842 records.                                            │ │    (Ctrl+D toggles)
│ ╰──────────────────────────────────────────────────────────────────────────╯ │
└ ^d Debug  q Quit                                                 ^p palette ─┘  ← Footer
```

### Core In-Memory State (Single Source of Truth)

All panel updates are driven by three attributes initialized in `WarframeModSearchApp.__init__()`:

| Attribute | Type | Role |
| :--- | :--- | :--- |
| `self._records` | `list[FormRecord]` | Shallow copies of all loaded mod dictionaries from `Mods.json`. Never modified by filtering. |
| `self._filtered_indices` | `list[int]` | Ordered list of original indices in `self._records` that currently pass `#filter-input` **and** `#type-filter`. |
| `self._selected_indices` | `set[int]` | Set of original indices in `self._records` whose checkboxes are checked (`[X]`). Stored on the app so selections survive filtering when `#record-list` is cleared and rebuilt. |

> [!NOTE]
> Every option added to `#record-list` is a 3-tuple `(label, value, initial_state)` where **`value` is always the record's original index `i` in `self._records`**—never its temporary row position in the filtered list. That lets every event handler read `event.selection.value` and jump straight to `self._records[i]`.

---

## 2. Startup & Execution Flow

When you run `python my_work/stage1_list.py`, execution proceeds in six distinct phases:

```mermaid
flowchart TD
    A["1. __main__: fetch_all_mods() loads local Mods.json cache or downloads from WFCD"]
    B["2. WarframeModSearchApp(all_mods) runs __init__() — copies _records, initializes _filtered_indices and _selected_indices"]
    C["3. app.run() starts Textual event loop and loads stage1_list.tcss"]
    D["4. compose() yields Header, #filter-bar, #workspace (#record-list + #right-pane), #debug-log, and Footer"]
    E["5. on_mount() highlights and focuses #record-list, hides #selected-view, renders first item in #detail-view, logs load count"]
    F["6. Event loop runs until quit (q) — on exit, __main__ prints app.selected_records as JSON"]

    A --> B --> C --> D --> E --> F
```

### What Happens in Each Startup Method
1. **`fetch_all_mods()`**: Reads `my_work/Mods.json` if present and valid; otherwise downloads from the WFCD GitHub repository and saves the cache locally.
2. **`__init__(initial_records)`**: Validates the list is non-empty, calls `super().__init__()`, copies each dict into `self._records`, sets `self._filtered_indices = list(range(len(self._records)))`, and initializes `self._selected_indices = set()`.
3. **`compose()`**: Builds the DOM tree:
   - `#filter-bar` (`Horizontal`): `#filter-input` (`Input`) + `#type-filter` (`Select` populated via `_fields_options("type", "All Types")`).
   - `#workspace` (`Horizontal`):
     - Left: `#record-list` (`SelectionList[int]`) populated with `(self._record_label(i, rec), i, False)` tuples.
     - Right (`#right-pane`, `Vertical`): `#selected-view` (`VerticalScroll` → `#selected-content` `Static`, styled `display: none` initially) stacked directly above `#detail-view` (`VerticalScroll` → `#detail-json` `Static`).
   - Bottom: `#debug-log` (`RichLog`) + `Footer`.
4. **`on_mount()`**: Runs once all widgets exist in the DOM:
   - Highlights row `0` and focuses `#record-list`.
   - Calls `_update_selected_view()` (keeps `#selected-view` hidden since 0 mods are checked).
   - Calls `_show_detail(self._filtered_indices[0])` to populate `#detail-view` with the first mod.
   - Calls `self.debug(...)` to write the initial loaded-count line to `#debug-log`.

---

## 3. Event-to-Panel Update Matrix

Textual widgets emit **Messages** that bubble up the DOM tree and are caught by `@on(...)` handlers or `BINDINGS` action methods:

| User Action | Textual Message / Binding | Handler Method | State Updated | Panels Updated |
| :--- | :--- | :--- | :--- | :--- |
| Type in search box | `Input.Changed` (`#filter-input`) | `handle_filter_changed()` → `_apply_filter()` | `self._filtered_indices` | `#record-list` (rows + title), `#detail-view`, `#debug-log` |
| Change type dropdown | `Select.Changed` (`#type-filter`) | `handle_filter_changed()` → `_apply_filter()` | `self._filtered_indices` | `#record-list` (rows + title), `#detail-view`, `#debug-log` |
| Press `Enter` in search box | `Input.Submitted` (`#filter-input`) | `handle_filter_submitted()` | *(none)* | Moves keyboard focus to `#record-list` |
| Arrow `↑`/`↓` or click row | `SelectionList.SelectionHighlighted` (`#record-list`) | `handle_selection_highlighted()` → `_show_detail()` | *(none)* | `#detail-view` (title, content, scroll position) |
| Check/uncheck row (`Space`, `Enter`, click) | `SelectionList.SelectionToggled` (`#record-list`) | `handle_selection_toggled()` → `_update_selected_view()` | `self._selected_indices` | `#record-list` (title), `#selected-view` (visibility + content), `#debug-log` |
| Press `Ctrl+D` | `Binding("ctrl+d", "toggle_debug")` | `action_toggle_debug()` | *(none)* | `#debug-log` (`display` toggled on/off) |
| Press `q` | `Binding("q", "quit")` | Built-in `App.action_quit()` | *(none)* | Exits TUI; `__main__` prints `app.selected_records` |

---

## 4. Detailed Event Flows

```mermaid
sequenceDiagram
    actor User
    participant Filter as #filter-input / #type-filter
    participant List as #record-list (SelectionList)
    participant App as WarframeModSearchApp
    participant Selected as #selected-view
    participant Detail as #detail-view
    participant Debug as #debug-log

    Note over User,Debug: Flow A — Filtering
    User->>Filter: Type text or pick type
    Filter->>App: Input.Changed / Select.Changed
    App->>App: _apply_filter() recomputes _filtered_indices
    App->>List: clear_options() + add_options(..., i in _selected_indices)
    App->>List: Update border_title & highlight row 0
    App->>Debug: Log filtered count
    App->>Detail: _show_detail(_filtered_indices[0] or None)

    Note over User,Debug: Flow B — Highlighting a Row
    User->>List: Press Up/Down or click row
    List->>App: SelectionHighlighted(selection.value = record_idx)
    App->>Detail: _show_detail(record_idx)

    Note over User,Debug: Flow C — Toggling a Checkbox
    User->>List: Press Space/Enter or click checkbox
    List->>App: SelectionToggled(selection.value = record_idx)
    App->>App: add/discard record_idx in _selected_indices
    App->>List: Update border_title selected count
    App->>Debug: Log selected/deselected message
    App->>Selected: _update_selected_view() shows/hides & updates table
```

### Flow A: Live Filtering (`#filter-input` + `#type-filter`)
1. Both `Input.Changed` (`#filter-input`) and `Select.Changed` (`#type-filter`) are stacked on `handle_filter_changed()`, which delegates to `_apply_filter()`.
2. `_apply_filter()` reads both widgets directly from the DOM (`filter_text` and `selected_type`) and recomputes `self._filtered_indices` using `AND` logic across both criteria.
3. `#record-list` is cleared (`clear_options()`) and rebuilt (`add_options(...)`) using 3-tuples `(self._record_label(i, rec), i, i in self._selected_indices)` so **previously checked items remain checked** when they match the new filter.
4. `#record-list.border_title` switches between `"Items (total) — K selected"` and `"Items (shown/total) — K selected"`.
5. If matches exist, row `0` is highlighted and `_show_detail(self._filtered_indices[0])` updates `#detail-view`; if 0 matches exist, `_show_detail(None)` displays `[dim]No matching items.[/]` in `#detail-view`.
6. `#selected-view` is **untouched** by filtering—your checked combination stays visible even while you search for another mod to add.

### Flow B: Highlighting an Item (`#detail-view` Update)
1. Moving the highlight in `#record-list` emits `SelectionList.SelectionHighlighted`.
2. `handle_selection_highlighted()` reads `event.selection.value` (the original index in `self._records`) and passes it to `_show_detail(record_idx)`.
3. `_show_detail(record_idx)`:
   - Updates `#detail-view.border_title` to `"Details — <mod name>"`.
   - Builds the metadata grid via `show_general_info(record)` (`Name`, `Rarity`, `Type`, `Polarity`, `Description`, `Compatiblity Type`).
   - Parses rank scaling via `parse_level_stats(record.get("levelStats"))`.
   - Calls `detail_json.update(Group(general_info, "", JSON.from_data(parsed_stats)))`.
   - Calls `detail_view.scroll_home(animate=False)` so each newly viewed mod starts scrolled to the top.

### Flow C: Toggling Selection Checkboxes (`#selected-view` Update)
1. Checking or unchecking a row emits `SelectionList.SelectionToggled`.
2. `handle_selection_toggled()`:
   - Reads `record_idx = event.selection.value` and checks `is_selected = record_idx in event.selection_list.selected`.
   - Calls `self._selected_indices.add(record_idx)` or `self._selected_indices.discard(record_idx)`.
   - Refreshes `#record-list.border_title` with the updated selected count.
   - Logs `"Toggled <name> to selected/deselected"` to `#debug-log`.
   - Calls `_update_selected_view()`.
3. `_update_selected_view()` reads `self.selected_records` (which returns `[self._records[i] for i in sorted(self._selected_indices)]`):
   - **0 mods selected:** Sets `selected_view.display = False`, collapsing `#selected-view` completely so `#detail-view` expands to fill 100% of `#right-pane`.
   - **1+ mods selected:** Sets `#selected-view.border_title` to `"Selected Mods (K)"`, updates `#selected-content` with `build_selected_mods_view(selected_mods)`, and sets `selected_view.display = True` so it appears directly above `#detail-view` (capped at `max-height: 45%` with internal scrolling).

### Flow D: Why Toggling Doesn't Lag Behind Highlighting
When you **click** a checkbox on a new row, Textual fires `SelectionHighlighted` first and `SelectionToggled` second. Keeping `#selected-view` driven by `handle_selection_toggled()` → `_update_selected_view()` and `#detail-view` driven by `handle_selection_highlighted()` → `_show_detail()` decouples the two panels cleanly:
- Highlighting only re-renders `#detail-view`.
- Toggling only re-renders `#selected-view` (and `#record-list`'s title + `#debug-log`) immediately after `self._selected_indices` is updated.

---

## 5. Data-to-Rich Rendering Helpers

Each panel delegates formatting to a dedicated helper that returns a Rich renderable:

| Helper | Input | Output (`RenderableType`) | Displayed In |
| :--- | :--- | :--- | :--- |
| `_record_label(index, record)` | Record dict | Rich `Text` (32-char padded `name` + dimmed `type`) | `#record-list` rows |
| `show_general_info(record)` | Record dict | Borderless `Table.grid` of core metadata fields | `#detail-view` (`#detail-json`) |
| `parse_level_stats(level_stats)` | Raw `levelStats` list | Structured dict (`max_rank`, `stat_names`, `by_rank`, `by_stat`, `effects`) | Passed to `JSON.from_data(...)` in `#detail-view` and to `build_selected_mods_view(...)` |
| `build_selected_mods_view(selected_mods)` | `list[FormRecord]` | `Group` containing selected mod names, deduplicated `Affected Stats` with `(xN)` overlap counts, and a `Selected Mods Breakdown` Rich `Table` (`Mod`, `Ranks`, `Stat`, `Stat Change by Rank`) | `#selected-view` (`#selected-content`) |
| `debug(message)` | `str` or any object | Timestamped line with Rich markup/highlighting | `#debug-log` |
