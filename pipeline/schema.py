"""Shared schema definitions and deterministic CSV I/O for llm-ledger.

Single source of truth for table columns, controlled vocabularies, and the
canonical on-disk representation (UTF-8, RFC 4180, LF line endings, rows
sorted by primary key). Every script reads and writes tables through the
helpers here so regeneration is byte-identical.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "data" / "core"
GENERATED_DIR = REPO_ROOT / "data" / "generated"
OBSERVATIONS_DIR = REPO_ROOT / "data" / "observations"
RAW_DIR = REPO_ROOT / "data" / "raw"
STAGING_DIR = REPO_ROOT / "data" / "staging"

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

ORG_TYPES = {"big_tech", "ai_lab", "startup", "academic", "government", "nonprofit"}

MODEL_TYPES = {"llm", "vlm", "multimodal", "image_gen", "video_gen", "audio", "embedding"}

# Empty variant_role means the name does not say; there is no "other".
VARIANT_ROLES = {
    "base", "mini", "nano", "pro", "thinking", "instruct", "chat", "coder",
    "vision",
}

ACCESS_TYPES = {"open_weights", "api_only", "consumer_only", "internal", "never_released"}

LICENSE_FAMILIES = {"proprietary", "open_weights_restricted", "osi_approved", "permissive"}

# training_data_released / training_code_released cover every stage that
# produced the checkpoint, the base model's included. "partial": only some
# stages or subsets are public, or the data sits behind a gate.
RELEASE_VALUES = {"true", "false", "partial"}

DERIVATIVE_TYPES = {"finetune", "distill", "quantization", "merge", "continued_pretrain"}

EVENT_TYPES = {
    "announced", "preview", "paper_published", "system_card", "api_preview",
    "api_ga", "weights_released", "consumer_rollout", "free_tier",
    "platform_availability", "price_changed", "feature_added",
    "alias_repointed", "renamed", "deprecation_announced", "retired",
    "license_changed", "version_observed",
}

# Event types that may name the model a vendor recommends moving to.
REPLACEMENT_EVENT_TYPES = {"deprecation_announced", "retired"}

AVAILABILITY_EVENT_TYPES = {"api_ga", "weights_released", "consumer_rollout"}
FALLBACK_AVAILABILITY_EVENT_TYPES = {"api_preview", "free_tier"}

PRECISIONS = {"day", "month", "quarter", "year"}

SOURCE_TYPES = {
    "vendor_blog", "vendor_docs", "vendor_changelog", "deprecation_page",
    "system_card", "arxiv", "hf_hub", "github", "modelscope", "api_metadata",
    "lifecycle_table", "news", "wikipedia", "community_timeline",
    "published_paper", "wayback",
}

CONFIDENCES = {"verified", "inferred", "disputed"}

CROSSWALK_NAMESPACES = {
    "openrouter", "models_dev", "huggingface", "modelscope", "openai_api",
    "anthropic_api", "google_api", "mistral_api", "epoch", "wikipedia",
    "lmarena", "text_surface_forms", "openalex", "semantic_scholar",
}

# Namespaces whose identifiers name exactly one checkpoint. A collision in
# these is a duplicate model (validation rule 12); encyclopedia articles,
# free-text spellings and papers (one report covers a family) legitimately
# cover several.
IDENTITY_NAMESPACES = CROSSWALK_NAMESPACES - {"wikipedia", "text_surface_forms", "lmarena",
                                              "openalex", "semantic_scholar"}

# Hosting platforms an event may be scoped to. One spelling per host; the
# loaders and curators both use these.
PLATFORMS = {
    "openrouter", "azure", "bedrock", "vertex", "together", "groq",
    "fireworks", "deepinfra", "sagemaker", "github_models", "huggingface",
}

# License tags that are OSI-approved. Permissive tags grant use without
# restriction but are not OSI-approved (OpenMDW covers weights and data;
# OSI never approved CC0). Any other tag that names terms is
# open_weights_restricted; tags that name nothing get no family at all.
LICENSE_OSI = {
    "apache-2.0", "mit", "bsd-3-clause", "bsd-2-clause", "gpl-3.0",
    "agpl-3.0", "mpl-2.0", "isc", "lgpl-3.0", "unlicense",
}
LICENSE_PERMISSIVE = {"openmdw-1.0", "openmdw-1.1", "cc0-1.0", "cc-by-4.0"}
# Tags that say nothing about terms. No family is assigned; a person fills it.
LICENSE_UNKNOWN = {"", "other", "unknown"}

REASONING_TYPES = {"none", "always_on", "toggleable", "effort_tiered"}

REASONING_VISIBILITY = {"hidden", "summarized", "full"}

FEATURE_ADDED_DETAILS = {
    "vision", "voice", "tool_use", "long_context", "web_browsing",
    "file_upload", "structured_output",
}

MODALITIES = {"text", "image", "audio", "video", "pdf"}

BOOL_VALUES = {"true", "false"}

# Derived first_availability_via values.
FIRST_AVAILABILITY_VIA = AVAILABILITY_EVENT_TYPES | {
    "api_preview_fallback", "free_tier_fallback", "platform_availability_fallback",
}

# Epoch-owned numeric concepts that must never appear as core columns
# (validation rule 10).
EPOCH_FORBIDDEN_COLUMN_TOKENS = (
    "parameter", "compute", "flop", "dataset_size", "training_cost",
    "hardware", "training_time", "training_power", "eci_", "benchmark",
)

# ---------------------------------------------------------------------------
# Table definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Table:
    name: str
    filename: str
    columns: tuple
    # Columns forming the primary key, in order.
    pk: tuple


ORGANIZATIONS = Table(
    name="organizations",
    filename="organizations.csv",
    columns=(
        "org_id", "canonical_name", "short_name", "aliases", "parent_org_id",
        "country", "org_type", "is_active", "epoch_org_name", "notes",
    ),
    pk=("org_id",),
)

MODELS = Table(
    name="models",
    filename="models.csv",
    columns=(
        "model_id", "canonical_name", "family", "variant_role",
        "developer_org_id",
        "model_type", "access_type", "license", "license_family",
        "license_has_usage_thresholds", "license_requires_separate_agreement",
        "license_has_branding_clause", "license_has_use_restrictions",
        "training_data_released", "training_code_released",
        "is_derivative", "derivative_type", "base_model_id",
        "parent_model_id", "snapshot_of", "predecessor_id", "successor_id",
        "first_public_availability_date", "first_availability_via",
        "first_availability_confidence",
        "anticipation_days", "record_created",
        "record_updated", "notes",
    ),
    pk=("model_id",),
)

EVENTS = Table(
    name="events",
    filename="events.csv",
    columns=(
        "event_id", "model_id", "event_type", "date", "precision", "region",
        "platform", "detail", "source_url", "source_type", "confidence",
        "verified_by", "verified_date", "notes", "observed_on",
        "replacement_model_id",
    ),
    pk=("event_id",),
)

CROSSWALK = Table(
    name="crosswalk",
    filename="crosswalk.csv",
    columns=("model_id", "namespace", "identifier"),
    pk=("model_id", "namespace", "identifier"),
)

ATTRIBUTES = Table(
    name="attributes",
    filename="attributes.csv",
    columns=(
        "model_id", "reasoning_supported", "reasoning_type", "reasoning_effort_levels",
        "reasoning_tokens_billed", "reasoning_tokens_visible",
        "reasoning_is_separate_checkpoint", "context_length",
        "max_output_tokens", "modality_in", "modality_out",
        "knowledge_cutoff", "supports_tool_use", "supports_structured_output",
        "supports_caching", "price_input", "price_output",
        "price_cached_input", "price_date", "source_url",
    ),
    pk=("model_id",),
)

# Evidence behind machine-assessed events: one row per (event, source).
# events.csv holds the conclusion; this table holds every claim it rests
# on, so loaders re-assess from the full set each run and researchers can
# see exactly which sources said what.
CLAIMS = Table(
    name="claims",
    filename="claims.csv",
    columns=("event_id", "source_url", "source_type", "date", "precision",
             "label", "bound", "first_party", "superseded_on", "observed_on"),
    # One source can hold several dated statements about one event: the
    # live one (superseded_on empty) and the ones it moved away from.
    pk=("event_id", "source_url", "date"),
)

CORE_TABLES = (ORGANIZATIONS, MODELS, EVENTS, CLAIMS, CROSSWALK, ATTRIBUTES)

# Observations (data/observations/): what a source listed on each day it was
# pulled, written by pipeline/observe.py. A row is a run of days: the source
# showed these values on every day from first_observed to last_observed.
# `api_id` is the source's own id; `model_id` is resolved from the crosswalk
# and blank when the id maps to no ledger model.
_OBS_KEY = ("source", "provider", "api_id", "model_id")
_OBS_SPAN = ("first_observed", "last_observed", "source_url")
_OBS_PK = ("source", "provider", "api_id", "first_observed")

AVAILABILITY_OBSERVATIONS = Table(
    name="availability_observations",
    filename="availability_observations.csv",
    columns=_OBS_KEY + _OBS_SPAN,
    pk=_OBS_PK,
)

PRICE_OBSERVATIONS = Table(
    name="price_observations",
    filename="price_observations.csv",
    columns=_OBS_KEY + ("price_input", "price_output", "price_cached", "currency", "unit")
    + _OBS_SPAN,
    pk=_OBS_PK,
)

CAPABILITY_OBSERVATIONS = Table(
    name="capability_observations",
    filename="capability_observations.csv",
    columns=_OBS_KEY + ("context_length", "max_output", "modalities_in", "modalities_out",
                        "tool_use", "structured_output", "reasoning") + _OBS_SPAN,
    pk=_OBS_PK,
)

# The version a source states for an id: a Hub commit sha, or a vendor
# API's snapshot id or version field. `stated_date` is the source's own
# date for that version (the commit time, the snapshot's created date).
MODEL_VERSIONS = Table(
    name="model_versions",
    filename="model_versions.csv",
    columns=_OBS_KEY + ("version_kind", "version_id", "stated_date") + _OBS_SPAN,
    pk=_OBS_PK,
)
VERSION_KINDS = {"hf_revision", "api_snapshot"}

# Download counts a model hub states for a repo: `downloads_30d` is the
# Hub's rolling 30-day count, `downloads_all_time` the cumulative total
# (ModelScope states only that). Rows only for repos that name a ledger model.
DOWNLOAD_OBSERVATIONS = Table(
    name="download_observations",
    filename="download_observations.csv",
    columns=_OBS_KEY + ("downloads_30d", "downloads_all_time") + _OBS_SPAN,
    pk=_OBS_PK,
)

OBSERVATION_TABLES = (AVAILABILITY_OBSERVATIONS, PRICE_OBSERVATIONS, CAPABILITY_OBSERVATIONS,
                      MODEL_VERSIONS, DOWNLOAD_OBSERVATIONS)

# A model or family an arXiv paper version names in its title or abstract,
# written by pipeline/pull_research_mentions.py. Not a run of days: one row
# per (paper version, model or family); `model_id` is blank for a family.
RESEARCH_MENTIONS = Table(
    name="research_mentions",
    filename="research_mentions.csv",
    columns=("model_id", "family", "arxiv_id", "version", "submitted", "matched_text",
             "match_type", "source"),
    pk=("arxiv_id", "version", "model_id", "family"),
)
MENTION_TYPES = {"model", "family"}

# OpenRouter's public daily ranking (Data API `rankings-daily`, CC BY 4.0),
# written by pipeline/pull_openrouter_rankings.py: the top 50 public models
# by tokens each day plus one `other` row for the rest (omitted when nothing
# fell outside the top 50). `rank` is blank for `other`; `day_total_tokens`
# sums every row of the day, `other` included,
# so a share is total_tokens / day_total_tokens. A model below the top 50
# that day has no row, which means "not in the top 50", not zero.
USAGE_OBSERVATIONS = Table(
    name="usage_observations",
    filename="usage_observations.csv",
    columns=("date", "model_permaslug", "model_id", "total_tokens", "rank",
             "day_total_tokens", "as_of", "source_url"),
    pk=("date", "model_permaslug"),
)
USAGE_OTHER = "other"

# The same ranking sliced by OpenRouter's use-case `category` filter. That
# slice comes from a sampled, upsampled dataset: `total_tokens` is an
# estimate and the API only serves it by ISO week, so `week_start` is a
# Monday and `week_total_tokens` plays the part of `day_total_tokens`.
USAGE_CATEGORIES = ("programming", "roleplay", "marketing", "marketing/seo", "technology",
                    "science", "translation", "legal", "finance", "health", "trivia", "academia")
USAGE_CATEGORY_OBSERVATIONS = Table(
    name="usage_category_observations",
    filename="usage_category_observations.csv",
    columns=("week_start", "category", "model_permaslug", "model_id", "total_tokens", "rank",
             "week_total_tokens", "as_of", "source_url"),
    pk=("week_start", "category", "model_permaslug"),
)

# Citations of the arXiv paper behind a model, written by
# pipeline/pull_citations.py. `year` blank is the source's total; otherwise
# citations made in that year (OpenAlex only). A paper shared by several
# models repeats once per model.
CITATION_OBSERVATIONS = Table(
    name="citation_observations",
    filename="citation_observations.csv",
    columns=("model_id", "arxiv_id", "linked_by", "source", "work_id", "year", "citations",
             "observed_on", "source_url"),
    pk=("model_id", "arxiv_id", "source", "year"),
)
PAPER_LINKS = {"paper_published_event", "epoch_link", "hf_card_arxiv_tag"}
MENTION_SOURCES = {"abstract", "fulltext"}

# Outside measures of AI use, published by country or by vendor and never
# by model, written by pipeline/pull_adoption.py. `metric`, `subject` and
# `period` are the publisher's own labels; `developer_org_id` is set when
# the subject is a vendor the ledger holds as a developer.
ADOPTION_OBSERVATIONS = Table(
    name="adoption_observations",
    filename="adoption_observations.csv",
    columns=("source", "metric", "subject", "developer_org_id", "period", "period_start",
             "period_end", "value", "unit", "observed_on", "source_url"),
    pk=("source", "metric", "subject", "period_end"),
)
ADOPTION_SOURCES = {"microsoft_ai_diffusion", "ramp_ai_index"}
ADOPTION_UNITS = {"percent", "usd"}

# ---------------------------------------------------------------------------
# Deterministic CSV I/O
# ---------------------------------------------------------------------------


def read_table(table: Table, directory: Path = CORE_DIR) -> list:
    """Read a core table as a list of dicts (all values are strings)."""
    path = directory / table.filename
    if not path.exists():
        raise FileNotFoundError(f"required table missing: {path}")
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = tuple(reader.fieldnames or ())
        if header != table.columns:
            raise ValueError(
                f"{path} header mismatch.\n expected: {table.columns}\n found:    {header}"
            )
        return [dict(row) for row in reader]


def rows_to_csv_bytes(table: Table, rows: list) -> bytes:
    """Serialize rows deterministically: PK-sorted, LF, minimal quoting."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=table.columns, lineterminator="\n")
    writer.writeheader()
    for row in sorted(rows, key=lambda r: tuple(r.get(c, "") for c in table.pk)):
        unknown = set(row) - set(table.columns)
        if unknown:
            raise ValueError(f"{table.name}: unknown columns {sorted(unknown)}")
        writer.writerow({c: row.get(c, "") for c in table.columns})
    return buf.getvalue().encode("utf-8")


def write_table(table: Table, rows: list, directory: Path = CORE_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / table.filename
    path.write_bytes(rows_to_csv_bytes(table, rows))
    return path


def load_core() -> dict:
    """Load all core tables keyed by table name."""
    return {t.name: read_table(t) for t in CORE_TABLES}


def mark_updated(models_by_id: dict, model_ids: set, now: str) -> None:
    """Stamp record_updated on the models a loader changed this run."""
    for mid in model_ids:
        if mid in models_by_id:
            models_by_id[mid]["record_updated"] = now


# ---------------------------------------------------------------------------
# Review queue (data/staging/review_queue.csv), shared by every producer
# ---------------------------------------------------------------------------

REVIEW_QUEUE_COLUMNS = ("kind", "left_source", "left_key", "right_source",
                        "right_key", "score", "note")

# A person settles a queue row by appending a line here. `decision` is
# accept (join / apply), reject (do not) or dismiss (not worth tracking);
# any decided (kind, left_key, right_key) is never queued again.
REVIEW_DECISION_COLUMNS = ("kind", "left_key", "right_key", "decision",
                           "decided_by", "decided_on", "note")
DECISIONS = {"accept", "reject", "dismiss"}


def read_review_decisions() -> dict:
    """(kind, left_key, right_key) -> decision row; empty when no file."""
    path = STAGING_DIR / "review_decisions.csv"
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != REVIEW_DECISION_COLUMNS:
            raise ValueError(f"{path} header must be {REVIEW_DECISION_COLUMNS}")
        rows = list(reader)
    bad = [r for r in rows if r["decision"] not in DECISIONS]
    if bad:
        raise ValueError(f"{path}: decision must be one of {sorted(DECISIONS)}: {bad[0]}")
    return {(r["kind"], r["left_key"], r["right_key"]): r for r in rows}


def merge_review_queue(rows: list, replace_kinds: tuple = ()) -> Path:
    """Append rows to the review queue, deduplicating on (kind, left_key,
    right_key); rows of `replace_kinds` are rewritten by this producer.
    Rows a person has already decided on are dropped, new or existing."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    path = STAGING_DIR / "review_queue.csv"
    decided = set(read_review_decisions())
    existing = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            existing = [r for r in csv.DictReader(fh) if r["kind"] not in replace_kinds
                        and (r["kind"], r["left_key"], r["right_key"]) not in decided]
    seen = {(r["kind"], r["left_key"], r["right_key"]) for r in existing} | decided
    merged = existing
    for row in rows:
        key = (row["kind"], row["left_key"], row["right_key"])
        if key not in seen:
            seen.add(key)
            merged.append(row)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=REVIEW_QUEUE_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(merged, key=lambda r: (r["kind"], r["left_source"], r["left_key"])))
    return path


# ---------------------------------------------------------------------------
# Raw snapshot helpers (Tier-1 pulls)
# ---------------------------------------------------------------------------


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def snapshot_dir(source: str, day: str = "") -> Path:
    d = RAW_DIR / source / (day or today_utc())
    d.mkdir(parents=True, exist_ok=True)
    return d


MAX_SNAPSHOT_AGE_DAYS = 3


class StaleSnapshotError(RuntimeError):
    """The newest usable snapshot is older than the loader accepts."""


def snapshot_file(source: str, filename: str, max_age_days=MAX_SNAPSHOT_AGE_DAYS,
                  today=None) -> Path:
    """Newest dated snapshot of `source` that actually contains `filename`.

    A day whose pull failed leaves a manifest and no payload; it is skipped.
    A snapshot older than `max_age_days` raises StaleSnapshotError unless
    LEDGER_ALLOW_STALE is set; pass max_age_days=None for sources whose
    facts do not age (first Archive captures).
    """
    base = RAW_DIR / source
    if not base.exists():
        raise FileNotFoundError(f"no snapshots for source '{source}' under {base}")
    for d in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        path = d / filename
        if not path.exists():
            continue
        if max_age_days is not None and not os.environ.get("LEDGER_ALLOW_STALE"):
            age = ((today or datetime.now(timezone.utc).date()) - date.fromisoformat(d.name)).days
            if age > max_age_days:
                raise StaleSnapshotError(
                    f"{source}/{d.name}/{filename} is {age} days old; run the puller "
                    f"or set LEDGER_ALLOW_STALE=1")
        return path
    raise FileNotFoundError(f"no snapshot of {source} contains {filename}; run its puller")


def snapshot_content_date(source: str, filename: str) -> str:
    """Date the current payload of `filename` first appeared.

    Walks the manifests newest to oldest while the sha256 is unchanged, so
    two consecutive pulls of an identical payload print the same date and
    the generated files do not churn daily. Days that did not record the
    file (a failed pull) are skipped before the run starts and end it after.
    """
    base = RAW_DIR / source
    if not base.exists():
        raise FileNotFoundError(f"no snapshots for source '{source}' under {base}")
    current, found = None, ""
    for day in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        manifest = day / "manifest.json"
        if not manifest.exists():
            continue
        sha = json.loads(manifest.read_text(encoding="utf-8")).get(filename, {}).get("sha256")
        if sha is None:
            if current is None:
                continue
            break
        if current is None:
            current = sha
        elif sha != current:
            break
        found = day.name
    if not found:
        raise FileNotFoundError(f"no manifest of {source} lists {filename}")
    return found


def write_snapshot(source: str, filename: str, payload: bytes, url: str) -> Path:
    """Store a raw payload plus a committed manifest (URL + hash, no payload)."""
    d = snapshot_dir(source)
    path = d / filename
    path.write_bytes(payload)
    manifest_path = d / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[filename] = {
        "url": url,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def date_matches_precision(value: str, precision: str) -> bool:
    """Rule 3: stored date must sit on the first day of its stated period."""
    try:
        d = parse_iso_date(value)
    except ValueError:
        return False
    if precision == "day":
        return True
    if precision == "month":
        return d.day == 1
    if precision == "quarter":
        return d.day == 1 and d.month in (1, 4, 7, 10)
    if precision == "year":
        return d.day == 1 and d.month == 1
    return False


def derivative_from_name(model_id: str, org_id: str = "") -> str:
    """Derivative type a model name states outright, else "".

    `distill` (DeepSeek-R1-Distill-*) and `merge` are read from the name.
    With the publisher's `org_id`, a name that carries another lab's family
    token (Hermes-3-Llama-3.1-8B under Nous Research) is a `finetune`. A
    lab's own `-instruct` / `-sft` checkpoints are not derivatives.
    """
    tokens = set(model_id.lower().split("-"))
    if "distill" in tokens or "distilled" in tokens:
        return "distill"
    if "merge" in tokens or "merged" in tokens:
        return "merge"
    if org_id:
        import orgs_seed  # local import: orgs_seed has no dependencies
        if orgs_seed.foreign_family(model_id.lower(), org_id)[1]:
            return "finetune"
    return ""


# Name tokens that classify a checkpoint's role, in priority order (a
# "Phi-3-mini-instruct" is an instruct model of the mini size class).
ROLE_TOKENS = (
    ("instruct", {"instruct", "instruction", "it", "sft"}),
    ("chat", {"chat"}),
    ("coder", {"coder", "code"}),
    ("thinking", {"thinking", "think", "reasoning", "reasoner"}),
    ("vision", {"vision", "vl", "visual", "ocr"}),
    ("base", {"base"}),
    ("mini", {"mini", "flash", "haiku", "small", "tiny", "lite"}),
    ("nano", {"nano", "pico"}),
    ("pro", {"pro"}),
)
# Words that name a tier inside a family, not the family itself.
_TIER_WORDS = {"opus", "sonnet", "large", "medium", "max", "ultra", "plus", "turbo",
               "maverick", "scout", "behemoth"}
_STRIP_WORDS = {w for _, words in ROLE_TOKENS for w in words} | _TIER_WORDS
# Tokens that describe a build, not a family: sizes (72B, 8x7B, A22B,
# 1.5B, 1T), context (128k), serving formats, release channels, dates.
_BUILD_TOKEN = re.compile(
    r"^(\d+(\.\d+)?[bmt]|\d+x\d+[bmt]|a\d+[bmt]|\d+k|fp\d+|int\d+|bf16|gguf|awq|gptq|hf|pth|"
    r"preview|exp|latest|beta|\d{4}|\d{4}-?\d{2}-?\d{2}|\d{8})$", re.IGNORECASE)


def family_and_role(name: str) -> tuple:
    """(family, variant_role) read off a model name; either may be "".

    Family is the name with size, role, format and date tokens removed,
    keeping the original separators ("Qwen2.5-72B-Instruct" -> "Qwen2.5",
    "Llama 3.1 405B Instruct" -> "Llama 3.1", "o3-mini" -> "o3"). Role is
    the first ROLE_TOKENS class whose word appears; "" when none does.
    """
    name = re.sub(r"\s*\(.*?\)", "", name)  # "(2024-05-13 snapshot)"
    parts = re.split(r"([\s_\-/]+)", name.strip())
    tokens = parts[::2]
    lowered = [t.lower() for t in tokens]
    role = next((r for r, words in ROLE_TOKENS if words & set(lowered)), "")
    kept = []
    for i, (tok, low) in enumerate(zip(tokens, lowered)):
        if low in _STRIP_WORDS or _BUILD_TOKEN.match(low):
            continue
        kept.append((parts[i * 2 - 1] if i and kept else "") + tok)
    return "".join(kept).strip(" -_/+"), role


def license_family(license_tag: str) -> str:
    """Family for a license tag; "" when the tag does not say (other/unknown)."""
    key = re.sub(r"[\s_]+", "-", license_tag.strip().lower())
    if key in LICENSE_UNKNOWN:
        return ""
    if key == "proprietary":
        return "proprietary"
    if key in LICENSE_PERMISSIVE:
        return "permissive"
    return "osi_approved" if key in LICENSE_OSI else "open_weights_restricted"


def next_event_id(existing_events: list, model_id: str, event_type: str) -> str:
    """Allocate `{model_id}-{event_type}-{seq}` continuing from existing rows."""
    prefix = f"{model_id}-{event_type}-"
    seqs = [
        int(e["event_id"][len(prefix):])
        for e in existing_events
        if e["event_id"].startswith(prefix) and e["event_id"][len(prefix):].isdigit()
    ]
    return f"{prefix}{max(seqs, default=0) + 1}"
