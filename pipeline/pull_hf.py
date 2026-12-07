"""Pull Hugging Face Hub repo metadata for the census.

Sweeps the curated lab namespaces (Chinese labs enumerated per the coverage
priorities, Western open-weight publishers, and small fully open research
releases) and the Hub's global `text-generation` rankings. Stores a
normalized CSV snapshot under data/raw/hf/{date}/; loading into core tables
is done by hf_census.py.

The repo `createdAt` timestamp is the primary machine source for
`weights_released` events - except the 2022-03-02 backfill artifact, which
is flagged, never used.
"""

from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

from huggingface_hub import HfApi

sys.path.insert(0, str(Path(__file__).resolve().parent))

import schema
from hf_census import IN_SCOPE_PIPELINES

# HF namespace -> ledger org_id. Chinese labs from the coverage priority
# list first, then Western open-weight publishers, then small releases
# that publish their training data and code: no Hub ranking reaches a
# model with a few dozen likes, so these are named by hand.
NAMESPACE_TO_ORG = {
    "Qwen": "alibaba",
    "deepseek-ai": "deepseek",
    "moonshotai": "moonshot",
    "zai-org": "zhipu", "THUDM": "zhipu",
    "baidu": "baidu",
    "tencent": "tencent",
    "MiniMaxAI": "minimax",
    "ByteDance-Seed": "bytedance", "ByteDance": "bytedance",
    "meituan-longcat": "meituan",
    "XiaomiMiMo": "xiaomi",
    "01-ai": "01ai",
    "baichuan-inc": "baichuan",
    "iflytek": "iflytek",
    "stepfun-ai": "stepfun",
    "internlm": "shanghai-ai-lab",
    "openbmb": "openbmb",
    "IEITYuan": "ieit",
    "Skywork": "skywork",
    "RWKV": "rwkv", "BlinkDL": "rwkv",
    "inclusionAI": "ant-group",
    "openai": "openai",
    "meta-llama": "meta",
    "mistralai": "mistral",
    "google": "google",
    "CohereLabs": "cohere", "CohereForAI": "cohere",
    "xai-org": "xai",
    "microsoft": "microsoft",
    "nvidia": "nvidia",
    "ibm-granite": "ibm",
    "allenai": "allenai",
    "tiiuae": "tii",
    "LiquidAI": "liquid-ai",
    "HuggingFaceTB": "huggingface",
    "NousResearch": "nous-research",
    "Snowflake": "snowflake",
    "databricks": "databricks",
    "ai21labs": "ai21",
    "EleutherAI": "eleutherai",
    "stabilityai": "stability",
    "facebook": "meta", "codellama": "meta",
    "apple": "apple",
    "Salesforce": "salesforce",
    "ServiceNow-AI": "servicenow",
    "arcee-ai": "arcee",
    "PrimeIntellect": "prime-intellect",
    "Zyphra": "zyphra",
    "Writer": "writer",
    "thinkingmachines": "thinking-machines",
    "poolside": "poolside",
    "bigscience": "bigscience",
    "TinyLlama": "tinyllama",
    "Aleph-Alpha": "aleph-alpha",
    "kyutai": "kyutai",
    "swiss-ai": "swiss-ai",
    "ai-sage": "sber",
    "yandex": "yandex",
    "MBZUAI": "mbzuai", "IFM": "mbzuai", "LLM360": "mbzuai",
    "PerceptronAI": "perceptron",
    "sarvamai": "sarvam",
    "sensenova": "sensetime",
    "dots-studio": "rednote", "rednote-hilab": "rednote",
    "Kwaipilot": "kuaishou", "Kwai-Keye": "kuaishou",
    "LGAI-EXAONE": "lg",
    "naver-hyperclovax": "naver",
    "kakaocorp": "kakao",
    "upstage": "upstage",
    "Motif-Technologies": "motif-technologies",
    "SakanaAI": "sakana",
    "pfnet": "pfn",
    "rinna": "rinna",
    "meta-models": "meta",
    "reflection": "reflection",
    "marin-community": "marin",
    "nex-agi": "nex-agi",
    "m-a-p": "m-a-p",
    "chuxin-llm": "chuxin",
    "infly": "inf-tech",
    "gqszhanshijin": "steel-llm",
}

PER_NAMESPACE_LIMIT = 60
GLOBAL_TOP_LIMIT = 300
# Downloads alone rank CI fixtures and requantized copies first; likes and
# trending reach the labs people follow that the list above does not name.
GLOBAL_SORTS = ("downloads", "likes", "trending_score")

COLUMNS = ["repo_id", "namespace", "org_id", "created_at", "downloads",
           "pipeline_tag", "license", "tags", "sha", "last_modified"]


def _rows_from(models, org_id: str = "") -> list:
    rows = []
    for m in models:
        namespace = m.id.split("/")[0] if "/" in m.id else ""
        created = ""
        if getattr(m, "created_at", None):
            created = m.created_at.date().isoformat()
        license_tag = next(
            (t.split(":", 1)[1] for t in (m.tags or []) if t.startswith("license:")), "")
        rows.append({
            "repo_id": m.id,
            "namespace": namespace,
            "org_id": org_id or NAMESPACE_TO_ORG.get(namespace, ""),
            "created_at": created,
            "downloads": getattr(m, "downloads", "") or 0,
            "pipeline_tag": getattr(m, "pipeline_tag", "") or "",
            "license": license_tag,
            "tags": "|".join(m.tags or []),
            "sha": getattr(m, "sha", "") or "",
            "last_modified": m.last_modified.date().isoformat()
            if getattr(m, "last_modified", None) else "",
        })
    return rows


def main() -> int:
    api = HfApi()
    expand = ["createdAt", "downloads", "tags", "pipeline_tag", "sha", "lastModified"]
    all_rows: dict = {}

    for namespace, org_id in NAMESPACE_TO_ORG.items():
        def top(tag=None):
            return _rows_from(api.list_models(
                author=namespace, pipeline_tag=tag, expand=expand,
                limit=PER_NAMESPACE_LIMIT, sort="downloads"), org_id)
        try:
            rows = top()
            # A full page: the namespace holds more repos than one pass
            # shows, and its most downloaded can all be encoders or audio
            # models (Google, Microsoft, M-A-P). Ask for its generators by
            # pipeline tag as well. Each call is one unit of the Hub's
            # 500-per-5-minutes anonymous limit, so small labs get one.
            if len(rows) == PER_NAMESPACE_LIMIT:
                rows += [row for tag in IN_SCOPE_PIPELINES for row in top(tag)]
        except Exception as exc:  # network/HTTP failure for one org: report, continue
            print(f"pull_hf: WARN namespace {namespace} failed: {exc}")
            continue
        for row in rows:
            all_rows[row["repo_id"]] = row
        print(f"pull_hf: {namespace}: {len(rows)} repos")

    for sort in GLOBAL_SORTS:
        try:
            top_rows = _rows_from(api.list_models(
                pipeline_tag="text-generation", expand=expand,
                limit=GLOBAL_TOP_LIMIT, sort=sort))
        except Exception as exc:
            print(f"pull_hf: WARN global sweep by {sort} failed: {exc}")
            continue
        for row in top_rows:
            all_rows.setdefault(row["repo_id"], row)
        print(f"pull_hf: global text-generation top by {sort}: {len(top_rows)} repos")

    # Repos already in the ledger stay tracked even after they fall out of
    # the download-ranked sweep; otherwise their weights date would vanish.
    tracked = [r["identifier"] for r in schema.read_table(schema.CROSSWALK)
               if r["namespace"] == "huggingface" and r["identifier"] not in all_rows]
    fetched = 0
    for repo_id in tracked:
        try:
            info = api.model_info(repo_id, expand=expand)
        except Exception as exc:  # deleted/gated repo: report, keep going
            print(f"pull_hf: WARN tracked repo {repo_id} failed: {exc}")
            continue
        all_rows[repo_id] = _rows_from([info])[0]
        fetched += 1
    print(f"pull_hf: tracked repos outside the sweep: {len(tracked)}, refetched {fetched}")

    if not all_rows:
        raise RuntimeError("pull_hf produced zero rows; Hub unreachable or API changed")

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for repo_id in sorted(all_rows):
        writer.writerow(all_rows[repo_id])
    # The normalized sweep is the payload here (there is no single upstream
    # document); the manifest records its URL family, sha256 and size like
    # every other source.
    out = schema.write_snapshot("hf", "normalized.csv", buf.getvalue().encode("utf-8"),
                                "https://huggingface.co/api/models (org sweep + global rankings)")
    print(f"pull_hf: {len(all_rows)} repos -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
