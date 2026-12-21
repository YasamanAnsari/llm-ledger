"""reconcile_cluster: a matched cluster becomes typed claims, not guesses."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import reconcile
from match import MATCHED_COLUMNS

TODAY = date(2026, 9, 1)


def _cluster(**overrides) -> dict:
    row = {c: "" for c in MATCHED_COLUMNS}
    row.update({
        "match_key": "acme-1", "sources": "models_dev|openrouter",
        "or_prefix": "openai", "md_provider": "openai", "md_model_key": "acme-1",
        "md_release_date": "2025-01-15", "md_open_weights": "false",
        "md_release_dates": "openai:2025-01-15", "md_open_weights_votes": "openai:false",
        "md_modalities_in": "text", "md_modalities_out": "text",
        "or_id": "openai/acme-1", "or_created": "2025-01-16",
        "md_snapshot_date": "2026-09-01",
    })
    row.update(overrides)
    return row


def _events_by_type(draft: dict) -> dict:
    return {e["event_type"]: e for e in draft["events"]}


def test_closed_model_gets_api_ga_and_openrouter_platform_row() -> None:
    ev = _events_by_type(reconcile.reconcile_cluster(_cluster(), TODAY))
    assert set(ev) == {"api_ga", "platform_availability"}
    assert ev["api_ga"]["claims"][0].date == date(2025, 1, 15)
    assert ev["platform_availability"]["platform"] == "openrouter"
    assert ev["platform_availability"]["claims"][0].first_party


def test_open_weights_model_gets_weights_released_not_api_ga() -> None:
    ev = _events_by_type(reconcile.reconcile_cluster(_cluster(md_open_weights_votes="openai:true"), TODAY))
    assert "weights_released" in ev and "api_ga" not in ev


def test_jan_first_is_a_year_precision_claim() -> None:
    ev = _events_by_type(reconcile.reconcile_cluster(_cluster(md_release_dates="openai:2024-01-01"), TODAY))
    assert ev["api_ga"]["claims"][0].precision == "year"


def test_epoch_publication_after_availability_is_not_an_announcement() -> None:
    ev = _events_by_type(reconcile.reconcile_cluster(
        _cluster(sources="models_dev|epoch", epoch_model="Acme 1",
                 epoch_publication_date="2025-02-01"), TODAY))
    assert "announced" not in ev
    ev = _events_by_type(reconcile.reconcile_cluster(
        _cluster(sources="models_dev|epoch", epoch_model="Acme 1",
                 epoch_publication_date="2025-01-10"), TODAY))
    assert ev["announced"]["claims"][0].date == date(2025, 1, 10)


def test_vendor_registry_is_a_bound_and_shutdown_is_first_party() -> None:
    vendor = {"acme-1": {
        "source": "openai_api", "org_id": "openai", "url": "https://api.openai.com/v1/models",
        "ids": ["acme-1", "acme-1-2025-01-13"], "created": ["2025-01-13", "2025-01-13"],
        "shutdown": ["2026-12-01", "2026-12-01"],
    }}
    draft = reconcile.reconcile_cluster(_cluster(), TODAY, vendor)
    ev = _events_by_type(draft)
    registry = [c for c in ev["api_ga"]["claims"] if "openai_api" in c.label]
    assert registry and registry[0].bound and not registry[0].first_party
    assert ev["retired"]["claims"][0].first_party
    assert ev["retired"]["claims"][0].date == date(2026, 12, 1)
    assert {x["namespace"] for x in draft["crosswalk"]} >= {"openai_api", "models_dev", "openrouter"}


def test_vendor_api_only_speaks_for_its_own_org() -> None:
    vendor = {"acme-1": {"source": "anthropic_api", "org_id": "anthropic",
                         "url": "https://api.anthropic.com/v1/models",
                         "ids": ["acme-1"], "created": ["2025-01-13"], "shutdown": [""]}}
    draft = reconcile.reconcile_cluster(_cluster(), TODAY, vendor)
    assert not any(x["namespace"] == "anthropic_api" for x in draft["crosswalk"])


def test_far_future_expiration_sentinel_is_ignored() -> None:
    ev = _events_by_type(reconcile.reconcile_cluster(_cluster(or_expiration="2099-01-01"), TODAY))
    assert "retired" not in ev


def test_single_source_or_unresolvable_org_yields_nothing_but_a_vendor_lead() -> None:
    reconcile.pending_review.clear()
    assert reconcile.reconcile_cluster(_cluster(sources="models_dev"), TODAY) is None
    assert not reconcile.pending_review
    for key in ("zzz-1", "zzz-2"):
        assert reconcile.reconcile_cluster(
            _cluster(match_key=key, or_prefix="nobody", md_provider="nobody"), TODAY) is None
    leads = [(r["kind"], r["left_source"], r["left_key"]) for r in reconcile.pending_review]
    assert leads == [("catalog_unmapped_vendor", "openrouter", "nobody")] * 2


def test_attributes_come_from_models_dev_without_guessing_reasoning_type() -> None:
    draft = reconcile.reconcile_cluster(
        _cluster(md_reasoning="true", md_context_length="128000", md_cost_input="1.5"), TODAY)
    a = draft["attributes"]
    assert (a["reasoning_supported"], a["reasoning_type"]) == ("true", "")
    assert (a["context_length"], a["price_input"], a["price_date"]) == ("128000", "1.5", "2026-09-01")
    a = reconcile.reconcile_cluster(_cluster(md_reasoning="false"), TODAY)["attributes"]
    assert a["reasoning_type"] == "none"


def test_openrouter_expiration_is_scoped_to_openrouter() -> None:
    ev = reconcile.reconcile_cluster(_cluster(or_expiration="2027-01-01"), TODAY)["events"]
    retired = [e for e in ev if e["event_type"] == "retired"]
    assert [e["platform"] for e in retired] == ["openrouter"]
    assert retired[0]["claims"][0].first_party


def test_image_generators_and_aliases_are_not_drafted() -> None:
    assert reconcile.reconcile_cluster(
        _cluster(match_key="gpt-image-2", md_model_key="gpt-image-2", or_id="openai/gpt-image-2",
                 md_modalities_in="text|image", md_modalities_out="text|image"), TODAY) is None
    assert reconcile.reconcile_cluster(
        _cluster(match_key="gpt-chat-latest", md_model_key="gpt-chat-latest",
                 or_id="openai/gpt-chat-latest"), TODAY) is None
    # a language model that also emits images stays, as multimodal
    draft = reconcile.reconcile_cluster(
        _cluster(match_key="gpt-5-5-pro", md_model_key="gpt-5.5-pro", or_id="openai/gpt-5.5-pro",
                 md_modalities_in="text|image", md_modalities_out="text|image"), TODAY)
    assert draft["model"]["model_type"] == "multimodal"
    # no modality metadata at all: still a text model, never descoped
    draft = reconcile.reconcile_cluster(
        _cluster(match_key="gpt-5-5-pro", md_model_key="gpt-5.5-pro", or_id="openai/gpt-5.5-pro",
                 md_modalities_in="", md_modalities_out=""), TODAY)
    assert draft["model"]["model_type"] == "llm"
    # a music generator (audio out, no text out) is not a language model
    assert reconcile.reconcile_cluster(
        _cluster(match_key="lyria", md_model_key="lyria", or_id="google/lyria",
                 md_modalities_in="text", md_modalities_out="audio"), TODAY) is None
    # audio in/out is a multimodal LLM and stays
    draft = reconcile.reconcile_cluster(
        _cluster(match_key="gpt-audio", md_model_key="gpt-audio", or_id="openai/gpt-audio",
                 md_modalities_in="text|audio", md_modalities_out="text|audio"), TODAY)
    assert draft["model"]["model_type"] == "multimodal"


def test_mistral_registry_time_is_not_a_date_but_deprecation_is() -> None:
    import pull_vendor_apis
    payload = {"data": [
        {"id": "acme-1-2508", "created": 1789092422, "name": "acme-1-2508",
         "max_context_length": 256000, "aliases": ["acme-1-latest"],
         "deprecation": "2027-03-01T00:00:00", "deprecation_replacement_model": "acme-2"},
        {"id": "acme-1-latest", "created": 1789092422, "aliases": ["acme-1-2508"], "deprecation": None},
    ]}
    rows = {r["id"]: r for r in pull_vendor_apis.normalize_mistral(payload)}
    assert rows["acme-1-2508"]["created_date"] == ""          # response time, not a date
    assert rows["acme-1-2508"]["shutdown_date"] == "2027-03-01"
    assert rows["acme-1-2508"]["aliases"] == "acme-1-latest"
    assert rows["acme-1-latest"]["shutdown_date"] == ""

    vendor = {"acme-1": {"source": "mistral_api", "org_id": "mistral", "url": "https://api.mistral.ai/v1/models",
                         "ids": ["acme-1-2508"], "created": [""], "shutdown": ["2027-03-01"], "aliases": set()}}
    draft = reconcile.reconcile_cluster(_cluster(or_prefix="mistralai", md_provider="mistral"), TODAY, vendor)
    ev = _events_by_type(draft)
    assert not any("mistral_api created" in c.label for c in ev["api_ga"]["claims"])
    assert ev["retired"]["claims"][0].first_party and ev["retired"]["claims"][0].date == date(2027, 3, 1)


def test_vendor_alias_groups_link_split_keys_and_skip_moving_aliases() -> None:
    def rec(*aliases):
        return {"source": "mistral_api", "aliases": set(aliases)}
    vendor = {"mistral-medium": rec("mistral-medium-3-5", "mistral-medium-latest"),
              "mistral-medium-3-5": rec("mistral-medium", "mistral-medium-2604"),
              "mistral-medium-2604": rec("mistral-medium-3-5"),
              "mistral-medium-latest": rec("mistral-medium"),
              "codestral-2508": rec("codestral-latest"),
              "ministral-8b-2512": rec()}
    assert reconcile.alias_groups(vendor) == [["mistral-medium", "mistral-medium-2604", "mistral-medium-3-5"]]


def test_no_consensus_yields_no_stated_claim_and_a_review_row() -> None:
    reconcile.pending_review.clear()
    row = _cluster(md_release_dates="poe:2024-06-20|venice:2025-09-09|x:2024-10-22", or_created="")
    draft = reconcile.reconcile_cluster(row, TODAY)
    assert draft is None or not any(e["event_type"] == "api_ga" for e in draft["events"])
    assert reconcile.pending_review and reconcile.pending_review[-1]["kind"] == "md_no_consensus"
    # a single reseller still yields an inferred claim, labelled as such
    ev = _events_by_type(reconcile.reconcile_cluster(_cluster(md_release_dates="poe:2025-01-15"), TODAY))
    assert ev["api_ga"]["claims"][0].label == "models.dev (single)"


def test_a_closed_ruling_folds_the_weights_draft_into_api_ga() -> None:
    draft = reconcile.reconcile_cluster(
        _cluster(md_release_dates="openai:2025-01-15", md_open_weights_votes="openai:true"), TODAY)
    assert "weights_released" in _events_by_type(draft)
    folded = {e["event_type"]: e for e in reconcile.without_weights_release(draft["events"])}
    assert "weights_released" not in folded
    assert folded["api_ga"]["claims"][0].date == date(2025, 1, 15)
    assert "platform_availability" in folded


def test_a_new_model_is_named_by_the_catalog_display_name() -> None:
    draft = reconcile.reconcile_cluster(_cluster(md_name="Acme One", or_name="Acme 1"), TODAY)
    assert draft["model"]["canonical_name"] == "Acme 1"
    draft = reconcile.reconcile_cluster(_cluster(md_name="Acme\u20111"), TODAY)
    assert draft["model"]["canonical_name"] == "Acme-1"


def test_only_a_model_named_by_its_id_adopts_the_display_name() -> None:
    by_id = {"model_id": "acme-1", "canonical_name": "acme-1"}
    assert reconcile.adopt_display_name(by_id, "Acme One") and by_id["canonical_name"] == "Acme One"
    by_hand = {"model_id": "acme-1", "canonical_name": "ACME 1"}
    assert not reconcile.adopt_display_name(by_hand, "Acme One")
    assert by_hand["canonical_name"] == "ACME 1"
