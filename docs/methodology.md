# Methodology

## Who gets in

A model is in if it is a **named trained checkpoint from a lab**.
Quant packs (GGUF, GPTQ, AWQ), LoRA adapters, and community merges stay
out unless the thing is famous on its own.

If we keep a derivative, we mark `is_derivative=true` and point at
`base_model_id`.

We care most about LLMs, VLMs, and multimodal models, in this order:

1. Frontier / API labs (OpenAI, Anthropic, Google, Meta, Mistral, xAI,
   Cohere, Amazon)
2. Chinese labs we sweep on purpose: Qwen, DeepSeek, Moonshot, Zhipu,
   Baidu, Tencent, MiniMax, ByteDance, Meituan, Xiaomi, 01.AI, Baichuan,
   iFlytek, StepFun, Shanghai AI Lab, OpenBMB, IEIT, Skywork, RWKV,
   Ant Group
3. Other labs swept by name: Korea (LG AI Research, NAVER, Kakao,
   Upstage, Motif Technologies), Japan (Sakana AI, Preferred Networks,
   rinna), Europe (Aleph Alpha, Kyutai, Swiss AI), Russia (Sber, Yandex),
   the Gulf and India (MBZUAI, Sarvam), China (SenseTime, Kuaishou,
   Xiaohongshu), and US labs outside tier 1 (Apple, Salesforce, ServiceNow,
   Arcee, Prime Intellect, Zyphra, Writer, Inception Labs, Thinking
   Machines, Poolside, Perceptron), plus BigScience
   and TinyLlama for the open-model history, and small releases that
   publish their training data and code (M-A-P's MAP-Neo, ChuXin, INF's
   OpenCoder, Steel-LLM)
4. Other open-weight models (Hugging Face; ModelScope for the Chinese
   labs). The Hub's top 300 `text-generation` repos by downloads, by
   likes and by trending score are read every day; a namespace in them
   that no lab maps to, with a repo that names no base model, is queued
   as `hf_unmapped_namespace` for a person to add or dismiss
5. Older models (GPT-1/2/3, BERT era), usually as leads first

## How we date a row

1. Use the primary source in [sources.md](sources.md).
2. If the page looks undated or edited later, check Wayback.
3. Save the URL we actually opened.
4. Papers: arXiv **v1** date, not a later revision.
5. Weights: the vendor's announcement wins. Hugging Face `createdAt` is
   when the repo was *created*, and labs create repos private and flip
   them public at launch. Across the models where we have both, the repo
   predates the launch in 16 of 20 cases, by up to three weeks. So a Hub
   timestamp alone is `inferred`. Bounds have a direction: repo and
   registry creation times are lower bounds (the release is at or after
   them), a first public crawl is an upper bound (the page was public by
   then). A Hub row becomes `verified` only when the first public Wayback
   capture of the repo lands within two days of it, closing the window
   from above. The lab's twin repo on ModelScope (swept through its
   public search) is another lower bound: it is recorded and can widen
   the spread, but two lower bounds alone stay `inferred`, because both
   repos may have been created privately on the same day (MiniMax M3.1
   Flash: Hub and ModelScope repos 2026-10-17, weights still private on
   2026-10-22). A bound that trails the Hub date by more than two days is
   lag (a late crawl, a mirror made months later) and is only noted; one
   that leads it keeps the row `inferred`, because the weights may have
   been public there first. The Hub row keeps the date either way.
   A capture alone never dates anything, and a capture that predates the
   repo's creation means the repo was deleted and recreated or renamed:
   the capture is discarded and the case queued (`hf_recreated_repo`).
   Only the publisher's own repo dates a release; a copy re-hosted under
   another namespace is a lead (`hf_mirror_repo`).
6. The same holds for vendor model registries: OpenAI's and Anthropic's
   `created` timestamps run 1-16 days ahead of the public launch. They
   corroborate a catalog date; they do not set it. Mistral's `created` is
   the response time and is ignored entirely.
7. Catalogs: a models.dev date is used when the vendor's own provider
   entry states it, or a strict majority of resellers agree. A lone
   reseller yields an `inferred` claim; resellers that disagree with no
   majority yield no date and a `md_no_consensus` review row. A Jan-1
   date is a year placeholder and never becomes the headline date. A
   vendor entry that is a serving alias (`match.VENDOR_ALIAS_KEYS`: the
   vendor repoints the name to newer weights and the entry takes the new
   date) does not vote; resellers date the model and the repoint is an
   `alias_repointed` event.
8. Time zones: dates derived from timestamps are UTC calendar dates;
   dates read from a page are as printed. A launch late in the US day or
   early in the Beijing day can land a day apart across sources; the
   two-day bound window absorbs this.

If the source only gives a month, we store the first of that month and
`precision=month`. We do not invent a day. A catalog that says
"January 1" for a model with no known day is stored at `precision=year`.

## How sure we are

One policy in `pipeline/confidence.py` decides every machine-dated row;
every claim it weighed is kept in `data/core/claims.csv`. A source that
changes its date does not overwrite its earlier claim: the old row is
kept with `superseded_on` = the pull date that saw the change, only the
live row counts as evidence, and `data/generated/reschedules.csv` lists
every such move with its signed size in days. Vendors reschedule
shutdowns; that is a fact about the vendor, and it is recorded rather
than lost.

- `verified`: a curator read a primary source (`verified_by` is a
  person's name, or `llm-ledger` / `llm-ledger-agent` when the project's
  LLM-assisted curation did the reading and a catalog agreed), or `verified_by=llm-ledger`
  on a machine row: two independent machine sources agree within two
  days, or a platform reported its own event (OpenRouter's listing date, Azure's retirement schedule).
- `inferred`: one machine source, or sources that differ by 3-30 days.
- `disputed`: two stated dates disagree by more than 30 days. The
  best-evidenced date stays in `date`; everything else is in `notes`.
  A first-party record (the platform's own retirement table, a
  registry's own listing date) is never disputed by a third party: a
  mirror that differs is a stale or wrong transcription and is only
  noted (`differs:` in `notes`). Two first-party records can still
  dispute each other.
- A machine date that falls *before* a human-verified announcement is
  pre-staging (a repo or model object created ahead of launch) and is
  not loaded at all.

There is no per-model review grade: the event rows carry everything
(`confidence`, `source_type`, `verified_by`), and no event has been signed
by a named person yet. Most models rest on a single source. See
`data/generated/coverage_report.md` for the honest per-lab picture and
`disagreement_report.md` for where catalogs differ.

## How we update

Every day: `make all`. The pullers refresh every snapshot; the loaders
(`reconcile`, `hf_census`, `lifecycle`) re-assess machine-owned rows from
the current claims and never touch a curated row; `build` recomputes
derived columns; `validate` must be green before anything is committed.

Weekly: read `data/staging/review_queue.csv` and
`data/generated/coverage_report.md`; verify the labs with the lowest
verified share first. Settle a queue row by appending a line to
`data/staging/review_decisions.csv` with the row's `kind`, `left_key`,
`right_key`, a decision (`accept`, `reject` or `dismiss`), your name and
the date. The next run applies it (an accepted `fuzzy_match` joins with
method `reviewed`) and never queues that item again.

Monthly: rebuild, append `CHANGELOG.md`, tag `vYYYY.MM`.

### The page-reading agent

Catalogs do not see an announcement until a model is listed. A daily
agent covers the gap: it watches vendor feeds, blog indexes (each new
post link is read as its own page, so a row cites the post, never the
index), changelogs and deprecation tables, and asks an LLM to name the
model, the event and the date, with a quote. Nothing it writes is checked
by a person before it is published, so every row is filtered by rules
instead:

- the quote must be on the page, the date must be plausible for the
  page, and only the maker's own outlet can date the maker's events;
- a new model is created only from a launch event whose quote names it,
  and never for a product, plan or bare family name (ChatGPT Enterprise,
  Claude Platform on AWS, "Claude");
- a row that agrees with the catalog claims already on record replaces
  that machine row as `verified`; a row that disagrees is not written; a
  row with no other source is published as `inferred` with `notes`
  starting `single source`, and a catalog stating the same date later
  makes it `verified`;
- it never touches a slot a person or an earlier row already holds, and
  each row must keep `validate` green on its own;
- a model only the agent has seen is withdrawn, with a `CHANGELOG.md`
  line, if no catalog, Hub repo or vendor API lists it within 60 days;
- spend is capped at $1 a run and $30 a month.

Each refusal gets a reason code (`not_a_model`, `third_party_claim`,
`disagrees_with_record`, `budget`, ...); `data/agent_declined.csv` counts
them per day and `coverage_report.md` shows the last week. Rows the agent
wrote carry `verified_by=llm-ledger-agent`; filter on it to exclude them.

Measured extraction quality: on 15 pages it read between March and
October 2026 (6 launch posts with 13 attested events, and 9 pages that an
earlier version of the agent misread: customer stories, guides, product
and region announcements), 19 of 20 extracted candidates were correct
(95% precision) and all 13 events were found. The one error read
availability on Cohere's managed platform as API availability. The set is
small; the figure is a floor check, not a guarantee, and is re-measured
when the prompt or model changes.

Fixes edit the row. `record_created` / `record_updated` and the
changelog keep history.

## Beyond dated events

Three layers sit beside the events, keyed by the same `model_id`, and
none of them changes an event:

- **Observations** (`data/observations/`) record what a source said on
  which days, as runs of days: provider listings, prices and limits from
  the archived daily catalog pulls, and the Hub commit or API snapshot
  served. A value that changes starts a new run; nothing is averaged.
  Prices before October 2026 come from LiteLLM's git history: the price
  table as it stood at the end of each day since 2023-09-06. A run there
  starts on the day LiteLLM committed the value, which can trail the
  provider's own change by days or weeks (GPT-4o's cut to $2.50 per 1M
  input tokens appears on 2024-11-13). Read it as an upper bound on when
  a price changed, and as one client library's record, not the vendor's.
- **Capability** scores come from Epoch's ECI, Epoch's Benchmarking Hub
  and LMArena's leaderboard history, and are joined only in
  `llm_ledger_capability.csv`, `llm_ledger_benchmarks.csv` and
  `llm_ledger_arena.csv`, never copied into core. Scores and ratings are
  copied unchanged; a name that could mean two ledger models is left out.
- **Research mentions** come from arXiv titles and abstracts (cs.AI,
  cs.CL, cs.CV, cs.LG, stat.ML since 2023), matched against the ledger's
  own spellings of each model with no model reading the text, one row per
  paper version in `data/observations/research_mentions.csv`. Counts are
  a floor: a name needs a version or size, and full text is not read.

`make bundles` exports these with the events they relate to as four
topic bundles; each has a methods page in `docs/bundles/`. Column rules
for all of them are in `docs/schema.md`.

## Name matching

`pipeline/match.py` cleans names, then exact-matches, then fuzzy
matches. Score >= 97 joins. 92-97 waits for a person. Below 92 is no
match. We keep that bar high on purpose.

## Limits

- Hugging Face `createdAt` before March 2022 is a fake backfill. Do
  not treat 2022-03-02 as a weights date.
- Hugging Face `createdAt` in general is a lower bound, not a release
  date (see above). Coverage skews toward open-weight models because the
  Hub is sweepable and vendor blogs are not.
- Wayback first captures lag by months for small repos, so many Hub
  dates stay `inferred` even when they are right.
- No Hub ranking reaches a model with a few dozen likes. A small lab
  enters only when a person adds its namespace to
  `pull_hf.NAMESPACE_TO_ORG`; ChuXin (16 likes) and Steel-LLM (5 likes)
  came in that way.
- ModelScope is swept for the Chinese labs' namespaces only; a Hub
  model whose lab has no ModelScope presence gets no twin and stays
  `inferred` until a capture or a curated source dates it.
- `region=global` unless a source says otherwise.
