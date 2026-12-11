# quota-panel-staleness-detector

A **pure-function**, offline utility for detecting whether a quota/token usage
panel is stale relative to a source of truth. It does **not** fetch data,
poll, or run any network activity — simply call the provided functions with
the snapshots you already have and the current epoch timestamp.

## What it is **not**

* Not a live monitor that continuously watches a dashboard.
* Not a scraper or API client — it never reads the panel or the source.
* Not a background daemon — you invoke the functions manually with the data
  you already have.

## Snapshots

| Field           | Type                           | Required? | Description |
|-----------------|--------------------------------|-----------|-------------|
| `as_of_ts`      | `int`/`float` (epoch seconds)  | Yes       | When the snapshot was taken. |
| `input_tokens`  | `int` (non-negative)           | Yes       | Input tokens recorded. |
| `output_tokens` | `int` (non-negative)           | Yes       | Output tokens recorded. |
| `rows`          | `int` (non-negative)           | Yes (panel) | Rows shown by the panel. |
| `count`         | `int` (non-negative)           | Yes (source) | Rows in the source. |

All timestamps are **epoch seconds** (as used by `time.time()`). The caller
must supply `now_ts` — the function never calls the clock internally.

## Checks

`check_panel(panel, source, now_ts)` compares one panel snapshot against the
source snapshot:

| Issue      | Condition |
|------------|-----------|
| **stale**    | Panel `as_of_ts` is older than `max_age_seconds` (default **7200** s). |
| **empty**    | Panel shows 0 rows while the source has rows — the classic "panel shows 0 but the source is not empty" failure. |
| **mismatch** | Panel counters differ from the source counters by more than `tolerance_tokens` (default **0**). Only checked when the source snapshot is not newer than the panel snapshot; a newer source simply means the panel has not caught up yet. |

`detect_frozen(prev_panel, curr_panel, prev_source, curr_source, now_ts)`
compares two snapshots taken at different times: the panel is **frozen**
when its counters and row count are identical across both snapshots while
the source counters moved in between. If the source did not move either,
the panel is simply `ok` — nothing changed anywhere.

Verdict precedence, worst first: `frozen` > `empty` > `mismatch` >
`stale` > `ok`. A result lists every issue found, not just the worst one.

## Usage

```python
from src.staleness import check_panel, detect_frozen, summarize

now = 1700000000
panel = {"as_of_ts": now - 60, "input_tokens": 1000,
         "output_tokens": 200, "rows": 10}
source = {"as_of_ts": now - 60, "input_tokens": 1000,
          "output_tokens": 200, "count": 10}

result = check_panel(panel, source, now)
print(summarize(result))
# ok: panel fresh, counters match

# A panel frozen for two days while the source kept moving:
old_panel = {"as_of_ts": now - 172800, "input_tokens": 1000,
             "output_tokens": 200, "rows": 10}
old_source = {"as_of_ts": now - 172800, "input_tokens": 1000,
              "output_tokens": 200, "count": 10}
new_source = {"as_of_ts": now - 60, "input_tokens": 1500,
              "output_tokens": 300, "count": 14}
frozen = detect_frozen(old_panel, panel, old_source, new_source, now)
print(summarize(frozen))
# frozen: frozen
```

Custom thresholds via `config_from_dict({"max_age_seconds": 300,
"tolerance_tokens": 5})`.

## Tests

```sh
python3 -m unittest discover -s tests
# 33 tests, all passing
```
