# Sources

We save facts and URLs. We do not copy article text except a short
quote when we need evidence.

## Tier 1: scripts

Snapshots go under `data/raw/{source}/{date}/`. We commit a manifest
(URL + sha256), not the dump. The Terms column records the license or
terms each source is used under; from sources without an open license
we keep only facts (identifiers, timestamps) and the URL they came from.

| Source | Endpoint | What we take | Role | Terms |
|---|---|---|---|---|
| models.dev | `https://models.dev/api.json` | release date, open-weights flag, context, price, modalities | stated date; attributes | MIT ([sst/models.dev](https://github.com/sst/models.dev)) |
| OpenRouter | `https://openrouter.ai/api/v1/models` | listing date (`created`), expiration | first-party for `platform_availability` on OpenRouter | OpenRouter API terms; we keep ids and timestamps, not listings |
| OpenAI / Anthropic / Google | vendor `/models` APIs | `created` (registry timestamp), `shutdown_date`, ids | `created` is a bound; `shutdown_date` is first-party `retired` (need keys) | each vendor's API terms, under our own keys; ids and timestamps only |
| Mistral | `https://api.mistral.ai/v1/models` | `deprecation`, `aliases`, ids | `created` is the response time and is ignored; `deprecation` is first-party `retired`; `aliases` that span several ledger rows become `vendor_alias_group` review leads (needs key) | Mistral API terms, under our own key; ids and dates only |
| Hugging Face Hub | `huggingface_hub`: each tracked lab's namespace, and the top 300 `text-generation` repos by downloads, likes and trending score | `createdAt`, license, tags | bound for `weights_released` | Hub API under the Hugging Face terms of service; repo metadata only, no files |
| Internet Archive | `archive.org/wayback/available` | first public capture of the repo page | bound that corroborates `createdAt` | Wayback Availability API; we keep the capture timestamp and URL |
| Azure Foundry | model retirement schedule page | version dates, retirement dates | first-party `retired` on `azure` | CC BY 4.0 ([MicrosoftDocs/azure-ai-docs](https://github.com/MicrosoftDocs/azure-ai-docs)) |
| Amazon Bedrock | model lifecycle page | EOL dates | first-party `retired` on `bedrock` | AWS documentation site terms; we keep the dates and the page URL, not the page |
| LiteLLM | `model_prices_and_context_window.json` | `deprecation_date` | corroborates retirements | MIT ([BerriAI/litellm](https://github.com/BerriAI/litellm), outside `enterprise/`) |
| LiteLLM history | the same file at each day's last first-parent commit on `main`, 2023-09-06 to 2026-10-02 (`pull_litellm_history.py`, a blobless clone) | prices and limits as written that day | `litellm_git` price and capability observations; a commit date is when LiteLLM recorded a price, so it bounds the provider's change from above | MIT, as above; the manifest URL is the raw file pinned to the commit |
| hub-stats | `cfahlgren1/hub-stats` `models.parquet` on the Hugging Face Hub, the first upload of each ISO week since 2024-07-29, read at its pinned revision (`pull_hub_stats.py`) | `downloads` (the Hub's rolling 30-day count) and `downloadsAllTime` for the crosswalk's Hub repos; `baseModels` (relation and base repos) of every Hub repo in the newest week | `download_observations.csv`, source `hub_stats`; a week with no upload has no row. `hub_descendants.csv` counts, never one row per derivative | Apache-2.0 |
| OpenRouter Data API | `GET /api/v1/datasets/rankings-daily` since 2025-01-01, overall and once per use-case `category` (`pull_openrouter_rankings.py`, needs `OPENROUTER_API_KEY`) | each day's 50 public models with the most tokens plus an `other` row; per category the same by ISO week from a sampled, upsampled dataset (estimates); `meta.as_of` | `usage_observations.csv`, `usage_category_observations.csv`; permaslugs resolve through the `canonical_slug` of archived `/models` listings | CC BY 4.0: "Source: OpenRouter (openrouter.ai/rankings), as of <as_of>. Licensed under CC BY 4.0." We publish the rows in the dataset and do not re-serve them as an API |
| Microsoft AI Diffusion | every `data/AI_Diffusion_*.csv` of [microsoft/ai-diffusion-report](https://github.com/microsoft/ai-diffusion-report), listed through the GitHub contents API (`pull_adoption.py`, `make adoption`); the files are Mac Roman | each economy's AI User Share by half-year or quarter | `adoption_observations.csv`, source `microsoft_ai_diffusion`; the site's built-versus-used figure | MIT; cite Misra et al. (2025), arXiv 2511.02781 |
| Ramp AI Index | the two summary tables in the HTML of `https://ramp.com/data/ai-index` (`pull_adoption.py`) | the latest period and one earlier period of: AI adoption among US businesses on Ramp (overall, by vendor, sector, size), AI spend per employee, and each vendor's share of token volume and token spending | `adoption_observations.csv`, source `ramp_ai_index`; history accrues only from the periods a run saw | Ramp: "Anyone is free to use publicly available Ramp data, like the Ramp AI Index, in reports, presentations, and articles. Just represent it accurately and cite Ramp as the source." ([ramp.com/data-partnerships](https://ramp.com/data-partnerships)). We keep the stated figures and the page URL; they are not relicensed under CC BY 4.0, and syndicating Ramp's data is a partner arrangement with Ramp |
| Epoch AI | `https://epoch.ai/data/all_ai_models.csv` | publication date; scale columns | `announced` claim; enrichment join | CC BY 4.0, credited in the README and in `llm_ledger_enriched.csv` |
| Epoch AI ECI | `https://epoch.ai/data/eci_scores.csv` (`pull_capability.py`) | ECI score and interval, Epoch's release date, accessibility group | `llm_ledger_capability.csv` only, never core | CC BY 4.0, credited in the README. Artificial Analysis is not used: its terms allow personal, noncommercial use only and forbid redistribution |
| Epoch AI Benchmarking Hub | `https://epoch.ai/data/benchmark_data.zip` (`pull_capability.py`) | per-benchmark results by evaluated model version; the score column each benchmark declares | `llm_ledger_benchmarks.csv` only, never core; rows Epoch sourced from Artificial Analysis are dropped | CC BY 4.0, credited in the README |
| LMArena | `lmarena-ai/leaderboard-dataset` on the Hugging Face Hub, pinned to the dataset revision (`pull_capability.py`) | overall-category rating, interval, votes and rank per arena (text, text with style control, webdev, vision) and leaderboard date | `llm_ledger_arena.csv` only, never core | CC BY 4.0 (the pull checks the dataset card's license before downloading), credited in the README |
| ModelScope | `PUT https://modelscope.cn/api/v1/dolphin/models` (public search, `organizations` criterion) | `CreatedTime`, license, task, `Downloads` (cumulative, into `download_observations.csv` for repos with a Hub twin) for the Chinese labs' repos | second lower bound beside the Hub `createdAt`; never verifies a release without a stated date or a Wayback capture (no token) | ModelScope site terms; public search API, repo metadata only |
| arXiv | export API | paper v1 date, title | lookup tool for `paper_published`; the daily sweep (`pull_arxiv.py`, no argument) searches titles of families with no paper, 40 a day at one request per 3 s, and queues `paper_lead` rows | descriptive metadata is CC0 1.0 (arXiv API terms of use) |
| arXiv OAI-PMH | `https://oaipmh.arxiv.org/oai`, `arXivRaw`, sets cs.AI, cs.CL, cs.CV, cs.LG, stat.ML (`pull_research_mentions.py`) | latest version's title, abstract and date | `research_mentions.csv` (models and families named); never an event | metadata CC0 1.0; one request per 3 s, honouring `Retry-After` |
| OpenAlex | `https://api.openalex.org/works`, filtered by arXiv DOI `10.48550/arxiv.<id>`, 50 per request (`pull_citations.py`, `make citations`) | work id, `cited_by_count`, `counts_by_year` for each model's arXiv paper | `citation_observations.csv`; `openalex` crosswalk rows (not identities) | CC0; keyless use within the free daily budget |
| Semantic Scholar | Graph API `POST /paper/batch` with `ARXIV:<id>`, 500 per request (`pull_citations.py`) | `paperId`, `citationCount` | `citation_observations.csv`; `semantic_scholar` crosswalk rows (not identities) | API license: ids and counts only, attributed "Semantic Scholar"; the keyless pool is shared, so 429s are retried with backoff |

Pullers with no key just skip. No fake rows. Every machine claim a row
rests on is kept in `data/core/claims.csv`.

## Tier 2: primary pages

Vendor blogs, changelogs (often better than blogs), deprecation pages
(best for shutdowns), model cards, GitHub tags, pricing pages.

## Tier 3: leads only

Community timelines (NHLOCAL/AiTimeline, Physics-Lee), Wikipedia,
HF collections, host catalogs. These go to
`data/staging/review_queue.csv`. They are not truth until tier 2
confirms them.

## Tier 4: archives

Wayback first capture (automated for Hub repos, manual elsewhere), arXiv
v1 vs later versions, first HN / r/LocalLLaMA posts, vendor posts on X.

## Tier 5: papers

Appendix calendars. `source_type=published_paper`.

## Which source for which event

| Event | First try | Fallback |
|---|---|---|
| `announced` | vendor blog | Wayback, vendor post |
| `paper_published` | arXiv v1 | proceedings |
| `system_card` | vendor site (Anthropic's system-card index states a month per card) | Wayback. Google DeepMind's model-card index shows only "Updated" dates, which bound the card from above and do not date it |
| `api_preview` / `api_ga` | vendor changelog | models.dev, corroborated by the vendor API `created` |
| `weights_released` | vendor announcement | models.dev open-weights date; HF `createdAt` corroborated by Wayback |
| `consumer_rollout` / `free_tier` | vendor blog | Wikipedia, then check |
| `platform_availability` | platform's own listing (OpenRouter `created`) | Azure / AWS / GCP changelog |
| `price_changed` | pricing page + Wayback | news |
| `deprecation_announced` / `retired` | deprecation page | vendor `shutdown_date`, Azure / Bedrock schedules, LiteLLM, OpenRouter expiration |
| attributes | vendor docs | models.dev |

## Quirks

- HF `createdAt` = 2022-03-02 is a backfill. Never a weights date.
- HF `createdAt` in general precedes the public launch (repos are created
  private). It is a bound: it corroborates, it does not date.
- OpenAI and Anthropic `created` timestamps precede the launch by 1-16
  days for the same reason. Same treatment.
- OpenRouter `created` is when *they* listed the model. It is the truth
  about the OpenRouter listing, so it is a verified
  `platform_availability`, and nothing more.
- models.dev `release_date` ending in `-01-01` is a year placeholder;
  stored at `precision=year` and never the headline date.
- models.dev lists one model under many resellers with different dates.
  The vendor's own provider entry wins; else a strict majority; else no
  date is claimed (`md_no_consensus` in the review queue).
- Catalog ids ending in `-latest`, and `deepseek-chat`-style aliases,
  are pointers, not models, and are never loaded.
- Wayback first captures lag by months for small repos.
- Vendor blogs sometimes get a new date later. Check Wayback if it
  looks wrong.
