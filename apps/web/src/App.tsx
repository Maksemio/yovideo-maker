import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle, BarChart3, Bot, CheckCircle2, Clapperboard, Cpu, Download, Film,
  Gauge, HeartPulse, Home, Layers, Play, RefreshCw, Telescope, Rocket, Settings as SettingsIcon,
  Sparkles, Wand2, XCircle, Zap, ChevronRight, ChevronLeft, Save, OctagonX, LineChart as LineChartIcon,
} from 'lucide-react';
import { api, get, patch, post, toast, fmtDate } from './api';

type AnyObj = any;
const VIEWS = ['dashboard', 'create', 'library', 'settings', 'wizard'] as const;
type View = (typeof VIEWS)[number];
const LEGACY_HASH: Record<string, View> = {
  overview: 'dashboard', dashboard: 'dashboard',
  studio: 'create', queue: 'create', autopilot: 'create', create: 'create',
  videos: 'library', library: 'library',
  research: 'settings', analytics: 'settings', strategy: 'settings', models: 'settings', health: 'settings',
  settings: 'settings', wizard: 'wizard',
};

function useHashView(): [View, (v: View) => void] {
  const initial = (): View => {
    const h = location.hash.replace('#/', '');
    return LEGACY_HASH[h] || 'dashboard';
  };
  const [view, setView] = useState<View>(initial);
  const go = (v: View) => { location.hash = '/' + v; setView(v); };
  useEffect(() => {
    const on = () => setView(initial());
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return [view, go];
}

function Sparkline({ points, color = 'var(--chart-1)' }: { points: number[]; color?: string }) {
  if (!points.length) return <span className="muted small">no data</span>;
  const max = Math.max(...points, 1);
  const w = 160, h = 40;
  const pts = points.map((p, i) => `${(i / Math.max(1, points.length - 1)) * w},${h - (p / max) * (h - 4) - 2}`).join(' ');
  return (
    <svg width={w} height={h} aria-hidden>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" />
      {points.map((p, i) => (
        <circle key={i} cx={(i / Math.max(1, points.length - 1)) * w} cy={h - (p / max) * (h - 4) - 2} r="2.5" fill={color} />
      ))}
    </svg>
  );
}

function Progress({ value }: { value: number }) {
  return <div className="progress" role="progressbar" aria-valuenow={Math.round(value)}><i style={{ width: `${Math.min(100, Math.max(0, value))}%` }} /></div>;
}

function Pill({ s }: { s: string }) { return <span className={`pill ${s}`}>{s}</span>; }

const SKINS = [
  { id: 'midnight', name: 'Midnight', desc: 'Deep navy glass — the default', bg: '#070b1d', surface: '#141c38', accent: '#6d7cff', radius: 16 },
  { id: 'minimalist', name: 'Minimalist', desc: 'Porcelain light, hairlines, no noise', bg: '#fafafa', surface: '#ffffff', accent: '#171717', radius: 6 },
  { id: 'modern', name: 'Modern', desc: 'Soft violet, friendly, spacious', bg: '#eef2ff', surface: '#ffffff', accent: '#7c3aed', radius: 20 },
  { id: 'tech', name: 'Tech', desc: 'Zinc dark, sharp corners, cyan data feel', bg: '#0a0c10', surface: '#171b22', accent: '#22d3ee', radius: 4 },
  { id: 'hacker', name: 'Hacker', desc: 'Terminal green on black, mono everywhere', bg: '#020604', surface: '#0a140d', accent: '#22ff88', radius: 0 },
];

export function applySkinGlobal(s: string) {
  localStorage.setItem('studio-design', s);
  localStorage.setItem('studio-theme', s);
  document.documentElement.dataset.theme = s;
}

/* Design picker: live-previews skins (the whole UI restyles on click). */
function DesignPicker() {
  const [skin, setSkin] = useState(() => document.documentElement.dataset.theme || 'midnight');
  const choose = (s: string) => { setSkin(s); applySkinGlobal(s); toast(`Design: ${SKINS.find(x => x.id === s)?.name}`); };
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))', gap: 10 }}>
      {SKINS.map(s => (
        <button key={s.id} type="button" onClick={() => choose(s.id)} aria-pressed={skin === s.id}
          style={{ textAlign: 'left', padding: 12, borderRadius: 12, background: s.bg, color: (s.id === 'minimalist' || s.id === 'modern') ? '#1c1c1c' : '#fff', border: skin === s.id ? `2px solid ${s.accent}` : '1px solid rgba(128,128,128,.4)', cursor: 'pointer' }}>
          <div style={{ background: s.surface, borderRadius: Math.max(0, s.radius / 2), height: 64, padding: 8, marginBottom: 8 }}>
            <div style={{ width: '45%', height: 8, borderRadius: 4, background: s.accent, marginBottom: 6 }} />
            <div style={{ width: '80%', height: 6, borderRadius: 3, background: 'rgba(160,160,160,.5)', marginBottom: 6 }} />
            <div style={{ width: '65%', height: 6, borderRadius: 3, background: 'rgba(160,160,160,.35)' }} />
          </div>
          <strong style={{ fontSize: 13 }}>{s.name}{skin === s.id ? ' ✓' : ''}</strong>
          <div style={{ fontSize: 11, opacity: 0.75 }}>{s.desc}</div>
        </button>
      ))}
    </div>
  );
}

const STAGE_LABELS: Record<string, string> = {
  research: 'Research', script: 'Script', storyboard: 'Storyboard', images: 'Visuals',
  tts: 'Voice', stt_verify: 'Verify', render: 'Render', qc: 'Quality check', thumbnail: 'Thumbnail', done: 'Done',
};

function fmtDur(sec?: number | null): string {
  if (sec == null || !isFinite(sec)) return '—';
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  if (s < 3600) { const m = Math.floor(s / 60); const r = s % 60; return r ? `${m}m ${r}s` : `${m}m`; }
  const d = Math.floor(s / 86400); const h = Math.floor((s % 86400) / 3600);
  if (d > 0) return h ? `${d}d ${h}h` : `${d}d`;
  const m = Math.floor((s % 3600) / 60);
  return m ? `${h}h ${m}m` : `${h}h`;
}

function JobRow({ j, onEdit, onRetry, onCancel, now, live }: { j: AnyObj; onEdit?: (id: string) => void; onRetry?: (id: string) => void; onCancel?: (id: string) => void; now?: number; live?: AnyObj }) {
  const cp = j.checkpoint || {};
  const stage = cp.stage || '—';
  const stageLabel = STAGE_LABELS[stage] || stage;
  const prog = live?.progress || cp.progress || {};
  const done = prog.images_done ?? prog.tts_done ?? prog.render_done;
  const total = prog.images_total ?? prog.tts_total ?? prog.render_total;
  const pct = done != null && total ? Math.round((done / total) * 100) : null;
  const elapsed = now && j.created_at ? Math.max(0, now / 1000 - j.created_at) : (live?.elapsed_sec ?? null);
  const eta = live?.eta_sec ?? null;
  const stale = now && j.updated_at ? (now / 1000 - j.updated_at) : 0;
  return (
    <div className="job">
      <div className="job-head"><strong>{j.payload?.topic || j.kind}</strong><Pill s={j.state} /></div>
      <div className="muted small">
        {stageLabel} · attempts {j.attempts} · elapsed {fmtDur(elapsed)}
        {eta != null ? ` · ≈${fmtDur(eta)} left` : ''}
        {j.state === 'running' && stale > 90 ? ` · last update ${fmtDur(stale)} ago` : ''}
        {j.error ? ` · ${j.error}` : ''}
      </div>
      {(cp.degraded_reasons || []).length > 0 && (
        <div className="muted small" style={{ color: 'var(--bad, #e74c3c)' }}>⚠ downgrades: {(cp.degraded_reasons || []).join('; ')}</div>
      )}
      {pct != null && (
        <div style={{ marginTop: 6 }}>
          <Progress value={pct} />
          <div className="muted small">{done}/{total} panels · {pct}%</div>
        </div>
      )}
      {(cp.video_id && (cp.scene_assets?.length || prog.images_total)) && (
        <div className="theater" aria-label="Panels produced so far">
          {(cp.scene_assets || []).slice(0, 18).map((a: any) => (
            <img key={a.index} src={`/media/${cp.video_id}/scene_${a.index}.png`} alt={`panel ${a.index + 1}`} loading="lazy" />
          ))}
          {Array.from({ length: Math.max(0, Math.min(18, (prog.images_total || 0) - (cp.scene_assets?.length || 0))) }).map((_, i) => (
            <div key={`ph-${i}`} className="skeleton theater-ph" />
          ))}
          {(cp.scene_assets?.length || 0) > 18 && <span className="muted small">+{(cp.scene_assets.length - 18)} more panels…</span>}
        </div>
      )}
      <div style={{ marginTop: 8, display: 'flex', gap: 8 }}>
        {onEdit && j.checkpoint?.script && <button className="btn small" onClick={() => onEdit(j.id)}>Edit script</button>}
        {onRetry && (j.state === 'failed' || j.state === 'paused' || j.state === 'queued') && <button className="btn small" onClick={() => onRetry(j.id)}>Retry / resume</button>}
        {onCancel && j.state === 'running' && <button className="btn small danger" onClick={() => onCancel(j.id)}>Cancel</button>}
      </div>
    </div>
  );
}

export default function App() {
  const [view, go] = useHashView();
  const [features, setFeatures] = useState<AnyObj>({});
  const [hardware, setHardware] = useState<AnyObj>({});
  const [jobs, setJobs] = useState<AnyObj[]>([]);
  const [videos, setVideos] = useState<AnyObj[]>([]);
  const [channels, setChannels] = useState<AnyObj[]>([]);
  const [channelId, setChannelId] = useState<string>(localStorage.getItem('studio-channel') || '');
  const [toasts, setToasts] = useState<{ id: number; msg: string; kind: string }[]>([]);
  const [tick, setTick] = useState(0); // retained for manual refresh triggers
  void tick; void setTick;
  const [editingJob, setEditingJob] = useState<string>('');
  const [scenes, setScenes] = useState<AnyObj[]>([]);
  const [wizardStep, setWizardStep] = useState(0);
  const [liveJobs, setLiveJobs] = useState<Record<string, AnyObj>>({});
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const h = (e: any) => {
      const id = Date.now() + Math.random();
      setToasts(t => [...t.slice(-3), { id, msg: e.detail.message, kind: e.detail.kind }]);
      setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 4500);
    };
    window.addEventListener('studio-toast', h);
    return () => window.removeEventListener('studio-toast', h);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [f, hw, js, vs, cs] = await Promise.all([
        get('/api/features').catch(() => ({})), get('/api/hardware').catch(() => ({})),
        get('/api/jobs').catch(() => []), get('/api/videos').catch(() => []), get('/api/channels').catch(() => []),
      ]);
      setFeatures(f || {}); setHardware(hw || {}); setJobs(js || []); setVideos(vs || []); setChannels(cs || []);
      // Self-heal stale channel ids (e.g. after a data wipe): if the stored id
      // no longer exists, silently switch to the real first channel.
      if (cs?.length && (!channelId || !cs.some((c: any) => c.id === channelId))) {
        setChannelId(cs[0].id); localStorage.setItem('studio-channel', cs[0].id);
      }
    } catch { /* surfaced via toasts on actions */ }
  }, [channelId]);

  useEffect(() => { refresh(); }, [refresh, view]);

  // SSE for live job updates (payload used directly — no full-page refetch storm)
  useEffect(() => {
    let es: EventSource | null = null;
    const fetchJobs = () => get('/api/jobs').then(setJobs).catch(() => {});
    const noSse = new URLSearchParams(location.search).get('nosse') === '1';
    try {
      if (!noSse) es = new EventSource('/api/events/stream');
      if (es) es.onmessage = ev => {
        try {
          const data = JSON.parse(ev.data);
          const map: Record<string, AnyObj> = {};
          (data.jobs || []).forEach((j: AnyObj) => { map[j.id] = j; });
          setLiveJobs(map);
        } catch { /* ignore */ }
        fetchJobs();
      };
    } catch { /* poll fallback below */ }
    const iv = setInterval(fetchJobs, 15000);
    const iv1 = setInterval(() => setNow(Date.now()), 1000);
    return () => { es?.close(); clearInterval(iv); clearInterval(iv1); };
  }, []);

  useEffect(() => {
    // Design skin: ?design=<skin> URL param wins (shareable skin links + screenshots),
    // else stored choice, else Midnight default; migrate legacy theme names.
    const legacy: Record<string, string> = { 'deep-dark': 'midnight', 'clean-light': 'minimalist', graphite: 'tech', sage: 'minimalist', mono: 'hacker' };
    const skins = ['midnight', 'minimalist', 'modern', 'tech', 'hacker'];
    const param = new URLSearchParams(location.search).get('design') || '';
    let t = skins.includes(param) ? param
      : (localStorage.getItem('studio-theme') || localStorage.getItem('studio-design') || 'midnight');
    if (legacy[t]) t = legacy[t];
    if (!skins.includes(t)) t = 'midnight';
    document.documentElement.dataset.theme = t;
    localStorage.setItem('studio-design', t);
    // First-run: wizard until setup completes (daily driving never shows it again)
    get('/api/wizard').then((w: any) => {
      if (!w.done && !location.hash) go('wizard');
    }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const setFeature = async (key: string, value: string) => {
    try {
      if (key === 'STRICT_FREE_MODE') await post('/api/settings', { strict_free_mode: value === '1' });
      else await post('/api/features', { key, value });
      toast(`${key} = ${value}`);
      refresh();
    } catch (e: any) { toast(e.message, 'err'); }
  };

  const retryJob = async (id: string) => { try { await api(`/api/jobs/${id}/retry`, { method: 'POST' }); toast('Job re-queued'); refresh(); } catch (e: any) { toast(e.message, 'err'); } };
  const openScript = async (id: string) => {
    try {
      const d = await get(`/api/jobs/${id}/script`);
      setScenes((d.script?.scenes || []).map((s: any) => ({ ...s })));
      setEditingJob(id);
    } catch (e: any) { toast(e.message, 'err'); }
  };

  const failedCount = jobs.filter(j => j.state === 'failed').length;
  const runningCount = jobs.filter(j => j.state === 'running').length;
  const navItems: { id: View; label: string; icon: any; badge?: number }[] = [
    { id: 'dashboard', label: 'Dashboard', icon: Home },
    { id: 'create', label: 'Create', icon: Clapperboard, badge: runningCount || undefined },
    { id: 'library', label: 'Library', icon: Film },
    { id: 'settings', label: 'Settings', icon: SettingsIcon, badge: failedCount || undefined },
  ];

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="logo"><Play size={20} fill="currentColor" /></div>
          <div className="bt"><strong>YoVideo Maker</strong><span>Autonomous YouTube Studio</span></div>
        </div>
        <nav aria-label="Primary">
          {navItems.map(n => (
            <button key={n.id} className={view === n.id ? 'active' : ''} aria-current={view === n.id ? 'page' : undefined}
              onClick={() => go(n.id)}>
              <n.icon size={18} /><span className="label">{n.label}</span>
              {n.badge ? <span className="count">{n.badge}</span> : null}
            </button>
          ))}
        </nav>
        <div className="side-foot">
          <label className="label muted small" htmlFor="channelSel">Channel</label>
          <select id="channelSel" value={channelId} onChange={e => { setChannelId(e.target.value); localStorage.setItem('studio-channel', e.target.value); refresh(); }}>
            {channels.length === 0 && <option value="">No channel yet</option>}
            {channels.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <span className={`badge ${features.STRICT_FREE_MODE ? 'ok' : 'warn'}`}>
            {features.STRICT_FREE_MODE ? <CheckCircle2 size={13} /> : <AlertTriangle size={13} />}
            STRICT_FREE_MODE {features.STRICT_FREE_MODE ? 'FREE ONLY' : 'OFF'}
          </span>
          <span className="muted small">{hardware.ffmpeg_available ? 'Backend ● FFmpeg ✓' : 'Backend ● FFmpeg missing'}</span>
        </div>
      </aside>

      <main>
        {view === 'dashboard' && <Overview go={go} hardware={hardware} jobs={jobs} videos={videos} features={features} onEdit={openScript} onRetry={retryJob} now={now} liveJobs={liveJobs} channelId={channelId} channels={channels} />}
        {view === 'wizard' && <Wizard step={wizardStep} setStep={setWizardStep} channelId={channelId} channels={channels} refresh={refresh} go={go} />}
        {view === 'create' && (
          <CreateView channelId={channelId} go={go} features={features} setFeature={setFeature} refresh={refresh}
            jobs={jobs} onEdit={openScript} onRetry={retryJob} editingJob={editingJob} scenes={scenes} setScenes={setScenes} now={now} liveJobs={liveJobs} />
        )}
        {view === 'library' && <Library videos={videos} refresh={refresh} />}
        {view === 'settings' && <Settings channels={channels} channelId={channelId} features={features} setFeature={setFeature} refresh={refresh} go={go} onRetry={retryJob} />}
      </main>

      <div className="toastbox" aria-live="polite">
        {toasts.map(t => <div key={t.id} className={`toast ${t.kind === 'err' ? 'err' : t.kind === 'info' ? 'info' : ''}`}>{t.msg}</div>)}
      </div>
    </div>
  );
}

/* ================= Overview ================= */
function Overview({ go, hardware, jobs, videos, features, onEdit, onRetry, now, liveJobs, channelId, channels }: any) {
  const done = videos.filter((v: any) => v.status === 'rendered_qc_pass').length;
  const failed = jobs.filter((j: any) => j.state === 'failed' || j.state === 'paused');
  const running = jobs.find((j: any) => j.state === 'running');
  const channel = channels?.find((c: any) => c.id === channelId) || channels?.[0];
  const [insights, setInsights] = useState<string[]>([]);
  useEffect(() => { get('/api/analytics').then((a: any) => setInsights((a.insights || []).slice(0, 3))).catch(() => {}); }, []);
  const live = running ? liveJobs?.[running.id] : null;
  const prog = live?.progress || running?.checkpoint?.progress || {};
  const pDone = prog.images_done ?? prog.tts_done ?? prog.render_done;
  const pTotal = prog.images_total ?? prog.tts_total ?? prog.render_total;
  return (
    <section>
      <h1>Dashboard</h1>
      <p className="muted">{channel ? <><strong style={{ color: 'var(--text)' }}>{channel.name}</strong> · {channel.niche || 'no niche set'} · {hardware.chip} ({hardware.tier})</> : 'Set up your channel to begin.'}</p>

      {running ? (
        <div className="panel" style={{ borderColor: 'var(--accent)' }}>
          <h2>Now producing: {running.payload?.topic || running.kind}</h2>
          <p className="small">{STAGE_LABELS[running.checkpoint?.stage || ''] || running.state}
            {pDone != null && pTotal ? ` — scene ${pDone}/${pTotal}` : ''}
            {live?.eta_sec != null ? ` · ≈${fmtDur(live.eta_sec)} left` : ''}</p>
          {pDone != null && pTotal ? <Progress value={(pDone / pTotal) * 100} /> : null}
          <div style={{ marginTop: 10 }}><button className="btn primary" onClick={() => go('create')}>Watch progress</button></div>
        </div>
      ) : (
        <div className="panel">
          <h2>Nothing in production right now</h2>
          <p className="muted small">Make a video manually, or switch on Auto and let the studio run itself.</p>
          <button className="btn primary" onClick={() => go('create')}><Clapperboard size={16} /> Create a video</button>
        </div>
      )}

      <ModelsInstalling />
      <AutoStatusCard go={go} now={now} />
      <IntelligencePanel />
      <div className="cards">
        {[
          ['Videos ready', String(done), `${videos.length} in library`],
          ['In production', String(jobs.filter((j: any) => j.state === 'running').length), `${failed.length} failed`],
          ['Mode', features.AUTOPILOT_ENABLED === '1' ? 'Auto' : 'Manual', features.AUTO_UPLOAD === '1' ? 'auto-upload on' : 'auto-upload off'],
          ['This Mac', hardware.chip || '—', `${hardware.total_ram_gb || '—'} GB · free ${hardware.free_disk_gb ?? '—'} GB`],
        ].map(([k, v, sub]) => (
          <div className="card" key={k}><div className="k">{k}</div><div className="v">{v}</div><div className="muted small">{sub}</div></div>
        ))}
      </div>

      <div className="panel">
        <h2>My videos</h2>
        {videos.length === 0 ? (
          <EmptyState icon={Film} text="No videos yet — your first one is two minutes of setup away." action={() => go('create')} actionLabel="Create a video" />
        ) : (
          <div style={{ display: 'flex', gap: 10, overflowX: 'auto', paddingBottom: 4 }}>
            {videos.slice(0, 6).map((v: any) => (
              <button key={v.id} type="button" className="ghost" style={{ padding: 0, flex: '0 0 200px', textAlign: 'left' }} onClick={() => go('library')}>
                <img src={`/media/${v.id}/thumbnail.png`} alt="" style={{ width: 200, borderRadius: 10, aspectRatio: '16/9', objectFit: 'cover', display: 'block' }} />
                <span className="small" style={{ display: 'block', marginTop: 4 }}>{v.title || v.topic}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="panel">
        <h2>What the AI studied lately</h2>
        {insights.length === 0
          ? <p className="muted small">No insights yet — research runs automatically in the background (competitor feeds, your results). Anything learned shows up here first.</p>
          : insights.map((x: string, i: number) => <p key={i} className="small">▸ {x}</p>)}
      </div>

      {(failed.length > 0) && (
        <div className="panel" style={{ borderColor: 'var(--bad)' }}>
          <h2><AlertTriangle size={16} style={{ verticalAlign: -2 }} /> Needs attention</h2>
          {failed.slice(0, 3).map((j: any) => <JobRow key={j.id} j={j} onRetry={onRetry} now={now} live={liveJobs?.[j.id]} />)}
          <button className="btn small" onClick={() => go('settings')}>Open Settings · Advanced</button>
        </div>
      )}

      <div className="panel"><h2>Recent activity</h2>
        {jobs.slice(0, 5).map((j: any) => <JobRow key={j.id} j={j} onEdit={onEdit} onRetry={onRetry} now={now} live={liveJobs?.[j.id]} onCancel={async (id: string) => { await post(`/api/jobs/${id}/cancel`); toast('Job cancelled', 'info'); }} />)}
        {jobs.length === 0 && <p className="muted small">No productions yet.</p>}
      </div>
      <ActivityFeed />
    </section>
  );
}

function dedupeJobs(jobs: any[]): any[] {
  const byModel = new Map<string, any>();
  for (const j of jobs) {
    const norm = { ...j, downloaded_gb: Math.min(j.downloaded_gb || 0, j.size_gb || j.downloaded_gb || 0) };
    const prev = byModel.get(j.model_id);
    const tNew = j.created_at ?? j.started_at ?? 0;
    const tPrev = prev ? (prev.created_at ?? prev.started_at ?? 0) : -1;
    if (!prev || tNew >= tPrev) byModel.set(j.model_id, norm);
  }
  return [...byModel.values()];
}

function ModelsInstalling() {
  const [jobs, setJobs] = useState<any[]>([]);
  const [planTotal, setPlanTotal] = useState<number>(0);
  const [planCount, setPlanCount] = useState<number>(0);
  const samples = useRef<{ t: number; gb: number }[]>([]);
  const [etaSec, setEtaSec] = useState<number | null>(null);

  // Dedupe by model (latest job wins) + cap progress at each model's expected
  // size: the FLUX cache holds a duplicate single-file copy, so raw cache GB
  // (23.7) can exceed the pipeline size (16.0) — display must cap at size.
  const deduped = dedupeJobs(jobs);
  const active = deduped.filter((j: any) => ['downloading', 'benchmarking', 'queued'].includes(j.status));
  const failed = deduped.filter((j: any) => j.status === 'failed');
  const doneModels = deduped.filter((j: any) => j.status === 'done');
  const installedGb = deduped.reduce((a: number, j: any) => a + (j.status === 'done' ? (j.size_gb || 0) : Math.min(j.downloaded_gb || 0, j.size_gb || 0)), 0);

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      const js = await get('/api/downloads').catch(() => []);
      if (stop) return;
      setJobs(js || []);
      // overall tier progress: how much total vs installed
      let localTotal = planTotal;
      try {
        const t = await get('/api/tiers');
        const det = t.plans.find((p: any) => p.tier === t.detected_tier);
        if (det && !stop) { localTotal = det.total_gb; setPlanTotal(det.total_gb); setPlanCount(det.models.length); }
      } catch { /* keep last */ }
      const now = Date.now() / 1000;
      const dd = dedupeJobs(js || []);
      const instGb = dd.reduce((a: number, j: any) => a + (j.status === 'done' ? (j.size_gb || 0) : Math.min(j.downloaded_gb || 0, j.size_gb || 0)), 0);
      const act = dd.filter((j: any) => ['downloading', 'benchmarking', 'queued'].includes(j.status));
      samples.current.push({ t: now, gb: instGb });
      if (samples.current.length > 12) samples.current.shift();
      const first = samples.current[0];
      const dt = now - first.t;
      if (act.length && dt > 8 && instGb > first.gb) {
        const rate = (instGb - first.gb) / dt; // GB/s (capped)
        const remaining = Math.max(0, (localTotal || instGb) - instGb);
        setEtaSec(Math.round(remaining / rate));
      } else if (!act.length) {
        setEtaSec(null);
      }
    };
    tick();
    const iv = setInterval(tick, 4000);
    return () => { stop = true; clearInterval(iv); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Gone when finished: no active installs and no current failures -> render nothing.
  if (active.length === 0 && failed.length === 0) return null;
  const shownTotal = planTotal || active.reduce((a: number, j: any) => a + (j.size_gb || 0), 0);
  return (
    <div className="panel" style={{ borderColor: 'var(--accent)' }}>
      <h2><Download size={16} style={{ verticalAlign: -2 }} /> Installing AI models for your Mac
        {` (${installedGb.toFixed(1)} of ${shownTotal.toFixed(1)} GB installed${doneModels.length && planCount ? ` · ${doneModels.length}/${planCount} ready` : ''})`}
        {etaSec != null ? <span className="muted small"> · ≈{fmtDur(etaSec)} left</span> : ''}</h2>
      <Progress value={shownTotal ? (installedGb / shownTotal) * 100 : 0} />
      <p className="muted small">Runs automatically in the background — you can set things up meanwhile. Video creation unlocks when the core models are ready. This card disappears when installing finishes.</p>
      {active.map((j: any) => (
        <div key={j.id} style={{ marginTop: 8 }}>
          <div className="muted small" style={{ display: 'flex', justifyContent: 'space-between' }}>
            <span>{j.model_id}: {j.status} {j.downloaded_gb}/{j.size_gb} GB</span>
            <button type="button" className="btn small ghost" onClick={async () => { await post(`/api/downloads/${j.id}/cancel`); toast('Cancelling download…'); }}>Cancel</button>
          </div>
          <Progress value={j.size_gb ? (j.downloaded_gb / j.size_gb) * 100 : 0} />
        </div>
      ))}
      {failed.map((j: any) => (
        <p key={j.id} className="small" style={{ color: 'var(--bad)' }}>⚠ {j.model_id} failed{j.error ? `: ${j.error}` : ''} — <button type="button" className="btn small ghost" onClick={async () => { await post('/api/downloads', { model_ids: [j.model_id] }); toast('Retrying download'); }}>Retry</button></p>
      ))}
    </div>
  );
}

function IntelligencePanel() {
  // analytics_error banner injected below via st.analytics_error (see render)
  const [st, setSt] = useState<any>(null);
  useEffect(() => {
    let stop = false;
    const tick = async () => { const s = await get('/api/autopilot/status').catch(() => null); if (!stop) setSt(s); };
    tick();
    const iv = setInterval(tick, 15000);
    return () => { stop = true; clearInterval(iv); };
  }, []);
  const L = st?.learning;
  if (!L) return null;
  const perf = L.performance || [];
  const mistakes = L.mistakes || [];
  const working = L.working || [];
  const cc = L.competitor_context || {};
  return (
    <div className="panel">
      <h2>📊 Channel intelligence — auto-study (runs itself)</h2>
      <p className="muted small">Views, CTR and retention are fetched from YouTube automatically after every publish (0h/1h/6h/24h…). Mistakes below come with the exact fix; the studio applies the lessons to the next video.</p>
      {st?.analytics_error && (
        <p className="small" style={{ color: 'var(--bad)' }}>⚠ YouTube Analytics is blocked: {st.analytics_error} Until then CTR/retention stay blank (views still flow). Steps: Google Cloud Console → enable “YouTube Analytics API” → Settings → YouTube → Disconnect, then Reconnect.</p>
      )}
      {L?.traffic_sources && Object.keys(L.traffic_sources).length > 0 && (
        <p className="muted small">Traffic: {Object.entries(L.traffic_sources).map(([k, v]: any) => `${k} ${v.watch_pct}%`).join(' · ')}</p>
      )}
      {perf.length === 0 ? (
        <p className="muted small">No performance data yet — the first snapshot lands minutes after the next publish. Nothing for you to do.</p>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table className="perf-table">
            <thead><tr><th>Video</th><th>Views</th><th>CTR</th><th>Retention</th><th>Verdict</th></tr></thead>
            <tbody>
              {perf.map((r: any, i: number) => (
                <tr key={i}>
                  <td>{r.title}</td>
                  <td>{r.views?.toLocaleString?.() ?? r.views}</td>
                  <td>{r.ctr_percent != null ? `${r.ctr_percent}%` : '—'}</td>
                  <td>{r.retention_pct != null ? `${r.retention_pct}%` : '—'}</td>
                  <td>{r.retention_pct != null && r.retention_pct < 35 ? <span className="badge warn">weak hook</span>
                    : r.ctr_percent != null && L.median_ctr_percent && r.ctr_percent < 0.6 * L.median_ctr_percent ? <span className="badge warn">weak packaging</span>
                    : <span className="badge ok">healthy</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {mistakes.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <strong style={{ color: 'var(--bad)' }}>⚠ Mistakes to fix</strong>
          {mistakes.map((m: string, i: number) => <p key={i} className="small">• {m}</p>)}
        </div>
      )}
      {working.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <strong style={{ color: 'var(--ok)' }}>✓ What's working — keep doing this</strong>
          {working.map((m: string, i: number) => <p key={i} className="small">• {m}</p>)}
        </div>
      )}
      {cc.competitor_median_views_per_day ? (
        <p className="muted small" style={{ marginTop: 8 }}>Competitor context: tracking {cc.competitors_tracked} channels — their median video earns ≈{cc.competitor_median_views_per_day} views/day. Your next topics are ranked against that bar automatically.</p>
      ) : null}
    </div>
  );
}

function AutoStatusCard({ go, now }: any) {
  const [st, setSt] = useState<any>(null);
  useEffect(() => {
    let stop = false;
    const tick = async () => { const s = await get('/api/autopilot/status').catch(() => null); if (!stop) setSt(s); };
    tick();
    const iv = setInterval(tick, 15000);
    return () => { stop = true; clearInterval(iv); };
  }, []);
  if (!st) return null;
  const cyc = (st.schedules || []).find((s: any) => s.kind === 'cycle');
  if (!st.enabled && !cyc) return null;
  const next = cyc?.next_run_at || st.next_production_at;
  const inSec = next ? Math.max(0, Math.round(next - (now || Date.now()) / 1000)) : null;
  const best = st.learning?.best_video;
  return (
    <div className="panel" style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
      <Bot size={22} color="var(--accent)" />
      <div style={{ flex: 1, minWidth: 220 }}>
        <strong>Auto mode {st.enabled ? 'ON' : 'OFF'}</strong>
        <div className="muted small">
          {next ? <>Next cycle ≈ {fmtDate(next)}{inSec != null ? ` (in ${fmtDur(inSec)})` : ''}</> : 'No cycle scheduled — open Auto to set one'}
          {cyc?.config?._last_outcome ? ` · last: ${String(cyc.config._last_outcome).slice(0, 120)}` : ''}
          {best ? ` · 🏆 best: ${best.title} (${best.latest_views} views)` : ''}
        </div>
      </div>
      <button className="btn small primary" onClick={() => { localStorage.setItem('studio-create-mode', 'auto'); go('create'); }}>Open Auto</button>
    </div>
  );
}

function ActivityFeed() {
  const [events, setEvents] = useState<any[]>([]);
  useEffect(() => {
    const f = () => get('/api/activity?limit=30').then(setEvents).catch(() => {});
    f(); const iv = setInterval(f, 15000); return () => clearInterval(iv);
  }, []);
  return (
    <div className="panel"><h2>Activity</h2>
      {events.length === 0 && <p className="muted small">Nothing yet — productions, publishes, failures and autopilot cycles will appear here.</p>}
      {events.map((e: any) => (
        <p key={e.id} className="small" style={{ margin: '4px 0' }}>
          <span className="muted">{fmtDate(e.created_at)}</span> · <strong>{e.kind}</strong> · {e.message}
        </p>
      ))}
    </div>
  );
}

function EmptyState({ icon: Icon, text, action, actionLabel }: any) {
  return (
    <div style={{ textAlign: 'center', padding: '28px 12px' }}>
      <Icon size={34} color="var(--faint)" />
      <p className="muted">{text}</p>
      {action && <button className="btn primary" onClick={action}>{actionLabel}</button>}
    </div>
  );
}

/* Shared voice picker: full Kokoro catalog + macOS voices, with preview playback */
function VoiceSelect({ name, defaultValue, onChange }: { name?: string; defaultValue?: string; onChange?: (v: string) => void }) {
  const [voices, setVoices] = useState<any>({ kokoro: [], macos: [] });
  const [val, setVal] = useState(defaultValue || '');
  const [playing, setPlaying] = useState(false);
  useEffect(() => { get('/api/voices').then(setVoices).catch(() => {}); }, []);
  useEffect(() => { setVal(defaultValue || ''); }, [defaultValue]);
  const preview = async () => {
    try {
      setPlaying(true);
      const r = await post('/api/tts/preview', { voice: val || 'kokoro:af_heart' });
      const audio = new Audio(r.url + '?t=' + Date.now());
      audio.onended = () => setPlaying(false);
      audio.onerror = () => setPlaying(false);
      await audio.play();
      toast(`Preview: ${r.provider}`);
    } catch (e: any) { toast(e.message, 'err'); setPlaying(false); }
  };
  const groups = [
    ...(['American', 'British', 'Spanish', 'French', 'Hindi', 'Italian', 'Japanese', 'Portuguese', 'Mandarin'].map(lang => ({
      label: `Kokoro — ${lang}`, items: (voices.kokoro || []).filter((v: any) => v.language === lang),
    }))),
    { label: 'macOS voices', items: voices.macos || [] },
  ].filter(g => g.items.length);
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      <select name={name} value={val} onChange={e => { setVal(e.target.value); onChange?.(e.target.value); }} style={{ flex: 1 }}>
        <option value="">Auto (best available)</option>
        {groups.map(g => (
          <optgroup key={g.label} label={g.label}>
            {g.items.map((v: any) => <option key={v.id} value={v.id}>{v.name}{v.gender ? ` (${v.gender})` : ''}</option>)}
          </optgroup>
        ))}
      </select>
      <button type="button" className="btn small" onClick={preview} disabled={playing} aria-label="Preview voice"><Play size={14} /> {playing ? '…' : 'Preview'}</button>
    </div>
  );
}

/* ================= Wizard ================= */
function Wizard({ step, setStep, channelId, channels, refresh, go }: any) {
  // Preferences only — models install automatically in the background
  // (server boot + installer) and report progress on the Dashboard.
  const existing = channels.find((c: any) => c.id === channelId) || channels[0];
  const [form, setForm] = useState<any>({
    name: existing?.name || '', niche: existing?.niche || 'Psychological mystery & dark sci-fi stories', language: existing?.language || 'en',
    resolution: existing?.brand_json?.output_resolution || '2560x1440',
    visual_style: existing?.brand_json?.visual_style || '2D graphic novel dark comic illustration, bold ink outlines, deep blues/teals with amber accents, halftone shading, wide cinematic compositions', voice: existing?.brand_json?.voice || '',
    palette: existing?.brand_json?.palette || '',
    autopilot: false, autoupload: true, visibility: 'private', strict: true,
  });
  const set = (k: string, v: any) => setForm((prev: any) => ({ ...prev, [k]: v }));
  const formRef = useRef<HTMLFormElement>(null);

  const saveAll = async (finish: boolean) => {
    const brand = { visual_style: form.visual_style, voice: form.voice, palette: form.palette,
                    output_resolution: form.resolution };
    let chId = channelId || channels[0]?.id;
    if (chId) {
      await patch(`/api/channels/${chId}`, { name: form.name || undefined, niche: form.niche || undefined,
        language: form.language || undefined, brand });
    } else {
      const ch = await post('/api/channels', { name: form.name || 'My Channel', niche: form.niche || '', language: form.language || 'en' });
      chId = ch.id;
      await patch(`/api/channels/${ch.id}`, { brand });
    }
    await post('/api/features', { key: 'AUTOPILOT_ENABLED', value: form.autopilot ? '1' : '0' });
    await post('/api/features', { key: 'AUTO_UPLOAD', value: form.autoupload ? '1' : '0' });
    await post('/api/features', { key: 'VISIBILITY', value: String(form.visibility || 'private') });
    await post('/api/settings', { strict_free_mode: !!form.strict });
    await post('/api/schedules', { channel_id: chId, kind: 'cycle', config: { interval_days: 2, hour: 18 }, enabled: !!form.autopilot });
    if (finish) {
      await post('/api/wizard/complete');
      // kick off this Mac's tier models in the background — progress shows on Dashboard
      try {
        const tiers = await get('/api/tiers');
        const det = tiers.plans.find((p: any) => p.tier === tiers.detected_tier);
        if (det) await post('/api/downloads', { model_ids: det.models.map((m: any) => m.id) });
      } catch { /* server boot auto-install also covers this */ }
      toast('Setup saved — models are installing in the background, watch your Dashboard');
      go('dashboard');
    }
    else toast('Saved');
    refresh();
  };

  const steps = ['Channel', 'Design', 'Brand & voice', 'Autonomy'];
  return (
    <section>
      <h1>Setup Wizard</h1>
      <p className="muted">Two minutes, once. AI models for your Mac install automatically in the background — you'll see progress on the Dashboard. Every connection is optional.</p>
      <div className="wiz-steps" role="tablist" aria-label="Wizard steps">
        {steps.map((s, i) => <button key={s} className={`step ${i === step ? 'on' : ''}`} onClick={() => setStep(i)}>{i + 1} · {s}</button>)}
      </div>
      <form ref={formRef} className="panel form" onSubmit={e => e.preventDefault()}>
        {step === 0 && (<>
          <h2>Channel</h2>
          <label className="fl">Channel name<input value={form.name} onChange={e => set('name', e.target.value)} placeholder="My Channel" /></label>
          <label className="fl">Niche — what your channel is about<input value={form.niche} onChange={e => set('niche', e.target.value)} placeholder="science explained" /></label>
          <label className="fl">Language<input value={form.language} onChange={e => set('language', e.target.value)} placeholder="en" /></label>
          <label className="fl">Output resolution
            <select value={form.resolution} onChange={e => set('resolution', e.target.value)}>
              <option value="1280x720">720p (1280×720)</option><option value="1920x1080">1080p (1920×1080)</option><option value="2560x1440">2K (2560×1440)</option>
              <option value="3840x2160">4K (3840×2160)</option>
            </select></label>
        </>)}
        {step === 1 && (<>
          <h2>Choose your design</h2>
          <p className="muted small">This restyles the whole studio instantly — try Midnight, Minimalist, Modern, Tech or Hacker. You can change it anytime in Settings.</p>
          <DesignPicker />
          <p className="muted small">🎬 Your videos are made in a dark-comic graphic-novel style by default — bold ink panels, moody atmosphere, karaoke captions. You can change the style bible next step.</p>
        </>)}
        {step === 2 && (<>
          <h2>Brand &amp; voice</h2>
          <label className="fl">Visual style bible<input value={form.visual_style} onChange={e => set('visual_style', e.target.value)} placeholder="cinematic digital illustration, warm palette" /></label>
          <label className="fl">Voice
            <VoiceSelect defaultValue={form.voice} onChange={v => set('voice', v)} /></label>
          <label className="fl">Palette<input value={form.palette} onChange={e => set('palette', e.target.value)} placeholder="#5b8cff, #ffb86b" /></label>
        </>)}
        {step === 3 && (<>
          <h2>Autonomy &amp; publishing</h2>
          <label className="fl check"><input type="checkbox" checked={form.autopilot} onChange={e => set('autopilot', e.target.checked)} /> Enable Autopilot scheduler</label>
          <label className="fl check"><input type="checkbox" checked={form.autoupload} onChange={e => set('autoupload', e.target.checked)} /> Auto-upload when YouTube connected (QC must pass)</label>
          <label className="fl">Visibility after upload
            <select value={form.visibility} onChange={e => set('visibility', e.target.value)}><option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option></select></label>
          <label className="fl check"><input type="checkbox" checked={form.strict} onChange={e => set('strict', e.target.checked)} /> STRICT_FREE_MODE — verified-free/local only</label>
          <p className="muted small">YouTube/OpenRouter connect later in Settings. Skipping is fine.</p>
          <div className="job">
            <strong>Your setup at a glance</strong>
            <div className="muted small">
              Channel: {form.name || 'My Channel'} · {form.niche || 'no niche yet'}<br />
              Design: {SKINS.find((s: any) => s.id === document.documentElement.dataset.theme)?.name || 'Midnight'} · Resolution: {form.resolution}<br />
              Voice: {form.voice || 'auto (best available)'} · Autopilot: {form.autopilot ? 'on' : 'off'} · Auto-upload: {form.autoupload ? 'on' : 'off'}
            </div>
            <div className="muted small" style={{ marginTop: 6 }}>🤖 AI models for your Mac install automatically in the background — progress + wait time appear on your Dashboard. You can already explore Settings meanwhile.</div>
          </div>
        </>)}
        <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
          <button type="button" className="btn" disabled={step === 0} onClick={() => setStep(Math.max(0, step - 1))}><ChevronLeft size={16} /> Back</button>
          {step < 3
            ? <button type="button" className="btn primary" onClick={() => setStep(step + 1)}>Next <ChevronRight size={16} /></button>
            : <button type="button" className="btn primary" onClick={() => saveAll(true)}><Save size={16} /> Save setup &amp; open dashboard</button>}
          <button type="button" className="btn ghost" onClick={() => saveAll(false)}>Save draft</button>
          <button type="button" className="btn ghost" onClick={async () => { await post('/api/wizard/complete'); toast('Wizard skipped'); go('dashboard'); }}>Skip setup</button>
        </div>
      </form>
    </section>
  );
}

/* ================= Create (Auto / Manual) ================= */
function CreateView({ channelId, go, features, setFeature, refresh, jobs, onEdit, onRetry, editingJob, scenes, setScenes, now, liveJobs }: any) {
  const [mode, setMode] = useState(localStorage.getItem('studio-create-mode') || 'manual');
  const saveMode = (m: string) => { setMode(m); localStorage.setItem('studio-create-mode', m); };
  return (
    <section>
      <h1>Create</h1>
      <p className="muted">You drive, or the studio does. Switch anytime — your choice is remembered.</p>
      <div className="panel" style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <button className={`btn ${mode === 'manual' ? 'primary' : ''}`} onClick={() => saveMode('manual')}><Clapperboard size={16} /> Manual — I make videos</button>
        <button className={`btn ${mode === 'auto' ? 'primary' : ''}`} onClick={() => saveMode('auto')}><Bot size={16} /> Auto — studio runs itself</button>
        <span className="muted small">{mode === 'manual' ? 'You pick topics and approve edits.' : 'Research → produce → publish/export on autopilot, within your toggles.'}</span>
      </div>
      {mode === 'manual' ? (
        <>
          <Studio channelId={channelId} go={go} />
          <QueueView jobs={jobs} onEdit={onEdit} onRetry={onRetry} editingJob={editingJob} scenes={scenes} setScenes={setScenes} refresh={refresh} now={now} liveJobs={liveJobs} />
        </>
      ) : (
        <Autopilot features={features} setFeature={setFeature} refresh={refresh} channelId={channelId} jobs={jobs} now={now} liveJobs={liveJobs} onEdit={onEdit} onRetry={onRetry} />
      )}
    </section>
  );
}

/* ================= Studio ================= */
function Studio({ channelId, go }: any) {
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [estMin, setEstMin] = useState(5);
  const [estRes, setEstRes] = useState('2560x1440');
  const [est, setEst] = useState<any>(null);
  useEffect(() => {
    const t = setTimeout(() => {
      post('/api/estimate', { target_minutes: estMin, resolution: estRes })
        .then(setEst).catch(() => setEst(null));
    }, 350);
    return () => clearTimeout(t);
  }, [estMin, estRes]);
  return (
    <section>
      <h1>AI Studio</h1>
      <p className="muted">Manual production: research gate → script → fact-check → visuals → voice → verify → render (VideoToolbox) → QC v2 → export/publish.</p>
      <form className="panel form" onSubmit={async e => {
        e.preventDefault(); setBusy(true); setMsg('Queuing production…');
        const f = new FormData(e.currentTarget as HTMLFormElement);
        try {
          const r = await post('/api/produce', { topic: f.get('topic'), niche: f.get('niche') || null, channel_id: channelId || null,
            target_minutes: parseFloat(String(f.get('minutes') || '5')), resolution: String(f.get('resolution') || '2560x1440'),
            force: f.get('force') === 'on',
            captions: { mode: String(f.get('caption_mode') || 'burned'), preset: String(f.get('caption_preset') || 'classic') },
            music: { mood: String(f.get('music_mood') || 'calm'), mode: String(f.get('music_mood') || 'calm') === 'off' ? 'off' : 'generated' },
            voice: String(f.get('voice') || '') || undefined });
          setMsg(`Job ${r.job_id} queued.`); toast('Production queued'); go('create');
        } catch (err: any) { setMsg('Error: ' + err.message); toast(err.message, 'err'); }
        setBusy(false);
      }}>
        <label className="fl">Video topic<input name="topic" required placeholder="Why the Moon has phases, explained for beginners" /></label>
        <label className="fl">Niche<input name="niche" placeholder="science explained" /></label>
        <label className="fl">Length (minutes)<input name="minutes" type="number" step="0.5" min="0.5" defaultValue={5} onChange={e => setEstMin(parseFloat(e.target.value) || 5)} /></label>
        <label className="fl">Output resolution
          <select name="resolution" defaultValue="2560x1440" onChange={e => setEstRes(e.target.value)}>
            <option value="1280x720">720p</option><option value="2560x1440">2K (2560×1440)</option><option value="1920x1080">1080p</option><option value="3840x2160">4K</option>
          </select></label>
        {est && (
          <div className="job" aria-live="polite">
            <strong>Estimated time on this Mac: ≈{fmtDur(est.total_sec_range[0])} – {fmtDur(est.total_sec_range[1])}</strong>
            <div className="muted small">≈{est.beats} panels · {est.words} words · images ≈{fmtDur(est.stages_sec.images[0])}–{fmtDur(est.stages_sec.images[1])} · render ≈{fmtDur(est.stages_sec.render[0])}–{fmtDur(est.stages_sec.render[1])}</div>
          </div>
        )}
        <label className="fl check"><input type="checkbox" name="force" /> Force even if idea score is weak</label>
        <label className="fl">Captions
          <select name="caption_mode" defaultValue="burned">
            <option value="burned">Burned-in (recommended)</option><option value="soft">Soft track only</option>
            <option value="both">Both</option><option value="off">Off</option>
          </select></label>
        <label className="fl">Caption style
          <select name="caption_preset" defaultValue="classic">
            <option value="classic">Classic box</option><option value="pop">Bold pop (highlight)</option>
            <option value="minimal">Minimal outline</option><option value="lower_third">Lower-third</option><option value="karaoke">Karaoke (word-by-word)</option><option value="cinematic">Cinematic (letterbox)</option><option value="cinematic-2k">Cinema 2K (pill, minimal)</option>
          </select></label>
        <label className="fl">Voice (this video)
          <VoiceSelect name="voice" /></label>
        <label className="fl">Music mood
          <select name="music_mood" defaultValue="calm">
            <option value="calm">Calm</option><option value="upbeat">Upbeat</option><option value="cinematic">Cinematic</option>
            <option value="corporate">Corporate</option><option value="lofi">Lo-fi</option><option value="dark">Dark / Tension</option><option value="inspirational">Inspirational</option><option value="off">No music</option>
          </select></label>
        <button className="btn primary" type="submit" disabled={busy}>{busy ? 'Queuing…' : <><Zap size={16} /> Produce video</>}</button>
        <p className="muted">{msg}</p>
      </form>
      <div className="panel"><h2>Pipeline</h2>
        <div className="pipeline">
          {['Research', 'Script', 'Fact-check', 'Storyboard', 'Visuals', 'Voice', 'Verify', 'Render', 'QC', 'Publish'].map((s, i, a) => (
            <React.Fragment key={s}><span className="step">{s}</span>{i < a.length - 1 && <ChevronRight size={14} color="var(--faint)" />}</React.Fragment>
          ))}
        </div>
        <p className="muted small">Edit scripts / regenerate scenes from the Queue. Preview renders keep approvals fast.</p>
      </div>
    </section>
  );
}

/* ================= Queue ================= */
function QueueView({ jobs, onEdit, onRetry, editingJob, scenes, setScenes, refresh, now, liveJobs }: any) {
  const save = async () => {
    try {
      const r = await post(`/api/jobs/${editingJob}/script`, { scenes });
      toast(`Script saved — kept ${r.kept_images} images / ${r.kept_audio} voices, re-rendering the rest`);
    } catch (e: any) { toast(e.message, 'err'); return; }
    refresh();
  };
  const regen = async (idx: number) => {
    try { const r = await api(`/api/jobs/${editingJob}/scenes/${idx}/regen-image`, { method: 'POST' }); toast(`Scene ${idx} image regenerated (${r.provider}) — re-rendering`); }
    catch (e: any) { toast(e.message, 'err'); }
  };
  const regenAudio = async (idx: number) => {
    try { const r = await api(`/api/jobs/${editingJob}/scenes/${idx}/regen-audio`, { method: 'POST' }); toast(`Scene ${idx} voice regenerated (${r.provider}) — re-rendering`); }
    catch (e: any) { toast(e.message, 'err'); }
  };
  const running = jobs.find((j: any) => j.state === 'running');
  const curJob = running || jobs[0];
  const stageIdx = curJob ? ['research', 'script', 'storyboard', 'images', 'tts', 'stt_verify', 'render', 'qc', 'thumbnail', 'done'].indexOf(curJob.checkpoint?.stage || '') : -1;
  const stepDefs = ['Research', 'Script', 'Storyboard', 'Visuals', 'Voice', 'Verify', 'Render', 'QC', 'Thumbnail', 'Done'];
  const editingVideoId = jobs.find((j: any) => j.id === editingJob)?.checkpoint?.video_id;
  return (
    <section>
      <h1>Production Queue</h1>
      <p className="muted">Durable, checkpointed jobs. Crash/sleep resumes — never restarts, never duplicates.</p>
      {curJob && (
        <div className="panel">
          <h2>Now producing: {curJob.payload?.topic || curJob.kind}</h2>
          <div className="pipeline">
            {stepDefs.map((s, i) => (
              <React.Fragment key={s}>
                <span className={`step ${i === stageIdx ? 'on' : ''} ${i < stageIdx ? 'done' : ''}`}>{i < stageIdx ? '✓ ' : ''}{s}</span>
                {i < stepDefs.length - 1 && <ChevronRight size={14} color="var(--faint)" />}
              </React.Fragment>
            ))}
          </div>
          <p className="muted small">{STAGE_LABELS[curJob.checkpoint?.stage || ''] || curJob.state}
            {liveJobs?.[curJob.id]?.eta_sec != null ? ` · ≈${fmtDur(liveJobs[curJob.id].eta_sec)} left` : ''}</p>
        </div>
      )}
      <div className="master">
        <div>{jobs.map((j: any) => <JobRow key={j.id} j={j} onEdit={onEdit} onRetry={onRetry} now={now} live={liveJobs?.[j.id]} onCancel={async (id: string) => { await post(`/api/jobs/${id}/cancel`); toast('Job cancelled', 'info'); refresh(); }} />)}
          {jobs.length === 0 && <EmptyState icon={Layers} text="No jobs yet." />}</div>
        <div>
          {editingJob ? (
            <div className="panel">
              <h2>Script editor</h2>
              <p className="muted small">Edit narration per scene, save to re-render; regenerate any scene image below.</p>
              {scenes.map((s: any, i: number) => (
                <div className="job" key={i}>
                  <strong>Scene {i} — {s.section || ''}</strong>
                  {editingVideoId && <div style={{ marginTop: 6 }}><img src={`/media/${editingVideoId}/scene_${i}.png`} alt="" style={{ width: '100%', borderRadius: 8 }} onError={(e: any) => { e.currentTarget.style.display = 'none'; }} /></div>}
                  <textarea rows={3} style={{ width: '100%', marginTop: 8 }} value={s.narration}
                    onChange={e => setScenes((prev: any[]) => prev.map((x, xi) => xi === i ? { ...x, narration: e.target.value } : x))} />
                  <textarea rows={2} style={{ width: '100%', marginTop: 6 }} value={s.visual_brief || ''} placeholder="Visual brief (what the image should show)"
                    onChange={e => setScenes((prev: any[]) => prev.map((x, xi) => xi === i ? { ...x, visual_brief: e.target.value } : x))} />
                  <div style={{ display: 'flex', gap: 8, marginTop: 6, flexWrap: 'wrap' }}>
                    <button className="btn small" type="button" onClick={() => regen(i)}><RefreshCw size={14} /> Regenerate image</button>
                    <button className="btn small" type="button" onClick={() => regenAudio(i)}><Play size={14} /> Regenerate voice</button>
                    <span className="muted small">{(s.narration || '').trim().split(/\s+/).filter(Boolean).length} words</span>
                  </div>
                </div>
              ))}
              <button className="btn primary" onClick={save}><Save size={15} /> Save script &amp; re-queue</button>
            </div>
          ) : <div className="panel"><p className="muted">Select “Edit script” on a job to revise narration or regenerate a scene image.</p></div>}
        </div>
      </div>
    </section>
  );
}

/* ================= Research ================= */
function Research({ channelId }: any) {
  const [comps, setComps] = useState<any[]>([]);
  const [ideas, setIdeas] = useState<any[]>([]);
  const [reports, setReports] = useState<any[]>([]);
  const [report, setReport] = useState<any>(null);
  const [niches, setNiches] = useState<any[]>([]);
  const [msg, setMsg] = useState('');
  const load = useCallback(async () => {
    setComps(await get('/api/competitors').catch(() => []));
    setIdeas(await get(`/api/ideas${channelId ? `?channel_id=${channelId}` : ''}`).catch(() => []));
    setReports(await get('/api/research/reports').catch(() => []));
  }, [channelId]);
  useEffect(() => { load(); }, [load]);

  const fileText = async (id: string) => { const el = document.getElementById(id) as HTMLInputElement; return el?.files?.[0] ? await el.files[0].text() : ''; };

  return (
    <section>
      <h1>Research — auto-study engine</h1>
      <p className="muted">Tier 1 (no key): competitor RSS + CSV import. Tier 2 (API connected): view-velocity analytics. Every report shows its tier.</p>

      <div className="panel form" onSubmit={e => e.preventDefault()}>
        <h2>Competitors</h2>
        <label className="fl">Name<input id="compName" placeholder="Competitor channel" /></label>
        <label className="fl">Channel URL or ID<input id="compUrl" placeholder="https://youtube.com/@channel or UC…" /></label>
        <label className="fl">RSS URL (optional)<input id="compRss" placeholder="https://www.youtube.com/feeds/videos.xml?channel_id=UC…" /></label>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn primary" type="button" onClick={async () => {
            await post('/api/competitors', { name: (document.getElementById('compName') as HTMLInputElement).value, channel_url: (document.getElementById('compUrl') as HTMLInputElement).value, rss_url: (document.getElementById('compRss') as HTMLInputElement).value, channel_id: channelId || null });
            load(); toast('Competitor added');
          }}>Add competitor</button>
          <button className="btn" type="button" onClick={async () => { const r = await post('/api/competitors/poll-all'); setMsg(JSON.stringify(r)); load(); }}>Poll all RSS feeds</button>
        </div>
        {msg && <p className="muted small">{msg}</p>}
        {comps.map((c: any) => (
          <div className="job" key={c.id}><strong>{c.name}</strong>
            <div className="muted small">{c.rss_url || c.channel_url}</div>
            <button className="btn small" onClick={async () => { await post(`/api/competitors/${c.id}/poll`); toast('Feed polled'); load(); }}>Poll RSS now</button></div>
        ))}
        {comps.length === 0 && <EmptyState icon={Telescope} text="No competitors tracked yet — add a channel URL above (no API key needed)." />}
      </div>

      <div className="panel form" onSubmit={e => e.preventDefault()}>
        <h2>Deep research report</h2>
        <label className="fl">Topic<input id="resTopic" placeholder="How gravity works explained for beginners" /></label>
        <label className="fl">Niche<input id="resNiche" placeholder="science explained" /></label>
        <label className="fl check"><input type="checkbox" id="resQueue" /> Queue as idea if score passes</label>
        <button className="btn primary" type="button" onClick={async () => {
          const r = await post('/api/research/report', { topic: (document.getElementById('resTopic') as HTMLInputElement).value, niche: (document.getElementById('resNiche') as HTMLInputElement).value, channel_id: channelId || null, queue: (document.getElementById('resQueue') as HTMLInputElement).checked });
          setReport(r.report); load(); toast(`Report ready — score ${r.report.score} (${r.report.tier})`);
        }}><Rocket size={16} /> Generate report</button>
        {report && (
          <div>
            <p><strong>{report.topic}</strong> — score <strong>{report.score}</strong> · {report.verdict} · <span className="badge ok">{report.tier}</span></p>
            <p className="muted small">Tracked competitor videos: {report.evidence.competitor_videos_tracked} · related: {report.evidence.related_competitor_videos}</p>
            <h3>Breakouts</h3>
            {report.evidence.breakouts?.length ? report.evidence.breakouts.map((b: any, i: number) => <p key={i} className="small">▸ {b.title} — {b.multiple}× channel median ({b.views_per_day}/day)</p>) : <p className="muted small">None detected (needs imported/API view data).</p>}
            <h3>Topic clusters</h3>
            <p className="small">{(report.evidence.topic_clusters || []).map((c: any) => `${c.term} (${c.videos})`).join(' · ') || '—'}</p>
            <h3>Related examples</h3>
            {(report.evidence.related_examples || []).map((x: any, i: number) => <p key={i} className="small">▸ {x.title}</p>)}
            <h3>Original angle</h3><p className="small">{report.original_angle_hint}</p>
            <h3>Unknowns</h3><p className="muted small">{(report.unknowns || []).join(' · ')}</p>
          </div>
        )}
      </div>

      <div className="panel form" onSubmit={e => e.preventDefault()}>
        <h2>Niche discovery (auto-suggests from tracked competitors when empty)</h2>
        <label className="fl">Seed topics, one per line<textarea id="nicheSeeds" rows={3} placeholder="Leave empty to auto-suggest from competitor clusters" /></label>
        <button className="btn primary" type="button" onClick={async () => {
          const seeds = (document.getElementById('nicheSeeds') as HTMLTextAreaElement).value.split('\n').map(s => s.trim()).filter(Boolean);
          setNiches(await post('/api/research/niche-discovery', { seeds, niche: (document.getElementById('resNiche') as HTMLInputElement).value, channel_id: channelId || null }));
        }}>Rank topics</button>
        {niches.map((x: any, i: number) => (
          <div className="job" key={i}><strong>{x.topic}</strong> — score {x.score} ({x.verdict})
            <div className="muted small">related competitor videos: {x.related_competitor_videos} · tier {x.tier}</div></div>
        ))}
      </div>

      <div className="panel form">
        <h2>Import data (CSV)</h2>
        <label className="fl">Competitor<select id="importCompSel">{comps.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <input type="file" id="compCsvFile" accept=".csv" aria-label="Competitor CSV" onChange={async e => {
          const text = await (e.target as HTMLInputElement).files![0].text();
          const r = await post('/api/import/competitor-csv', { text, competitor_id: (document.getElementById('importCompSel') as HTMLSelectElement).value });
          toast(`Imported ${r.imported} competitor videos`); load();
        }} />
        <label className="fl">Own-channel metrics CSV (YouTube Studio export)<input type="file" id="ownCsvFile" accept=".csv" onChange={async e => {
          const text = await (e.target as HTMLInputElement).files![0].text();
          const r = await post('/api/import/own-metrics-csv', { text });
          toast(`Own metrics: ${r.matched_videos}/${r.rows} matched`); load();
        }} /></label>
        <p className="muted small">Columns recognised flexibly: title, views, likes, comments, date, url, ctr…</p>
      </div>

      <div className="panel"><h2>Idea queue &amp; recent reports</h2>
        {ideas.map((i: any) => <div className="job" key={i.id}><strong>{i.topic}</strong> <Pill s={i.status} />
          <div className="muted small">score {i.score ?? '—'} · tier {i.report?.tier || ''}</div></div>)}
        {reports.slice(0, 5).map((r: any) => <p key={r.id} className="muted small">report: {r.topic} ({r.tier})</p>)}
        {ideas.length === 0 && <EmptyState icon={Sparkles} text="No ideas queued yet — generate a report above." />}
      </div>
    </section>
  );
}

/* ================= Autopilot ================= */
function Autopilot({ features, setFeature, refresh, channelId, jobs, now, liveJobs, onEdit, onRetry }: any) {
  const [status, setStatus] = useState<any>(null);
  const [msg, setMsg] = useState('');
  const load = useCallback(async () => {
    const s = await get(`/api/autopilot/status${channelId ? `?channel_id=${channelId}` : ''}`).catch(() => null);
    setStatus(s);
  }, [channelId]);
  useEffect(() => { load(); const iv = setInterval(load, 15000); return () => clearInterval(iv); }, [load]);

  const scheds = status?.schedules || [];
  const runningJob = (jobs || []).find((j: any) => j.state === 'running');
  const freqOf = (cfg: any) => cfg?.mode === 'weekly' ? 'weekly' : (cfg?.interval_hours === 24 ? 'daily' : cfg?.interval_hours === 48 ? 'every2' : 'custom');
  const setFreq = async (s: any, preset: string) => {
    const config = preset === 'weekly' ? { mode: 'weekly', weekday: 0, hour: 9 }
      : preset === 'daily' ? { interval_hours: 24 }
      : preset === 'every2' ? { interval_hours: 48 }
      : { interval_hours: parseFloat(prompt('Every how many hours?') || '48') || 48 };
    await post('/api/schedules', { channel_id: channelId || null, kind: s.kind, config, enabled: !!s.enabled });
    toast('Schedule updated'); load();
  };
  const runNow = async (s: any) => {
    await post(`/api/schedules/${s.id}/run-now`);
    toast(`${s.label || s.kind} started now — watch progress here`);
    setTimeout(load, 3000);
  };
  const nextProd = status?.next_production_at;
  const inX = nextProd && now ? fmtDur(Math.max(0, nextProd - now / 1000)) : null;

  return (
    <section>
      <h1>Auto mode</h1>
      <p className="muted">The studio does the work itself, step by step: first it <strong>studies</strong> competitors and your channel, then it <strong>makes</strong> the best video, uploads/exports it, then <strong>reviews</strong> results and learns. You just watch progress here.</p>

      <div className="panel" style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
        <label className="fl check" style={{ fontSize: 16 }}>
          <input type="checkbox" checked={features.AUTOPILOT_ENABLED === '1'} onChange={async e => { await setFeature('AUTOPILOT_ENABLED', e.target.checked ? '1' : '0'); load(); }} />
          <strong>Autopilot {features.AUTOPILOT_ENABLED === '1' ? 'ON' : 'OFF'}</strong>
        </label>
        <span className="muted small">
          {features.AUTOPILOT_ENABLED === '1'
            ? (nextProd ? <>Next video ≈ {fmtDate(nextProd)}{inX ? ` (in ${inX})` : ''}</> : 'Working…')
            : 'Turn on to let the studio run itself.'}
        </span>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn danger" onClick={async () => { if (confirm('Emergency-stop Autopilot? Running productions are cancelled too.')) { await post('/api/autopilot/emergency-stop'); toast('Autopilot stopped', 'info'); refresh(); load(); } }}><OctagonX size={15} /> Emergency stop</button>
        </span>
      </div>
      <p className="muted small">Want it now instead of waiting for the schedule? Use <strong>▶ Do it now</strong> on the cycle card below — one place, same full run.</p>
      {status?.scheduler && (
        <p className="muted small">
          ⏱ Scheduler: {status.scheduler.thread_alive ? <strong style={{ color: 'var(--ok, #2ecc71)' }}>alive</strong> : <strong style={{ color: 'var(--bad, #e74c3c)' }}>NOT RUNNING</strong>}
          {status.scheduler.last_tick_at ? ` · last tick ${fmtDate(status.scheduler.last_tick_at)}` : ' · no tick yet'}
          {` · ${status.scheduler.ticks || 0} tick(s)`}
          {status.scheduler.note ? ` · ${status.scheduler.note}` : ''}
          {status.scheduler.last_error ? ` · last error: ${status.scheduler.last_error}` : ''}
          {' '}· Autopilot runs while YoVideo Maker is running (background service keeps it alive — see Settings → Advanced).
        </p>
      )}
      {msg && <p className="muted small">{msg}</p>}

      {runningJob && (
        <div className="panel" style={{ borderColor: 'var(--accent)' }}>
          <h2>🎬 Making your next video now</h2>
          <JobRow j={runningJob} onEdit={onEdit} onRetry={onRetry} now={now} live={liveJobs?.[runningJob.id]}
            onCancel={async (id: string) => { await post(`/api/jobs/${id}/cancel`); toast('Cancelled', 'info'); refresh(); }} />
        </div>
      )}

      <div className="panel">
        <h2>Your schedule — one cycle does everything</h2>
        <p className="muted small">One rhythm runs the whole flow: <strong>research</strong> (study competitors + your channel) → <strong>make</strong> the best video → <strong>review</strong> results and learn. Pick how often and at what time — that's the only schedule you manage.</p>
        {(() => {
          const cyc = scheds.find((s: any) => s.kind === 'cycle');
          const legacy = scheds.filter((s: any) => s.kind !== 'cycle');
          const cfg = cyc?.config || {};
          const modeVal = cfg.mode === 'weekdays' ? 'weekdays' : cfg.mode === 'weekly' ? 'weekly' : String(cfg.interval_days || 2);
          const hourVal = String(cfg.hour ?? 18);
          const minVal = String(cfg.minute ?? 0);
          const daysSel: number[] = cfg.mode === 'weekdays' ? (cfg.weekdays || [0, 2, 4]) : cfg.mode === 'weekly' ? [cfg.weekday ?? 0] : [0, 2, 4];
          const dayNames = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
          const freqSummary = cfg.mode === 'weekdays'
            ? `${daysSel.map((d: number) => dayNames[d]).join(' · ')} at ${hourVal.padStart(2, '0')}:${minVal.padStart(2, '0')}`
            : cfg.mode === 'weekly' ? `Mondays at ${hourVal.padStart(2, '0')}:${minVal.padStart(2, '0')}`
            : `${cfg.interval_days || 2} day(s) at ${hourVal.padStart(2, '0')}:${minVal.padStart(2, '0')}`;
          const saveCycle = async (patchCfg: any, enabled = cyc ? !!cyc.enabled : features.AUTOPILOT_ENABLED === '1') => {
            await post('/api/schedules', { channel_id: channelId || null, kind: 'cycle', config: { ...(cyc?.config || {}), ...patchCfg }, enabled });
            await load(); refresh(); toast('Schedule saved');
          };
          const saveFull = async (config: any, enabled = cyc ? !!cyc.enabled : features.AUTOPILOT_ENABLED === '1') => {
            await post('/api/schedules', { channel_id: channelId || null, kind: 'cycle', config, enabled });
            await load(); refresh(); toast('Schedule saved — applies immediately');
          };
          const applyFreq = (v: string) => {
            const base = { hour: parseInt(hourVal), minute: parseInt(minVal) };
            if (v === 'weekdays') return saveFull({ mode: 'weekdays', weekdays: daysSel.length ? daysSel : [0, 2, 4], ...base });
            if (v === 'weekly') return saveFull({ mode: 'weekly', weekday: 0, ...base });
            return saveFull({ interval_days: parseInt(v), ...base });
          };
          return (<>
            {cyc ? (
              <div className="job">
                <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                  <strong>🔁 Full auto cycle</strong>
                  <span className="muted small">
                    {cyc.enabled && cyc.next_run_at ? `next run ≈ ${fmtDate(cyc.next_run_at)}` : 'off'}
                    {cyc.last_run_at ? ` · last ${fmtDate(cyc.last_run_at)}` : ' · never run yet'}
                  </span>
                </div>
                <div className="muted small">Research → make best video → review results, automatically.</div>
                {cyc.config?._last_outcome && <div className="muted small">last run: {String(cyc.config._last_outcome).slice(0, 200)}</div>}
                <div className="muted small" style={{ marginTop: 6 }}>Runs: <strong style={{ color: 'var(--text)' }}>{freqSummary}</strong></div>
                <div style={{ display: 'flex', gap: 10, marginTop: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                  <label className="fl check"><input type="checkbox" checked={!!cyc.enabled} onChange={e => saveCycle({}, e.target.checked)} /> on</label>
                  <span className="muted small">Run:</span>
                  {[['1', 'Every day'], ['2', 'Every 2 days'], ['3', 'Every 3 days'], ['weekdays', 'Weekdays'], ['weekly', 'Weekly Mon']].map(([v, l]) => (
                    <button key={v} type="button" className={`btn small ${modeVal === v ? 'primary' : ''}`} onClick={() => applyFreq(v)}>{l}</button>
                  ))}
                  {modeVal === 'weekdays' && (
                    <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                      <span className="muted small">on:</span>
                      {dayNames.map((d, i) => (
                        <button key={d} type="button" className={`btn small ${daysSel.includes(i) ? 'primary' : ''}`}
                          onClick={() => {
                            const next = daysSel.includes(i) ? daysSel.filter(x => x !== i) : [...daysSel, i].sort((a, b) => a - b);
                            if (next.length) saveFull({ mode: 'weekdays', weekdays: next, hour: parseInt(hourVal), minute: parseInt(minVal) });
                          }}>{d}</button>
                      ))}
                    </span>
                  )}
                  <label className="fl" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>at
                    <select value={hourVal} onChange={e => saveCycle({ hour: parseInt(e.target.value) })} style={{ width: 80 }} aria-label="Hour">
                      {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, '0')}</option>)}
                    </select>:
                    <select value={minVal} onChange={e => saveCycle({ minute: parseInt(e.target.value) })} style={{ width: 80 }} aria-label="Minutes">
                      {[0, 15, 30, 45].map(m => <option key={m} value={m}>{String(m).padStart(2, '0')}</option>)}
                    </select></label>
                  <button className="btn small primary" onClick={() => runNow(cyc)}><Play size={14} /> Do it now</button>
                  <button className="btn small danger" onClick={async () => {
                    if (confirm('Delete this schedule? Auto mode will then only run when you press Do it now.')) {
                      await api(`/api/schedules/${cyc.id}`, { method: 'DELETE' }); toast('Schedule deleted', 'info'); load();
                    }
                  }}>Delete schedule</button>
                </div>
              </div>
            ) : (
              <div className="job">
                <p className="muted small">No cycle schedule yet.</p>
                <button className="btn primary" onClick={async () => {
                  await post('/api/schedules', { channel_id: channelId || null, kind: 'cycle', config: { interval_days: 2, hour: 18, minute: 0 }, enabled: true });
                  toast('Cycle schedule created: every 2 days at 18:00'); load();
                }}>＋ Create schedule (every 2 days at 18:00)</button>
              </div>
            )}
            {legacy.length > 0 && (
              <details style={{ marginTop: 12 }}>
                <summary className="muted small" style={{ cursor: 'pointer' }}>Advanced: old per-step schedules ({legacy.length}) — they pause while the full cycle above is on. Delete them here if you don't want them.</summary>
                <div style={{ margin: '8px 0' }}>
                  <button className="btn small danger" onClick={async () => {
                    if (confirm(`Delete ALL schedules for this channel (cycle + per-step)? Auto mode will then only run when you press Do it now.`)) {
                      for (const s of [...legacy, ...(cyc ? [cyc] : [])]) {
                        await api(`/api/schedules/${s.id}`, { method: 'DELETE' });
                      }
                      toast('All schedules deleted', 'info'); load();
                    }
                  }}>Delete all schedules</button>
                </div>
                {legacy.map((s: any) => (
                  <div className="job" key={s.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                    <span><strong>{s.label || s.kind}</strong> <span className="muted small">{s.enabled ? 'on' : 'off'} · every {s.config?.interval_hours ?? '?'}h{s.last_run_at ? ` · last ${fmtDate(s.last_run_at)}` : ''}</span></span>
                    <span style={{ display: 'flex', gap: 6 }}>
                      <button className="btn small" onClick={() => runNow(s)}>Run now</button>
                      <button className="btn small danger" onClick={async () => { if (confirm(`Delete ${s.kind} schedule?`)) { await api(`/api/schedules/${s.id}`, { method: 'DELETE' }); load(); } }}>Delete</button>
                    </span>
                  </div>
                ))}
              </details>
            )}
          </>);
        })()}
      </div>

      <div className="panel">
        <h2>What the AI learned from your channel</h2>
        {status?.learning?.best_video ? (<>
          <p className="small">🏆 <strong>Best video:</strong> {status.learning.best_video.title} ({status.learning.best_video.latest_views} views)</p>
          {status.learning.weakest_video && <p className="small">↘ <strong>Weakest:</strong> {status.learning.weakest_video.title} ({status.learning.weakest_video.latest_views} views) — the AI avoids repeating its mistakes.</p>}
          {(status.learning.insights || []).map((x: string, i: number) => <p key={i} className="small">▸ {x}</p>)}
          <p className="muted small">{status.experiments_decided || 0} experiments decided · {status.queue?.ideas_queued || 0} ideas queued{status.queue?.best_idea ? ` · next candidate: “${status.queue.best_idea.topic}” (${status.queue.best_idea.score})` : ''}</p>
        </>) : (
          <p className="muted small">No published-video data yet. Once videos are published (or you import a YouTube Studio CSV in Advanced research), the AI shows your best video, weakest video, and the mistakes it will not repeat here.</p>
        )}
      </div>

      <details className="panel">
        <summary style={{ cursor: 'pointer', fontWeight: 700 }}>Advanced toggles</summary>
        <div className="form" style={{ marginTop: 12 }}>
          <label className="fl check"><input type="checkbox" checked={features.AUTO_UPLOAD === '1'} onChange={e => setFeature('AUTO_UPLOAD', e.target.checked ? '1' : '0')} /> Auto-upload (when YouTube connected; QC must pass)</label>
          <label className="fl">Visibility after upload
            <select value={features.VISIBILITY || 'private'} onChange={e => setFeature('VISIBILITY', e.target.value)}>
              <option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option></select></label>
          <label className="fl">Research depth
            <select value={features.RESEARCH_TIER || 'auto'} onChange={e => setFeature('RESEARCH_TIER', e.target.value)}>
              <option value="auto">Auto (best available)</option><option value="heuristic">Local heuristic only</option>
              <option value="rss-import">RSS + import (no key)</option><option value="api">API deep research</option></select></label>
          <label className="fl">Brain
            <select value={features.BRAIN_BOOST || 'auto'} onChange={e => setFeature('BRAIN_BOOST', e.target.value)}>
              <option value="auto">Local first, cloud boost when key present</option><option value="local">Local only (MLX/template)</option><option value="cloud">Cloud-first free models</option></select></label>
          <label className="fl check"><input type="checkbox" checked={!!features.STRICT_FREE_MODE} onChange={e => setFeature('STRICT_FREE_MODE', e.target.checked ? '1' : '0')} /> STRICT_FREE_MODE — verified-free/local only</label>
        </div>
      </details>
    </section>
  );
}

/* ================= Library ================= */
function Library({ videos, refresh }: any) {
  const [pubs, setPubs] = useState<Record<string, any>>({});
  const [detail, setDetail] = useState<any>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  useEffect(() => {
    get('/api/publish-records').then((rs: any[]) => {
      const m: any = {}; rs.forEach(r => { if (!m[r.video_id]) m[r.video_id] = r; }); setPubs(m);
    }).catch(() => {});
  }, [videos]);
  return (
    <section>
      <h1>Content Library</h1>
      <p className="muted">Rendered videos with QC v2, verification, chapters and publish state.</p>
      {detail && (
        <div className="panel">
          <h2>{detail.title || detail.topic}</h2>
          <p className="muted small">Status {detail.status} · QC {detail.quality_score ?? '—'} · {Math.round(detail.duration_sec || 0)}s · {detail.metadata?.resolution || ''}</p>
          <h3>QC checks</h3>
          {(detail.metadata?.qc?.checks || []).map((c: any, i: number) => (
            <p key={i} className="small">{c.pass ? '✅' : '❌'} {c.name} — {c.detail}</p>
          ))}
          <h3>Why it did / didn't pass</h3>
          <p className="small">Fact-check flags: {(detail.metadata?.factcheck?.flags || []).length} · STT mode: {detail.metadata?.stt_verify?.mode || '—'} · Duration check: {detail.metadata?.duration_check ? `${detail.metadata.duration_check.words} words (ratio ${detail.metadata.duration_check.ratio})` : '—'}</p>
          {(detail.metadata?.degraded_reasons || []).length > 0 && (
            <p className="small" style={{ color: 'var(--bad, #e74c3c)' }}>⚠ <strong>Quality downgrades during production:</strong> {(detail.metadata.degraded_reasons || []).join('; ')}. In Auto mode a degraded video is <strong>blocked from publishing</strong> (publish_ready = false).</p>
          )}
          {pubs[detail.id]?.status === 'simulated' && <p className="small">⚠ <strong>SIMULATED publish</strong> — this video is NOT on YouTube (YouTube not connected, or auto-upload off). Local file only.</p>}
          {pubs[detail.id]?.status === 'blocked_qc' && <p className="small">⚠ <strong>Publish blocked by QC/fact-check</strong> — see checks above.</p>}
          {pubs[detail.id] && <p className="small">Publish detail: {pubs[detail.id].status} ({pubs[detail.id].provider}) · category {pubs[detail.id].detail?.category_id || '—'} · custom thumbnail: <strong>{pubs[detail.id].detail?.thumbnail || '—'}</strong>{pubs[detail.id].detail?.thumbnail && !/200/.test(pubs[detail.id].detail.thumbnail) ? ' — YouTube is showing its auto-generated preview instead. Custom thumbnails need a verified channel (Google: phone verification).' : ''}</p>}
          <h3>Publish packaging</h3>
          <p className="small"><strong>Title:</strong> {detail.title || detail.topic}</p>
          {(detail.metadata?.title_options || []).map((t: string, i: number) => <p key={i} className="small muted">alt {i + 1}: {t}</p>)}
          <pre className="report">{detail.metadata?.description || ''}</pre>
          <button className="btn small" type="button" onClick={async () => { try { await navigator.clipboard.writeText(detail.metadata?.description || ''); toast('Description copied'); } catch { toast('Copy failed — select the text manually', 'err'); } }}>Copy description</button>{' '}
          <a className="btn small" href={`/media/${detail.id}/subs.ass`} download>Download subtitles (.ass)</a>
          <h3>Providers</h3>
          <p className="small">{JSON.stringify(detail.metadata?.providers || {})}</p>
          <h3>Chapters</h3>
          {(detail.metadata?.chapters || []).map((c: any, i: number) => <p key={i} className="small">{c.start_sec}s — {c.title}</p>)}
          <button className="btn small" onClick={() => setDetail(null)}>Close detail</button>
        </div>
      )}
      <div className="video-grid">
        {videos.map((v: any) => (
          <div className="video-card" key={v.id}>
            {v.thumbnail_path && playingId !== v.id && (
              <button type="button" className="thumb-play" onClick={() => setPlayingId(v.id)} title="Play video" aria-label={`Play ${v.title || v.topic}`}>
                <img src={`/media/${v.id}/thumbnail.png`} alt="" />
                <span className="play-badge">▶</span>
                {v.duration_sec ? <span className="dur-badge">{fmtDur(v.duration_sec)}</span> : ''}
                {v.quality_score != null && <span className="qc-badge">QC {Math.round(v.quality_score)}</span>}
              </button>
            )}
            {(v.metadata?.thumbnails?.length > 1) && (
              <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                {v.metadata.thumbnails.map((t: string, i: number) => (
                  <button key={i} type="button" className="btn small ghost" title={`Use thumbnail ${i + 1}`}
                    onClick={async () => { await post(`/api/videos/${v.id}/thumbnail`, { index: i }); toast(`Thumbnail ${i + 1} selected`); refresh(); }}>
                    <img src={`/media/${v.id}/thumbnail_${i}.png`} alt="" style={{ width: 96, borderRadius: 6 }} />
                  </button>
                ))}
              </div>
            )}
            <h3 style={{ marginTop: 12 }}>{v.title || v.topic}</h3>
            <div className="muted small">{v.status}{v.quality_score != null ? ` · QC ${v.quality_score}` : ''}{v.duration_sec ? ` · ${Math.round(v.duration_sec)}s` : ''}</div>
            {pubs[v.id] && <div className="muted small">publish: {pubs[v.id].status} ({pubs[v.id].provider}){pubs[v.id].provider === 'simulator' && <span className="badge warn" style={{ marginLeft: 6 }}>SIMULATED — not on YouTube</span>}{pubs[v.id].detail?.thumbnail && !/200/.test(pubs[v.id].detail.thumbnail) && <span className="badge warn" style={{ marginLeft: 6 }}>custom thumbnail not applied ({pubs[v.id].detail.thumbnail})</span>}{pubs[v.id].url ? <> · <a href={pubs[v.id].url} target="_blank" rel="noopener">watch ↗</a></> : ''}</div>}
            {v.path && playingId === v.id && <video controls autoPlay preload="metadata" src={`/media/${v.id}/final.mp4`} />}
            <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
              <button className="btn small" onClick={() => setDetail(v)}>Detail &amp; QC</button>
              {v.path && <a className="btn small" href={`/media/${v.id}/final.mp4`} download>Download MP4</a>}
              <a className="btn small" href={`/media/${v.id}/subs.ass`} download>Subtitles</a>
              {v.path && <button className="btn small primary" onClick={async () => { const r = await post(`/api/publish/${v.id}`); toast(r.status === 'already_published' ? 'Already published' : `Publish: ${r.status}${r.url ? ' — ' + r.url : ''}`); refresh(); }}>Publish / export</button>}
            </div>
          </div>
        ))}
      </div>
      {videos.length === 0 && <EmptyState icon={Film} text="No videos yet — produce one in AI Studio." />}
    </section>
  );
}

/* ================= Analytics ================= */
function Analytics() {
  const [data, setData] = useState<any>({ insights: [], videos: [] });
  useEffect(() => { get('/api/analytics').then(setData).catch(() => {}); }, []);
  const series = (data.videos || []).map((v: any) => v.latest_views || 0);
  return (
    <section>
      <h1>Analytics — auto-study</h1>
      <p className="muted">Baselines and hypotheses from observed data only (imported CSV or API). No data → the engine says so.</p>
      <div className="panel"><h2>Views across catalog</h2><Sparkline points={series} /></div>
      <div className="panel"><h2>Insights</h2>
        {(data.insights || []).map((x: string, i: number) => <p key={i}>▸ {x}</p>)}
      </div>
      <div className="panel"><h2>Per-video</h2>
        <div className="tablewrap"><table><thead><tr><th>Video</th><th>Status</th><th>Views</th><th>CTR %</th><th>Avg view (s)</th><th>QC</th><th>Snapshots</th></tr></thead>
          <tbody>{(data.videos || []).map((v: any) => (
            <tr key={v.video_id}><td>{v.title}</td><td>{v.status}</td><td>{v.latest_views ?? '—'}</td><td>{v.latest_ctr_percent ?? '—'}</td><td>{v.latest_avg_view_duration_sec ?? '—'}</td><td>{v.quality_score ?? '—'}</td><td>{v.snapshots}</td></tr>
          ))}</tbody></table></div>
        {(data.videos || []).length === 0 && <EmptyState icon={BarChart3} text="No videos analysed yet." />}
      </div>
    </section>
  );
}

/* ================= Strategy ================= */
function Strategy({ channelId }: any) {
  const [exps, setExps] = useState<any[]>([]);
  const load = useCallback(async () => setExps(await get('/api/experiments').catch(() => [])), []);
  useEffect(() => { load(); }, [load]);
  return (
    <section>
      <h1>Strategy &amp; Learning</h1>
      <p className="muted">Controlled experiments — one variable at a time. Niche changes need 30–90 days of evidence and your approval (enforced for locked channels).</p>
      <form className="panel form" onSubmit={async e => {
        e.preventDefault();
        const f = new FormData(e.currentTarget as HTMLFormElement);
        await post('/api/experiments', { hypothesis: f.get('hypothesis'), changed_variable: f.get('changed'), expected: f.get('expected'), channel_id: channelId || null });
        toast('Experiment recorded'); (e.currentTarget as HTMLFormElement).reset(); load();
      }}>
        <label className="fl">Hypothesis<input name="hypothesis" required placeholder="Shorter intros improve retention" /></label>
        <label className="fl">Changed variable<input name="changed" placeholder="intro length" /></label>
        <label className="fl">Expected result<input name="expected" placeholder="+10% avg view duration" /></label>
        <button className="btn primary" type="submit"><Save size={15} /> Record experiment</button>
      </form>
      {exps.map((x: any) => (
        <div className="job" key={x.id}>
          <strong>{x.hypothesis}</strong>
          <div className="muted small">variable: {x.changed_variable || '—'} · expected: {x.expected || '—'}<br />observed: {x.observed || 'pending'} · decision: {x.decision || '—'}</div>
          <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
            <input id={`obs-${x.id}`} placeholder="Observed result…" style={{ flex: 1 }} />
            <input id={`dec-${x.id}`} placeholder="Decision (keep/revert/retest)" style={{ flex: 1 }} />
            <button className="btn small" onClick={async () => { await post(`/api/experiments/${x.id}/update`, { observed: (document.getElementById(`obs-${x.id}`) as HTMLInputElement).value, decision: (document.getElementById(`dec-${x.id}`) as HTMLInputElement).value }); toast('Experiment updated'); load(); }}>Save</button>
          </div>
        </div>
      ))}
      {exps.length === 0 && <EmptyState icon={BarChart3} text="No experiments yet — record your first hypothesis above." />}
    </section>
  );
}

/* ================= Models ================= */
function Models() {
  const [models, setModels] = useState<any[]>([]);
  const [bench, setBench] = useState<any>({});
  const [tiers, setTiers] = useState<any>(null);
  const [dls, setDls] = useState<any[]>([]);
  const load = useCallback(async () => {
    setModels(await get('/api/models').catch(() => []));
    setBench(await get('/api/benchmarks').catch(() => ({})));
    setTiers(await get('/api/tiers').catch(() => null));
    setDls(await get('/api/downloads').catch(() => []));
  }, []);
  useEffect(() => { load(); const iv = setInterval(load, 6000); return () => clearInterval(iv); }, [load]);
  const benchRows = Object.values(bench);
  const maxSec = Math.max(1, ...benchRows.map((b: any) => Math.min(120, (b.metrics?.sec_per_image_1024x576 || b.metrics?.gen128_sec || b.metrics?.sec || 1))));
  return (
    <section>
      <h1>Models &amp; Hardware</h1>
      <p className="muted">Registry with licences and RAM budgets. Auto-selection uses on-device benchmarks.</p>
      <div className="panel"><div className="tablewrap"><table><thead><tr><th>Kind</th><th>Model</th><th>Provider</th><th>RAM</th><th>Licence</th></tr></thead>
        <tbody>{models.map((m: any) => <tr key={m.id}><td>{m.kind}</td><td>{m.id}</td><td>{m.provider}</td><td>{m.ram_gb} GB</td><td>{m.license}</td></tr>)}</tbody></table></div></div>
      <div className="panel">
        <h2>On-device benchmarks (this Mac)</h2>
        <button className="btn primary" onClick={async () => { await post('/api/benchmarks/run', { kind: 'llm' }); toast('Benchmark started in background'); }}>Benchmark LLM</button>{' '}
        <button className="btn" onClick={() => load()}><RefreshCw size={14} /> Refresh</button>
        <div className="tablewrap" style={{ marginTop: 12 }}><table><thead><tr><th>Model</th><th>Status</th><th>Measured</th></tr></thead>
          <tbody>{benchRows.map((b: any) => (
            <tr key={b.model_id}><td>{b.model_id}</td><td>{b.ok ? '✅ pass' : '⚠️ not selected'}</td>
              <td><div style={{ maxWidth: 320 }}><Progress value={Math.min(100, ((b.metrics?.sec_per_image_1024x576 || b.metrics?.gen128_sec || b.metrics?.sec || 1) / maxSec) * 100)} /></div>
                <span className="muted small">{JSON.stringify(b.metrics).slice(0, 160)}</span></td></tr>
          ))}</tbody></table></div>
        {benchRows.length === 0 && <p className="muted">No benchmarks yet — run <code>studio benchmark</code>.</p>}
      </div>
      {tiers && (
        <div className="panel"><h2>Tier plan for this Mac ({tiers.detected_tier}, {tiers.ram_gb} GB)</h2>
          {tiers.plans.map((p: any) => <p key={p.tier} className="small"><strong>{p.label}</strong> — ≈{p.total_gb} GB · {p.models.map((m: any) => m.id).join(', ')}</p>)}
          {dls.map((j: any) => <div key={j.id}><div className="muted small">{j.model_id}: {j.status} {j.downloaded_gb}/{j.size_gb} GB</div><Progress value={j.size_gb ? (j.downloaded_gb / j.size_gb) * 100 : 0} /></div>)}
        </div>
      )}
      <div className="panel"><h2>OpenRouter free models (live)</h2>
        <button className="btn primary" onClick={async () => {
          try {
            const ms = await get('/api/openrouter/free-models');
            toast(ms.length ? `${ms.length} free models available` : 'No free models right now', ms.length ? 'ok' : 'info');
            setModels(prev => [...prev, ...ms.slice(0, 3).map((m: any) => ({ id: m.id, kind: 'llm', provider: 'openrouter', ram_gb: 0, license: 'per-model' }))]);
          } catch (e: any) { toast('Catalogue unavailable: ' + e.message, 'err'); }
        }}>Refresh free catalogue</button>
        <p className="muted small" style={{ marginTop: 8 }}>Only provably-free models (prompt = completion = 0) are eligible under STRICT_FREE_MODE.</p>
      </div>
    </section>
  );
}

/* ================= Health ================= */
function Health({ go, onRetry }: any) {
  const [h, setH] = useState<any>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  useEffect(() => { get('/api/health/full').then(setH).catch(() => {}); get('/api/jobs').then(setJobs).catch(() => {}); }, []);
  if (!h) return <section><h1>System Health</h1><div className="skeleton" style={{ height: 120 }} /></section>;
  return (
    <section>
      <h1>System Health</h1>
      <p className="muted">Backend, disk, models, quotas, failed jobs — diagnosed locally.</p>
      <div className="cards">
        {[['Chip', h.hardware.chip], ['Tier', h.hardware.tier], ['Data size', `${h.data_size_gb} GB`],
          ['Free disk', `${h.free_disk_gb} GB`], ['Videos', h.counts.videos], ['Failed jobs', h.counts.failed_jobs]].map(([k, v]) => (
          <div className="card" key={k}><div className="k">{k}</div><div className="v" style={{ fontSize: 19 }}>{v}</div></div>
        ))}
      </div>
      <div className="panel"><h2>Recent failures</h2>
        {jobs.filter((j: any) => j.state === 'failed').map((j: any) => <JobRow key={j.id} j={j} onRetry={onRetry} />)}
        {jobs.every((j: any) => j.state !== 'failed') && <p className="muted">No failed jobs. 🎉</p>}
      </div>
      <div className="panel">
        <button className="btn primary" onClick={async () => {
          const full = await get('/api/health/full');
          const blob = new Blob([JSON.stringify(full, null, 2)], { type: 'application/json' });
          const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'studio-diagnostics.json'; a.click();
        }}><Download size={15} /> Download diagnostics (JSON)</button>{' '}
        <button className="btn" onClick={() => go('settings')}><Gauge size={15} /> Open benchmarks</button>
      </div>
    </section>
  );
}

/* ================= Music library (in-app import + select) ================= */
function MusicLibrary({ channelId, channels, refresh }: any) {
  const [tracks, setTracks] = useState<any[]>([]);
  const [moods, setMoods] = useState<string[]>([]);
  const [licenseNote, setLicenseNote] = useState('');
  const ch = channels?.find((c: any) => c.id === channelId) || channels?.[0];
  const load = useCallback(async () => {
    const r = await get('/api/music').catch(() => ({ tracks: [], generated_moods: [] }));
    setTracks(r.tracks || []); setMoods(r.generated_moods || []);
  }, []);
  useEffect(() => { load(); }, [load]);
  const upload = async (file: File) => {
    try {
      const buf = new Uint8Array(await file.arrayBuffer());
      let bin = '';
      for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
      await post('/api/music/upload', { name: file.name, data_b64: btoa(bin), license_note: licenseNote });
      toast(`Track added: ${file.name}`); load();
    } catch (e: any) { toast(e.message, 'err'); }
  };
  const setDefault = async (track: string | null) => {
    if (!ch) return;
    const brand = { ...(ch.brand_json || {}), music: track ? { mode: 'import', track } : { mode: 'auto' } };
    await patch(`/api/channels/${ch.id}`, { brand });
    toast(track ? `Default music: ${track}` : 'Music: automatic (rotate library / light bed)'); refresh();
  };
  return (
    <div className="panel form">
      <h2>Music library</h2>
      <p className="muted small">How music works: drop light background tracks here (e.g. from the YouTube Audio Library) and every video gets a different one, quietly under the narration. No tracks? An ultra-light generated bed is used instead — never a loud loop. Uploaded tracks stay yours: note the licence, we record provenance.</p>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button className="btn small primary" type="button" onClick={() => setDefault(null)}>Automatic: rotate my tracks / light bed</button>
      </div>
      <p className="muted small">Current channel music mode: <strong>{ch?.brand_json?.music?.mode || 'auto'}</strong>{ch?.brand_json?.music?.track ? ` · track: ${ch.brand_json.music.track}` : ''}</p>
      <label className="fl">License note for uploads<input value={licenseNote} onChange={e => setLicenseNote(e.target.value)} placeholder="e.g. YouTube Audio Library — title / my own recording" /></label>
      <label className="fl">Add your music<input type="file" accept="audio/*,.mp3,.wav,.ogg,.m4a,.flac" onChange={e => { const f = e.target.files?.[0]; if (f) upload(f); }} /></label>
      {tracks.length === 0 && <p className="muted small">No imported tracks yet — generated music is used by default.</p>}
      {tracks.map((t: any) => (
        <div className="job" key={t.name} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span><strong>{t.name}</strong> <span className="muted small">· {t.size_kb} KB{t.license_note ? ` · ${t.license_note}` : ''}</span></span>
          <button className="btn small" type="button" onClick={() => setDefault(t.name)}>Use as channel default</button>
        </div>
      ))}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <span className="muted small">Generated moods:</span>
        {moods.map(m => <span key={m} className="pill">{m}</span>)}
      </div>
    </div>
  );
}

/* ================= Settings ================= */
function Settings({ channels, channelId, features, setFeature, refresh, go, onRetry }: any) {
  const ch = channels.find((c: any) => c.id === channelId) || channels[0];
  const [ytStatus, setYtStatus] = useState('');
  const [saving, setSaving] = useState(false);
  const [orStatus, setOrStatus] = useState<any>(null);
  const [svc, setSvc] = useState<any>(null);
  useEffect(() => { get('/api/service').then(setSvc).catch(() => {}); }, []);
  const [orModels, setOrModels] = useState<any[]>([]);
  const loadOr = useCallback(async () => {
    setOrStatus(await get('/api/openrouter/status').catch(() => null));
  }, []);
  useEffect(() => { get('/api/youtube/status').then(s => setYtStatus(s.connected ? '✅ YouTube connected.' : 'Not connected — simulator/export mode active.')).catch(() => {}); loadOr(); }, [loadOr]);
  // Live connection detection: poll status while Settings is open; toast once on connect.
  const wasConnected = useRef(false);
  useEffect(() => {
    const iv = setInterval(async () => {
      try {
        const s = await get('/api/youtube/status');
        setYtStatus(s.connected ? '✅ YouTube connected.' : 'Not connected — simulator/export mode active.');
        if (s.connected && !wasConnected.current) { toast('✅ YouTube connected — uploads are live'); refresh(); }
        wasConnected.current = !!s.connected;
      } catch { /* keep last status */ }
    }, 3000);
    return () => clearInterval(iv);
  }, [refresh]);
  const theme = localStorage.getItem('studio-design') || localStorage.getItem('studio-theme') || 'midnight';
  void theme;
  return (
    <section>
      <h1>Settings</h1>
      <form className="panel form" key={ch?.id} onSubmit={async e => {
        e.preventDefault();
        const form = e.currentTarget as HTMLFormElement;
        const f = new FormData(form);
        setSaving(true);
        try {
          const prevBrand = ch?.brand_json || {};
          const brand = { ...prevBrand, visual_style: f.get('visual_style'), voice: f.get('voice'), palette: f.get('palette'), render_profile: f.get('render_profile'),
                   captions: { mode: f.get('caption_mode'), preset: f.get('caption_preset') },
                   music: { mood: f.get('music_mood'), mode: f.get('music_mood') === 'auto' ? 'auto' : (f.get('music_mood') === 'off' ? 'off' : 'generated') } };
          let target = ch;
          if (!target) {
            // No channel exists yet (fresh install / wizard skipped): create one instead of silently doing nothing.
            target = await post('/api/channels', { name: String(f.get('name') || 'My Channel'),
              niche: String(f.get('niche') || ''), language: String(f.get('language') || 'en') });
            localStorage.setItem('studio-channel', target.id);
          }
          await patch(`/api/channels/${target.id}`, { name: f.get('name'), niche: f.get('niche'), language: f.get('language'), brand });
          toast('✓ Channel saved');
          refresh();
        } catch (err: any) {
          toast('Could not save channel: ' + err.message, 'err');
        } finally {
          setSaving(false);
        }
      }}>
        <h2>Channel identity</h2>
        {!ch && <p className="small" style={{ color: 'var(--warn)' }}>No channel yet — fill this in and press Save channel; it will create your channel.</p>}
        <label className="fl">Channel name<input name="name" defaultValue={ch?.name || ''} /></label>
        <label className="fl">Niche<input name="niche" defaultValue={ch?.niche || ''} /></label>
        <label className="fl">Language<input name="language" defaultValue={ch?.language || 'en'} /></label>
        <label className="fl">Visual style bible<input name="visual_style" defaultValue={ch?.brand_json?.visual_style || ''} /></label>
        <label className="fl">Voice
          <VoiceSelect name="voice" defaultValue={ch?.brand_json?.voice || ''} /></label>
        <label className="fl">Palette<input name="palette" defaultValue={ch?.brand_json?.palette || ''} /></label>
        <label className="fl">Caption mode (channel default)
          <select name="caption_mode" defaultValue={ch?.brand_json?.captions?.mode || 'burned'}>
            <option value="burned">Burned-in</option><option value="soft">Soft track only</option><option value="both">Both</option><option value="off">Off</option>
          </select></label>
        <label className="fl">Caption style
          <select name="caption_preset" defaultValue={ch?.brand_json?.captions?.preset || 'classic'}>
            <option value="classic">Classic box</option><option value="pop">Bold pop</option><option value="minimal">Minimal outline</option><option value="lower_third">Lower-third</option><option value="karaoke">Karaoke (word-by-word)</option><option value="cinematic">Cinematic (letterbox)</option><option value="cinematic-2k">Cinema 2K (pill, minimal)</option>
          </select></label>
        <label className="fl">Render profile (channel default)
          <select name="render_profile" defaultValue={ch?.brand_json?.render_profile || 'cinematic-2k'}>
            <option value="cinematic-2k">Cinematic 2K — Ken Burns + crossfades + film grain</option>
            <option value="clean">Clean cuts — no motion effects</option>
          </select></label>
        <label className="fl">Music mood (channel default)
          <select name="music_mood" defaultValue={ch?.brand_json?.music?.mode === 'auto' || !ch?.brand_json?.music?.mode ? 'auto' : (ch?.brand_json?.music?.mood || 'calm')}>
            <option value="auto">Automatic — rotate my library / light bed</option>
            <option value="calm">Calm</option><option value="upbeat">Upbeat</option><option value="cinematic">Cinematic</option>
            <option value="corporate">Corporate</option><option value="lofi">Lo-fi</option><option value="dark">Dark / Tension</option><option value="inspirational">Inspirational</option><option value="off">No music</option>
          </select></label>
        <label className="fl check"><input type="checkbox" defaultChecked={!!ch?.locked}
          onChange={async e => { if (ch) { await patch(`/api/channels/${ch.id}`, { locked: e.target.checked }); toast(e.target.checked ? 'Niche locked' : 'Niche unlocked', 'info'); refresh(); } }} /> Lock niche (Autopilot rejects off-niche topics)</label>
        <button className="btn primary" type="submit" disabled={saving}><Save size={15} /> {saving ? 'Saving…' : 'Save channel'}</button>
      </form>

      <div className="panel form">
        <h2>Add channel</h2>
        <label className="fl">New channel name<input id="newChName" placeholder="Second channel" /></label>
        <label className="fl">New channel niche<input id="newChNiche" placeholder="cooking explained" /></label>
        <button className="btn" type="button" onClick={async () => {
          const ch2 = await post('/api/channels', { name: (document.getElementById('newChName') as HTMLInputElement).value || 'New channel', niche: (document.getElementById('newChNiche') as HTMLInputElement).value || '', language: 'en' });
          localStorage.setItem('studio-channel', ch2.id); toast('Channel added & selected'); refresh();
        }}>+ Add channel</button>
      </div>

      <div className="panel form">
        <h2>Design — pick your frontend</h2>
        <p className="muted small">Complete redesigns, not just colors. Click to apply instantly.</p>
        <DesignPicker />
        <label className="fl check"><input type="checkbox" checked={!!features.STRICT_FREE_MODE} onChange={e => setFeature('STRICT_FREE_MODE', e.target.checked ? '1' : '0')} /> STRICT_FREE_MODE — verified-free/local only</label>
        <label className="fl check"><input type="checkbox" checked={features.DEV_TOKEN_FILE === '1'} onChange={e => setFeature('DEV_TOKEN_FILE', e.target.checked ? '1' : '0')} /> Allow dev token file fallback (0600) if Keychain unavailable</label>
      </div>

      <div className="panel form">
        <h2>YouTube connection (optional)</h2>
        <p className="muted small">Google Cloud → enable YouTube Data API v3 + Analytics → Desktop OAuth client → paste here. Secret goes to Keychain, never the repo.</p>
        <label className="fl">Google Client ID<input id="ytClientId" placeholder="xxxx.apps.googleusercontent.com" /></label>
        <label className="fl">Google Client Secret<input id="ytClientSecret" type="password" placeholder="••••••••" /></label>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <button className="btn primary" type="button" onClick={async () => {
            try {
              const r = await post('/api/youtube/auth-url', { client_id: (document.getElementById('ytClientId') as HTMLInputElement).value || null, client_secret: (document.getElementById('ytClientSecret') as HTMLInputElement).value || null });
              window.open(r.auth_url, '_blank');
              toast('Google tab opened — approve there, it closes itself when done. Nothing to copy or paste.', 'info');
            } catch (e: any) { toast(e.message, 'err'); }
          }}>Connect YouTube</button>
        </div>
        <p className="muted small">Create the client as a <strong>Desktop app</strong> in Google Cloud with redirect URI <code>http://127.0.0.1:8765/oauth/callback</code> — Google sends the approval code straight back to YoVideo Maker. No codes to copy, ever.</p>
        <p className="muted small">{ytStatus}</p>
        <button className="btn small danger" type="button" onClick={async () => { await post('/api/youtube/disconnect'); toast('YouTube disconnected', 'info'); }}>Disconnect YouTube</button>
      </div>

      <div className="panel form">
        <h2>OpenRouter brain boost (optional)</h2>
        <p className="muted small">Paste a free-tier OpenRouter key — stored in your macOS Keychain, never in the repo — then pick a model. Local MLX stays the default brain; cloud boosts planning/scripts/prompts when enabled in Autopilot.</p>
        <label className="fl">API key<input id="orKey" type="password" placeholder="sk-or-…" autoComplete="off" /></label>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn primary" type="button" onClick={async () => {
            try {
              const key = (document.getElementById('orKey') as HTMLInputElement).value;
              await post('/api/openrouter/connect', { api_key: key });
              toast('OpenRouter connected'); loadOr();
              const ms = await get('/api/openrouter/free-models').catch(() => []);
              setOrModels(ms.filter((m: any) => (m.context_length || 0) >= 32768));
            } catch (e: any) { toast(e.message, 'err'); }
          }}>Connect key</button>
          <button className="btn" type="button" onClick={async () => {
            const ms = await get('/api/openrouter/free-models').catch(() => []);
            setOrModels(ms.filter((m: any) => (m.context_length || 0) >= 32768));
            toast(`${ms.length} free models in catalogue`);
          }}>Load free models</button>
        </div>
        {orModels.length > 0 && (
          <label className="fl">Brain model (free)
            <select defaultValue={orStatus?.model || ''} onChange={async e => { await post('/api/openrouter/model', { model_id: e.target.value }); toast('Brain model set: ' + e.target.value); }}>
              <option value="">Auto (best available free)</option>
              {orModels.map((m: any) => <option key={m.id} value={m.id}>{m.name || m.id} · {m.context_length ?? '?'} ctx</option>)}
            </select></label>
        )}
        <p className="muted small">{orStatus ? (orStatus.connected ? `✅ Connected (${orStatus.source})${orStatus.model ? ' · model: ' + orStatus.model : ''}` : 'Not connected — local brain only.') : ''}</p>
        <button className="btn small danger" type="button" onClick={async () => { await post('/api/openrouter/disconnect'); toast('OpenRouter disconnected', 'info'); loadOr(); }}>Disconnect OpenRouter</button>
      </div>

      <div className="panel form">
        <h2>Setup</h2>
        <p className="muted small">The wizard only appears on first run. Re-run it any time to redo channel, models, brand, or autonomy.</p>
        <button className="btn" type="button" onClick={() => go?.('wizard')}><Wand2 size={15} /> Run setup wizard again</button>
      </div>

      <div className="panel form">
        <h2>Background service — schedules that actually fire</h2>
        <p className="muted small">Schedules only run while YoVideo Maker is running. The macOS background service (launchd) starts it at login and restarts it automatically, so terminal-closed still means videos get made.</p>
        <p className="small">{svc ? (svc.launchd_loaded
          ? <>✅ Background service <strong>loaded</strong>{svc.running ? ' and running' : ''} — schedules are always-on.</>
          : <>⚠ Background service <strong>not installed</strong> — schedules die when you close the terminal / restart the Mac.</>) : 'Checking…'}</p>
        <p className="muted small">Run in Terminal: <code>./service.sh install</code> · status: <code>./service.sh status</code> · remove: <code>./service.sh uninstall</code></p>
      </div>

      <MusicLibrary channelId={channelId} channels={channels} refresh={refresh} />

      <details className="panel">
        <summary style={{ cursor: 'pointer', fontWeight: 700 }}>Advanced — research, analytics, models &amp; health (optional)</summary>
        <p className="muted small" style={{ marginTop: 10 }}>The studio handles all of this automatically in the background. Open only if you want to dig in.</p>
        <Research channelId={channelId} />
        <Analytics />
        <Strategy channelId={channelId} />
        <Models />
        <Health go={go} onRetry={onRetry} />
      </details>
    </section>
  );
}
