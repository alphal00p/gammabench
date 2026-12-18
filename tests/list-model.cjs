const assert = require('node:assert/strict');
const L = require('../web/list.js');
const record = (id, extra = {}) => ({id, benchmark: 'generation', case: 'three-loop', metric: 'seconds', unit: 's', scope: 'generate',
  direction: 'lower', contract: 'diagrams', tool: 'gamma', way: 'native', capture: 'timing', repository: 'https://github.com/owner/gamma',
  set: 'set-a', qualified: true, historyQualified: true, contextKnown: true, count: 5, median: 12, min: 11, max: 13,
  context: 'fixed', createdAt: '2026-10-01T12:00:00Z', proposed: false, ...extra});
const a = record('a'), b = record('b', {tool: 'qgraf', median: 18, min: 17, max: 19, context: 'another-tool'});
const pairs = [{baseline: 'a', candidate: 'b', status: 'comparable', ratio: 1.51, reverse: .663, count: 5, reasons: []}];
assert.equal(L.paired(pairs, a, b).ratio, 1.51);
assert.equal(L.paired(pairs, b, a).ratio, .663); // Retained reverse, never 1 / median.
assert.equal(L.paired(pairs, a, a).ratio, 1);
assert.equal(L.paired(pairs,{...a,median:0,min:0,max:0},{...a,median:0,min:0,max:0}).status,'suppressed');
assert.equal(L.readiness([a, b], pairs).kind, 'paired');
const third = record('third', {tool:'third',context:'third-context'});
assert.deepEqual(L.readiness([a,b,third],[...pairs,{...pairs[0],candidate:'third'}]).references.map(r=>r.id),['a']);
for (const changed of [{case: 'four-loop'}, {benchmark: 'other'}, {metric: 'build'}, {unit: 'ms'}, {scope: 'warm'}, {contract: 'count'}, {direction: 'higher'}])
  assert.equal(L.readiness([a, record('b', {...b, ...changed})], pairs).ready, false);
const independent = record('later', {set: 'set-b', createdAt: '2026-10-03T12:00:00Z'});
assert.equal(L.readiness([a, independent], pairs).kind, 'absolute');
assert.equal(L.paired(pairs, a, independent).status, 'independent');
assert.equal(L.readiness([a, {...independent, context: 'changed-cpu'}], pairs).ready, false);
assert.equal(L.readiness([a, {...independent, contextKnown: false}], pairs).ready, false);
assert.equal(L.readiness([a], pairs).ready, false);
assert.equal(L.readiness([a, {...b, qualified: false}], pairs).ready, false);
assert.equal(L.readiness([a, {...b, count: 0}], pairs).ready, false);
const suppressed = [{...pairs[0], status: 'suppressed', ratio: null, reverse: null, reasons: ['Different outputs']}];
assert.equal(L.readiness([a, {...b, context: 'fixed'}], suppressed).ready, false);
assert.equal(L.paired(suppressed, a, b).status, 'suppressed');
assert.match(L.paired(suppressed, a, b).reason, /Different outputs/);
const next = record('next', {createdAt: '2026-10-03T12:00:00Z', commit: 'b'.repeat(40)});
a.commit = 'a'.repeat(40);
assert.deepEqual(L.segments([a, next]).lines, [[a, next]]);
const failed = record('failed', {createdAt: '2026-10-02T12:00:00Z', qualified: false, median: null, min: null, max: null});
assert.equal(L.segments([a, failed, next]).lines.length, 0);
assert.equal(L.segments([a, {...next, context: 'different-input'}]).lines.length, 0);
assert.equal(L.segments([a, next], [{benchmark: 'generation', case: 'three-loop', engine: 'gamma', createdAt: failed.createdAt}]).lines.length, 0);
const runA={...a,history:true,phase:'discovery',runId:10,runAttempt:1};
const runC={...next,history:true,phase:'discovery',runId:12,runAttempt:1};
const missingWorkload={...runA,case:'other',id:'other-case',runId:11};
assert.equal(L.segments([runA,runC],[],[runA,missingWorkload,runC]).lines.length,0);
assert.equal(L.segments([runA,runC],[],[runA,runC]).lines.length,1);
assert.equal(L.segments([a, {...next, createdAt: ''}]).lines.length, 0);
const runnerA = {...a, runnerContext: 'runner-only'}, runnerB = {...next, context: 'cpu-change', runnerContext: 'runner-only'};
assert.deepEqual(L.segments([runnerA, runnerB]).runners, [[runnerA, runnerB]]);
const proposed = record('pr', {createdAt: '2026-10-04T12:00:00Z', proposed: true, pr: 119, baselineCommit: next.commit});
assert.deepEqual(L.segments([a, next, proposed]).proposals, [[next, proposed]]);
assert.equal(L.segments([a, next, {...proposed, context: 'other'}]).proposals.length, 0);
assert.equal(L.segments([a, next, {...proposed, baselineCommit: 'c'.repeat(40)}]).proposals.length, 0);
assert.notEqual(L.implementation(a), L.implementation(b));
assert.equal(L.ordered([proposed, next, a])[0].id, 'a');
const row = {item: {benchmark_id: 'generation', case_id: 'three-loop'}, contexts: [{snapshot_id: 's1', task: 'native', metrics: ['seconds']}]};
assert.deepEqual(L.matchingRecords([record('one', {snapshot: 's1', task: 'native'}), record('two', {snapshot: 's2', task: 'native'}), record('three', {snapshot: 's1', task: 'other'})], row).map(r => r.id), ['one']);
const state = L.decode('?tab=compare&benchmark=generation&case=three-loop&list=' + encodeURIComponent(JSON.stringify({pins: ['a', 'a', 'b'], selected: ['b'], choices: {'capture': 'a'}})), [a, b]);
assert.deepEqual(state.pins, ['a', 'b']);
assert.deepEqual(state.selected, ['b']);
assert.equal(state.view, 'compare');
assert.equal(state.benchmark, 'generation');
assert.equal(state.choices.capture, 'a');
assert.match(L.decode('?list=%7Bbroken', [a]).error, /invalid/);
const unavailable = L.decode('?list=' + encodeURIComponent(JSON.stringify({pins: ['missing']})), [a]);
assert.deepEqual(unavailable.pins, []);
assert.match(unavailable.error, /not substituted/);
assert.equal(L.decode('?tab=history&list=' + encodeURIComponent(JSON.stringify({view: 'compare'})), [a]).view, 'history');
assert.equal(L.format(null, 's'), 'Unavailable');
assert.equal(L.format(0, 's'), '0 s');
const precise = L.hydrate({records: [{median: '0.00017994794660636633', min: null, max: '1e-9', pairedRatio: '1.0000000000000002'}],
  comparisons: [{ratio: '1.0000000000000002', reverse: '0.9999999999999998'}]});
assert.equal(precise.records[0].median, 0.00017994794660636633);
assert.equal(precise.records[0].min, null);
assert.equal(precise.records[0].pairedRatio, 1.0000000000000002);
assert.equal(precise.comparisons[0].reverse, 0.9999999999999998);
const aliases = [{...a,shortId:'a'.repeat(24)}, {...b,shortId:'b'.repeat(24)}];
const preferences = {...state,metrics:{[L.key(a)]:L.measurement(a)},sets:{[L.key(a)+L.measurement(a)]:'set-a'},
  choices:{[L.key(a)+L.measurement(a)+L.implementation(a)]:'a'},references:{[L.key(b)+L.measurement(b)+b.set]:'b'},pinReference:'b',compare:true};
const compact = L.encode(preferences,aliases,[L.key(a)]);
assert(JSON.stringify(compact).length<700);
const restored = L.decode('?tab=compare&list='+encodeURIComponent(JSON.stringify(compact)),[independent,...aliases]);
assert.deepEqual(restored.pins,['a','b']);
assert.deepEqual(restored.selected,['b']);
assert.deepEqual(restored.metrics,preferences.metrics);
assert.deepEqual(restored.choices,preferences.choices);
assert.deepEqual(restored.references,preferences.references);
assert.deepEqual(restored.sets,preferences.sets);
assert.equal(restored.pinReference,'b');
assert.equal(restored.compare,true);
assert.deepEqual(restored.evidence,[L.key(a)]);
assert.match(L.decode('?list='+encodeURIComponent(JSON.stringify({...compact,pins:['missing']})),aliases).error,/not substituted/);

// Sharing display context never merges snapshot/phase identity or implies pairing.
const firstEvidence = {...a,snapshot:'snapshot-a',evidence:{snapshot:'snapshots/a/snapshot.json',suite:'snapshots/a/suite.json'}};
const secondEvidence = {...b,snapshot:'snapshot-a',evidence:{suite:'snapshots/a/suite.json',snapshot:'snapshots/a/snapshot.json'}};
assert.deepEqual(L.evidenceGroups([firstEvidence,secondEvidence]).map(g=>g.length),[2]);
for(const change of [{snapshot:'snapshot-b'},{set:'confirmation'},{scope:'different clock'},{report:'other-report'},
 {evidence:{snapshot:'snapshots/another/snapshot.json'}}])
 assert.equal(L.evidenceGroups([firstEvidence,{...secondEvidence,...change}]).length,2);
assert.deepEqual(L.sharedFields([{count:0,origin:'import',scope:null},{count:0,origin:'import'}],['count','origin','scope']),{count:0,origin:'import'});
assert.equal(L.comparisonKey([a,b],a.id,'paired'),L.comparisonKey([b,a],a.id,'paired'));
assert.notEqual(L.comparisonKey([a,b],a.id,'paired'),L.comparisonKey([a,b],b.id,'paired'));
assert.notEqual(L.comparisonKey([a,b],a.id,'paired'),L.comparisonKey([a],a.id,'paired'));
assert.notEqual(L.comparisonKey([a,b],a.id,'paired'),L.comparisonKey([a,b],a.id,'absolute'));
assert.equal(L.comparisonKey([a,b],a.id,'absolute'),L.comparisonKey([a,b],b.id,'absolute'));
assert.equal(L.observedRange({...a,min:12,max:12}), '');
assert.equal(L.observedRange({...a,qualified:false}), '');
assert.equal(L.observedRange({...a,min:11,max:13}), '11–13 s');
assert.equal(L.metricTitle({metricLabel:'Whole process instructions',unit:'instructions'}),'Whole process instructions');
assert.equal(L.metricTitle({metricLabel:'Generation time',unit:'s'}),'Generation time · s');

// Preview evidence resolution keeps PR-local captures local and points main captures at shared root.
const previewDataset = {
  root: '',
  mainRoot: '../../../../',
  localPrefixes: JSON.stringify(['docs/results/pr-capture/', 'snapshots/measured/pr-snap/']),
};
const previewBase = 'https://alphal00p.github.io/gammabench/previews/pr-123/aaaa/10-1/explore.html';
assert.equal(
  L.resolveEvidence('docs/results/pr-capture/index.html', previewDataset, previewBase),
  'https://alphal00p.github.io/gammabench/previews/pr-123/aaaa/10-1/docs/results/pr-capture/index.html',
);
assert.equal(
  L.resolveEvidence('docs/results/main-capture/index.html', previewDataset, previewBase),
  'https://alphal00p.github.io/gammabench/docs/results/main-capture/index.html',
);
assert.equal(
  L.resolveEvidence('snapshots/measured/pr-snap/snapshot.json', previewDataset, previewBase),
  'https://alphal00p.github.io/gammabench/previews/pr-123/aaaa/10-1/snapshots/measured/pr-snap/snapshot.json',
);
assert.equal(
  L.resolveEvidence('snapshots/measured/main-snap/snapshot.json', previewDataset, previewBase),
  'https://alphal00p.github.io/gammabench/snapshots/measured/main-snap/snapshot.json',
);
assert.equal(L.resolveEvidence('docs/results/../secret', previewDataset, previewBase), '');
assert.equal(L.resolveEvidence('other/file.html', previewDataset, previewBase), '');
// Nested docs/results/index.html inside a preview adjusts both root and mainRoot by ../../.
const nestedDataset = {
  root: '../../',
  mainRoot: '../../../../../../',
  localPrefixes: previewDataset.localPrefixes,
};
const nestedBase = 'https://alphal00p.github.io/gammabench/previews/pr-123/aaaa/10-1/docs/results/index.html';
assert.equal(
  L.resolveEvidence('docs/results/pr-capture/index.html', nestedDataset, nestedBase),
  'https://alphal00p.github.io/gammabench/previews/pr-123/aaaa/10-1/docs/results/pr-capture/index.html',
);
assert.equal(
  L.resolveEvidence('docs/results/main-capture/index.html', nestedDataset, nestedBase),
  'https://alphal00p.github.io/gammabench/docs/results/main-capture/index.html',
);

// Frozen chained indices hydrate exactly like medians and stored ratios; absent fields stay absent.
const chainedModel = L.hydrate({records: [
  {median: '12', min: '11', max: '13', pairedRatio: '0.95', chainIndex: '1.0000000000000002'},
  {median: null, min: null, max: null, pairedRatio: null, chainIndex: null},
  {median: null, min: null, max: null, pairedRatio: null, chainIndex: 'not-a-number'},
  {median: null, min: null, max: null, pairedRatio: null}], comparisons: []});
assert.equal(chainedModel.records[0].chainIndex, 1.0000000000000002);
assert.equal(chainedModel.records[0].pairedRatio, 0.95);
assert.equal(chainedModel.records[1].chainIndex, null);
assert.equal(chainedModel.records[2].chainIndex, null);
assert.equal(Object.hasOwn(chainedModel.records[3], 'chainIndex'), false);

// History URL state: trend, exact history measurement and workload visibility round-trip.
const historyList = {version: 2, pins: [], hidden: ['generation:three-loop', 'generation:three-loop', 'no-separator', 7], only: 'generation:four-loop'};
const historyState = L.decode('?tab=history&trend=raw&historyMetric=generation_seconds&historyMeasurement=' +
  encodeURIComponent('["s","generate","lower","diagrams"]') + '&list=' + encodeURIComponent(JSON.stringify(historyList)), aliases);
assert.equal(historyState.trend, 'raw');
assert.equal(historyState.trendExplicit, true);
assert.equal(historyState.historyMetric, 'generation_seconds');
assert.equal(historyState.historyMeasurement, '["s","generate","lower","diagrams"]');
assert.deepEqual(historyState.hiddenWorkloads, ['generation:three-loop']);
assert.equal(historyState.isolatedWorkload, 'generation:four-loop');
const historyCompact = L.encode(historyState, aliases);
assert.deepEqual(historyCompact.hidden, ['generation:three-loop']);
assert.equal(historyCompact.only, 'generation:four-loop');
const historyRestored = L.decode('?list=' + encodeURIComponent(JSON.stringify(historyCompact)), aliases);
assert.deepEqual(historyRestored.hiddenWorkloads, ['generation:three-loop']);
assert.equal(historyRestored.isolatedWorkload, 'generation:four-loop');
assert.equal(Object.hasOwn(compact, 'hidden'), false); // Default visibility adds nothing to saved links.
assert.equal(Object.hasOwn(compact, 'only'), false);
assert.equal(L.decode('?trend=sideways', [a]).trendExplicit, false);
assert.equal(L.decode('?historyMeasurement=%5B%5D', [a]).historyMeasurement, ''); // A discriminator needs its metric.

// Smart defaults: CI scope opens History/index, previews History/step, everything else Compare.
const families = {'gl-ci': 'gammaloop-ci', 'graphs': 'graphs-diagrams'};
const view = (search, context = {}) => { const s = L.decode(search, [a], context); return [s.view, s.trend, s.viewExplicit]; };
assert.deepEqual(L.smartDefaults({tag: 'gammaloop-ci'}), {view: 'history', trend: 'index'});
assert.deepEqual(L.smartDefaults({isPreview: true}), {view: 'history', trend: 'step'});
assert.deepEqual(view(''), ['compare', 'index', false]);
assert.deepEqual(view('?tag=gammaloop-ci'), ['history', 'index', false]);
assert.deepEqual(view('?tag=graphs-diagrams'), ['compare', 'index', false]);
assert.deepEqual(view('?tag=framework-examples'), ['compare', 'index', false]);
assert.deepEqual(view('?benchmark=gl-ci', {families}), ['history', 'index', false]);
assert.deepEqual(view('?benchmark=graphs', {families}), ['compare', 'index', false]);
assert.deepEqual(view('', {isPreview: true}), ['history', 'step', false]);
assert.deepEqual(view('?tab=compare&tag=gammaloop-ci'), ['compare', 'index', true]);
assert.deepEqual(view('?tab=compare', {isPreview: true}), ['compare', 'step', true]);
assert.deepEqual(view('?tab=history'), ['history', 'index', true]);
assert.deepEqual(view('?tag=gammaloop-ci&list=' + encodeURIComponent(JSON.stringify({view: 'compare'}))), ['compare', 'index', true]);
assert.equal(L.decode('?trend=raw', [a], {isPreview: true}).trend, 'raw');

// Shared CI run axis: retries stay distinct; later workloads leave leading columns empty.
const ci = (id, extra) => record(id, {history: true, phase: 'discovery', variant: 'candidate', comparisonKind: 'revision', runAttempt: 1,
  chainSegment: 'seg-a', ...extra});
const early = [
  ci('w1-100', {runId: 100, createdAt: '2026-10-01T12:00:00Z', chainIndex: 1.1, chainLength: 1, pairedRatio: 1.1}),
  ci('w1-101', {runId: 101, createdAt: '2026-10-02T12:00:00Z', chainIndex: 1.21, chainLength: 2, pairedRatio: 1.1}),
  ci('w1-101b', {runId: 101, runAttempt: 2, createdAt: '2026-10-02T13:00:00Z', chainIndex: 1.2, chainLength: 3, pairedRatio: .99}),
  ci('w1-102', {runId: 102, createdAt: '2026-10-03T12:00:00Z', chainIndex: .9, chainLength: 1, chainSegment: 'seg-b', chainBreak: 'measurement change', pairedRatio: .9})];
const late = [
  ci('w2-101b', {case: 'later', runId: 101, runAttempt: 2, createdAt: '2026-10-02T13:05:00Z', chainIndex: 1.05, chainLength: 1, pairedRatio: 1.05}),
  ci('w2-102', {case: 'later', runId: 102, createdAt: '2026-10-03T12:05:00Z', chainIndex: 1.1, chainLength: 2, pairedRatio: 1.05})];
const gapped = [
  ci('w3-100', {case: 'gapped', runId: 100, createdAt: '2026-10-01T12:00:00Z', chainIndex: 1, chainLength: 1}),
  ci('w3-102', {case: 'gapped', runId: 102, createdAt: '2026-10-03T12:00:00Z', chainIndex: 1.1, chainLength: 2})];
const columns = L.runColumns([...late, ...gapped, ...early]);
assert.deepEqual(columns.map(c => [c.runId, c.runAttempt]), [[100, 1], [101, 1], [101, 2], [102, 1]]);
assert.deepEqual(columns.map(c => c.index), [0, 1, 2, 3]);
const earlySeries = L.seriesPoints(early, columns, 'index');
assert.deepEqual(earlySeries.points.map(p => p.column.index), [0, 1, 2, 3]);
assert.deepEqual(earlySeries.lines.map(([p, q]) => [p.r.id, q.r.id]), [['w1-100', 'w1-101'], ['w1-101', 'w1-101b']]); // Segment change breaks.
assert.deepEqual(earlySeries.starts.map(p => p.r.id), ['w1-100', 'w1-102']);
assert.deepEqual(earlySeries.points.map(p => p.value), [1.1, 1.21, 1.2, .9]); // Frozen values, never recomputed.
const lateSeries = L.seriesPoints(late, columns, 'index');
assert.deepEqual(lateSeries.points.map(p => p.column.index), [2, 3]);
assert.deepEqual(lateSeries.lines.map(([p, q]) => [p.column.index, q.column.index]), [[2, 3]]);
assert.equal(L.seriesPoints(gapped, columns, 'index').lines.length, 0); // No adjacency across runs without a point.
assert.equal(L.seriesPoints([early[0], {...early[1], id: 'duplicate'}, early[1]], columns, 'index').points.length, 1); // Ambiguous run is dropped.
const stepSeries = L.seriesPoints(early, columns, 'step');
assert.deepEqual(stepSeries.points.map(p => p.value), [1.1, 1.1, .99, .9]);
assert.deepEqual(stepSeries.lines.map(([p, q]) => [p.r.id, q.r.id]), [['w1-100', 'w1-101'], ['w1-101', 'w1-101b']]); // Step mode breaks across segment boundaries too.
const rawSeries = L.seriesPoints([early[0], {...early[1], context: 'cpu-change', runnerContext: 'same-runner'}].map(r => ({...r, runnerContext: 'same-runner'})), columns, 'raw');
assert.equal(rawSeries.lines.length, 0);
assert.equal(rawSeries.runners.length, 1);

// Within-commit implementation ratios never enter the accumulated index.
const within = [ci('ltd-100', {case: 'ltd-vs-cff', comparisonKind: 'within-commit', runId: 100, createdAt: '2026-10-01T12:00:00Z', chainIndex: 1.3, pairedRatio: 1.3}),
  ci('ltd-101', {case: 'ltd-vs-cff', comparisonKind: 'within-commit', runId: 101, createdAt: '2026-10-02T12:00:00Z', chainIndex: 1.2, pairedRatio: 1.2})];
assert.equal(L.seriesPoints(within, columns, 'index').points.length, 0);
assert.equal(L.seriesPoints(within, columns, 'index', {withinCommit: true}).points.length, 0);
assert.equal(L.seriesPoints(within, columns, 'step').points.length, 0);
assert.deepEqual(L.seriesPoints(within, columns, 'step', {withinCommit: true}).points.map(p => p.value), [1.3, 1.2]);
assert.equal(L.kindOf({runId: 5}), 'revision');
assert.equal(L.kindOf({}), 'unavailable');
assert.equal(L.workloadKey(early[0]), 'generation:three-loop');

// Selector coverage, stable colors and compare promotion.
const generation = r => ({...r, metric: 'generation_seconds'});
const options = L.overviewMetrics([...early, ...late, ...within].map(generation));
assert.equal(options.length, 1);
assert.equal(options[0].group, 'Generation time');
assert.equal(options[0].label, 'Generation time · 2 chained (+1 within-commit)');
assert.deepEqual(L.metricGroup('warm_runtime_seconds_per_sample.SummedFunctionMap'), {group: 'Evaluator runtime', label: 'SummedFunctionMap', order: 1});
assert.equal(L.metricGroup('evaluator_build_seconds.Iterative').group, 'Evaluator build');
assert.equal(L.metricGroup('generation_peak_ram_bytes').group, 'Peak RAM');
const palette = L.seriesStyles(['b:x', 'a:x', 'c:x', 'a:x']);
assert.deepEqual(palette.get('a:x'), {color: 0, shape: 'circle'});
assert.equal(palette.get('c:x').color, 2);
assert.equal(L.seriesStyles(Array.from({length: 9}, (_, i) => 'w:' + i)).get('w:8').shape, 'diamond');
assert.equal(L.compareRank([a], pairs, true), 0);
assert.equal(L.compareRank([a], pairs, false), 1);
assert.equal(L.compareRank([{...a, qualified: false}], pairs, true), 2);
assert.equal(L.compareRank([], pairs, true), 2);
assert.deepEqual(L.ratioTicks(.7, 1.6), [.75, .8, .9, 1, 1.1, 1.25, 1.5]);
assert(L.ratioTicks(.01, 100).includes(1));

// Topology glyphs: exact shapes for named supergraphs, a loop-order fallback otherwise.
for (const id of ['gl15', 'gl04-q1-squared-explicit-3d', 'gl04-q1-squared-orientation-3d', 'gl16-q7-squared-orientation-3d', 'qcd_2pt_l4', 'phi3_vac_l5', 'qed_4f_l3']) {
  const svg = L.topoGlyph(id);
  assert.match(svg, new RegExp('^<svg class="topo-glyph" data-topo="' + id + '"'));
  assert.match(svg, /width="34" height="20" viewBox="0 0 38 22"/);
  assert.match(svg, /aria-hidden="true"/);
}
assert.notEqual(L.topoGlyph('gl04-q1-squared-explicit-3d'), L.topoGlyph('gl04-q1-squared-orientation-3d'));
assert.match(L.topoGlyph('phi3_vacuum_l5'), /data-topo="phi3_vac_l5"/); // Registered case IDs alias the short keys.
assert.match(L.topoGlyph('qed_4flavor_2pt_l3'), /data-topo="qed_4f_l3"/);
assert.match(L.topoGlyph('qcd_gg_gg_l1'), /data-topo="order-1"/);
assert.match(L.topoGlyph('scalar-3l-corpus-explicit-3d'), /data-topo="order-3"/);
assert.match(L.topoGlyph('qed_ee_6photons_tree'), /data-topo="order-0"/);
assert.match(L.topoGlyph('100000-integers'), /data-topo="default"/);
assert.equal((L.orderGlyph(4).match(/V/g) || []).length, 3); // Four loops: a bubble with three chords.
for (const hostile of ['"><script>alert(1)</script>', '__proto__', 'constructor', null, undefined]) {
  const svg = L.topoGlyph(hostile);
  assert(!svg.includes('<script') && !svg.includes('alert'));
  assert.match(svg, /data-topo="(default|order-\d+)"/);
}
assert.deepEqual(['qcd_2pt_l4', 'phi3_vacuum_l5', 'trees_n14', 'qed_ee_4photons_tree', 'scalar-3l-corpus-projected-4d', 'gl04-q1-squared-explicit-3d', 'gl1-thermal', 'cubic_simple_n10']
  .map(L.loopOrder), [4, 5, 0, 0, 3, null, null, null]);
assert.deepEqual([0, 1, 3, null].map(L.loopOrderLabel), ['Tree', '1-loop', '3-loop', 'Other']);
assert.equal(L.deltaRank(1.002, 'lower'), 'neutral');
assert.equal(L.deltaRank(1.1, 'lower'), 'slower');
assert.equal(L.deltaRank(.9, 'lower'), 'faster');
assert.equal(L.deltaRank(1.1, 'higher'), 'faster');
assert.equal(L.deltaRank(null, 'lower'), '');

// Commit Microscope: frozen paired ratios when B was measured against A, else displayed medians.
const shaA = 'a'.repeat(40), shaB = 'b'.repeat(40), shaC = 'c'.repeat(40);
const mic = (id, extra) => record(id, {history: true, phase: 'discovery', variant: 'candidate', metric: 'generation_seconds', ...extra});
const micA = mic('m-a', {runId: 200, commit: shaA, median: 10, min: 9, max: 11, createdAt: '2026-11-01T00:00:00Z'});
const micB = mic('m-b', {runId: 201, commit: shaB, baselineCommit: shaA, median: 12, min: 11, max: 13, pairedRatio: 1.08, createdAt: '2026-11-02T00:00:00Z'});
const micC = mic('m-c', {runId: 202, commit: shaC, baselineCommit: shaB, median: 9, min: 8, max: 10, pairedRatio: .95, context: 'other-runner', createdAt: '2026-11-03T00:00:00Z'});
const micCols = L.runColumns([micA, micB, micC]);
const [keyA, keyB, keyC] = micCols.map(c => c.key);
assert.deepEqual(L.microscopeDefaults(micCols), [keyB, keyC]); // Previous → latest.
assert.deepEqual(L.microscopeDefaults(micCols.slice(0, 1)), [keyA, keyA]);
assert.deepEqual(L.microscopeDefaults([]), ['', '']);
const micPR = {...micCols[2], key: 'pr', proposed: true};
assert.deepEqual(L.microscopeDefaults([...micCols, micPR], true), [keyC, 'pr']);
assert.deepEqual(L.microscopeDefaults([...micCols, micPR], false), [keyB, keyC]);
const micWorkloads = [{wk: 'generation:three-loop', values: [micA, micB, micC]}];
const paired = L.microscopeRows(micWorkloads, keyA, keyB)[0];
assert.equal(paired.source, 'paired');
assert.equal(paired.ratio, 1.08); // Recorded ratio, never 12 / 10.
assert.equal(Math.round(paired.percent * 1000) / 1000, 8);
const unpairedRow = L.microscopeRows(micWorkloads, keyA, keyC)[0];
assert.equal(unpairedRow.source, 'unpaired');
assert.equal(unpairedRow.ratio, .9);
assert.equal(unpairedRow.sameContext, false);
const reversed = L.microscopeRows(micWorkloads, keyB, keyA)[0];
assert.equal(reversed.source, 'unpaired'); // A was not measured against B; no inverted pairing.
assert.equal(L.microscopeRows(micWorkloads, keyA, keyA)[0].source, 'same');
const missing = L.microscopeRows([{wk: 'x', values: [micA]}], keyA, keyC)[0];
assert.equal(missing.ratio, null);
assert.equal(missing.b, null);
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, {...micA, id: 'dup'}, micB]}], keyA, keyB)[0].a, null); // Ambiguous run dropped.
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, {...micB, qualified: false, pairedRatio: null}]}], keyA, keyB)[0].ratio, null);
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, {...micB, unit: 'ms'}]}], keyA, keyB)[0].ratio, null); // Different measurements.
// Paired rows display B's recorded same-run baseline, never A's independent median beside B's
// paired delta: here A's own run (10 s) looks slower than B (9 s), yet B was 8% slower than its
// same-run baseline at A's commit (8.3 s). The displayed pair must agree with the paired delta.
const micBase = mic('m-b-base', {runId: 201, commit: shaA, variant: 'baseline', median: 8.3, min: 8.2, max: 8.4, snapshot: 'snap-b', createdAt: micB.createdAt});
const micBSlow = {...micB, median: 9, min: 8.9, max: 9.1, snapshot: 'snap-b'};
const opposite = L.microscopeRows([{wk: 'x', values: [micA, micBSlow]}], keyA, keyB, r => r.id === micBSlow.id ? micBase : null)[0];
assert.equal(opposite.source, 'paired');
assert.equal(opposite.ratio, 1.08); // Recorded paired ratio: B slower.
assert.ok(micBSlow.median / micA.median < 1); // A's independent median alone would suggest B faster…
assert.equal(opposite.base, micBase); // …so the displayed A-side value is B's same-run baseline,
assert.ok(opposite.b.median / opposite.base.median > 1); // whose direction agrees with the paired delta.
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, micBSlow]}], keyA, keyB)[0].base, null); // No retained baseline → none invented.
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, micBSlow]}], keyA, keyB, () => ({...micBase, unit: 'ms'}))[0].base, null);
assert.equal(L.microscopeRows([{wk: 'x', values: [micA, micBSlow]}], keyA, keyB, () => ({...micBase, qualified: false}))[0].base, null);
// Unpaired context labels: runnerContext is the context without the host, so equal runner
// contexts mean only the runner changed; differing runner contexts mean a config change.
const micD = mic('m-d', {runId: 203, commit: 'd'.repeat(40), median: 11, min: 10, max: 12, createdAt: '2026-11-04T00:00:00Z'});
const unpairedChange = (aExtra, dExtra) => {
  const left = {...micA, ...aExtra}, right = {...micD, ...dExtra}, cols = L.runColumns([left, right]);
  return L.microscopeRows([{wk: 'x', values: [left, right]}], cols[0].key, cols[1].key)[0];
};
assert.equal(unpairedChange({}, {}).change, ''); // Same context: credible.
assert.equal(unpairedChange({context: 'host-1', runnerContext: 'cfg'}, {context: 'host-2', runnerContext: 'cfg'}).change, 'runner');
assert.equal(unpairedChange({context: 'cfg-1', runnerContext: 'cfg-1'}, {context: 'cfg-2', runnerContext: 'cfg-2'}).change, 'config');
assert.equal(unpairedChange({context: 'c1', runnerContext: ''}, {context: 'c2', runnerContext: 'r'}).change, 'unknown');
assert.equal(unpairedChange({context: 'c1'}, {context: 'c2'}).source, 'unpaired'); // Badge accompanies, never replaces, "unpaired".
const command = L.reproCommand(micCols[0], micCols[1]);
assert.match(command, /^python3 \.github\/scripts\/run_performance\.py /);
assert.match(command, new RegExp('--baseline-commit ' + shaA + ' '));
assert.match(command, new RegExp('--candidate-commit ' + shaB + ' '));
assert.equal(L.reproCommand({commit: 'abc1234'}, micCols[1]), '');
assert.equal(L.reproCommand(micCols[0], {commit: shaB + '; rm -rf /'}), '');

// Loop-order matrix: frozen medians grouped by loop order; ambiguous duplicates never shown.
const lm = (id, caseId, tool, median, extra = {}) => record(id, {case: caseId, tool, toolLabel: tool[0].toUpperCase() + tool.slice(1), wayLabel: 'Native', median, min: median, max: median, ...extra});
const matrix = L.loopMatrix([
  {caseId: 'qcd_2pt_l4', records: [lm('q1', 'qcd_2pt_l4', 'linnet', 2e6), lm('q2', 'qcd_2pt_l4', 'feyngraph', 3e7)]},
  {caseId: 'qed_ee_4photons_tree', records: [lm('t1', 'qed_ee_4photons_tree', 'linnet', 5e5), lm('t2', 'qed_ee_4photons_tree', 'feyngraph', 4e5)]},
  {caseId: 'cubic_simple_n10', records: [lm('c1', 'cubic_simple_n10', 'linnet', 1e6), lm('c2', 'cubic_simple_n10', 'linnet', 2e6)]},
  {caseId: 'qcd_budget_2pt_l3', records: [lm('b1', 'qcd_budget_2pt_l3', 'linnet', 1.6e6), lm('b2', 'qcd_budget_2pt_l3', 'qgraf', 9e9, {qualified: false})]},
  {caseId: 'empty_l2', records: []}]);
assert.deepEqual(matrix.groups.map(g => [g.order, g.label, g.cases]), [[0, 'Tree', ['qed_ee_4photons_tree']], [3, '3-loop', ['qcd_budget_2pt_l3']], [4, '4-loop', ['qcd_2pt_l4']]]);
assert.deepEqual(matrix.tools.map(t => t.label), ['Linnet', 'Feyngraph']);
const linnetKey = matrix.tools[0].key, feynKey = matrix.tools[1].key;
assert.equal(matrix.cell('qcd_2pt_l4', linnetKey).record.median, 2e6);
assert.equal(matrix.cell('qcd_2pt_l4', linnetKey).fastest, true);
assert.equal(matrix.cell('qed_ee_4photons_tree', feynKey).fastest, true);
assert.equal(matrix.cell('cubic_simple_n10', linnetKey), null); // Duplicate implementation in one set: dropped.
assert.equal(matrix.cell('qcd_budget_2pt_l3', feynKey), null);
assert.deepEqual([matrix.low, matrix.high], [4e5, 3e7]); // Unqualified values never set the scale.
assert.equal(L.loopMatrix([]).tools.length, 0);
assert.equal(L.loopMatrix([]).low, null);
const twoWays = L.loopMatrix([{caseId: 'x_l1', records: [lm('w1', 'x_l1', 'gamma', 1, {way: 'native', wayLabel: 'Native'}), lm('w2', 'x_l1', 'gamma', 2, {way: 'python', wayLabel: 'Python'})]}]);
assert.deepEqual(twoWays.tools.map(t => t.label), ['Gamma · Native', 'Gamma · Python']);
const variants = L.loopMatrix([{caseId: 'qcd_2pt_l4', records: [lm('v1', 'qcd_2pt_l4', 'linnet', 4.17e9, {variant: 'baseline'}), lm('v2', 'qcd_2pt_l4', 'linnet', 4.05e9, {variant: 'candidate'})]}]);
assert.deepEqual(variants.tools.map(t => t.label), ['Linnet · candidate', 'Linnet · baseline']); // Paired variants are separate rows.
assert.equal(variants.cell('qcd_2pt_l4', variants.tools[1].key).record.median, 4.17e9);
assert.equal(L.logPosition(10, 1, 100), .5);
assert.equal(L.logPosition(1000, 1, 100), 1);
assert.equal(L.logPosition(.1, 1, 100), 0);
assert.equal(L.logPosition(5, 5, 5), 1);
assert.equal(L.logPosition(null, 1, 100), 1);

console.log('Independent histories, stored ratios, exact pins, evidence groups and comparison identities passed');
