'use strict';
/* Jobhunter panel. Plain JS, no build step. "QC" here means the automatic fit check of a posting;
   "Fact check" is the check of a written CV and letter against your master CV. */

const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const safeUrl = u => /^https?:\/\//i.test(u || '') ? u : '#';
const store = {get(k, d) { try { return JSON.parse(localStorage.getItem('jh.' + k)) ?? d } catch (e) { return d } },
               set(k, v) { try { localStorage.setItem('jh.' + k, JSON.stringify(v)) } catch (e) {} }};

const S = {route: 'overview', view: 'inbox', filters: store.get('filters', {}), sort: store.get('sort', 'fit'), page: 0,
           selected: new Set(), allMatching: false, current: null, list: [], total: 0, facets: null, meta: null,
           sources: null, lastActive: null, detail: null};

async function api(path, opt = {}) {
  const o = {method: opt.method || (opt.json !== undefined ? 'POST' : 'GET'), headers: {}};
  if (opt.json !== undefined) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(opt.json) }
  if (opt.body) o.body = opt.body;
  const r = await fetch(path, o);
  let d = null; try { d = await r.json() } catch (e) {}
  if (!r.ok) throw new Error((d && (typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail))) || `Request failed (${r.status})`);
  return d;
}
function toast(m) { const t = $('#toast'); t.textContent = m; t.style.display = 'block'; clearTimeout(t._t); t._t = setTimeout(() => t.style.display = 'none', 4200) }
async function busy(btn, fn) {
  if (btn) { btn.disabled = true; btn._l = btn.innerHTML; btn.innerHTML = '<span class="spin"></span> Working' }
  try { return await fn() } catch (e) { toast(e.message) } finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = btn._l } }
}
const ago = d => {
  if (!d) return '';
  const x = (Date.now() - new Date(d)) / 864e5;
  if (x < 1) return 'today'; if (x < 2) return 'yesterday'; if (x < 14) return Math.floor(x) + ' days ago';
  if (x < 60) return Math.floor(x / 7) + ' weeks ago'; return Math.floor(x / 30) + ' months ago';
};
const when = d => d ? new Date(d).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'}) : '';
const plural = (n, a, b) => `${n} ${n === 1 ? a : (b || a + 's')}`;
const minFit = () => (S.meta && S.meta.values.min_fit) || 65;
const fitClass = n => n == null ? 'none' : n >= minFit() ? 'hi' : n >= minFit() - 20 ? 'md' : 'lo';

const DECISIONS = [['open', 'Undecided'], ['shortlisted', 'Shortlisted'], ['applied', 'Applied'], ['screening', 'Recruiter call'],
  ['interview', 'Interview'], ['offer', 'Offer'], ['rejected', 'Rejected'], ['skipped', 'Skipped']];
const DEC = Object.fromEntries(DECISIONS);
const STAGES = {new: ['Waiting for QC', ''], screen_queued: ['QC queued', 'mid'], screening: ['QC running', 'mid'],
  screened: ['QC done', ''], needs_description: ['Needs full text', 'mid'], gen_queued: ['Writing queued', 'mid'],
  generating: ['Writing', 'mid'], ready: ['Documents ready', 'go'], qc_failed: ['Fact check failed', 'stop'], error: ['Error', 'stop']};
const PENDING = ['screen_queued', 'screening', 'gen_queued', 'generating'];
const LEVELS = {intern: 'Intern / student', junior: 'Junior', mid: 'Mid-level', senior: 'Senior', lead: 'Lead / staff',
  manager: 'Head / manager', unknown: 'Not stated'};
const LANGS = {en: 'English', de: 'German', nl: 'Dutch', fr: 'French', it: 'Italian', es: 'Spanish', pt: 'Portuguese', pl: 'Polish', '?': 'Unknown'};
const MODES = {remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site', unknown: 'Not stated'};
const VIEWS = {inbox: ['Inbox', 'Postings you have not decided on yet.'], good: ['Good matches', 'Undecided postings at or above your fit bar.'],
  shortlist: ['Shortlist', 'Postings you want to apply to.'], ready: ['Ready to send', 'CV and cover letter written and fact-checked.'],
  skipped: ['Skipped', 'Postings you passed on.'], all: ['All jobs', 'Everything in the database.']};
const countryName = c => c === 'REMOTE' ? 'Remote' : ((S.meta && S.meta.countries.find(x => x.code === c)) || {}).name || c || 'Unknown';

// ================================================================ navigation
function nav() {
  const f = S.facets || {views: {}}, v = f.views || {};
  const link = (href, label, n, dot) => `<a href="#${href}" ${('#' + href) === curHash() ? 'aria-current="page"' : ''}>${label}${dot ? '<span class="dot" title="New since you last looked"></span>' : ''}${n != null ? `<span class="n tnum">${n}</span>` : ''}</a>`;
  $('#nav').innerHTML = `
   <div class="grp">${link('overview', 'Overview')}</div>
   <div class="grp"><div class="gl">Jobs</div>
     ${link('jobs/inbox', 'Inbox', v.inbox, f.unseen_inbox > 0)}${link('jobs/good', 'Good matches', v.good)}
     ${link('jobs/shortlist', 'Shortlist', v.shortlist)}${link('jobs/ready', 'Ready to send', v.ready)}
     ${link('board', 'Applications', v.applications)}${link('jobs/skipped', 'Skipped', v.skipped)}${link('jobs/all', 'All jobs', v.all)}</div>
   <div class="grp"><div class="gl">Work</div>${link('people', 'People')}${link('sources', 'Sources')}</div>
   <div class="grp"><div class="gl">Setup</div>${link('settings', 'Settings')}${link('cv', 'My CV')}${link('activity', 'Activity')}</div>`;
}
const curHash = () => { const h = location.hash || '#overview'; const p = h.split('/'); return p[0] === '#jobs' ? p.slice(0, 2).join('/') : p[0] };

async function refreshFacets() { try { S.facets = await api('/api/facets'); nav() } catch (e) {} }

async function route() {
  const p = (location.hash || '#overview').slice(1).split('/');
  $('#side').classList.remove('open');
  S.selected.clear(); S.allMatching = false;
  $('.bulk') && $('.bulk').remove();
  if (p[0] === 'job') { S.view = 'all'; S.current = +p[1]; location.replace('#jobs/all/' + p[1]); return }
  S.route = p[0] || 'overview';
  nav();
  const main = $('#main');
  try {
    if (S.route === 'jobs') { S.view = VIEWS[p[1]] ? p[1] : 'inbox'; S.current = p[2] ? +p[2] : null; S.page = 0; await jobsPage() }
    else if (S.route === 'board') await boardPage();
    else if (S.route === 'people') await peoplePage();
    else if (S.route === 'sources') await sourcesPage();
    else if (S.route === 'settings') await settingsPage(p[1]);
    else if (S.route === 'cv') await cvPage();
    else if (S.route === 'activity') await activityPage();
    else await overviewPage();
  } catch (e) { main.innerHTML = `<div class="empty"><b>Could not load this page</b>${esc(e.message)}</div>` }
  main.focus({preventScroll: true});
}

// ================================================================ overview
async function overviewPage() {
  const d = await api('/api/dashboard'), c = d.counts, main = $('#main');
  const max = Math.max(1, ...d.per_day.map(x => x.collected));
  const warns = [];
  if (!d.llm_ready) warns.push('No AI key is set, so QC cannot run. Add OPENAI_API_KEY or ANTHROPIC_API_KEY to .env and restart, then choose the provider in <a href="#settings/ai">Settings</a>.');
  if (!d.profile_ok) warns.push('Your master CV is empty. Every QC and every letter is built from it: <a href="#cv">add it</a>.');
  (d.sources.failing || []).forEach(s => warns.push(`Source <b>${esc(s.name)}</b> failed last time: ${esc(s.last_error || '')}. <a href="#sources">Check sources</a>.`));
  const f = d.funnel, fmax = Math.max(1, f.collected);
  const usage = (d.usage || []).map(u => `<tr><td>${esc({screen: 'QC', generate: 'Writing', qc: 'Fact check', opener: 'Openers', extract: 'Reading pages'}[u.task] || u.task)}</td><td class="tnum">${u.calls}</td><td class="tnum faint">${u.input_tokens + u.output_tokens ? Math.max(1, Math.round((u.input_tokens + u.output_tokens) / 1000)) + 'k tokens' : ''}</td></tr>`).join('');
  main.innerHTML = `
  <div class="pagehead"><div class="grow"><h1>Overview</h1><p class="lede">Searching ${esc((d.countries || []).map(countryName).join(', ') || 'no countries')}. ${d.next_run ? 'Next search ' + nextIn(d.next_run) + '.' : 'Scheduled search is off.'}</p></div>
   <button class="btn primary" data-act="run">Search now</button></div>
  ${warns.map(w => `<div class="warn">${w}</div>`).join('')}
  <div class="stats">
    <a href="#jobs/good"><div class="num">${c.good_open}</div><div class="lab">Good matches to decide</div></a>
    <a href="#jobs/shortlist"><div class="num">${c.shortlisted}</div><div class="lab">On your shortlist</div></a>
    <a href="#jobs/ready"><div class="num">${c.ready}</div><div class="lab">Ready to send</div></a>
    <a href="#board"><div class="num">${c.in_process}</div><div class="lab">Applications in process</div></a>
    <a href="#board"><div class="num">${c.interviews}</div><div class="lab">Interviews</div></a>
  </div>
  <div class="cols">
    <div>
      <div class="panel"><h3>Best matches waiting for you</h3>
        ${d.top.length ? `<div class="list" style="border:0">${d.top.map(j => jobRow(j, false)).join('')}</div>` :
          `<p class="mute">Nothing above your fit bar yet. ${c.waiting ? `${plural(c.waiting, 'posting')} still wait for QC.` : ''}</p>`}
      </div>
      <div class="panel"><h3>Last 14 days</h3>
        <div class="bars" role="img" aria-label="Postings collected, checked and good matches per day">${d.per_day.map(x => `<div class="d" title="${esc(new Date(x.day).toLocaleDateString())}: ${x.collected} collected, ${x.screened} checked, ${x.good} good">
          <i class="g" style="height:${x.good / max * 100}%"></i><i class="s" style="height:${Math.max(0, x.screened - x.good) / max * 100}%"></i><i class="c" style="height:${Math.max(0, x.collected - x.screened) / max * 100}%"></i></div>`).join('')}</div>
        <div class="legend"><span><i style="background:var(--line)"></i>Collected</span><span><i style="background:var(--faint)"></i>QC done</span><span><i style="background:var(--fern)"></i>Good match</span></div>
      </div>
    </div>
    <div>
      <div class="panel"><h3>Today</h3>
        <div class="row" style="justify-content:space-between"><span>${plural(c.new_today, 'new posting')}</span><span class="mute">${c.screened_today} checked by QC</span></div>
        <div class="meter" title="AI calls today"><b style="width:${Math.min(100, d.calls_today / Math.max(1, d.call_cap || 1) * 100)}%"></b></div>
        <div class="hint">${d.calls_today} of ${d.call_cap || 'unlimited'} AI calls used today. Automatic QC: up to ${d.screen_cap.per_run} per search, ${d.screen_cap.per_day} per day.</div>
        ${usage ? `<table class="t" style="margin-top:10px">${usage}</table>` : ''}
      </div>
      <div class="panel"><h3>Funnel</h3><div class="funnel">${[['Collected', f.collected], ['Checked', f.screened], ['Good match', f.good], ['Written', f.written], ['Applied', f.applied], ['Interview', f.interview], ['Offer', f.offer]]
        .map(([l, n]) => `<div><span>${l}</span><span class="bar"><b style="width:${n / fmax * 100}%"></b></span><span class="tnum" style="text-align:right">${n}</span></div>`).join('')}</div></div>
      <div class="panel"><h3>Recent searches</h3>${runsList(d.runs, true)}</div>
    </div>
  </div>`;
  bindRows(main, id => { location.hash = '#jobs/good/' + id });
}
function nextIn(t) { const m = Math.round((new Date(t) - Date.now()) / 6e4); return m <= 0 ? 'any moment now' : m < 60 ? `in ${m} min` : `at ${new Date(t).toLocaleTimeString([], {timeStyle: 'short'})}` }
function runsList(runs, short) {
  if (!runs || !runs.length) return '<p class="mute">No search has run yet.</p>';
  return `<ul class="clean">${runs.map(r => {
    const s = r.summary || {}, col = s.collect || {}, sc = s.screen || {};
    const txt = r.status === 'running' ? '<span class="pulse"></span>Running' : r.status === 'queued' ? 'Waiting to start' :
      r.status === 'error' ? `<span class="stop">Failed: ${esc(r.error || '')}</span>` :
      `${plural(col.new || 0, 'new posting')}, ${sc.screened || 0} checked, ${sc.good || 0} good`;
    return `<li><div class="row" style="justify-content:space-between"><span>${txt}</span><span class="faint">${esc(ago(r.started_at) === 'today' ? new Date(r.started_at).toLocaleTimeString([], {timeStyle: 'short'}) : ago(r.started_at))}</span></div>
     ${!short && col.sources ? `<details><summary class="faint">Per source</summary><table class="t">${col.sources.map(x => `<tr><td>${esc(x.source)}</td><td><span class="chip ${x.status === 'ok' ? '' : x.status === 'skipped' ? 'mid' : 'stop'}">${esc(x.status)}</span></td><td class="tnum">${x.fetched} read, ${x.new} new</td><td class="faint">${esc(x.error || rejText(x.rejected))}</td></tr>`).join('')}</table></details>` : ''}</li>`
  }).join('')}</ul>`;
}
const rejText = r => Object.entries(r || {}).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k, v]) => `${v} ${k}`).join('; ');

// ================================================================ jobs list
function filterParams(extra = {}) {
  const f = S.filters, p = {view: S.view, sort: S.sort, ...extra};
  for (const k of ['country', 'category', 'level', 'stage', 'source', 'language', 'work_mode', 'decision']) if (f[k] && f[k].length) p[k] = f[k].join(',');
  for (const k of ['posted', 'q', 'remote', 'starred', 'unseen', 'docs', 'screened', 'fit_min', 'fit_max']) if (f[k] !== undefined && f[k] !== '' && f[k] !== false) p[k] = f[k];
  return p;
}
const qs = p => new URLSearchParams(p).toString();

async function jobsPage() {
  if (!S.sources) S.sources = (await api('/api/sources')).sources;
  const [title, lede] = VIEWS[S.view];
  $('#main').innerHTML = `
   <div class="pagehead"><div class="grow"><h1>${title}</h1><p class="lede" id="count">${lede}</p></div>
     <input type="search" class="searchbox" id="q" placeholder="Search title, company or place" value="${esc(S.filters.q || '')}" aria-label="Search jobs">
     <button class="btn" data-act="add-posting">Add a posting</button>
     <a class="btn quiet" id="export" href="#">Export CSV</a></div>
   <div class="filters" id="filters"></div>
   <div class="split ${S.current ? 'open' : ''}" id="split">
     <div class="list"><div class="listhead"><input type="checkbox" id="selall" aria-label="Select all on this page"><span id="lc" class="grow" style="flex:1"></span>
       <label class="faint" for="sort">Sort</label><select id="sort">${[['fit', 'Best fit'], ['posted', 'Newest posting'], ['fetched', 'Recently found'], ['keyword', 'Keyword score'], ['company', 'Company'], ['title', 'Title']].map(([k, l]) => `<option value="${k}" ${k === S.sort ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
       <div id="rows"><div class="empty"><span class="spin"></span></div></div><div id="pager"></div></div>
     <div class="detail" id="detail"></div></div>`;
  renderFilters();
  let t; $('#q').oninput = e => { clearTimeout(t); t = setTimeout(() => { S.filters.q = e.target.value.trim(); saveFilters(); S.page = 0; loadList() }, 250) };
  $('#sort').onchange = e => { S.sort = e.target.value; store.set('sort', S.sort); loadList() };
  $('#selall').onchange = e => { S.list.forEach(j => e.target.checked ? S.selected.add(j.id) : S.selected.delete(j.id)); S.allMatching = false; $$('#rows .job input').forEach(i => i.checked = e.target.checked); bulkBar() };
  $('#export').onclick = e => { e.preventDefault(); location.href = '/api/export.csv?' + qs(filterParams()) };
  await loadList();
  if (S.current) openDetail(S.current, false); else emptyDetail();
}
function saveFilters() { store.set('filters', S.filters) }
function emptyDetail() {
  const d = $('#detail'); if (!d) return;
  d.innerHTML = S.list.length ? `<div class="dsec empty" style="margin:0"><b>Pick a posting</b>Its QC result, documents and people show here.<br><br><span class="faint">Keys: <span class="kbd">j</span> <span class="kbd">k</span> move, <span class="kbd">s</span> shortlist, <span class="kbd">d</span> skip, <span class="kbd">q</span> run QC, <span class="kbd">w</span> write, <span class="kbd">x</span> select, <span class="kbd">?</span> all keys</span></div>` : '';
}

async function loadList(keepScroll) {
  const r = await api('/api/jobs?' + qs(filterParams({page: S.page, size: 60})));
  S.list = r.items; S.total = r.total;
  $('#lc') && ($('#lc').textContent = `${r.total} ${r.total === 1 ? 'posting' : 'postings'}`);
  const rows = $('#rows'); if (!rows) return;
  rows.innerHTML = r.items.length ? r.items.map(j => jobRow(j, true)).join('') : emptyList();
  const pages = Math.ceil(r.total / r.size);
  $('#pager').innerHTML = pages > 1 ? `<div class="pager"><button class="btn sm" id="prev" ${S.page ? '' : 'disabled'}>Previous</button><span>Page ${S.page + 1} of ${pages}</span><button class="btn sm" id="next" ${S.page + 1 < pages ? '' : 'disabled'}>Next</button></div>` : '';
  $('#prev') && ($('#prev').onclick = () => { S.page--; loadList() }); $('#next') && ($('#next').onclick = () => { S.page++; loadList() });
  bindRows(rows, id => openDetail(id, true));
  $$('input[data-sel]', rows).forEach(i => i.onchange = e => { const id = +e.target.closest('.job').dataset.id; e.target.checked ? S.selected.add(id) : S.selected.delete(id); S.allMatching = false; bulkBar() });
  bulkBar();
}
function emptyList() {
  const active = Object.values(S.filters).some(v => Array.isArray(v) ? v.length : v);
  if (active) return `<div class="empty"><b>No postings match these filters</b><button class="btn sm" data-act="clear-filters">Clear filters</button></div>`;
  return {inbox: '<div class="empty"><b>Inbox zero</b>Every posting has a decision. Press Search now to look for new ones.</div>',
    shortlist: '<div class="empty"><b>Nothing shortlisted</b>Press <span class="kbd">s</span> on a posting in the Inbox to keep it here.</div>',
    ready: '<div class="empty"><b>No documents yet</b>Open a good match and choose “Write CV and letter”.</div>'}[S.view] || '<div class="empty"><b>Nothing here</b></div>';
}
function jobRow(j, selectable) {
  const st = STAGES[j.status] || [j.status, ''];
  const chips = [];
  if (j.starred) chips.push('<span class="chip mid" title="Starred">★</span>');
  if (PENDING.includes(j.status)) chips.push(`<span class="chip mid"><span class="spin"></span> ${st[0]}</span>`);
  else if (['ready', 'qc_failed', 'needs_description', 'error'].includes(j.status)) chips.push(`<span class="chip ${st[1]}">${st[0]}</span>`);
  if (j.user_status !== 'open' && S.view !== 'shortlist') chips.push(`<span class="chip ${j.user_status === 'skipped' || j.user_status === 'rejected' ? '' : 'go'}">${DEC[j.user_status]}</span>`);
  const meta = [j.posted_at ? ago(j.posted_at) : 'date not given', j.level && j.level !== 'unknown' ? LEVELS[j.level] : '', j.category && j.category !== 'Other' ? j.category : '', j.source || 'Added by hand'].filter(Boolean);
  return `<div class="job ${j.seen === false && j.user_status === 'open' ? 'unseen' : ''} ${selectable ? '' : 'nosel'}" data-id="${j.id}" aria-current="${selectable && j.id === S.current}" tabindex="-1">
    ${selectable ? `<input type="checkbox" data-sel aria-label="Select" ${S.selected.has(j.id) || S.allMatching ? 'checked' : ''}>` : ''}
    <div class="fit ${fitClass(j.fit_score)}" title="${j.fit_score != null ? 'QC fit ' + j.fit_score + '%' : 'Not checked yet'}">${j.fit_score ?? 'not<br>checked'}</div>
    <div><div class="t">${esc(j.title)}</div><div class="co">${esc(j.company || 'Company not given')}${j.location ? ', ' + esc(j.location) : ''}${j.country === 'REMOTE' && !/remote/i.test(j.location) ? ', remote' : ''}</div>
    <div class="meta">${chips.join('')}${meta.map(esc).join('<span aria-hidden="true">/</span>')}</div></div></div>`;
}
function bindRows(root, onOpen) { $$('.job', root).forEach(r => r.onclick = e => { if (e.target.matches('input')) return; onOpen(+r.dataset.id) }) }

// ---------------------------------------------------------------- filter chips
function facetOptions(key) {
  const f = (S.facets || {})[key] || {};
  const names = {country: countryName, level: k => LEVELS[k] || k, language: k => LANGS[k] || k, work_mode: k => MODES[k] || k,
    decision: k => DEC[k] || k, stage: k => (STAGES[k] || [k])[0],
    source: k => k === 'manual' ? 'Added by hand' : ((S.sources || []).find(s => String(s.id) === k) || {}).name || 'Removed source'}[key] || (k => k);
  let keys = Object.keys(f);
  if (key === 'level') keys = Object.keys(LEVELS).filter(k => f[k]);
  if (key === 'stage') keys = ['new', 'screened', 'needs_description', 'ready', 'qc_failed', 'error'].filter(k => f[k]).concat(PENDING.some(k => f[k]) ? ['queued'] : []);
  return keys.map(k => [k, k === 'queued' ? 'Queued or running' : names(k), k === 'queued' ? PENDING.reduce((a, s) => a + (f[s] || 0), 0) : f[k]]);
}
const FCHIPS = [
  ['country', 'Country', 'multi'], ['category', 'Category', 'multi'], ['level', 'Level', 'multi'], ['posted', 'Posted', 'one'],
  ['fit', 'Fit', 'one'], ['stage', 'Stage', 'multi'], ['source', 'Source', 'multi'], ['more', 'More', 'more']];
const POSTED = [['', 'Any time'], ['1d', 'Last 24 hours'], ['3d', 'Last 3 days'], ['7d', 'Last 7 days'], ['14d', 'Last 14 days'], ['30d', 'Last 30 days'], ['older30', 'Older than 30 days'], ['unknown', 'Date not given']];
function fitPresets() { const m = minFit(); return [['', 'Any'], ['good', `Good match (${m}+)`], ['80', 'Strong (80+)'], ['low', `Below ${m}`], ['unchecked', 'Not checked yet']] }
function fitValue() { const f = S.filters; if (f.screened === 'no') return 'unchecked'; if (f.fit_max) return 'low'; if (f.fit_min == 80) return '80'; if (f.fit_min) return 'good'; return '' }
function setFit(v) { const f = S.filters; delete f.fit_min; delete f.fit_max; delete f.screened; if (v === 'good') f.fit_min = minFit(); if (v === '80') f.fit_min = 80; if (v === 'low') f.fit_max = minFit() - 1; if (v === 'unchecked') f.screened = 'no' }

function renderFilters() {
  const f = S.filters, box = $('#filters'); if (!box) return;
  const chipVal = key => {
    if (key === 'posted') return (POSTED.find(p => p[0] === (f.posted || '')) || [])[1];
    if (key === 'fit') return (fitPresets().find(p => p[0] === fitValue()) || [])[1];
    if (key === 'more') { const n = ['language', 'work_mode'].reduce((a, k) => a + ((f[k] || []).length), 0) + ['remote', 'starred', 'unseen', 'docs'].filter(k => f[k]).length + ((f.decision || []).length); return n ? n + ' on' : '' }
    const v = f[key] || []; if (!v.length) return '';
    const opts = Object.fromEntries(facetOptions(key).map(o => [o[0], o[1]]));
    return v.length > 2 ? v.length + ' selected' : v.map(x => opts[x] || x).join(', ');
  };
  const isOn = key => key === 'posted' ? !!f.posted : key === 'fit' ? !!fitValue() : !!chipVal(key);
  box.innerHTML = FCHIPS.map(([k, l]) => `<div class="fchip"><button class="${isOn(k) ? 'on' : ''}" data-chip="${k}" aria-haspopup="true">${l}${isOn(k) ? `: <span class="v">${esc(chipVal(k) || '')}</span>` : ''}</button></div>`).join('') +
    (Object.values(f).some(v => Array.isArray(v) ? v.length : v) ? '<button class="btn quiet sm" data-act="clear-filters">Clear filters</button>' : '');
  $$('[data-chip]', box).forEach(b => b.onclick = e => { e.stopPropagation(); openPop(b) });
}
function openPop(btn) {
  closePops();
  const key = btn.dataset.chip, f = S.filters, pop = document.createElement('div');
  pop.className = 'pop'; pop.onclick = e => e.stopPropagation();
  const checks = (k, opts) => opts.length ? opts.map(([v, l, n]) => `<label><input type="checkbox" data-k="${k}" value="${esc(v)}" ${(f[k] || []).includes(v) ? 'checked' : ''}>${esc(l)}<span class="c">${n ?? ''}</span></label>`).join('') : '<div class="faint" style="padding:6px">Nothing to filter yet</div>';
  const radios = (name, opts, cur) => opts.map(([v, l]) => `<label><input type="radio" name="${name}" value="${v}" ${v === cur ? 'checked' : ''}>${esc(l)}</label>`).join('');
  if (key === 'posted') pop.innerHTML = radios('posted', POSTED, f.posted || '');
  else if (key === 'fit') pop.innerHTML = radios('fit', fitPresets(), fitValue());
  else if (key === 'more') pop.innerHTML = `
    ${[['remote', 'Remote only'], ['starred', 'Starred'], ['unseen', 'Not opened yet'], ['docs', 'Has CV and letter']].map(([k, l]) => `<label><input type="checkbox" data-flag="${k}" ${f[k] ? 'checked' : ''}>${l}</label>`).join('')}
    <div class="faint" style="padding:8px 6px 2px;font-size:12px">Work mode</div>${checks('work_mode', facetOptions('work_mode'))}
    <div class="faint" style="padding:8px 6px 2px;font-size:12px">Posting language</div>${checks('language', facetOptions('language'))}
    ${S.view === 'all' ? `<div class="faint" style="padding:8px 6px 2px;font-size:12px">Your decision</div>${checks('decision', facetOptions('decision'))}` : ''}`;
  else pop.innerHTML = checks(key, facetOptions(key)) + `<div class="foot"><button class="btn quiet sm" data-clear>Clear</button><button class="btn sm" data-done>Done</button></div>`;
  btn.parentNode.appendChild(pop);
  const apply = () => { saveFilters(); S.page = 0; loadList(); renderFiltersKeepPop(key) };
  $$('input[type=checkbox][data-k]', pop).forEach(i => i.onchange = () => { const k = i.dataset.k; f[k] = $$(`input[data-k="${k}"]:checked`, pop).map(x => x.value); apply() });
  $$('input[data-flag]', pop).forEach(i => i.onchange = () => { if (i.checked) f[i.dataset.flag] = '1'; else delete f[i.dataset.flag]; apply() });
  $$('input[name=posted]', pop).forEach(i => i.onchange = () => { f.posted = i.value; apply(); closePops() });
  $$('input[name=fit]', pop).forEach(i => i.onchange = () => { setFit(i.value); apply(); closePops() });
  $('[data-clear]', pop) && ($('[data-clear]', pop).onclick = () => { f[key] = []; apply(); closePops() });
  $('[data-done]', pop) && ($('[data-done]', pop).onclick = closePops);
}
function renderFiltersKeepPop(key) {
  const pop = $('.pop'); renderFilters();
  if (pop) { const b = $(`[data-chip="${key}"]`); b && b.parentNode.appendChild(pop) }
}
function closePops() { $$('.pop').forEach(p => p.remove()) }
document.addEventListener('click', closePops);

// ---------------------------------------------------------------- bulk actions
function bulkBar() {
  $('.bulk') && $('.bulk').remove();
  const n = S.allMatching ? S.total : S.selected.size;
  if (!n || S.route !== 'jobs') return;
  const bar = document.createElement('div'); bar.className = 'bulk'; bar.setAttribute('role', 'toolbar');
  bar.innerHTML = `<b>${n} selected</b>
    ${!S.allMatching && S.total > S.selected.size && S.selected.size >= S.list.length ? `<button class="btn sm" data-b="all">Select all ${S.total}</button>` : ''}
    <button class="btn sm" data-b="decision:shortlisted">Shortlist</button><button class="btn sm" data-b="decision:skipped">Skip</button>
    <button class="btn sm" data-b="decision:open">Undecide</button>
    <button class="btn sm" data-b="screen">Run QC</button><button class="btn sm" data-b="generate">Write CV and letter</button>
    <button class="btn sm danger" data-b="delete">Delete</button><button class="btn sm" data-b="clear" aria-label="Clear selection">Cancel</button>`;
  document.body.appendChild(bar);
  $$('[data-b]', bar).forEach(b => b.onclick = () => bulkAction(b.dataset.b, b));
}
async function bulkAction(a, btn) {
  if (a === 'clear') { S.selected.clear(); S.allMatching = false; loadList(); return }
  if (a === 'all') { S.allMatching = true; $$('#rows .job input').forEach(i => i.checked = true); bulkBar(); return }
  const n = S.allMatching ? S.total : S.selected.size;
  const body = S.allMatching ? {filter: filterParams()} : {ids: [...S.selected]};
  if (a === 'delete') {
    const c = await confirmBox(`Delete ${plural(n, 'posting')}?`, 'Applications in process are kept. Blocked postings never come back in later searches.',
      [['delete_block', 'Delete and block', 'danger'], ['delete', 'Delete only', '']]);
    if (!c) return; a = c;
  }
  if (a === 'generate' && n > 3 && !await confirmBox(`Write documents for ${n} postings?`, `That is about ${n * 3} AI calls. Postings without full text are skipped.`, [['ok', 'Write them', 'primary']])) return;
  await busy(btn, async () => {
    const r = await api('/api/jobs/bulk', {json: {...body, action: a}});
    const verb = {delete: 'Deleted', delete_block: 'Deleted and blocked', screen: 'Queued for QC', generate: 'Queued for writing'}[a] || 'Updated';
    toast(`${verb}: ${r.affected}${r.kept_applications ? `. Kept ${r.kept_applications} application(s).` : ''}`);
    S.selected.clear(); S.allMatching = false;
    if (S.current && a.startsWith('delete')) { S.current = null; emptyDetail() }
    await loadList(); refreshFacets(); if (S.current) openDetail(S.current, false);
  });
}

// ================================================================ job detail
async function openDetail(id, push) {
  S.current = id;
  $$('#rows .job').forEach(r => r.setAttribute('aria-current', +r.dataset.id === id));
  $('#split') && $('#split').classList.add('open');
  if (push) history.replaceState(null, '', `#jobs/${S.view}/${id}`);
  const box = $('#detail'); if (!box) return;
  let j; try { j = await api('/api/jobs/' + id) } catch (e) { box.innerHTML = `<div class="dsec empty"><b>Gone</b>${esc(e.message)}</div>`; return }
  S.detail = j;
  const row = $(`#rows .job[data-id="${id}"]`); row && row.classList.remove('unseen');
  box.innerHTML = detailHTML(j, true);
  bindDetail(box, j, () => openDetail(id, false));
  if (window.innerWidth <= 900) window.scrollTo(0, 0);
}

function detailHTML(j, inList) {
  const f = j.fit || {}, d = j.document, st = STAGES[j.status] || [j.status, ''];
  const pending = PENDING.includes(j.status);
  const short = (j.description || '').length < 400;
  const facts = [['Posted', j.posted_at ? `${new Date(j.posted_at).toLocaleDateString()} (${ago(j.posted_at)})` : 'Not given'],
    ['Found', ago(j.fetched_at)], ['Level', LEVELS[j.level] || 'Not stated'], ['Category', j.category || 'Other'],
    ['Work mode', MODES[j.work_mode] || (j.remote ? 'Remote' : 'Not stated')], ['Country', countryName(j.country)],
    ['Language', f.language || LANGS[j.language] || 'Unknown'], ['Salary', j.salary || f.salary || 'Not stated'],
    ['Visa or relocation', {yes: 'Offered', no: 'Not offered'}[f.visa] || 'Not stated'], ['Source', j.source || 'Added by hand']];
  let h = `${inList ? '<button class="btn back" data-d="back">Back to list</button>' : ''}
  <div class="dhead">
    <h2>${esc(j.title)}</h2>
    <div class="where">${esc(j.company || 'Company not given')}${j.location ? ', ' + esc(j.location) : ''}</div>
    <div class="row" style="margin-top:14px">
      ${j.url ? `<a class="btn primary" href="${esc(safeUrl(j.url))}" target="_blank" rel="noopener noreferrer">Open posting</a>` : ''}
      <label class="faint" for="dec" style="margin-left:4px">Decision</label>
      <select id="dec" style="width:auto">${DECISIONS.map(([k, l]) => `<option value="${k}" ${k === j.user_status ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <button class="icon" data-d="star" aria-pressed="${j.starred}" title="${j.starred ? 'Remove star' : 'Star'}" style="font-size:18px;color:${j.starred ? 'var(--brass)' : ''}">${j.starred ? '★' : '☆'}</button>
      <span style="flex:1"></span>
      <button class="btn quiet sm danger" data-d="delete">Delete</button>
    </div>
    ${j.error ? `<p class="stop" style="margin:12px 0 0">${esc(j.error)}</p>` : ''}
  </div>`;

  // QC
  h += `<div class="dsec">`;
  if (j.fit_score != null) {
    h += `<div class="screenrow"><div class="fitbig ${fitClass(j.fit_score)}" style="color:var(--${{hi: 'fern', md: 'brass', lo: 'faint'}[fitClass(j.fit_score)]})">${j.fit_score}</div>
      <div><h3 style="margin:2px 0 4px">QC: ${j.fit_score >= minFit() ? 'good match' : j.fit_score >= minFit() - 20 ? 'partial match' : 'weak match'}</h3>
      <div>${esc(f.verdict || '')}</div>${f.summary ? `<p class="mute" style="margin:6px 0 0">${esc(f.summary)}</p>` : ''}
      ${(f.red_flags || []).length ? `<p class="stop" style="margin:6px 0 0">Watch out: ${f.red_flags.map(esc).join('; ')}</p>` : ''}</div></div>
      ${(f.matches || f.gaps) ? `<div class="grid2" style="margin-top:16px"><div><h3>What matches</h3><ul class="clean">${(f.matches || []).map(m => `<li><b>${esc(m.requirement)}</b><div class="mute">${esc(m.evidence)}</div></li>`).join('') || '<li class="mute">Nothing listed</li>'}</ul></div>
      <div><h3>What is missing</h3><ul class="clean">${(f.gaps || []).map(g => `<li><b>${esc(g.requirement)}</b> <span class="chip ${g.blocking ? 'stop' : 'mid'}">${g.blocking ? 'blocking' : 'negotiable'}</span><div class="mute">${esc(g.note)}</div></li>`).join('') || '<li class="mute">Nothing listed</li>'}</ul></div></div>` : ''}
      <div class="row" style="margin-top:12px"><button class="btn quiet sm" data-d="screen">Run QC again</button></div>`;
  } else if (pending && ['screen_queued', 'screening'].includes(j.status)) {
    h += `<h3><span class="spin"></span> QC is running</h3><p class="mute">This takes a few seconds.</p>`;
  } else if (short) {
    h += `<h3>Paste the full posting</h3><p class="mute">This source only gave a short excerpt${j.url ? ' (open the posting, copy all of its text)' : ''}. QC needs the full text.</p>
      <textarea id="desc" placeholder="Paste the full posting text here"></textarea>
      <div class="row" style="margin-top:10px"><button class="btn primary" data-d="paste">Run QC</button><button class="btn" data-d="paste-write">Run QC and write CV and letter</button></div>`;
  } else {
    h += `<h3>Not checked yet</h3><p class="mute">Automatic QC takes the best keyword matches first, within your limits. Run it now for this one posting (1 AI call).</p>
      <button class="btn primary" data-d="screen">Run QC now</button>`;
  }
  h += `<div class="kv">${facts.map(([k, v]) => `<div><span>${k}</span>${esc(v)}</div>`).join('')}</div></div>`;

  // documents
  if (d) {
    const qc = d.qc || {}, rev = qc.reviewer || {};
    const fails = (qc.hard_failures || []).concat((rev.fabricated || []).map(x => 'Not traceable: ' + x), rev.issues || []);
    h += `<div class="dsec"><div class="row" style="justify-content:space-between"><h3 style="margin:0">Fact check <span class="chip ${d.qc_passed ? 'go' : 'stop'}">${d.qc_passed ? 'passed' : 'failed'}</span></h3>
        <span class="faint">reviewer score ${qc.score ?? 0}, ${plural(d.attempts || 1, 'attempt')}, ${ago(d.created_at)}</span></div>
      ${fails.length ? `<ul class="clean" style="margin-top:10px">${fails.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : '<p class="mute" style="margin:8px 0 0">Every number, employer, title, date and skill was found in your master CV.</p>'}
      ${d.qc_passed ? '' : '<p class="stop">Do not send these documents as they are. Edit them, or write them again.</p>'}</div>
    <div class="dsec"><div class="row" style="justify-content:space-between"><h3 style="margin:0">Cover letter</h3><span class="faint" id="wc"></span></div>
      <textarea id="letter" style="min-height:330px;margin-top:10px">${esc(d.cover_letter)}</textarea>
      <div class="row" style="margin-top:10px"><button class="btn primary" data-d="copy">Copy letter</button><button class="btn" data-d="save-letter">Save edits</button>
        <a class="btn" href="/api/jobs/${j.id}/letter.docx">Word file</a></div></div>
    <div class="dsec"><div class="row" style="justify-content:space-between"><h3 style="margin:0">Tailored CV</h3>
        <div class="row"><a class="btn sm" href="/api/jobs/${j.id}/cv.docx">Word file</a><a class="btn sm" href="/api/jobs/${j.id}/cv.html" target="_blank">Print or save as PDF</a></div></div>
      <iframe class="cv" src="/api/jobs/${j.id}/cv.html" title="Tailored CV" style="margin-top:10px"></iframe>
      ${(d.changes || []).length ? `<details style="margin-top:10px"><summary class="mute">What changed from the master CV</summary><ul>${d.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul></details>` : ''}
      <div class="row" style="margin-top:12px"><button class="btn quiet sm" data-d="generate">Write again</button></div></div>`;
  } else if (['gen_queued', 'generating'].includes(j.status)) {
    h += `<div class="dsec"><h3><span class="spin"></span> Writing CV and cover letter</h3><p class="mute">Writing, then the fact check. Usually under a minute.</p></div>`;
  } else if (!short) {
    h += `<div class="dsec"><h3>CV and cover letter</h3><p class="mute">Written only from your master CV, then fact-checked. 2 to 4 AI calls.</p>
      <button class="btn primary" data-d="generate">Write CV and letter</button></div>`;
  }

  // people
  h += `<div class="dsec"><h3>People at ${esc(j.company || 'this company')}</h3>
    <div class="row"><button class="btn sm" data-d="findp">Find people with Apollo</button>${j.linkedin_search ? `<a class="btn sm" href="${esc(j.linkedin_search)}" target="_blank" rel="noopener noreferrer">Search on LinkedIn</a>` : ''}</div>
    ${(j.contacts || []).map(c => `<div class="person" data-c="${c.id}"><b>${esc(c.name)}</b> <span class="mute">${esc(c.title)}</span><br>
      ${c.linkedin_url ? `<a href="${esc(safeUrl(c.linkedin_url))}" target="_blank" rel="noopener noreferrer">LinkedIn profile</a> ` : ''}${c.email ? `<a href="mailto:${esc(c.email)}">${esc(c.email)}</a>` : ''}
      ${c.warning ? `<p class="mid">Check before sending: ${esc(c.warning)}</p>` : ''}
      <label class="f">Status</label><select data-cs style="width:auto">${[['to_contact', 'To contact'], ['request_sent', 'Request sent'], ['connected', 'Connected'], ['replied', 'Replied'], ['no_reply', 'No reply']].map(([k, l]) => `<option value="${k}" ${k === c.status ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <label class="f">Connection note <span data-n></span></label><textarea data-note style="min-height:80px">${esc(c.note)}</textarea>
      <label class="f">First message after they accept</label><textarea data-msg>${esc(c.message)}</textarea>
      <div class="row" style="margin-top:8px"><button class="btn sm primary" data-cn>Copy note</button><button class="btn sm" data-cm>Copy message</button><button class="btn sm" data-sv>Save edits</button><button class="btn sm" data-rw>Write again</button><button class="btn sm quiet danger" data-rm>Remove</button></div></div>`).join('') || '<p class="mute">Nobody added yet.</p>'}
    <details><summary class="mute">Add a person by hand</summary><div class="grid2" style="gap:0 14px"><div><label class="f" for="pn">Name</label><input id="pn"></div><div><label class="f" for="pt">Job title</label><input id="pt"></div>
      <div><label class="f" for="pl">LinkedIn URL</label><input id="pl" placeholder="https://"></div><div><label class="f" for="pe">Email</label><input id="pe"></div></div>
      <div class="row" style="margin-top:10px"><button class="btn primary sm" data-d="addp">Add and write an opener</button></div></details></div>
  <div class="dsec"><h3>Notes</h3><textarea id="notes" placeholder="Anything to remember: who referred you, salary talk, interview dates" style="min-height:80px">${esc(j.notes || '')}</textarea></div>
  <div class="dsec"><details ${d || j.fit_score == null ? '' : ''}><summary class="mute">Posting text (${(j.description || '').length.toLocaleString()} characters)</summary><pre class="posting" style="margin-top:12px">${esc(j.description || 'No text available.')}</pre></details></div>`;
  return h;
}

function bindDetail(box, j, reload) {
  const id = j.id, act = (k, fn) => $$(`[data-d="${k}"]`, box).forEach(b => b.onclick = e => fn(e.currentTarget));
  const after = async () => { await reload(); if ($('#rows')) loadList(); refreshFacets() };
  act('back', () => { S.current = null; $('#split').classList.remove('open'); history.replaceState(null, '', `#jobs/${S.view}`); emptyDetail() });
  $('#dec', box).onchange = async e => { await decide(id, e.target.value) };
  act('star', async () => { await api('/api/jobs/' + id, {json: {starred: !j.starred}}); after() });
  act('delete', async () => { const c = await confirmBox('Delete this posting?', 'Blocked postings never come back in later searches.', [['1', 'Delete and block', 'danger'], ['0', 'Delete only', '']]);
    if (c === null) return; await api(`/api/jobs/${id}?block=${c}`, {method: 'DELETE'}); toast('Deleted'); closeDrawer(); S.current = null; if ($('#rows')) { await loadList(); emptyDetail() } else route(); refreshFacets() });
  act('screen', b => busy(b, async () => { await api(`/api/jobs/${id}/screen`, {method: 'POST'}); toast('QC queued'); after(); watch(id) }));
  act('generate', b => busy(b, async () => { await api(`/api/jobs/${id}/generate`, {method: 'POST'}); toast('Writing queued'); after(); watch(id) }));
  const paste = write => b => busy(b, async () => { await api(`/api/jobs/${id}/description`, {json: {description: $('#desc', box).value, write}}); toast(write ? 'QC and writing queued' : 'QC queued'); after(); watch(id) });
  act('paste', paste(false)); act('paste-write', paste(true));
  act('findp', b => busy(b, async () => { const r = await api(`/api/jobs/${id}/contacts/find`, {method: 'POST'}); toast(`${r.added} added. Apollo matched ${r.company_matched}`); reload() }));
  act('addp', b => busy(b, async () => { await api(`/api/jobs/${id}/contacts`, {json: {name: $('#pn', box).value, title: $('#pt', box).value, linkedin_url: $('#pl', box).value, email: $('#pe', box).value}}); toast('Person added'); reload() }));
  const notes = $('#notes', box); notes.onblur = async () => { if (notes.value !== (j.notes || '')) { await api('/api/jobs/' + id, {json: {notes: notes.value}}); j.notes = notes.value; toast('Notes saved') } };
  const L = $('#letter', box);
  if (L) {
    const wc = () => $('#wc', box).textContent = (L.value.trim() ? L.value.trim().split(/\s+/).length : 0) + ' words'; wc(); L.oninput = wc;
    act('copy', async () => { await navigator.clipboard.writeText(L.value); toast('Letter copied') });
    act('save-letter', b => busy(b, async () => { await api(`/api/jobs/${id}/letter`, {json: {cover_letter: L.value}}); toast('Letter saved') }));
  }
  $$('.person', box).forEach(p => {
    const c = p.dataset.c, N = $('[data-note]', p), M = $('[data-msg]', p), cnt = () => $('[data-n]', p).textContent = `${N.value.length} of 300 characters`; cnt(); N.oninput = cnt;
    $('[data-cs]', p).onchange = async e => { await api('/api/contacts/' + c, {json: {status: e.target.value}}); toast('Status saved') };
    $('[data-cn]', p).onclick = async () => { await navigator.clipboard.writeText(N.value); toast('Note copied') };
    $('[data-cm]', p).onclick = async () => { await navigator.clipboard.writeText(M.value); toast('Message copied') };
    $('[data-sv]', p).onclick = e => busy(e.target, async () => { await api('/api/contacts/' + c, {json: {note: N.value, message: M.value}}); toast('Saved') });
    $('[data-rw]', p).onclick = e => busy(e.target, async () => { await api(`/api/contacts/${c}/rewrite`, {method: 'POST'}); reload() });
    $('[data-rm]', p).onclick = async () => { if (await confirmBox('Remove this person?', '', [['ok', 'Remove', 'danger']])) { await api('/api/contacts/' + c, {method: 'DELETE'}); reload() } };
  });
}
async function decide(id, status, advance) {
  await api('/api/jobs/' + id, {json: {user_status: status}});
  toast(`Marked ${DEC[status].toLowerCase()}`);
  refreshFacets();
  if (!$('#rows')) return;
  const idx = S.list.findIndex(x => x.id === id);
  await loadList();
  if (advance !== false && !S.list.find(x => x.id === id)) {
    const nx = S.list[Math.min(idx, S.list.length - 1)];
    if (nx) openDetail(nx.id, true); else { S.current = null; emptyDetail() }
  } else if (S.current === id) openDetail(id, false);
}
let watching = null;
function watch(id) {
  clearInterval(watching);
  let n = 0;
  watching = setInterval(async () => {
    if (++n > 90 || (S.current !== id && !$('#drawer:not([hidden])'))) return clearInterval(watching);
    try {
      const j = await api('/api/jobs/' + id);
      if (!PENDING.includes(j.status)) {
        clearInterval(watching);
        toast(j.status === 'ready' ? 'CV and letter are ready' : j.status === 'qc_failed' ? 'Written, but the fact check failed' : j.fit_score != null ? `QC done: ${j.fit_score}%` : (STAGES[j.status] || [j.status])[0]);
        if (S.current === id && $('#detail')) openDetail(id, false);
        if ($('#drawer:not([hidden])')) openDrawer(id);
        if ($('#rows')) loadList(); refreshFacets();
      }
    } catch (e) { clearInterval(watching) }
  }, 2500);
}

// ---------------------------------------------------------------- keyboard
document.addEventListener('keydown', e => {
  if (e.target.matches('input,textarea,select') || e.metaKey || e.ctrlKey || e.altKey) { if (e.key === 'Escape') e.target.blur(); return }
  if (e.key === 'Escape') { closePops(); closeModal(); closeDrawer(); return }
  if (S.route !== 'jobs') return;
  const idx = S.list.findIndex(x => x.id === S.current), cur = S.list[idx];
  const go = d => { const n = S.list[Math.max(0, Math.min(S.list.length - 1, (idx < 0 ? -1 : idx) + d))]; if (n) { openDetail(n.id, true); const r = $(`#rows .job[data-id="${n.id}"]`); r && r.scrollIntoView({block: 'nearest'}) } };
  const k = e.key;
  if (k === 'j' || k === 'ArrowDown') { e.preventDefault(); go(1) }
  else if (k === 'k' || k === 'ArrowUp') { e.preventDefault(); go(-1) }
  else if (k === '/') { e.preventDefault(); $('#q') && $('#q').focus() }
  else if (k === '?') shortcuts();
  else if (!cur) return;
  else if (k === 's') decide(cur.id, 'shortlisted');
  else if (k === 'd') decide(cur.id, 'skipped');
  else if (k === 'u') decide(cur.id, 'open');
  else if (k === 'a') decide(cur.id, 'applied');
  else if (k === 'q') api(`/api/jobs/${cur.id}/screen`, {method: 'POST'}).then(() => { toast('QC queued'); openDetail(cur.id, false); watch(cur.id) }).catch(x => toast(x.message));
  else if (k === 'w') api(`/api/jobs/${cur.id}/generate`, {method: 'POST'}).then(() => { toast('Writing queued'); openDetail(cur.id, false); watch(cur.id) }).catch(x => toast(x.message));
  else if (k === 'x') { const i = $(`#rows .job[data-id="${cur.id}"] input`); if (i) { i.checked = !i.checked; i.onchange({target: i}) } }
  else if (k === 'o' && cur.url) window.open(safeUrl(cur.url), '_blank', 'noopener');
  else if (k === 'Delete' || k === '#') $('[data-d="delete"]') && $('[data-d="delete"]').click();
});
function shortcuts() {
  modal(`<h2>Keyboard</h2><table class="t" style="margin-top:10px">${[['j or ↓', 'Next posting'], ['k or ↑', 'Previous posting'], ['s', 'Shortlist'], ['d', 'Skip'], ['a', 'Mark applied'], ['u', 'Back to undecided'],
    ['q', 'Run QC'], ['w', 'Write CV and letter'], ['x', 'Select'], ['o', 'Open the posting'], ['Delete', 'Delete'], ['/', 'Search'], ['Esc', 'Close']].map(([a, b]) => `<tr><td><span class="kbd">${a}</span></td><td>${b}</td></tr>`).join('')}</table>
    <div class="row" style="margin-top:16px;justify-content:flex-end"><button class="btn" data-m="close">Close</button></div>`);
}

// ================================================================ overlays
function modal(html) { const m = $('#modal'); m.innerHTML = `<div role="dialog" aria-modal="true">${html}</div>`; m.hidden = false; m.onclick = e => { if (e.target === m) closeModal() }; $$('[data-m=close]', m).forEach(b => b.onclick = closeModal); const f = $('input,textarea,button', m); f && f.focus(); return m }
function closeModal() { const m = $('#modal'); m.hidden = true; m.innerHTML = ''; m._resolve && m._resolve(null); m._resolve = null }
function confirmBox(title, text, buttons) {
  return new Promise(res => {
    const m = modal(`<h2>${esc(title)}</h2>${text ? `<p class="mute">${esc(text)}</p>` : ''}<div class="row" style="justify-content:flex-end;margin-top:18px"><button class="btn quiet" data-m="close">Cancel</button>${buttons.map(([v, l, c]) => `<button class="btn ${c === 'danger' ? 'primary' : c}" ${c === 'danger' ? 'style="background:var(--ox);border-color:var(--ox)"' : ''} data-v="${v}">${l}</button>`).join('')}</div>`);
    m._resolve = res;
    $$('[data-v]', m).forEach(b => b.onclick = () => { m._resolve = null; closeModal(); res(b.dataset.v) });
  });
}
async function openDrawer(id) {
  const dr = $('#drawer'); dr.hidden = false; dr.innerHTML = '<div><span class="spin"></span></div>';
  dr.onclick = e => { if (e.target === dr) closeDrawer() };
  const j = await api('/api/jobs/' + id);
  dr.innerHTML = `<div><div class="row" style="justify-content:flex-end;margin-bottom:8px"><button class="btn sm" data-x>Close</button></div>${detailHTML(j, false)}</div>`;
  $('[data-x]', dr).onclick = closeDrawer;
  bindDetail(dr, j, () => openDrawer(id));
  $('#dec', dr).onchange = async e => { await api('/api/jobs/' + id, {json: {user_status: e.target.value}}); toast('Saved'); refreshFacets(); if (S.route === 'board') boardPage() };
}
function closeDrawer() { const dr = $('#drawer'); if (!dr.hidden) { dr.hidden = true; dr.innerHTML = '' } }

function addPosting() {
  const m = modal(`<h2>Add a posting</h2><p class="mute">For postings from LinkedIn, Indeed or anywhere else. It goes through QC like the rest.</p>
   <div class="grid2" style="gap:0 14px"><div><label class="f" for="mt">Job title</label><input id="mt"></div><div><label class="f" for="mc">Company</label><input id="mc"></div>
   <div><label class="f" for="ml">Location</label><input id="ml" placeholder="Berlin, or Remote (EU)"></div><div><label class="f" for="mu">Link</label><input id="mu" placeholder="https://"></div></div>
   <label class="f" for="md">Full posting text</label><textarea id="md" style="min-height:200px"></textarea>
   <label class="row" style="margin-top:12px;gap:8px"><input type="checkbox" id="mw"> Also write the CV and cover letter</label>
   <div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn quiet" data-m="close">Cancel</button><button class="btn primary" id="madd">Add and run QC</button></div>`);
  $('#madd', m).onclick = e => busy(e.target, async () => {
    const r = await api('/api/jobs/manual', {json: {title: $('#mt').value, company: $('#mc').value, location: $('#ml').value, url: $('#mu').value, description: $('#md').value, write: $('#mw').checked}});
    closeModal(); toast('Added. QC is running.'); refreshFacets(); location.hash = `#jobs/all/${r.id}`; watch(r.id);
  });
}

// ================================================================ applications board
const COLS = [['applied', 'Applied'], ['screening', 'Recruiter call'], ['interview', 'Interview'], ['offer', 'Offer'], ['rejected', 'Rejected']];
async function boardPage() {
  const r = await api('/api/jobs?' + qs({view: 'applications', sort: 'fetched', size: 500}));
  const by = Object.fromEntries(COLS.map(([k]) => [k, []])); r.items.forEach(j => (by[j.user_status] || []).push(j));
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>Applications</h1><p class="lede">Drag a card to move it. Open one for its letter, people and notes.</p></div></div>
   ${r.items.length ? `<div class="board">${COLS.map(([k, l]) => `<div class="col" data-col="${k}"><h3><span>${l}</span><span class="faint tnum">${by[k].length}</span></h3>
     ${by[k].map(j => `<div class="card" draggable="true" data-id="${j.id}" tabindex="0"><div class="t">${esc(j.title)}</div><div class="co">${esc(j.company)}</div>
       <div class="faint" style="font-size:12.5px;margin-top:4px">${j.fit_score != null ? `Fit ${j.fit_score}` : ''}${j.people ? `, ${plural(j.people, 'person', 'people')}` : ''}</div></div>`).join('')}</div>`).join('')}</div>`
     : '<div class="empty"><b>No applications yet</b>Set a posting’s decision to Applied and it shows up here.</div>'}`;
  $$('.card').forEach(c => {
    c.onclick = () => openDrawer(+c.dataset.id);
    c.onkeydown = e => { if (e.key === 'Enter') openDrawer(+c.dataset.id) };
    c.ondragstart = e => { e.dataTransfer.setData('text/plain', c.dataset.id); c.classList.add('dragging') };
    c.ondragend = () => c.classList.remove('dragging');
  });
  $$('.col').forEach(col => {
    col.ondragover = e => { e.preventDefault(); col.classList.add('over') };
    col.ondragleave = () => col.classList.remove('over');
    col.ondrop = async e => { e.preventDefault(); col.classList.remove('over'); const id = +e.dataTransfer.getData('text/plain');
      try { await api('/api/jobs/' + id, {json: {user_status: col.dataset.col}}); refreshFacets(); boardPage() } catch (x) { toast(x.message) } };
  });
}

// ================================================================ people
async function peoplePage() {
  const rows = await api('/api/contacts');
  const CS = {to_contact: 'To contact', request_sent: 'Request sent', connected: 'Connected', replied: 'Replied', no_reply: 'No reply'};
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>People</h1><p class="lede">Everyone you plan to contact, across all postings. Nothing is ever sent for you.</p></div></div>
   ${rows.length ? `<div class="panel" style="padding:6px 8px;overflow-x:auto"><table class="t"><tr><th>Person</th><th>Posting</th><th>Status</th><th>Links</th></tr>
    ${rows.map(c => `<tr><td><b>${esc(c.name)}</b><div class="mute">${esc(c.title)}</div></td><td><a href="#" data-open="${c.job_id}">${esc(c.job_title)}</a><div class="mute">${esc(c.company)}</div></td>
      <td><span class="chip ${c.status === 'replied' ? 'go' : c.status === 'no_reply' ? '' : 'mid'}">${CS[c.status] || c.status}</span><div class="faint">${ago(c.status_at)}</div></td>
      <td>${c.linkedin_url ? `<a href="${esc(safeUrl(c.linkedin_url))}" target="_blank" rel="noopener noreferrer">LinkedIn</a>` : ''} ${c.email ? `<a href="mailto:${esc(c.email)}">Email</a>` : ''}</td></tr>`).join('')}</table></div>`
    : '<div class="empty"><b>Nobody yet</b>Open a posting and add the people you want to reach.</div>'}`;
  $$('[data-open]').forEach(a => a.onclick = e => { e.preventDefault(); openDrawer(+a.dataset.open) });
}

// ================================================================ sources
async function sourcesPage(prefill) {
  const d = await api('/api/sources'); S.sources = d.sources; S.engines = d.engines;
  const E = Object.fromEntries(d.engines.map(e => [e.kind, e]));
  const row = s => {
    const e = E[s.kind] || {label: s.kind}, cfgShow = Object.entries(s.config || {}).filter(([k]) => ['token', 'url', 'country'].includes(k)).map(([, v]) => v).join(', ');
    const status = !s.last_status ? '<span class="faint">Not run yet</span>' : `<span class="chip ${s.last_status === 'ok' ? 'go' : s.last_status === 'skipped' ? 'mid' : 'stop'}">${{ok: 'Working', skipped: 'Skipped', error: 'Failed'}[s.last_status] || s.last_status}</span>`;
    return `<tr data-s="${s.id}" style="${s.enabled ? '' : 'opacity:.55'}">
      <td><label class="switch" title="${s.enabled ? 'On' : 'Off'}"><input type="checkbox" data-tog ${s.enabled ? 'checked' : ''} aria-label="Use ${esc(s.name)}"><i></i></label></td>
      <td><b>${esc(s.name)}</b>${e.label !== s.name || cfgShow ? `<div class="mute" style="font-size:13px">${esc(e.label)}${cfgShow ? ': ' + esc(cfgShow) : ''}</div>` : ''}
        ${e.missing_keys && e.missing_keys.length ? `<div class="mid" style="font-size:12.5px">Needs ${e.missing_keys.join(', ')} in .env</div>` : ''}
        ${e.applies === false ? '<div class="faint" style="font-size:12.5px">None of your countries is covered</div>' : ''}</td>
      <td>${status}${s.last_error ? `<div class="faint" style="font-size:12.5px;max-width:320px">${esc(s.last_error)}</div>` : ''}</td>
      <td class="tnum" style="white-space:nowrap">${s.last_run_at ? `${s.last_count ?? 0} read, ${s.last_new ?? 0} new<div class="faint" style="font-size:12.5px" title="${esc(rejText(s.last_rejected))}">${ago(s.last_run_at)}</div>` : ''}</td>
      <td class="tnum" style="white-space:nowrap">${s.jobs}<div class="faint" style="font-size:12.5px">${s.good} good</div></td>
      <td style="white-space:nowrap;text-align:right"><button class="btn sm" data-run>Run</button> <button class="btn sm" data-test>Test</button> <button class="btn sm quiet" data-edit>Edit</button> <button class="btn sm quiet danger" data-rm>Remove</button></td></tr>`;
  };
  const groups = ['Job boards', 'Remote boards', 'Company career pages', 'Any source'];
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>Sources</h1><p class="lede">Where postings come from. National boards and aggregators follow the countries chosen in Settings. LinkedIn, Indeed, StepStone and XING forbid automated reading: use the Email alerts source or paste postings by hand.</p></div></div>
   <div class="panel" style="padding:6px 8px;overflow-x:auto"><table class="t"><tr><th></th><th>Source</th><th>Last run</th><th>Result</th><th>Jobs</th><th></th></tr>${d.sources.map(row).join('')}</table></div>
   <div class="panel" id="addsrc"><h2>Add a source</h2><p class="lede">Paste any careers page, job board or feed. The type is worked out for you.</p>
     <div class="row" style="margin-top:12px;flex-wrap:nowrap"><input id="durl" placeholder="https://jobs.lever.co/acme, a Workday site, a careers page, an RSS feed" aria-label="URL"><button class="btn primary" id="detect">Find it</button></div>
     <p class="hint" id="dnote"></p>
     <details style="margin-top:10px"><summary class="mute">Or choose the type yourself</summary>
       ${groups.map(g => `<div class="faint" style="margin:14px 0 6px;font-size:12.5px">${g}</div><div class="engines">${d.engines.filter(e => e.group === g).map(e => `<button class="engine" data-kind="${e.kind}" aria-pressed="false"><b>${esc(e.label)}</b><small>${esc(e.example || e.help || '')}</small></button>`).join('')}</div>`).join('')}
     </details>
     <div id="form"></div></div>`;
  $$('[data-s]').forEach(tr => {
    const id = +tr.dataset.s, s = d.sources.find(x => x.id === id);
    $('[data-tog]', tr).onchange = async e => { await api('/api/sources/' + id, {json: {enabled: e.target.checked}}); sourcesPage() };
    $('[data-run]', tr).onclick = e => busy(e.target, async () => { const r = await api(`/api/sources/${id}/run`, {method: 'POST'}); const x = r.sources[0]; toast(x.status === 'ok' ? `${x.fetched} read, ${x.new} new` : `${x.status}: ${x.error}`); sourcesPage(); refreshFacets() });
    $('[data-test]', tr).onclick = e => busy(e.target, async () => showTest(await api('/api/sources/test', {json: {kind: s.kind, config: s.config, name: s.name}})));
    $('[data-edit]', tr).onclick = () => editSource(s, E[s.kind]);
    $('[data-rm]', tr).onclick = async () => { const c = await confirmBox(`Remove ${s.name}?`, 'Jobs it found stay unless you also remove them. Applications are always kept.', [['1', 'Remove with its undecided jobs', 'danger'], ['0', 'Remove source only', '']]); if (c === null) return; await api(`/api/sources/${id}?jobs=${c}`, {method: 'DELETE'}); sourcesPage(); refreshFacets() };
  });
  $('#detect').onclick = e => busy(e.target, async () => {
    const r = await api('/api/sources/detect', {json: {url: $('#durl').value}});
    $('#dnote').textContent = r.note || '';
    if (r.kind) sourceForm(E[r.kind], r.config, r.name);
  });
  $('#durl').onkeydown = e => { if (e.key === 'Enter') $('#detect').click() };
  $$('.engine').forEach(b => b.onclick = () => { $$('.engine').forEach(x => x.setAttribute('aria-pressed', x === b)); sourceForm(E[b.dataset.kind], {}, '') });
}
function sourceForm(e, cfg, name) {
  const fields = e.fields || [];
  const known = new Set(fields.map(f => f.key));
  const extra = Object.fromEntries(Object.entries(cfg || {}).filter(([k]) => !known.has(k)));
  $('#form').innerHTML = `<div style="border-top:1px solid var(--line);margin-top:18px;padding-top:6px">
    <h3 style="margin-top:12px">${esc(e.label)}</h3>${e.help ? `<p class="mute" style="margin:0">${esc(e.help)}</p>` : ''}
    ${e.missing_keys && e.missing_keys.length ? `<p class="mid">Needs ${e.missing_keys.join(', ')} in .env before it can run.</p>` : ''}
    <label class="f" for="sname">Name</label><input id="sname" value="${esc(name || e.label)}">
    ${fields.map(f => `<label class="f" for="sf_${f.key}">${esc(f.label)}</label><input id="sf_${f.key}" data-cfg="${f.key}" placeholder="${esc(f.placeholder)}" value="${esc(cfg[f.key] ?? '')}">${f.help ? `<div class="hint">${esc(f.help)}</div>` : ''}`).join('')}
    <details ${e.advanced ? 'open' : ''}><summary class="mute" style="margin-top:12px">Advanced settings (JSON)</summary><textarea id="sextra" style="min-height:90px;font-family:ui-monospace,monospace;font-size:13px">${esc(JSON.stringify(extra, null, 2))}</textarea>
      ${e.kind === 'json_api' ? '<div class="hint">Example: {"fields": {"title": "name", "company": "org.name", "url": "link", "description": "body", "posted_at": "created"}, "method": "GET"}</div>' : ''}</details>
    <div class="row" style="margin-top:14px"><button class="btn" id="stest">Test without saving</button><button class="btn primary" id="sadd">Add source</button></div>
    <div id="sresult"></div></div>`;
  const collect = () => { let x = {}; try { x = JSON.parse($('#sextra').value || '{}') } catch (err) { throw new Error('Advanced settings must be valid JSON') }
    $$('[data-cfg]').forEach(i => { if (i.value.trim()) x[i.dataset.cfg] = i.value.trim() }); return x };
  $('#stest').onclick = ev => busy(ev.target, async () => showTest(await api('/api/sources/test', {json: {kind: e.kind, config: collect(), name: $('#sname').value}}), '#sresult'));
  $('#sadd').onclick = ev => busy(ev.target, async () => { await api('/api/sources', {json: {name: $('#sname').value, kind: e.kind, config: collect()}}); toast('Source added. It runs with the next search.'); sourcesPage() });
  $('#form').scrollIntoView({behavior: 'smooth', block: 'nearest'});
}
function showTest(r, target) {
  const html = `<div class="${target ? '' : ''}" style="margin-top:14px"><h3>${r.status === 'ok' ? `Read ${r.fetched}, would keep ${r.kept}` : r.status === 'skipped' ? 'Skipped' : 'Failed'}</h3>
    ${r.error ? `<p class="stop">${esc(r.error)}</p>` : ''}
    ${Object.keys(r.rejected || {}).length ? `<p class="mute">Dropped: ${esc(Object.entries(r.rejected).map(([k, v]) => `${v} ${k}`).join('; '))}</p>` : ''}
    ${(r.sample || []).length ? `<table class="t">${r.sample.map(x => `<tr><td><b>${esc(x.title)}</b><div class="mute">${esc(x.company)}, ${esc(x.location)}</div></td><td>${esc(countryName(x.country))}</td><td>${esc(LEVELS[x.level] || '')}</td><td class="faint">${x.posted_at ? ago(x.posted_at) : 'no date'}${x.chars < 400 ? ', excerpt only' : ''}${x.already_in_list ? ', already in your list' : ''}</td></tr>`).join('')}</table>` : ''}
    <p class="hint">A test reads one page with two of your queries and saves nothing.</p></div>`;
  if (target) $(target).innerHTML = html; else modal(html + '<div class="row" style="justify-content:flex-end;margin-top:12px"><button class="btn" data-m="close">Close</button></div>');
}
function editSource(s, e) {
  const m = modal(`<h2>Edit ${esc(s.name)}</h2><label class="f" for="en">Name</label><input id="en" value="${esc(s.name)}">
    <label class="f" for="ec">Settings (JSON)</label><textarea id="ec" style="min-height:160px;font-family:ui-monospace,monospace;font-size:13px">${esc(JSON.stringify(s.config || {}, null, 2))}</textarea>
    ${(e && e.fields || []).length ? `<div class="hint">Fields: ${e.fields.map(f => f.key).join(', ')}</div>` : ''}
    <div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn quiet" data-m="close">Cancel</button><button class="btn primary" id="esave">Save</button></div>`);
  $('#esave', m).onclick = ev => busy(ev.target, async () => { let c; try { c = JSON.parse($('#ec').value || '{}') } catch (x) { throw new Error('Settings must be valid JSON') }
    await api('/api/sources/' + s.id, {json: {name: $('#en').value, config: c}}); closeModal(); toast('Saved'); sourcesPage() });
}

// ================================================================ settings
function tagsInput(key, vals, ph) {
  return `<div class="tags" data-k="${key}" data-type="tags">${(vals || []).map(v => `<span>${esc(v)}<button type="button" aria-label="Remove ${esc(v)}">×</button></span>`).join('')}<input placeholder="${esc(ph || 'Type and press Enter')}" aria-label="Add to ${key}"></div>`;
}
function bindTags(root) {
  $$('.tags', root).forEach(t => {
    const inp = $('input', t);
    const add = v => { v = v.trim(); if (!v) return; const s = document.createElement('span'); s.innerHTML = `${esc(v)}<button type="button" aria-label="Remove">×</button>`; t.insertBefore(s, inp); dirty(t) };
    inp.onkeydown = e => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); inp.value.split(',').forEach(add); inp.value = '' } else if (e.key === 'Backspace' && !inp.value) { const l = inp.previousElementSibling; l && l.remove(); dirty(t) } };
    inp.onblur = () => { if (inp.value.trim()) { inp.value.split(',').forEach(add); inp.value = '' } };
    t.onclick = e => { if (e.target.matches('span button')) { e.target.parentNode.remove(); dirty(t) } else inp.focus() };
  });
}
function dirty(el) { const s = el.closest('.set'); s && s.classList.add('dirty'); const b = s && $('[data-save]', s); b && (b.disabled = false) }
const sw = (k, v, l) => `<label class="switch"><input type="checkbox" data-k="${k}" data-type="bool" ${v ? 'checked' : ''}><i></i><span>${l}</span></label>`;
const num = (k, v, l, hint) => `<label class="f" for="n_${k}">${l}</label><input type="number" id="n_${k}" data-k="${k}" data-type="int" value="${esc(v)}" min="0">${hint ? `<div class="hint">${hint}</div>` : ''}`;
const txt = (k, v, l, hint, ph) => `<label class="f" for="t_${k}">${l}</label><input id="t_${k}" data-k="${k}" data-type="text" value="${esc(v)}" placeholder="${esc(ph || '')}">${hint ? `<div class="hint">${hint}</div>` : ''}`;
const sel = (k, v, l, opts) => `<label class="f" for="s_${k}">${l}</label><select id="s_${k}" data-k="${k}" data-type="text" style="width:auto">${opts.map(([a, b]) => `<option value="${a}" ${a === v ? 'selected' : ''}>${b}</option>`).join('')}</select>`;
const section = (id, title, lede, body, extra = '') => `<section class="panel set" id="set-${id}"><h2>${title}</h2>${lede ? `<p class="lede">${lede}</p>` : ''}${body}<div class="savebar"><button class="btn primary" data-save disabled>Save</button>${extra}</div></section>`;

async function settingsPage(anchor) {
  S.meta = await api('/api/settings');
  const v = S.meta.values, M = S.meta;
  const europe = M.countries.filter(c => c.europe), rest = M.countries.filter(c => !c.europe);
  const cgrid = list => `<div class="countries">${list.map(c => `<label><input type="checkbox" data-country value="${c.code}" ${v.countries.includes(c.code) ? 'checked' : ''}>${esc(c.name)}<span class="cc">${c.code}</span></label>`).join('')}</div>`;
  const cats = Object.entries(v.categories || {});
  const toc = [['where', 'Countries and remote'], ['words', 'Search words'], ['levels', 'Levels and languages'], ['cats', 'Categories'], ['qc', 'Automatic QC'], ['writing', 'Writing'],
    ['you', 'About you'], ['ai', 'AI model'], ['schedule', 'Schedule and alerts'], ['people', 'People'], ['cleanup', 'Clean up']];
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>Settings</h1><p class="lede">Each section saves on its own. Search changes apply from the next search; use “Re-tag all jobs” to apply new categories to jobs already found.</p></div></div>
  <div class="setgrid"><div class="toc">${toc.map(([a, b]) => `<a href="#settings/${a}" data-toc="${a}">${b}</a>`).join('')}</div><div>
  ${section('where', 'Countries and remote', 'Postings outside these countries are dropped, except remote roles you allow below.',
    `<label class="f">Europe</label>${cgrid(europe)}<label class="f">Elsewhere</label>${cgrid(rest)}
     <label class="f">Remote roles</label><div class="seg" data-k="remote_scope" data-type="seg">${[['off', 'None'], ['countries', 'Only in my countries'], ['europe', 'Open to Europe or anywhere'], ['worldwide', 'Any remote role']].map(([a, b]) => `<button type="button" data-v="${a}" aria-pressed="${v.remote_scope === a}">${b}</button>`).join('')}</div>
     <div class="hint">“Open to Europe or anywhere” keeps remote roles for Europe, EMEA or worldwide, and drops ones restricted to the US or Asia.</div>
     ${num('max_age_days', v.max_age_days, 'Ignore postings older than (days)')}`)}
  ${section('words', 'Search words', 'Queries go to the job boards. The title and description rules decide what is kept, before any AI call. Whole words; “*” lets a word continue, for example agent* or *automatisierung.',
    `<label class="f">Search queries</label>${tagsInput('queries', v.queries, 'Add a query: n8n, AI automation engineer…')}
     <label class="f">Title must contain one of</label>${tagsInput('title_include', v.title_include)}<div class="hint">Empty means any title.</div>
     <label class="f">Title must not contain</label>${tagsInput('title_exclude', v.title_exclude)}
     <label class="f">Always keep when the posting mentions</label>${tagsInput('always_include', v.always_include)}
     <label class="f">A long description must mention one of</label>${tagsInput('description_keywords', v.description_keywords)}<div class="hint">Empty switches this check off.</div>`)}
  ${section('levels', 'Levels and languages', '',
    `<label class="f">Seniority levels to keep</label><div class="checks" data-k="levels" data-type="checks">${M.levels.map(l => `<label><input type="checkbox" value="${l.key}" ${v.levels.includes(l.key) ? 'checked' : ''}>${esc(l.label)}</label>`).join('')}</div>
     <label class="f">Posting languages QC should read</label><div class="checks" data-k="posting_languages" data-type="checks">${M.languages.map(l => `<label><input type="checkbox" value="${l.key}" ${v.posting_languages.includes(l.key) ? 'checked' : ''}>${esc(l.label)}</label>`).join('')}</div>
     <div class="hint">Postings written in other languages get a fit of 10 without an AI call, unless they say English is the working language.</div>`)}
  ${section('cats', 'Categories', 'A posting gets the first category whose words appear in its title; QC can correct it.',
    `<div id="cats">${cats.map(([n, k]) => catRow(n, k)).join('')}</div><button class="btn sm" type="button" id="addcat" style="margin-top:4px">Add category</button>`,
    '<button class="btn" type="button" id="retag">Re-tag all jobs</button>')}
  ${section('qc', 'Automatic QC', 'After each search, QC checks postings against your CV: fit score, verdict, matches and gaps. Postings you open can always be checked by hand, without these limits.',
    `${sw('auto_screen', v.auto_screen, 'Run QC automatically after each search')}
     <div class="grid2" style="gap:0 20px">${num('screen_per_run', v.screen_per_run, 'Postings per search', 'One AI call each.')}${num('screen_per_day', v.screen_per_day, 'Postings per day')}</div>
     ${sel('screen_order', v.screen_order, 'Check first', [['keyword', 'Best keyword match'], ['newest', 'Newest posting']])}
     <div class="grid2" style="gap:0 20px">${num('min_fit', v.min_fit, 'Good match from (fit %)', 'Drives the Good matches view and alerts.')}${num('auto_skip_below', v.auto_skip_below, 'Skip automatically below (fit %)', '0 keeps everything undecided.')}</div>`)}
  ${section('writing', 'Writing', 'CV and cover letter are written when you ask. Automatic writing is off unless you turn it on here.',
    `${sw('auto_generate', v.auto_generate, 'Also write automatically for strong matches')}
     <div class="grid2" style="gap:0 20px">${num('auto_generate_min_fit', v.auto_generate_min_fit, 'Write automatically from (fit %)')}${num('generate_per_day', v.generate_per_day, 'Automatic writing per day')}</div>
     <div class="grid2" style="gap:0 20px">${num('letter_min_words', v.letter_min_words, 'Letter: minimum words')}${num('letter_max_words', v.letter_max_words, 'Letter: maximum words')}</div>
     ${num('qc_min', v.qc_min, 'Fact check: reviewer score needed to pass')}
     <label class="f">Words that must never appear (client or brand names)</label>${tagsInput('banned_terms', v.banned_terms, 'Add a word')}`)}
  ${section('you', 'About you', 'QC uses this with your master CV. Be precise: a wrong line here skews every score.',
    `${txt('candidate_location', v.candidate_location, 'Where you are')}${txt('candidate_mobility', v.candidate_mobility, 'Where you can work')}
     ${txt('candidate_languages', v.candidate_languages, 'Languages and levels')}
     <label class="f">Hard rules for QC</label><textarea data-k="hard_rules" data-type="lines" style="min-height:110px">${esc((v.hard_rules || []).join('\n'))}</textarea><div class="hint">One rule per line.</div>`)}
  ${section('ai', 'AI model', 'API keys live in .env on the server and never in this panel.',
    `${sel('llm_provider', v.llm_provider, 'Provider', [['openai', 'OpenAI'], ['anthropic', 'Anthropic (Claude)'], ['compatible', 'OpenAI-compatible (OpenRouter, Groq, Gemini, Ollama)']])}
     ${txt('llm_model', v.llm_model, 'Model', 'Used for everything unless set below.', 'gpt-4o, claude-sonnet-…')}
     <div class="grid2" style="gap:0 20px">${txt('screen_model', v.screen_model, 'Model for QC (optional)', 'A cheaper model is fine here.')}${txt('writer_model', v.writer_model, 'Model for writing (optional)')}</div>
     ${txt('qc_model', v.qc_model, 'Model for the fact check (optional)', 'A stronger model catches more.')}
     ${txt('llm_base_url', v.llm_base_url, 'Endpoint for the compatible provider', '', 'https://openrouter.ai/api/v1')}
     ${num('llm_daily_call_cap', v.llm_daily_call_cap, 'Most AI calls per day', 'Everything stops at this number until midnight. 0 means no limit.')}
     <label class="f">Keys found in .env</label><div class="checks">${Object.entries(M.keys).map(([k, ok]) => `<span class="chip ${ok ? 'go' : ''}">${ok ? '✓' : '–'} ${esc(k)}</span>`).join('')}</div>`)}
  ${section('schedule', 'Schedule and alerts', 'The built-in schedule replaces the n8n workflow. Use one of the two, not both.',
    `${sw('schedule_enabled', v.schedule_enabled, 'Search on a schedule')}${num('schedule_minutes', v.schedule_minutes, 'Every (minutes)')}
     ${txt('telegram_chat_id', v.telegram_chat_id, 'Telegram chat id', 'Needs TELEGRAM_BOT_TOKEN in .env. Sends strong new matches and failing sources.')}
     ${num('notify_min_fit', v.notify_min_fit, 'Alert from (fit %)')}${txt('panel_url', v.panel_url, 'Panel address for links in alerts', '', 'https://jobs.example.com')}`,
    '<button class="btn" type="button" id="testtg">Send a test alert</button>')}
  ${section('people', 'People', 'Apollo finds people at the hiring company; nothing is ever sent for you.',
    `<label class="f">Job titles to look for</label>${tagsInput('contact_titles', v.contact_titles)}
     ${num('contacts_per_job', v.contacts_per_job, 'People per posting')}${sw('apollo_auto', v.apollo_auto, 'Find people automatically when documents pass the fact check')}`)}
  <section class="panel set" id="set-cleanup"><h2>Clean up</h2><p class="lede">Deletes undecided and skipped postings. Starred postings and applications are never touched.</p>
    <div class="row" style="margin-top:12px"><span>Older than</span><input type="number" id="cdays" value="30" min="1" style="width:90px"><span>days</span>
      <label class="row" style="gap:6px;margin-left:10px"><input type="checkbox" id="cblock"> and block them</label>
      <button class="btn danger" id="cgo">Delete</button></div>
    <h3 style="margin-top:22px">Blocked postings</h3><p class="mute" id="blk">Loading…</p></section>
  </div></div>`;
  bindTags($('#main'));
  $$('.set').forEach(sec => {
    $$('input,select,textarea', sec).forEach(i => i.addEventListener(i.type === 'checkbox' || i.tagName === 'SELECT' ? 'change' : 'input', () => dirty(i)));
    $$('.seg button', sec).forEach(b => b.onclick = () => { $$('button', b.parentNode).forEach(x => x.setAttribute('aria-pressed', x === b)); dirty(b) });
    const save = $('[data-save]', sec); save && (save.onclick = () => busy(save, async () => { await api('/api/settings', {json: collectSettings(sec)}); S.meta = await api('/api/settings'); sec.classList.remove('dirty'); toast('Saved'); refreshFacets() }).then(() => { save.disabled = true }));
  });
  $('#addcat').onclick = () => { $('#cats').insertAdjacentHTML('beforeend', catRow('', [])); dirty($('#cats')) };
  $('#cats').onclick = e => { if (e.target.matches('[data-rmcat]')) { e.target.closest('.catrow').remove(); dirty($('#cats')) } };
  $('#retag').onclick = e => busy(e.target, async () => { const r = await api('/api/retag', {method: 'POST'}); toast(`Re-tagged ${r.updated} jobs`); refreshFacets() });
  $('#testtg').onclick = e => busy(e.target, async () => { await api('/api/notify/test', {method: 'POST'}); toast('Test alert sent') });
  $('#cgo').onclick = async e => { const days = +$('#cdays').value; if (!await confirmBox(`Delete undecided postings older than ${days} days?`, 'Applications and starred postings stay.', [['ok', 'Delete', 'danger']])) return;
    busy(e.target, async () => { const r = await api('/api/cleanup', {json: {days, block: $('#cblock').checked}}); toast(`Deleted ${r.deleted}`); refreshFacets() }) };
  api('/api/blocked').then(b => { $('#blk').innerHTML = b.length ? `${plural(b.length, 'posting')} will not come back. <button class="btn sm" id="unb">Unblock all</button>` : 'None.'; $('#unb') && ($('#unb').onclick = async () => { await api('/api/blocked', {method: 'DELETE'}); toast('Unblocked'); settingsPage('cleanup') }) });
  $$('[data-toc]').forEach(a => a.onclick = e => { e.preventDefault(); $('#set-' + a.dataset.toc).scrollIntoView({behavior: 'smooth'}); history.replaceState(null, '', '#settings/' + a.dataset.toc) });
  if (anchor && $('#set-' + anchor)) $('#set-' + anchor).scrollIntoView();
}
function catRow(name, kws) { return `<div class="catrow"><input data-catname value="${esc(name)}" placeholder="Category name" aria-label="Category name"><input data-catkw value="${esc((kws || []).join(', '))}" placeholder="words, separated by commas" aria-label="Category words"><button class="icon" type="button" data-rmcat aria-label="Remove category">×</button></div>` }
function collectSettings(sec) {
  const out = {};
  if ($('[data-country]', sec)) out.countries = $$('[data-country]:checked', sec).map(i => i.value);
  if ($('#cats', sec)) { const c = {}; $$('.catrow', sec).forEach(r => { const n = $('[data-catname]', r).value.trim(); if (n) c[n] = $('[data-catkw]', r).value.split(',').map(x => x.trim()).filter(Boolean) }); out.categories = c }
  $$('[data-k]', sec).forEach(el => {
    const k = el.dataset.k, t = el.dataset.type;
    if (t === 'bool') out[k] = el.checked;
    else if (t === 'int') out[k] = +el.value || 0;
    else if (t === 'text') out[k] = el.value;
    else if (t === 'lines') out[k] = el.value.split('\n').map(x => x.trim()).filter(Boolean);
    else if (t === 'tags') out[k] = $$('span', el).map(s => s.firstChild.textContent.trim());
    else if (t === 'checks') out[k] = $$('input:checked', el).map(i => i.value);
    else if (t === 'seg') out[k] = ($('[aria-pressed=true]', el) || {}).dataset.v;
  });
  return out;
}

// ================================================================ my CV
async function cvPage() {
  const p = await api('/api/profile');
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>My CV</h1><p class="lede">Every QC, CV and letter is built only from this text. The fact check rejects any number, employer, title, date or skill that is not written here.</p></div></div>
   <div class="panel"><label class="f" for="up" style="margin-top:0">Replace from a file (PDF, Word, Markdown or text)</label><input type="file" id="up" accept=".pdf,.docx,.md,.txt">
   <label class="f" for="cv">Master CV</label><textarea id="cv" style="min-height:460px">${esc(p.cv_text)}</textarea>
   <label class="f" for="ef">Extra true facts that are not on the CV</label><textarea id="ef" placeholder="Tools you have really used, project details, availability, work permit">${esc(p.extra_facts)}</textarea>
   <div class="row" style="margin-top:14px"><button class="btn primary" id="psave">Save</button><span class="faint">${p.updated_at ? 'Last saved ' + when(p.updated_at) : ''}</span></div></div>`;
  $('#up').onchange = async e => { const f = e.target.files[0]; if (!f) return; const fd = new FormData(); fd.append('file', f);
    try { const r = await api('/api/profile/extract', {method: 'POST', body: fd}); $('#cv').value = r.text; toast('Text extracted. Check it, then save.') } catch (x) { toast(x.message) } };
  $('#psave').onclick = e => busy(e.target, async () => { await api('/api/profile', {json: {cv_text: $('#cv').value, extra_facts: $('#ef').value}}); toast('Saved') });
}

// ================================================================ activity
async function activityPage() {
  const runs = await api('/api/runs');
  $('#main').innerHTML = `<div class="pagehead"><div class="grow"><h1>Activity</h1><p class="lede">Every search, with what each source returned and why postings were dropped.</p></div><button class="btn primary" data-act="run">Search now</button></div>
   <div class="panel">${runsList(runs, false)}</div>`;
}

// ================================================================ run status
async function poll() {
  try {
    const s = await api('/api/run/status');
    const box = $('#runbox'), a = s.active;
    let line = a ? `<span class="pulse"></span><b>${a.status === 'queued' ? 'Starting search' : 'Searching'}</b>` :
      s.queue ? `<span class="pulse"></span><b>${plural(s.queue, 'job')} in the queue</b>` :
      s.schedule_enabled && s.next_run ? `Next search ${nextIn(s.next_run)}` : 'Scheduled search is off';
    box.innerHTML = `<div class="state">${line}</div><button class="btn sm primary" data-act="run" ${a ? 'disabled' : ''} style="width:100%;justify-content:center">Search now</button>`;
    if (S.lastActive && !a) {
      const last = s.last || {}, sm = last.summary || {};
      toast(last.status === 'error' ? 'Search failed: ' + (last.error || '') : `Search finished: ${(sm.collect || {}).new || 0} new, ${(sm.screen || {}).screened || 0} checked`);
      refreshFacets();
      if (S.route === 'jobs') loadList(); else if (S.route === 'overview' || S.route === 'activity') route();
    }
    S.lastActive = a ? a.id : null;
  } catch (e) {}
}
document.addEventListener('click', e => {
  const t = e.target.closest('[data-act]'); if (!t) return;
  const a = t.dataset.act;
  if (a === 'run') busy(t, async () => { const r = await api('/api/run', {method: 'POST'}); toast(r.already ? 'A search is already running' : 'Search started'); S.lastActive = r.run; poll() });
  if (a === 'add-posting') addPosting();
  if (a === 'clear-filters') { S.filters = {}; saveFilters(); renderFilters(); S.page = 0; loadList(); if ($('#q')) $('#q').value = '' }
});
$('#menu').onclick = e => { e.stopPropagation(); $('#side').classList.toggle('open') };
document.addEventListener('click', e => { if (!e.target.closest('#side') && !e.target.closest('#menu')) $('#side').classList.remove('open') });

window.addEventListener('hashchange', route);
(async () => {
  try { S.meta = await api('/api/settings') } catch (e) {}
  await refreshFacets();
  await route();
  poll(); setInterval(poll, 4000); setInterval(refreshFacets, 30000);
})();
