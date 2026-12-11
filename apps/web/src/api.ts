export async function api<T = any>(path: string, opts?: RequestInit): Promise<T> {
  const r = await fetch(path, { cache: 'no-store', ...opts });
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail || msg; } catch { /* plain text */ }
    throw new Error(String(msg).slice(0, 400));
  }
  return r.json();
}
export const get = <T = any>(p: string) => api<T>(p);
export const post = <T = any>(p: string, body?: any) =>
  api<T>(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) });
export const patch = <T = any>(p: string, body: any) =>
  api<T>(p, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export function toast(message: string, kind: 'ok' | 'err' | 'info' = 'ok') {
  window.dispatchEvent(new CustomEvent('studio-toast', { detail: { message, kind } }));
}

export function fmtDate(ts?: number | null): string {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString();
}
