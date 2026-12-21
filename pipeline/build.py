"""Build derived fields and generated artifacts for llm-ledger.

- Recomputes the derived columns on models.csv in place.
- Generates data/generated/llm_ledger_wide.csv (one row per model, event
  types pivoted to `{event_type}_date` / `{event_type}_precision`, global
  region only, joined with models + attributes).
- Generates data/generated/llm_ledger_enriched.csv (wide LEFT JOINed to the
  latest Epoch snapshot via the crosswalk; Epoch is CC-BY and credited).
- Generates data/generated/models_latest.csv, a reading view of models.csv:
  the identifying columns with first_public_availability_date first, newest
  releases at the top, undated models last.
- Generates the coverage and treatment-date sensitivity reports and the
  README stats block, so no number in the repository can go stale.
- Generates data/generated/reschedules.csv: every time a source moved its
  date for an event (from claims.csv's superseded rows), signed in days.
- Fills `family` and `variant_role` from the model name where no curator
  has set them (schema.family_and_role).

Everything here is deterministic: fixed column orders, PK-sorted rows, no
run timestamps in output, snapshot dates taken from payload content rather
than pull day. `validate.py` rule 9 rebuilds every artifact in
GENERATED_ARTIFACTS (plus the README) in memory and byte-compares it
against the file on disk.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import market
import match as matchmod
import schema
import sensitivity
from confidence import (AGENT_VERIFIER, PROJECT_VERIFIERS, curated_model_ids, is_machine_row,
                        is_person_verified, live_claims)
from schema import (
    ATTRIBUTES, AVAILABILITY_EVENT_TYPES, EVENTS,
    FALLBACK_AVAILABILITY_EVENT_TYPES, GENERATED_DIR, MODELS,
)

# Tie priority for first_availability_via.
VIA_PRIORITY = ("weights_released", "api_ga", "consumer_rollout")
FALLBACK_VIA_PRIORITY = ("api_preview", "free_tier", "platform_availability")
ANY_AVAILABILITY = (AVAILABILITY_EVENT_TYPES | FALLBACK_AVAILABILITY_EVENT_TYPES
                    | {"platform_availability"})

# An unverified first availability this long after the announcement is
# usually a reseller's late listing or a successor sharing the name.
LONG_GAP_DAYS = 180

# Stable pivot order for the wide file.
WIDE_EVENT_ORDER = (
    "announced", "preview", "paper_published", "system_card", "api_preview",
    "api_ga", "weights_released", "consumer_rollout", "free_tier",
    "platform_availability", "price_changed", "feature_added",
    "alias_repointed", "renamed", "deprecation_announced", "retired",
)

# Epoch columns worth carrying into the enriched file, matched by substring
# against the snapshot header (Epoch occasionally renames columns).
EPOCH_CARRY_TOKENS = (
    "publication date", "parameters", "training compute", "dataset size",
    "training cost", "compute cost", "confidence", "model accessibility",
    "country", "link",
)


# Only dates precise to the day or month may become "the" availability date.
# A catalog's Jan-1 placeholder is a year, not a launch day.
HEADLINE_PRECISIONS = {"day", "month"}


def _earliest_global(events: list, model_id: str, event_types: set,
                     precisions: set | None = None) -> list:
    """Global-region events of the given types for one model, date-sorted;
    optionally restricted to the given precisions."""
    rows = [
        e for e in events
        if e["model_id"] == model_id
        and e.get("region", "global") == "global"
        and e["event_type"] in event_types
        and e.get("date")
        and (precisions is None or e.get("precision") in precisions)
    ]
    return sorted(rows, key=lambda e: e["date"])


def _pick_first(rows: list, priority: tuple) -> dict:
    """Earliest row; ties on date broken by the spec's event-type priority."""
    best_date = rows[0]["date"]
    tied = [r for r in rows if r["date"] == best_date]
    tied.sort(key=lambda r: priority.index(r["event_type"]))
    return tied[0]


def compute_derived(models: list, events: list) -> list:
    """Return models rows with spec-section-5 derived columns recomputed."""
    out, derived_family = [], []
    curated_ids = curated_model_ids(events)
    for row in models:
        row = dict(row)
        mid = row["model_id"]
        first_date, via, via_precision, via_confidence = "", "", "", ""

        primary = _earliest_global(events, mid, AVAILABILITY_EVENT_TYPES, HEADLINE_PRECISIONS)
        if primary:
            chosen = _pick_first(primary, VIA_PRIORITY)
            first_date, via = chosen["date"], chosen["event_type"]
            via_precision, via_confidence = chosen["precision"], chosen.get("confidence", "")
        else:
            # Third tier: a third-party platform listing is an upper bound on
            # public availability, better than no date at all.
            fallback = (_earliest_global(events, mid, FALLBACK_AVAILABILITY_EVENT_TYPES,
                                         HEADLINE_PRECISIONS)
                        or _earliest_global(events, mid, {"platform_availability"},
                                            HEADLINE_PRECISIONS))
            if fallback:
                chosen = _pick_first(fallback, FALLBACK_VIA_PRIORITY)
                first_date, via = chosen["date"], chosen["event_type"] + "_fallback"
                via_precision, via_confidence = chosen["precision"], chosen.get("confidence", "")

        announced = _earliest_global(events, mid, {"announced"})
        # The tiers rank event types, not evidence: an unverified date long
        # after the announcement is a late listing when a person read an
        # earlier launch, so the person-read launch headlines instead.
        # ponytail: LONG_GAP_DAYS is a fixed line; a real 7-month preview-to-GA
        # gap with an unverified GA date would be overridden too.
        late = (announced and first_date and via_confidence != "verified"
                and (date.fromisoformat(first_date)
                     - date.fromisoformat(announced[0]["date"])).days > LONG_GAP_DAYS)
        person_read = [e for e in _earliest_global(events, mid, ANY_AVAILABILITY, HEADLINE_PRECISIONS)
                       if is_person_verified(e) and e["date"] < first_date] if late else []
        if person_read:
            chosen = _pick_first(person_read, VIA_PRIORITY + FALLBACK_VIA_PRIORITY)
            first_date, via = chosen["date"], chosen["event_type"]
            if via not in AVAILABILITY_EVENT_TYPES:
                via += "_fallback"
            via_precision, via_confidence = chosen["precision"], "verified"

        row["first_public_availability_date"] = first_date
        row["first_availability_via"] = via
        row["first_availability_confidence"] = via_confidence

        anticipation = ""
        if announced and first_date:
            ann = announced[0]
            precisions_ok = {ann["precision"], via_precision} <= {"day", "month"}
            if precisions_ok:
                delta = (date.fromisoformat(first_date)
                         - date.fromisoformat(ann["date"])).days
                anticipation = str(delta)
        row["anticipation_days"] = anticipation
        curated = mid in curated_ids
        # A machine-drafted row whose weights turned up on the Hub is open
        # weight whatever a reseller flag said; curated rows are a human call.
        if (not curated and row.get("access_type") == "api_only"
                and _earliest_global(events, mid, {"weights_released"})):
            row["access_type"] = "open_weights"
        # "proprietary" on a machine row is reconcile's api_only default, not
        # a reading of the weights' terms; unknown until a source states them.
        if not curated and row.get("access_type") == "open_weights" \
                and row.get("license_family") == "proprietary":
            row["license"] = row["license_family"] = ""

        # family / variant_role come from the name unless a person reviewed
        # the model, in which case the curated values stand and only blanks
        # are filled. Recomputing (rather than filling once) means a better
        # parser reaches every machine row on the next build.
        family, role = schema.family_and_role(row.get("canonical_name") or mid)
        if not (curated and row.get("family")):
            row["family"] = family
            derived_family.append(row)
        if not (curated and row.get("variant_role")):
            row["variant_role"] = role
        out.append(row)

    # Catalogs spell the same family differently ("Qwen3" / "qwen3"); the
    # most common spelling wins for name-derived values, and a curated
    # spelling beats any number of catalog ones.
    derived_ids = {id(r) for r in derived_family}
    spellings: dict = {}
    for row in out:
        if row["family"]:
            weight = 1 if id(row) in derived_ids else len(out)
            spellings.setdefault(row["family"].lower(), Counter())[row["family"]] += weight
    for row in derived_family:
        if row["family"]:
            row["family"] = spellings[row["family"].lower()].most_common(1)[0][0]
    return out


def _wide_columns(attr_columns: tuple) -> list:
    cols = list(MODELS.columns)
    for et in WIDE_EVENT_ORDER:
        cols += [f"{et}_date", f"{et}_precision"]
    cols += [c for c in attr_columns if c != "model_id"]
    return cols


def build_wide_rows() -> tuple:
    """(columns, rows) for the wide artifact, computed from core tables."""
    models = schema.read_table(MODELS)
    events = schema.read_table(EVENTS)
    attributes = {r["model_id"]: r for r in schema.read_table(ATTRIBUTES)}

    models = compute_derived(models, events)
    columns = _wide_columns(ATTRIBUTES.columns)

    rows = []
    for m in sorted(models, key=lambda r: r["model_id"]):
        row = dict(m)
        for et in WIDE_EVENT_ORDER:
            # Repeatable event types (price_changed, platform_availability,
            # ...) pivot to their EARLIEST global occurrence; full history
            # stays in events.csv.
            found = _earliest_global(events, m["model_id"], {et})
            row[f"{et}_date"] = found[0]["date"] if found else ""
            row[f"{et}_precision"] = found[0]["precision"] if found else ""
        attr = attributes.get(m["model_id"], {})
        for c in ATTRIBUTES.columns:
            if c != "model_id":
                row[c] = attr.get(c, "")
        rows.append(row)
    return columns, rows


def _csv_bytes(columns: list, rows: list) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({c: row.get(c, "") for c in columns})
    return buf.getvalue().encode("utf-8")


def build_wide_bytes() -> bytes:
    columns, rows = build_wide_rows()
    return _csv_bytes(columns, rows)


LATEST_DATE_COLUMN = "first_public_availability_date"
# A reading view: what someone scanning "what came out" wants to see. The
# sparse curated columns (license flags, lineage) stay in models.csv.
LATEST_COLUMNS = (
    LATEST_DATE_COLUMN, "first_availability_via", "first_availability_confidence",
    "model_id", "canonical_name",
    "developer_org_id", "family", "variant_role", "model_type", "access_type",
    "license_family",
)


def latest_first(models: list) -> list:
    """models rows newest-first by availability date; undated rows last;
    model_id (ascending) breaks ties. Rows are returned unchanged."""
    rows = sorted(models, key=lambda r: r["model_id"])
    # Stable reverse sort keeps the model_id order within a date; "" (undated)
    # is the smallest ISO string so it lands at the bottom.
    rows.sort(key=lambda r: r[LATEST_DATE_COLUMN], reverse=True)
    return rows


def build_latest_bytes() -> bytes:
    models = compute_derived(schema.read_table(MODELS), schema.read_table(EVENTS))
    return _csv_bytes(list(LATEST_COLUMNS), latest_first(models))


# ---------------------------------------------------------------------------
# Enriched artifact (Epoch LEFT JOIN, CC-BY with credit)
# ---------------------------------------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _load_epoch_snapshot() -> tuple:
    """(content_date, header, rows_by_model_name) from the latest raw pull.

    The date is when this payload first appeared, so an unchanged Epoch
    file does not rewrite `epoch_snapshot_date` on every row each day."""
    csv_path = schema.snapshot_file("epoch", "all_ai_models.csv")
    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = list(reader.fieldnames or [])
        by_name = {}
        for row in reader:
            name = (row.get("Model") or row.get("System") or "").strip()
            if name and name not in by_name:
                by_name[name] = row
    return schema.snapshot_content_date("epoch", "all_ai_models.csv"), header, by_name


def build_enriched_bytes() -> bytes:
    wide_columns, wide_rows = build_wide_rows()
    snapshot_date, epoch_header, epoch_by_name = _load_epoch_snapshot()

    carry = [
        col for col in epoch_header
        if any(token in col.lower() for token in EPOCH_CARRY_TOKENS)
    ]
    epoch_columns = [f"epoch_{_slug(col)}" for col in carry]

    crosswalk = schema.read_table(schema.CROSSWALK)
    epoch_id_by_model = {
        r["model_id"]: r["identifier"]
        for r in crosswalk if r["namespace"] == "epoch"
    }

    columns = wide_columns + epoch_columns + ["epoch_snapshot_date"]
    rows = []
    for row in wide_rows:
        row = dict(row)
        epoch_row = epoch_by_name.get(epoch_id_by_model.get(row["model_id"], ""), {})
        for src_col, dst_col in zip(carry, epoch_columns):
            row[dst_col] = epoch_row.get(src_col, "")
        row["epoch_snapshot_date"] = snapshot_date
        rows.append(row)
    return _csv_bytes(columns, rows)


CAPABILITY_COLUMNS = (
    "model_id", "canonical_name", "developer_org_id", "access_type", "license_family",
    "first_public_availability_date", "eci_model", "matched_by", "eci", "eci_ci_low",
    "eci_ci_high", "eci_release_date", "eci_accessibility_group", "eci_snapshot_date",
)


def epoch_matcher(by_id: dict, crosswalk: list):
    """Epoch model name -> (ledger model_id, matched_by), or ("", "").

    The Epoch crosswalk id joins first. Otherwise a name joins when its
    normalized form is a ledger id with no Epoch id of its own and the name
    carries no dated qualifier: ECI scores "GPT-4o (May 2024)" and
    "GPT-4o (Aug 2024)" apart, and the ledger does not split them that way.
    """
    epoch_ids = {r["identifier"]: r["model_id"] for r in crosswalk if r["namespace"] == "epoch"}
    with_epoch_id = set(epoch_ids.values())

    def match(name: str) -> tuple:
        if name in epoch_ids:
            return epoch_ids[name], "crosswalk"
        if "(" in name:
            return "", ""
        key = matchmod.normalize_name(name)["key"]
        return (key, "name") if key in by_id and key not in with_epoch_id else ("", "")
    return match


def capability_rows(models: list, crosswalk: list, eci_rows: list, snapshot_date: str) -> list:
    """One row per ECI entry that names a ledger model (see epoch_matcher)."""
    by_id = {m["model_id"]: m for m in models}
    epoch_id = epoch_matcher(by_id, crosswalk)
    rows = []
    for entry in eci_rows:
        name = entry["Model"]
        model_id, matched_by = epoch_id(name)
        model = by_id.get(model_id)
        if model is None:
            continue
        rows.append({
            **{c: model[c] for c in CAPABILITY_COLUMNS[:6]},
            "eci_model": name, "matched_by": matched_by, "eci": entry["eci"],
            "eci_ci_low": entry["eci_ci_low"], "eci_ci_high": entry["eci_ci_high"],
            "eci_release_date": entry["date"],
            "eci_accessibility_group": entry["Accessibility group"],
            "eci_snapshot_date": snapshot_date,
        })
    return sorted(rows, key=lambda r: (r["model_id"], r["eci_model"]))


def build_capability_bytes() -> bytes:
    """The ECI join (CC BY 4.0, Epoch AI); generated only, never core."""
    path = schema.snapshot_file("epoch_eci", "eci_scores.csv")
    with path.open(newline="", encoding="utf-8") as fh:
        eci_rows = list(csv.DictReader(fh))
    rows = capability_rows(schema.read_table(MODELS), schema.read_table(schema.CROSSWALK),
                           eci_rows, schema.snapshot_content_date("epoch_eci", "eci_scores.csv"))
    return _csv_bytes(list(CAPABILITY_COLUMNS), rows)


MODEL_COLUMNS = ("model_id", "canonical_name", "developer_org_id", "access_type")
BENCHMARK_COLUMNS = MODEL_COLUMNS + (
    "benchmark", "epoch_model_version", "epoch_row_id", "matched_by", "score",
    "benchmark_in_eci", "epoch_snapshot_date",
)
# Epoch republishes some scores from Artificial Analysis, whose terms forbid
# redistribution; those rows are dropped.
EXCLUDED_SCORE_SOURCE = "artificialanalysis.ai"


def benchmark_rows(models: list, crosswalk: list, archive: zipfile.ZipFile,
                   snapshot_date: str) -> list:
    """One row per Epoch benchmark result on a ledger model.

    Benchmarks are the ones `benchmark_metadata.csv` gives a source file and
    a score column for; the score is that column, unchanged. A result's
    model version joins through its Epoch model group (the name ECI uses),
    so reasoning-effort variants land on their model with the version kept.
    """
    def table(member: str) -> list:
        return list(csv.DictReader(io.StringIO(archive.read(member).decode("utf-8"))))
    by_id = {m["model_id"]: m for m in models}
    epoch_id = epoch_matcher(by_id, crosswalk)
    group_of = {m["model_version"]: m["model_group"] for m in table("model_metadata.csv")}
    rows = []
    for bench in table("benchmark_metadata.csv"):
        if not (bench["source_file"] and bench["score_column"]):
            continue
        for result in table(bench["source_file"]):
            score = result[bench["score_column"]]
            cited = f"{result.get('Source', '')} {result.get('Source link', '')}"
            if not score or EXCLUDED_SCORE_SOURCE in cited:
                continue
            version = result["Model version"]
            model_id, matched_by = epoch_id(group_of.get(version) or version)
            model = by_id.get(model_id)
            if model is None:
                continue
            rows.append({
                **{c: model[c] for c in MODEL_COLUMNS},
                "benchmark": bench["benchmark"], "epoch_model_version": version,
                "epoch_row_id": result.get("id", ""), "matched_by": matched_by, "score": score,
                "benchmark_in_eci": bench["in_eci"].lower(), "epoch_snapshot_date": snapshot_date,
            })
    return sorted(rows, key=lambda r: (r["model_id"], r["benchmark"], r["epoch_model_version"],
                                       r["epoch_row_id"]))


def build_benchmark_bytes() -> bytes:
    """The Epoch benchmark hub join (CC BY 4.0, Epoch AI); generated only, never core."""
    path = schema.snapshot_file("epoch_benchmarks", "benchmark_data.zip")
    with zipfile.ZipFile(path) as archive:
        rows = benchmark_rows(schema.read_table(MODELS), schema.read_table(schema.CROSSWALK),
                              archive, schema.snapshot_content_date("epoch_benchmarks",
                                                                    "benchmark_data.zip"))
    return _csv_bytes(list(BENCHMARK_COLUMNS), rows)


ARENA_COLUMNS = MODEL_COLUMNS + (
    "arena", "arena_model", "matched_by", "publish_date", "rating", "rating_lower",
    "rating_upper", "votes", "rank",
)
_QUALIFIED = re.compile(r"(.*?)\s*\(([^()]*)\)")
_EFFORT_WORD = re.compile(r"(?:minimal|low|medium|high|xhigh|max|thinking|reasoning|\d+k)", re.I)
_DATE_WORD = re.compile(r"\d{8}|\d{4}|\d{4}-\d{2}-\d{2}")
_EFFORT_TAIL = re.compile(r"(?:[-_ ](?:minimal|low|medium|high|xhigh|max|thinking|reasoning|\d+k))+$",
                          re.I)


def arena_name_parts(name: str) -> tuple | None:
    """("Claude Opus 4.5", "20251101") for "Claude Opus 4.5 (High, 32K, 20251101)".

    A trailing parenthetical may hold reasoning-effort words and at most one
    date; anything else in it ("Athene 70B (0725 beta)") names a model the
    ledger cannot place, and the name gets None.
    """
    found = _QUALIFIED.fullmatch(name.strip())
    if not found:
        return name.strip(), ""
    words = [w for w in re.split(r"[,\s]+", found[2]) if w]
    dates = [w for w in words if _DATE_WORD.fullmatch(w)]
    efforts = [p for w in words if w not in dates for p in w.split("-")]
    if len(dates) > 1 or not all(_EFFORT_WORD.fullmatch(p) for p in efforts):
        return None
    return found[1], dates[0] if dates else ""


def arena_matcher(by_id: dict, names: set):
    """LMArena model name -> (ledger model_id, matched_by), or ("", "").

    Effort qualifiers fold onto their model, in parentheses or as an id
    tail ("claude-opus-4-6-thinking"); a tail is kept when the whole name
    is itself a ledger id ("o3-mini-high"). A dated name joins the ledger
    id that carries the same date ("gpt-4o-2024-05-13"); failing that, the
    undated ledger id, but only when the arena lists that model under one
    date and never undated: two Claude 3.5 Sonnet snapshots stay unmatched
    because the ledger holds them as one model, and "DeepSeek-R1 (0528)"
    stays off deepseek-r1 because the arena's "DeepSeek-R1" is the January
    checkpoint. A key is a ledger id or, when no other model shares it, the
    ledger's own spelling of a name ("o3" is openai-o3).
    """
    spelled = {mid: matchmod.normalize_name(m["canonical_name"])["key"] for mid, m in by_id.items()}
    spellings = Counter(spelled.values())
    known = {key: mid for mid, key in spelled.items() if spellings[key] == 1} | {mid: mid for mid in by_id}
    parts = {}
    for name in names:
        split = arena_name_parts(name)
        if split is None:
            continue
        normalized = matchmod.normalize_name(split[0])
        if normalized["key"] not in known:
            normalized = matchmod.normalize_name(_EFFORT_TAIL.sub("", split[0]))
        parts[name] = (normalized["key"], split[1] or normalized["snapshot_suffix"])
    dates_of = defaultdict(set)
    for key, day in parts.values():
        dates_of[key].add(day.replace("-", ""))

    def match(name: str) -> tuple:
        if name not in parts:
            return "", ""
        key, day = parts[name]
        if not day:
            return (known[key], "name") if key in known else ("", "")
        compact = day.replace("-", "")
        for candidate in (f"{key}-{day}", f"{key}-{compact}",
                          f"{key}-{compact[:4]}-{compact[4:6]}-{compact[6:]}"):
            if candidate in known:
                return known[candidate], "name_snapshot"
        if key in known and dates_of[key] == {compact}:
            return known[key], "name_one_snapshot"
        return "", ""
    return match


def _whole(value: str) -> str:
    """'1234.0' -> '1234': vote counts and ranks are stored as floats upstream."""
    return value[:-2] if value.endswith(".0") else value


def arena_rows(models: list, leaderboard: list) -> list:
    """One row per overall-category LMArena rating of a ledger model, per
    arena and leaderboard publish date; ratings are copied unchanged."""
    by_id = {m["model_id"]: m for m in models}
    arena_id = arena_matcher(by_id, {r["model_name"] for r in leaderboard})
    rows = []
    for entry in leaderboard:
        model_id, matched_by = arena_id(entry["model_name"])
        model = by_id.get(model_id)
        if model is None:
            continue
        rows.append({
            **{c: model[c] for c in MODEL_COLUMNS},
            "arena": entry["arena"], "arena_model": entry["model_name"], "matched_by": matched_by,
            "publish_date": entry["leaderboard_publish_date"], "rating": entry["rating"],
            "rating_lower": entry["rating_lower"], "rating_upper": entry["rating_upper"],
            "votes": _whole(entry["vote_count"]), "rank": _whole(entry["rank"]),
        })
    return sorted(rows, key=lambda r: (r["model_id"], r["arena"], r["publish_date"],
                                       r["arena_model"]))


def build_arena_bytes() -> bytes:
    """The LMArena leaderboard history join (CC BY 4.0, LMArena); generated only."""
    path = schema.snapshot_file("lmarena", "leaderboard_overall.csv")
    with path.open(newline="", encoding="utf-8") as fh:
        leaderboard = list(csv.DictReader(fh))
    return _csv_bytes(list(ARENA_COLUMNS), arena_rows(schema.read_table(MODELS), leaderboard))


# Paper 5's thresholds: a model is technically obsolete once it ranks below
# the top 30 of every arena and never returns; out of OpenRouter's daily
# top 50 for this many days through the latest ranking day, its usage is.
TOP_RANK = 30
USAGE_EXIT_DAYS = 30
OBSOLESCENCE_COLUMNS = MODEL_COLUMNS + (
    "first_public_availability_date", "arena_first_date", "arena_best_rank",
    "arena_last_top30_date", "technical_obsolete_date", "technical_obsolete_age_days",
    "openrouter_top50_first_date", "openrouter_top50_last_date", "usage_obsolete_date",
    "usage_obsolete_age_days", "openrouter_last_listed_date",
)


def technical_obsolescence(best_rank_by_day: dict) -> dict:
    """From {leaderboard day: the model's best rank across arenas that day}:
    the first day, the best rank, the last day in the top TOP_RANK, and the
    first later day it appears ranked below it. A model never in the top
    TOP_RANK is obsolete on its first day; one whose last appearance is in
    the top TOP_RANK is not obsolete."""
    days = sorted(best_rank_by_day)
    top = [d for d in days if best_rank_by_day[d] <= TOP_RANK]
    last_top = top[-1] if top else ""
    after = [d for d in days if d > last_top]
    return {"arena_first_date": days[0], "arena_best_rank": str(min(best_rank_by_day.values())),
            "arena_last_top30_date": last_top, "technical_obsolete_date": after[0] if after else ""}


def _age_days(start: str, end: str) -> str:
    return str((date.fromisoformat(end) - date.fromisoformat(start)).days) if start and end else ""


def obsolescence_rows(models: list, arena: list, usage: list, availability: list) -> list:
    """One row per ledger model seen on LMArena, in OpenRouter's daily top 50,
    or delisted from OpenRouter while observed."""
    ranks: dict = defaultdict(dict)
    for r in arena:
        day, rank = r["publish_date"], int(r["rank"])
        ranks[r["model_id"]][day] = min(rank, ranks[r["model_id"]].get(day, rank))
    top50: dict = defaultdict(set)
    for r in usage:
        if r["model_id"]:
            top50[r["model_id"]].add(r["date"])
    latest_ranking = max((r["date"] for r in usage), default="")
    listed: dict = {}
    for r in availability:
        if r["source"] == "openrouter" and r["model_id"]:
            listed[r["model_id"]] = max(listed.get(r["model_id"], ""), r["last_observed"])
    latest_listing = max((r["last_observed"] for r in availability if r["source"] == "openrouter"),
                         default="")
    rows = []
    for m in models:
        mid = m["model_id"]
        delisted = listed.get(mid, "") if listed.get(mid, latest_listing) < latest_listing else ""
        if mid not in ranks and mid not in top50 and not delisted:
            continue
        row = {c: m[c] for c in MODEL_COLUMNS} | {
            "first_public_availability_date": m["first_public_availability_date"],
            "openrouter_last_listed_date": delisted}
        row |= technical_obsolescence(ranks[mid]) if mid in ranks else {}
        if mid in top50:
            last = date.fromisoformat(max(top50[mid]))
            days_out = (date.fromisoformat(latest_ranking) - last).days
            row |= {"openrouter_top50_first_date": min(top50[mid]),
                    "openrouter_top50_last_date": last.isoformat(),
                    "usage_obsolete_date": (last + timedelta(days=1)).isoformat()
                    if days_out >= USAGE_EXIT_DAYS else ""}
        start = m["first_public_availability_date"]
        row["technical_obsolete_age_days"] = _age_days(start, row.get("technical_obsolete_date", ""))
        row["usage_obsolete_age_days"] = _age_days(start, row.get("usage_obsolete_date", ""))
        rows.append(row)
    return sorted(rows, key=lambda r: r["model_id"])


def build_obsolescence_bytes() -> bytes:
    """Technical (LMArena rank) and usage (OpenRouter top 50, listing)
    obsolescence dates per ledger model."""
    models = schema.read_table(MODELS)
    path = schema.snapshot_file("lmarena", "leaderboard_overall.csv")
    with path.open(newline="", encoding="utf-8") as fh:
        arena = arena_rows(models, list(csv.DictReader(fh)))
    usage = schema.read_table(schema.USAGE_OBSERVATIONS, schema.OBSERVATIONS_DIR)
    availability = schema.read_table(schema.AVAILABILITY_OBSERVATIONS, schema.OBSERVATIONS_DIR)
    return _csv_bytes(list(OBSOLESCENCE_COLUMNS), obsolescence_rows(models, arena, usage, availability))


DESCENDANT_COLUMNS = MODEL_COLUMNS + ("repo_id", "relation", "descendants", "hub_stats_date")


def build_descendants_bytes() -> bytes:
    """Hub repos naming each ledger model's repos as a direct base model,
    by relation, from the newest hub-stats week."""
    path = schema.snapshot_file("hub_stats", "descendants.csv", max_age_days=None)
    with path.open(newline="", encoding="utf-8") as fh:
        counts = list(csv.DictReader(fh))
    by_id = {m["model_id"]: m for m in schema.read_table(MODELS)}
    hf = {r["identifier"]: by_id[r["model_id"]] for r in schema.read_table(schema.CROSSWALK)
          if r["namespace"] == "huggingface"}
    rows = [{c: hf[r["repo_id"]][c] for c in MODEL_COLUMNS} | r | {"hub_stats_date": path.parent.name}
            for r in counts if r["repo_id"] in hf]
    rows.sort(key=lambda r: (r["model_id"], r["repo_id"], r["relation"]))
    return _csv_bytes(list(DESCENDANT_COLUMNS), rows)


RESEARCH_MONTHLY_COLUMNS = ("month", "family", "papers")
FIRST_MENTION_COLUMNS = (
    "model_id", "canonical_name", "family", "access_type", "weights_released_date",
    "first_public_availability_date", "first_mention", "first_mention_arxiv_id",
    "days_to_first_mention",
)


def research_monthly_rows(mentions: list) -> list:
    """Papers per family per month, a paper counted once per family in the
    month of the earliest version that names the family or one of its models."""
    first: dict = {}
    for r in mentions:
        key = (r["family"], r["arxiv_id"])
        first[key] = min(first.get(key, r["submitted"]), r["submitted"])
    counts: dict = {}
    for (family, _), day in first.items():
        counts[(day[:7], family)] = counts.get((day[:7], family), 0) + 1
    return [{"month": month, "family": family, "papers": str(n)}
            for (month, family), n in sorted(counts.items())]


def first_mention_rows(models: list, events: list, mentions: list, harvested_from: str) -> list:
    """Each model a paper names by its own spelling, with the first such
    paper. `days_to_first_mention` counts from first public availability
    and is blank when the model was available before the harvest began,
    since earlier papers were not read."""
    first: dict = {}
    for r in sorted(mentions, key=lambda r: (r["submitted"], r["arxiv_id"])):
        if r["model_id"]:
            first.setdefault(r["model_id"], r)
    rows = []
    for m in models:
        hit = first.get(m["model_id"])
        if hit is None:
            continue
        weights = _earliest_global(events, m["model_id"], {"weights_released"})
        available = m["first_public_availability_date"]
        days = ""
        if available and available >= harvested_from:
            days = str((date.fromisoformat(hit["submitted"]) - date.fromisoformat(available)).days)
        rows.append({
            **{c: m[c] for c in ("model_id", "canonical_name", "family", "access_type")},
            "weights_released_date": weights[0]["date"] if weights else "",
            "first_public_availability_date": available,
            "first_mention": hit["submitted"], "first_mention_arxiv_id": hit["arxiv_id"],
            "days_to_first_mention": days,
        })
    return sorted(rows, key=lambda r: r["model_id"])


def _research_inputs() -> tuple:
    state = json.loads((schema.STAGING_DIR / "research_harvest.json").read_text(encoding="utf-8"))
    return schema.read_table(schema.RESEARCH_MENTIONS, schema.OBSERVATIONS_DIR), state


def build_research_monthly_bytes() -> bytes:
    mentions, _ = _research_inputs()
    return _csv_bytes(list(RESEARCH_MONTHLY_COLUMNS), research_monthly_rows(mentions))


def build_first_mentions_bytes() -> bytes:
    mentions, state = _research_inputs()
    rows = first_mention_rows(schema.read_table(MODELS), schema.read_table(EVENTS), mentions,
                              state["harvested_from"])
    return _csv_bytes(list(FIRST_MENTION_COLUMNS), rows)


README_STATS_START = "<!-- stats:start -->"
README_STATS_END = "<!-- stats:end -->"


def latest_pull_date() -> str:
    """Newest day on which any source pull stored a payload, read from the
    committed manifests so a rebuild anywhere prints the same date."""
    days = [m.parent.name for m in schema.RAW_DIR.glob("*/*/manifest.json")
            if any("sha256" in entry for entry in json.loads(m.read_text(encoding="utf-8")).values())]
    if not days:
        raise FileNotFoundError(f"no raw manifest under {schema.RAW_DIR} records a payload")
    return max(days)


def build_readme_stats(models: list, events: list, claims: list, organizations: list,
                       data_as_of: str) -> str:
    """The README's headline paragraph, computed so it can never go stale."""
    n = len(models)
    conf = Counter(e["confidence"] for e in events)
    verified = [e for e in events if e["confidence"] == "verified"]
    platform_own = sum(1 for e in verified if e["event_type"] == "platform_availability")
    by_person = sum(1 for e in verified
                    if e["verified_by"] not in PROJECT_VERIFIERS and not is_machine_row(e))
    curated = len(curated_model_ids(events))
    corroborated = len({e["model_id"] for e in verified}) - curated
    cn = {o["org_id"] for o in organizations if o["country"] == "CN"}
    open_w = [m for m in models if m["access_type"] == "open_weights"]
    dated = sorted(m["first_public_availability_date"] for m in models
                   if m["first_public_availability_date"])

    def pct(part: int, whole: int) -> str:
        return f"{100 * part / whole:.0f}%" if whole else "0%"

    return "\n".join([
        f"Data as of {data_as_of}, the latest source pull. Exact counts: {n} models from "
        f"{len({m['developer_org_id'] for m in models})} organizations, {len(events)} dated "
        f"events, backed by {len(live_claims(claims))} live source claims. First availability runs from "
        f"{dated[0]} to {dated[-1]}. {pct(len(open_w), n)} of the models are open-weight; "
        f"Chinese labs make up {pct(sum(m['developer_org_id'] in cn for m in open_w), len(open_w))} "
        f"of those.",
        "",
        f"Read the counts together with their confidence labels. {pct(conf['verified'], len(events))} of events are "
        f"`verified` (two independent sources agreed within two days, or a platform reported "
        f"its own listing); {pct(platform_own, len(verified))} of those are a platform's own "
        f"listing timestamp, and {by_person} were checked by a named person. Per model: "
        f"{pct(curated, n)} have a verified event a person read from a primary page such as a "
        f"vendor blog or deprecation table, {pct(corroborated, n)} have only machine-corroborated "
        f"events, and the remaining {pct(n - curated - corroborated, n)} rest on a single "
        f"source. Filter on `events.confidence` before treating a date as settled.",
    ])


def render_readme(text: str, stats: str) -> str:
    """Replace whatever sits between the README stats markers."""
    start = text.index(README_STATS_START) + len(README_STATS_START)
    end = text.index(README_STATS_END)
    return text[:start] + "\n" + stats + "\n" + text[end:]


def build_readme_bytes() -> bytes:
    readme = schema.REPO_ROOT / "README.md"
    stats = build_readme_stats(
        compute_derived(schema.read_table(MODELS), schema.read_table(EVENTS)),
        schema.read_table(EVENTS), schema.read_table(schema.CLAIMS),
        schema.read_table(schema.ORGANIZATIONS), latest_pull_date())
    return render_readme(readme.read_text(encoding="utf-8"), stats).encode("utf-8")


DECLINED_PATH = schema.REPO_ROOT / "data" / "agent_declined.csv"
DECLINED_WINDOW_DAYS = 7


def _agent_section(events: list, declined: list) -> list:
    """What the page-reading agent published and what it declined over the
    last DECLINED_WINDOW_DAYS days on record (ending at the latest run in
    data/agent_declined.csv, so a rebuild is reproducible)."""
    agent = [e for e in events if e["verified_by"] == AGENT_VERIFIER and not is_machine_row(e)]
    by_model: dict = {}
    for e in events:
        by_model.setdefault(e["model_id"], []).append(e)
    agent_only = [mid for mid, evs in by_model.items()
                  if all(e["verified_by"] == AGENT_VERIFIER and not is_machine_row(e) for e in evs)]
    lines = ["", "## Page-reading agent", "",
             f"- Events it wrote: {len(agent)} (verified "
             f"{sum(e['confidence'] == 'verified' for e in agent)}, single-source inferred "
             f"{sum(e['confidence'] == 'inferred' for e in agent)})",
             f"- Models no catalog has listed yet (withdrawn after 60 days unless one does): "
             f"{len(agent_only)}"]
    if not declined:
        return lines + ["- Declined: no runs recorded yet"]
    last = max(date.fromisoformat(r["date"]) for r in declined)
    window = [r for r in declined
              if (last - date.fromisoformat(r["date"])).days < DECLINED_WINDOW_DAYS]
    counts = Counter()
    for r in window:
        counts[r["reason"]] += int(r["count"])
    lines += ["", f"Declined in the {DECLINED_WINDOW_DAYS} days to {last.isoformat()}, by reason:",
              "", "| reason | count |", "|---|---|"]
    lines += [f"| {reason} | {n} |" for reason, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return lines


def _read_declined() -> list:
    if not DECLINED_PATH.exists():
        return []
    with DECLINED_PATH.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def build_coverage_report(models: list, events: list, organizations: list,
                          declined: tuple = ()) -> str:
    """Per-organization coverage and confidence, so nobody reads the row
    count as the number of checked dates."""
    org_name = {o["org_id"]: o["short_name"] or o["canonical_name"] for o in organizations}
    by_org: dict = {}
    for m in models:
        by_org.setdefault(m["developer_org_id"], []).append(m)
    events_by_model: dict = {}
    for e in events:
        events_by_model.setdefault(e["model_id"], []).append(e)

    def pct(part: int, whole: int) -> str:
        return f"{100 * part / whole:.0f}%" if whole else "-"

    curated = curated_model_ids(events)
    corroborated = {e["model_id"] for e in events if e["confidence"] == "verified"} - curated
    lines = [
        "# Coverage report",
        "",
        "Generated by `pipeline/build.py` from the core tables. A model is",
        "`curated` when a person verified at least one of its events from a",
        "primary page (vendor blog, deprecation table, arXiv), `corroborated` when",
        "its other verified events are machine rows (two independent sources agreed",
        "or a platform reported its own event) or agent-read pages a catalog agreed",
        "with, and `single-source` when no event",
        "reached `verified`. Filter on `events.confidence` before treating a date",
        "as settled.",
        "",
        f"- Models: {len(models)}; events: {len(events)}",
        f"- Models: curated {len(curated)}, corroborated {len(corroborated)}, "
        f"single-source {len(models) - len(curated) - len(corroborated)}",
        "- Event confidence: " + ", ".join(
            f"{c} {sum(1 for e in events if e['confidence'] == c)}"
            for c in ("verified", "inferred", "disputed")),
        f"- Open-weight models with no `license_family` (license tag missing or "
        f"`other`): {sum(1 for m in models if m['access_type'] == 'open_weights' and not m['license_family'])}"
        f" of {sum(1 for m in models if m['access_type'] == 'open_weights')}",
        "",
        "## By organization",
        "",
        "| org | models | events | curated | corroborated | single-source | events verified |",
        "|---|---|---|---|---|---|---|",
    ]
    for org_id, rows in sorted(by_org.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        evs = [e for m in rows for e in events_by_model.get(m["model_id"], [])]
        ids = {m["model_id"] for m in rows}
        n_curated, n_corroborated = len(ids & curated), len(ids & corroborated)
        verified = sum(1 for e in evs if e["confidence"] == "verified")
        lines.append(
            f"| {org_name.get(org_id, org_id)} | {len(rows)} | {len(evs)} | "
            f"{n_curated} | {n_corroborated} | {len(rows) - n_curated - n_corroborated} | "
            f"{pct(verified, len(evs))} |")

    lines += ["", "## By event type", "", "| event_type | rows | verified | inferred | disputed |",
              "|---|---|---|---|---|"]
    types = sorted({e["event_type"] for e in events},
                   key=lambda t: (-sum(1 for e in events if e["event_type"] == t), t))
    for t in types:
        rows = [e for e in events if e["event_type"] == t]
        lines.append(f"| {t} | {len(rows)} | "
                     + " | ".join(str(sum(1 for e in rows if e["confidence"] == c))
                                  for c in ("verified", "inferred", "disputed")) + " |")
    lines += _agent_section(events, list(declined))
    return "\n".join(lines) + "\n"


def build_coverage_bytes() -> bytes:
    models = compute_derived(schema.read_table(MODELS), schema.read_table(EVENTS))
    return build_coverage_report(models, schema.read_table(EVENTS),
                                 schema.read_table(schema.ORGANIZATIONS),
                                 tuple(_read_declined())).encode("utf-8")


def build_sensitivity_bytes() -> bytes:
    models = {m["model_id"]: m for m in schema.read_table(MODELS)}
    return sensitivity.build_sensitivity_report(schema.read_table(EVENTS), models).encode("utf-8")


RESCHEDULE_COLUMNS = ("event_id", "model_id", "event_type", "platform", "source",
                      "source_url", "first_party", "from_date", "to_date",
                      "days_moved", "observed_on")


def build_reschedule_rows(events: list, claims: list) -> list:
    """One row per time a source moved its date for an event: each
    superseded claim paired with the next statement from the same source
    (the next superseded one by observation date, else the live one).
    `days_moved` is signed: positive means the date slipped later."""
    by_event = {e["event_id"]: e for e in events}
    by_source: dict = {}
    for c in claims:
        by_source.setdefault((c["event_id"], urlparse(c["source_url"]).netloc), []).append(c)
    rows = []
    for (event_id, _), group in by_source.items():
        history = sorted((c for c in group if c["superseded_on"]),
                         key=lambda c: (c["superseded_on"], c["date"]))
        if not history:
            continue
        # A source with several live claims (rare) is read as assess reads
        # it: by its earliest statement.
        live = min((c for c in group if not c["superseded_on"]), key=lambda c: c["date"])
        e = by_event[event_id]
        for old, new in zip(history, history[1:] + [live]):
            moved = (date.fromisoformat(new["date"]) - date.fromisoformat(old["date"])).days
            rows.append({
                "event_id": event_id, "model_id": e["model_id"],
                "event_type": e["event_type"], "platform": e["platform"],
                "source": old["label"].split(" (")[0], "source_url": old["source_url"],
                "first_party": old["first_party"], "from_date": old["date"],
                "to_date": new["date"], "days_moved": str(moved),
                "observed_on": old["superseded_on"],
            })
    return sorted(rows, key=lambda r: (r["event_id"], r["source_url"], r["observed_on"], r["from_date"]))


def build_reschedules_bytes() -> bytes:
    rows = build_reschedule_rows(schema.read_table(EVENTS), schema.read_table(schema.CLAIMS))
    return _csv_bytes(list(RESCHEDULE_COLUMNS), rows)


def build_market_bytes() -> bytes:
    """The market view for the newest observed day."""
    observations = market.load_observations()
    return market.market_bytes(market.latest_observed_day(observations),
                               schema.read_table(MODELS), observations)


def build_price_changes_bytes() -> bytes:
    """Every observed price change on a ledger model, by source and provider."""
    return market.price_changes_bytes(schema.read_table(MODELS), market.load_observations())


# Every generated artifact, with the function that rebuilds it from the
# core tables. `main` writes them; validate.py rule 9 byte-compares them.
GENERATED_ARTIFACTS = (
    ("llm_ledger_wide.csv", build_wide_bytes),
    ("llm_ledger_enriched.csv", build_enriched_bytes),
    ("models_latest.csv", build_latest_bytes),
    ("coverage_report.md", build_coverage_bytes),
    ("sensitivity_report.md", build_sensitivity_bytes),
    ("reschedules.csv", build_reschedules_bytes),
    ("market_on_date.csv", build_market_bytes),
    ("price_changes.csv", build_price_changes_bytes),
    ("llm_ledger_capability.csv", build_capability_bytes),
    ("llm_ledger_benchmarks.csv", build_benchmark_bytes),
    ("llm_ledger_arena.csv", build_arena_bytes),
    ("obsolescence.csv", build_obsolescence_bytes),
    ("hub_descendants.csv", build_descendants_bytes),
    ("research_mentions_monthly.csv", build_research_monthly_bytes),
    ("research_first_mentions.csv", build_first_mentions_bytes),
)


def long_gap_review_rows(models: list) -> list:
    """One review row per model whose unverified first availability falls
    more than LONG_GAP_DAYS after its announcement; a person decides."""
    return [{
        "kind": "long_announce_gap", "left_source": "ledger", "left_key": m["model_id"],
        "right_source": "", "right_key": "", "score": m["anticipation_days"],
        "note": (f"{m['first_availability_via']} {m['first_public_availability_date']} is "
                 f"{m['anticipation_days']}d after the announcement and unverified: "
                 "confirm the launch date or reject the later listing"),
    } for m in models
        if m["anticipation_days"] and int(m["anticipation_days"]) > LONG_GAP_DAYS
        and m["first_availability_confidence"] != "verified"]


_VERSIONED_FAMILY = re.compile(r"^(.*?[a-z])-?(\d+(?:-\d+)*)$")  # "qwen3-5" -> qwen, 3-5
_SIZE_END = re.compile(r"\d+[bmk]$")  # "bloomz-1b7": the trailing number is a size


def predecessor_review_rows(models: list) -> list:
    """Predecessor leads from `family` version order, for a person to accept.

    Models of one developer whose family is a stem plus a version
    ("GLM-4.6", "GLM-4.7") and whose ids carry the same rest after the
    family ("-flash", "-8b-instruct") form a line; each model's lead is
    the one model at the next lower version. No lead when that version
    holds several models, the newer model already has a predecessor, the
    older one a different successor, or the dates run backwards (GPT-4.5
    shipped before GPT-4.1).
    """
    lines: dict = {}
    for m in models:
        family = re.sub(r"[^a-z0-9]+", "-", m["family"].lower()).strip("-")
        hit = _VERSIONED_FAMILY.match(family)
        if not hit or _SIZE_END.search(hit.group(1)) or not m["model_id"].startswith(family):
            continue
        rest = m["model_id"][len(family):]
        if rest and not rest.startswith("-"):
            continue
        version = tuple(int(n) for n in hit.group(2).split("-"))
        line = lines.setdefault((m["developer_org_id"], hit.group(1), rest), {})
        line.setdefault(version, []).append(m)
    rows = []
    for line in lines.values():
        versions = sorted(line)
        for lower, higher in zip(versions, versions[1:]):
            if len(line[lower]) != 1:
                continue
            old = line[lower][0]
            for new in line[higher]:
                if new["predecessor_id"] or old["successor_id"] not in ("", new["model_id"]):
                    continue
                old_day, new_day = (old["first_public_availability_date"],
                                    new["first_public_availability_date"])
                if old_day and new_day and new_day < old_day:
                    continue
                rows.append({
                    "kind": "predecessor_lead", "left_source": "ledger",
                    "left_key": new["model_id"], "right_source": "ledger",
                    "right_key": old["model_id"], "score": "",
                    "note": (f"{old['family']} ({old_day or 'undated'}) -> "
                             f"{new['family']} ({new_day or 'undated'}); set predecessor_id "
                             "/ successor_id in models.csv, or reject"),
                })
    return sorted(rows, key=lambda r: r["left_key"])


def duplicate_review_rows(models: list) -> list:
    """One `duplicate_lead` per pair of one developer's models whose ids
    differ only by a brand word (seed-1-6 and doubao-seed-1-6). A lead,
    not an error: a person checks the pair is one model before merging."""
    org_of = {m["model_id"]: m["developer_org_id"] for m in models}
    rows = []
    for m in models:
        for twin in matchmod.brand_variants(m["model_id"], m["developer_org_id"]):
            if org_of.get(twin) == m["developer_org_id"] and len(twin) > len(m["model_id"]):
                rows.append({
                    "kind": "duplicate_lead", "left_source": "ledger",
                    "left_key": m["model_id"], "right_source": "ledger", "right_key": twin,
                    "score": "",
                    "note": "ids differ only by a brand word; if one model, fold one into "
                            "the other with repair.merge_models, else reject"})
    return sorted(rows, key=lambda r: (r["left_key"], r["right_key"]))


def stamp_observed(rows: list, today: str) -> int:
    """Give rows written without an `observed_on` (hand edits, agent merges)
    the day the ledger first saw them: today. Returns how many were stamped."""
    blank = [r for r in rows if not r["observed_on"]]
    for r in blank:
        r["observed_on"] = today
    return len(blank)


def main() -> int:
    today = date.today().isoformat()
    for table in (EVENTS, schema.CLAIMS):
        rows = schema.read_table(table)
        if stamp_observed(rows, today):
            schema.write_table(table, rows)
    models = compute_derived(schema.read_table(MODELS), schema.read_table(EVENTS))
    schema.write_table(MODELS, models)
    print("build: derived fields recomputed on data/core/models.csv")
    gaps = long_gap_review_rows(models)
    schema.merge_review_queue(gaps, replace_kinds=("long_announce_gap",))
    print(f"build: {len(gaps)} long announce-to-availability gap(s) queued for review")
    leads = predecessor_review_rows(models)
    schema.merge_review_queue(leads, replace_kinds=("predecessor_lead",))
    print(f"build: {len(leads)} predecessor lead(s) queued for review")
    twins = duplicate_review_rows(models)
    schema.merge_review_queue(twins, replace_kinds=("duplicate_lead",))
    print(f"build: {len(twins)} duplicate lead(s) queued for review")

    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    for filename, regenerate in GENERATED_ARTIFACTS:
        try:
            payload = regenerate()
        except FileNotFoundError as exc:
            # Only the Epoch join needs a raw snapshot; nothing is invented.
            print(f"build: SKIPPED {filename} ({exc})")
            continue
        (GENERATED_DIR / filename).write_bytes(payload)
        print(f"build: wrote data/generated/{filename}")
    (schema.REPO_ROOT / "README.md").write_bytes(build_readme_bytes())
    print("build: refreshed the README stats block")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
