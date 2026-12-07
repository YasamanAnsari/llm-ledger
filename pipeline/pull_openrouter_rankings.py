"""OpenRouter's public daily token ranking, from its Data API.

`GET /api/v1/datasets/rankings-daily` returns, for each day since
2025-01-01, the 50 public models that processed the most tokens on
OpenRouter plus one `other` row for everything else. The dataset is CC BY
4.0; cite it as "Source: OpenRouter (openrouter.ai/rankings), as of
<as_of>. Licensed under CC BY 4.0." Every pull re-reads the whole span
(OpenRouter may revise past days) and rewrites
data/observations/usage_observations.csv from it; the payloads go under
data/raw/openrouter_rankings/<day>/ with their `meta` block. A row whose
figures match the row on file keeps that row's `as_of` and `source_url`,
so a daily pull changes only the days OpenRouter added or revised.

The same endpoint takes a `category` filter (programming, roleplay, legal,
...). That slice is a sampled, upsampled dataset served by ISO week only,
so it goes to usage_category_observations.csv with `week_start` in place
of `date`; its token counts are estimates.

Needs OPENROUTER_API_KEY; without it the puller skips. Spans are at most
366 days (the API's limit); the API allows 30 requests a minute.

Usage:
    python pipeline/pull_openrouter_rankings.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch
import observe
import schema

SOURCE = "openrouter_rankings"
ENDPOINT = "https://openrouter.ai/api/v1/datasets/rankings-daily"
FIRST_DAY = date(2025, 1, 1)
MAX_SPAN_DAYS = 366


def spans(first: date, last: date, whole_weeks: bool = False) -> list:
    """(start, end) pairs covering first..last, each at most MAX_SPAN_DAYS
    days inclusive. With `whole_weeks` every span but the last ends on a
    Sunday, so a weekly bucket is never cut by a span boundary and asked
    for twice."""
    out, start = [], first
    while start <= last:
        end = min(start + timedelta(days=MAX_SPAN_DAYS - 1), last)
        if whole_weeks and end < last:
            end -= timedelta(days=(end.weekday() + 1) % 7)
        out.append((start, end))
        start = end + timedelta(days=1)
    return out


def permaslug_ids(listings: list) -> dict:
    """Permaslug -> OpenRouter model id, from model listings (each the
    `data` of a /api/v1/models payload). The ranking names a model by its
    dated `canonical_slug`; ':free', ':batch' and the like are variants of
    one id. A slug that two base ids claimed is left out."""
    found: dict = defaultdict(set)
    for listing in listings:
        for m in listing:
            if m.get("canonical_slug"):
                found[m["canonical_slug"]].add(m["id"].split(":")[0])
    return {slug: next(iter(ids)) for slug, ids in found.items() if len(ids) == 1}


def archived_listings() -> list:
    """Every OpenRouter /models payload kept under data/raw/openrouter."""
    return [json.loads(p.read_text(encoding="utf-8"))["data"]
            for p in sorted((schema.RAW_DIR / "openrouter").glob("*/models.json"))]


def carry_forward(rows: list, on_file: list, model_ids: set) -> int:
    """Fill a blank `model_id` with the model the rows on file gave the
    same permaslug, and return how many rows were filled. OpenRouter drops
    a delisted model from /models, and a fresh checkout holds only today's
    listing, so without this a delisting would blank the model's past
    rows. A slug the file gave two models, or a model no longer in the
    ledger, is not carried. To undo a wrong match, blank it in the file."""
    seen: dict = defaultdict(set)
    for r in on_file:
        if r["model_id"]:
            seen[r["model_permaslug"].split(":")[0]].add(r["model_id"])
    known = {slug: next(iter(ids)) for slug, ids in seen.items()
             if len(ids) == 1 and ids <= model_ids}
    filled = 0
    for r in rows:
        carried = known.get(r["model_permaslug"].split(":")[0])
        if carried and not r["model_id"]:
            r["model_id"] = carried
            filled += 1
    return filled


def keep_first_reading(rows: list, on_file: list, table: schema.Table) -> None:
    """Give a row that matches the row on file in every other column that
    row's `as_of` and `source_url`: the response its figures were first
    read from."""
    reading = ("as_of", "source_url")
    stated = [c for c in table.columns if c not in reading]
    first = {tuple(r[c] for c in stated): r for r in on_file}
    for r in rows:
        earlier = first.get(tuple(r[c] for c in stated))
        if earlier:
            r.update({c: earlier[c] for c in reading})


def usage_rows(payload: dict, url: str, resolve, slug_ids: dict) -> list:
    """Rows of usage_observations for one API response. Token counts stay
    the exact integers the API states (as strings); `rank` orders a day's
    named models by tokens, ties sharing the higher rank. A permaslug the
    listings do not know is looked up as an id itself. The API omits the
    `other` row when nothing fell outside the top 50 (a thin sampled week),
    so a day carries at most one."""
    by_day: dict = defaultdict(list)
    for r in payload["data"]:
        if not r["total_tokens"].isdigit():
            raise ValueError(f"{SOURCE}: {r['date']} {r['model_permaslug']} total_tokens "
                             f"{r['total_tokens']!r} is not a whole number")
        by_day[r["date"]].append(r)
    rows = []
    for day, entries in by_day.items():
        if sum(1 for r in entries if r["model_permaslug"] == schema.USAGE_OTHER) > 1:
            raise ValueError(f"{SOURCE}: {day} carries more than one `other` row")
        total = sum(int(r["total_tokens"]) for r in entries)
        named = sorted((int(r["total_tokens"]) for r in entries
                        if r["model_permaslug"] != schema.USAGE_OTHER), reverse=True)
        for r in entries:
            slug, tokens = r["model_permaslug"], int(r["total_tokens"])
            other = slug == schema.USAGE_OTHER
            base = slug.split(":")[0]
            rows.append({
                "date": day, "model_permaslug": slug,
                "model_id": "" if other else resolve("openrouter", "openrouter",
                                                     slug_ids.get(base, base)),
                "total_tokens": r["total_tokens"],
                "rank": "" if other else str(named.index(tokens) + 1),
                "day_total_tokens": str(total), "as_of": payload["meta"]["as_of"],
                "source_url": url})
    return rows


def category_rows(payload: dict, url: str, resolve, slug_ids: dict, category: str) -> list:
    """Rows of usage_category_observations for one `category` response:
    the daily rows with the week's Monday as `week_start`."""
    return [{"week_start": r.pop("date"), "category": category,
             "week_total_tokens": r.pop("day_total_tokens"), **r}
            for r in usage_rows(payload, url, resolve, slug_ids)]


def main() -> int:
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        print(f"{SOURCE}: OPENROUTER_API_KEY not set; skipped")
        return 0
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    resolve = observe.model_resolver(schema.read_table(schema.CROSSWALK))
    slug_ids = permaslug_ids(archived_listings())
    model_ids = {m["model_id"] for m in schema.read_table(schema.MODELS)}
    on_file = {table.name: schema.read_table(table, schema.OBSERVATIONS_DIR)
               if (schema.OBSERVATIONS_DIR / table.filename).exists() else []
               for table in (schema.USAGE_OBSERVATIONS, schema.USAGE_CATEGORY_OBSERVATIONS)}
    matched = [r for rows in on_file.values() for r in rows]

    def pull(start: date, end: date, category: str = "") -> tuple:
        """Fetch and archive one span; (payload, url). Sleeps after the
        call to stay under the API's 30 requests a minute."""
        query = f"start_date={start}&end_date={end}" + (f"&category={category}" if category else "")
        url = f"{ENDPOINT}?{query}"
        raw = fetch.get_bytes(url, headers={"Authorization": f"Bearer {key}"})
        slice_name = f"_{category.replace('/', '-')}" if category else ""
        schema.write_snapshot(SOURCE, f"rankings-daily{slice_name}_{start}_{end}.json", raw, url)
        payload = json.loads(raw)
        print(f"{SOURCE}: {category or 'all'} {start}..{end}: {len(payload['data'])} rows, "
              f"as of {payload['meta']['as_of']}")
        time.sleep(2.5)
        return payload, url

    rows = []
    for start, end in spans(FIRST_DAY, yesterday):
        rows += usage_rows(*pull(start, end), resolve, slug_ids)
    days = {r["date"] for r in rows}
    missing = (yesterday - FIRST_DAY).days + 1 - len(days)
    if missing:
        print(f"{SOURCE}: {missing} days between {FIRST_DAY} and {yesterday} have no rows")
    carried = carry_forward(rows, matched, model_ids)
    keep_first_reading(rows, on_file[schema.USAGE_OBSERVATIONS.name], schema.USAGE_OBSERVATIONS)
    schema.write_table(schema.USAGE_OBSERVATIONS, rows, schema.OBSERVATIONS_DIR)
    mapped = sum(1 for r in rows if r["model_id"])
    print(f"{SOURCE}: {len(rows)} rows over {len(days)} days, {mapped} mapped to a ledger model "
          f"({carried} by the match already on file)")

    by_category = []
    for category in schema.USAGE_CATEGORIES:
        for start, end in spans(FIRST_DAY, yesterday, whole_weeks=True):
            by_category += category_rows(*pull(start, end, category), resolve, slug_ids, category)
    weeks = {r["week_start"] for r in by_category}
    carry_forward(by_category, matched, model_ids)
    keep_first_reading(by_category, on_file[schema.USAGE_CATEGORY_OBSERVATIONS.name],
                       schema.USAGE_CATEGORY_OBSERVATIONS)
    schema.write_table(schema.USAGE_CATEGORY_OBSERVATIONS, by_category, schema.OBSERVATIONS_DIR)
    print(f"{SOURCE}: {len(by_category)} category rows over {len(weeks)} weeks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
