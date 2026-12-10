const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const api = async (p, opts) => {
  const r = await fetch(p, opts);
  if (!r.ok) throw new Error((await r.text()).slice(0, 300));
  return r.json();
};
const post = (p, body) => api(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
let currentFeatures = {};
function selectedChannelId() { return localStorage.getItem('studio-channel') || null; }
async function loadChannelSelector() {
  const chans = await api('/api/channels').catch(() => []);
  const sel = $('#channelSel');
  if (!sel) return;
  sel.innerHTML = chans.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('') || '<option value="">No channel yet</option>';
  const cur = selectedChannelId();
  if (cur && chans.some(c => c.id === cur)) sel.value = cur;
  else if (chans[0]) { sel.value = chans[0].id; localStorage.setItem('studio-channel', chans[0].id); }
}
$('#channelSel')?.addEventListener('change', e => { localStorage.setItem('studio-channel', e.target.value); refresh(); });
$('#addChannelBtn')?.addEventListener('click', async () => {
  const ch = await post('/api/channels', { name: $('#newChName').value || 'New channel', niche: $('#newChNiche').value || '', language: 'en' });
  localStorage.setItem('studio-channel', ch.id);
  $('#channelMsg').textContent = 'Channel added and selected.';
  refresh();
});

// ---------- navigation ----------
window.go = view => {
  $$('#nav button').forEach(x => x.classList.toggle('active', x.dataset.view === view));
  $$('.view').forEach(v => v.classList.toggle('hidden', v.id !== 'view-' + view));
  refresh();
};
$$('#nav button').forEach(b => b.addEventListener('click', () => go(b.dataset.view)));

// ---------- theme ----------
function applyTheme(t) { document.documentElement.dataset.theme = t; localStorage.setItem('studio-theme', t); const s = $('#themeSel'); if (s) s.value = t; }
$('#themeSel')?.addEventListener('change', e => applyTheme(e.target.value));
applyTheme(localStorage.getItem('studio-theme') || 'deep-dark');

// ---------- shared ----------
function jobHTML(j, withActions) {
  const cp = j.checkpoint || {};
  const stage = cp.stage || '—';
  let acts = '';
  if (withActions && cp.script) acts = `<button onclick="openScript('${j.id}')">Edit script</button> `;
  if (withActions && (j.state === 'failed' || j.state === 'paused'))
    acts += `<button onclick="retryJob('${j.id}')">Retry / resume</button>`;
  return `<div class="job"><div class="job-head"><strong>${esc(j.payload.topic || j.kind)}</strong>
    <span class="pill ${esc(j.state)}">${esc(j.state)}</span></div>
    <div class="muted small">stage: ${esc(stage)} · attempts ${j.attempts}${j.error ? ' · ' + esc(j.error) : ''}</div>
    <div style="margin-top:8px">${acts}</div></div>`;
}
window.retryJob = async id => { await api(`/api/jobs/${id}/retry`, { method: 'POST' }); refresh(); };

async function loadFeatures() {
  currentFeatures = await api('/api/features');
  $('#freeBadge').className = 'badge ' + (currentFeatures.STRICT_FREE_MODE ? 'ok' : 'warn');
  $('#freeBadge').textContent = currentFeatures.STRICT_FREE_MODE ? 'STRICT_FREE_MODE ● FREE ONLY' : 'STRICT_FREE_MODE ○ OFF';
  const st = $('#strictToggle'); if (st) st.checked = !!currentFeatures.STRICT_FREE_MODE;
  $$('[data-feature]').forEach(el => {
    const k = el.dataset.feature, v = currentFeatures[k];
    if (el.type === 'checkbox') el.checked = (v === '1' || v === true);
    else if (v !== undefined) el.value = v;
  });
  const wiz = await api('/api/wizard').catch(() => ({ done: true }));
  $('#wizardBanner')?.classList.toggle('hidden', !!wiz.done);
}
window.skipWizard = async () => { await post('/api/wizard/complete'); refresh(); };

async function setFeature(key, value) {
  if (key === 'STRICT_FREE_MODE') { await post('/api/settings', { strict_free_mode: value === '1' || value === true }); }
  else await post('/api/features', { key, value: String(value) });
  await loadFeatures();
}
$$('[data-feature]').forEach(el => el.addEventListener('change', () =>
  setFeature(el.dataset.feature, el.type === 'checkbox' ? (el.checked ? '1' : '0') : el.value)));
$('#strictToggle')?.addEventListener('change', e => setFeature('STRICT_FREE_MODE', e.target.checked ? '1' : '0'));

// ---------- overview / queue / videos ----------
async function loadOverview() {
  const [hw, jobs, videos] = await Promise.all([api('/api/hardware'), api('/api/jobs'), api('/api/videos')]);
  $('#healthLine').textContent = `Backend ● · FFmpeg ${hw.ffmpeg_available ? '✓' : 'missing'}`;
  const done = videos.filter(v => v.status === 'rendered_qc_pass').length;
  $('#dashCards').innerHTML = [
    ['Mac', `${esc(hw.chip)}<br><span class="muted small">${hw.total_ram_gb} GB · ${hw.cpu_cores} cores</span>`],
    ['Tier', hw.tier], ['Inference budget', hw.inference_budget_gb + ' GB'],
    ['Videos rendered', done], ['Jobs', jobs.length], ['Free disk', hw.free_disk_gb + ' GB'],
  ].map(([k, v]) => `<div class="card"><div class="k">${k}</div><div class="v" style="font-size:20px">${v}</div></div>`).join('');
  $('#hwPanel').innerHTML = `<p><strong>${esc(hw.chip)}</strong> · ${esc(hw.os_version)} · ${esc(hw.architecture)}</p><p class="muted">${hw.notes.map(esc).join('<br>')}</p>`;
  $('#recentJobs').innerHTML = jobs.slice(0, 5).map(j => jobHTML(j, false)).join('') || '<p class="muted">No jobs yet.</p>';
}
async function loadQueue() {
  const jobs = await api('/api/jobs');
  $('#queueList').innerHTML = jobs.map(j => jobHTML(j, true)).join('') || '<p class="muted">No jobs yet.</p>';
}
let editingJob = null;
window.openScript = async id => {
  editingJob = id;
  const d = await api(`/api/jobs/${id}/script`);
  const scenes = (d.script && d.script.scenes) || [];
  $('#sceneRows').innerHTML = scenes.map((s, i) => `
    <div class="job"><strong>Scene ${i} — ${esc(s.section || '')}</strong>
    <textarea data-scene="${i}" rows="3" style="width:100%;margin-top:8px;background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:10px;padding:10px">${esc(s.narration)}</textarea>
    <button type="button" onclick="regenScene(${i})">Regenerate scene ${i} image</button></div>`).join('')
    || '<p class="muted">No script yet for this job.</p>';
  $('#scriptEditor').classList.remove('hidden');
  $('#scriptEditor').scrollIntoView({ behavior: 'smooth' });
};
window.regenScene = async idx => {
  const r = await api(`/api/jobs/${editingJob}/scenes/${idx}/regen-image`, { method: 'POST' });
  $('#scriptMsg').textContent = `Scene ${idx} image regenerated (${r.provider}). Save/requeue to re-render.`;
};
$('#saveScriptBtn')?.addEventListener('click', async () => {
  const scenes = $$('#sceneRows textarea').map((t, i) => ({ index: i, section: 'Scene', narration: t.value, visual_brief: 'Illustration for scene ' + i, motion: 'slow_zoom_in' }));
  // preserve original sections/briefs when available via re-fetch merge is skipped: names kept simple
  await post(`/api/jobs/${editingJob}/script`, { scenes });
  $('#scriptMsg').textContent = 'Saved — downstream stages re-queued.';
  refresh();
});

async function loadVideos() {
  const [videos, records] = await Promise.all([api('/api/videos'), api('/api/publish-records').catch(() => [])]);
  const pub = {};
  records.forEach(r => { if (!pub[r.video_id]) pub[r.video_id] = r; });
  $('#videoList').innerHTML = videos.map(v => {
    const p = pub[v.id];
    return `<div class="video-card">
    ${v.thumbnail_path ? `<img src="/media/${v.id}/thumbnail.png" alt="">` : ''}
    <h3 style="margin:12px 0 4px">${esc(v.title || v.topic)}</h3>
    <div class="muted small">${esc(v.status)}${v.quality_score != null ? ` · QC <span class="score">${v.quality_score}</span>` : ''}${v.duration_sec ? ` · ${Math.round(v.duration_sec)}s` : ''}</div>
    ${p ? `<div class="muted small">publish: ${esc(p.status)} ${esc(p.provider)} ${p.url ? '· <a href="' + esc(p.url) + '" target="_blank">open</a>' : ''}</div>` : ''}
    ${v.path ? `<video controls preload="metadata" src="/media/${v.id}/final.mp4"></video>` : ''}
    ${v.metadata && v.metadata.idea ? `<p class="muted small">Idea score ${v.metadata.idea.score} — ${esc(v.metadata.idea.verdict)}</p>` : ''}
    ${v.path ? `<button onclick="publishVideo('${v.id}')">Publish / export now</button>` : ''}
  </div>`;
  }).join('') || '<p class="muted">No videos yet — produce one in AI Studio.</p>';
}
window.publishVideo = async id => { const r = await post(`/api/publish/${id}`); alert('Publish: ' + JSON.stringify(r)); refresh(); };

// ---------- wizard tier downloads ----------
async function loadTierPlan() {
  try {
    const t = await api('/api/tiers');
    const det = t.plans.find(p => p.tier === t.detected_tier);
    $('#tierPlan').innerHTML = `<p><strong>Detected: ${esc(det.label)}</strong> · ${t.ram_gb} GB RAM · recommended set ≈ ${det.total_gb} GB</p>` +
      t.plans.map(p => `<div class="job"><strong>${esc(p.label)}</strong> <span class="muted small">${p.total_gb} GB total</span><br>` +
        p.models.map(m => `<label class="check" style="display:flex;gap:6px;align-items:center"><input type="checkbox" class="dl-check" value="${esc(m.id)}" ${p.tier === t.detected_tier ? 'checked' : ''}> ${esc(m.id)} <span class="muted small">(~${m.size_gb} GB)</span></label>`).join('') +
        (p.tier === t.detected_tier ? '' : ' <span class="muted small">(other tiers — unchecked)</span>') + `</div>`).join('');
    const jobs = await api('/api/downloads').catch(() => []);
    $('#dlJobs').innerHTML = jobs.map(j => `<div class="muted small">▸ ${esc(j.model_id)}: ${esc(j.status)} ${j.downloaded_gb}/${j.size_gb} GB</div>`).join('');
  } catch (e) { const el = $('#tierPlan'); if (el) el.innerHTML = '<p class="muted">Tier detection unavailable: ' + esc(e.message) + '</p>'; }
}
$('#dlBtn')?.addEventListener('click', async () => {
  const ids = $$('.dl-check:checked').map(x => x.value);
  if (!ids.length) { $('#dlMsg').textContent = 'Select at least one model.'; return; }
  const r = await post('/api/downloads', { model_ids: ids });
  $('#dlMsg').textContent = `Started ${r.length} download(s) — progress below and in Models & Hardware. Safe to close the tab; downloads continue and resume.`;
  loadTierPlan();
});

// ---------- wizard ----------
$('#wizardForm')?.addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  const chans = await api('/api/channels');
  let ch = chans[0];
  const brand = { visual_style: f.get('visual_style'), voice: f.get('voice'), palette: f.get('palette') };
  if (ch) {
    await api(`/api/channels/${ch.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: f.get('name') || ch.name, niche: f.get('niche') || '', language: f.get('language') || 'en', brand }) });
  } else {
    ch = await post('/api/channels', { name: f.get('name') || 'My Channel', niche: f.get('niche') || '', language: f.get('language') || 'en' });
    await api(`/api/channels/${ch.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ brand }) });
  }
  await setFeature('AUTOPILOT_ENABLED', f.get('autopilot') ? '1' : '0');
  await setFeature('AUTO_UPLOAD', f.get('autoupload') ? '1' : '0');
  await setFeature('VISIBILITY', f.get('visibility'));
  await setFeature('STRICT_FREE_MODE', f.get('strict') ? '1' : '0');
  const seeds = String(f.get('seeds') || '').split('\n').map(s => s.trim()).filter(Boolean);
  if (seeds.length) await post('/api/research/niche-discovery', { seeds, niche: f.get('niche') || '', channel_id: ch.id });
  await api('/api/schedules', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel_id: ch.id, kind: 'research', config: { interval_hours: 24 }, enabled: true }) });
  await api('/api/schedules', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel_id: ch.id, kind: 'production', config: { interval_hours: 48 }, enabled: !!f.get('autopilot') }) });
  await post('/api/wizard/complete');
  $('#wizardMsg').textContent = 'Setup saved. Welcome to the studio!';
  go('overview');
});

// ---------- studio produce ----------
$('#produceForm')?.addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  $('#produceMsg').textContent = 'Queuing production… rendering happens locally.';
  try {
    const r = await post('/api/produce', { topic: f.get('topic'), niche: f.get('niche') || null, channel_id: selectedChannelId(),
      target_minutes: parseFloat(f.get('minutes') || '5'), force: !!f.get('force') });
    $('#produceMsg').textContent = `Job ${r.job_id} queued — watch the Production Queue.`;
    go('queue');
  } catch (err) { $('#produceMsg').textContent = 'Error: ' + err.message; }
});

// ---------- research ----------
async function loadResearch() {
  const [comps, ideas, reports] = await Promise.all([api('/api/competitors'), api('/api/ideas'), api('/api/research/reports')]);
  $('#compList').innerHTML = comps.map(c => `<div class="job"><strong>${esc(c.name)}</strong>
    <div class="muted small">${esc(c.rss_url || c.channel_url)}</div>
    <button onclick="pollComp('${c.id}')">Poll RSS now</button></div>`).join('')
    || '<p class="muted">No competitors yet — add one above (channel URL works, no API key needed).</p>';
  $('#importCompSel').innerHTML = comps.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  $('#ideaList').innerHTML = (ideas.map(i => `<div class="job"><strong>${esc(i.topic)}</strong> <span class="pill">${esc(i.status)}</span>
    <div class="muted small">score ${i.score ?? '—'} · tier ${(i.report || {}).tier || ''}</div></div>`).join('')
    + reports.slice(0, 5).map(r => `<div class="muted small">report: ${esc(r.topic)} (${esc(r.tier)})</div>`).join(''))
    || '<p class="muted">No ideas/reports yet.</p>';
}
window.pollComp = async id => { const r = await post(`/api/competitors/${id}/poll`); $('#pollMsg').textContent = JSON.stringify(r); loadResearch(); };
$('#addCompBtn')?.addEventListener('click', async () => {
  await post('/api/competitors', { name: $('#compName').value, channel_url: $('#compUrl').value, rss_url: $('#compRss').value });
  loadResearch();
});
$('#pollAllBtn')?.addEventListener('click', async () => { const r = await post('/api/competitors/poll-all'); $('#pollMsg').textContent = JSON.stringify(r); loadResearch(); });
$('#resBtn')?.addEventListener('click', async () => {
  const r = await post('/api/research/report', { topic: $('#resTopic').value, niche: $('#resNiche').value, channel_id: selectedChannelId(), queue: $('#resQueue').checked });
  $('#resOut').textContent = JSON.stringify(r.report, null, 2).slice(0, 6000);
  loadResearch();
});
$('#nicheBtn')?.addEventListener('click', async () => {
  const seeds = $('#nicheSeeds').value.split('\n').map(s => s.trim()).filter(Boolean);
  const r = await post('/api/research/niche-discovery', { seeds, niche: $('#resNiche').value, channel_id: selectedChannelId() });
  $('#nicheOut').innerHTML = r.map(x => `<div class="job"><strong>${esc(x.topic)}</strong> — score ${x.score} (${esc(x.verdict)})
    <div class="muted small">related competitor videos: ${x.related_competitor_videos} · tier ${esc(x.tier)}</div></div>`).join('');
});
async function fileText(input) { return input.files && input.files[0] ? await input.files[0].text() : ''; }
$('#compCsvFile')?.addEventListener('change', async e => {
  const text = await fileText(e.target);
  const r = await post('/api/import/competitor-csv', { text, competitor_id: $('#importCompSel').value });
  $('#importMsg').textContent = 'Competitor CSV: ' + JSON.stringify(r); loadResearch();
});
$('#ownCsvFile')?.addEventListener('change', async e => {
  const text = await fileText(e.target);
  const r = await post('/api/import/own-metrics-csv', { text });
  $('#importMsg').textContent = 'Own metrics imported: ' + JSON.stringify(r) + ' — see Analytics.';
});

// ---------- autopilot ----------
async function loadAutopilot() {
  const scheds = await api('/api/schedules');
  $('#schedList').innerHTML = scheds.map(s => `<div class="job"><strong>${esc(s.kind)}</strong> ${s.enabled ? '● enabled' : '○ disabled'}
    <div class="muted small">every ${esc((s.config || {}).interval_hours || '?')}h · last run ${s.last_run_at ? new Date(s.last_run_at * 1000).toLocaleString() : 'never'}</div></div>`).join('')
    || '<p class="muted">No schedules — add one above (research/production/snapshots).</p>';
}
$('#addSchedBtn')?.addEventListener('click', async () => {
  await post('/api/schedules', { kind: $('#schedKind').value, config: { interval_hours: parseFloat($('#schedHours').value || '48') }, enabled: true });
  loadAutopilot();
});
$('#tickBtn')?.addEventListener('click', async () => { const r = await post('/api/autopilot/tick'); $('#apMsg').textContent = JSON.stringify(r); loadAutopilot(); });
$('#emergencyBtn')?.addEventListener('click', async () => { await post('/api/autopilot/emergency-stop'); $('#apMsg').textContent = 'Autopilot stopped.'; loadFeatures(); });

// ---------- analytics / strategy ----------
async function loadAnalytics() {
  const a = await api('/api/analytics');
  $('#analyticsInsights').innerHTML = (a.insights || []).map(x => `<p>▸ ${esc(x)}</p>`).join('');
  $('#analyticsVideos').innerHTML = (a.videos || []).map(v => `<div class="job"><strong>${esc(v.title || '')}</strong>
    <div class="muted small">${esc(v.status)} · snapshots ${v.snapshots} · latest views ${v.latest_views ?? '—'} · QC ${v.quality_score ?? '—'}</div></div>`).join('')
    || '<p class="muted">No videos yet.</p>';
}
async function loadStrategy() {
  const exps = await api('/api/experiments');
  $('#expList').innerHTML = exps.map(x => `<div class="job"><strong>${esc(x.hypothesis)}</strong>
    <div class="muted small">variable: ${esc(x.changed_variable || '—')} · expected: ${esc(x.expected || '—')}<br>observed: ${esc(x.observed || '—pending')} · decision: ${esc(x.decision || '—')}</div>
    <input id="obs-${x.id}" placeholder="Observed result…"><input id="dec-${x.id}" placeholder="Decision (keep/revert/retest)">
    <button onclick="updateExp('${x.id}')">Save</button></div>`).join('')
    || '<p class="muted">No experiments recorded yet.</p>';
}
window.updateExp = async id => {
  await post(`/api/experiments/${id}/update`, { observed: $('#obs-' + id).value, decision: $('#dec-' + id).value });
  loadStrategy();
};
$('#expForm')?.addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  await post('/api/experiments', { hypothesis: f.get('hypothesis'), changed_variable: f.get('changed'), expected: f.get('expected') });
  loadStrategy();
});

// ---------- models / health / settings ----------
async function loadModels() {
  const models = await api('/api/models');
  document.querySelector('#modelTable tbody').innerHTML = models.map(m =>
    `<tr><td>${esc(m.kind)}</td><td>${esc(m.id)}</td><td>${esc(m.provider)}</td><td>${m.ram_gb} GB</td><td>${esc(m.license)}</td></tr>`).join('');
  const b = await api('/api/benchmarks').catch(() => ({}));
  const rows = Object.values(b).map(x =>
    `<tr><td>${esc(x.model_id)}</td><td>${x.ok ? '✅ pass' : '⚠️ not selected'}</td><td>${esc(JSON.stringify(x.metrics).slice(0, 150))}</td></tr>`).join('');
  const el = document.querySelector('#benchTable tbody');
  if (el) el.innerHTML = rows || '<tr><td colspan="3" class="muted">No benchmarks yet — run: studio benchmark</td></tr>';
}
$('#benchBtn')?.addEventListener('click', async () => { await post('/api/benchmarks/run', { kind: 'llm' }); alert('LLM benchmark started in background — refresh Models in a minute.'); });
$('#orBtn')?.addEventListener('click', async () => {
  $('#orList').textContent = 'Fetching live catalogue…';
  try {
    const models = await api('/api/openrouter/free-models');
    $('#orList').innerHTML = models.length
      ? models.slice(0, 30).map(m => `▸ ${esc(m.id)} <span>(${m.context_length ?? '?'} ctx)</span>`).join('<br>')
      : 'No provably-free models returned right now. Local providers remain available.';
  } catch (e) { $('#orList').textContent = 'Catalogue unavailable (offline or quota): ' + e.message; }
});
async function loadHealth() {
  const h = await api('/api/health/full');
  $('#healthCards').innerHTML = [
    ['Chip', esc(h.hardware.chip)], ['Tier', h.hardware.tier],
    ['Data size', h.data_size_gb + ' GB'], ['Free disk', h.free_disk_gb + ' GB'],
    ['Videos', h.counts.videos], ['Failed jobs', h.counts.failed_jobs],
  ].map(([k, v]) => `<div class="card"><div class="k">${k}</div><div class="v" style="font-size:20px">${v}</div></div>`).join('');
  const jobs = await api('/api/jobs');
  $('#healthErrors').innerHTML = jobs.filter(j => j.state === 'failed').map(j => jobHTML(j, true)).join('') || '<p class="muted">No failed jobs.</p>';
}
$('#diagBtn')?.addEventListener('click', async () => {
  const h = await api('/api/health/full');
  const blob = new Blob([JSON.stringify(h, null, 2)], { type: 'application/json' });
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'studio-diagnostics.json'; a.click();
});
async function loadSettings() {
  const chans = await api('/api/channels');
  const ch = chans.find(c => c.id === selectedChannelId()) || chans[0];
  if (ch) {
    const f = $('#channelForm');
    f.querySelector('[name=name]').value = ch.name || '';
    f.querySelector('[name=niche]').value = ch.niche || '';
    f.querySelector('[name=language]').value = ch.language || '';
    const b = ch.brand_json || {};
    f.querySelector('[name=visual_style]').value = b.visual_style || '';
    f.querySelector('[name=voice]').value = b.voice || '';
    f.querySelector('[name=palette]').value = b.palette || '';
  }
  const yt = await api('/api/youtube/status').catch(() => null);
  if (yt) $('#ytStatus').textContent = yt.connected ? '✅ YouTube connected.' : 'Not connected — simulator/export mode active.';
}
$('#saveChannelBtn')?.addEventListener('click', async () => {
  const chans = await api('/api/channels');
  const ch = chans.find(c => c.id === selectedChannelId()) || chans[0]; if (!ch) return;
  const f = $('#channelForm');
  await api(`/api/channels/${ch.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: f.querySelector('[name=name]').value, niche: f.querySelector('[name=niche]').value,
      language: f.querySelector('[name=language]').value,
      brand: { visual_style: f.querySelector('[name=visual_style]').value, voice: f.querySelector('[name=voice]').value, palette: f.querySelector('[name=palette]').value } }) });
  $('#channelMsg').textContent = 'Saved.';
});
$('#ytAuthBtn')?.addEventListener('click', async () => {
  try {
    const r = await post('/api/youtube/auth-url', { client_id: $('#ytClientId').value || null, client_secret: $('#ytClientSecret').value || null });
    const a = $('#ytAuthLink'); a.href = r.auth_url; a.textContent = 'Open Google consent →';
    $('#ytMsg').textContent = 'Approve, then paste the code from the redirect URL above.';
  } catch (e) { $('#ytMsg').textContent = 'Error: ' + e.message; }
});
$('#ytExchangeBtn')?.addEventListener('click', async () => {
  try {
    const r = await post('/api/youtube/exchange', { code: $('#ytCode').value });
    $('#ytMsg').textContent = r.connected ? '✅ Connected!' : 'No refresh token returned — try again with prompt=consent.';
    loadSettings();
  } catch (e) { $('#ytMsg').textContent = 'Error: ' + e.message; }
});

// ---------- refresh all ----------
async function refresh() {
  try {
    await loadFeatures(); await loadOverview(); await loadQueue(); await loadVideos();
    await loadResearch(); await loadAutopilot(); await loadAnalytics(); await loadStrategy();
    await loadModels(); await loadHealth(); await loadSettings();     await loadTierPlan(); await loadChannelSelector();
  } catch (e) { $('#healthLine').textContent = 'Backend unreachable: ' + e.message; }
}
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 8000);
