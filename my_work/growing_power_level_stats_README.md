# Walkthrough: Breaking Down `Growing Power`'s `levelStats`

This walkthrough traces one real mod record from [`Mods.json`](./Mods.json) — **Growing Power** — all the way from its raw JSON `levelStats` through [`parse_level_stats()`](./stage1_list.py) and into the Rich table rendered by [`build_mods_breakdown_table()`](./stage1_list.py).

For the high-level app architecture and general `levelStats` overview, see [`my_work/README.md`](./README.md).

---

## 1. The Input Record (`Growing Power`)

Only the `levelStats` array is passed into `parse_level_stats(record.get("levelStats"))`. Notice that **Growing Power** has 6 entries (Rank 0 through Rank 5, matching `"fusionLimit": 5`), and each rank's stat is a full sentence with **two** numbers that scale together (`%` Ability Strength and `s` duration):

```json
"levelStats": [
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s."] },
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 8% for 2s."] },
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 13% for 3s."] },
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 17% for 4s."] },
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 21% for 5s."] },
  { "stats": ["On Status Effect with Weapon: Squad increases personal Ability Strength by 25% for 6s."] }
]
```

Two important quirks stand out right away:
1. **No leading number:** Every line starts with `"On Status Effect..."` rather than `"+4% Ability Strength"`.
2. **Inline colon:** `"On Status Effect with Weapon:"` appears on the **same line** as the rest of the sentence (not on its own separate line ending with `:`).

---

## 2. Step-by-Step Trace Through `parse_level_stats()`

### Step 0: Guard Check
`level_stats` has 6 items (non-empty), so the early-return guard (`if not level_stats:`) is skipped and `max_rank` will later be computed as `len(level_stats) - 1 = 5`.

---

### Step 1 (Pass 1): Split, Clean, and Parse Each Rank (`by_rank`)

`enumerate(level_stats)` loops over `rank = 0, 1, 2, 3, 4, 5`. For each rank (taking Rank 0 as an example):

1. **Section split (`raw_line.split("<LINE_SEPARATOR>")`):** No `<LINE_SEPARATOR>` is present, so it produces 1 section and sets `active_condition = None`.
2. **Line split (`SPLIT_LINE_REGEX.split(section)`):** No `\n` or `\\n` is present, so it produces 1 fragment:
   ```text
   "On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s."
   ```
3. **Tag extraction (`TAG_REGEX.findall(fragment)`):** No `<...>` tags exist in this string:
   - `tags = []`
   - `lower_is_better = False`
   - `meta_tags = []`
   - `clean` stays unchanged.
4. **Trigger header check (`if clean.endswith(":"):`):**
   - Because the sentence ends with `"1s."` (not `":"`), this check is **`False`**.
   - As a result, `active_condition` stays `None`. *(Compare this with mods like `Adaptation`, where `"When Damaged:"` is on its own line before `\n`, so `clean.endswith(":")` is `True`.)*
5. **Leading numeric stat check (`STAT_REGEX.match(clean)`):**
   - `STAT_REGEX` expects a number or `x` multiplier at the **start** of the string (`^(x)?([+-]?\d+...)`).
   - Because `"On Status Effect..."` starts with letters, `match` is `None`.
   - The `else:` branch runs:
     - `value = None`
     - `unit = ""`
     - `stat_name = clean` (the full sentence)

Pass 1 produces one fragment dictionary per rank inside `by_rank[0]` through `by_rank[5]`:

```json
"0": [
  {
    "stat": "On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s.",
    "value": null,
    "unit": "",
    "is_percent": false,
    "condition": null,
    "lower_is_better": false,
    "tags": [],
    "text": "On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s.",
    "raw": "On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s."
  }
]
```

*(Ranks 1–5 have the exact same shape with `8% / 2s`, `13% / 3s`, `17% / 4s`, `21% / 5s`, and `25% / 6s`.)*

---

### Step 2 (Pre-Check): Detect Varying Numeric Labels

The pre-check scans `by_rank` looking only at fragments where `rec["value"] is not None`. Because all 6 ranks of `Growing Power` have `value = None`:
- `numeric_label_variants = {}`
- `varying_numeric_templates = set()`

---

### Step 3 (Pass 2): Bucket Into `by_stat` vs. `effects`

For each rank `0..5`, Pass 2 checks:

```python
is_clean_numeric = (
    rec["value"] is not None
    and (rec["condition"], stat_tmpl) not in varying_numeric_templates
)
```

Since `rec["value"]` is `None`, `is_clean_numeric` is **`False`** for every rank, so all 6 ranks go to the **`else:` (`effect_groups`)** branch:

1. **Template normalization (`EMBEDDED_NUM_REGEX.sub("{#}", rec["text"])`):**
   Every standalone numeric token (`4%`, `1s`, `8%`, `2s`, ...) is replaced with `"{#}"`:
   ```text
   Rank 0: "... Ability Strength by 4% for 1s."  →  "... Ability Strength by {#} for {#}."
   Rank 1: "... Ability Strength by 8% for 2s."  →  "... Ability Strength by {#} for {#}."
   ...
   Rank 5: "... Ability Strength by 25% for 6s." →  "... Ability Strength by {#} for {#}."
   ```
2. **Grouping under one `group_key`:**
   Because all 6 ranks normalize to the **exact same key**:
   ```python
   (None, "On Status Effect with Weapon: Squad increases personal Ability Strength by {#} for {#}.")
   ```
   `effect_groups.setdefault(group_key, ...)` creates **one** group on Rank 0 and reuses it for Ranks 1–5, storing each rank's full sentence in `group["by_rank"][rank]`.

Because nothing entered the `if is_clean_numeric:` branch, `by_stat` remains `{}` and `stat_names` remains `[]`.

---

### Step 4: Extract Varying Tokens (`_extract_varying_tokens`)

Next, `parse_level_stats()` calls `_extract_varying_tokens(group["by_rank"])` to pull out **only the numbers that actually change across ranks**:

1. `EMBEDDED_NUM_REGEX.findall(text)` extracts all numeric tokens for each rank:

   | Rank | Extracted Tokens (`tokens_by_rank`) |
   | :--- | :--- |
   | `0` | `["4%", "1s"]` |
   | `1` | `["8%", "2s"]` |
   | `2` | `["13%", "3s"]` |
   | `3` | `["17%", "4s"]` |
   | `4` | `["21%", "5s"]` |
   | `5` | `["25%", "6s"]` |

2. **Consistent token count check:** Every rank has `2` tokens (`counts == {2}`), so positions can be compared column-by-column.
3. **Varying-position check:**
   - **Position 0:** `{"4%", "8%", "13%", "17%", "21%", "25%"}` → 6 distinct values (`> 1`) → **keep!**
   - **Position 1:** `{"1s", "2s", "3s", "4s", "5s", "6s"}` → 6 distinct values (`> 1`) → **keep!**
   *(If a sentence also contained a fixed number like `"within 10m"` that stayed `"10m"` at every rank, it would have only 1 distinct value and be filtered out automatically.)*
4. **Result attached via `{**group, "rank_values": ...}`:**

```json
{
  "max_rank": 5,
  "stat_names": [],
  "by_stat": {},
  "effects": [
    {
      "template": "On Status Effect with Weapon: Squad increases personal Ability Strength by {#} for {#}.",
      "condition": null,
      "lower_is_better": false,
      "tags": [],
      "by_rank": {
        "0": "On Status Effect with Weapon: Squad increases personal Ability Strength by 4% for 1s.",
        "1": "On Status Effect with Weapon: Squad increases personal Ability Strength by 8% for 2s.",
        "2": "On Status Effect with Weapon: Squad increases personal Ability Strength by 13% for 3s.",
        "3": "On Status Effect with Weapon: Squad increases personal Ability Strength by 17% for 4s.",
        "4": "On Status Effect with Weapon: Squad increases personal Ability Strength by 21% for 5s.",
        "5": "On Status Effect with Weapon: Squad increases personal Ability Strength by 25% for 6s."
      },
      "rank_values": {
        "0": ["4%", "1s"],
        "1": ["8%", "2s"],
        "2": ["13%", "3s"],
        "3": ["17%", "4s"],
        "4": ["21%", "5s"],
        "5": ["25%", "6s"]
      }
    }
  ]
}
```

---

## 3. How `build_mods_breakdown_table()` Renders It

When the parsed dictionary reaches `build_mods_breakdown_table()`:

1. **Ranks column:** `by_rank` is non-empty and `max_rank == 5` → formats as **`R0–R5`**.
2. **Numeric stats loop (`for stat_label, meta in by_stat.items():`):** `by_stat` is `{}` → 0 rows added here.
3. **Effects loop (`for effect in effects:`):** Processes the single effect group:
   - **Stat column:** `effect["condition"] or "Effect"` → since `condition` is `None`, displays italic **`Effect`**.
   - **Stat Change by Rank column:** `effect["rank_values"]` is non-empty, so each rank's token list is joined with `" / "` and separated by `", "`:
     ```text
     R0: 4% / 1s, R1: 8% / 2s, R2: 13% / 3s, R3: 17% / 4s, R4: 21% / 5s, R5: 25% / 6s
     ```

### Rendered Output in `#detail-view` (`show_mod_column=False`)

```text
──────────────────────────────── Stat Breakdown ────────────────────────────────
Ranks  Stat    Stat Change by Rank
R0–R5  Effect  R0: 4% / 1s, R1: 8% / 2s, R2: 13% / 3s, R3: 17% / 4s, R4: 21% / 5s,
               R5: 25% / 6s
```

### Rendered Output in `#selected-view` (`show_mod_column=True`)

Because `stat_names` is `[]` (no simple numeric `by_stat` entries), `Affected Stats:` shows `None`, while the breakdown table still shows the full per-rank effect scaling:

```text
Selected Mods: Growing Power
Affected Stats: None

─────────────────────────── Selected Mods Breakdown ────────────────────────────
Mod            Ranks  Stat    Stat Change by Rank
Growing Power  R0–R5  Effect  R0: 4% / 1s, R1: 8% / 2s, R2: 13% / 3s, R3: 17% / 4s,
                              R4: 21% / 5s, R5: 25% / 6s
```

---

## 4. Key Takeaways From This Example

Tracing `Growing Power` highlights two interesting behaviors of the current parser if you ever want to extend it further:
- **Inline trigger prefixes:** Right now only standalone trigger lines ending with `:` (like `"When Damaged:\n..."`) set `condition`. Splitting an inline `"<Trigger>: <Body>"` prefix would populate `condition = "On Status Effect with Weapon"` so the `Stat` column reads `"On Status Effect with Weapon"` instead of `"Effect"`.
- **Effect description context:** In `build_mods_breakdown_table()`, `rank_values` shows the compact numbers (`4% / 1s`), whereas `build_stats_view()` also displays the full max-rank sentence (`effect["by_rank"][latest_rank]`) above the scaling table so you can read what `4%` and `1s` refer to.
