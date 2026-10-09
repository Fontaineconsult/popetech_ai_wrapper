# Plan: metric snapshot export

Status: implemented on `feature/metric-snapshot` (2026-10-09); acceptance check passed. Written 2026-10-09 from a read-only investigation run from the
ATI_Analysis project. Branch to create: `feature/metric-snapshot`, off `master`.

## Goal

Add a read-only export that turns Pope Tech's org-level scan aggregates into a small,
stable JSON document: one per org per date. The ATI_Analysis project will store these as
Metric data in its Neo4j graph and report them against web success indicators (1.4-web
first). This repo produces the file. It does not know about the graph, and it writes
nothing to Pope Tech.

The headline breakdown is the eight WAVE error categories below. All 18 raw WAVE error
types are kept too, so the grouping can change later without a re-pull.

## Out of scope

- Anything in ATI_Analysis: the Metric model, the graph write, reporting.
- Starting scans, crawls or reports. Every call is a GET, and the Agent runs with
  `writable=False`.
- Per-site metrics. Per-site rows go in the optional breakdown file only.
- Document (Grackle) scans from the `documents` endpoint. That is a separate metric for later.

## What the API does (verified 2026-10-02 against all three orgs)

1. `GET /organizations/{org}/reports/aggregates` returns `data.results` with blocks
   `errors`, `contrast`, `alerts`, `features`, `structural`, `aria`, `contrast_density`,
   `automated_aim_score`, and `totals`.
2. **`errors.total` already includes contrast.** `very_low_contrast` is an item inside
   `errors.items`, and `contrast.total` repeats the same number. Example, SF State: errors 65,429,
   contrast 54,957, so errors excluding contrast is 10,472. Adding `errors + contrast`
   double counts.
3. `totals` is `{"pages": int, "pages_delta": int}`. `pages` is the page count behind
   the totals. It is the only per-page denominator available for past dates.
4. **`items` is a list for `errors` and `alerts`, and a dict for `aria`, `contrast`,
   `features`, and `structural`.** Each item is `{key, name, count, pages}`, where
   `pages` is the number of pages on which the item occurs.
5. The org totals equal the sum of each website's latest scan. Summing
   `latest_scan_total_errors` over `/websites` reproduces `errors.total` exactly. They
   show the current state, not cumulative counts.
6. **`date_filter=YYYY-MM-DD` returns the snapshot as of that date.** Other formats
   (`YYYY-MM`, ranges, `last_30_days`, `30`) are ignored silently and return current data.
7. **Before history starts, the API returns a zero-filled payload, not an error.**
   On 2025-07-01, all three orgs return `errors.total = 0` with no other blocks. History
   starts around 2026-01 for Sonoma and mid-2026 for SF State and East Bay. A zero here
   means "no data". It must never be read as "no errors".
8. Count fields on `/websites` sometimes arrive as strings with thousands separators
   (`"active_pages_count": "1,112"`). `agent._num` returns 0.0 for these.
9. Page scope moves a lot between snapshots. Sonoma's pages went 24,280 → 10,423 → 17,284
   across 2026-01-01, 2026-06-30 and 2026-10-01, and raw counts moved with them. Per-page
   rates are the comparable figure.

## Existing bugs to fix first

- `Agent.summarize_aggregates` ranks top items only when `items` is a Mapping
  (`agent.py:283`). Because `errors` and `alerts` are lists, `ptq aggregates --top N`
  silently returns no top items for them. Accept both shapes.
- `agent._num` cannot parse `"1,112"`. Strip `,` before `float()`. Add a test.

## WAVE error categories (version 1)

Put the mapping in a new module `pope_tech/wave_categories.py` as data, with a
`CATEGORY_MAP_VERSION = 1` constant. Any error key not in the map goes to `other`,
and its key is listed in the snapshot's `unmapped_error_keys` so it is visible.

| Category key | Label | WAVE error keys |
|---|---|---|
| `contrast` | Contrast | `very_low_contrast` |
| `linked_documents` | Linked documents | `link_to_pdf_with_errors`, `link_to_untagged_pdf` |
| `images` | Images | `missing_alternative_text`, `linked_image_missing_alternative_text` |
| `links_buttons` | Links and buttons | `empty_link`, `empty_button`, `broken_skip_link` |
| `page_structure` | Page structure | `empty_heading`, `empty_table_header`, `missing_or_uninformative_page_title`, `language_missing_or_invalid` |
| `forms` | Forms | `missing_form_label`, `multiple_form_labels`, `empty_form_label` |
| `aria` | ARIA | `broken_aria_reference`, `broken_aria_menu` |
| `media` | Media | `youtube_video_missing_captions` |
| `other` | Other | anything unmapped |

Note for the label text: `linked_documents` counts page links to bad PDFs. It does
not count the PDFs themselves, so call it "Links to inaccessible documents" in any
reader-facing label.

## Output contract: `popetech-metric-snapshot/1`

One JSON object per org per `as_of` date.

```json
{
  "schema": "popetech-metric-snapshot/1",
  "category_map_version": 1,
  "org": {"slug": "san-francisco-state-university", "campus": "sfsu",
          "name": "San Francisco State University (CSU System)"},
  "as_of": "2026-10-01",
  "has_data": true,
  "source": {"tool": "pope-tech",
             "endpoint": "/organizations/san-francisco-state-university/reports/aggregates",
             "query": {"date_filter": "2026-10-01"},
             "retrieved_at": "2026-10-09T17:02:00Z"},
  "coverage": {"pages": 24508, "pages_delta": 125,
               "sites_total": 290, "sites_scanned": 125, "sites_basis": "current"},
  "errors": {
    "incl_contrast": 65429,
    "excl_contrast": 10472,
    "excl_contrast_per_page": 0.4273,
    "categories": {
      "contrast":         {"count": 54957, "pages": 14226},
      "linked_documents": {"count": 3593,  "pages": null},
      "images":           {"count": 80,    "pages": null},
      "links_buttons":    {"count": 229,   "pages": null},
      "page_structure":   {"count": 5180,  "pages": null},
      "forms":            {"count": 501,   "pages": null},
      "aria":             {"count": 759,   "pages": null},
      "media":            {"count": 130,   "pages": null},
      "other":            {"count": 0,     "pages": null}
    },
    "types": [{"key": "empty_heading", "name": "Empty heading", "category": "page_structure",
               "count": 4971, "pages": 1978}],
    "unmapped_error_keys": []
  },
  "alerts": {"total": 428281, "per_page": 17.475},
  "breakdown_file": {"path": "sfsu_2026-10-01_breakdown.json", "sha256": "…"}
}
```

Field rules:
- `campus` is the short code the ATI graph uses: `sfsu`, `ssu`, `csueb`. Keep the slug-to-code
  map next to the category map.
- `has_data` is false when `totals.pages` is missing or zero, or when every result block is
  absent or zero. When it is false, every count and rate is `null`, never 0. `source` and `as_of` are still filled.
- A category's `pages` is `null` unless the category has exactly one type. Per-type
  `pages` cannot be added across types, because one page can have several.
- Rates are `count / coverage.pages`, rounded to 4 decimals, and `null` when pages is 0 or null.
- `sites_total` and `sites_scanned` come from `/websites` (`scan_count > 0`). The API
  gives no past site counts, so for any `as_of` before today set both to `null`
  and `sites_basis` to `"unavailable_for_past_dates"`. For today set `"current"`.
- `types` lists all 18 (or however many come back) raw error types, sorted by count descending.
- Invariant, checked before writing: `sum(categories[*].count) == errors.incl_contrast`
  and `errors.excl_contrast == errors.incl_contrast - categories.contrast.count`. If either
  fails, raise. Do not write the file.
- Features, structural and ARIA element counts are not defects, so they are left out of the
  snapshot. They stay in the breakdown file.

Breakdown file (optional, `--include-breakdown`): the raw aggregates payload as returned,
plus the per-website rows from `/websites` when `as_of` is today. Write it with sorted keys
and a fixed `indent`, and record its `sha256` in the snapshot. That file is the scan
artifact that backs the numbers in the snapshot.

## Implementation steps

1. Fix `_num` and `summarize_aggregates` (see above), with tests.
2. Add `pope_tech/wave_categories.py` with the map, labels, version and slug-to-campus map.
3. Add `Agent.metric_snapshot(org, as_of=None, include_breakdown=False) -> dict`.
   - If `as_of` is None, use today, and do not send `date_filter`. Keep the date in
     `source.query` anyway, so the record states the date it holds.
   - Reuse `self.client.dashboard.aggregates(org=slug, date_filter=as_of)`.
   - Raise `ValueError` for an `as_of` that is not `YYYY-MM-DD`, because the API would ignore it silently.
4. Add `Agent.metric_snapshots(orgs, dates) -> list[dict]` for backfill. It does a plain
   loop with no concurrency, so the API rate limits stay safe.
5. Add a `ptq metric-snapshot` command:
   - `--org <slug>` or `--all-orgs`
   - `--as-of YYYY-MM-DD` (repeatable) or `--monthly-from YYYY-MM-DD` (1st of each month
     from that date up to today, plus today)
   - `--out <dir>`: write one `<campus>_<as_of>.json` per snapshot (and
     `<campus>_<as_of>_breakdown.json` with `--include-breakdown`). Without `--out`, print JSON.
   - Read-only. Refuse `--write` with exit code 4, like the other commands.
   - Add an entry to `catalog`, and a section to `skills/ptq/SKILL.md` and `recipes.md`.
6. Tests in `tests/test_metric_snapshot.py`, all offline against a fake client, following `test_agent.py`:
   - a fixture trimmed from a real SF State payload: categories sum to the total, `excl_contrast`
     is correct, rates are correct;
   - list-shaped and dict-shaped `items` both handled;
   - an unmapped key goes to `other` and is listed;
   - a zero-filled pre-history payload gives `has_data: false` and nulls, not zeros;
   - a bad `as_of` format raises;
   - a past `as_of` gives null site counts with `sites_basis` set;
   - the invariant violation raises;
   - the breakdown sha256 is stable across two runs on the same input.

## Acceptance check (live, read-only)

`ptq metric-snapshot --all-orgs --as-of 2026-10-01 --out snapshots/` must produce three
files whose numbers match the 2026-10-02 pull:

| campus | incl_contrast | contrast | excl_contrast | pages |
|---|---|---|---|---|
| sfsu | 65,429 | 54,957 | 10,472 | 24,508 |
| ssu | 22,638 | 9,106 | 13,532 | 17,284 |
| csueb | 81,299 | 25,505 | 55,794 | 9,485 |

(The SSU row is the `date_filter=2026-10-01` result, which differs from the current
undated pull of 22,981 / 9,081. Both were observed. Re-confirm before asserting.)

`ptq metric-snapshot --org sonoma --as-of 2025-07-01` must return `has_data: false`.

## Hand-off to ATI_Analysis

The consumer reads only the files described by the contract above. A breaking change
to the contract increments `schema` (`popetech-metric-snapshot/2`). A change to the
category grouping increments `category_map_version` only.
