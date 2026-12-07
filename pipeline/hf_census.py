"""Apply the inclusion rule to the HF snapshot and load the open-weight census.

Inclusion rule: a model enters the ledger if it is a distinct trained
checkpoint from an organization, released under its own name. Quantizations,
format conversions, LoRA adapters, and community merges are excluded unless
independently notable.

For each included repo:
- reuses an existing models row when the normalized name matches (adding the
  huggingface crosswalk id and a weights_released event if missing),
- otherwise drafts a new models row,
- adds a `weights_released` event dated from repo `createdAt`. Repo
  creation is a LOWER BOUND on public release (labs create repos private
  and flip them later), so on its own the claim is `inferred`. When
  pull_wayback.py has recorded the first public Wayback capture of the
  repo page (an UPPER bound) and it agrees within confidence.AGREE_DAYS,
  the row becomes `verified` by llm-ledger. The lab's twin repo on
  ModelScope (pull_modelscope.py) is another lower bound: it corroborates
  the date but two lower bounds alone stay `inferred`. The 2022-03-02 HF
  backfill artifact is queued for review, never used.
- queues one lead per Hub namespace that has no org mapping and in-scope
  repos naming no base model, so a new lab is noticed rather than skipped.
- fills a blank `base_model_id` from the repo's own `base_model:` tags
  (the card's `base_model` field) when they name exactly one other ledger
  model.
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import match as matchmod
import orgs_seed
import schema
from confidence import (
    Claim, curated_announcement, curated_model_ids, flatten_claims, group_claims,
    index_events, upsert_machine_event, withdraw_machine_announced_after,
)
from schema import CLAIMS, CROSSWALK, EVENTS, MODELS, ORGANIZATIONS

HF_BACKFILL_DATE = "2022-03-02"

# Conversion/adapter markers: these repos repackage an existing checkpoint.
# Intermediate training checkpoints are snapshots of a run, not releases.
EXCLUDE_NAME_RE = re.compile(
    r"(gguf|awq|gptq|exl2|onnx|openvino|mlx|-mxfp4|-nvfp4|w4a16|w8a8|"
    r"-4bit|-8bit|-fp4|-bnb|bitsandbytes|-lora|-adapter|-dpo-lora|"
    r"[-_]step-?\d|intermediate|[-_]checkpoints?$|-reproduce-)",
    re.IGNORECASE,
)
# "music": song and score generators the Hub files under text-generation.
EXCLUDE_TAGS = {"gguf", "awq", "gptq", "onnx", "mlx", "peft", "lora", "adapter", "music"}

IN_SCOPE_PIPELINES = ("text-generation", "image-text-to-text")
# Repos whose card declares neither a pipeline nor a library, so nothing on
# the Hub says they generate text; read by a person and named here.
UNTAGGED_GENERATORS = {"gqszhanshijin/Steel-LLM"}

PER_ORG_CAP = 40  # top downloads per org; long-tail checkpoints add noise


def load_wayback_captures() -> dict:
    """repo_id -> first public Wayback capture date, from the latest
    pull_wayback snapshot. Empty when none has been pulled: captures already
    merged into claims.csv persist (upsert keeps other hosts' claims), so a
    missing snapshot adds nothing rather than dropping anything; the run
    summary reports the count."""
    try:
        # A first capture is a historical fact: the snapshot does not age.
        path = schema.snapshot_file("wayback", "normalized.csv", max_age_days=None)
    except FileNotFoundError:
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["repo_id"]: r["first_capture_date"]
                for r in csv.DictReader(fh) if r["first_capture_date"]}


def load_modelscope_twins() -> dict:
    """(org_id, repo name lowercased) -> (created date, url) from the latest
    pull_modelscope snapshot; empty when none has been pulled (safe for the
    same reason as the Wayback captures)."""
    try:
        path = schema.snapshot_file("modelscope", "normalized.csv")
    except FileNotFoundError:
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        return {(r["org_id"], r["repo_id"].split("/")[-1].lower()):
                (r["created_at"], f"https://modelscope.cn/models/{r['repo_id']}")
                for r in csv.DictReader(fh) if r["created_at"]}


def classify(key: str, org_id: str) -> str:
    """own: the publisher's model. mirror: another lab's model re-hosted
    (family opens the name, publisher never named). derivative: a build on
    another lab's family under the publisher's own name."""
    position, other = orgs_seed.foreign_family(key, org_id)
    if not other:
        return "own"
    if position == 0 and not orgs_seed.mentions_org(key, org_id):
        return "mirror"
    return "derivative"


def in_scope(row: dict) -> bool:
    """A language/vision-language checkpoint under its own name: not a
    quantization, adapter, alias or out-of-scope product."""
    tags = set(row["tags"].lower().split("|"))
    # Mistral ships its weights in its own format, so the Hub infers no
    # pipeline tag; a repo that declares vLLM serving is still a generator.
    untagged_generator = not row["pipeline_tag"] and (
        "vllm" in tags or row["repo_id"] in UNTAGGED_GENERATORS)
    if row["pipeline_tag"] not in IN_SCOPE_PIPELINES and not untagged_generator:
        return False
    name = row["repo_id"].split("/")[-1]
    if EXCLUDE_NAME_RE.search(name):
        return False
    key = matchmod.normalize_name(row["repo_id"])["key"]
    if matchmod.is_alias_key(key) or matchmod.is_out_of_scope_key(key):
        return False
    return not tags & EXCLUDE_TAGS


def include(row: dict) -> bool:
    # An unmapped namespace is a lead for the review queue, not a core row.
    return bool(row["org_id"]) and in_scope(row)


def unmapped_namespace_leads(repos: list) -> list:
    """One review row per namespace with no org mapping and in-scope repos
    that name no base model, so a new lab is noticed instead of silently
    skipped. A namespace of finetunes and requantized copies only is not
    a lab's release and is not queued."""
    counts = Counter(r["namespace"] for r in repos
                     if not r["org_id"] and in_scope(r) and "base_model:" not in r["tags"])
    return [{
        "kind": "hf_unmapped_namespace", "left_source": "huggingface", "left_key": ns,
        "right_source": "", "right_key": "", "score": "",
        "note": f"{n} in-scope repos naming no base model; "
                "add to pull_hf.NAMESPACE_TO_ORG or dismiss",
    } for ns, n in sorted(counts.items())]


LINEAGE_COLUMNS = ("base_model_id", "parent_model_id", "snapshot_of")


def _reaches(models_by_id: dict, start: str, target: str) -> bool:
    """True when following lineage links from `start` arrives at `target`."""
    stack, seen = [start], set()
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen or node not in models_by_id:
            continue
        seen.add(node)
        stack.extend(models_by_id[node][c] for c in LINEAGE_COLUMNS if models_by_id[node].get(c))
    return False


def hub_lineage(repos: list, models_by_id: dict, crosswalk: list, curated: set) -> set:
    """Fill blank `base_model_id`s from the Hub's `base_model:<repo>` tags.

    A model's repos must together name bases that are all ledger models and
    all one model other than itself; a base outside the ledger leaves the
    picture incomplete, so nothing is written. Curated models and links
    that would close a lineage cycle are left alone. Returns the models set.
    """
    hf = {r["identifier"]: r["model_id"] for r in crosswalk if r["namespace"] == "huggingface"}
    named: dict = {}
    for repo in repos:
        model_id = hf.get(repo["repo_id"])
        bases = [t.split(":", 1)[1] for t in repo["tags"].split("|")
                 if t.startswith("base_model:") and t.count(":") == 1]
        if model_id and bases:
            named.setdefault(model_id, set()).update(hf.get(b) for b in bases)
    touched = set()
    for model_id, targets in sorted(named.items()):
        model = models_by_id.get(model_id)
        if model is None or model_id in curated or model.get("base_model_id") or None in targets:
            continue
        targets.discard(model_id)
        if len(targets) != 1:
            continue
        base = targets.pop()
        if _reaches(models_by_id, base, model_id):
            continue
        model["base_model_id"] = base
        touched.add(model_id)
    return touched


def census(repos: list, tables: dict, captures: dict, today: date, now: str,
           modelscope: dict | None = None) -> tuple:
    """Load the Hub sweep into `tables` (mutated in place).

    `repos` are pull_hf rows, `captures` repo_id -> first Wayback capture
    date, `modelscope` (org_id, repo name) -> (created, url) for the same
    lab's repos there. Returns (outcomes, review_rows): outcome counts
    from the confidence policy plus the census's own counters, and the
    rows that need a person.
    """
    modelscope = modelscope or {}
    models_by_id = {m["model_id"]: m for m in tables["models"]}
    org_ids = {o["org_id"] for o in tables["organizations"]}
    hf_xw = {r["identifier"]: r["model_id"] for r in tables["crosswalk"]
             if r["namespace"] == "huggingface"}
    with_hub_repo = set(hf_xw.values())
    xw_keys = {(r["model_id"], r["namespace"], r["identifier"]) for r in tables["crosswalk"]}
    events = tables["events"]
    event_index = index_events(events)
    claims_by_event = group_claims(tables["claims"])
    curated = curated_model_ids(events)

    review_rows = unmapped_namespace_leads(repos)
    outcomes: Counter = Counter()

    included = [r for r in repos if include(r)]
    by_org: dict = {}
    for row in included:
        by_org.setdefault(row["org_id"], []).append(row)
    # Top downloads per org enter; repos already in the ledger stay in
    # regardless of rank, so a tracked model never loses its date.
    capped = []
    for org, rows in sorted(by_org.items()):
        rows.sort(key=lambda r: -int(r["downloads"] or 0))
        capped.extend(rows[:PER_ORG_CAP])
        capped.extend(r for r in rows[PER_ORG_CAP:] if r["repo_id"] in hf_xw)

    drafted_this_run: set = set()
    touched: set = set()
    earliest_repo: dict = {}
    for row in sorted(capped, key=lambda r: r["repo_id"]):
        repo_id = row["repo_id"]
        norm = matchmod.normalize_name(repo_id)
        if classify(norm["key"], row["org_id"]) == "mirror":
            # Another lab's weights re-hosted under this namespace: not a
            # release by this publisher, and not this repo's date either.
            review_rows.append({
                "kind": "hf_mirror_repo", "left_source": "huggingface",
                "left_key": repo_id, "right_source": "ledger",
                "right_key": orgs_seed.family_org(norm["key"]), "score": "",
                "note": "re-hosted copy of another lab's weights; not a release",
            })
            continue
        # Same short-key slug rule as reconcile, so "tencent/Hy3" and the
        # aggregators' "hy3" cluster land on one id (tencent-hy3).
        slug = matchmod.slug_for(norm["key"], row["org_id"])
        model_id = hf_xw.get(repo_id) or (
            slug if slug in models_by_id else "")
        # try spelling variants against existing ids (Qwen3-235B-A22B and
        # qwen-3-235b-a22b are one row); the role suffix is identity and stays
        if not model_id:
            for variant in matchmod.key_variants(norm["key"], identity=True):
                if variant in models_by_id:
                    model_id = variant
                    break
        # Catalogs name the served checkpoint without its role suffix
        # ("kimi-k2" is Kimi-K2-Instruct). An instruct/chat repo may attach
        # to such a row only while it has no Hub repo of its own; once a
        # repo is attached, any other checkpoint is a different model.
        if not model_id:
            for variant in matchmod.key_variants(norm["key"]):
                if variant in models_by_id and variant not in with_hub_repo:
                    model_id = variant
                    break
        if not model_id:
            model_id = slug
            if not model_id:
                continue
            name = repo_id.split("/")[-1]
            derivative = schema.derivative_from_name(model_id, row["org_id"])
            models_by_id[model_id] = {
                "model_id": model_id,
                "canonical_name": name,
                "variant_role": "",  # build.py fills from the name
                "developer_org_id": row["org_id"],
                "model_type": "vlm" if row["pipeline_tag"] == "image-text-to-text" else "llm",
                "access_type": "open_weights",
                "license": row["license"],
                "license_family": schema.license_family(row["license"]),
                "is_derivative": "true" if derivative else "false",
                "derivative_type": derivative,
                        "record_created": now,
                "record_updated": now,
                "notes": "from Hugging Face census; identity and lineage unreviewed",
            }
            if row["org_id"] not in org_ids:
                seed = next((s for s in orgs_seed.SEED_ORGS if s["org_id"] == row["org_id"]), None)
                if seed:
                    tables["organizations"].append(dict(seed))
                    org_ids.add(row["org_id"])
            drafted_this_run.add(model_id)
            outcomes["models"] += 1

        key = (model_id, "huggingface", repo_id)
        if key not in xw_keys:
            xw_keys.add(key)
            tables["crosswalk"].append(
                {"model_id": model_id, "namespace": "huggingface", "identifier": repo_id})
            hf_xw[repo_id] = model_id
            with_hub_repo.add(model_id)
            outcomes["crosswalk"] += 1
            touched.add(model_id)

        # reconcile drafts a catalog-only model as api_only/proprietary; once
        # its weights are on the Hub, the repo's tag states the terms.
        model = models_by_id[model_id]
        if model_id not in curated and model["license"] in ("", "proprietary") \
                and model["license"] != row["license"]:
            model["license"] = row["license"]
            model["license_family"] = schema.license_family(row["license"])
            outcomes["license_from_hub"] += 1
            touched.add(model_id)

        if not row["created_at"]:
            continue
        if row["created_at"] == HF_BACKFILL_DATE:
            review_rows.append({
                "kind": "hf_backfill_date", "left_source": "huggingface",
                "left_key": repo_id, "right_source": "", "right_key": "",
                "score": "",
                "note": "createdAt is the HF backfill artifact; weights date "
                        "needs another primary source",
            })
            continue
        # Several repos can resolve to one model (base + refreshed variant);
        # the earliest repo is the weights release.
        if model_id not in earliest_repo or row["created_at"] < earliest_repo[model_id][0]:
            earliest_repo[model_id] = (row["created_at"], repo_id)

    for model_id, (created_at, repo_id) in sorted(earliest_repo.items()):
        existing = event_index.get((model_id, "weights_released", ""))
        if existing is not None and existing["source_type"] == "hf_hub" \
                and existing["date"] < created_at:
            continue  # an earlier repo seen on a previous run still stands
        repo_url = f"https://huggingface.co/{repo_id}"
        claims = [Claim(date.fromisoformat(created_at), repo_url, "hf_hub",
                        bound=True, label="hub repo created")]
        if repo_id in captures and captures[repo_id] < created_at:
            # The archive saw this URL before the current repo object existed:
            # the repo was deleted and recreated, or renamed. The capture
            # describes a different artifact and is not used.
            review_rows.append({
                "kind": "hf_recreated_repo", "left_source": "huggingface",
                "left_key": repo_id, "right_source": "ledger", "right_key": model_id,
                "score": "",
                "note": f"first archive capture {captures[repo_id]} predates repo "
                        f"creation {created_at}; weights date needs a primary source",
            })
        elif repo_id in captures:
            claims.append(Claim(
                date.fromisoformat(captures[repo_id]),
                f"https://web.archive.org/web/{captures[repo_id].replace('-', '')}/{repo_url}",
                "wayback", bound=True, label="first public capture"))
        # The same lab's twin repo on ModelScope: an independent creation
        # timestamp, but another lower bound; it never verifies alone.
        twin = modelscope.get((models_by_id[model_id]["developer_org_id"],
                               repo_id.split("/")[-1].lower()))
        if twin:
            claims.append(Claim(date.fromisoformat(twin[0]), twin[1], "modelscope",
                                bound=True, label="modelscope repo created"))
        floor = curated_announcement(event_index, model_id)
        outcome = upsert_machine_event(
            events, event_index, claims_by_event, model_id, "weights_released", claims,
            today, not_before=floor, next_id=schema.next_event_id)
        outcomes[outcome] += 1
        if outcome in ("added", "updated", "withdrawn", "confirmed"):
            touched.add(model_id)
        if outcome in ("added", "updated", "unchanged"):
            assessed = event_index[(model_id, "weights_released", "")]["date"]
            if withdraw_machine_announced_after(
                    events, event_index, claims_by_event, model_id, date.fromisoformat(assessed)):
                touched.add(model_id)
        if outcome in ("precreated", "withdrawn"):
            # Repo existed before the curated announcement: created private.
            review_rows.append({
                "kind": "hf_precreated_repo", "left_source": "huggingface",
                "left_key": repo_id, "right_source": "ledger", "right_key": model_id,
                "score": "",
                "note": f"repo created {created_at}, announced {floor}; "
                        "weights date needs a primary source",
            })

    # A drafted model that ended up with no datable event would violate
    # validation rule 6 (>= 1 event per model): withdraw it and keep only the
    # review-queue lead. Its date needs a human-found primary source first.
    dated = {e["model_id"] for e in events}
    undatable = {m for m in drafted_this_run if m not in dated}
    if undatable:
        for model_id in sorted(undatable):
            del models_by_id[model_id]
        n_before = len(tables["crosswalk"])
        tables["crosswalk"] = [r for r in tables["crosswalk"]
                               if r["model_id"] not in undatable]
        outcomes["models"] -= len(undatable)
        outcomes["crosswalk"] -= n_before - len(tables["crosswalk"])

    linked = hub_lineage(repos, models_by_id, tables["crosswalk"], curated)
    outcomes["base_from_hub"] = len(linked)
    touched |= linked
    schema.mark_updated(models_by_id, touched, now)
    tables["models"] = list(models_by_id.values())
    tables["claims"] = flatten_claims(claims_by_event)
    outcomes["included"], outcomes["capped"] = len(included), len(capped)
    return outcomes, review_rows


def main() -> int:
    snap = schema.snapshot_file("hf", "normalized.csv")
    with snap.open(newline="", encoding="utf-8") as fh:
        repos = list(csv.DictReader(fh))
    tables = schema.load_core()
    captures = load_wayback_captures()
    twins = load_modelscope_twins()

    outcomes, review_rows = census(
        repos, tables, captures, date.today(),
        datetime.now(timezone.utc).isoformat(timespec="seconds"), modelscope=twins)

    for table in (ORGANIZATIONS, MODELS, EVENTS, CLAIMS, CROSSWALK):
        schema.write_table(table, tables[table.name])
    schema.merge_review_queue(review_rows, replace_kinds=("hf_unmapped_namespace",))

    print(f"hf_census: swept {len(repos)} repos, {outcomes['included']} pass inclusion, "
          f"{outcomes['capped']} after per-org cap; +{outcomes['models']} models, "
          f"+{outcomes['added']} weights events ({outcomes['updated']} refreshed, "
          f"{outcomes['skipped']} curated left alone), +{outcomes['crosswalk']} crosswalk rows, "
          f"{outcomes['license_from_hub']} licenses taken from the Hub, "
          f"{outcomes['base_from_hub']} base models from Hub tags, "
          f"{len(captures)} Wayback captures and {len(twins)} ModelScope twins available, "
          f"{len(review_rows)} queued for review")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
