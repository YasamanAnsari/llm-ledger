"""hf_census.census over in-memory tables: identity, attribution, scope."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import schema
from hf_census import census, in_scope, unmapped_namespace_leads

TODAY, NOW = date(2026, 10, 1), "2026-10-01T00:00:00+00:00"


def _repo(repo_id, org_id, created, tag="text-generation", downloads=100,
          license="apache-2.0", tags=""):
    return {"repo_id": repo_id, "namespace": repo_id.split("/")[0], "org_id": org_id,
            "created_at": created, "downloads": downloads, "pipeline_tag": tag,
            "license": license, "tags": tags}


def _tables():
    orgs = [{c: "" for c in schema.ORGANIZATIONS.columns}
            | {"org_id": o, "canonical_name": o, "short_name": o, "country": "US",
               "org_type": "ai_lab", "is_active": "true"}
            for o in ("meta", "nous-research", "alibaba")]
    return {"organizations": orgs, "models": [], "events": [], "claims": [],
            "crosswalk": [], "attributes": []}


def test_mirror_never_drafts_and_official_repo_owns_the_model():
    t = _tables()
    repos = [_repo("NousResearch/Meta-Llama-3.1-70B", "nous-research", "2024-07-14"),
             _repo("meta-llama/Llama-3.1-70B", "meta", "2024-07-16")]
    outcomes, review = census(repos, t, {}, TODAY, NOW)
    (m,) = t["models"]
    assert (m["model_id"], m["developer_org_id"]) == ("llama-3-1-70b", "meta")
    assert [r["identifier"] for r in t["crosswalk"]] == ["meta-llama/Llama-3.1-70B"]
    assert t["events"][0]["date"] == "2024-07-16"
    assert [r["kind"] for r in review] == ["hf_mirror_repo"]
    assert outcomes["models"] == 1 and outcomes["added"] == 1


def test_format_variants_and_roles():
    t = _tables()
    repos = [_repo("Qwen/Qwen2.5-72B", "alibaba", "2024-09-16"),
             _repo("Qwen/Qwen2.5-72B-Instruct", "alibaba", "2024-09-16"),
             _repo("Qwen/Qwen2.5-72B-Instruct-FP8", "alibaba", "2024-09-17")]
    census(repos, t, {}, TODAY, NOW)
    ids = sorted(m["model_id"] for m in t["models"])
    assert ids == ["qwen2-5-72b", "qwen2-5-72b-instruct"]  # base and instruct distinct
    xw = {r["identifier"] for r in t["crosswalk"] if r["model_id"] == "qwen2-5-72b-instruct"}
    assert xw == {"Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen2.5-72B-Instruct-FP8"}  # FP8 is packaging


def test_derivative_under_publisher_and_recreated_repo_guard():
    t = _tables()
    repos = [_repo("NousResearch/Hermes-3-Llama-3.1-8B", "nous-research", "2024-08-15")]
    _, review = census(repos, t, {"NousResearch/Hermes-3-Llama-3.1-8B": "2024-01-01"}, TODAY, NOW)
    (m,) = t["models"]
    assert (m["developer_org_id"], m["is_derivative"], m["derivative_type"]) == \
        ("nous-research", "true", "finetune")
    assert t["events"][0]["confidence"] == "inferred" and len(t["claims"]) == 1
    assert [r["kind"] for r in review] == ["hf_recreated_repo"]


def test_hub_base_model_tags_fill_lineage_only_when_complete_and_acyclic():
    from hf_census import hub_lineage
    models = {m: {"model_id": m, "base_model_id": "", "parent_model_id": "", "snapshot_of": ""}
              for m in ("qwen3-8b", "qwen3-8b-tuned", "mixed", "qwen3-8b-base")}
    models["qwen3-8b"]["base_model_id"] = "qwen3-8b-base"
    xw = [{"model_id": m, "namespace": "huggingface", "identifier": f"o/{m}"} for m in models]

    def repo(model, *bases):
        return {"repo_id": f"o/{model}", "tags": "|".join(
            [f"base_model:{b}" for b in bases] + [f"base_model:finetune:{b}" for b in bases])}
    repos = [repo("qwen3-8b-tuned", "o/qwen3-8b"),
             repo("mixed", "o/qwen3-8b", "elsewhere/not-in-ledger"),
             repo("qwen3-8b-base", "o/qwen3-8b")]       # qwen3-8b is built on it: a cycle
    assert hub_lineage(repos, models, xw, curated=set()) == {"qwen3-8b-tuned"}
    assert models["qwen3-8b-tuned"]["base_model_id"] == "qwen3-8b"
    assert models["mixed"]["base_model_id"] == "" and models["qwen3-8b-base"]["base_model_id"] == ""
    assert hub_lineage([repo("mixed", "o/qwen3-8b")], models, xw, curated={"mixed"}) == set()


def test_modelscope_twin_is_a_second_lower_bound_not_a_verification():
    t = _tables()
    repos = [_repo("Qwen/Qwen3-8B", "alibaba", "2025-04-28")]
    ms = {("alibaba", "qwen3-8b"): ("2025-04-28", "https://modelscope.cn/models/Qwen/Qwen3-8B")}
    census(repos, t, {}, TODAY, NOW, modelscope=ms)
    (e,) = t["events"]
    assert e["confidence"] == "inferred" and "modelscope" in e["notes"]
    assert {c["source_type"] for c in t["claims"]} == {"hf_hub", "modelscope"}
    # a twin under another lab's org is not this lab's repo
    t = _tables()
    census(repos, t, {}, TODAY, NOW, modelscope={("meta", "qwen3-8b"): ("2025-04-28", "u")})
    assert t["events"][0]["confidence"] == "inferred"


def test_hub_license_replaces_the_catalog_default_on_machine_rows_only():
    t = _tables()
    drafted = {c: "" for c in schema.MODELS.columns} | {
        "model_id": "qwen3-8b", "developer_org_id": "alibaba", "access_type": "api_only",
        "license": "proprietary", "license_family": "proprietary"}
    t["models"].append(drafted)
    census([_repo("Qwen/Qwen3-8B", "alibaba", "2025-04-28")], t, {}, TODAY, NOW)
    assert (drafted["license"], drafted["license_family"]) == ("apache-2.0", "osi_approved")
    # A person's reading stands.
    t = _tables()
    curated = drafted | {"license": "proprietary", "license_family": "proprietary"}
    t["models"].append(curated)
    t["events"].append({c: "" for c in schema.EVENTS.columns} | {
        "event_id": "qwen3-8b-announced-1", "model_id": "qwen3-8b", "event_type": "announced",
        "date": "2025-04-28", "precision": "day", "confidence": "verified",
        "source_type": "vendor_blog", "verified_by": "Yasaman Ansari"})
    census([_repo("Qwen/Qwen3-8B", "alibaba", "2025-04-28")], t, {}, TODAY, NOW)
    assert curated["license"] == "proprietary"


def test_unmapped_namespaces_become_one_lead_each():
    repos = [_repo("newlab/NewLab-7B", "", "2026-01-01"),
             _repo("newlab/NewLab-70B", "", "2026-01-02"),
             _repo("quantizer/NewLab-7B-GGUF", "", "2026-01-03"),   # excluded by name
             # a namespace of finetunes only is not a lab's release
             _repo("tuner/Storyteller-7B", "", "2026-01-04",
                   tags="base_model:newlab/NewLab-7B|base_model:finetune:newlab/NewLab-7B"),
             _repo("meta-llama/Llama-3.1-70B", "meta", "2024-07-16")]
    (lead,) = unmapped_namespace_leads(repos)
    assert (lead["kind"], lead["left_key"]) == ("hf_unmapped_namespace", "newlab")
    assert lead["note"].startswith("2 in-scope repos")


def test_untagged_repo_counts_only_when_it_declares_vllm_serving_or_is_named():
    # Real Hub rows: Mistral's own-format weights carry no pipeline tag.
    assert in_scope(_repo("mistralai/Magistral-Small-2506", "mistral", "2025-06-04", tag="",
                          tags="vllm|safetensors|mistral|mistral-common"))
    # Steel-LLM's card declares no pipeline and no library; it is named by hand.
    assert in_scope(_repo("gqszhanshijin/Steel-LLM", "steel-llm", "2024-06-30", tag="",
                          tags="safetensors|license:apache-2.0|region:us"))
    assert not in_scope(_repo("google/electra-base-discriminator", "google", "2022-03-02", tag="",
                              tags="transformers|pytorch|electra|pretraining|en"))
    assert not in_scope(_repo("google/flan-t5-base", "google", "2022-10-21", tag="",
                              tags="transformers|text-generation-inference"))


def test_music_generators_reward_models_and_run_checkpoints_stay_out():
    # Real Hub rows, all filed under text-generation.
    assert in_scope(_repo("m-a-p/neo_7b", "m-a-p", "2024-05-09", tags="transformers|llama"))
    for repo_id, tags in (("m-a-p/YuE-s1-7B-anneal-en-cot", "llama|music|art"),
                          ("m-a-p/MuPT-v1.1-8192-1.07B", "transformers|llama"),
                          ("m-a-p/OpenLLaMA-Reproduce-100.66B", "transformers|llama"),
                          ("infly/Universal-PRM-7B", "qwen2|feature-extraction")):
        assert not in_scope(_repo(repo_id, "x", "2025-01-26", tags=tags)), repo_id
