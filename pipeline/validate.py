"""Validation for llm-ledger core tables and generated artifacts.

Implements the rules listed in docs/schema.md. Exits nonzero when any rule
fails. Warnings (rule 4's scheduled-future `retired` events) are printed but
do not fail the run.

Usage:
    python pipeline/validate.py                # rules + churn guard vs. HEAD
    python pipeline/validate.py --allow-churn  # intentional migration
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import schema
from confidence import MACHINE_SOURCE_TYPES, live_claims
from schema import (
    ACCESS_TYPES, AVAILABILITY_EVENT_TYPES, BOOL_VALUES, CONFIDENCES,
    CORE_TABLES, CROSSWALK_NAMESPACES, DERIVATIVE_TYPES,
    EPOCH_FORBIDDEN_COLUMN_TOKENS, EVENT_TYPES,
    FALLBACK_AVAILABILITY_EVENT_TYPES, FEATURE_ADDED_DETAILS,
    FIRST_AVAILABILITY_VIA, IDENTITY_NAMESPACES, LICENSE_FAMILIES, MODALITIES,
    MODEL_TYPES, ORG_TYPES, PLATFORMS, PRECISIONS, REASONING_TYPES,
    REASONING_VISIBILITY, RELEASE_VALUES, REPLACEMENT_EVENT_TYPES, SOURCE_TYPES,
    VARIANT_ROLES,
    date_matches_precision,
)

EVENTS_FILENAME = schema.EVENTS.filename

# Event chain that must be non-decreasing in time (rule 4).
ORDER_CHAIN = ("announced", "preview", "api_preview", "api_ga")
# Availability that precedes the announcement by more than this is bad data
# (an aggregator date or a pre-created repo), not a quiet launch.
ANNOUNCE_LAG_ERROR_DAYS = 30


def _is_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def check_rule1_keys(tables: dict) -> list:
    """PK uniqueness on all tables; all FKs resolve."""
    errors = []
    for table in CORE_TABLES:
        seen = set()
        for row in tables[table.name]:
            key = tuple(row.get(c, "") for c in table.pk)
            if any(not part for part in key):
                errors.append(f"rule1: {table.name} row with empty PK component: {key}")
            elif key in seen:
                errors.append(f"rule1: {table.name} duplicate PK {key}")
            seen.add(key)

    org_ids = {r["org_id"] for r in tables["organizations"]}
    model_ids = {r["model_id"] for r in tables["models"]}

    for row in tables["organizations"]:
        parent = row.get("parent_org_id", "")
        if parent and parent not in org_ids:
            errors.append(f"rule1: org {row['org_id']} parent_org_id '{parent}' unresolved")

    model_fk_cols = (
        "base_model_id", "parent_model_id", "snapshot_of",
        "predecessor_id", "successor_id",
    )
    for row in tables["models"]:
        dev = row.get("developer_org_id", "")
        if dev not in org_ids:
            errors.append(f"rule1: model {row['model_id']} developer_org_id '{dev}' unresolved")
        for col in model_fk_cols:
            ref = row.get(col, "")
            if ref and ref not in model_ids:
                errors.append(f"rule1: model {row['model_id']} {col} '{ref}' unresolved")

    for name in ("events", "crosswalk", "attributes"):
        for row in tables[name]:
            if row["model_id"] not in model_ids:
                errors.append(f"rule1: {name} references unknown model_id '{row['model_id']}'")
    for row in tables["events"]:
        ref = row.get("replacement_model_id", "")
        if ref and ref not in model_ids:
            errors.append(f"rule1: event {row['event_id']} replacement_model_id '{ref}' unresolved")

    event_ids = {r["event_id"] for r in tables["events"]}
    for row in tables.get("claims", []):
        if row["event_id"] not in event_ids:
            errors.append(f"rule1: claims references unknown event_id '{row['event_id']}'")
    return errors


def check_rule2_required_event_fields(tables: dict) -> list:
    """Every event: valid source_url, non-empty precision and confidence."""
    errors = []
    for row in tables["events"]:
        eid = row["event_id"]
        if not _is_url(row.get("source_url", "")):
            errors.append(f"rule2: event {eid} source_url missing or invalid: '{row.get('source_url', '')}'")
        if not row.get("precision"):
            errors.append(f"rule2: event {eid} missing precision")
        if not row.get("confidence"):
            errors.append(f"rule2: event {eid} missing confidence")
        if not row.get("region"):
            errors.append(f"rule2: event {eid} missing region")
    return errors


def check_rule3_date_precision(tables: dict) -> list:
    errors = []
    for row in tables["events"]:
        if row.get("precision") in PRECISIONS:
            if not date_matches_precision(row.get("date", ""), row["precision"]):
                errors.append(
                    f"rule3: event {row['event_id']} date '{row.get('date', '')}' "
                    f"inconsistent with precision '{row['precision']}'"
                )
    return errors


def check_rule4_temporal_sanity(tables: dict, today: date) -> tuple:
    """Ordering constraints per model+region; future events fail except retired."""
    errors, warnings = [], []
    by_model_region: dict = {}
    scheduled = 0
    for row in tables["events"]:
        try:
            d = date.fromisoformat(row.get("date", ""))
        except ValueError:
            continue  # rule 3 already reports malformed dates
        by_model_region.setdefault((row["model_id"], row.get("region", "global")), []).append((row, d))

        if d > today:
            if row["event_type"] == "retired":
                scheduled += 1
            else:
                errors.append(f"rule4: event {row['event_id']} ({row['event_type']}) dated in the future: {d}")
    if scheduled:
        warnings.append(f"rule4: {scheduled} retired event(s) are scheduled in the future "
                        "(published shutdown dates)")

    for (model_id, region), items in by_model_region.items():
        firsts = {}
        for row, d in items:
            et = row["event_type"]
            if et not in firsts or d < firsts[et]:
                firsts[et] = d
        for i, earlier in enumerate(ORDER_CHAIN):
            for later in ORDER_CHAIN[i + 1:]:
                if earlier in firsts and later in firsts and firsts[earlier] > firsts[later]:
                    errors.append(
                        f"rule4: model {model_id} ({region}): {earlier} {firsts[earlier]} "
                        f"after {later} {firsts[later]}"
                    )
        # Deprecation and retirement pair up per platform scope: a host can
        # retire a model before its vendor announces the vendor's own
        # shutdown (Azure dropped GPT-4 in 2025; OpenAI announced in 2026).
        scoped: dict = {}
        for row, d in items:
            key = (row["event_type"], row.get("platform", ""))
            if key not in scoped or d < scoped[key]:
                scoped[key] = d
        for (et, platform), announced_on in scoped.items():
            retired_on = scoped.get(("retired", platform))
            if et == "deprecation_announced" and retired_on and announced_on > retired_on:
                where = f"{region}, {platform}" if platform else region
                errors.append(
                    f"rule4: model {model_id} ({where}): deprecation_announced "
                    f"{announced_on} after retired {retired_on}"
                )
        if "announced" in firsts:
            availability = [
                (firsts[et], et) for et in
                AVAILABILITY_EVENT_TYPES | FALLBACK_AVAILABILITY_EVENT_TYPES | {"platform_availability"}
                if et in firsts
            ]
            if availability:
                first_avail, via = min(availability)
                lag = (firsts["announced"] - first_avail).days
                msg = (f"rule4: model {model_id} ({region}): {via} {first_avail} "
                       f"precedes announced {firsts['announced']} by {lag}d")
                if lag > ANNOUNCE_LAG_ERROR_DAYS:
                    errors.append(msg)
                elif lag > 0:
                    warnings.append(msg)
    return errors, warnings


def check_rule5_confidence_contracts(tables: dict) -> list:
    errors = []
    for row in tables["events"]:
        eid = row["event_id"]
        if row.get("confidence") == "disputed" and not row.get("notes", "").strip():
            errors.append(f"rule5: disputed event {eid} has empty notes")
        if row.get("confidence") == "verified":
            if not row.get("verified_by"):
                errors.append(f"rule5: verified event {eid} missing verified_by")
            if not row.get("verified_date"):
                errors.append(f"rule5: verified event {eid} missing verified_date")
    return errors


def check_rule6_model_coverage(tables: dict) -> list:
    errors = []
    events_by_model: dict = {}
    for row in tables["events"]:
        events_by_model.setdefault(row["model_id"], set()).add(row["event_type"])
    anchor_types = (
        {"announced", "platform_availability"} | AVAILABILITY_EVENT_TYPES
        | FALLBACK_AVAILABILITY_EVENT_TYPES
    )
    for row in tables["models"]:
        mid = row["model_id"]
        types = events_by_model.get(mid, set())
        if not types:
            errors.append(f"rule6: model {mid} has no events")
        elif row.get("is_derivative", "false") != "true" and not (types & anchor_types):
            errors.append(f"rule6: non-derivative model {mid} lacks announced/availability events")
    return errors


def check_rule7_acyclic_lineage(tables: dict) -> list:
    errors = []
    edges: dict = {}
    for row in tables["models"]:
        for col in ("snapshot_of", "base_model_id", "parent_model_id"):
            ref = row.get(col, "")
            if ref:
                edges.setdefault(row["model_id"], set()).add(ref)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {mid: WHITE for mid in {r["model_id"] for r in tables["models"]}}

    def dfs(node: str, path: list) -> None:
        color[node] = GRAY
        for nxt in edges.get(node, ()):
            if color.get(nxt, BLACK) == GRAY:
                errors.append(f"rule7: lineage cycle involving {' -> '.join(path + [node, nxt])}")
            elif color.get(nxt) == WHITE:
                dfs(nxt, path + [node])
        color[node] = BLACK

    for mid in sorted(color):
        if color[mid] == WHITE:
            dfs(mid, [])
    return errors


def check_rule8_vocabularies(tables: dict) -> list:
    """Controlled-vocab columns contain only allowed values."""
    errors = []

    def check(kind: str, key: str, value: str, allowed: set, required: bool = False) -> None:
        if not value:
            if required:
                errors.append(f"rule8: {kind} {key} missing required value")
            return
        if value not in allowed:
            errors.append(f"rule8: {kind} {key} invalid value '{value}' (allowed: {sorted(allowed)})")

    for row in tables["organizations"]:
        key = f"org {row['org_id']}"
        check(key, "org_type", row.get("org_type", ""), ORG_TYPES)
        check(key, "is_active", row.get("is_active", ""), BOOL_VALUES, required=True)

    for row in tables["models"]:
        key = f"model {row['model_id']}"
        check(key, "variant_role", row.get("variant_role", ""), VARIANT_ROLES)
        check(key, "model_type", row.get("model_type", ""), MODEL_TYPES, required=True)
        check(key, "access_type", row.get("access_type", ""), ACCESS_TYPES, required=True)
        check(key, "license_family", row.get("license_family", ""), LICENSE_FAMILIES)
        check(key, "is_derivative", row.get("is_derivative", ""), BOOL_VALUES, required=True)
        check(key, "derivative_type", row.get("derivative_type", ""), DERIVATIVE_TYPES)
        check(key, "first_availability_via", row.get("first_availability_via", ""), FIRST_AVAILABILITY_VIA)
        check(key, "first_availability_confidence", row.get("first_availability_confidence", ""), CONFIDENCES)
        for col in ("license_has_usage_thresholds", "license_requires_separate_agreement",
                    "license_has_branding_clause", "license_has_use_restrictions"):
            check(key, col, row.get(col, ""), BOOL_VALUES)
        for col in ("training_data_released", "training_code_released"):
            check(key, col, row.get(col, ""), RELEASE_VALUES)
        if row.get("is_derivative") == "true" and not row.get("derivative_type"):
            errors.append(f"rule8: model {row['model_id']} is_derivative without derivative_type")

    for row in tables["events"]:
        key = f"event {row['event_id']}"
        check(key, "event_type", row.get("event_type", ""), EVENT_TYPES, required=True)
        check(key, "precision", row.get("precision", ""), PRECISIONS, required=True)
        check(key, "source_type", row.get("source_type", ""), SOURCE_TYPES, required=True)
        check(key, "confidence", row.get("confidence", ""), CONFIDENCES, required=True)
        # `platform` is required for platform_availability and optional
        # elsewhere (a retirement on Azure is not a retirement at OpenAI).
        if row.get("event_type") == "platform_availability" and not row.get("platform"):
            errors.append(f"rule8: {key} platform_availability requires platform")
        check(key, "platform", row.get("platform", ""), PLATFORMS)
        if row.get("event_type") == "feature_added":
            check(key, "detail", row.get("detail", ""), FEATURE_ADDED_DETAILS, required=True)
        if row.get("event_type") == "license_changed":
            old, sep, new = row.get("detail", "").partition("->")
            if not (sep and old.strip() and new.strip()):
                errors.append(f"rule8: {key} license_changed detail must be 'old->new'")
        if row.get("event_type") == "version_observed" and not row.get("detail"):
            errors.append(f"rule8: {key} version_observed requires the version id in detail")
        if row.get("replacement_model_id") and row.get("event_type") not in REPLACEMENT_EVENT_TYPES:
            errors.append(f"rule8: {key} replacement_model_id is only allowed on "
                          f"{sorted(REPLACEMENT_EVENT_TYPES)}")
        if row.get("replacement_model_id") == row.get("model_id"):
            errors.append(f"rule8: {key} names itself as its replacement")
        expected_prefix = f"{row.get('model_id', '')}-{row.get('event_type', '')}-"
        if not (row["event_id"].startswith(expected_prefix)
                and row["event_id"][len(expected_prefix):].isdigit()):
            errors.append(f"rule8: {key} id does not follow {{model_id}}-{{event_type}}-{{seq}}")
        if not date_matches_precision(row.get("observed_on", ""), "day"):
            errors.append(f"rule8: {key} observed_on '{row.get('observed_on', '')}' is not ISO")

    for row in tables["crosswalk"]:
        key = f"crosswalk {row['model_id']}/{row['namespace']}"
        check(key, "namespace", row.get("namespace", ""), CROSSWALK_NAMESPACES, required=True)

    for row in tables.get("claims", []):
        key = f"claim {row['event_id']}/{row['source_url']}"
        check(key, "source_type", row.get("source_type", ""), SOURCE_TYPES, required=True)
        for col in ("bound", "first_party"):
            check(key, col, row.get(col, ""), BOOL_VALUES, required=True)
        if not _is_url(row.get("source_url", "")):
            errors.append(f"rule8: {key} source_url invalid")
        if not date_matches_precision(row.get("date", ""), "day"):
            errors.append(f"rule8: {key} date '{row.get('date', '')}' is not ISO")
        if row.get("superseded_on") and not date_matches_precision(row["superseded_on"], "day"):
            errors.append(f"rule8: {key} superseded_on '{row['superseded_on']}' is not ISO")
        observed = row.get("observed_on", "")
        if not date_matches_precision(observed, "day"):
            errors.append(f"rule8: {key} observed_on '{observed}' is not ISO")
        elif row.get("superseded_on") and row["superseded_on"] < observed:
            errors.append(f"rule8: {key} superseded_on precedes observed_on {observed}")

    for row in tables["attributes"]:
        key = f"attributes {row['model_id']}"
        # reasoning_type is optional: catalogs say whether a model reasons,
        # not how, and the ledger does not guess.
        check(key, "reasoning_type", row.get("reasoning_type", ""), REASONING_TYPES)
        check(key, "reasoning_tokens_visible", row.get("reasoning_tokens_visible", ""), REASONING_VISIBILITY)
        for col in ("reasoning_supported", "reasoning_tokens_billed",
                    "reasoning_is_separate_checkpoint", "supports_tool_use",
                    "supports_structured_output", "supports_caching"):
            check(key, col, row.get(col, ""), BOOL_VALUES)
        for col in ("modality_in", "modality_out"):
            for modality in filter(None, row.get(col, "").split("|")):
                check(key, col, modality, MODALITIES)
    return errors


def check_rule9_determinism(core_dir: Path) -> list:
    """Generated artifacts and the README stats regenerate byte-identically
    from the core tables."""
    import build  # local import: build depends on schema only

    errors = []
    for filename, regenerate in build.GENERATED_ARTIFACTS + (("README.md", build.build_readme_bytes),):
        path = (schema.REPO_ROOT if filename == "README.md" else schema.GENERATED_DIR) / filename
        if not path.exists():
            continue  # artifact not built yet; nothing to compare
        try:
            fresh = regenerate()
        except FileNotFoundError:
            # Raw dumps are not redistributed (manifests only), so a fresh
            # clone cannot rerun this comparison; `make pull` restores it.
            continue
        if fresh != path.read_bytes():
            errors.append(f"rule9: {filename} is not byte-identical to a fresh rebuild")
    return errors


def check_rule11_claims_coverage(tables: dict) -> list:
    """Machine-owned events rest on claims; curated events carry none."""
    errors = []
    claimed = {c["event_id"] for c in tables.get("claims", [])}
    for row in tables["events"]:
        machine = row.get("source_type") in MACHINE_SOURCE_TYPES
        if machine and row["event_id"] not in claimed:
            errors.append(f"rule11: machine event {row['event_id']} has no claims")
        elif not machine and row["event_id"] in claimed:
            errors.append(f"rule11: curated event {row['event_id']} carries claims")
    return errors


def check_rule12_identifier_uniqueness(tables: dict) -> list:
    """A machine identifier names one model (that model's snapshots and
    children excepted)."""
    errors = []
    parent = {m["model_id"]: {m.get("snapshot_of", ""), m.get("parent_model_id", "")} - {""}
              for m in tables["models"]}
    owners: dict = {}
    for row in tables["crosswalk"]:
        if row["namespace"] in IDENTITY_NAMESPACES:
            owners.setdefault((row["namespace"], row["identifier"]), set()).add(row["model_id"])
    for (ns, ident), mids in sorted(owners.items()):
        roots = {m for m in mids if not (parent.get(m, set()) & mids)}
        if len(roots) > 1:
            errors.append(f"rule12: {ns}:{ident} maps to several models {sorted(roots)}")
    return errors


def check_rule13_access_type_events(tables: dict) -> list:
    """An api_only model cannot have a weights_released event."""
    errors = []
    with_weights = {e["model_id"] for e in tables["events"] if e["event_type"] == "weights_released"}
    for m in tables["models"]:
        if m.get("access_type") == "api_only" and m["model_id"] in with_weights:
            errors.append(f"rule13: model {m['model_id']} is api_only but has a weights_released event")
    return errors


def check_rule15_open_weight_licenses(tables: dict) -> tuple:
    """Open weights cannot carry a proprietary license family (error); an
    open-weight model with no family is a coverage gap (one warning)."""
    open_weight = [m for m in tables["models"] if m.get("access_type") == "open_weights"]
    errors = [f"rule15: model {m['model_id']} is open_weights but license_family is proprietary"
              for m in open_weight if m.get("license_family") == "proprietary"]
    blank = sum(1 for m in open_weight if not m.get("license_family"))
    warnings = ([f"rule15: {blank} of {len(open_weight)} open-weight models have no license_family"]
                if blank else [])
    return errors, warnings


def check_rule14_claim_history(tables: dict) -> list:
    """A superseded claim is what a source said before it moved its date:
    the same source must still have a live claim on that event."""
    errors = []
    live = {(c["event_id"], urlparse(c["source_url"]).netloc)
            for c in live_claims(tables.get("claims", []))}
    for c in tables.get("claims", []):
        if c.get("superseded_on") and (c["event_id"], urlparse(c["source_url"]).netloc) not in live:
            errors.append(f"rule14: superseded claim {c['event_id']}/{c['source_url']} {c['date']} "
                          "has no live claim from the same source")
    return errors


def check_rule16_observation_runs(tables: dict) -> list:
    """Observation runs have ISO bounds in order, resolve to a known model
    when they name one, and never overlap for one (source, provider, id)."""
    errors = []
    model_ids = {m["model_id"] for m in tables["models"]}
    for table in schema.OBSERVATION_TABLES:
        runs: dict = {}
        for r in tables.get(table.name, []):
            key = f"{table.name} {r['source']}/{r['provider']}/{r['api_id']} {r['first_observed']}"
            if not (date_matches_precision(r["first_observed"], "day")
                    and date_matches_precision(r["last_observed"], "day")
                    and r["first_observed"] <= r["last_observed"]):
                errors.append(f"rule16: {key} has bad bounds ..{r['last_observed']}")
                continue
            if r["model_id"] and r["model_id"] not in model_ids:
                errors.append(f"rule16: {key} names unknown model {r['model_id']}")
            if table is schema.MODEL_VERSIONS and (
                    r["version_kind"] not in schema.VERSION_KINDS or not r["version_id"]):
                errors.append(f"rule16: {key} needs a version_kind in "
                              f"{sorted(schema.VERSION_KINDS)} and a version_id")
            runs.setdefault((r["source"], r["provider"], r["api_id"]), []).append(r)
        for subject, group in runs.items():
            group.sort(key=lambda r: r["first_observed"])
            for prev, nxt in zip(group, group[1:]):
                if nxt["first_observed"] <= prev["last_observed"]:
                    errors.append(f"rule16: {table.name} {'/'.join(subject)} runs overlap "
                                  f"at {nxt['first_observed']}")
    return errors


ARXIV_ID = re.compile(r"^\d{4}\.\d{4,5}$|^[a-z\-]+(\.[A-Z]{2})?/\d{7}$")


def check_rule17_research_mentions(tables: dict) -> list:
    """A research mention is unique per (paper version, model or family),
    names a known model or else only a family, and carries its version's day."""
    errors, seen = [], set()
    model_ids = {m["model_id"] for m in tables["models"]}
    for r in tables.get(schema.RESEARCH_MENTIONS.name, []):
        key = tuple(r[c] for c in schema.RESEARCH_MENTIONS.pk)
        where = f"rule17: research mention {'/'.join(key)}"
        if key in seen:
            errors.append(f"{where} is duplicated")
        seen.add(key)
        if not (ARXIV_ID.match(r["arxiv_id"]) and re.fullmatch(r"v\d+", r["version"])
                and date_matches_precision(r["submitted"], "day")):
            errors.append(f"{where} needs an arXiv id, a vN version and a day")
        if r["match_type"] not in schema.MENTION_TYPES or r["source"] not in schema.MENTION_SOURCES:
            errors.append(f"{where} has match_type {r['match_type']!r} / source {r['source']!r}")
        if not r["family"] or bool(r["model_id"]) != (r["match_type"] == "model"):
            errors.append(f"{where}: a model row names its model, a family row only its family")
        if r["model_id"] and r["model_id"] not in model_ids:
            errors.append(f"{where} names unknown model {r['model_id']}")
    return errors


def check_rule18_usage(tables: dict) -> list:
    """Each ranking period (a day, or a week per category) holds at most
    one `other` row, whole token counts that sum to the period total, and
    model ids the ledger knows."""
    errors = []
    model_ids = {m["model_id"] for m in tables["models"]}
    periods: dict = {}
    for r in tables.get(schema.USAGE_OBSERVATIONS.name, []):
        periods.setdefault((r["date"], "day_total_tokens"), []).append(r)
    for r in tables.get(schema.USAGE_CATEGORY_OBSERVATIONS.name, []):
        periods.setdefault((f"{r['week_start']} {r['category']}", "week_total_tokens"), []).append(r)
    for (period, total_column), rows in periods.items():
        for r in rows:
            if r["model_id"] and r["model_id"] not in model_ids:
                errors.append(f"rule18: usage {period}/{r['model_permaslug']} names unknown model "
                              f"{r['model_id']}")
        if not all(r["total_tokens"].isdigit() and r[total_column].isdigit() for r in rows):
            errors.append(f"rule18: usage {period} has a token count that is not a whole number")
            continue
        others = [r for r in rows if r["model_permaslug"] == schema.USAGE_OTHER]
        totals = {r[total_column] for r in rows}
        if len(others) > 1 or totals != {str(sum(int(r["total_tokens"]) for r in rows))}:
            errors.append(f"rule18: usage {period} needs at most one `other` row and a total "
                          "that sums its rows")
    return errors


def check_rule19_citations(tables: dict) -> list:
    """Citation rows name a known model, a known link kind and source, and
    a whole-number count."""
    model_ids = {m["model_id"] for m in tables["models"]}
    return [f"rule19: citation {r['model_id']}/{r['arxiv_id']}/{r['source']}/{r['year']} is malformed"
            for r in tables.get(schema.CITATION_OBSERVATIONS.name, [])
            if r["model_id"] not in model_ids or r["linked_by"] not in schema.PAPER_LINKS
            or r["source"] not in ("openalex", "semantic_scholar") or not r["citations"].isdigit()]


def check_rule20_succession(tables: dict) -> list:
    """`predecessor_id` and `successor_id` mirror each other."""
    by_id = {m["model_id"]: m for m in tables["models"]}
    errors = []
    for m in tables["models"]:
        for col, mirror in (("predecessor_id", "successor_id"), ("successor_id", "predecessor_id")):
            other = by_id.get(m[col])
            if other and other[mirror] != m["model_id"]:
                errors.append(f"rule20: {m['model_id']}.{col} = {m[col]}, but {m[col]}.{mirror} = "
                              f"{other[mirror] or '(blank)'}")
    return errors


def check_rule22_adoption(tables: dict) -> list:
    """Adoption rows name a known source and unit, a metric, ISO period
    bounds in order, a number, and a known developer when one is set."""
    org_ids = {o["org_id"] for o in tables["organizations"]}
    errors = []
    for r in tables.get(schema.ADOPTION_OBSERVATIONS.name, []):
        where = f"rule22: adoption {r['source']}/{r['metric']}/{r['subject']}/{r['period_end']}"
        try:
            ordered = date.fromisoformat(r["period_start"]) <= date.fromisoformat(r["period_end"])
            float(r["value"])
        except ValueError:
            errors.append(f"{where} has a period bound or value that does not parse")
            continue
        if (not ordered or not r["metric"] or r["source"] not in schema.ADOPTION_SOURCES
                or r["unit"] not in schema.ADOPTION_UNITS):
            errors.append(f"{where} is malformed")
        if r["developer_org_id"] and r["developer_org_id"] not in org_ids:
            errors.append(f"{where} names unknown developer {r['developer_org_id']}")
    return errors


MODEL_ID_RE = re.compile(r"[a-z0-9][a-z0-9.-]*")


def check_rule23_model_ids(tables: dict) -> tuple:
    """A model_id holds only a-z, 0-9, '.' and '-': a Unicode hyphen copied
    from a vendor page makes a second id that looks like the first. Warns
    with the count of models still named by their id."""
    models = tables["models"]
    errors = [f"rule23: model_id {m['model_id']!r} has characters outside a-z 0-9 . -"
              for m in models if not MODEL_ID_RE.fullmatch(m["model_id"])]
    named_by_id = sum(m["canonical_name"] == m["model_id"] for m in models)
    warnings = ([f"rule23: {named_by_id} of {len(models)} models are named by their model_id"]
                if named_by_id else [])
    return errors, warnings


def check_rule10_no_epoch_columns(tables: dict) -> list:
    errors = []
    for table in CORE_TABLES:
        for col in table.columns:
            lowered = col.lower()
            for token in EPOCH_FORBIDDEN_COLUMN_TOKENS:
                if token in lowered:
                    errors.append(f"rule10: core table {table.name} carries Epoch-domain column '{col}'")
    return errors


def validate_tables(tables: dict, today: date, core_dir: Path = schema.CORE_DIR,
                    check_determinism: bool = True) -> tuple:
    errors: list = []
    warnings: list = []
    errors += check_rule1_keys(tables)
    errors += check_rule2_required_event_fields(tables)
    errors += check_rule3_date_precision(tables)
    e4, w4 = check_rule4_temporal_sanity(tables, today)
    errors += e4
    warnings += w4
    errors += check_rule5_confidence_contracts(tables)
    errors += check_rule6_model_coverage(tables)
    errors += check_rule7_acyclic_lineage(tables)
    errors += check_rule8_vocabularies(tables)
    if check_determinism:
        errors += check_rule9_determinism(core_dir)
    errors += check_rule10_no_epoch_columns(tables)
    errors += check_rule11_claims_coverage(tables)
    errors += check_rule12_identifier_uniqueness(tables)
    errors += check_rule13_access_type_events(tables)
    errors += check_rule14_claim_history(tables)
    e15, w15 = check_rule15_open_weight_licenses(tables)
    errors += e15
    warnings += w15
    errors += check_rule16_observation_runs(tables)
    errors += check_rule17_research_mentions(tables)
    errors += check_rule18_usage(tables)
    errors += check_rule19_citations(tables)
    errors += check_rule20_succession(tables)
    errors += check_rule22_adoption(tables)
    e23, w23 = check_rule23_model_ids(tables)
    errors += e23
    warnings += w23
    return errors, warnings


# One run may not remove or re-date more than this share of the events on
# record; daily updates stay well under 0.5% of either.
CHURN_MAX_REMOVED = 0.02
CHURN_MAX_REDATED = 0.05


def check_churn(previous: list, current: list) -> list:
    """Errors when one run removes or re-dates an unusual share of events."""
    if not previous:
        return []
    now = {e["event_id"]: e["date"] for e in current}
    removed = sum(1 for e in previous if e["event_id"] not in now)
    redated = sum(1 for e in previous if e["event_id"] in now and now[e["event_id"]] != e["date"])
    errors = []
    for count, limit, what in ((removed, CHURN_MAX_REMOVED, "removed"),
                               (redated, CHURN_MAX_REDATED, "re-dated")):
        if count > limit * len(previous):
            errors.append(f"churn: {count} of {len(previous)} events {what} since the last "
                          f"commit (limit {limit:.0%}); rerun with --allow-churn if intended")
    return errors


def committed_events() -> list | None:
    """events.csv as of HEAD, or None outside a git checkout."""
    path = (schema.CORE_DIR / EVENTS_FILENAME).relative_to(schema.REPO_ROOT).as_posix()
    result = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=schema.REPO_ROOT,
                            capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return list(csv.DictReader(io.StringIO(result.stdout)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-churn", action="store_true",
                        help="skip the churn guard for an intentional migration")
    args = parser.parse_args()
    tables = schema.load_core()
    for table in schema.OBSERVATION_TABLES + (schema.RESEARCH_MENTIONS, schema.USAGE_OBSERVATIONS,
                                              schema.USAGE_CATEGORY_OBSERVATIONS,
                                              schema.CITATION_OBSERVATIONS,
                                              schema.ADOPTION_OBSERVATIONS):
        tables[table.name] = schema.read_table(table, schema.OBSERVATIONS_DIR)
    errors, warnings = validate_tables(tables, today=date.today())
    if not args.allow_churn:
        previous = committed_events()
        if previous is None:
            warnings.append("churn: no committed events.csv to compare against; guard skipped")
        else:
            errors += check_churn(previous, tables["events"])

    for warning in warnings:
        print(f"WARNING: {warning}")
    for error in errors:
        print(f"ERROR: {error}")

    counts = ", ".join(f"{name}={len(rows)}" for name, rows in tables.items())
    if errors:
        print(f"\nvalidate: FAILED with {len(errors)} error(s), {len(warnings)} warning(s) [{counts}]")
        return 1
    print(f"validate: OK ({len(warnings)} warning(s)) [{counts}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
