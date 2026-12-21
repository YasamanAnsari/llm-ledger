"""Validator tests: every rule gets at least one failing fixture."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import validate

TODAY = date(2026, 8, 25)


def _org(**overrides):
    row = {
        "org_id": "acme", "canonical_name": "Acme", "short_name": "Acme",
        "aliases": "", "parent_org_id": "", "country": "US",
        "org_type": "ai_lab", "is_active": "true", "epoch_org_name": "",
        "notes": "",
    }
    row.update(overrides)
    return row


def _model(**overrides):
    row = {
        "model_id": "acme-1", "canonical_name": "Acme 1", "family": "Acme",
        "variant_role": "base", "developer_org_id": "acme",
        "model_type": "llm",
        "access_type": "api_only", "license": "proprietary",
        "license_family": "proprietary", "license_has_usage_thresholds": "false",
        "license_requires_separate_agreement": "false", "is_derivative": "false",
        "derivative_type": "", "base_model_id": "", "parent_model_id": "",
        "snapshot_of": "", "predecessor_id": "", "successor_id": "",
        "first_public_availability_date": "", "first_availability_via": "",
        "anticipation_days": "",
        "record_created": "2026-01-01T00:00:00+00:00",
        "record_updated": "2026-01-01T00:00:00+00:00", "notes": "",
    }
    row.update(overrides)
    return row


def _event(**overrides):
    row = {
        "event_id": "acme-1-api_ga-1", "model_id": "acme-1",
        "event_type": "api_ga", "date": "2025-01-15", "precision": "day",
        "region": "global", "platform": "", "detail": "",
        "source_url": "https://example.com/blog", "source_type": "vendor_blog",
        "confidence": "inferred", "verified_by": "", "verified_date": "",
        "notes": "", "observed_on": "2026-09-01",
    }
    row.update(overrides)
    return row


def _tables(orgs=None, models=None, events=None, crosswalk=None, attributes=None,
            claims=None):
    return {
        "organizations": orgs if orgs is not None else [_org()],
        "models": models if models is not None else [_model()],
        "events": events if events is not None else [_event()],
        "claims": claims or [],
        "crosswalk": crosswalk or [],
        "attributes": attributes or [],
    }


def _errors(tables):
    errors, _ = validate.validate_tables(tables, TODAY, check_determinism=False)
    return errors


def test_clean_fixture_passes():
    assert _errors(_tables()) == []


def test_rule1_duplicate_pk():
    tables = _tables(events=[_event(), _event()])
    assert any("duplicate PK" in e for e in _errors(tables))


def test_rule1_unresolved_fk():
    tables = _tables(events=[_event(model_id="ghost", event_id="ghost-api_ga-1")])
    assert any("unknown model_id" in e for e in _errors(tables))


def test_rule2_missing_source_url():
    tables = _tables(events=[_event(source_url="")])
    assert any("rule2" in e and "source_url" in e for e in _errors(tables))


def test_rule3_month_precision_requires_day_one():
    tables = _tables(events=[_event(date="2025-01-15", precision="month")])
    assert any("rule3" in e for e in _errors(tables))
    ok = _tables(events=[_event(date="2025-01-01", precision="month")])
    assert not any("rule3" in e for e in _errors(ok))


def test_rule4_announced_after_api_ga():
    events = [
        _event(event_id="acme-1-announced-1", event_type="announced", date="2025-02-01"),
        _event(event_id="acme-1-api_ga-1", event_type="api_ga", date="2025-01-15"),
    ]
    assert any("rule4" in e for e in _errors(_tables(events=events)))


def test_rule4_deprecation_pairs_with_retirement_on_the_same_platform():
    vendor = [_event(event_id="acme-1-deprecation_announced-1", event_type="deprecation_announced",
                     date="2026-04-22", source_type="deprecation_page"),
              _event(event_id="acme-1-retired-1", event_type="retired", date="2026-10-23",
                     source_type="deprecation_page")]
    host = _event(event_id="acme-1-retired-2", event_type="retired", date="2025-06-06",
                  platform="azure", source_type="deprecation_page")
    assert not any("deprecation_announced" in e for e in _errors(_tables(events=vendor + [host])))
    late = _event(event_id="acme-1-retired-1", event_type="retired", date="2026-01-01",
                  source_type="deprecation_page")
    assert any("deprecation_announced 2026-04-22 after retired 2026-01-01" in e
               for e in _errors(_tables(events=[vendor[0], late])))


def test_rule4_future_event_fails_but_future_retired_warns():
    bad = _tables(events=[_event(date="2027-01-01")])
    assert any("rule4" in e and "future" in e for e in _errors(bad))

    retired = _tables(events=[_event(
        event_id="acme-1-retired-1", event_type="retired", date="2027-01-01",
        source_type="deprecation_page")])
    errors, warnings = validate.validate_tables(retired, TODAY, check_determinism=False)
    assert not any("rule4" in e for e in errors)
    assert any("retired" in w for w in warnings)


def test_rule5_disputed_needs_notes_verified_needs_attribution():
    disputed = _tables(events=[_event(confidence="disputed", notes="")])
    assert any("rule5" in e for e in _errors(disputed))
    verified = _tables(events=[_event(confidence="verified")])
    assert sum("rule5" in e for e in _errors(verified)) == 2  # by + date


def test_rule6_model_without_events():
    tables = _tables(models=[_model(), _model(model_id="acme-2")])
    assert any("rule6" in e and "acme-2" in e for e in _errors(tables))


def test_rule7_lineage_cycle():
    models = [
        _model(model_id="a", parent_model_id="b"),
        _model(model_id="b", parent_model_id="a"),
    ]
    events = [
        _event(event_id="a-api_ga-1", model_id="a"),
        _event(event_id="b-api_ga-1", model_id="b"),
    ]
    assert any("rule7" in e for e in _errors(_tables(models=models, events=events)))


def test_rule20_succession_links_mirror_each_other():
    events = [_event(event_id="a-api_ga-1", model_id="a"), _event(event_id="b-api_ga-1", model_id="b")]
    one_sided = [_model(model_id="a", successor_id="b"), _model(model_id="b")]
    errors = _errors(_tables(models=one_sided, events=events))
    assert errors == ["rule20: a.successor_id = b, but b.predecessor_id = (blank)"], errors
    both = [_model(model_id="a", successor_id="b"), _model(model_id="b", predecessor_id="a")]
    assert _errors(_tables(models=both, events=events)) == []


def test_rule22_adoption_rows_are_well_formed():
    def row(**overrides):
        base = {"source": "ramp_ai_index", "metric": "AI adoption", "subject": "Acme",
                "developer_org_id": "acme", "period": "Oct 2026", "period_start": "2026-10-01",
                "period_end": "2026-10-31", "value": "44.7", "unit": "percent",
                "observed_on": "2026-12-07", "source_url": "https://ramp.com/data/ai-index"}
        return {**base, **overrides}

    def errors(*rows):
        return _errors({**_tables(), "adoption_observations": list(rows)})

    assert errors(row(), row(subject="Retail sector", developer_org_id="")) == []
    assert errors(row(value="about half")) == [
        "rule22: adoption ramp_ai_index/AI adoption/Acme/2026-10-31 has a period bound or value that does not parse"]
    for bad in ({"period_start": "2026-11-01"}, {"unit": "points"}, {"source": "survey"}, {"metric": ""}):
        assert any("is malformed" in e for e in errors(row(**bad))), bad
    assert errors(row(developer_org_id="ghost")) == [
        "rule22: adoption ramp_ai_index/AI adoption/Acme/2026-10-31 names unknown developer ghost"]


def test_rule8_vocab_and_platform_contract():
    bad_vocab = _tables(events=[_event(event_type="launched", event_id="acme-1-launched-1")])
    assert any("rule8" in e for e in _errors(bad_vocab))

    missing_platform = _tables(events=[_event(
        event_id="acme-1-platform_availability-1",
        event_type="platform_availability")])
    assert any("requires platform" in e for e in _errors(missing_platform))

    # A retirement scoped to one platform is legitimate.
    scoped_retirement = _tables(events=[_event(
        event_id="acme-1-retired-1", event_type="retired", platform="bedrock",
        date="2025-06-01")])
    assert not any("rule8" in e for e in _errors(scoped_retirement))


def test_rule8_openness_columns_and_new_event_types() -> None:
    partial = _model(training_data_released="partial", training_code_released="true",
                     license_has_branding_clause="false", license_has_use_restrictions="true")
    assert _errors(_tables(models=[partial])) == []
    assert any("training_data_released" in e
               for e in _errors(_tables(models=[_model(training_data_released="yes")])))

    def event(event_type, **kw):
        return _event(event_id=f"acme-1-{event_type}-1", event_type=event_type, **kw)
    assert _errors(_tables(events=[_event(), event("license_changed",
                                                   detail="llama3.1->apache-2.0")])) == []
    assert any("old->new" in e for e in _errors(_tables(events=[event("license_changed")])))
    assert any("version id" in e for e in _errors(_tables(events=[event("version_observed")])))

    models = [_model(), _model(model_id="acme-2")]
    deprecation = event("deprecation_announced", replacement_model_id="acme-2",
                        source_type="deprecation_page")
    assert _errors(_tables(models=models, events=[_event(), deprecation, _event(
        event_id="acme-2-api_ga-1", model_id="acme-2")])) == []
    assert any("replacement_model_id 'ghost' unresolved" in e for e in _errors(_tables(
        events=[dict(deprecation, replacement_model_id="ghost")])))
    assert any("only allowed on" in e for e in _errors(_tables(
        events=[_event(replacement_model_id="acme-1")])))


def test_rule4_availability_long_before_announcement_is_an_error() -> None:
    def events(gap_days):
        return [
            _event(event_id="acme-1-announced-1", event_type="announced", date="2025-03-01"),
            _event(event_id="acme-1-weights_released-1", event_type="weights_released",
                   date=(date(2025, 3, 1) - __import__("datetime").timedelta(days=gap_days)).isoformat()),
        ]
    errors, warnings = validate.validate_tables(
        _tables(events=events(45)), TODAY, check_determinism=False)
    assert any("precedes announced" in e for e in errors)
    errors, warnings = validate.validate_tables(
        _tables(events=events(5)), TODAY, check_determinism=False)
    assert not any("precedes announced" in e for e in errors)
    assert any("precedes announced" in w for w in warnings)


def test_rule1_and_rule8_claims_table() -> None:
    orphan = {"event_id": "nope", "source_url": "https://models.dev/api.json",
              "source_type": "api_metadata", "date": "2025-01-15", "precision": "day",
              "label": "", "bound": "false", "first_party": "false"}
    assert any("claims references unknown event_id" in e for e in _errors(_tables(claims=[orphan])))
    bad = dict(orphan, event_id="acme-1-api_ga-1", bound="maybe", date="2025-1-1")
    errs = _errors(_tables(events=[_event(source_type="api_metadata")], claims=[bad]))
    assert any("bound" in e for e in errs) and any("not ISO" in e for e in errs)


def test_rule8_event_id_format():
    tables = _tables(events=[_event(event_id="wrong-format")])
    assert any("does not follow" in e for e in _errors(tables))


def test_rule10_epoch_columns_blocked():
    errors = validate.check_rule10_no_epoch_columns({})
    assert errors == []  # real schema carries no Epoch-domain columns


def test_rule8_platform_vocabulary():
    bad = _tables(events=[_event(event_id="acme-1-retired-1", event_type="retired",
                                 platform="aws_bedrock", date="2025-06-01")])
    assert any("rule8" in e and "platform" in e for e in _errors(bad))
    ok = _tables(events=[_event(event_id="acme-1-retired-1", event_type="retired",
                                platform="bedrock", date="2025-06-01")])
    assert not any("rule8" in e and "platform" in e for e in _errors(ok))


def test_rule11_machine_rows_have_claims_and_curated_rows_have_none():
    machine = _event(source_type="api_metadata", source_url="https://models.dev/api.json")
    assert any("rule11" in e and "no claims" in e for e in _errors(_tables(events=[machine])))
    claim = {"event_id": "acme-1-api_ga-1", "source_url": "https://models.dev/api.json",
             "source_type": "api_metadata", "date": "2025-01-15", "precision": "day",
             "label": "models.dev", "bound": "false", "first_party": "false"}
    assert not any("rule11" in e for e in _errors(_tables(events=[machine], claims=[claim])))
    curated_with_claim = _tables(claims=[claim])   # default event is vendor_blog
    assert any("rule11" in e and "carries claims" in e for e in _errors(curated_with_claim))


def test_rule14_superseded_claim_needs_a_live_sibling():
    machine = _event(source_type="api_metadata", source_url="https://models.dev/api.json")
    live = {"event_id": "acme-1-api_ga-1", "source_url": "https://models.dev/api.json",
            "source_type": "api_metadata", "date": "2025-01-15", "precision": "day",
            "label": "models.dev", "bound": "false", "first_party": "false", "superseded_on": "",
            "observed_on": "2026-09-01"}
    old = dict(live, date="2025-01-10", superseded_on="2026-09-12")
    assert not any("rule14" in e for e in _errors(_tables(events=[machine], claims=[live, old])))
    assert any("rule14" in e for e in _errors(_tables(events=[machine], claims=[old])))
    assert any("superseded_on" in e for e in _errors(_tables(events=[machine], claims=[live, dict(old, superseded_on="soon")])))
    assert any("precedes observed_on" in e for e in _errors(_tables(
        events=[machine], claims=[live, dict(old, observed_on="2026-09-13")])))
    assert any("observed_on" in e for e in _errors(_tables(events=[machine], claims=[dict(live, observed_on="")])))


def test_rule12_one_model_per_machine_identifier():
    models = [_model(), _model(model_id="acme-2"), _model(model_id="acme-1-snap", snapshot_of="acme-1")]
    events = [_event(), _event(event_id="acme-2-api_ga-1", model_id="acme-2"),
              _event(event_id="acme-1-snap-api_ga-1", model_id="acme-1-snap")]
    xw = [{"model_id": "acme-1", "namespace": "huggingface", "identifier": "acme/one"},
          {"model_id": "acme-2", "namespace": "huggingface", "identifier": "acme/one"}]
    assert any("rule12" in e for e in _errors(_tables(models=models, events=events, crosswalk=xw)))
    snap = [{"model_id": "acme-1", "namespace": "openai_api", "identifier": "one-2025"},
            {"model_id": "acme-1-snap", "namespace": "openai_api", "identifier": "one-2025"}]
    assert not any("rule12" in e for e in _errors(_tables(models=models, events=events, crosswalk=snap)))
    wiki = [{"model_id": "acme-1", "namespace": "wikipedia", "identifier": "Acme"},
            {"model_id": "acme-2", "namespace": "wikipedia", "identifier": "Acme"}]
    assert not any("rule12" in e for e in _errors(_tables(models=models, events=events, crosswalk=wiki)))


def test_rule13_api_only_cannot_have_weights():
    bad = _tables(events=[_event(event_id="acme-1-weights_released-1", event_type="weights_released")])
    assert any("rule13" in e for e in _errors(bad))
    ok = _tables(models=[_model(access_type="open_weights")],
                 events=[_event(event_id="acme-1-weights_released-1", event_type="weights_released")])
    assert not any("rule13" in e for e in _errors(ok))


def test_rule15_open_weights_cannot_be_proprietary_and_blank_is_a_warning():
    bad = _tables(models=[_model(access_type="open_weights")])
    assert any("rule15" in e for e in _errors(bad))
    blank = [_model(access_type="open_weights", license="other", license_family="")]
    errors, warnings = validate.check_rule15_open_weight_licenses(_tables(models=blank))
    assert errors == [] and warnings == ["rule15: 1 of 1 open-weight models have no license_family"]
    assert validate.check_rule15_open_weight_licenses(_tables()) == ([], [])


def test_churn_guard_trips_on_mass_removal_or_redating():
    previous = [{"event_id": f"m-{i}-api_ga-1", "date": "2025-01-01"} for i in range(100)]
    assert validate.check_churn(previous, previous) == []
    assert validate.check_churn([], previous) == []
    two_removed = previous[2:]
    assert validate.check_churn(previous, two_removed) == []           # exactly 2%: allowed
    assert any("removed" in e for e in validate.check_churn(previous, previous[3:]))
    redated = [dict(e, date="2025-02-01") if i < 6 else e for i, e in enumerate(previous)]
    assert any("re-dated" in e for e in validate.check_churn(previous, redated))


def test_rule16_observation_runs_are_ordered_known_and_disjoint():
    run = {"source": "openrouter", "provider": "openrouter", "api_id": "acme/acme-1",
           "model_id": "acme-1", "first_observed": "2026-10-01", "last_observed": "2026-10-03",
           "source_url": "https://openrouter.ai/api/v1/models"}
    later = dict(run, first_observed="2026-10-05", last_observed="2026-10-05")
    tables = _tables()
    tables["availability_observations"] = [run, later]
    assert _errors(tables) == []
    for bad, needle in ((dict(later, first_observed="2026-10-03"), "overlap"),
                        (dict(later, model_id="acme-9"), "unknown model"),
                        (dict(later, last_observed="2026-10-04"), "bad bounds")):
        tables["availability_observations"] = [run, bad]
        assert any(needle in e for e in _errors(tables)), needle


def test_rule17_research_mentions_are_unique_and_typed():
    row = {"model_id": "acme-1", "family": "Acme 1", "arxiv_id": "2501.01234", "version": "v2",
           "submitted": "2025-01-09", "matched_text": "Acme-1", "match_type": "model",
           "source": "abstract"}
    family = dict(row, model_id="", match_type="family")
    tables = _tables()
    tables["research_mentions"] = [row, family]
    assert _errors(tables) == []
    for bad, needle in (([row, row], "duplicated"), ([dict(row, model_id="acme-9")], "unknown model"),
                        ([dict(family, match_type="model")], "family row"),
                        ([dict(row, version="2")], "vN version")):
        tables["research_mentions"] = bad
        assert any(needle in e for e in _errors(tables)), needle


def test_rule23_model_id_is_ascii():
    tables = _tables(models=[_model(model_id="acme\u20111")], events=[])
    assert any(e.startswith("rule23") for e in _errors(tables))
    assert not any(e.startswith("rule23") for e in _errors(_tables()))
