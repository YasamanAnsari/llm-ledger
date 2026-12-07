// Self-check for the site's data logic: node site/check.mjs
import assert from 'node:assert/strict';
import {marketPayload, parseCsv} from './build.mjs';
import {NO_COUNTRY, createLedger, marketOn, perMillion} from './ledger-engine.mjs';
import {ARENA_METRIC, COUNTRIES, accessGroup, ageBins, annotateGroups, arenaBest, annualCounts, blendedPrice, budgetBest, capabilityFrontier, cheapestPrices, downloadsByCohort, eciScores,
  builtAndUsed, categoryMix, categoryShares, frontierLag, gapBins, mentionBins, opennessTier, priceScoreFrontier, priceToScore, renderBarColumns, renderFrontier, renderGap, renderLines, renderShareArea, retirementFates, sampleDays, scatterPoints, tokenShareByAge,
  vendorShares, yearlyMedians} from './charts.mjs';
import {existsSync, readFileSync} from 'node:fs';

assert.deepEqual(parseCsv('a,b\n1,"x, ""y"""\r\n2,\n'), [{a: '1', b: 'x, "y"'}, {a: '2', b: ''}]);
assert.throws(() => parseCsv('a,b\n1\n'), /field/);

const models = [
  {model_id: 'o1', access_type: 'open_weights', anticipation_days: '0', first_public_availability_date: '2025-01-10', canonical_name: 'O1'},
  {model_id: 'o2', access_type: 'open_weights', anticipation_days: '40', first_public_availability_date: '2025-03-01', canonical_name: 'O2'},
  {model_id: 'a1', access_type: 'api_only', anticipation_days: '-2', first_public_availability_date: '2025-02-01', canonical_name: 'A1'},
  {model_id: 'a2', access_type: 'api_only', anticipation_days: '', first_public_availability_date: '2025-05-01', canonical_name: 'A2'},
  {model_id: 'a3', access_type: 'api_only', anticipation_days: '', first_public_availability_date: '', canonical_name: 'A3'},
];

annotateGroups(models, [{org_id: 'us-lab', country: 'US'}], []);
assert.deepEqual(models.map(m => m.access_group), ['open_weights', 'open_weights', 'api_only', 'api_only', 'api_only']);
assert.deepEqual(models.map(m => m.country_group), ['other', 'other', 'other', 'other', 'other']);
const olmo = {access_type: 'open_weights', license_family: 'osi_approved', training_data_released: 'true', training_code_released: 'true'};
assert.equal(accessGroup(olmo), 'fully_open');
assert.equal(accessGroup({...olmo, training_data_released: 'partial'}), 'open_weights');
assert.equal(accessGroup({...olmo, license_family: 'open_weights_restricted'}), 'open_weights');
assert.deepEqual([olmo, {...olmo, training_code_released: ''}, {...olmo, license_family: 'open_weights_restricted'}, {...olmo, license_family: ''}].map(opennessTier),
  ['fully_open', 'open_license', 'restricted', 'unknown']);
const rows = [{model_id: 'x', developer_org_id: 'us-lab', access_type: 'api_only', first_public_availability_date: '2025-02-01'}];
const keyed = [{model_id: 'x'}, {model_id: 'not-in-ledger'}];
annotateGroups(rows, [{org_id: 'us-lab', country: 'US'}], keyed);
assert.deepEqual(keyed, [{model_id: 'x', access_group: 'api_only', country_group: 'US'}, {model_id: 'not-in-ledger'}]);
assert.deepEqual(annualCounts(models, m => m.access_group), {2025: {open_weights: 2, api_only: 2}});

const gaps = gapBins(models);
assert.equal(gaps.open_weights.n, 2);
assert.equal(gaps.open_weights.later, 1);
assert.deepEqual(gaps.open_weights.counts, [0, 1, 0, 0, 1, 0, 0]);
assert.deepEqual(gaps.api_only.counts, [1, 0, 0, 0, 0, 0, 0]);
assert.equal(gaps.open_weights.median, 20);
assert.ok(!renderGap(gaps).includes('Fully open'), 'a group with no dated models gets no column');
const firstMentions = mentionBins(['5', '200', '', '-3', '9'].map((days_to_first_mention, i) =>
  ({access_group: i < 3 ? 'open_weights' : 'api_only', days_to_first_mention})));
assert.deepEqual([firstMentions.open_weights.n, firstMentions.open_weights.median, firstMentions.api_only.median], [2, 102.5, 3]);
assert.deepEqual(firstMentions.api_only.counts, [1, 0, 0, 1, 0, 0, 0]);

const events = [
  {model_id: 'a1', event_type: 'retired', platform: '', date: '2026-01-01'},
  {model_id: 'a2', event_type: 'retired', platform: '', date: '2027-01-01'},
  {model_id: 'a3', event_type: 'retired', platform: 'azure', date: '2026-01-01'},
  {model_id: 'o1', event_type: 'api_ga', platform: '', date: '2025-01-10'},
];
const fates = retirementFates(models, events, '2026-06-01');
assert.deepEqual(fates.api_only.counts, {retired: 1, scheduled: 1, host_only: 1, none: 0});
assert.deepEqual(fates.open_weights.counts, {retired: 0, scheduled: 0, host_only: 0, none: 2});

const attributes = [{model_id: 'o1', price_output: '0'}, {model_id: 'o2', price_output: '2'}, {model_id: 'a1', price_output: '10'}, {model_id: 'a3', price_output: '5'}];
const {points, zero} = scatterPoints(models, attributes, 'price_output');
assert.equal(zero, 1);
assert.deepEqual(points.map(p => p.id), ['o2', 'a1']);

const medians = yearlyMedians([1, 2, 3, 10].map((value, i) => ({access: 'api_only', date: `2025-0${i + 1}-01`, value})));
assert.deepEqual(medians, [{access: 'api_only', year: '2025', n: 4, median: 2.5}]);
assert.deepEqual(yearlyMedians([{access: 'api_only', date: '2025-01-01', value: 1}]), []);

const scored = [['o1', 'open_weights', '2025-01-10', '120'], ['o2', 'open_weights', '2025-03-01', '110'],
  ['o3', 'open_weights', '2025-06-01', '140'], ['a1', 'api_only', '2024-12-01', '130'],
  ['a2', 'api_only', '2025-02-01', '145'], ['a3', 'api_only', '', '160']]
  .map(([model_id, access_group, first_public_availability_date, eci]) =>
    ({model_id, access_group, first_public_availability_date, eci, canonical_name: model_id}));
const frontier = capabilityFrontier(scored);
assert.deepEqual(frontier.open_weights.map(s => s.id), ['o1', 'o3']);
assert.deepEqual(frontier.api_only.map(s => s.id), ['a1', 'a2']);
const lag = frontierLag(frontier.open_weights, frontier.api_only);
assert.deepEqual([lag.best.id, lag.first.id, lag.days], ['o3', 'a2', 120]);
const unmatched = capabilityFrontier(scored.slice(0, 4));
assert.equal(frontierLag(unmatched.open_weights, unmatched.api_only), null);
assert.deepEqual(frontier.fully_open, []);
assert.match(renderFrontier(frontier, '2025-01-01', '2025-12-31'), /data-model="a1"/);
const boards = arenaBest([['u1', 'US', '2025-02-01', 1300], ['u2', 'US', '2025-02-01', 1350], ['c1', 'CN', '2025-02-01', 1320],
  ['u1', 'US', '2025-01-01', 1290], ['x', 'other', '2025-01-01', 1400]].map(([id, country, date, value]) => ({id, country, date, value})),
COUNTRIES.slice(0, 2), r => r.country);
assert.deepEqual(boards.US.map(r => [r.date, r.id]), [['2025-01-01', 'u1'], ['2025-02-01', 'u2']]);
assert.deepEqual(boards.CN.map(r => r.id), ['c1']);
assert.match(renderFrontier(boards, '2025-01-01', '2025-03-01', COUNTRIES.slice(0, 2), 'developer country', ARENA_METRIC), /Arena rating/);

const observed = {
  availability: [
    {source: 'openrouter', provider: 'openrouter', api_id: 'acme/a1', model_id: 'a1', first_observed: '2026-10-01', last_observed: '2026-10-05', source_url: 'https://openrouter.ai/api/v1/models'},
    {source: 'models_dev', provider: 'x', api_id: 'unmapped', model_id: '', first_observed: '2026-10-01', last_observed: '2026-10-05', source_url: 'https://models.dev/api.json'},
  ],
  price: [
    {source: 'openrouter', provider: 'openrouter', api_id: 'acme/a1', price_input: '0.0000025', price_output: '0.00001', price_cached: '', unit: 'per_token', first_observed: '2026-10-01', last_observed: '2026-10-02'},
    {source: 'openrouter', provider: 'openrouter', api_id: 'acme/a1', price_input: '-1', price_output: '0.000012', price_cached: '', unit: 'per_token', first_observed: '2026-10-03', last_observed: '2026-10-05'},
  ],
  capability: [],
};
const payload = marketPayload(models, observed);
assert.deepEqual(Object.keys(payload.models), ['a1']);
assert.deepEqual([payload.first, payload.last], ['2026-10-01', '2026-10-05']);
const [early] = marketOn(payload, '2026-10-02');
assert.deepEqual(early.price, {input: 2.5, output: 10, cached: null});
assert.equal(early.cap, null);
assert.deepEqual(marketOn(payload, '2026-10-04')[0].price, {input: null, output: 12, cached: null});
assert.deepEqual(marketOn(payload, '2026-10-06'), []);
assert.equal(perMillion('2', 'per_1m_tokens'), 2);

const explorer = createLedger({
  organizations: [{org_id: 'us-lab', country: 'US'}, {org_id: 'cn-lab', country: 'CN'}, {org_id: 'no-hq', country: ''}],
  models: ['us-lab', 'cn-lab', 'no-hq'].map(org => ({model_id: `${org}-m`, canonical_name: org, family: '', developer_org_id: org,
    access_type: 'open_weights', first_public_availability_date: '2025-01-01', first_availability_via: '', first_availability_confidence: ''})),
  events: [], claims: [], crosswalk: [], attributes: [],
});
assert.deepEqual(explorer.query({country: 'CN'}).map(r => r.model.model_id), ['cn-lab-m']);
assert.deepEqual(explorer.query({country: NO_COUNTRY}).map(r => r.model.model_id), ['no-hq-m']);
assert.equal(explorer.query({}).length, 3);

assert.equal(blendedPrice({price_input: '0.000003', price_output: '0.000015', unit: 'per_token'}), 6);
assert.equal(blendedPrice({price_input: '0', price_output: '0.000015', unit: 'per_token'}), null);
assert.deepEqual(sampleDays('2023-10-06', '2024-01-15'), ['2023-10-01', '2023-11-01', '2023-12-01', '2024-01-01', '2024-01-15']);
assert.deepEqual(sampleDays('2023-10-01', '2023-12-01'), ['2023-10-01', '2023-11-01', '2023-12-01']);
const priceRun = (source, model_id, input, output, first_observed, last_observed) =>
  ({source, model_id, price_input: input, price_output: output, unit: 'per_1m_tokens', first_observed, last_observed});
const cheapestByDay = cheapestPrices([
  priceRun('litellm_git', 'o1', '4', '8', '2025-01-01', '2025-02-15'), priceRun('litellm_git', 'o1', '2', '4', '2025-02-01', '2025-03-01'),
  priceRun('openrouter', 'o1', '0.1', '0.1', '2025-01-01', '2025-03-01'), priceRun('litellm_git', 'a1', '8', '8', '2025-01-01', '2025-03-01'),
  priceRun('litellm_git', 'a2', '1', '1', '2025-02-01', '2025-03-01'), priceRun('litellm_git', '', '1', '1', '2025-01-01', '2025-03-01'),
], ['2025-01-01', '2025-02-01']);
assert.deepEqual([...cheapestByDay].map(([d, m]) => [d, [...m]]), [['2025-01-01', [['o1', 5], ['a1', 8]]], ['2025-02-01', [['o1', 2.5], ['a1', 8], ['a2', 1]]]]);
const eci = eciScores([['o1', 'open_weights', '130'], ['a1', 'api_only', '150'], ['a2', 'api_only', '120'], ['a2', 'api_only', '135'], ['x', 'consumer_only', '170']]
  .map(([model_id, access_group, value]) => ({model_id, access_group, eci: value, canonical_name: model_id})));
assert.deepEqual([...eci.values()].map(s => [s.id, s.group, s.eci]), [['o1', 'open', 130], ['a1', 'api_only', 150], ['a2', 'api_only', 135]]);
assert.deepEqual(priceToScore(cheapestByDay, eci, [130]).map(r => [r.date, r.group, r.model_id, r.price]),
  [['2025-01-01', 'open', 'o1', 5], ['2025-01-01', 'api_only', 'a1', 8], ['2025-02-01', 'open', 'o1', 2.5], ['2025-02-01', 'api_only', 'a2', 1]]);
assert.deepEqual(priceScoreFrontier(cheapestByDay, eci, ['2025-02-01']).map(r => r.model_id), ['a2', 'a1']);
assert.deepEqual(budgetBest(cheapestByDay, eci, 3).map(r => [r.date, r.series, r.model_id]),
  [['2025-01-01', 'overall', 'a1'], ['2025-02-01', 'overall', 'a1'], ['2025-02-01', 'under_budget', 'a2']]);
const cohortModels = [['o1', '2022-06-01'], ['o2', '2025-03-01'], ['o3', '']].map(([model_id, first_public_availability_date]) => ({model_id, first_public_availability_date}));
const hubRun = (model_id, downloads_30d, first_observed, last_observed, source = 'hub_stats') => ({source, model_id, downloads_30d, first_observed, last_observed});
assert.deepEqual(downloadsByCohort([hubRun('o1', '100', '2025-01-06', '2025-01-13'), hubRun('o2', '7', '2025-01-13', '2025-01-13'),
  hubRun('o3', '9', '2025-01-06', '2025-01-06'), hubRun('o2', '', '2025-01-06', '2025-01-06'), hubRun('o2', '50', '2025-01-06', '2025-01-06', 'modelscope')], cohortModels),
[{date: '2025-01-06', cohort: '2022 or earlier', downloads_30d: 100, repos: 1}, {date: '2025-01-13', cohort: '2022 or earlier', downloads_30d: 100, repos: 1},
  {date: '2025-01-13', cohort: '2025', downloads_30d: 7, repos: 1}]);
const usageRow = (date, model_permaslug, model_id, total_tokens, day_total_tokens) => ({date, model_permaslug, model_id, total_tokens, day_total_tokens});
assert.deepEqual(tokenShareByAge([usageRow('2025-04-01', 'a/o2', 'o2', '60', '100'), usageRow('2025-04-01', 'a/o1', 'o1', '30', '100'),
  usageRow('2025-04-01', 'other', '', '10', '100'), usageRow('2025-04-02', 'b/x', '', '50', '100'), usageRow('2025-04-02', 'other', '', '50', '100'),
  usageRow('2025-04-30', 'other', '', '0', '0'), usageRow('2025-05-01', 'other', '', '9', '9')], cohortModels)
  .map(r => [r.age, r.share]), [['other', 0.3], ['over_1y', 0.15], ['under_3m', 0.3], ['unknown', 0.25]]);
const weekRow = (week_start, category, model_permaslug, model_id, total_tokens, rank) =>
  ({week_start, category, model_permaslug, model_id, total_tokens, rank, week_total_tokens: '100', as_of: '2025-04-14T03:00:00Z'});
const weekly = categoryShares([weekRow('2025-04-07', 'legal', 'a/o1', 'o1', '60', '1'), weekRow('2025-04-07', 'legal', 'b/x', '', '30', '2'),
  weekRow('2025-04-07', 'legal', 'other', '', '10', ''), weekRow('2025-04-14', 'legal', 'a/o2', 'o2', '100', '1')],
  cohortModels.map(m => ({...m, access_group: 'open_weights', canonical_name: m.model_id.toUpperCase()})));
assert.deepEqual(weekly.map(r => [r.week_start, r.group, r.share, r.leader]),
  [['2025-04-07', 'open', 0.6, 'O1'], ['2025-04-07', 'api_only', 0, 'O1'], ['2025-04-07', 'unknown', 0.3, 'O1'], ['2025-04-07', 'other', 0.1, 'O1']],
  'the week still in progress on the as_of day is skipped');
const mixRows = [weekRow('2025-04-07', 'legal', 'other', '', '100', ''), {...weekRow('2025-04-07', 'trivia', 'other', '', '300', ''), week_total_tokens: '300'}];
assert.deepEqual(categoryMix(mixRows).map(r => [r.category, r.share]), [['legal', 0.25], ['trivia', 0.75]]);
assert.throws(() => categoryMix([...mixRows, weekRow('2025-03-31', 'legal', 'other', '', '100', '')]), /2025-03-31 has no trivia/);
assert.match(renderShareArea([{x: Date.UTC(2025, 4, 19), values: {a: 1}}, {x: Date.UTC(2025, 9, 6), values: {a: 1}}], [{key: 'a', label: 'A', color: '#000'}], 'L'),
  />Jul 2025<\/text>.*>Oct 2025</, 'a span under two years is marked by quarter');
const aged = ageBins([['open_weights', '-4'], ['open_weights', '90'], ['open_weights', '400'], ['api_only', '']]
  .map(([access_group, days]) => ({access_group, technical_obsolete_age_days: days})), 'technical_obsolete_age_days');
assert.deepEqual([aged.open_weights.counts, aged.open_weights.median, aged.api_only.n], [[1, 1, 0, 0, 1, 0], 90, 0]);
const drawn = renderLines([{label: 'A', color: '#000', points: [{x: 1, y: 10, id: 'o1', title: 't'}, {x: 2, y: 1000, title: 'u'}]}, {label: 'B', color: '#111', points: []}],
  {x: {type: 'linear', step: 1, format: String}, y: {type: 'log', format: String}, label: 'L', step: true});
assert.match(drawn, /data-model="o1"/);
assert.match(drawn, /d="M[\d.]+,[\d.]+H[\d.]+V[\d.]+"/);
assert.ok(!drawn.includes('>B<'), 'a series with no points gets no legend entry');

const diffusion = (subject, value, period = 'Q2 2026', period_end = '2026-06-30') => ({source: 'microsoft_ai_diffusion', metric: 'AI Diffusion', subject, period, period_end, value});
const labs = [{org_id: 'us-lab', country: 'US', short_name: 'US Lab'}, {org_id: 'cz-lab', country: 'CZ'}, {org_id: 'hk-lab', country: 'HK'}, {org_id: 'nowhere', country: ''}];
const built = builtAndUsed(['us-lab', 'us-lab', 'cz-lab', 'hk-lab', 'nowhere'].map(developer_org_id => ({developer_org_id})), labs,
  [diffusion('Czech Republic', '30.5'), diffusion('United States', '33'), diffusion('Norway', '50'), diffusion('United States', '99', 'Q1 2026', '2026-03-31')]);
assert.deepEqual(built.map(r => [r.economy, r.country, r.models, r.models_pct, r.ai_users_pct, r.rank]),
  [['Norway', '', 0, 0, 50, 1], ['United States', 'US', 2, 40, 33, 2], ['Czech Republic', 'CZ', 1, 20, 30.5, 3], ['Hong Kong SAR China', 'HK', 1, 20, '', '']],
  'the latest period only; Microsoft\'s spelling of an economy still joins; a country Microsoft omits keeps a blank share');
const tokenShare = (metric, subject, developer_org_id, value, period_end) => ({source: 'ramp_ai_index', metric, subject, developer_org_id, value,
  period: `Week ending ${period_end}`, period_start: period_end.slice(0, 8) + '01', period_end});
const rampRows = [tokenShare('Share of token volume', 'US Lab', 'us-lab', '60', '2025-04-02'), tokenShare('Share of token spend', 'Cursor', '', '5', '2025-04-02'),
  tokenShare('Share of token volume', 'US Lab', 'us-lab', '70', '2025-04-03'), {...tokenShare('AI adoption', 'US Lab', 'us-lab', '9', '2025-04-02')}];
const weekUsage = [usageRow('2025-04-01', 'a/o1', 'm1', '30', '100'), usageRow('2025-04-01', 'b/x', '', '20', '100'), usageRow('2025-04-01', 'other', '', '50', '100'),
  usageRow('2025-04-02', 'a/o1', 'm1', '100', '100'), usageRow('2025-04-09', 'a/o1', 'm1', '500', '500')];
assert.deepEqual(vendorShares(weekUsage, [{model_id: 'm1', developer_org_id: 'us-lab'}], labs, rampRows)
  .map(r => [r.period_end, r.vendor, r.openrouter_tokens_pct, r.ramp_token_volume_pct, r.ramp_token_spend_pct]),
[['2025-04-02', 'US Lab', 65, 60, ''], ['2025-04-02', 'Outside the daily top 50', 25, '', ''], ['2025-04-02', 'Not in the ledger', 10, '', ''], ['2025-04-02', 'Cursor', '', '', 5]],
'the week ending 3 April is skipped: the ranking has no row for that day');
assert.throws(() => vendorShares(weekUsage.slice(0, 3), [], labs, rampRows), /covers no week/);
const barColumns = renderBarColumns([{label: 'A & B', values: [50, '']}], [{label: 'One', color: '#000'}, {label: 'Two', color: '#111'}], 'Caption', {first: 'Who'});
assert.match(barColumns, /A &amp; B.*width:100%.*50\.0%.*not listed/);

const dist = new URL('./dist/data/', import.meta.url);
for (const [, file] of readFileSync(new URL('./index.html', import.meta.url), 'utf8').matchAll(/href="\.\/data\/([^"]+)"/g)) {
  assert.ok(existsSync(new URL(file, dist)), `index.html links ./data/${file}, which the build did not write`);
}

console.log('site check: ok');
