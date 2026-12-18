/* Frozen measurements only. Histories never infer pairing or recalculate ratios. */
const GammabenchList = (() => {
  'use strict';
  const key = item => JSON.stringify([item.benchmark_id ?? item.benchmark, item.case_id ?? item.case ?? null]);
  const measurement = r => JSON.stringify([r.metric, r.unit, r.scope, r.direction, r.contract]);
  const implementation = r => JSON.stringify([r.tool, r.way, r.capture, r.repository]);
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  function hydrate(model) {
    const number = value => value === null ? null : typeof value === 'number' ? value :
      typeof value === 'string' && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value) && Number.isFinite(Number(value)) ? Number(value) : null;
    for (const r of model.records) for (const field of ['median', 'min', 'max', 'pairedRatio', 'chainIndex']) {
      if (field !== 'chainIndex' || Object.hasOwn(r, field)) r[field] = number(r[field] ?? null);
    }
    for (const pair of model.comparisons || []) for (const field of ['ratio', 'reverse']) pair[field] = number(pair[field]);
    return model;
  }
  // CI identity: frozen run provenance only. Ratios and chained indices are read, never derived.
  const workloadKey = r => String(r.benchmark_id ?? r.benchmark) + ':' + String(r.case_id ?? r.case ?? '');
  const hasRun = r => r.runId !== undefined && r.runId !== null && r.runId !== '';
  const kindOf = r => ['revision', 'within-commit', 'unavailable'].includes(r.comparisonKind) ? r.comparisonKind : hasRun(r) ? 'revision' : 'unavailable';
  const ciRecord = r => Boolean(r.history) && hasRun(r);
  const runKey = r => JSON.stringify([r.repository || '', String(r.runId), Number(r.runAttempt) || 0, r.commit || '', Boolean(r.proposed)]);
  const TRENDS = ['index', 'step', 'raw'];
  function smartDefaults({tag = '', benchmark = '', isPreview = false, families = {}} = {}) {
    if (isPreview) return {view: 'history', trend: 'step'};
    if (tag === 'gammaloop-ci' || (benchmark && families[benchmark] === 'gammaloop-ci')) return {view: 'history', trend: 'index'};
    return {view: 'compare', trend: 'index'};
  }
  function runColumns(records) {
    const columns = new Map();
    for (const r of records) {
      if (!hasRun(r)) continue;
      const k = runKey(r), t = stamp(r);
      if (!columns.has(k)) columns.set(k, {key: k, repository: r.repository || '', runId: r.runId, runAttempt: r.runAttempt, commit: r.commit || '',
        proposed: Boolean(r.proposed), pr: r.pr ?? null, createdAt: r.createdAt || '', time: Number.isFinite(t) ? t : Infinity});
      const column = columns.get(k);
      if (Number.isFinite(t) && t < column.time) { column.time = t; column.createdAt = r.createdAt; }
    }
    const time = (a, b) => a.time === b.time ? 0 : a.time === Infinity ? 1 : b.time === Infinity ? -1 : a.time - b.time;
    return [...columns.values()].sort((a, b) => time(a, b) || String(a.runId).localeCompare(String(b.runId), 'en', {numeric: true}) ||
      (Number(a.runAttempt) || 0) - (Number(b.runAttempt) || 0) || Number(a.proposed) - Number(b.proposed) || a.key.localeCompare(b.key))
      .map((column, index) => ({...column, index}));
  }
  // One workload's points on the shared run axis. Lines join only adjacent same-repository
  // runs; a run without a point, an ambiguous run or a segment change breaks the line.
  function seriesPoints(values, columns, mode = 'index', {withinCommit = false} = {}) {
    const position = new Map(columns.map(column => [column.key, column]));
    const allowedKind = r => kindOf(r) === 'revision' || (withinCommit && kindOf(r) === 'within-commit');
    const value = r => mode === 'index' ? r.chainIndex : mode === 'step' ? r.pairedRatio : r.median;
    const eligible = values.filter(r => ciRecord(r) && position.has(runKey(r)) && allowedKind(r) && (mode === 'raw'
      ? numeric(r) && r.historyQualified : finite(value(r)) && value(r) > 0) && (mode !== 'index' || kindOf(r) === 'revision'));
    const counts = new Map(); for (const r of eligible) counts.set(runKey(r), (counts.get(runKey(r)) || 0) + 1);
    const points = eligible.filter(r => counts.get(runKey(r)) === 1).map(r => ({r, column: position.get(runKey(r)), value: value(r)}))
      .sort((a, b) => a.column.index - b.column.index);
    const main = points.filter(p => !p.column.proposed), lines = [], runners = [], proposals = [];
    const adjacent = (p, q) => {
      if (p.column.repository !== q.column.repository || q.column.index <= p.column.index) return false;
      return !columns.some(c => !c.proposed && c.repository === p.column.repository && c.index > p.column.index && c.index < q.column.index);
    };
    for (let i = 1; i < main.length; i++) {
      const p = main[i - 1], q = main[i];
      if (!adjacent(p, q)) continue;
      if (mode === 'index') {
        if (!p.r.chainSegment || p.r.chainSegment !== q.r.chainSegment) continue;
        if (Number.isInteger(p.r.chainLength) && Number.isInteger(q.r.chainLength) && q.r.chainLength !== p.r.chainLength + 1) continue;
        lines.push([p, q]);
      } else if (mode === 'step') {
        if (!withinCommit) {
          if (!p.r.chainSegment || p.r.chainSegment !== q.r.chainSegment) continue;
          if (Number.isInteger(p.r.chainLength) && Number.isInteger(q.r.chainLength) && q.r.chainLength !== p.r.chainLength + 1) continue;
        }
        lines.push([p, q]);
      }
      else if (Number.isFinite(stamp(p.r)) && Number.isFinite(stamp(q.r)) && stamp(q.r) > stamp(p.r)) {
        if (p.r.context && p.r.context === q.r.context) lines.push([p, q]);
        else if (p.r.runnerContext && p.r.runnerContext === q.r.runnerContext) runners.push([p, q]);
      }
    }
    for (const q of points.filter(p => p.column.proposed)) {
      const base = main.filter(p => p.r.commit && p.r.commit === q.r.baselineCommit && p.r.repository === q.r.repository &&
        p.r.context === q.r.context && numeric(p.r) && p.r.historyQualified && (!Number.isFinite(stamp(q.r)) || stamp(p.r) <= stamp(q.r))).at(-1);
      if (base) proposals.push([base, q]);
    }
    const starts = mode === 'index' ? main.filter(p => p.r.chainLength === 1) : [];
    return {points, lines, runners, proposals, starts};
  }
  // Colors follow the full CI workload identity list, so filtering never reassigns them.
  function seriesStyles(keys) {
    return new Map([...new Set(keys)].sort().map((k, i) => [k, {color: i % 8, shape: Math.floor(i / 8) % 2 ? 'diamond' : 'circle'}]));
  }
  function metricGroup(metric) {
    const families = [['generation_seconds', 'Generation time', 0], ['warm_runtime_seconds_per_sample.', 'Evaluator runtime', 1],
      ['evaluator_build_seconds.', 'Evaluator build', 2], ['generation_peak_ram_bytes', 'Peak RAM', 3]];
    for (const [prefix, group, order] of families) {
      if (metric === prefix) return {group, label: group, order};
      if (prefix.endsWith('.') && metric.startsWith(prefix)) return {group, label: metric.slice(prefix.length), order};
    }
    return {group: 'Other measurements', label: metric, order: 4};
  }
  // Selector options: one exact measurement each, with workload coverage per comparison kind.
  function overviewMetrics(values) {
    const options = new Map();
    for (const r of values.filter(ciRecord)) {
      const k = measurement(r);
      if (!options.has(k)) options.set(k, {key: k, metric: r.metric, record: r, chained: new Set(), within: new Set()});
      const kind = kindOf(r), option = options.get(k);
      if (kind === 'revision' && !r.proposed) option.chained.add(workloadKey(r));
      else if (kind === 'within-commit') option.within.add(workloadKey(r));
    }
    const result = [...options.values()].filter(o => o.chained.size || o.within.size).map(o => {
      const group = metricGroup(o.metric), ambiguous = [...options.values()].some(other => other.key !== o.key && other.metric === o.metric);
      return {key: o.key, metric: o.metric, record: o.record, group: group.group, order: group.order, chained: o.chained.size, within: o.within.size,
        ambiguous, label: group.label + (ambiguous ? ' · ' + o.record.scope + ' · ' + o.record.unit : '') + ' · ' + o.chained.size + ' chained' +
          (o.within.size ? ' (+' + o.within.size + ' within-commit)' : '')};
    });
    return result.sort((a, b) => a.order - b.order || a.label.localeCompare(b.label, 'en', {numeric: true}) || a.key.localeCompare(b.key));
  }
  // Compare ordering only: retained qualified comparisons for a declared default case first.
  function compareRank(values, comparisons, isDefault) {
    const compared = values.some(r => numeric(r) && comparisons.some(p => p.status === 'comparable' && (p.baseline === r.id || p.candidate === r.id)));
    return compared ? (isDefault ? 0 : 1) : 2;
  }
  function ratioTicks(low, high, limit = 7) {
    const nice = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.333, 0.5, 0.667, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 2, 3, 4, 5, 10, 20, 50, 100];
    const fine = [0.8, 0.85, 0.9, 0.95, 0.975, 1, 1.025, 1.05, 1.1, 1.15, 1.2, 1.25];
    let ticks = nice.filter(v => v >= low && v <= high);
    if (ticks.length < 3) ticks = fine.filter(v => v >= low && v <= high);
    while (ticks.length > limit) { const parity = Math.max(0, ticks.indexOf(1)) % 2; ticks = ticks.filter((v, i) => v === 1 || i % 2 === parity); }
    return ticks.length ? ticks : [1];
  }
  const numeric = r => r.qualified && r.count > 0 && [r.median, r.min, r.max].every(finite) && r.min <= r.median && r.median <= r.max;
  const stamp = r => /^\d{4}-\d{2}-\d{2}T/.test(r.createdAt || '') ? Date.parse(r.createdAt) : NaN;
  const ordered = records => [...records].sort((a, b) => Number(a.proposed) - Number(b.proposed) ||
    (Number.isFinite(stamp(a)) && Number.isFinite(stamp(b)) ? stamp(a) - stamp(b) : 0) || a.id.localeCompare(b.id));
  function segments(records, unavailable = [], captures = records) {
    const main = ordered(records.filter(r => !r.proposed)), lines = [], runners = [], proposals = [];
    const valid = r => numeric(r) && r.historyQualified && Number.isFinite(stamp(r));
    const run = r => JSON.stringify([r.repository, r.runId, r.runAttempt]);
    const compareRun = (a, b) => String(a.runId).localeCompare(String(b.runId), 'en', {numeric: true}) || a.runAttempt - b.runAttempt;
    const runs = [...new Map(captures.filter(r => r.history && !r.proposed && r.phase === 'discovery' && r.runId).map(r => [run(r), r])).values()];
    let previous;
    for (const r of main) {
      const interrupted = previous && unavailable.some(a => a.benchmark === r.benchmark && a.case === r.case &&
        a.engine === r.tool && (!a.variant || a.variant === r.variant) && stamp(a) > stamp(previous) && stamp(a) <= stamp(r));
      const missingRun = previous && previous.runId && r.runId && (compareRun(previous, r) >= 0 || runs.some(c => c.repository === r.repository &&
        compareRun(previous, c) < 0 && compareRun(c, r) < 0 && !main.some(point => run(point) === run(c))));
      if (previous && !interrupted && !missingRun && valid(previous) && valid(r) && stamp(r) > stamp(previous)) {
        if (r.context === previous.context) lines.push([previous, r]);
        else if (r.runnerContext && r.runnerContext === previous.runnerContext) runners.push([previous, r]);
      }
      previous = r;
    }
    for (const r of records.filter(r => r.proposed && valid(r))) {
      const base = main.filter(b => valid(b) && b.context === r.context && b.repository === r.repository &&
        b.commit && b.commit === r.baselineCommit && stamp(b) <= stamp(r)).at(-1);
      if (base) proposals.push([base, r]);
    }
    return {lines, runners, proposals};
  }
  function paired(comparisons, reference, candidate) {
    if (!numeric(reference) || !numeric(candidate)) return {status: 'suppressed', reason: 'Unqualified or incomplete measurement'};
    if (reference.median <= 0 || candidate.median <= 0) return {status: 'suppressed', reason: 'Nonpositive measurements have no paired multiplier'};
    if (reference.id === candidate.id) return {status: 'reference', ratio: 1};
    if (reference.set !== candidate.set || key(reference) !== key(candidate) || measurement(reference) !== measurement(candidate))
      return {status: 'independent', reason: 'Independent captures; no paired multiplier'};
    const direct = comparisons.find(p => p.baseline === reference.id && p.candidate === candidate.id);
    const reverse = comparisons.find(p => p.candidate === reference.id && p.baseline === candidate.id);
    const pair = direct || reverse, ratio = direct ? pair.ratio : pair?.reverse;
    if (pair?.status === 'comparable' && finite(ratio) && ratio > 0)
      return {status: 'paired', ratio, count: pair.count};
    return {status: 'suppressed', reason: pair?.reasons?.join('; ') || 'No recorded qualified pairing for this reference'};
  }
  function readiness(records, comparisons) {
    if (records.length < 2) return {ready: false, message: 'Select at least two pinned measurements.'};
    if (records.some(r => !numeric(r))) return {ready: false, message: 'Unqualified and incomplete captures stay in separate panels.'};
    if (records.some(r => key(r) !== key(records[0]) || measurement(r) !== measurement(records[0])))
      return {ready: false, message: 'Different workloads, metrics, units or scopes stay in separate panels.'};
    const references = records.filter(ref => records.every(r => ['reference', 'paired'].includes(paired(comparisons, ref, r).status)));
    if (references.length) return {ready: true, kind: 'paired', references, message: 'Recorded paired comparison · same workload and measurement.'};
    const suppressed = comparisons.some(p => p.status !== 'comparable' && records.some(r => r.id === p.baseline) && records.some(r => r.id === p.candidate));
    if (!suppressed && records.every(r => r.contextKnown && r.context === records[0].context))
      return {ready: true, kind: 'absolute', references: [], message: 'Matching independent capture conditions · absolute values only.'};
    return {ready: false, message: 'No qualified recorded pairing or matching independent conditions. Keep these captures separate.'};
  }
  function matchingRecords(records, row) {
    const contexts = row.contexts.filter(Boolean);
    return records.filter(r => key(r) === key(row.item) && contexts.some(c => c.snapshot_id === r.snapshot &&
      c.task === r.task && (!c.metrics?.length || c.metrics.includes(r.metric))));
  }
  function format(value, unit) {
    if (!finite(value)) return 'Unavailable';
    const base = unit.split('/')[0], rest = unit.slice(base.length);
    const scales = base === 'ns' ? [[1e9, 's'], [1e6, 'ms'], [1e3, 'µs']] : base === 's' ? [[1, 's'], [1e-3, 'ms'], [1e-6, 'µs'], [1e-9, 'ns']] :
      base === 'bytes' ? [[1e9, 'GB'], [1e6, 'MB'], [1e3, 'kB']] : [];
    const [scale, suffix] = scales.find(([scale]) => Math.abs(value) >= scale) || [1, base === 'bytes' ? 'B' : base];
    return (value / scale).toLocaleString(undefined, {maximumSignificantDigits: 3}) + (suffix ? ' ' + suffix + rest : '');
  }
  function sharedFields(values, fields) {
    if (!values.length) return {};
    return Object.fromEntries(fields.filter(field => values.every(r => Object.hasOwn(r, field) && r[field] === values[0][field]))
      .map(field => [field, values[0][field]]));
  }
  function evidenceGroups(values) {
    const groups = new Map();
    for (const r of ordered(values)) {
      const source = JSON.stringify([r.snapshot, r.set, measurement(r), r.report,
        Object.entries(r.evidence || {}).sort(([a], [b]) => a.localeCompare(b))]);
      if (!groups.has(source)) groups.set(source, []); groups.get(source).push(r);
    }
    return [...groups.values()];
  }
  const comparisonKey = (values, reference, kind) => JSON.stringify([kind, kind === 'paired' ? reference || '' : '', values.map(r => r.id).sort()]);
  function observedRange(r) {
    if (!numeric(r) || r.min === r.max) return '';
    const low = format(r.min, r.unit), high = format(r.max, r.unit), suffix = low.slice(low.indexOf(' ') + 1);
    return low.includes(' ') && high.endsWith(' ' + suffix) ? low.slice(0, low.indexOf(' ')) + '–' + high : low + '–' + high;
  }
  const metricTitle = r => r.metricLabel.replaceAll('_', ' ').toLowerCase().endsWith(' ' + r.unit.toLowerCase()) || r.metricLabel.toLowerCase() === r.unit.toLowerCase()
    ? r.metricLabel : r.metricLabel + (r.unit ? ' · ' + r.unit : '');
  function decode(search, records, context = {}) {
    const params = new URLSearchParams(search), ids = new Set(records.map(r => r.id));
    let saved = {}, error = '';
    if (params.has('list')) {
      try {
        if (params.get('list').length > 200000) throw Error();
        saved = JSON.parse(params.get('list'));
        if (!saved || Array.isArray(saved) || typeof saved !== 'object') throw Error();
      } catch { saved = {}; error = 'The saved list selection is invalid. Choose measurements again.'; }
    }
    if (saved.version === 2) {
      const aliases = new Map(records.map(r => [r.shortId || r.id, r]));
      const selected = value => Array.isArray(value) ? value.map(id => aliases.get(id)).filter(Boolean) : [];
      const metrics = {}, choices = {}, references = {}, sets = {};
      for (const r of selected(saved.metrics)) metrics[key(r)] = measurement(r);
      for (const r of selected(saved.choices)) choices[key(r) + measurement(r) + implementation(r)] = r.id;
      for (const r of selected(saved.references)) references[key(r) + measurement(r) + r.set] = r.id;
      for (const choice of Array.isArray(saved.sets) ? saved.sets : []) {
        if (!Array.isArray(choice)) continue;
        const r = aliases.get(choice[0]); if (r) sets[key(r) + measurement(r)] = choice[1] === true ? 'independent' : r.set;
      }
      if (Array.isArray(saved.pins) && saved.pins.some(id => !aliases.has(id))) error = 'Some saved pins are unavailable in this catalog. Their identities were not substituted.';
      saved = {...saved, metrics, choices, references, sets, pins: selected(saved.pins).map(r => r.id),
        selected: Array.isArray(saved.selected) ? selected(saved.selected).map(r => r.id) : undefined,
        evidence: selected(saved.evidence).map(key), pinReference: aliases.get(saved.pinReference)?.id};
    }
    const map = value => value && !Array.isArray(value) && typeof value === 'object'
      ? Object.fromEntries(Object.entries(value).slice(0, 500).filter(([k, v]) => k.length < 5000 && typeof v === 'string' && v.length < 5000)) : {};
    const pins = Array.isArray(saved.pins) ? [...new Set(saved.pins.filter(id => ids.has(id)))].slice(0, 100) : [];
    if (Array.isArray(saved.pins) && saved.pins.some(id => !ids.has(id))) error = 'Some saved pins are unavailable in this catalog. Their identities were not substituted.';
    const benchmark = params.get('benchmark') || records.find(r => r.snapshot === params.get('study'))?.benchmark || '';
    const tag = params.get('tag') || '', tab = params.get('tab');
    const defaults = smartDefaults({...context, tag, benchmark});
    const explicitView = ['history', 'compare'].includes(tab) ? tab : ['history', 'compare'].includes(saved.view) ? saved.view : '';
    const explicitTrend = TRENDS.includes(params.get('trend')) ? params.get('trend') : '';
    const workload = value => typeof value === 'string' && value.length > 0 && value.length < 1000 && value.includes(':');
    const historyMetric = (params.get('historyMetric') || '').slice(0, 1000), historyMeasurement = (params.get('historyMeasurement') || '').slice(0, 5000);
    return {view: explicitView || defaults.view, viewExplicit: Boolean(explicitView),
      trend: explicitTrend || defaults.trend, trendExplicit: Boolean(explicitTrend),
      historyMetric, historyMeasurement: historyMetric ? historyMeasurement : '',
      hiddenWorkloads: Array.isArray(saved.hidden) ? [...new Set(saved.hidden.filter(workload))].slice(0, 500) : [],
      isolatedWorkload: workload(saved.only) ? saved.only : '',
      benchmark, case: params.get('case') || '', tag,
      pins, selected: pins.filter(id => !Array.isArray(saved.selected) || saved.selected.includes(id)),
      metrics: map(saved.metrics), sets: map(saved.sets), choices: map(saved.choices), references: map(saved.references),
      evidence: Array.isArray(saved.evidence) ? saved.evidence.filter(id => typeof id === 'string' && id.length < 5000).slice(0, 100) : [],
      pinReference: ids.has(saved.pinReference) ? saved.pinReference : '', compare: saved.compare === true, error};
  }
  function encode(state, records, evidence = []) {
    const lookup = new Map(records.map(r => [r.id, r])), token = r => r.shortId || r.id;
    const chosen = values => [...new Set(Object.values(values).map(id => lookup.get(id)).filter(Boolean).map(token))];
    const pins = state.pins.map(id => token(lookup.get(id)));
    return {version: 2, pins,
      ...(state.selected.length === state.pins.length ? {} : {selected: state.selected.map(id => token(lookup.get(id)))}),
      metrics: Object.entries(state.metrics).map(([k, v]) => records.find(r => key(r) === k && measurement(r) === v)).filter(Boolean).map(token),
      choices: chosen(state.choices), references: chosen(state.references),
      sets: Object.entries(state.sets).map(([k, v]) => {
        const r = records.find(r => key(r) + measurement(r) === k && (v === 'independent' || r.set === v));
        return r ? [token(r), v === 'independent'] : null;
      }).filter(Boolean),
      evidence: evidence.map(k => records.find(r => key(r) === k)).filter(Boolean).map(token),
      pinReference: lookup.has(state.pinReference) ? token(lookup.get(state.pinReference)) : '', compare: state.compare,
      ...(state.hiddenWorkloads?.length ? {hidden: [...state.hiddenWorkloads]} : {}),
      ...(state.isolatedWorkload ? {only: state.isolatedWorkload} : {})};
  }
  // Miniature supergraph glyphs: 34×20 monochrome SVG on a 38×22 grid. Markup is
  // static; an unrecognized id never reaches an attribute, so callers may use innerHTML.
  const GLYPH_ATTRS = 'fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="butt" stroke-linejoin="miter"';
  const pip = (x, y, r = 1.15) => `<circle cx="${x}" cy="${y}" r="${r}" fill="currentColor" stroke="none"/>`;
  const LEGS = '<path d="M1 11h6M31 11h6"/>', ENDS = pip(7, 11) + pip(31, 11);
  const LADDER3 = `${LEGS}<path d="M7 11 13 3h12l6 8-6 8H13ZM13 3v16M25 3v16"/>${ENDS}`;
  const TOPOLOGIES = {
    'gl15': `${LEGS}<path d="M7 11 19 3 31 11 19 19ZM19 3v16"/>${ENDS}`,
    'gl04-q1-squared-explicit-3d': LADDER3,
    'gl04-q1-squared-orientation-3d': `${LADDER3}<path d="M17.4 1.1 20.6 3 17.4 4.9"/>`,
    'gl16-q7-squared-orientation-3d': `<path d="M1 11h10M27 11h10M19 11V3M19 11l-6.93 4M19 11l6.93 4"/><circle cx="19" cy="11" r="8"/>${pip(11, 11)}${pip(27, 11)}${pip(19, 11)}`,
    'qcd_2pt_l4': `${LEGS}<path d="M7 11 11 3h16l4 8-4 8H11ZM14 3v16M19 3v16M24 3v16"/>${ENDS}`,
    'phi3_vac_l5': '<circle cx="19" cy="11" r="9"/><path d="M13 4.29v13.42M17 2.23v17.54M21 2.23v17.54M25 4.29v13.42"/>',
    'qed_4f_l3': `<path d="M3 1 9 4M3 21 9 18M35 1 29 4M35 21 29 18"/><path d="M9 4h20v14H9ZM15.67 4v14M22.33 4v14"/>${pip(9, 4)}${pip(9, 18)}${pip(29, 4)}${pip(29, 18)}`};
  // Registered case IDs that name the same supergraph as a short glyph key.
  const TOPOLOGY_ALIASES = {phi3_vacuum_l5: 'phi3_vac_l5', qed_4flavor_2pt_l3: 'qed_4f_l3'};
  const FALLBACK_TOPOLOGY = `<path d="M1 11h36"/><circle cx="19" cy="11" r="7"/>${pip(12, 11)}${pip(26, 11)}`;
  // Loop order declared by an identifier: `tree`, `_l4`/`-l4` or `-3l-`. Unknown → null.
  function loopOrder(id) {
    const s = String(id ?? '').toLowerCase();
    if (/(?:^|[_-])trees?(?:[_-]|$)/.test(s)) return 0;
    const suffix = s.match(/(?:^|[_-])l(\d{1,2})(?:[_-]|$)/) || s.match(/(?:^|[_-])(\d{1,2})l(?:[_-]|$)/);
    return suffix ? Number(suffix[1]) : null;
  }
  const loopOrderLabel = order => order === null || order === undefined ? 'Other' : order === 0 ? 'Tree' : order + '-loop';
  // Order glyph: a tree vertex, or a bubble with order − 1 chords (capped for legibility).
  function orderTopology(order) {
    if (order === 0) return `<path d="M3 11h14M17 11 33 3M17 11l16 8"/>${pip(17, 11, 1.3)}`;
    const n = Math.min(7, Math.max(1, order));
    const chords = Array.from({length: n - 1}, (_, i) => {
      const dx = 16 * ((i + 1) / n - .5), dy = Math.sqrt(64 - dx * dx);
      return `M${+(19 + dx).toFixed(2)} ${+(11 - dy).toFixed(2)}V${+(11 + dy).toFixed(2)}`;
    }).join('');
    return `<path d="M1 11h10M27 11h10${chords}"/><circle cx="19" cy="11" r="8"/>${pip(11, 11)}${pip(27, 11)}`;
  }
  const svgGlyph = (tag, body) => `<svg class="topo-glyph" data-topo="${tag}" aria-hidden="true" focusable="false" width="34" height="20" viewBox="0 0 38 22" ${GLYPH_ATTRS}>${body}</svg>`;
  function orderGlyph(order) {
    return Number.isInteger(order) && order >= 0 ? svgGlyph('order-' + Math.min(order, 99), orderTopology(order)) : svgGlyph('default', FALLBACK_TOPOLOGY);
  }
  function topoGlyph(id) {
    const raw = String(id ?? ''), known = Object.hasOwn(TOPOLOGIES, raw) ? raw : Object.hasOwn(TOPOLOGY_ALIASES, raw) ? TOPOLOGY_ALIASES[raw] : '';
    return known ? svgGlyph(known, TOPOLOGIES[known]) : orderGlyph(loopOrder(raw));
  }
  // Direction-aware delta class; a ±0.5% band reads as unchanged.
  function deltaRank(ratio, direction) {
    if (!finite(ratio) || ratio <= 0) return '';
    if (Math.abs(Math.log(ratio)) < Math.log(1.005)) return 'neutral';
    return (direction === 'higher' ? ratio > 1 : ratio < 1) ? 'faster' : 'slower';
  }
  // Commit Microscope: A → B over every workload of one measurement. A recorded paired
  // ratio is used when B was measured against A's commit; its frozen same-run baseline
  // capture (`baselineOf`, from the retained comparison) is then displayed in A's place so
  // the shown medians never contradict the paired delta. Otherwise the frozen medians are
  // only displayed side by side with their unpaired quotient, flagged as such.
  function microscopeDefaults(columns, preferProposed = false) {
    const main = columns.filter(c => !c.proposed), proposed = columns.filter(c => c.proposed);
    if (preferProposed && proposed.length && main.length) return [main.at(-1).key, proposed.at(-1).key];
    if (main.length >= 2) return [main.at(-2).key, main.at(-1).key];
    const only = (main.at(-1) || columns.at(-1))?.key || '';
    return [only, only];
  }
  // Why two independent captures are not directly comparable. `runnerContext` is the full
  // measurement context with the host removed: equal runner contexts with different
  // contexts mean only the runner changed; different runner contexts mean the workload,
  // configuration or contract boundary changed, so the host is not blamed.
  function contextChange(a, b) {
    if (!a || !b || (a.context && a.context === b.context)) return '';
    if (a.runnerContext && b.runnerContext) return a.runnerContext === b.runnerContext ? 'runner' : 'config';
    return 'unknown';
  }
  function microscopeRows(workloads, aKey, bKey, baselineOf = () => null) {
    const at = (values, k) => { const hits = values.filter(r => hasRun(r) && runKey(r) === k); return hits.length === 1 ? hits[0] : null; };
    return workloads.map(w => {
      const a = at(w.values, aKey), b = at(w.values, bKey);
      let ratio = null, source = '', base = null;
      if (a && b && a === b) { ratio = 1; source = 'same'; }
      else if (a && b && measurement(a) === measurement(b)) {
        if (kindOf(b) === 'revision' && finite(b.pairedRatio) && b.pairedRatio > 0 && a.commit && b.baselineCommit === a.commit &&
          (b.repository || '') === (a.repository || '')) {
          ratio = b.pairedRatio; source = 'paired';
          const recorded = baselineOf(b);
          if (recorded && recorded !== b && numeric(recorded) && measurement(recorded) === measurement(b)) base = recorded;
        }
        else if (numeric(a) && numeric(b) && a.median > 0 && b.median > 0) { ratio = b.median / a.median; source = 'unpaired'; }
      }
      return {wk: w.wk, a, b, base, ratio, source, percent: ratio === null ? null : (ratio - 1) * 100,
        sameContext: Boolean(a && b && a.context && a.context === b.context), change: source === 'unpaired' ? contextChange(a, b) : ''};
    });
  }
  // GammaLoop's own paired runner reproduces a comparison; binaries are built locally.
  function reproCommand(a, b) {
    const sha = c => /^[a-f0-9]{40}$/i.test(c?.commit || '') ? c.commit.toLowerCase() : '';
    if (!sha(a) || !sha(b)) return '';
    return ['python3 .github/scripts/run_performance.py --lane fast --input-root .',
      '--baseline-commit ' + sha(a), '--baseline-binary "$BASELINE_BINARY"',
      '--candidate-commit ' + sha(b), '--candidate-binary "$CANDIDATE_BINARY"',
      '--work-dir private/performance --output-dir target/performance'].join(' ');
  }
  // Loop-order comparison matrix: rows are implementations (tool, way and recorded variant),
  // columns are recorded cases grouped by declared loop order. Cells hold one frozen median;
  // an implementation recorded more than once in a case's set is ambiguous and dropped.
  function loopMatrix(entries) {
    const implKey = r => JSON.stringify([r.tool, r.way, r.variant || '']);
    const tools = new Map(), cells = new Map(), groups = new Map();
    let low = Infinity, high = -Infinity;
    for (const {caseId, records: values} of entries) {
      const usable = (values || []).filter(r => numeric(r) && r.median > 0);
      const counts = new Map(); for (const r of usable) counts.set(implKey(r), (counts.get(implKey(r)) || 0) + 1);
      const unique = usable.filter(r => counts.get(implKey(r)) === 1);
      if (!unique.length) continue;
      const order = loopOrder(caseId);
      if (!groups.has(order)) groups.set(order, []);
      groups.get(order).push(caseId);
      const fastest = Math.min(...unique.map(r => r.median));
      for (const r of unique) {
        const k = implKey(r);
        if (!tools.has(k)) tools.set(k, {key: k, tool: r.tool, way: r.way, variant: r.variant || '', toolLabel: r.toolLabel || r.tool,
          wayLabel: r.wayLabel || r.way, cases: 0, fastest: 0});
        const tool = tools.get(k); tool.cases++; if (r.median === fastest) tool.fastest++;
        cells.set(JSON.stringify([caseId, k]), {record: r, fastest: r.median === fastest});
        low = Math.min(low, r.median); high = Math.max(high, r.median);
      }
    }
    const ways = new Map(), variants = new Map();
    for (const t of tools.values()) {
      if (!ways.has(t.tool)) ways.set(t.tool, new Set()); ways.get(t.tool).add(t.way);
      const tw = JSON.stringify([t.tool, t.way]); if (!variants.has(tw)) variants.set(tw, new Set()); variants.get(tw).add(t.variant);
    }
    const rows = [...tools.values()].map(t => ({...t, label: t.toolLabel + (ways.get(t.tool).size > 1 && t.wayLabel ? ' · ' + t.wayLabel : '') +
      (variants.get(JSON.stringify([t.tool, t.way])).size > 1 && t.variant ? ' · ' + t.variant : '')}))
      .sort((a, b) => b.fastest - a.fastest || b.cases - a.cases || a.label.localeCompare(b.label, 'en', {numeric: true}) || a.key.localeCompare(b.key));
    const orders = [...groups.keys()].sort((a, b) => (a === null) - (b === null) || a - b);
    return {groups: orders.map(order => ({order, label: loopOrderLabel(order),
      cases: groups.get(order).sort((a, b) => a.localeCompare(b, 'en', {numeric: true}))})),
      tools: rows, cell: (caseId, toolKey) => cells.get(JSON.stringify([caseId, toolKey])) || null,
      low: Number.isFinite(low) ? low : null, high: Number.isFinite(high) ? high : null};
  }
  // Fraction along a log axis, clamped to [0, 1]; a degenerate range fills completely.
  function logPosition(value, low, high) {
    if (!finite(value) || !finite(low) || !finite(high) || value <= 0 || low <= 0 || high <= low) return 1;
    return Math.min(1, Math.max(0, Math.log(value / low) / Math.log(high / low)));
  }
  function resolveEvidence(raw, dataset = {}, baseHref = 'https://example.invalid/') {
    if (typeof raw !== 'string' || !/^(docs\/results\/|snapshots\/)/.test(raw) || raw.includes('\\') || raw.split('/').includes('..')) return '';
    let localPrefixes = null;
    if (dataset.localPrefixes) {
      try { localPrefixes = JSON.parse(dataset.localPrefixes); } catch { localPrefixes = null; }
    }
    const base = !Array.isArray(localPrefixes) || localPrefixes.some(prefix => raw.startsWith(prefix))
      ? (dataset.root || '') : (dataset.mainRoot ?? dataset.root ?? '');
    return new URL(base + raw, baseHref).href;
  }
  function create(root, catalog, refresh) {
    if (!root.dataset.listModel) return null;
    const model = hydrate(JSON.parse(root.dataset.listModel)), records = model.records;
    const lookup = new Map(records.map(r => [r.id, r])), sets = new Map(model.sets.map(s => [s.id, s]));
    const byId = id => root.querySelector('#' + id), e = (tag, cls, text) => {
      const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n;
    };
    const button = (text, field, value, cls = 'explorer-button') => {
      const n = e('button', cls, text); n.type = 'button'; n.dataset[field] = value; n.dataset.listControl = field + ':' + value; return n;
    };
    const select = (title, field, id, options, selected) => {
      const label = e('label', 'list-select'), n = e('select'); n.dataset[field] = id; n.dataset.listControl = field + ':' + id;
      n.setAttribute('aria-label', title); label.append(e('span', '', title), n);
      for (const [value, text] of options) { const option = e('option', '', text); option.value = value; n.append(option); }
      if (options.some(([value]) => value === selected)) n.value = selected;
      return label;
    };
    const path = raw => resolveEvidence(raw, root.dataset, location.href);
    const link = (text, href) => { const n = e('a', '', text); if (href) n.href = href; return n; };
    const sourceURL = r => /^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(r.repository || '') ? r.repository : '';
    const label = r => `${r.toolLabel} / ${r.wayLabel} @ ${r.version}${r.proposed ? ' · Proposed PR #' + r.pr : r.phase && r.variant === 'baseline' ? ' · paired base' : ''}`;
    const workloadTitle = r => {
      const title = catalog.cases.find(c => key(c) === key(r))?.benchmark_title || r.benchmark;
      return title === r.case ? title : title + ' / ' + r.case;
    };
    // The unique retained same-snapshot baseline capture B was paired against (the record
    // list.typ derives `pairedRatio` from). Display only; nothing is recalculated from it.
    const pairedBaseline = r => {
      const hits = model.comparisons.filter(p => p.candidate === r.id && p.status === 'comparable').map(p => lookup.get(p.baseline))
        .filter(base => base && base.snapshot === r.snapshot && base.variant === 'baseline');
      return hits.length === 1 ? hits[0] : null;
    };
    const date = r => Number.isFinite(stamp(r)) ? new Date(r.createdAt).toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'}) : 'Capture date unavailable';
    let defaultsData = {};
    try { defaultsData = JSON.parse(root.dataset.defaults || '{}') || {}; } catch { defaultsData = {}; }
    const objectOf = value => value && typeof value === 'object' && !Array.isArray(value) ? value : {};
    const defaultCases = objectOf(defaultsData.defaultCases), defaultMetrics = objectOf(defaultsData.defaultMetrics);
    const isPreview = typeof defaultsData.isPreview === 'boolean' ? defaultsData.isPreview : Boolean(document.querySelector('.preview-notice'));
    const families = {};
    for (const item of catalog.cases) {
      const tags = item.tags || [];
      families[item.benchmark_id] ??= item.family || (tags.includes('gammaloop-ci') ? 'gammaloop-ci' : tags[0] || '');
    }
    const decodeContext = {isPreview, families};
    const context = () => ({...decodeContext, tag: state.tag, benchmark: state.benchmark});
    let state = decode(location.search, records, decodeContext), openEvidence = new Set(state.evidence), plots = new Set();
    function applyDefaults() {
      const defaults = smartDefaults(context());
      if (!state.viewExplicit) state.view = defaults.view;
      if (!state.trendExplicit) state.trend = defaults.trend;
    }
    const scopeTags = () => new Set([...document.querySelectorAll('#explorer-scopes [data-scope-tag]')].map(n => n.dataset.scopeTag).filter(Boolean));
    const openOptions = new Set(), pinEditors = new Map(), expandedComparisons = new Set();
    const proposalContext = document.querySelector('.preview-notice')?.dataset;
    const proposal = proposalContext?.proposedCandidate, proposalDate = date({createdAt: proposalContext?.capturedAt});
    const coveredProposal = r => r.proposed && r.commit === proposal && r.repository === proposalContext?.proposedRepository;
    let pinnedComparison = '', viewFeatures = {};
    let evidenceRequested = new URLSearchParams(location.search).get('tab') === 'evidence';
    const board = byId('list-pins');
    function remember(push = true) {
      const url = new URL(location.href);
      const saved = encode(state, records, [...openEvidence]), defaults = smartDefaults(context());
      if (state.viewExplicit) url.searchParams.set('tab', state.view); else url.searchParams.delete('tab');
      if (explicitPage && ['ci', 'comparisons', 'explorer'].includes(explicitPage)) url.searchParams.set('page', explicitPage); else url.searchParams.delete('page');
      if (explicitPage && explicitPage !== 'comparisons') url.searchParams.delete('layout'); // Comparisons-only layout.
      if (state.trendExplicit && state.trend !== defaults.trend) url.searchParams.set('trend', state.trend); else url.searchParams.delete('trend');
      if (state.historyMetric) url.searchParams.set('historyMetric', state.historyMetric); else url.searchParams.delete('historyMetric');
      if (state.historyMetric && state.historyMeasurement) url.searchParams.set('historyMeasurement', state.historyMeasurement); else url.searchParams.delete('historyMeasurement');
      url.searchParams.set('list', JSON.stringify(saved));
      for (const k of ['benchmark', 'case', 'tag']) { if (state[k]) url.searchParams.set(k, state[k]); else url.searchParams.delete(k); }
      // The old fields initialize an exact selection once; subsequent list state
      // owns it, so changing a metric cannot be undone by a stale legacy field.
      for (const k of ['metric', 'unit', 'scope', 'direction', 'contract', 'study', 'set', 'view', 'reference']) url.searchParams.delete(k);
      if (url.href !== location.href) history[push ? 'pushState' : 'replaceState'](null, '', url);
    }
    const ns = 'http://www.w3.org/2000/svg', svgNode = (tag, attrs = {}, text) => {
      const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
      if (text !== undefined) n.textContent = text; return n;
    };
    const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
      for (const entry of entries) { entry.target._visible = entry.isIntersecting; if (entry.isIntersecting) entry.target._draw?.(); }
    }, {rootMargin: '200px'}) : null;
    const resize = typeof ResizeObserver === 'function' ? new ResizeObserver(entries => {
      const targets = entries.filter(entry => entry.target._visible !== false).map(entry => entry.target);
      if (!targets.length) return;
      const run = () => { for (const target of targets) target._draw?.(); };
      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run); else run();
    }) : null;
    function chart(container, draw) {
      container.classList.add('list-chart'); container._draw = () => draw(container); plots.add(container);
      container._visible = !observer || container.getBoundingClientRect().top < innerHeight + 200;
      observer?.observe(container); resize?.observe(container); if (container._visible) container._draw();
    }
    function svg(container, height, title) {
      const width = Math.max(180, container.getBoundingClientRect().width || 400);
      const n = svgNode('svg', {viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': title});
      n.append(svgNode('title', {}, title)); container.replaceChildren(n); return {n, width};
    }
    function drawHistory(container, values, selected, compact = false) {
      const rows = ordered(values), valid = rows.filter(r => numeric(r) && r.historyQualified && Number.isFinite(stamp(r)));
      const {n, width} = svg(container, compact ? 92 : 178, 'Independent capture history; observed min–max ranges; capture order, not commit dates');
      if (!valid.length) { n.append(svgNode('text', {x: 8, y: 58}, 'No qualified history points')); return; }
      const right = width - 14, top = compact ? 9 : 16, bottom = compact ? 60 : 116;
      let low = Math.min(...valid.map(r => r.min)), high = Math.max(...valid.map(r => r.max));
      const pad = (high - low || Math.abs(high) || 1) * .18; low = low >= 0 ? Math.max(0, low - pad) : low - pad; high += pad;
      const ticksY = compact ? [low, high] : [low, (low + high) / 2, high];
      let labelsY = ticksY.map(v => format(v, rows[0].unit));
      const probe = svgNode('text', {visibility: 'hidden'}); n.append(probe);
      const labelWidth = () => Math.max(...labelsY.map(text => { probe.textContent = text; return probe.getComputedTextLength(); }));
      if (labelWidth() > width - 130) {
        labelsY = ticksY.map(v => v.toLocaleString(undefined, {notation: v !== 0 && (Math.abs(v) < .001 || Math.abs(v) >= 1e15) ? 'scientific' : 'compact', maximumSignificantDigits: 3}));
        n.append(svgNode('text', {x: Math.max(58, labelWidth() + 10) + 6, y: 11}, rows[0].unit));
      }
      const left = Math.max(58, labelWidth() + 10); probe.remove();
      const x = r => rows.length === 1 ? (left + right) / 2 : left + rows.indexOf(r) * (right - left) / (rows.length - 1);
      const y = v => bottom - (v - low) / (high - low) * (bottom - top);
      for (const [i, value] of ticksY.entries()) {
        n.append(svgNode('line', {x1: left, x2: right, y1: y(value), y2: y(value), class: 'list-grid'}));
        n.append(svgNode('text', {x: left - 7, y: y(value) + 4, 'text-anchor': 'end'}, labelsY[i]));
      }
      const paths = segments(rows, model.unavailable, records);
      for (const [kind, lines] of Object.entries(paths)) for (const [a, b] of lines) {
        const line = svgNode('line', {x1: x(a), y1: y(a.median), x2: x(b), y2: y(b.median), class: 'list-trend list-' + kind});
        line.append(svgNode('title', {}, kind === 'runners' ? 'Runner changed; capture order does not establish a software speedup' : kind === 'proposals' ? 'Proposed measurement connected to its recorded base' : 'Matching measurement conditions'));
        n.append(line);
      }
      const ticks = new Set([0, rows.length - 1]);
      if (!compact && rows.length > 3 && width > 380) ticks.add(Math.floor((rows.length - 1) / 2));
      rows.forEach((r, i) => {
        const good = valid.includes(r), active = r.id === selected;
        const description = `${label(r)} · ${date(r)} UTC · ${good ? format(r.median, r.unit) + ' · observed ' + format(r.min, r.unit) + '–' + format(r.max, r.unit) : r.historyReason || 'Unqualified'}${r.runnerLabel ? ' · ' + r.runnerLabel : ''}`;
        const hit = svgNode('g', {'data-list-record': r.id, class: 'list-mark'});
        hit.append(svgNode('title', {}, description));
        const cy = good ? y(r.median) : bottom, radius = active ? 6 : 4;
        if (good) {
          hit.append(svgNode('line', {x1: x(r), x2: x(r), y1: y(r.min), y2: y(r.max), class: 'list-range'}));
          hit.append(r.proposed ? svgNode('path', {d: `M${x(r)} ${cy - radius}l${radius} ${radius}l-${radius} ${radius}l-${radius} -${radius}Z`, class: 'list-point list-proposed'}) :
            svgNode('circle', {cx: x(r), cy, r: radius, class: 'list-point'}));
        } else hit.append(svgNode('text', {x: x(r), y: bottom - 5, 'text-anchor': 'middle'}, '×'));
        hit.append(svgNode('rect', {x: x(r) - 15, y: cy - 16, width: 30, height: 32, fill: 'transparent'})); n.append(hit);
        const control = button('', 'listRecord', r.id, 'list-history-hit');
        control.setAttribute('aria-label', description); control.setAttribute('aria-pressed', String(active));
        // Native controls make the plotted captures available by keyboard and touch.
        control.style.left = x(r) / width * 100 + '%'; control.style.top = cy + 'px'; container.append(control);
        if (ticks.has(i)) {
          const anchor = i === 0 && rows.length > 1 ? 'start' : i === rows.length - 1 && rows.length > 1 ? 'end' : 'middle';
          const tick = svgNode('text', {x: x(r), y: compact ? 85 : 138, 'text-anchor': anchor});
          tick.append(svgNode('tspan', {x: x(r)}, r.proposed ? '◇ PR #' + r.pr : r.commit ? r.commit.slice(0, 7) : r.version));
          if (!compact) tick.append(svgNode('tspan', {x: x(r), dy: 15}, date(r).replace(/ \d{4}$/, '')));
          if (r.proposed && sourceURL(r) && Number.isSafeInteger(r.pr) && r.pr > 0) {
            const source = svgNode('a', {href: sourceURL(r) + '/pull/' + r.pr, 'aria-label': 'Proposed PR #' + r.pr});
            source.append(tick); n.append(source);
          } else n.append(tick);
        }
      });
      if (!compact) n.append(svgNode('text', {x: (left + right) / 2, y: 174, 'text-anchor': 'middle'}, 'Own versions / captures'));
    }
    function drawInlineComparison(container, value, domain, kind, rank = '') {
      const width = Math.max(1, container.getBoundingClientRect().width), height = 24;
      const n = svgNode('svg', {viewBox: `0 0 ${width} ${height}`, width, height, role: 'img',
        'aria-label': finite(value) ? (kind === 'paired' ? multiplier(value) + ' of reference' : 'Captured value ' + value) : 'No qualified plotted value'});
      container.replaceChildren(n);
      const log = kind === 'paired', transform = v => log ? Math.log(v) : v;
      const raw = domain.filter(v => finite(v) && (!log || v > 0)).map(transform);
      if (!raw.length) return;
      let low = Math.min(...raw), high = Math.max(...raw);
      const pad = (high - low || Math.abs(high) || 1) * .16; low -= pad; high += pad;
      const x = v => 6 + (transform(v) - low) / (high - low) * (width - 12);
      n.append(svgNode('rect', {x: 6, y: 9, width: Math.max(0, width - 12), height: 6, rx: 3, class: 'list-inline-track'}));
      const fill = rank === 'better' ? 'var(--delta-faster)' : rank === 'worse' ? 'var(--delta-slower)' : 'var(--link)';
      if (finite(value) && (!log || value > 0)) {
        const xv = x(value);
        if (log) {
          const x1 = x(1), bx = Math.min(x1, xv), bw = Math.abs(xv - x1);
          if (bw > 1) n.append(svgNode('rect', {x: bx, y: 9, width: bw, height: 6, rx: 2, style: 'fill:' + fill + ';opacity:0.78'}));
        } else {
          n.append(svgNode('rect', {x: 6, y: 9, width: Math.max(4, xv - 6), height: 6, rx: 3, style: 'fill:' + fill + ';opacity:0.75'}));
        }
        n.append(svgNode('circle', {cx: xv, cy: 12, r: 3.5, style: 'fill:' + fill + ';stroke:' + fill}));
      }
      if (log) n.append(svgNode('line', {x1: x(1), x2: x(1), y1: 3, y2: 21, class: 'list-reference'}));
    }
    const multiplier = value => value.toLocaleString(undefined, {maximumSignificantDigits: 3,
      notation: value < .01 || value >= 10000 ? 'scientific' : 'standard'}) + '×';
    function compactIdentity(r, proposalLink = true) {
      const n = e('div', 'list-identity list-compact-identity'), repository = sourceURL(r);
      if (repository && /^[a-f0-9]{40}$/i.test(r.commit || '')) n.append(link(r.commit.slice(0, 7), repository + '/commit/' + r.commit));
      else n.append(e('span', '', r.version));
      for (const number of r.pulls || []) if (repository && Number.isSafeInteger(number) && number > 0 && (proposalLink || !r.proposed || number !== r.pr))
        n.append(link((r.proposed && number === r.pr ? '◇ ' : '') + 'PR #' + number, repository + '/pull/' + number));
      if (proposalLink && r.proposed && repository && r.pr && !r.pulls?.includes(r.pr)) n.append(link('◇ PR #' + r.pr, repository + '/pull/' + r.pr));
      return n;
    }
    function pinButton(r) {
      const pinned = state.pins.includes(r.id), n = button(pinned ? 'Pinned' : 'Pin', 'listPin', r.id, 'explorer-quiet list-pin-button');
      n.setAttribute('aria-label', (pinned ? 'Unpin ' : 'Pin ') + label(r)); n.setAttribute('aria-pressed', String(pinned)); return n;
    }
    function evidence(values, row) {
      const details = e('details', 'list-evidence'), caseKey = row ? key(row.item) : 'pins';
      const unavailable = row ? model.unavailable.filter(r => r.benchmark === row.item.benchmark_id && r.case === row.item.case_id) : [];
      const invalid = values.filter(r => !numeric(r));
      details.dataset.listEvidence = caseKey; details.open = openEvidence.has(caseKey);
      details.append(e('summary', '', 'Evidence' + (invalid.length ? ' · ' + invalid.length + ' unqualified' : '') + (unavailable.length ? ' · ' + unavailable.length + ' unavailable' : '')));
      if (row && evidenceRequested) { details.open = true; openEvidence.add(caseKey); evidenceRequested = false; }
      const reports = new Map(); for (const r of [...values, ...unavailable]) if (path(r.report) && !reports.has(r.report)) reports.set(r.report, r);
      const reportLinks = e('div', 'list-evidence-reports');
      const failureNote = r => e('p', 'list-meta', `${r.engine || r.task || 'Capture'} · ${r.status}: ${r.reason || 'No successful measurement'}`);
      for (const r of reports.values()) {
        const source = e('section', 'list-evidence-report'), links = e('div', 'list-identity'); source.dataset.evidenceReport = r.report;
        if (reports.size > 1) links.append(e('span', '', r.runId ? 'Run ' + r.runId + '/' + r.runAttempt : r.snapshot || r.snapshot_id));
        links.append(link('Report', path(r.report)), link('Analysis JSON', path(r.report.replace(/index\.html$/, 'analysis.json'))));
        if (r.runId && sourceURL(r)) links.append(link('Actions run', sourceURL(r) + '/actions/runs/' + r.runId + '/attempts/' + r.runAttempt));
        source.append(links);
        for (const missing of unavailable.filter(missing => missing.report === r.report)) source.append(failureNote(missing));
        reportLinks.append(source);
      }
      details.append(reportLinks);
      for (const rows of evidenceGroups(values)) {
        const first = rows[0], common = sharedFields(rows, ['wayLabel', 'createdAt', 'origin', 'phase', 'variant', 'count']);
        const qualified = rows.every(numeric), group = e('section', 'list-evidence-group');
        group.dataset.evidenceSnapshot = first.snapshot; group.dataset.evidenceSet = first.set;
        group.append(e('h3', '', first.snapshot));
        const context = e('div', 'list-case-context');
        for (const text of [common.createdAt ? date(first) + ' UTC' : '', common.wayLabel, common.origin, common.phase,
          common.variant && common.variant.toLowerCase() !== common.wayLabel?.toLowerCase() ? 'Variant: ' + common.variant : '',
          Object.hasOwn(common, 'count') ? common.count + ' samples per task' : '', qualified ? 'All captures qualified' : ''])
          if (text) context.append(e('span', '', text));
        group.append(context);
        const links = e('div', 'list-identity list-evidence-links');
        for (const [kind, href] of Object.entries(first.evidence)) links.append(link({snapshot: 'Sealed snapshot', suite: 'Suite', hashes: 'Checksums'}[kind] || kind, path(href)));
        group.append(links);
        const wrap = e('div', 'list-table-wrap'), table = e('table', 'list-evidence-table'), head = e('tr');
        table.dataset.allQualified = String(qualified);
        for (const text of ['Tool / source', rows.some(r => observedRange(r)) ? 'Median / observed range' : 'Median', qualified ? 'Pin' : 'Qualification / pin']) head.append(e('th', '', text));
        const thead = e('thead'); thead.append(head); table.append(thead); const body = e('tbody');
        for (const r of rows) {
          const tr = e('tr'), a = e('td'), b = e('td'), c = e('td'); tr.dataset.evidenceRecord = r.id;
          a.append(e('div', '', r.toolLabel + (common.wayLabel ? '' : ' / ' + r.wayLabel)), compactIdentity(r));
          const notes = [];
          for (const field of ['phase', 'variant', 'origin']) if (!Object.hasOwn(common, field) && r[field]) notes.push(r[field]);
          if (!Object.hasOwn(common, 'createdAt')) notes.push(date(r));
          if (notes.length) a.append(e('div', 'list-row-note', notes.join(' · ')));
          b.append(e('div', '', format(r.median, r.unit)));
          if (observedRange(r)) b.append(e('div', 'list-row-note', observedRange(r)));
          if (!Object.hasOwn(common, 'count')) b.append(e('div', 'list-row-note', r.count + ' samples'));
          if (!qualified) c.append(e('div', 'list-meta', numeric(r) ? 'Qualified' : r.reason || 'Unqualified'));
          if (!r.historyQualified && r.historyReason) c.append(e('div', 'list-row-note', r.historyReason));
          c.append(pinButton(r)); tr.append(a, b, c); body.append(tr);
        }
        table.append(body); wrap.append(table); group.append(wrap); details.append(group);
      }
      if (row) {
        for (const r of unavailable.filter(r => !reports.has(r.report))) details.append(failureNote(r));
        const metadata = e('details', 'list-metadata'); metadata.append(e('summary', '', 'Workload and matching capture metadata'));
        metadata.append(e('pre', '', JSON.stringify({workload: row.item.metadata, captures: row.contexts.filter(Boolean).map(c => ({id: c.id, metadata: c.metadata, implementation: c.implementation}))}, null, 2)));
        details.append(metadata);
      }
      return details;
    }
    function comparePanel(host, values, reference, kind, referenceKey, draws, allowedReferences = null) {
      viewFeatures[kind] = true;
      const ref = lookup.get(reference), refs = allowedReferences || values.filter(r => numeric(r) && (kind !== 'paired' || r.median > 0));
      const effective = ref && refs.some(r => r.id === ref.id) ? ref : refs[0];
      const results = values.map((r, idx) => ({r, idx, pair: kind === 'paired' && effective ? paired(model.comparisons, effective, r) : null}))
        .sort((a, b) => (numeric(b.r) ? 1 : 0) - (numeric(a.r) ? 1 : 0) || a.idx - b.idx);
      const domain = results.filter(({r}) => numeric(r)).map(({r, pair}) => kind === 'paired' ? pair?.ratio : r.median).filter(finite);
      if (kind === 'paired') domain.push(1);
      const list = e('div', 'list-comparison');
      for (const {r, pair} of results) {
        const available = numeric(r);
        const row = e('div', 'list-comparison-row' + (available ? '' : ' list-comparison-row-unavailable')); row.dataset.displayedRecord = r.id;
        const active = pair?.status === 'reference', canReference = kind === 'paired' && refs.some(ref => ref.id === r.id);
        if (canReference) { row.dataset.listReferenceRow = r.id; row.dataset.referenceKey = referenceKey; }
        if (active) row.classList.add('list-is-reference');
        const tool = r.toolLabel + (values.every(a => a.wayLabel === values[0].wayLabel) ? '' : ' / ' + r.wayLabel);
        const name = e('div', 'list-row-name'), title = canReference ? button(tool, 'listUseReference', r.id, 'explorer-quiet list-reference-choice') : e('span', 'list-record-label', tool);
        if (canReference) {
          title.dataset.referenceKey = referenceKey; title.setAttribute('aria-pressed', String(active));
          title.setAttribute('aria-label', 'Use ' + label(r) + ' as 1× reference');
        }
        name.append(title, compactIdentity(r));
        if (!values.every(a => date(a) === date(values[0]))) name.append(e('span', 'list-row-note', date(r)));
        if (active) name.append(e('span', 'list-ref-badge', '1× ref'));
        else if (r.phase && r.variant) name.append(e('span', 'list-row-note', r.variant === 'baseline' ? 'paired base' : r.variant));
        const value = kind === 'paired' ? pair?.ratio : r.median, plot = e('div', 'list-inline-plot');
        const ratio = e('div', 'list-row-ratio', kind === 'paired' && finite(value) ? multiplier(value) : '');
        const rank = kind === 'paired' && finite(value) && !active ? ((r.direction === 'higher' ? value > 1 : value < 1) ? 'better' : value === 1 ? 'same' : 'worse') : '';
        if (rank) ratio.dataset.rank = rank;
        const median = e('div', 'list-row-median', format(r.median, r.unit));
        if (kind !== 'paired') median.classList.add('list-absolute-value');
        row.append(name, plot, ratio, median, pinButton(r));
        const genericReason = /^(Unqualified or incomplete measurement|Incomplete or unavailable measurement|Unqualified measurement)$/i;
        if (kind === 'paired' && !finite(value)) {
          if (pair?.reason && !genericReason.test(pair.reason)) row.append(e('p', 'list-row-warning', pair.reason));
        } else if (!available) {
          if (r.reason && !genericReason.test(r.reason)) row.append(e('p', 'list-row-warning', r.reason));
        }
        list.append(row);
        if (available) draws.push(() => chart(plot, box => drawInlineComparison(box, value, domain, kind, rank)));
      }
      host.append(list);
      if (kind === 'absolute') host.append(e('p', 'list-chart-caption', 'Independent captures · no paired multiplier'));
    }
    function historyPanels(host, values, row, metricKey, draws) {
      viewFeatures.history = true;
      const histories = new Map();
      for (const r of values.filter(r => r.history)) { const k = implementation(r); if (!histories.has(k)) histories.set(k, []); histories.get(k).push(r); }
      if (!histories.size) { host.append(e('p', 'list-meta', 'No candidate discovery history for this measurement. Baselines and confirmation remain in Compare and Evidence.')); return; }
      const grid = e('div', 'list-histories');
      for (const [impl, captures] of histories) {
        const rows = ordered(captures), selectionKey = key(row.item) + metricKey + impl;
        const selected = rows.find(r => r.id === state.choices[selectionKey]) || rows.at(-1), first = rows[0];
        const panel = e('section', 'list-history'), heading = e('div', 'list-history-name');
        panel.dataset.selectedRecord = selected.id;
        const title = first.toolLabel + (values.every(r => r.wayLabel === first.wayLabel) ? '' : ' / ' + first.wayLabel) +
          (values.some(r => r.tool === first.tool && r.way === first.way && r.capture !== first.capture) ? ' · ' + first.capture : '');
        heading.append(e('h3', '', title));
        if (!coveredProposal(selected)) heading.append(compactIdentity(selected, false));
        if (rows.length === 1) {
          // One retained capture has no history line: a compact row, not a one-point sparkline.
          const single = e('section', 'list-history list-compact-single'); single.dataset.selectedRecord = selected.id;
          const value = e('div', 'list-history-value');
          value.append(e('div', 'list-current-value', format(selected.median, selected.unit)));
          if (observedRange(selected)) value.append(e('span', 'list-row-note', observedRange(selected)));
          value.append(e('span', 'list-row-note', date(selected)));
          if (!selected.historyQualified) value.append(e('span', 'list-row-warning', selected.historyReason || 'Unqualified history point'));
          single.append(heading, value, pinButton(selected)); grid.append(single); continue;
        }
        if (captures.some(r => r.proposed)) viewFeatures.proposal = true;
        if (segments(rows, model.unavailable, records).runners.length) viewFeatures.runners = true;
        const plot = e('div', 'list-history-plot');
        const value = e('div', 'list-history-value');
        value.append(e('div', 'list-current-value', format(selected.median, selected.unit)));
        if (!coveredProposal(selected) || date(selected) !== proposalDate) value.append(e('span', 'list-row-note', date(selected)));
        if (!selected.historyQualified) value.append(e('span', 'list-row-warning', selected.historyReason || 'Unqualified history point'));
        panel.append(heading, plot, value, pinButton(selected));
        if (model.unavailable.some(a => a.benchmark === first.benchmark && a.case === first.case && a.engine === first.tool && stamp(a) >= stamp(rows.at(-1))))
          panel.append(e('p', 'list-row-warning', 'Later capture unavailable · showing an earlier measurement'));
        grid.append(panel); draws.push(() => chart(plot, box => drawHistory(box, rows, selected.id, true)));
      }
      host.append(grid);
    }
    function casePanel(row, draws) {
      const item = row.item, caseKey = key(item), values = matchingRecords(records, row), panel = e('article', 'list-case');
      panel.dataset.listCase = caseKey; panel.dataset.benchmark = item.benchmark_id; panel.dataset.case = item.case_id || '';
      const heading = e('div', 'list-case-heading'), title = e('h2', '', item.benchmark_title);
      heading.append(title); const tags = e('div', 'list-tags');
      for (const tag of new Set([...(item.tags || []), ...(Array.isArray(item.metadata?.topic) ? item.metadata.topic : [])])) tags.append(button('#' + tag, 'listTag', tag, 'explorer-quiet'));
      if (item.case_id !== item.benchmark_title) title.append(e('span', 'list-workload', item.case_id || 'Workload not declared'));
      panel.append(heading);
      if (!values.length) { panel.append(e('p', 'list-meta', item.planned ? 'No measurements yet. This benchmark is registered for capture.' : 'No measured values match this configuration.'), evidence([], row)); return panel; }
      const metrics = [...new Map(values.map(r => [measurement(r), r])).entries()];
      const params = new URLSearchParams(location.search);
      const parsed = name => { try { const v = JSON.parse(params.get(name)); return Array.isArray(v) ? v : []; } catch { return []; } };
      const legacyView = parsed('view'), legacyRef = parsed('reference');
      const legacyMetric = params.get('metric') || legacyView[2], legacyScope = params.get('scope') || legacyView[4], legacyUnit = params.get('unit') || legacyView[3];
      const legacyContract = params.get('contract') || legacyView[6], legacyDirection = params.get('direction') || legacyView[5];
      const legacy = values.find(r => r.metric === legacyMetric && (!legacyScope || r.scope === legacyScope) && (!legacyUnit || r.unit === legacyUnit) &&
        (!legacyContract || r.contract === legacyContract) && (!legacyDirection || r.direction === legacyDirection));
      const legacyReferenceMatches = r => r.snapshot === legacyRef[0] && r.tool === legacyRef[1] && r.variant === legacyRef[2] &&
        (!legacyRef[3] || r.way === legacyRef[3]) && (!legacyRef[4] || r.versionId === legacyRef[4]);
      const chosen = metrics.find(([k]) => k === state.metrics[caseKey]) || metrics.find(([, r]) => legacy && measurement(r) === measurement(legacy)) ||
        metrics.find(([, r]) => r.metric === item.default_metric) || metrics[0];
      const metricKey = chosen[0], current = values.filter(r => measurement(r) === metricKey), first = current[0];
      if (legacy) state.metrics[caseKey] = metricKey;
      const context = e('div', 'list-case-context');
      context.append(e('span', '', first.metricLabel));
      if (first.direction === 'higher') context.append(e('span', '', 'Higher is better'));
      if (current.every(r => r.wayLabel === first.wayLabel) && first.wayLabel && first.wayLabel !== 'Native') context.append(e('span', '', first.wayLabel));
      panel.append(context);
      const optionsPanel = e('details', 'list-options'); optionsPanel.dataset.listOptions = caseKey; optionsPanel.open = openOptions.has(caseKey);
      optionsPanel.append(e('summary', '', 'Options'));
      if (metrics.length > 1) optionsPanel.append(select('Measurement', 'listMetric', caseKey, metrics.map(([k, r]) => [k, r.metricLabel + ' · ' + r.unit + (metrics.some(([other, v]) => other !== k && v.metric === r.metric) ? ' · ' + r.scope + ' · ' + r.contract : '')]), metricKey));
      optionsPanel.append(e('p', 'list-meta', first.scope), e('p', 'list-meta', 'Contract: ' + first.contract), tags);
      if (state.view === 'history') historyPanels(panel, current, row, metricKey, draws);
      else {
        const options = [...new Set(current.map(r => r.set))].map(id => sets.get(id));
        const setKey = caseKey + metricKey, requested = params.get('set') || (typeof legacyView[1] === 'string' ? legacyView[1] : '');
        const selected = options.find(s => s.id === state.sets[setKey]) || options.find(s => s.id === requested) ||
          options.find(s => (!requested || s.report === requested) && current.some(r => r.set === s.id && r.snapshot === legacyRef[0])) || options.find(s => s.report === requested) ||
          [...options].reverse().find(s => s.phase !== 'confirmation') || options.at(-1);
        const setId = state.sets[setKey] === 'independent' ? 'independent' : selected.id;
        if (requested && options.some(s => s.id === requested || s.report === requested) && !state.sets[setKey]) state.sets[setKey] = selected.id;
        if (requested && !options.some(s => s.id === requested || s.report === requested)) panel.append(e('p', 'list-meta', 'The requested comparison is unavailable in this catalog. Choose a retained set below.'));
        optionsPanel.append(select('Recorded comparison set', 'listSet', setKey, [...options.map(s => [s.id, s.label]), ['independent', 'Latest available · independent captures']], setId));
        const capture = current.find(r => r.set === setId);
        context.append(e('span', '', setId === 'independent' ? 'Latest available' : date(capture) + (selected.phase ? ' · ' + selected.phase : '')));
        let displayed = current.filter(r => r.set === setId);
        if (setId === 'independent') {
          const latest = new Map(); for (const r of ordered(current.filter(r => r.history))) latest.set(implementation(r), r); displayed = [...latest.values()];
        }
        const refKey = setKey + setId;
        const reference = displayed.find(r => r.id === state.references[refKey]) || displayed.find(legacyReferenceMatches) || displayed.find(r => r.variant === 'baseline') || displayed.find(numeric) || displayed[0];
        if (legacyRef.length && reference && legacyReferenceMatches(reference)) state.references[refKey] = reference.id;
        if (legacyRef.length && !displayed.some(legacyReferenceMatches)) panel.append(e('p', 'list-meta', 'The requested reference is unavailable in this selection. Choose a retained reference.'));
        const kind = setId === 'independent' ? 'absolute' : 'paired';
        const eligible = displayed.filter(r => numeric(r) && (kind !== 'paired' || r.median > 0));
        const effective = eligible.find(r => r.id === reference?.id) || eligible[0];
        const identity = comparisonKey(displayed, effective?.id, kind), duplicate = identity === pinnedComparison;
        if (duplicate) {
          const notice = e('div', 'list-duplicate'); notice.append(link('Shown in pinned comparison ↑', '#list-pins'),
            button(expandedComparisons.has(identity) ? 'Hide here' : 'Show here', 'listExpandComparison', identity, 'explorer-quiet'));
          if (expandedComparisons.has(identity)) panel.append(notice);
          else { panel.classList.add('list-case-pinned'); context.remove(); heading.append(notice); }
        }
        if (!duplicate || expandedComparisons.has(identity)) comparePanel(panel, displayed, effective?.id, kind, refKey, draws);
      }
      const footer = e('div', 'list-case-footer'); footer.append(optionsPanel, evidence(current, row));
      const rep = current.every(r => r.report === first.report) && path(first.report);
      if (rep) { const repLink = link('Full report ↗', rep); repLink.className = 'list-case-report-link'; footer.append(repLink); }
      panel.append(footer); return panel;
    }
    function pinDetails(r, draws, shared) {
      const options = e('div', 'list-pin-details'); options.hidden = !openOptions.has('pin:' + r.id);
      options.id = 'pin-details-' + (r.shortId || state.pins.indexOf(r.id));
      const captured = [];
      if (!shared.createdAt) captured.push('Captured ' + (Number.isFinite(stamp(r)) ? r.createdAt : 'date unavailable'));
      if (!shared.origin && r.origin) captured.push(r.origin);
      if (captured.length) options.append(e('p', 'list-meta', captured.join(' · ')));
      if (!shared.qualified || !shared.count) options.append(e('p', 'list-meta', (numeric(r) ? 'Qualified' : r.reason || 'Unqualified') +
        (shared.count ? '' : ' · ' + r.count + ' samples')));
      if (!r.historyQualified && r.historyReason) options.append(e('p', 'list-meta', r.historyReason));
      const repository = sourceURL(r), links = e('div', 'list-identity');
      if (repository && r.pr && !r.pulls?.includes(r.pr)) links.append(link('Capture PR #' + r.pr, repository + '/pull/' + r.pr));
      if (repository && r.runId) links.append(link('Run ' + r.runId + '/' + r.runAttempt, repository + '/actions/runs/' + r.runId + '/attempts/' + r.runAttempt));
      if (!shared.report) links.append(link('Report and evidence', path(r.report)));
      if (links.childNodes.length) options.append(links);
      const available = records.filter(a => key(a) === key(r) && a.tool === r.tool && a.way === r.way && a.repository === r.repository);
      const metrics = [...new Map(available.map(a => [measurement(a), a])).entries()];
      const draft = pinEditors.get(r.id) || {metric: measurement(r), capture: r.id};
      const captures = ordered(available.filter(a => measurement(a) === draft.metric));
      const selected = captures.find(a => a.id === draft.capture) || captures.at(-1);
      if (metrics.length > 1) options.append(select('Measurement to add', 'listPinMetric', r.id, metrics.map(([mk, a]) => [mk, a.metricLabel + ' · ' + a.unit + ' · ' + a.scope + ' · ' + a.contract]), draft.metric));
      if (captures.length > 1) options.append(select('Capture to add', 'listPinCapture', r.id, captures.map(a => [a.id,
        a.version + ' · ' + date(a) + (a.proposed ? ' · Proposed PR #' + a.pr : '') + (a.phase ? ' · ' + a.phase + ' / ' + a.variant : '') + ' · ' + format(a.median, a.unit)]), selected.id));
      if (selected && !state.pins.includes(selected.id)) {
        if (captures.length === 1) {
          const preview = [];
          if (selected.version !== r.version) preview.push(selected.version);
          if (date(selected) !== date(r)) preview.push(date(selected));
          preview.push(format(selected.median, selected.unit)); options.append(e('p', 'list-meta list-capture-preview', preview.join(' · ')));
        }
        options.append(pinButton(selected));
      }
      const history = captures.filter(a => a.history && implementation(a) === implementation(selected || r));
      if (history.length > 1) {
        const plot = e('div', 'list-detail-history'); options.append(plot);
        if (!options.hidden) {
          viewFeatures.history = true;
          if (history.some(r => r.proposed)) viewFeatures.proposal = true;
          if (segments(history, model.unavailable, records).runners.length) viewFeatures.runners = true;
        }
        draws.push(() => chart(plot, box => drawHistory(box, history, selected?.id)));
      }
      options.append(button('Show recorded comparison', 'listShowSet', r.id, 'explorer-quiet'));
      return options;
    }
    function pinGroup(values, draws) {
      const first = values[0], group = e('section', 'list-pin-group');
      const same = field => values.every(r => r[field] === first[field]);
      const shared = Object.fromEntries(['wayLabel', 'count', 'report', 'createdAt', 'origin', 'phase', 'variant'].map(field => [field, same(field)]));
      shared.date = values.every(r => date(r) === date(first)); shared.qualified = values.every(numeric);
      group.dataset.pinMeasurement = measurement(first);
      const context = e('div', 'list-case-context');
      for (const text of [metricTitle(first), shared.wayLabel ? first.wayLabel : '', shared.date ? date(first) : '',
        shared.phase && first.phase ? first.phase + (shared.variant && first.variant ? ' / ' + first.variant : '') : ''])
        if (text) context.append(e('span', '', text));
      const headings = e('div', 'list-pin-columns'); headings.append(context, e('span', 'list-row-note',
        values.some(r => numeric(r) && r.min !== r.max) ? 'Median / observed range' : 'Median')); group.append(headings);
      for (const r of values) {
        const row = e('article', 'list-pin-row'); row.dataset.pinnedRecord = r.id;
        const choose = e('label', 'list-pin-check'), check = e('input');
        check.type = 'checkbox'; check.checked = state.selected.includes(r.id); check.dataset.listSelected = r.id; check.dataset.listControl = 'listSelected:' + r.id;
        check.setAttribute('aria-label', 'Include ' + label(r) + ' in comparison'); choose.append(check);
        const identity = e('div', 'list-pin-row-identity');
        identity.append(e('span', 'list-record-label', r.toolLabel + (shared.wayLabel ? '' : ' / ' + r.wayLabel)), compactIdentity(r));
        const notes = [];
        if (!shared.date) notes.push(date(r));
        if (!shared.phase && r.phase) notes.push(r.phase);
        if (!shared.variant && r.variant) notes.push(r.variant === 'baseline' ? 'paired base' : r.variant);
        if (values.some(a => a.tool === r.tool && a.way === r.way && a.capture !== r.capture)) notes.push(r.capture);
        if (notes.length) identity.append(e('span', 'list-row-note', notes.join(' · ')));
        const value = e('div', 'list-pin-row-value'); value.append(e('div', 'list-current-value', format(r.median, r.unit)));
        if (observedRange(r)) value.append(e('span', 'list-row-note', observedRange(r)));
        else if (!numeric(r)) identity.append(e('span', 'list-row-warning', r.reason || 'Unqualified or incomplete measurement'));
        const details = pinDetails(r, draws, shared), toggle = button('Details', 'listPinDetails', r.id, 'explorer-quiet list-pin-detail-toggle');
        toggle.setAttribute('aria-expanded', String(!details.hidden)); toggle.setAttribute('aria-controls', details.id);
        const remove = button('×', 'listPin', r.id, 'explorer-quiet list-unpin'); remove.setAttribute('aria-label', 'Unpin ' + label(r));
        row.append(choose, identity, value, toggle, remove, details); group.append(row);
      }
      const details = e('details', 'list-options'); details.dataset.listOptions = 'group:' + key(first) + measurement(first);
      details.open = openOptions.has(details.dataset.listOptions); details.append(e('summary', '', 'Measurement and evidence'));
      details.append(e('p', 'list-meta', first.scope), e('p', 'list-meta', 'Contract: ' + first.contract + ' · ' +
        (first.direction === 'higher' ? 'Higher' : 'Lower') + ' is better' + (shared.qualified ? ' · Qualified' : '') + (shared.count ? ' · ' + first.count + ' samples per capture' : '') +
        '.'));
      const captured = [];
      if (shared.createdAt && first.createdAt) captured.push('Captured ' + first.createdAt);
      if (shared.origin && first.origin) captured.push(first.origin);
      if (captured.length) details.append(e('p', 'list-meta', captured.join(' · ')));
      if (shared.report) details.append(link('Report and evidence', path(first.report)));
      group.append(details); return group;
    }
    function renderPins(draws) {
      board.hidden = !state.pins.length && !state.error;
      const jump = byId('list-pin-jump'); jump.hidden = board.hidden;
      jump.textContent = state.pins.length ? 'Pinned (' + state.pins.length + ') ↑' : 'Pin issue ↑';
      if (board.hidden) { board.replaceChildren(); return; }
      board.replaceChildren(); const selected = state.pins.filter(id => state.selected.includes(id)).map(id => lookup.get(id));
      const ready = readiness(selected, model.comparisons); if (!ready.ready) state.compare = false;
      const heading = e('div', 'list-pin-heading'), actions = e('div', 'list-pin-actions');
      heading.append(e('h2', '', state.pins.length ? 'Pinned measurements (' + state.pins.length + ')' : 'Pinned measurements'));
      if (state.pins.length > 1 && selected.length !== state.pins.length) actions.append(e('span', 'list-meta', selected.length + ' of ' + state.pins.length + ' selected'));
      const compare = button(state.compare ? 'Back to separate panels' : 'Compare selection', 'listComparePins', 'true', 'explorer-button explorer-primary');
      compare.disabled = !state.compare && !ready.ready; if (state.pins.length > 1) actions.append(compare); heading.append(actions); board.append(heading);
      if (state.error || state.pins.length > 1 && !ready.ready) board.append(e('p', 'list-pin-status', state.error || ready.message));
      if (state.compare) {
        const ref = ready.references.find(r => r.id === state.pinReference) || ready.references.find(r => r.variant === 'baseline') || ready.references[0];
        pinnedComparison = comparisonKey(selected, ref?.id, ready.kind);
        board.append(e('h3', '', workloadTitle(selected[0])));
        const common = sharedFields(selected, ['wayLabel']), context = e('div', 'list-case-context');
        for (const text of [metricTitle(selected[0]), (selected[0].direction === 'higher' ? 'Higher' : 'Lower') + ' is better', common.wayLabel,
          selected.every(r => date(r) === date(selected[0])) ? date(selected[0]) : '']) if (text) context.append(e('span', '', text));
        board.append(context);
        comparePanel(board, selected, ref?.id, ready.kind, 'pins', draws, ready.references); board.append(evidence(selected));
      } else {
        const groups = new Map();
        for (const id of state.pins) {
          const r = lookup.get(id), workload = key(r), metric = measurement(r);
          if (!groups.has(workload)) groups.set(workload, new Map());
          const metrics = groups.get(workload); if (!metrics.has(metric)) metrics.set(metric, []); metrics.get(metric).push(r);
        }
        for (const metrics of groups.values()) {
          const workload = e('section', 'list-pin-workload'); workload.append(e('h3', '', workloadTitle(metrics.values().next().value[0])));
          for (const values of metrics.values()) workload.append(pinGroup(values, draws)); board.append(workload);
        }
      }
    }
    function renderHelp() {
      const help = byId('list-help'), content = byId('list-help-content'); content.replaceChildren();
      help.hidden = !Object.keys(viewFeatures).length;
      if (viewFeatures.history) content.append(e('p', 'list-meta', 'Each tool has its own capture order and scale. Select a point to choose its capture.'));
      if (viewFeatures.paired) content.append(e('p', 'list-meta', 'Paired charts show retained multipliers on a logarithmic scale. Select a tool or point to set the 1× reference.'));
      if (viewFeatures.absolute) content.append(e('p', 'list-meta', 'Independent captures show absolute values and have no paired multiplier.'));
      const legend = [];
      if (viewFeatures.proposal) legend.push('◇ Proposed PR');
      if (viewFeatures.runners) legend.push('Dotted connector: runner changed');
      if (legend.length) content.append(e('p', 'list-meta', legend.join(' · ')));
      content.append(e('p', 'list-meta', 'Ranges show observed min–max, not confidence intervals. Capture dates are not commit dates.'));
    }
    // Unified CI overview (History view). It selects and plots frozen chainIndex,
    // pairedRatio and median values; it never chains, divides or averages them.
    const DISCLOSURE = {
      index: 'Each line multiplies qualified same-runner candidate/baseline ratios. Each segment starts at 1× for its measured baseline. Gaps and measurement changes restart the index. The index is descriptive. No direct end-to-end measurement or confidence interval is implied.',
      step: 'Each point is the recorded median candidate/baseline ratio from paired discovery rounds in one run. Gate outcomes and confirmation measurements are available in Evidence.',
      raw: 'Absolute candidate medians vary with runner hardware. Dotted lines indicate runner changes. Ranges show observed minimum and maximum values.',
      within: 'LTD and CFF were measured at the same commit. These ratios compare implementations and are excluded from the accumulated index.'};
    const overview = {locked: '', hover: '', focus: '', preset: 'top', sort: {col: 'index', dir: 'desc'}, details: new Set(), previewApplied: false,
      // `armed` is an explicit pin-placement mode; chart clicks otherwise only inspect runs.
      micro: {a: '', b: '', armed: ''}, touch: false};
    const cmpState = {study: '', caseId: '', metric: '', refId: '', loopCell: '',
      view: new URLSearchParams(location.search).get('layout') === 'matrix' ? 'matrix' : 'cards'};
    let cmpLive = null;
    const EXPLORER_PAGE = 20;
    let explorerLimit = EXPLORER_PAGE, explorerQuerySig = '';
    let currentPage = '', explicitPage = new URLSearchParams(location.search).get('page') || '';
    function resolvePage() {
      const p = new URLSearchParams(location.search);
      if (['ci', 'comparisons', 'explorer'].includes(explicitPage)) return explicitPage;
      if (p.get('q') || p.get('filters') || p.get('group') || state.pins.length > 0) return 'explorer';
      if (isPreview || state.tag === 'gammaloop-ci' || (state.benchmark && families[state.benchmark] === 'gammaloop-ci')) {
        return state.viewExplicit && state.view === 'compare' ? 'explorer' : 'ci';
      }
      // `layout=matrix` only exists on Tool Comparisons; an unscoped `tab=compare` is the
      // Comparisons entry URL, not an Explorer request.
      if (p.get('layout') === 'matrix') return 'comparisons';
      if (state.tag === 'graphs-diagrams' || (state.benchmark && families[state.benchmark] === 'graphs-diagrams') ||
        (!state.tag && !state.benchmark && (!state.viewExplicit || state.view === 'compare'))) {
        return 'comparisons';
      }
      return 'explorer';
    }
    function syncHeaderNav(page) {
      currentPage = page;
      root.dataset.page = page;
      for (const a of document.querySelectorAll('[data-nav-page]')) {
        if (a.dataset.navPage === page) a.setAttribute('aria-current', 'page');
        else a.removeAttribute('aria-current');
      }
      const h1 = root.querySelector('.explorer-heading h1'), sub = byId('explorer-count');
      const actions = root.querySelector('.explorer-heading-actions');
      let openExp = actions?.querySelector('.explorer-open-link');
      if (actions && !openExp) {
        openExp = button('Explorer →', 'navSwitch', 'explorer', 'explorer-open-link');
        actions.prepend(openExp);
      }
      if (h1) h1.textContent = page === 'ci' ? 'GammaLoop CI' : page === 'comparisons' ? 'Tool Comparisons' : 'Explorer';
      if (sub && page === 'ci') sub.textContent = isPreview ? 'PR comparison against main' : '';
      if (sub && page === 'comparisons') sub.textContent = '';
    }
    let savedExplorerTag = '';
    const leaveExplorer = () => { if (activePage() === 'explorer') savedExplorerTag = state.tag || ''; };
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && overview.micro.armed) {
        event.preventDefault();
        overviewLive?.micro?.arm('');
      }
    });
    document.addEventListener('click', event => {
      const nav = event.target.closest('a[data-nav-page]');
      if (!nav || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = nav.dataset.navPage;
      if (!['ci', 'comparisons', 'explorer'].includes(target)) return;
      event.preventDefault();
      leaveExplorer();
      explicitPage = target;
      if (target === 'ci') { state.tag = 'gammaloop-ci'; state.benchmark = state.case = ''; state.view = 'history'; state.viewExplicit = false; state.trend = isPreview ? 'step' : 'index'; state.trendExplicit = false; }
      else if (target === 'comparisons') { state.tag = ''; state.benchmark = state.case = ''; state.view = 'compare'; state.viewExplicit = false; }
      else { state.tag = savedExplorerTag; state.benchmark = state.case = ''; }
      // One new history entry for the destination (remember() writes `page`). The entry being
      // left is never rewritten, so Back restores it — and its scope — exactly.
      remember(); refresh();
      const mob = nav.closest('details.portal-mobile-menu'); if (mob) mob.open = false;
    });
    let overviewLive = null, overviewDefaultKey = '', overviewKeys = [];
    const styles = seriesStyles(records.filter(r => ciRecord(r) && kindOf(r) !== 'unavailable').map(workloadKey));
    const seriesColor = wk => 'var(--series-' + (styles.get(wk)?.color ?? 0) + ')';
    const isCommit = value => /^[a-f0-9]{40}$/i.test(value || '');
    const ratioText = v => finite(v) ? multiplier(v) : '—';
    const stepText = v => {
      if (!finite(v)) return '—';
      const pct = (v - 1) * 100;
      return Math.abs(pct) < .05 ? '±0%' : (pct > 0 ? '+' : '−') + Math.abs(pct).toLocaleString(undefined, {maximumFractionDigits: 1}) + '%';
    };
    const deltaClass = (v, direction) => { const rank = deltaRank(v, direction); return rank ? 'delta-' + rank : ''; };
    const glyphNode = (markup, label = '') => {
      const n = e('span', 'topo-glyph-wrap'); n.innerHTML = markup; // Static SVG from topoGlyph/orderGlyph only.
      if (label) n.title = label; return n;
    };
    const columnLabel = c => c.proposed ? '◇ PR #' + c.pr : (isCommit(c.commit) ? c.commit.slice(0, 7) : 'Run ' + c.runId) +
      (Number(c.runAttempt) > 1 ? ' · attempt ' + c.runAttempt : '');
    function overviewHost() {
      let host = byId('list-overview');
      if (!host) {
        host = e('section', 'list-overview'); host.id = 'list-overview'; host.hidden = true;
        host.setAttribute('aria-label', 'CI history overview'); byId('explorer-results').before(host);
      }
      return host;
    }
    function selectMeasurement(k) {
      let parsed; try { parsed = JSON.parse(k); } catch { return; }
      if (!Array.isArray(parsed) || typeof parsed[0] !== 'string') return;
      if (k === overviewDefaultKey) { state.historyMetric = ''; state.historyMeasurement = ''; return; }
      state.historyMetric = parsed[0];
      state.historyMeasurement = records.some(r => r.metric === parsed[0] && measurement(r) !== k) ? JSON.stringify(parsed.slice(1)) : '';
    }
    function defaultOption(options, rows) {
      const tally = new Map();
      for (const row of rows) {
        const metric = defaultMetrics[row.item.benchmark_id] || row.item.default_metric;
        if (metric) tally.set(metric, (tally.get(metric) || 0) + 1);
      }
      const chained = options.filter(o => o.chained), preferred = [...tally.entries()].sort((a, b) => b[1] - a[1]).map(([metric]) => metric);
      for (const metric of [...preferred, 'generation_seconds']) { const found = chained.find(o => o.metric === metric); if (found) return found; }
      return chained[0] || options[0];
    }
    function runDetails(r) {
      const nodes = [], repository = sourceURL(r), dl = e('dl', 'ci-details-grid');
      const add = (term, content) => {
        dl.append(e('dt', '', term));
        const dd = e('dd');
        if (typeof content === 'string') dd.textContent = content;
        else if (Array.isArray(content)) dd.append(...content);
        else dd.append(content);
        dl.append(dd);
      };
      const shaNodes = value => {
        const items = [e('code', '', value)];
        if (repository && isCommit(value)) items.push(' ', link('View commit ↗', repository + '/commit/' + value));
        return items;
      };
      const commitItems = shaNodes(r.commit || r.version);
      if (repository && r.pulls?.length) for (const pr of r.pulls) commitItems.push(' · ', link('PR #' + pr, repository + '/pull/' + pr));
      add('Commit', commitItems);
      if (r.baselineCommit) add('Measured baseline', shaNodes(r.baselineCommit));
      const pair = model.comparisons.find(p => p.candidate === r.id && p.status === 'comparable');
      const status = [date(r) + (Number.isFinite(stamp(r)) ? ' UTC' : '')];
      if (pair?.count) status.push(pair.count + ' paired rounds');
      status.push(numeric(r) ? 'Qualified' : r.reason || 'Unqualified');
      if (!r.historyQualified && r.historyReason) status.push(r.historyReason);
      add('Capture', status.join(' · '));
      if (r.runnerLabel) add('Runner', r.runnerLabel);
      if (r.chainSegment) add('Index segment', 'Anchored at ' + (r.chainAnchor ? r.chainAnchor.slice(0, 7) : 'unrecorded baseline') +
        (Number.isInteger(r.chainLength) ? ' · step ' + r.chainLength : '') + (finite(r.chainIndex) ? ' · index ' + multiplier(r.chainIndex) : '') +
        (r.chainBreak ? ' · restarted (' + r.chainBreak + ')' : ''));
      else if (kindOf(r) === 'within-commit') add('Comparison', DISCLOSURE.within);
      nodes.push(dl);
      const links = e('div', 'ci-details-links');
      if (path(r.report)) links.append(link('Retained report ↗', path(r.report)));
      if (path(r.evidence?.snapshot)) links.append(link('Sealed snapshot', path(r.evidence.snapshot)));
      if (repository && hasRun(r)) links.append(link('Actions run ↗', repository + '/actions/runs/' + r.runId + '/attempts/' + r.runAttempt));
      if (links.childNodes.length) nodes.push(links);
      return nodes;
    }
    function renderOverview(host, ciRows, draws, valuesOf) {
      host.replaceChildren(); overviewLive = null;
      const all = new Map();
      for (const row of ciRows) {
        const values = valuesOf(row).filter(r => ciRecord(r) && kindOf(r) !== 'unavailable');
        if (values.length) all.set(workloadKey(row.item), {row, values});
      }
      const options = overviewMetrics([...all.values()].flatMap(w => w.values));
      if (!options.length) { host.hidden = true; return; }
      host.hidden = false;
      const fallback = defaultOption(options, [...all.values()].map(w => w.row)); overviewDefaultKey = fallback.key;
      const named = options.filter(o => o.metric === state.historyMetric);
      const option = named.find(o => JSON.stringify(JSON.parse(o.key).slice(1)) === state.historyMeasurement) || named[0] || fallback;
      const unit = option.record.unit, direction = option.record.direction, mode = TRENDS.includes(state.trend) ? state.trend : 'index';
      const title = w => w.values?.length ? workloadTitle(w.values[0]) : (w.row?.item?.title || w.wk);
      const workloads = [...all.entries()].map(([wk, w]) => ({wk, row: w.row, values: ordered(w.values.filter(r => measurement(r) === option.key))}))
        .filter(w => w.values.length).sort((a, b) => title(a).localeCompare(title(b), 'en', {numeric: true}) || a.wk.localeCompare(b.wk));
      const revision = workloads.filter(w => w.values.some(r => kindOf(r) === 'revision' && !r.proposed));
      const withinAll = [...all.entries()].filter(([, w]) => w.values.some(r => kindOf(r) === 'within-commit'));
      const isolated = all.has(state.isolatedWorkload) ? state.isolatedWorkload : '';
      const isolatedWithin = Boolean(isolated) && !revision.some(w => w.wk === isolated) && withinAll.some(([wk]) => wk === isolated);
      const withinValues = isolatedWithin ? ordered(all.get(isolated).values.filter(r => kindOf(r) === 'within-commit' && measurement(r) === option.key)) : [];
      const table = isolatedWithin ? (withinValues.length ? [{wk: isolated, row: all.get(isolated).row, values: withinValues}] : []) : revision;
      overviewKeys = table.map(w => w.wk);
      const latestRecord = w => w.values.filter(r => !r.proposed).at(-1) || w.values.at(-1);
      const topMoverKeys = () => {
        const scored = table.map(w => {
          const r = latestRecord(w);
          const v = mode === 'step' ? r?.pairedRatio : (finite(r?.chainIndex) ? r.chainIndex : r?.pairedRatio);
          return {wk: w.wk, score: finite(v) && v > 0 ? Math.abs(Math.log(v)) : -1};
        }).sort((a, b) => b.score - a.score || a.wk.localeCompare(b.wk));
        return scored.slice(0, Math.min(4, scored.length)).map(s => s.wk);
      };
      const hasManualVis = Boolean(isolated) || state.hiddenWorkloads.some(k => overviewKeys.includes(k));
      if (hasManualVis) overview.preset = 'custom';
      else if (overview.preset === 'custom') overview.preset = 'top';
      const activeTop = overview.preset === 'top' && !hasManualVis && table.length > 4 && !isolatedWithin;
      const topSet = new Set(activeTop ? topMoverKeys() : []);
      const visible = table.filter(w => isolated ? w.wk === isolated : activeTop ? topSet.has(w.wk) : !state.hiddenWorkloads.includes(w.wk));
      const columns = runColumns((visible.length ? visible : table).flatMap(w => w.values));
      const series = visible.map(w => ({...w, ...seriesPoints(w.values, columns, mode, {withinCommit: isolatedWithin})}));
      if (isPreview && !overview.previewApplied) {
        overview.previewApplied = true;
        const candidate = columns.filter(c => c.proposed && (!proposal || c.commit === proposal)).at(-1) || columns.filter(c => c.proposed).at(-1);
        if (candidate) overview.locked = candidate.key;
      }
      if (!columns.some(c => c.key === overview.locked)) overview.locked = '';
      if (!columns.some(c => c.key === overview.hover)) overview.hover = '';

      // Plain-English metric tabs (Generation · Evaluation · Build · Memory) + sub-pills for implementations.
      const shortGroup = g => g === 'Generation time' ? 'Generation' : g === 'Evaluator runtime' ? 'Evaluation' : g === 'Evaluator build' ? 'Build' : g === 'Peak RAM' ? 'Memory' : g;
      const byGroup = new Map();
      for (const o of options) { if (!byGroup.has(o.group)) byGroup.set(o.group, []); byGroup.get(o.group).push(o); }
      const metricBar = e('div', 'ci-metric-bar'), metricTabs = e('div', 'ci-metric-tabs');
      metricTabs.setAttribute('role', 'group'); metricTabs.setAttribute('aria-label', 'Metric category');
      for (const [grp, opts] of byGroup) {
        const isCurrent = grp === option.group;
        const firstOpt = opts.find(o => o.chained) || opts[0];
        const tab = button(shortGroup(grp), 'overviewMetricTab', firstOpt.key, 'ci-metric-tab');
        tab.setAttribute('aria-pressed', String(isCurrent));
        metricTabs.append(tab);
      }
      const modeControls = e('div', 'ci-metric-controls');
      const modes = e('div', 'overview-modes'); modes.setAttribute('role', 'group'); modes.setAttribute('aria-label', 'Chart mode');
      for (const [m, text] of [['index', 'Trend'], ['step', 'Per commit'], ['raw', /^bytes/.test(unit) ? 'Raw MB' : 'Raw time']]) {
        const b = button(text, 'trendMode', m, 'explorer-button'); b.setAttribute('aria-pressed', String(mode === m)); modes.append(b);
      }
      modeControls.append(modes);
      metricBar.append(metricTabs, modeControls);

      // A synchronized programmatic <select data-overview-metric> for scripts and tests. The
      // visible metric tabs are the interface, so it stays out of tab order and the a11y tree.
      const metricSelect = e('select', 'explorer-visually-hidden');
      metricSelect.dataset.overviewMetric = 'history';
      metricSelect.tabIndex = -1; metricSelect.setAttribute('aria-hidden', 'true');
      metricSelect.setAttribute('aria-label', 'History measurement');
      for (const o of options) { const ch = e('option', '', o.label); ch.value = o.key; metricSelect.append(ch); }
      metricSelect.value = option.key;
      metricBar.append(metricSelect);

      let subBar = null;
      const activeGroupOpts = byGroup.get(option.group) || [];
      if (activeGroupOpts.length > 1) {
        subBar = e('div', 'ci-submetric-bar');
        subBar.setAttribute('role', 'group'); subBar.setAttribute('aria-label', 'Evaluator implementation');
        subBar.append(e('span', 'ci-submetric-label', 'Evaluator:'));
        for (const o of activeGroupOpts) {
          const shortLbl = metricGroup(o.metric).label;
          const pill = button(shortLbl, 'overviewMetricTab', o.key, 'ci-pill');
          pill.setAttribute('aria-pressed', String(o.key === option.key));
          subBar.append(pill);
        }
      }

      const chartHeader = e('div', 'ci-chart-header');
      const chartSub = mode === 'index' ? 'Relative to segment start' :
        mode === 'step' ? 'Per-commit change' :
        (/^bytes/.test(unit) ? 'Peak memory' : 'Wall time') + ' · varies by runner CPU';
      chartHeader.append(e('span', 'ci-chart-subtitle', chartSub));
      if (table.length > 4 && !isolatedWithin) {
        const presets = e('div', 'ci-chart-presets');
        const bTop = button('Top 4 movers', 'overviewPreset', 'top', 'ci-pill'); bTop.setAttribute('aria-pressed', String(activeTop));
        const bAll = button('All (' + table.length + ')', 'overviewPreset', 'all', 'ci-pill'); bAll.setAttribute('aria-pressed', String(!activeTop && visible.length === table.length));
        presets.append(bTop, bAll);
        if (isolated) { const bClear = button('Show all', 'overviewShowAll', 'true', 'ci-pill'); presets.append(bClear); }
        chartHeader.append(presets);
      } else if (isolated || state.hiddenWorkloads.some(k => overviewKeys.includes(k))) {
        chartHeader.append(button('Show all', 'overviewShowAll', 'true', 'ci-pill'));
      }

      const nav = e('div', 'overview-run-nav'); nav.setAttribute('role', 'group'); nav.setAttribute('aria-label', 'Run selection');
      const prev = button('←', 'overviewStep', '-1', 'explorer-quiet'), next = button('→', 'overviewStep', '1', 'explorer-quiet');
      prev.setAttribute('aria-label', 'Previous run'); next.setAttribute('aria-label', 'Next run');
      const runSelect = e('select'); runSelect.dataset.overviewRunSelect = 'run'; runSelect.dataset.listControl = 'overviewRunSelect:run';
      runSelect.setAttribute('aria-label', 'Selected run');
      const latestChoice = e('option', '', 'Latest commit'); latestChoice.value = ''; runSelect.append(latestChoice);
      for (const c of columns) { const choice = e('option', '', columnLabel(c) + ' · ' + date(c)); choice.value = c.key; runSelect.append(choice); }
      nav.append(prev, runSelect, next);

      let withinSection = null;
      if (withinAll.length) {
        withinSection = e('section', 'ci-within-commit');
        withinSection.append(e('h3', '', 'Same-commit comparisons'));
        for (const [wk, w] of withinAll) {
          const values = w.values.filter(r => kindOf(r) === 'within-commit');
          const preferred = defaultMetrics[w.row.item.benchmark_id] || w.row.item.default_metric;
          const pool = [values.filter(r => measurement(r) === option.key), values.filter(r => r.metric === preferred), values.filter(r => measurement(r) === measurement(values[0]))].find(list => list.length);
          const chosen = ordered(pool), latest = chosen.filter(r => !r.proposed).at(-1) || chosen.at(-1);
          const item = e('div', 'ci-within-row'); item.dataset.workload = wk;
          const name = e('div', 'list-row-name'), heading = e('span', 'ci-within-title');
          heading.append(glyphNode(topoGlyph(w.row.item.case_id || w.row.item.benchmark_id)), e('span', 'ci-workload-title', workloadTitle(latest)));
          name.append(heading, e('span', 'list-row-note', metricTitle(latest) + ' · ' + date(latest)));
          const ratio = e('div', 'list-current-value ' + deltaClass(latest.pairedRatio, latest.direction), ratioText(latest.pairedRatio));
          ratio.title = 'Latest recorded within-commit median ratio';
          const view = button('View ratio history', 'overviewWithin', wk, 'explorer-quiet'); view.dataset.withinMeasurement = measurement(latest);
          view.setAttribute('aria-pressed', String(isolatedWithin && isolated === wk));
          item.append(name, ratio, view);
          if (path(latest.report)) item.append(link('Evidence', path(latest.report)));
          withinSection.append(item);
        }
      }
      if (!table.length) { host.append(metricBar); if (subBar) host.append(subBar); if (withinSection) host.append(withinSection); return; }

      const wrap = e('div', 'overview-chart-wrap'); wrap.tabIndex = 0; wrap.setAttribute('role', 'group');
      wrap.setAttribute('aria-label', 'CI run chart. Left and Right arrows choose a run; Escape returns to the latest run. Use Pin as A or Pin as B below the chart to compare runs in the Commit Microscope.');
      const tooltip = e('div', 'overview-tooltip'); tooltip.hidden = true;
      const inspector = e('div', 'overview-inspector'); inspector.setAttribute('aria-live', 'polite');
      const about = e('details', 'overview-about');
      about.append(e('summary', '', 'Methodology'));
      const aboutBody = e('div');
      if (isolatedWithin) aboutBody.append(e('p', '', DISCLOSURE.within));
      aboutBody.append(e('p', '', DISCLOSURE[mode]));
      about.append(aboutBody);

      const sparkSvg = w => {
        const pts = seriesPoints(w.values, columns, 'index', {withinCommit: isolatedWithin});
        const sv = svgNode('svg', {viewBox: '0 0 84 24', width: 84, height: 24, class: 'ci-sparkline', 'aria-hidden': 'true'});
        if (pts.points.length < 2) return sv;
        const vals = pts.points.map(p => Math.log(Math.max(1e-6, p.value)));
        const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals), span = Math.max(0.08, hi - lo);
        const sy = v => 21 - ((v - lo) / span) * 18;
        const sx = i => 2 + (columns.length > 1 ? (i / (columns.length - 1)) * 80 : 40);
        sv.append(svgNode('line', {x1: 2, x2: 82, y1: sy(0), y2: sy(0), class: 'ci-sparkline-base'}));
        const d = pts.lines.map(([a, b]) => `M${sx(a.column.index).toFixed(1)} ${sy(Math.log(a.value)).toFixed(1)}L${sx(b.column.index).toFixed(1)} ${sy(Math.log(b.value)).toFixed(1)}`).join('');
        if (d) sv.append(svgNode('path', {d, class: 'ci-sparkline-line', style: 'stroke:' + seriesColor(w.wk)}));
        return sv;
      };

      const tableWrap = e('div', 'list-table-wrap'), tbl = e('table', 'ci-workload-table'), thead = e('thead'), headRow = e('tr'), body = e('tbody');
      const colgroup = e('colgroup');
      for (const cls of ['col-check', 'col-workload', 'col-spark', 'col-latest', 'col-step', 'col-index', 'col-actions']) colgroup.append(e('col', cls));
      const sortHead = (colKey, text, numericCol) => {
        const th = e('th', numericCol ? 'is-numeric' : ''); th.scope = 'col';
        const active = overview.sort.col === colKey;
        th.setAttribute('aria-sort', active ? (overview.sort.dir === 'asc' ? 'ascending' : 'descending') : 'none');
        const b = button(text + (active ? (overview.sort.dir === 'asc' ? ' ↑' : ' ↓') : ''), 'overviewSort', colKey, 'ci-sort-btn');
        th.append(b); return {th, btn: b};
      };
      const hCheck = e('th', '', 'Plot'); hCheck.scope = 'col';
      const hWorkload = sortHead('workload', 'Benchmark', false);
      const hSpark = e('th', 'is-numeric', 'History'); hSpark.scope = 'col';
      const hLatest = sortHead('latest', 'Current', true);
      const hStep = sortHead('step', 'Last commit', true);
      const hIndex = sortHead('index', 'Trend', true);
      const hActions = e('th', 'is-numeric', ''); hActions.scope = 'col';
      headRow.append(hCheck, hWorkload.th, hSpark, hLatest.th, hStep.th, hIndex.th, hActions);
      thead.append(headRow); tbl.append(colgroup, thead, body); tableWrap.append(tbl);
      const live = [];
      table.forEach((w, i) => {
        const shown = visible.includes(w), style = styles.get(w.wk) || {color: 0, shape: 'circle'};
        const tr = e('tr', 'ci-workload-row'); tr.dataset.workload = w.wk; if (!shown) tr.dataset.hidden = 'true';
        const c0 = e('td'), check = e('input'); check.type = 'checkbox'; check.checked = shown;
        check.dataset.overviewVisible = w.wk; check.dataset.listControl = 'overviewVisible:' + w.wk;
        check.setAttribute('aria-label', 'Show ' + title(w) + ' in chart'); c0.append(check);
        const c1 = e('td', 'ci-workload-name'), nameInner = e('div', 'ci-workload-name-inner'), swatch = e('span', 'series-swatch');
        swatch.style.background = seriesColor(w.wk); swatch.dataset.shape = style.shape; swatch.setAttribute('aria-hidden', 'true');
        const nameBtn = button(title(w), 'overviewOnly', w.wk, 'ci-workload-label');
        nameBtn.title = isolated === w.wk ? 'Click to show all' : 'Click to solo ' + title(w);
        const only = button(isolated === w.wk ? 'All' : 'Only', 'overviewOnly', w.wk, 'ci-workload-only');
        only.setAttribute('aria-pressed', String(isolated === w.wk));
        only.setAttribute('aria-label', isolated === w.wk ? 'Show all workloads' : 'Show only ' + title(w));
        nameInner.append(swatch, glyphNode(topoGlyph(w.row.item.case_id || w.row.item.benchmark_id)), nameBtn, only); c1.append(nameInner);
        const cSpark = e('td', 'ci-spark'); cSpark.append(sparkSvg(w));
        const cLatest = e('td', 'ci-latest'), cStep = e('td', 'ci-step'), cIndex = e('td', 'ci-index'), cActions = e('td', 'ci-actions'), actInner = e('div', 'ci-actions-inner'), pinSlot = e('span', 'ci-pin-slot');
        cLatest.dataset.label = 'Current'; cStep.dataset.label = 'Commit'; cIndex.dataset.label = 'Trend';
        const detailsId = 'ci-workload-details-' + i, toggle = button('Details', 'overviewDetails', w.wk, 'explorer-quiet');
        toggle.setAttribute('aria-controls', detailsId); toggle.setAttribute('aria-expanded', String(overview.details.has(w.wk)));
        if (currentPage === 'explorer') actInner.append(pinSlot);
        actInner.append(toggle); cActions.append(actInner); tr.append(c0, c1, cSpark, cLatest, cStep, cIndex, cActions);
        const detailRow = e('tr', 'ci-workload-details'); detailRow.id = detailsId; detailRow.dataset.workload = w.wk;
        detailRow.hidden = !overview.details.has(w.wk);
        const cell = e('td'), run = e('div', 'ci-workload-run'); cell.colSpan = 7;
        cell.append(run, evidence(valuesOf(w.row).filter(r => measurement(r) === option.key), w.row)); detailRow.append(cell);
        body.append(tr, detailRow); live.push({w, tr, toggle, cIndex, cStep, cLatest, pinSlot, run, detailRow, name: title(w)});
      });

      const latestColumn = columns.filter(c => !c.proposed).at(-1) || columns.at(-1);
      const sampleFor = k => { for (const w of table) { const r = w.values.find(r => runKey(r) === k); if (r) return r; } return null; };
      const recordAt = (w, k) => { const hits = w.values.filter(r => runKey(r) === k); return hits.length === 1 ? hits[0] : null; };
      function sortTable(column) {
        const {col, dir} = overview.sort, sign = dir === 'asc' ? 1 : -1;
        const val = row => {
          const r = column ? recordAt(row.w, column.key) : latestRecord(row.w);
          if (col === 'workload') return row.name;
          if (!r) return null;
          if (col === 'index') return kindOf(r) === 'within-commit' ? null : (finite(r.chainIndex) ? r.chainIndex : null);
          if (col === 'step') return finite(r.pairedRatio) ? r.pairedRatio : null;
          return numeric(r) ? r.median : null;
        };
        const orderedRows = [...live].sort((a, b) => {
          const va = val(a), vb = val(b);
          if (col === 'workload') return sign * (va.localeCompare(vb, 'en', {numeric: true}) || a.w.wk.localeCompare(b.w.wk));
          if (va === null && vb === null) return a.name.localeCompare(b.name, 'en', {numeric: true});
          if (va === null) return 1;
          if (vb === null) return -1;
          return sign * (va - vb) || a.name.localeCompare(b.name, 'en', {numeric: true});
        });
        for (const row of orderedRows) body.append(row.tr, row.detailRow);
      }
      const trendLabel = v => !finite(v) ? '—' : v >= 2 || v <= 0.5 ? multiplier(v) : stepText(v);
      function update() {
        const active = overview.locked || overview.hover, column = columns.find(c => c.key === active), shown = column || latestColumn;
        inspector.classList.toggle('is-locked', Boolean(overview.locked));
        inspector.replaceChildren();
        const meta = e('div', 'overview-inspector-meta'), controls = e('div', 'overview-inspector-controls');
        if (shown) {
          const sample = sampleFor(shown.key), repository = sample && sourceURL(sample);
          meta.append(e('strong', '', overview.locked ? 'Locked commit' : column ? 'Commit' : 'Latest commit'));
          if (sample) meta.append(compactIdentity(sample));
          meta.append(e('span', 'overview-inspector-note', date(shown)));
          const runText = 'Run ' + shown.runId + (Number(shown.runAttempt) > 1 ? ' #' + shown.runAttempt : '');
          meta.append(repository ? link(runText, repository + '/actions/runs/' + shown.runId + '/attempts/' + shown.runAttempt) : e('span', '', runText));
          if (sample?.runnerLabel) meta.append(e('span', 'overview-inspector-note', sample.runnerLabel.split(' · ')[0]));
          controls.append(nav, overview.locked ? button('Latest', 'overviewUnlock', 'true', 'overview-lock-btn') :
            button('Lock', 'overviewLock', shown.key, 'overview-lock-btn'));
          // Explicit Microscope placement, separate from run inspection.
          if (microscope && microColumns.some(c => c.key === shown.key)) for (const pin of ['a', 'b']) {
            const letter = pin.toUpperCase(), place = button('Pin as ' + letter, 'microSet' + letter, shown.key, 'overview-lock-btn overview-pin-btn');
            place.setAttribute('aria-pressed', String(micro[pin] === shown.key));
            place.setAttribute('aria-label', 'Pin ' + columnLabel(shown) + ' as Commit Microscope run ' + letter);
            controls.append(place);
          }
        }
        inspector.append(meta, controls);
        hLatest.btn.textContent = (column ? 'Median' : 'Current') + (overview.sort.col === 'latest' ? (overview.sort.dir === 'asc' ? ' ↑' : ' ↓') : '');
        runSelect.value = overview.locked;
        for (const row of live) {
          const r = column ? recordAt(row.w, column.key) : latestRecord(row.w);
          const set = (cell, text, cls, note) => { cell.textContent = text; cell.className = cell.className.split(' ')[0] + (cls ? ' ' + cls : ''); cell.title = note || ''; };
          if (!r) { set(row.cIndex, '—'); set(row.cStep, '—'); set(row.cLatest, '—', '', 'No retained measurement in this run'); }
          else {
            set(row.cIndex, kindOf(r) === 'within-commit' ? 'Excluded' : trendLabel(r.chainIndex), kindOf(r) === 'within-commit' ? '' : deltaClass(r.chainIndex, r.direction),
              kindOf(r) === 'within-commit' ? 'Within-commit comparisons are excluded from the accumulated index' :
              (finite(r.chainIndex) ? multiplier(r.chainIndex) + ' vs segment baseline ' + (r.chainAnchor ? r.chainAnchor.slice(0, 7) : '') : '') + (r.chainBreak ? ' · restarted: ' + r.chainBreak : ''));
            set(row.cStep, stepText(r.pairedRatio), deltaClass(r.pairedRatio, r.direction), finite(r.pairedRatio) ? multiplier(r.pairedRatio) + ' vs previous commit (same runner)' : '');
            set(row.cLatest, numeric(r) ? format(r.median, r.unit) : r.reason || 'Unqualified', '', observedRange(r) ? 'Observed ' + observedRange(r) : '');
          }
          row.pinSlot.replaceChildren(...(r ? [pinButton(r)] : []));
          row.run.replaceChildren(...(r ? runDetails(r) : [e('p', 'list-meta', 'No retained measurement for this workload in the selected run.')]));
        }
        sortTable(column);
        wrap._crosshair?.(active);
      }
      function setFocus(wk) {
        overview.focus = wk;
        for (const node of host.querySelectorAll('.overview-line, .overview-marker, .overview-runner-line, .overview-proposal-line, .ci-workload-row')) {
          const own = node.closest('[data-workload]')?.dataset.workload;
          node.classList.toggle('is-focused', Boolean(wk) && own === wk); node.classList.toggle('is-dimmed', Boolean(wk) && own !== wk);
        }
        for (const node of host.querySelectorAll('.overview-direct-label, .overview-range')) {
          const own = node.closest('[data-workload]')?.dataset.workload;
          node.setAttribute('display', own === wk || series.length === 1 ? 'inline' : 'none');
        }
      }
      const lock = k => { overview.locked = columns.some(c => c.key === k) ? k : ''; overview.hover = ''; update(); };
      function stepRun(delta) {
        if (!columns.length) return;
        const current = columns.findIndex(c => c.key === overview.locked), base = current >= 0 ? current : latestColumn.index;
        lock(columns[Math.min(columns.length - 1, Math.max(0, base + delta))].key);
      }
      const keys = event => {
        if (event.target.localName === 'select') return;
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); stepRun(event.key === 'ArrowLeft' ? -1 : 1); }
        else if (event.key === 'Escape' && overview.micro.armed && microscope) { event.preventDefault(); overviewLive?.micro?.arm(''); }
        else if (event.key === 'Escape' && overview.locked) { event.preventDefault(); lock(''); }
        else if (event.key === 'Enter' && event.target === wrap && microscope && overview.micro.armed) {
          event.preventDefault(); overviewLive?.micro?.place(overview.locked || overview.hover || latestColumn?.key);
        }
      };
      wrap.addEventListener('keydown', keys); nav.addEventListener('keydown', keys);
      tbl.addEventListener('pointerover', event => { const tr = event.target.closest('tr[data-workload]'); if (tr && tr.dataset.workload !== overview.focus) setFocus(tr.dataset.workload); });
      tbl.addEventListener('pointerleave', () => setFocus(''));
      tbl.addEventListener('focusin', event => { const tr = event.target.closest('tr[data-workload]'); if (tr) setFocus(tr.dataset.workload); });
      tbl.addEventListener('focusout', event => { if (!tbl.contains(event.relatedTarget)) setFocus(''); });
      overviewLive = {update, lock, stepRun,
        toggleDetails: wk => {
          const row = live.find(row => row.w.wk === wk); if (!row) return;
          if (overview.details.has(wk)) overview.details.delete(wk); else overview.details.add(wk);
          row.detailRow.hidden = !overview.details.has(wk); row.toggle.setAttribute('aria-expanded', String(!row.detailRow.hidden));
        },
        openEvidence: wk => {
          const node = live.find(row => row.w.wk === wk)?.detailRow.querySelector('[data-list-evidence]'); if (!node) return;
          node.open = true; openEvidence.add(node.dataset.listEvidence); node.scrollIntoView({block: 'nearest'});
        }};

      // Commit Microscope: two pinned CI runs, A → B, across every workload of this measurement.
      // Columns come from the whole table, so chart presets never change what can be pinned.
      const microColumns = runColumns(table.flatMap(w => w.values)), micro = overview.micro;
      if (!microColumns.some(c => c.key === micro.a) || !microColumns.some(c => c.key === micro.b))
        [micro.a, micro.b] = microscopeDefaults(microColumns, isPreview);
      const microscope = microColumns.length > 1 ? e('section', 'ci-microscope') : null;
      const pickers = {}, microNote = e('p', 'ci-micro-note'), microBody = e('tbody');
      const reproCode = e('code', 'ci-repro-code'), reproCopy = button('Copy', 'microCopy', 'true', 'ci-pin-action ci-repro-copy');
      let copyTimer = 0;
      if (microscope) {
        microscope.setAttribute('aria-label', 'Commit Microscope');
        const head = e('div', 'ci-micro-head'), controls = e('div', 'ci-micro-controls');
        controls.setAttribute('role', 'group'); controls.setAttribute('aria-label', 'Compared CI runs');
        for (const pin of ['a', 'b']) {
          const letter = pin.toUpperCase(), picker = e('div', 'ci-pin-picker');
          const target = button(letter, 'microTarget', pin, 'ci-pin-target');
          target.title = 'Placement mode: the next chart click places pin ' + letter;
          target.setAttribute('aria-label', 'Place pin ' + letter + ' with the next chart click');
          const choice = e('select', 'ci-pin-select'); choice.dataset.microPin = pin; choice.dataset.listControl = 'microPin:' + pin;
          choice.setAttribute('aria-label', 'Pin ' + letter + ' run');
          for (const c of microColumns) { const option = e('option', '', columnLabel(c) + ' · ' + date(c)); option.value = c.key; choice.append(option); }
          picker.append(target, choice); pickers[pin] = {target, choice};
          if (pin === 'b') controls.append(e('span', 'ci-pin-arrow', '→'));
          controls.append(picker);
        }
        controls.append(button('Swap', 'microSwap', 'true', 'ci-pin-action'), button('Reset', 'microReset', 'true', 'ci-pin-action'));
        head.append(e('h3', '', 'Commit Microscope'), controls);
        const microWrap = e('div', 'list-table-wrap ci-micro-wrap'), microTable = e('table', 'ci-micro-table'), headRow = e('tr'), microHead = e('thead');
        for (const [text, cls] of [['Benchmark', ''], ['A', 'is-numeric'], ['B', 'is-numeric'], ['B vs A', 'is-numeric']]) {
          const th = e('th', cls, text); th.scope = 'col'; headRow.append(th);
        }
        microHead.append(headRow); microTable.append(microHead, microBody); microWrap.append(microTable);
        const repro = e('div', 'ci-repro');
        reproCopy.setAttribute('aria-live', 'polite'); reproCopy.setAttribute('aria-label', 'Copy reproduction command');
        repro.append(e('span', 'ci-repro-label', 'repro'), reproCode, reproCopy);
        microscope.append(head, microNote, microWrap, repro);
      }
      function renderMicroscope() {
        if (!microscope) return;
        const colA = microColumns.find(c => c.key === micro.a), colB = microColumns.find(c => c.key === micro.b);
        for (const pin of ['a', 'b']) {
          pickers[pin].choice.value = micro[pin];
          pickers[pin].target.setAttribute('aria-pressed', String(micro.armed === pin));
        }
        microNote.replaceChildren();
        for (const [letter, c] of [['A', colA], ['B', colB]]) {
          const tag = e('span', 'ci-micro-pin');
          tag.append(e('b', 'ci-pin-badge', letter), e('code', '', c ? columnLabel(c) : '—'), e('span', '', c ? date(c) : ''));
          microNote.append(tag);
        }
        if (micro.armed) microNote.append(e('span', 'ci-micro-armed', 'Placing pin ' + micro.armed.toUpperCase() + ': click a run in the chart · Esc cancels'));
        microNote.append(e('span', 'ci-micro-metric', metricTitle(option.record)));
        const rank = row => row.ratio === null ? -1 : Math.abs(Math.log(row.ratio));
        const rows = microscopeRows(table, micro.a, micro.b, pairedBaseline).map(row => ({...row, name: title(table.find(w => w.wk === row.wk))}))
          .sort((p, q) => rank(q) - rank(p) || p.name.localeCompare(q.name, 'en', {numeric: true}));
        microBody.replaceChildren();
        for (const row of rows) {
          const w = table.find(item => item.wk === row.wk), tr = e('tr'); tr.dataset.workload = row.wk;
          const name = e('th'), inner = e('span', 'ci-micro-name'); name.scope = 'row';
          const swatch = e('span', 'series-swatch'); swatch.style.background = seriesColor(row.wk); swatch.setAttribute('aria-hidden', 'true');
          swatch.dataset.shape = (styles.get(row.wk) || {shape: 'circle'}).shape;
          inner.append(swatch, glyphNode(topoGlyph(w.row.item.case_id || w.row.item.benchmark_id)), e('span', '', row.name)); name.append(inner);
          const cell = (r, note = '', extra = '') => {
            const td = e('td', 'is-numeric');
            if (!r) { td.textContent = '—'; td.title = 'No retained measurement in this run'; }
            else if (numeric(r)) {
              td.append(e('span', '', format(r.median, r.unit)));
              if (note) td.append(e('small', 'ci-micro-source', note));
              td.title = r.median + ' ' + r.unit + (observedRange(r) ? ' · observed ' + observedRange(r) : '') + extra;
            }
            else { td.append(e('span', 'list-row-note', r.reason || 'Unqualified')); }
            return td;
          };
          // Paired rows show B's frozen same-run baseline (measured at A's commit) in the A
          // column, so both displayed medians come from the run the paired delta describes.
          const aCell = row.source === 'paired' && row.base
            ? cell(row.base, 'paired base', ' · same-run baseline at A’s commit, measured in B’s run' +
              (row.a && numeric(row.a) ? '; A’s own run median ' + format(row.a.median, row.a.unit) : ''))
            : cell(row.a, row.source === 'paired' ? 'own run' : '', row.source === 'paired' ? ' · A’s independent run median; B’s paired delta was measured against its own same-run baseline' : '');
          const delta = e('td', 'is-numeric ci-micro-delta');
          if (row.ratio === null) { delta.textContent = '—'; delta.title = 'No comparable values in both runs'; }
          else {
            const credible = row.source !== 'unpaired' || row.sameContext;
            const kind = credible ? deltaRank(row.ratio, (row.b || row.a).direction) : 'neutral';
            if (kind) delta.classList.add('delta-' + kind);
            const big = row.ratio >= 2 || row.ratio <= .5;
            delta.append(e('span', 'ci-micro-pct', big ? multiplier(row.ratio) : stepText(row.ratio)));
            if (row.source === 'paired') delta.append(e('small', 'ci-micro-source', 'paired'));
            // A stored boundary reason ("Config changed", "Workload and corpus changed") names
            // what moved; other chain-break reasons describe B's chain, not A → B.
            const reason = row.change === 'config' ? (/ changed$/.test(row.b?.chainBreak || '') ? row.b.chainBreak : 'config changed') : '';
            const badge = {runner: 'runner changed', config: 'config changed', unknown: 'context differs'}[row.change] || '';
            if (row.source === 'unpaired') {
              delta.append(e('small', 'ci-micro-source', 'unpaired'));
              if (badge) delta.append(e('small', 'ci-micro-source ci-micro-change', badge));
            }
            const why = row.change === 'runner' ? '; only the runner host differs' : row.change === 'config' ? '; measurement configuration differs (' + reason + ')' :
              row.change === 'unknown' ? '; measurement context differs' : ' on matching measurement context';
            delta.title = multiplier(row.ratio) + ' · ' + (row.source === 'paired' ? 'recorded paired median ratio: B was measured against a same-run baseline at A’s commit' :
              row.source === 'same' ? 'same run' : 'quotient of independent medians' + why);
          }
          tr.append(name, aCell, cell(row.b), delta); microBody.append(tr);
        }
        const command = reproCommand(colA, colB);
        reproCode.textContent = command || 'Reproduction needs two full commit SHAs.';
        reproCopy.disabled = !command; reproCopy.textContent = 'Copy'; clearTimeout(copyTimer);
      }
      const microRedraw = () => { renderMicroscope(); if (wrap._visible !== false) wrap._draw?.(); };
      overviewLive.micro = {
        // Toggle placement mode for one pin; the chart tooltip discloses it while armed.
        arm: pin => { micro.armed = ['a', 'b'].includes(pin) && micro.armed !== pin ? pin : ''; renderMicroscope(); update(); },
        place: k => {
          if (!micro.armed || !microColumns.some(c => c.key === k)) return;
          micro[micro.armed] = k; micro.armed = ''; microRedraw(); update();
        },
        set: (pin, k) => { if (!['a', 'b'].includes(pin) || !microColumns.some(c => c.key === k)) return; micro[pin] = k; micro.armed = ''; microRedraw(); update(); },
        swap: () => { [micro.a, micro.b] = [micro.b, micro.a]; microRedraw(); update(); },
        reset: () => { [micro.a, micro.b] = microscopeDefaults(microColumns, isPreview); micro.armed = ''; microRedraw(); update(); },
        copy: async () => {
          const command = reproCode.textContent; let copied = false;
          if (reproCopy.disabled) return;
          try { await navigator.clipboard.writeText(command); copied = true; } catch {
            const selection = getSelection(); selection.selectAllChildren(reproCode);
            try { copied = document.execCommand('copy'); } catch { copied = false; }
            if (copied) selection.removeAllRanges();
          }
          reproCopy.textContent = copied ? 'Copied' : 'Copy manually';
          clearTimeout(copyTimer); copyTimer = setTimeout(() => { reproCopy.textContent = 'Copy'; }, 1800);
        }};

      function draw(box) {
        const height = 300, ratioMode = mode !== 'raw';
        const chartTitle = isolatedWithin && mode === 'step' ? 'Within-commit step ratios by CI run (log scale)' : mode === 'index' ? 'Chained paired index by CI run (log scale)' :
          mode === 'step' ? 'Step ratio by CI run (log scale)' : (/^bytes/.test(unit) ? 'Raw memory' : 'Raw time') + ' by CI run';
        const {n, width} = svg(box, height, chartTitle); n.setAttribute('class', 'overview-svg');
        const showRightLabels = width >= 680 && series.length > 0 && series.length <= 5;
        const right = width - (showRightLabels ? 222 : 18), top = 20, bottom = height - 48;
        const values = series.flatMap(s => s.points.flatMap(p => ratioMode ? [p.value] : [p.value, p.r.min, p.r.max])).filter(finite);
        if (!values.length) {
          box.replaceChildren(e('p', 'overview-empty', mode === 'index' && isolatedWithin ? 'Within-commit comparisons are excluded from the accumulated index.' :
            visible.length ? 'No qualified points for this mode and measurement.' : 'No workloads selected. Use Show all or a checkbox below.'));
          box._crosshair = null; return;
        }
        const positive = values.filter(v => v > 0);
        let lo = ratioMode ? Math.min(1, ...positive) : Math.min(...values), hi = ratioMode ? Math.max(1, ...positive) : Math.max(...values);
        const log = ratioMode || (positive.length === values.length && lo > 0 && hi / lo > 10);
        const t = v => log ? Math.log(v) : v;
        let tlo = t(lo), thi = t(hi);
        if (ratioMode && thi - tlo < Math.log(1.25)) { const mid = (thi + tlo) / 2; tlo = mid - Math.log(1.25) / 2; thi = mid + Math.log(1.25) / 2; }
        const pad = (thi - tlo || Math.abs(thi) || 1) * .08; tlo -= pad; thi += pad;
        if (!log && lo >= 0) tlo = Math.max(0, tlo);
        const inverse = u => log ? Math.exp(u) : u;
        const ticks = ratioMode ? ratioTicks(Math.exp(tlo), Math.exp(thi)) : [0, 1, 2, 3].map(i => inverse(tlo + (thi - tlo) * (i + .5) / 4));
        const perSample = !ratioMode && unit === 's/sample';
        const tickText = v => ratioMode ? v.toLocaleString(undefined, {maximumSignificantDigits: 3}) + '×' : (perSample ? format(v, 's') : format(v, unit));
        const maxChars = Math.max(4, ...ticks.map(v => tickText(v).length));
        const left = Math.max(54, Math.min(Math.floor(width * 0.34), Math.ceil(maxChars * 7.2) + 14));
        const y = v => bottom - (t(v) - tlo) / (thi - tlo) * (bottom - top);
        const x = i => columns.length === 1 ? (left + right) / 2 : left + i * (right - left) / (columns.length - 1);
        for (const v of ticks) {
          n.append(svgNode('line', {x1: left, x2: right, y1: y(v), y2: y(v), class: 'overview-grid'}));
          n.append(svgNode('text', {x: left - 7, y: y(v) + 4, 'text-anchor': 'end'}, tickText(v)));
        }
        if (ratioMode) n.append(svgNode('line', {x1: left, x2: right, y1: y(1), y2: y(1), class: 'overview-baseline', 'stroke-dasharray': '6 4'}));
        const describe = (s, p) => `${title(s)} · ${columnLabel(p.column)} · ${date(p.r)} · ` + (mode === 'index' ? 'index ' + ratioText(p.value) :
          mode === 'step' ? stepText(p.value) + ' (' + ratioText(p.value) + ' recorded median ratio)' : format(p.value, unit) + (observedRange(p.r) ? ' · observed ' + observedRange(p.r) : '')) +
          (p.r.runnerLabel ? ' · ' + p.r.runnerLabel : '') + (p.r.chainBreak && p.r.chainLength === 1 ? ' · index restarted: ' + p.r.chainBreak : '');
        const pathOf = pairs => pairs.map(([p, q]) => `M${x(p.column.index)} ${y(p.value)}L${x(q.column.index)} ${y(q.value)}`).join('');
        for (const s of series) {
          const style = styles.get(s.wk) || {color: 0, shape: 'circle'}, color = seriesColor(s.wk), stroke = 'stroke:' + color;
          const g = svgNode('g', {'data-workload': s.wk, class: 'overview-series'});
          if (s.lines.length) g.append(svgNode('path', {d: pathOf(s.lines), class: 'overview-line', fill: 'none', 'stroke-width': mode === 'step' ? 1 : 2,
            ...(mode === 'step' ? {'stroke-opacity': .4} : {}), style: stroke}));
          if (s.runners.length) g.append(svgNode('path', {d: pathOf(s.runners), class: 'overview-runner-line', fill: 'none', 'stroke-width': 2, 'stroke-dasharray': '2 3', style: stroke}));
          if (s.proposals.length) g.append(svgNode('path', {d: pathOf(s.proposals), class: 'overview-proposal-line', fill: 'none', 'stroke-width': 1.5, 'stroke-dasharray': '5 4', style: stroke}));
          for (const p of s.points) {
            const cx = x(p.column.index), cy = y(p.value);
            if (mode === 'step') g.append(svgNode('line', {x1: cx, x2: cx, y1: y(1), y2: cy, class: 'overview-stem', 'stroke-width': 1.5, style: stroke}));
            if (mode === 'raw' && numeric(p.r) && p.r.min !== p.r.max) g.append(svgNode('line', {x1: cx, x2: cx, y1: y(p.r.min), y2: y(p.r.max), class: 'overview-range',
              'stroke-width': 1, style: stroke, display: series.length === 1 || overview.focus === s.wk ? 'inline' : 'none'}));
          }
          for (const p of s.starts) {
            const cx = x(p.column.index), mark = svgNode('g', {class: 'overview-anchor-mark'});
            mark.append(svgNode('title', {}, 'Index segment starts at 1× for measured baseline ' + (p.r.chainAnchor ? p.r.chainAnchor.slice(0, 7) : 'unrecorded') +
              (p.r.chainBreak ? ' · restarted: ' + p.r.chainBreak : '')));
            mark.append(svgNode('line', {x1: cx, x2: cx, y1: y(1), y2: y(p.value), 'stroke-width': 1, 'stroke-dasharray': '1 2', style: stroke}));
            mark.append(svgNode('circle', {cx, cy: y(1), r: 4, fill: 'none', 'stroke-width': 1.5, style: stroke}));
            g.append(mark);
          }
          const startCols = new Set(s.starts.map(p => p.column.key));
          const segEnds = new Set();
          s.points.forEach((p, idx) => {
            const prev = s.points[idx - 1], next = s.points[idx + 1];
            const linkedPrev = prev && s.lines.some(([a, b]) => a === prev && b === p);
            const linkedNext = next && s.lines.some(([a, b]) => a === p && b === next);
            if (!linkedPrev || !linkedNext) segEnds.add(p.column.key);
          });
          for (const p of s.points) {
            const cx = x(p.column.index), cy = y(p.value), proposed = p.column.proposed, size = proposed ? 5.5 : 3.5;
            const interior = mode !== 'step' && series.length > 1 && !proposed && !startCols.has(p.column.key) && !segEnds.has(p.column.key);
            const shape = proposed || style.shape === 'diamond'
              ? svgNode('path', {d: `M${cx} ${cy - size}l${size} ${size}l-${size} ${size}l-${size} -${size}Z`})
              : svgNode('circle', {cx, cy, r: proposed ? 4.5 : 3});
            shape.setAttribute('class', 'overview-marker' + (proposed ? ' overview-proposed' : '') + (interior ? ' overview-marker-interior' : ''));
            shape.setAttribute('data-run-key', p.column.key);
            shape.setAttribute('style', proposed ? stroke + ';fill:none' : 'fill:' + color + ';' + stroke);
            if (proposed) shape.setAttribute('stroke-width', '1.5');
            shape.append(svgNode('title', {}, describe(s, p))); g.append(shape);
          }
          const end = s.points.filter(p => !p.column.proposed).at(-1) || s.points.at(-1);
          if (end && !showRightLabels) g.append(svgNode('text', {x: x(end.column.index) - 6, y: y(end.value) - 9, 'text-anchor': 'end', class: 'overview-direct-label', style: 'fill:' + color,
            display: series.length === 1 || overview.focus === s.wk ? 'inline' : 'none'}, title(s) + ' · ' + (mode === 'step' ? stepText(end.value) : mode === 'index' ? trendLabel(end.value) : format(end.value, unit))));
          n.append(g);
        }
        if (showRightLabels) {
          const labels = series.map(s => {
            const end = s.points.filter(p => !p.column.proposed).at(-1) || s.points.at(-1);
            if (!end) return null;
            const shortName = title(s).length > 19 ? title(s).slice(0, 17) + '…' : title(s);
            const valStr = mode === 'step' ? stepText(end.value) : mode === 'index' ? trendLabel(end.value) : format(end.value, unit);
            return {wk: s.wk, color: seriesColor(s.wk), x: x(end.column.index) + 8, y: y(end.value) + 4, text: shortName + ' ' + valStr};
          }).filter(Boolean).sort((a, b) => a.y - b.y);
          for (let i = 1; i < labels.length; i++) if (labels[i].y - labels[i - 1].y < 16) labels[i].y = labels[i - 1].y + 16;
          for (const lb of labels) {
            const tx = svgNode('text', {x: lb.x, y: Math.min(bottom, lb.y), 'text-anchor': 'start', class: 'overview-direct-label', 'data-workload': lb.wk, style: 'fill:' + lb.color}, lb.text);
            n.append(tx);
          }
        }
        const spacing = columns.length > 1 ? (right - left) / (columns.length - 1) : Infinity, every = Math.max(1, Math.ceil(96 / spacing));
        columns.forEach((c, i) => {
          if (i % every && i !== columns.length - 1) return;
          if (i !== columns.length - 1 && columns.length - 1 - i < every && i !== 0) return;
          const anchor = columns.length === 1 ? 'middle' : i === 0 ? 'start' : i === columns.length - 1 ? 'end' : 'middle';
          const tick = svgNode('text', {x: x(i), y: bottom + 20, 'text-anchor': anchor});
          tick.append(svgNode('tspan', {x: x(i)}, columnLabel(c)), svgNode('tspan', {x: x(i), dy: 15}, date(c).replace(/ \d{4}$/, '')));
          n.append(tick);
        });
        // Commit Microscope pins A and B; one shared marker when both pin the same run.
        const pinned = [['A', micro.a], ['B', micro.b]].filter(([, k]) => microscope && columns.some(c => c.key === k));
        // Adjacent A/B flags (closer than 16px) are staggered apart so they never overlap;
        // the pin lines stay on their exact runs.
        const pinX = Object.fromEntries(pinned.map(([letter, k]) => [letter, x(columns.find(c => c.key === k).index)]));
        const shift = {A: 0, B: 0};
        if (micro.a !== micro.b && pinned.length === 2 && Math.abs(pinX.A - pinX.B) < 16) {
          const push = (16 - Math.abs(pinX.A - pinX.B)) / 2, sign = pinX.A <= pinX.B ? 1 : -1;
          shift.A = -sign * push; shift.B = sign * push;
        }
        for (const [letter, k] of pinned) {
          if (letter === 'B' && micro.a === micro.b) continue;
          const c = columns.find(c => c.key === k), px = pinX[letter], text = micro.a === micro.b ? 'A=B' : letter;
          const mark = svgNode('g', {class: 'overview-pin', 'data-pin': letter.toLowerCase()});
          mark.append(svgNode('title', {}, 'Pin ' + text + ' · ' + columnLabel(c) + ' · ' + date(c)));
          mark.append(svgNode('line', {x1: px, x2: px, y1: top, y2: bottom, class: 'overview-pin-line'}));
          const w = text.length > 1 ? 26 : 14, fx = Math.min(width - w / 2, Math.max(w / 2, px + shift[letter]));
          mark.append(svgNode('rect', {x: fx - w / 2, y: top - 17, width: w, height: 14, class: 'overview-pin-flag'}));
          mark.append(svgNode('text', {x: fx, y: top - 6.5, 'text-anchor': 'middle', class: 'overview-pin-text'}, text));
          n.append(mark);
        }
        const cross = svgNode('line', {x1: 0, x2: 0, y1: top, y2: bottom, class: 'overview-crosshair', display: 'none'}); n.append(cross);
        const hit = svgNode('rect', {x: left - 12, y: top, width: Math.max(0, right - left + 24), height: bottom - top, fill: 'transparent', class: 'overview-hit'});
        n.append(hit);
        box._crosshair = k => {
          const c = columns.find(c => c.key === k);
          for (const m of n.querySelectorAll('.overview-marker[data-run-key]')) m.classList.toggle('is-active-run', Boolean(c) && m.getAttribute('data-run-key') === k);
          if (!c) { cross.setAttribute('display', 'none'); tooltip.hidden = true; return; }
          const cx = x(c.index);
          cross.setAttribute('x1', cx); cross.setAttribute('x2', cx); cross.setAttribute('display', 'inline');
          // Touch has no hover: a tapped (locked) run keeps its tooltip visible.
          if (!overview.hover && !(overview.touch && overview.locked === k)) { tooltip.hidden = true; return; }
          tooltip.replaceChildren();
          const head = e('div', 'overview-tooltip-head');
          head.append(e('span', '', columnLabel(c)), e('span', '', date(c)));
          tooltip.append(head);
          const entries = series.map(s => {
            const p = s.points.find(pt => pt.column.key === k);
            return p ? {s, p, score: mode === 'raw' ? p.value : Math.abs(Math.log(Math.max(1e-9, p.value)))} : null;
          }).filter(Boolean).sort((a, b) => (overview.focus === b.s.wk ? 1 : 0) - (overview.focus === a.s.wk ? 1 : 0) || b.score - a.score);
          const shownEntries = overview.focus ? entries.slice(0, 1) : entries.slice(0, 5);
          for (const {s, p} of shownEntries) {
            const row = e('div', 'overview-tooltip-row'), nm = e('span', 'overview-tooltip-name'), sw = e('span', 'series-swatch');
            const st = styles.get(s.wk) || {shape: 'circle'};
            sw.style.background = seriesColor(s.wk); sw.dataset.shape = st.shape;
            nm.append(sw, e('span', '', title(s)));
            const vText = mode === 'step' ? stepText(p.value) : mode === 'index' ? ratioText(p.value) : format(p.value, unit);
            const vCls = mode === 'raw' ? '' : deltaClass(p.value, direction);
            row.append(nm, e('span', 'overview-tooltip-val' + (vCls ? ' ' + vCls : ''), vText));
            tooltip.append(row);
          }
          const action = micro.armed && microscope ? 'Click to place pin ' + micro.armed.toUpperCase() + ' (Esc cancels)' :
            (overview.touch ? 'Tap' : 'Click') + (overview.locked === k ? ' to unlock run' : ' to lock run') + (microscope ? ' · Pin as A/B below' : '');
          if (entries.length > shownEntries.length) tooltip.append(e('div', 'overview-tooltip-hint', `+${entries.length - shownEntries.length} more in table below · ` + action));
          else tooltip.append(e('div', 'overview-tooltip-hint', action));
          tooltip.hidden = false;
          const tipW = tooltip.offsetWidth || 220, gap = 10;
          const desired = cx + gap + tipW <= width - 4 ? cx + gap : Math.max(4, cx - gap - tipW);
          tooltip.style.right = 'auto';
          tooltip.style.left = Math.min(Math.max(4, desired), Math.max(4, width - tipW - 4)) + 'px';
        };
        const nearest = event => {
          const rect = n.getBoundingClientRect(), px = (event.clientX - rect.left) * width / (rect.width || width);
          const i = columns.length === 1 ? 0 : Math.round((px - left) / (right - left) * (columns.length - 1));
          return columns[Math.min(columns.length - 1, Math.max(0, i))];
        };
        hit.addEventListener('pointermove', event => { const c = nearest(event); if (c && c.key !== overview.hover) { overview.hover = c.key; update(); } });
        hit.addEventListener('pointerleave', () => { if (overview.hover) { overview.hover = ''; update(); } });
        hit.addEventListener('pointerdown', event => { overview.touch = event.pointerType === 'touch' || event.pointerType === 'pen'; });
        // A click inspects (locks) a run. Only an explicitly armed placement mode places a pin.
        hit.addEventListener('click', event => {
          const c = nearest(event); if (!c) return;
          if (micro.armed && microscope) { overviewLive?.micro?.place(c.key); return; }
          if (overview.touch) overview.hover = '';
          lock(overview.locked === c.key ? '' : c.key);
        });
        box.append(tooltip);
        box._crosshair(overview.locked || overview.hover);
        if (overview.focus) setFocus(overview.focus);
      }
      host.append(metricBar);
      if (subBar) host.append(subBar);
      host.append(chartHeader, wrap, inspector, about, tableWrap);
      if (microscope) host.append(microscope);
      if (withinSection) host.append(withinSection);
      update(); renderMicroscope(); if (overview.focus) setFocus(overview.focus);
      draws.push(() => chart(wrap, draw));
    }
    const metricOptionLabel = (metrics, k, r) => r.metricLabel + ' (' + r.unit + ')' +
      (metrics.some(([other, v]) => other !== k && v.metric === r.metric && v.unit === r.unit) ? ' · ' + r.scope : '');
    // Implementation identity shared by the Matrix and Cards: tool, then way and recorded
    // variant whenever peers of the same tool (and way) differ, e.g. "Linnet · baseline".
    const implLabel = (r, peers) => r.toolLabel +
      (peers.some(o => o.tool === r.tool && o.way !== r.way) && r.wayLabel ? ' · ' + r.wayLabel : '') +
      (peers.some(o => o.tool === r.tool && o.way === r.way && (o.variant || '') !== (r.variant || '')) && r.variant ? ' · ' + r.variant : '');
    const implIdentity = r => JSON.stringify([r.tool, r.way, r.variant || '']);
    // Loop-order comparison matrix: implementations × recorded cases grouped by loop order.
    // Each cell is one frozen median from the case's latest non-confirmation set.
    function renderLoopMatrix(host, caseRows, valuesOf, sample, metrics, metricKey, study) {
      if (metrics.length > 1) {
        const controls = e('div', 'cmp-card-controls cmp-loop-controls'), label = e('label'), choice = e('select');
        choice.dataset.cmpMetric = '1'; choice.dataset.listControl = 'cmpMetric:matrix'; choice.setAttribute('aria-label', 'Metric');
        for (const [k, r] of metrics) { const opt = e('option', '', metricOptionLabel(metrics, k, r)); opt.value = k; choice.append(opt); }
        choice.value = metricKey; label.append(e('span', '', 'Metric'), choice); controls.append(label); host.append(controls);
      }
      if (!sample) { host.append(e('p', 'list-meta', 'No recorded measurements for this study.')); return; }
      const entries = caseRows.map(row => {
        const values = valuesOf(row).filter(r => measurement(r) === metricKey); // Complete measurement identity.
        const choices = [...new Set(values.map(r => r.set))].map(id => sets.get(id)).filter(Boolean);
        const latest = [...choices].reverse().find(item => item.phase !== 'confirmation') || choices.at(-1);
        return {caseId: row.item.case_id, records: latest ? values.filter(r => r.set === latest.id) : values};
      });
      const model = loopMatrix(entries);
      if (!model.tools.length) { host.append(e('p', 'list-meta', 'No qualified measurements for this metric.')); return; }
      const panel = e('div', 'cmp-loop'), unit = sample.unit;
      panel.append(e('p', 'cmp-loop-caption', metricTitle(sample) + ' · recorded medians · shared log scale · teal marks the fastest per case'));
      const wrapper = e('div', 'cmp-loop-wrap'), tbl = e('table', 'cmp-loop-matrix'), thead = e('thead'), orders = e('tr'), cases = e('tr'), tbody = e('tbody');
      tbl.setAttribute('aria-label', 'Recorded medians by tool and loop order');
      const corner = e('th', 'cmp-loop-corner', 'Tool'); corner.rowSpan = 2; corner.scope = 'col'; orders.append(corner);
      for (const group of model.groups) {
        const th = e('th', 'cmp-loop-order'); th.colSpan = group.cases.length; th.scope = 'colgroup';
        const inner = e('span', 'cmp-loop-order-inner'); inner.append(glyphNode(orderGlyph(group.order)), e('span', '', group.label)); th.append(inner);
        orders.append(th);
        group.cases.forEach((caseId, index) => {
          const head = e('th', 'cmp-loop-case' + (index === 0 ? ' is-group-start' : '')); head.scope = 'col';
          const inner = e('span', 'cmp-loop-case-inner'); inner.append(glyphNode(topoGlyph(caseId)), e('code', '', caseId)); head.append(inner);
          cases.append(head);
        });
      }
      thead.append(orders, cases); tbl.append(thead, tbody);
      const cellButtons = [];
      for (const tool of model.tools) {
        const tr = e('tr'), name = e('th', 'cmp-loop-tool', tool.label); name.scope = 'row'; tr.append(name);
        for (const group of model.groups) group.cases.forEach((caseId, index) => {
          const found = model.cell(caseId, tool.key), td = e('td', index === 0 ? 'is-group-start' : '');
          if (!found) { td.classList.add('is-empty'); td.textContent = '—'; td.title = 'No qualified recorded measurement'; tr.append(td); return; }
          const r = found.record, value = JSON.stringify([caseId, tool.key]);
          const cell = button('', 'cmpLoopCell', value, 'cmp-loop-cell' + (found.fastest ? ' is-fastest' : ''));
          const bar = e('span', 'cmp-loop-bar'), fill = e('span', 'cmp-loop-fill');
          fill.style.width = (6 + 94 * logPosition(r.median, model.low, model.high)).toFixed(1) + '%'; bar.append(fill);
          cell.append(bar, e('span', 'cmp-loop-value', format(r.median, r.unit)));
          cell.title = tool.label + ' · ' + caseId + ' · ' + r.median + ' ' + r.unit;
          cell.setAttribute('aria-label', tool.label + ', ' + caseId + ': ' + format(r.median, r.unit) + (found.fastest ? ', fastest' : ''));
          cellButtons.push(cell); td.append(cell); tr.append(td);
        });
        tbody.append(tr);
      }
      wrapper.append(tbl); panel.append(wrapper);
      panel.append(e('p', 'cmp-loop-scale', 'Log scale · ' + format(model.low, unit) + ' – ' + format(model.high, unit)));
      const detail = e('div', 'cmp-loop-detail'); detail.setAttribute('aria-live', 'polite'); panel.append(detail);
      host.append(panel);
      const parse = value => { try { const v = JSON.parse(value); return Array.isArray(v) && v.length === 2 ? v : null; } catch { return null; } };
      const fallback = () => {
        const preferred = defaultCases[study], all = model.groups.flatMap(g => g.cases), caseId = all.includes(preferred) ? preferred : all[0];
        const tool = model.tools.find(t => model.cell(caseId, t.key)?.fastest) || model.tools.find(t => model.cell(caseId, t.key));
        return JSON.stringify([caseId, tool.key]);
      };
      function inspect(value) {
        let picked = parse(value);
        if (!picked || !model.cell(picked[0], picked[1])) picked = parse(fallback());
        const [caseId, toolKey] = picked, key = JSON.stringify(picked);
        for (const cell of cellButtons) cell.setAttribute('aria-pressed', String(cell.dataset.cmpLoopCell === key));
        const headLine = e('div', 'cmp-loop-detail-head');
        headLine.append(glyphNode(topoGlyph(caseId)), e('code', '', caseId), e('span', 'cmp-loop-detail-order', loopOrderLabel(loopOrder(caseId))));
        const items = e('div', 'cmp-loop-detail-items');
        const present = model.tools.map(t => ({t, found: model.cell(caseId, t.key)})).filter(item => item.found)
          .sort((p, q) => p.found.record.median - q.found.record.median);
        for (const {t, found} of present) {
          const r = found.record, item = e('span', 'cmp-loop-detail-item' + (t.key === toolKey ? ' is-selected' : '') + (found.fastest ? ' is-fastest' : ''));
          item.append(e('strong', '', t.label), e('code', '', format(r.median, r.unit)));
          const note = [r.version, observedRange(r) ? 'observed ' + observedRange(r) : ''].filter(Boolean).join(' · ');
          if (note) item.append(e('small', '', note));
          item.title = r.median + ' ' + r.unit; items.append(item);
        }
        const open = button('Open card →', 'cmpOpenCase', caseId, 'cmp-view-button cmp-loop-open');
        detail.replaceChildren(headLine, items, open);
      }
      cmpLive = {inspect};
      inspect(cmpState.loopCell);
    }
    function renderComparisons(host, rows, valuesOf) {
      host.replaceChildren();
      const STUDY_NAMES = {'generation-count': 'Graph generation', 'materialized-diagrams': 'Symmetry factors',
        'signed-routed-diagrams': 'Signed & routed', 'full-diagrams': 'Full diagrams'};
      const studyRows = new Map();
      for (const row of rows) {
        const bid = row.item.benchmark_id;
        if (families[bid] !== 'graphs-diagrams' || row.item.case_id === null) continue;
        if (!studyRows.has(bid)) studyRows.set(bid, []);
        studyRows.get(bid).push(row);
      }
      const studyIds = [...studyRows.keys()];
      if (!studyIds.length) { host.hidden = true; return; }
      host.hidden = false;
      if (!cmpState.study || !studyRows.has(cmpState.study)) cmpState.study = studyIds.includes(state.benchmark) ? state.benchmark : studyIds[0];
      const activeStudy = cmpState.study, sRows = studyRows.get(activeStudy);

      // Study tabs
      const tabs = e('div', 'cmp-study-tabs'); tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Benchmark studies');
      for (const bid of studyIds) {
        const lbl = STUDY_NAMES[bid] || sRows[0]?.item.benchmark_title || bid;
        const b = button(lbl, 'cmpStudy', bid, 'cmp-study-tab'); b.setAttribute('aria-pressed', String(bid === activeStudy));
        tabs.append(b);
      }
      host.append(tabs);
      const desc = sRows[0]?.item.description, layout = cmpState.view === 'matrix' ? 'matrix' : 'cards';
      const toolbar = e('div', 'cmp-toolbar'), toggle = e('div', 'cmp-view-toggle');
      toggle.setAttribute('role', 'group'); toggle.setAttribute('aria-label', 'Comparison layout');
      for (const [value, text] of [['cards', 'Cards'], ['matrix', 'Matrix']]) {
        const choice = button(text, 'cmpView', value, 'cmp-view-button'); choice.setAttribute('aria-pressed', String(layout === value)); toggle.append(choice);
      }
      toolbar.append(desc ? e('p', 'cmp-study-desc', desc) : e('span'), toggle);
      host.append(toolbar);
      cmpLive = null;

      // Filter workloads with at least one measurement vs unavailable
      const measuredRows = sRows.filter(row => valuesOf(row).some(numeric));
      const allCaseRows = [...measuredRows, ...sRows.filter(row => !measuredRows.includes(row))];
      const defCase = defaultCases[activeStudy];
      if (!cmpState.caseId || !allCaseRows.some(r => r.item.case_id === cmpState.caseId)) {
        cmpState.caseId = (measuredRows.find(r => r.item.case_id === defCase) || measuredRows[0] || allCaseRows[0]).item.case_id;
      }
      const activeRow = allCaseRows.find(r => r.item.case_id === cmpState.caseId) || allCaseRows[0];
      const activeVals = valuesOf(activeRow);
      // Measurement options come from every workload in the study (qualified captures first),
      // so an unavailable selected card never empties the Matrix. The card itself uses its
      // own measurements when it has any, else the study's.
      const metricsOf = values => [...new Map(values.map(r => [measurement(r), r])).entries()];
      const studyValues = allCaseRows.flatMap(row => valuesOf(row));
      const studyMetrics = metricsOf([...studyValues.filter(numeric), ...studyValues.filter(r => !numeric(r))]);
      const defMet = defaultMetrics[activeStudy] || activeRow.item.default_metric;
      const pickMetric = list => list.find(([k]) => k === cmpState.metric) || list.find(([, r]) => r.metric === defMet) || list[0];
      const studyMetric = pickMetric(studyMetrics);
      const activeMetrics = metricsOf(activeVals), metrics = activeMetrics.length ? activeMetrics : studyMetrics;
      const chosenMetric = activeMetrics.length ? pickMetric(activeMetrics) : studyMetric;
      const metricKey = chosenMetric ? chosenMetric[0] : '';
      const allForMetric = metricKey ? activeVals.filter(r => measurement(r) === metricKey) : [];
      const setOptions = [...new Set(allForMetric.map(r => r.set))].map(id => sets.get(id)).filter(Boolean);
      const selectedSet = [...setOptions].reverse().find(s => s.phase !== 'confirmation') || setOptions.at(-1);
      const current = selectedSet ? allForMetric.filter(r => r.set === selectedSet.id) : allForMetric;
      const first = current[0];
      if (layout === 'matrix') { renderLoopMatrix(host, allCaseRows, valuesOf, studyMetric?.[1], studyMetrics, studyMetric?.[0] || '', activeStudy); return; }

      // Featured workload horizontal bar chart card
      const card = e('section', 'cmp-card'); card.tabIndex = -1;
      card.setAttribute('aria-label', (STUDY_NAMES[activeStudy] || activeStudy) + ' · ' + activeRow.item.case_id);
      const topBar = e('div', 'cmp-card-top'), ctrl = e('div', 'cmp-card-controls');
      const caseLbl = e('label'), caseSel = e('select'); caseSel.dataset.cmpCase = '1'; caseSel.dataset.listControl = 'cmpCase:card';
      caseSel.setAttribute('aria-label', 'Workload');
      for (const r of allCaseRows) {
        const hasData = measuredRows.includes(r);
        const opt = e('option', '', r.item.case_id + (hasData ? '' : ' (unavailable)')); opt.value = r.item.case_id; caseSel.append(opt);
      }
      // The topology glyph stays on one line with the workload name it depicts.
      const casePick = e('span', 'cmp-case-pick');
      casePick.append(glyphNode(topoGlyph(activeRow.item.case_id), loopOrderLabel(loopOrder(activeRow.item.case_id))), caseSel);
      caseSel.value = activeRow.item.case_id; caseLbl.append(e('span', '', 'Workload'), casePick);
      ctrl.append(caseLbl);
      if (metrics.length > 1) {
        const mLbl = e('label'), mSel = e('select'); mSel.dataset.cmpMetric = '1'; mSel.dataset.listControl = 'cmpMetric:card'; mSel.setAttribute('aria-label', 'Metric');
        for (const [k, r] of metrics) { const opt = e('option', '', metricOptionLabel(metrics, k, r)); opt.value = k; mSel.append(opt); }
        mSel.value = metricKey; mLbl.append(e('span', '', 'Metric'), mSel); ctrl.append(mLbl);
      }
      topBar.append(ctrl);

      const qualified = current.filter(r => numeric(r) && r.median > 0).sort((a, b) => a.median - b.median);
      const unavailable = current.filter(r => !numeric(r) || r.median <= 0);
      const minVal = qualified[0]?.median || 1, maxVal = qualified.at(-1)?.median || 1;
      const useLog = qualified.length > 1 && maxVal / minVal > 6;
      if (useLog) topBar.append(e('span', 'cmp-scale-note', 'Log scale'));
      card.append(topBar);

      if (qualified.length) {
        // Default reference: FeynGraph (or QGRAF or second-fastest) so the fastest tool's speedup stands out!
        const defRef = qualified.find(r => r.id === cmpState.refId) || qualified.find(r => r.tool === 'feyngraph') || qualified.find(r => r.tool === 'qgraf') || qualified[Math.min(1, qualified.length - 1)] || qualified[0];
        const bars = e('div', 'cmp-bars');
        for (const r of qualified) {
          const isRef = r.id === defRef.id, isFast = r.id === qualified[0].id;
          const pair = paired(model.comparisons, defRef, r);
          const revPair = isRef ? null : paired(model.comparisons, r, defRef);
          const rowEl = e('div', 'cmp-bar-row' + (isRef ? ' is-ref' : '') + (isFast ? ' is-fastest' : ''));
          const labelName = implLabel(r, current);
          rowEl.dataset.cmpRef = r.id; rowEl.dataset.listControl = 'cmpRef:' + r.id; rowEl.tabIndex = 0; rowEl.setAttribute('role', 'button');
          rowEl.setAttribute('aria-pressed', String(isRef));
          rowEl.title = 'Click to set ' + labelName + ' as 1× reference';
          rowEl.setAttribute('aria-label', 'Set ' + labelName + ' as 1× reference');
          const toolDiv = e('div', 'cmp-bar-tool');
          toolDiv.append(e('strong', '', labelName), e('small', '', r.version));
          const track = e('div', 'cmp-bar-track'), fill = e('div', 'cmp-bar-fill');
          const pct = useLog
            ? (15 + 85 * (Math.log(r.median) - Math.log(minVal)) / Math.max(1e-6, Math.log(maxVal) - Math.log(minVal)))
            : (100 * r.median / maxVal);
          fill.style.width = Math.max(4, Math.min(100, pct)).toFixed(1) + '%';
          track.append(fill);
          const valsDiv = e('div', 'cmp-bar-values');
          valsDiv.append(e('span', 'cmp-bar-median', format(r.median, r.unit)));
          let relText = '1× ref', relCls = 'delta-neutral';
          if (!isRef && pair?.status === 'paired' && finite(pair.ratio)) {
            if (pair.ratio < 0.995) {
              relCls = 'delta-faster';
              relText = revPair?.status === 'paired' && finite(revPair.ratio) && revPair.ratio >= 1.5
                ? revPair.ratio.toLocaleString(undefined, {maximumSignificantDigits: 3}) + '× faster'
                : stepText(pair.ratio);
            } else if (pair.ratio > 1.005) {
              relCls = 'delta-slower';
              relText = pair.ratio >= 1.5 ? pair.ratio.toLocaleString(undefined, {maximumSignificantDigits: 3}) + '× slower' : stepText(pair.ratio);
            } else relText = '~1×';
          } else if (!isRef) relText = 'unpaired';
          valsDiv.append(e('span', 'cmp-bar-rel ' + relCls, relText));
          rowEl.append(toolDiv, track, valsDiv);
          bars.append(rowEl);
        }
        card.append(bars);
      } else {
        card.append(e('p', 'list-meta', 'No qualified measurements available for this workload.'));
      }
      if (unavailable.length) {
        const names = [...new Set(unavailable.map(r => r.toolLabel))];
        const note = e('p', 'cmp-unavailable-note', 'Unavailable: ' + names.join(', '));
        note.title = unavailable.map(r => r.toolLabel + (r.reason ? ': ' + r.reason : '')).join(' · ');
        card.append(note);
      }
      if (first) {
        const foot = e('div', 'cmp-card-foot');
        foot.append(e('span', '', date(first) + ' · ' + first.contract));
        const links = e('span');
        if (path(first.report)) links.append(link('Full report ↗', path(first.report)));
        foot.append(links);
        card.append(foot);
      }
      card.append(evidence(allForMetric, activeRow));
      host.append(card);

      // Compact All-Workloads Summary Matrix (latest non-confirmation capture per workload)
      // Columns are full implementation identities (tool, way, variant), as in the Matrix, so
      // paired baseline and candidate captures of one tool never collapse into one column.
      const toolMap = new Map();
      const rowData = allCaseRows.map(row => {
        const mRecs = metricKey ? valuesOf(row).filter(r => measurement(r) === metricKey) : [];
        const mSets = [...new Set(mRecs.map(r => r.set))].map(id => sets.get(id)).filter(Boolean);
        const latestSet = [...mSets].reverse().find(s => s.phase !== 'confirmation') || mSets.at(-1);
        const recs = (latestSet ? mRecs.filter(r => r.set === latestSet.id) : mRecs).filter(r => numeric(r) && r.median > 0);
        const counts = new Map(); for (const r of recs) counts.set(implIdentity(r), (counts.get(implIdentity(r)) || 0) + 1);
        const byTool = new Map();
        for (const r of recs.filter(r => counts.get(implIdentity(r)) === 1)) { // Ambiguous duplicates are dropped, never minimized.
          const k = implIdentity(r); byTool.set(k, r);
          if (!toolMap.has(k)) toolMap.set(k, {id: k, record: r, wins: 0, total: 0});
          toolMap.get(k).total++;
        }
        const sorted = [...byTool.entries()].sort((a, b) => a[1].median - b[1].median);
        if (sorted[0]) toolMap.get(sorted[0][0]).wins++;
        return {row, byTool, fastest: sorted[0]?.[0] || null};
      });
      const peers = [...toolMap.values()].map(t => t.record);
      for (const t of toolMap.values()) t.label = implLabel(t.record, peers);
      const tools = [...toolMap.values()].sort((a, b) => b.wins - a.wins || b.total - a.total || a.label.localeCompare(b.label));
      if (tools.length && rowData.length > 1) {
        host.append(e('h2', 'cmp-matrix-title', 'All workloads in ' + (STUDY_NAMES[activeStudy] || activeStudy)));
        const mWrap = e('div', 'cmp-matrix-wrap'), tbl = e('table', 'cmp-matrix'), th = e('thead'), hr = e('tr'), tb = e('tbody');
        hr.append(e('th', '', 'Workload'));
        for (const t of tools) hr.append(e('th', '', t.label));
        th.append(hr); tbl.append(th, tb);
        for (const {row, byTool, fastest} of rowData) {
          const tr = e('tr', row.item.case_id === activeRow.item.case_id ? 'is-active' : '');
          tr.dataset.cmpPickCase = row.item.case_id; tr.tabIndex = 0;
          const caseCell = e('td'), caseName = e('span', 'cmp-case-name');
          caseName.append(glyphNode(topoGlyph(row.item.case_id)), e('span', '', row.item.case_id)); caseCell.append(caseName); tr.append(caseCell);
          for (const t of tools) {
            const r = byTool.get(t.id);
            if (!r) { const td = e('td', 'is-empty', '—'); td.title = 'Unavailable or unqualified'; tr.append(td); }
            else {
              const td = e('td', t.id === fastest ? 'is-fastest' : '');
              td.textContent = format(r.median, r.unit);
              tr.append(td);
            }
          }
          tb.append(tr);
        }
        mWrap.append(tbl); host.append(mWrap);
      }
    }
    function scope(rows) {
      return rows.filter(row => (!state.benchmark || row.item.benchmark_id === state.benchmark) && (!state.case || row.item.case_id === state.case) &&
        (!state.tag || [...(row.item.tags || []), ...(Array.isArray(row.item.metadata?.topic) ? row.item.metadata.topic : []), ...row.contexts.flatMap(c => Array.isArray(c?.metadata?.topic) ? c.metadata.topic : [])].includes(state.tag)));
    }
    function render(rows, groups) {
      // Toggle events are queued by the browser. Read the current disclosure state
      // before a fast select/change can rebuild it ahead of the queued event.
      for (const n of root.querySelectorAll('[data-list-options]')) {
        if (n.open) openOptions.add(n.dataset.listOptions); else openOptions.delete(n.dataset.listOptions);
      }
      const activeNode = document.activeElement, active = activeNode?.dataset.listControl;
      const activeCase = activeNode?.closest('[data-list-case]')?.dataset.listCase;
      const activeEvidence = activeNode?.closest('[data-list-evidence]')?.dataset.listEvidence;
      const activeBoard = Boolean(activeNode?.closest('#list-pins'));
      for (const plot of plots) { observer?.unobserve(plot); resize?.unobserve(plot); } plots = new Set();
      const draws = []; pinnedComparison = ''; viewFeatures = {}; renderPins(draws);
      root.querySelectorAll('[data-list-view]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.listView === state.view)));
      const scopeHost = byId('list-scope'); scopeHost.replaceChildren();
      const scopeButtons = scopeTags();
      for (const [field, title] of [['benchmark', 'Benchmark'], ['case', 'Workload'], ['tag', 'Tag']])
        if (state[field] && !(field === 'tag' && scopeButtons.has(state.tag))) scopeHost.append(button(title + ': ' + state[field] + ' ×', 'listClearScope', field));
      const results = byId('explorer-results'); results.replaceChildren();
      const cache = new Map(), valuesOf = row => { if (!cache.has(row)) cache.set(row, matchingRecords(records, row)); return cache.get(row); };
      const page = resolvePage();
      syncHeaderNav(page);
      const overviewNode = overviewHost(), cmpNode = byId('list-comparisons');
      // CI Trends only ever shows GammaLoop CI workloads, whatever scope the URL carries.
      const ciFamily = row => families[row.item.benchmark_id] === 'gammaloop-ci' || (row.item.tags || []).includes('gammaloop-ci');
      if (page === 'ci') { rows = rows.filter(ciFamily); groups = null; }
      let sections = groups || [{rows}];
      if (page === 'comparisons' && cmpNode) {
        delete root.dataset.overviewActive;
        overviewNode.hidden = true; overviewNode.replaceChildren(); overviewLive = null;
        renderComparisons(cmpNode, rows, valuesOf);
        // Explorer panels are hidden on Comparisons: never build them.
        sections = [];
      } else {
        if (cmpNode) { cmpNode.hidden = true; cmpNode.replaceChildren(); }
        if (state.view === 'history' || page === 'ci') {
          const ci = new Set(rows.filter(row => valuesOf(row).some(r => ciRecord(r) && kindOf(r) !== 'unavailable')).map(row => key(row.item)));
          renderOverview(overviewNode, rows.filter(row => ci.has(key(row.item))), draws, valuesOf);
          if (!overviewNode.hidden) {
            root.dataset.overviewActive = 'true';
            sections = sections.map(group => ({...group, rows: group.rows.filter(row => !ci.has(key(row.item)))}));
          } else delete root.dataset.overviewActive;
        } else {
          delete root.dataset.overviewActive;
          overviewNode.hidden = true; overviewNode.replaceChildren(); overviewLive = null;
          // Stable promotion only; unavailable and planned rows stay visible below.
          sections = sections.map(group => ({...group, rows: group.rows.map((row, index) => ({row, index,
            rank: compareRank(valuesOf(row), model.comparisons, defaultCases[row.item.benchmark_id] === row.item.case_id)}))
            .sort((a, b) => a.rank - b.rank || a.index - b.index).map(entry => entry.row)}));
        }
      }
      const totalCases = sections.reduce((sum, g) => sum + g.rows.length, 0);
      const qSig = [page, state.view, state.tag, state.benchmark, state.case, location.search, groups ? groups.length : 0, totalCases].join('|');
      if (qSig !== explorerQuerySig) { explorerQuerySig = qSig; explorerLimit = EXPLORER_PAGE; }
      const paginate = page === 'explorer' && totalCases > explorerLimit;
      let shownCases = 0;
      for (const group of sections) {
        if (paginate && shownCases >= explorerLimit) break;
        const slice = paginate ? group.rows.slice(0, explorerLimit - shownCases) : group.rows;
        if (group.label && slice.length) results.append(e('h2', 'explorer-group-heading', group.label));
        for (const row of slice) { results.append(casePanel(row, draws)); shownCases++; }
      }
      if (paginate && shownCases < totalCases) {
        const pager = e('div', 'explorer-pager');
        pager.append(e('span', 'explorer-pager-count', `Showing ${shownCases} of ${totalCases} cases`));
        const btns = e('div', 'explorer-pager-actions');
        const rem = totalCases - shownCases;
        if (rem > EXPLORER_PAGE) btns.append(button(`Show ${EXPLORER_PAGE} more`, 'explorerMore', String(EXPLORER_PAGE), 'explorer-button'));
        btns.append(button(`Show all (${totalCases})`, 'explorerMore', String(totalCases), 'explorer-quiet'));
        pager.append(btns); results.append(pager);
      }
      if (!rows.length && page !== 'comparisons') results.append(e('p', 'explorer-empty', 'No matching benchmark or workload. Clear a filter to broaden the list.'));
      renderHelp(); draws.forEach(draw => draw());
      if (active) {
        const replacement = [...root.querySelectorAll('[data-list-control]')].find(node => node.dataset.listControl === active &&
          node.closest('[data-list-case]')?.dataset.listCase === activeCase &&
          node.closest('[data-list-evidence]')?.dataset.listEvidence === activeEvidence &&
          Boolean(node.closest('#list-pins')) === activeBoard);
        const collapsed = activeCase && [...root.querySelectorAll('.list-case-pinned')].find(node => node.dataset.listCase === activeCase)?.querySelector('.list-duplicate a');
        (replacement || collapsed)?.focus({preventScroll: true});
      }
    }
    root.addEventListener('toggle', event => {
      const id = event.target.dataset?.listEvidence; if (id) { if (event.target.open) openEvidence.add(id); else openEvidence.delete(id); }
      const options = event.target.dataset?.listOptions; if (options) { if (event.target.open) openOptions.add(options); else openOptions.delete(options); }
    }, true);
    // Opening a workload card moves keyboard focus to it, then brings it into view.
    const focusCard = () => {
      const card = byId('list-comparisons')?.querySelector('.cmp-card');
      if (!card) return;
      card.focus({preventScroll: true}); card.scrollIntoView({block: 'start', behavior: 'smooth'});
    };
    root.addEventListener('click', event => {
      const target = event.target.closest('button, a, [data-list-record], [data-list-reference-row], [data-cmp-ref], [data-cmp-pick-case]'); if (!target || target.localName === 'a') return;
      const d = target.dataset; let changed = true;
      if (d.navSwitch) {
        leaveExplorer();
        explicitPage = d.navSwitch;
        if (d.navSwitch === 'explorer') { state.tag = savedExplorerTag; state.benchmark = state.case = ''; }
      }
      else if (d.explorerMore) { explorerLimit += Number(d.explorerMore) || EXPLORER_PAGE; changed = false; refresh(); return; }
      else if (d.cmpStudy) { cmpState.study = d.cmpStudy; cmpState.caseId = ''; cmpState.metric = ''; cmpState.refId = ''; changed = false; refresh(); return; }
      else if (d.cmpRef) { cmpState.refId = d.cmpRef; changed = false; refresh(); return; }
      else if (d.cmpView) {
        cmpState.view = d.cmpView === 'matrix' ? 'matrix' : 'cards';
        const url = new URL(location.href);
        if (cmpState.view === 'matrix') url.searchParams.set('layout', 'matrix'); else url.searchParams.delete('layout');
        if (url.href !== location.href) history.replaceState(null, '', url);
        refresh(); return;
      }
      else if (d.cmpLoopCell) { cmpState.loopCell = d.cmpLoopCell; cmpLive?.inspect(d.cmpLoopCell); return; }
      else if (d.cmpOpenCase) {
        cmpState.caseId = d.cmpOpenCase; cmpState.refId = ''; cmpState.view = 'cards';
        const url = new URL(location.href); url.searchParams.delete('layout');
        if (url.href !== location.href) history.replaceState(null, '', url);
        refresh(); focusCard(); return;
      }
      else if (d.microTarget) { overviewLive?.micro?.arm(d.microTarget); return; }
      else if (d.microSetA || d.microSetB) {
        const control = d.listControl;
        overviewLive?.micro?.set(d.microSetA ? 'a' : 'b', d.microSetA || d.microSetB);
        // The inspector is rebuilt; keep keyboard focus on the equivalent control.
        [...root.querySelectorAll('[data-list-control]')].find(node => node.dataset.listControl === control)?.focus({preventScroll: true});
        return;
      }
      else if (d.microSwap) { overviewLive?.micro?.swap(); return; }
      else if (d.microReset) { overviewLive?.micro?.reset(); return; }
      else if (d.microCopy) { overviewLive?.micro?.copy(); return; }
      else if (d.cmpPickCase) { cmpState.caseId = d.cmpPickCase; cmpState.refId = ''; changed = false; refresh(); focusCard(); return; }
      else if (d.overviewMetricTab) { selectMeasurement(d.overviewMetricTab); }
      else if (d.overviewPreset) { overview.preset = d.overviewPreset; state.hiddenWorkloads = []; state.isolatedWorkload = ''; }
      else if (d.listView) { state.view = d.listView; state.viewExplicit = true; }
      else if (d.listTag) { state.tag = d.listTag; state.benchmark = state.case = ''; applyDefaults(); }
      else if (d.listClearScope) { state[d.listClearScope] = ''; if (d.listClearScope === 'benchmark') state.case = ''; applyDefaults(); }
      else if (d.trendMode && TRENDS.includes(d.trendMode)) { state.trend = d.trendMode; state.trendExplicit = d.trendMode !== smartDefaults(context()).trend; }
      else if (d.overviewShowAll) { state.hiddenWorkloads = []; state.isolatedWorkload = ''; }
      else if (d.overviewSort) {
        if (overview.sort.col === d.overviewSort) overview.sort.dir = overview.sort.dir === 'asc' ? 'desc' : 'asc';
        else overview.sort = {col: d.overviewSort, dir: d.overviewSort === 'workload' ? 'asc' : 'desc'};
      }
      else if (d.overviewOnly) state.isolatedWorkload = state.isolatedWorkload === d.overviewOnly ? '' : d.overviewOnly;
      else if (d.overviewWithin) {
        state.isolatedWorkload = d.overviewWithin; state.trend = 'step'; state.trendExplicit = smartDefaults(context()).trend !== 'step';
        if (d.withinMeasurement) selectMeasurement(d.withinMeasurement);
      }
      else if (d.overviewStep) { overviewLive?.stepRun(Number(d.overviewStep)); changed = false; }
      else if (d.overviewUnlock) { overviewLive?.lock(''); changed = false; }
      else if (d.overviewLock) { overviewLive?.lock(d.overviewLock); changed = false; }
      else if (d.overviewDetails) { overviewLive?.toggleDetails(d.overviewDetails); changed = false; }
      else if (d.overviewEvidence) { overviewLive?.openEvidence(d.overviewEvidence); changed = false; }
      else if (d.listPin && lookup.has(d.listPin)) {
        if (state.pins.includes(d.listPin)) { state.pins = state.pins.filter(id => id !== d.listPin); state.selected = state.selected.filter(id => id !== d.listPin); }
        else if (state.pins.length < 100) { state.pins.push(d.listPin); state.selected.push(d.listPin); }
        state.compare = false;
      } else if (d.listComparePins) state.compare = !state.compare;
      else if (d.listExpandComparison) {
        if (expandedComparisons.has(d.listExpandComparison)) expandedComparisons.delete(d.listExpandComparison); else expandedComparisons.add(d.listExpandComparison);
      }
      else if (d.listPinDetails) {
        const id = 'pin:' + d.listPinDetails; if (openOptions.has(id)) openOptions.delete(id); else openOptions.add(id);
      }
      else if (d.listUseReference || d.listReferenceRow) {
        const id = d.listUseReference || d.listReferenceRow, referenceKey = d.referenceKey;
        if (referenceKey === 'pins') state.pinReference = id;
        else state.references[referenceKey] = id;
      }
      else if ((d.listShowSet || d.listRecord) && lookup.has(d.listShowSet || d.listRecord)) {
        const r = lookup.get(d.listShowSet || d.listRecord), caseKey = key(r), mk = measurement(r);
        state.choices[caseKey + mk + implementation(r)] = r.id;
        if (d.listShowSet) { state.view = 'compare'; state.sets[caseKey + mk] = r.set; state.metrics[caseKey] = mk; }
      } else changed = false;
      if (changed) { state.error = ''; remember(); refresh(); }
    });
    root.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const target = event.target.closest('[data-cmp-ref], [data-cmp-pick-case]');
      if (!target) return;
      event.preventDefault(); target.click();
    });
    root.addEventListener('change', event => {
      const t = event.target, d = t.dataset; let changed = true;
      if (d.overviewRunSelect) { overviewLive?.lock(t.value); changed = false; }
      else if (d.microPin) { overviewLive?.micro?.set(d.microPin, t.value); return; }
      else if (d.cmpCase) { cmpState.caseId = t.value; cmpState.refId = ''; changed = false; refresh(); return; }
      else if (d.cmpMetric) { cmpState.metric = t.value; cmpState.refId = ''; changed = false; refresh(); return; }
      else if (d.overviewMetric) selectMeasurement(t.value);
      else if (d.overviewVisible) {
        const wk = d.overviewVisible;
        if (state.isolatedWorkload) {
          const shown = new Set([state.isolatedWorkload]); if (t.checked) shown.add(wk); else shown.delete(wk);
          state.isolatedWorkload = ''; state.hiddenWorkloads = overviewKeys.filter(k => !shown.has(k));
        } else if (overview.preset === 'top' && !state.hiddenWorkloads.length) {
          const shown = new Set([...root.querySelectorAll('[data-overview-visible]')].filter(el => el.checked).map(el => el.dataset.overviewVisible));
          overview.preset = 'custom';
          state.hiddenWorkloads = overviewKeys.filter(k => !shown.has(k));
        } else state.hiddenWorkloads = t.checked ? state.hiddenWorkloads.filter(k => k !== wk) : [...new Set([...state.hiddenWorkloads, wk])];
      }
      else if (d.listMetric) state.metrics[d.listMetric] = t.value;
      else if (d.listSet) state.sets[d.listSet] = t.value;
      else if (d.listCapture) state.choices[d.listCapture] = t.value;
      else if (d.listReference) state.references[d.listReference] = t.value;
      else if (d.listPinReference) state.pinReference = t.value;
      else if (d.listPinMetric || d.listPinCapture) {
        const id = d.listPinMetric || d.listPinCapture, r = lookup.get(id);
        const draft = pinEditors.get(id) || {metric: measurement(r), capture: id};
        if (d.listPinMetric) { draft.metric = t.value; draft.capture = ''; } else draft.capture = t.value;
        pinEditors.set(id, draft);
      }
      else if (d.listSelected) { state.selected = t.checked ? [...new Set([...state.selected, d.listSelected])] : state.selected.filter(id => id !== d.listSelected); state.compare = false; }
      else changed = false;
      if (changed) { remember(); refresh(); }
    });
    addEventListener('popstate', () => {
      explicitPage = new URLSearchParams(location.search).get('page') || '';
      state = decode(location.search, records, decodeContext); openEvidence = new Set(state.evidence);
      cmpState.view = new URLSearchParams(location.search).get('layout') === 'matrix' ? 'matrix' : 'cards';
      evidenceRequested = new URLSearchParams(location.search).get('tab') === 'evidence'; refresh();
    });
    // Clearing filters keeps the active scope tag; the All scope button clears it explicitly.
    return {scope, render, scopeTags, tag: () => state.tag, page: () => resolvePage(),
      clearScope: () => { state.benchmark = state.case = ''; if (!scopeTags().has(state.tag)) state.tag = ''; applyDefaults(); remember(false); },
      setTag: tag => { state.tag = typeof tag === 'string' ? tag : ''; state.benchmark = state.case = ''; applyDefaults(); remember(); },
      hasChips: () => Boolean(state.benchmark || state.case || (state.tag && !scopeTags().has(state.tag)))};
  }
  return {key, measurement, implementation, hydrate, numeric, ordered, segments, paired, readiness, matchingRecords, format,
    sharedFields, evidenceGroups, comparisonKey, observedRange, metricTitle, decode, encode, resolveEvidence, create,
    workloadKey, kindOf, ciRecord, runKey, runColumns, seriesPoints, seriesStyles, smartDefaults, metricGroup, overviewMetrics,
    compareRank, ratioTicks, loopOrder, loopOrderLabel, topoGlyph, orderGlyph, deltaRank, microscopeDefaults, microscopeRows, contextChange,
    reproCommand, loopMatrix, logPosition};
})();
if (typeof module !== 'undefined' && module.exports) module.exports = GammabenchList;
