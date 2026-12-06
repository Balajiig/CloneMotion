// Scene page runtime. Reads window.__CM_CONFIG__, mounts one template, builds one paused GSAP timeline and
// exposes window.__cm = {ready, duration_ms, seek(tMs), snapshot()}. No wall-clock time, no unseeded randomness:
// a frame is a pure function of (config, tMs).
import { mulberry32 } from './prng.js';
import type { Aspect, Beat, Ctx, Params, SceneConfig, SceneModule, TemplateMeta } from './types.js';

interface FontSpec { family: string; files?: string[]; weights?: number[]; fallbacks: string[] }
interface PageConfig {
  aspect: Aspect;
  scene: SceneConfig & { template: string; copy: Record<string, string> };
  brand: { fonts: Record<string, FontSpec> };
  base?: { brand?: string; templates?: string; dist?: string };
}
interface CmApi {
  ready: boolean; error?: string; duration_ms?: number; template?: string;
  seek?: (tMs: number) => void; snapshot?: () => string;
}
declare global { interface Window { __CM_CONFIG__?: PageConfig; __cm: CmApi } }

export const SIZES: Record<Aspect, [number, number]> = { '16:9': [1920, 1080], '9:16': [1080, 1920], '1:1': [1080, 1080] };
const GENERIC = new Set(['serif', 'sans-serif', 'monospace', 'cursive', 'fantasy', 'system-ui']);
const SNAP_PROPS = ['transform', 'opacity', 'clip-path', 'visibility', 'color', 'background-color', 'width', 'height',
  'left', 'top', 'stroke-dashoffset', 'font-family', 'font-size'];

window.__cm = { ready: false };

function stack(f: FontSpec): string {
  return [f.family, ...f.fallbacks].map(n => (GENERIC.has(n) ? n : `"${n.replace(/"/g, '')}"`)).join(', ');
}

function fontFaces(fonts: Record<string, FontSpec>, base: string): string {
  const out: string[] = [];
  for (const f of Object.values(fonts)) {
    for (const file of f.files ?? []) {
      const weight = /bold|700/i.test(file) ? 700 : (f.weights?.[0] ?? 400);
      out.push(`@font-face{font-family:"${f.family}";src:url("${base}${file}");font-weight:${weight};font-display:block}`);
    }
  }
  return out.join('\n');
}

function loadCss(href: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    link.onload = () => resolve();
    link.onerror = () => reject(new Error(`css not found: ${href}`));
    document.head.appendChild(link);
  });
}

function lum(hex: string): number {
  const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(v => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}

/** WCAG contrast ratio of two #rrggbb colours. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function easeName(e: string): string {
  return e === 'linear' ? 'none' : e;
}

function resolveBeat(name: string, meta: TemplateMeta, params: Params, durMs: number): Beat {
  const d = meta.beats[name];
  const p = params.beats[name];
  if (!d && !p) throw new Error(`template ${meta.id} has no beat '${name}'`);
  const ms = (x: number) => Math.max(0, Math.min(x, durMs)) / 1000;
  if (p) {
    return { type: p.type, t: ms(p.t_ms), dur: ms(p.dur_ms), ease: easeName(p.ease), dir: p.dir ?? d?.dir ?? 'none',
             path: p.path ?? d?.path };
  }
  return { type: d.type, t: ms(d.t * durMs), dur: ms(d.dur * durMs), ease: easeName(d.ease), dir: d.dir ?? 'none', path: d.path };
}

/** Shrink copy inside bounded [data-fit] boxes in fixed steps until it fits (layout is deterministic, so is this). */
function fitText(root: HTMLElement): void {
  for (const box of Array.from(root.querySelectorAll<HTMLElement>('[data-fit]'))) {
    let k = 1;
    box.style.setProperty('--cm-fit', '1');
    while (k > 0.55 && (box.scrollHeight > box.clientHeight + 1 || box.scrollWidth > box.clientWidth + 1)) {
      k = Math.round(k * 920) / 1000;
      box.style.setProperty('--cm-fit', String(k));
    }
  }
}

function snapshot(stage: HTMLElement): string {
  const els = [stage, ...Array.from(stage.querySelectorAll<HTMLElement>('*'))];
  return JSON.stringify(els.map(el => {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return [el.tagName, el.className && typeof el.className === 'string' ? el.className : '',
      ...SNAP_PROPS.map(p => cs.getPropertyValue(p)), r.x.toFixed(2), r.y.toFixed(2), r.width.toFixed(2), r.height.toFixed(2)];
  }));
}

async function boot(): Promise<void> {
  const cfg = window.__CM_CONFIG__;
  if (!cfg) throw new Error('window.__CM_CONFIG__ missing');
  const base = { brand: '/brand/', templates: '/templates/', dist: '/dist/', ...(cfg.base ?? {}) };
  const { scene, aspect } = cfg;
  const [w, h] = SIZES[aspect];
  const p = scene.params;
  const stage = document.getElementById('cm-stage') as HTMLElement;
  stage.dataset.aspect = aspect;
  stage.style.width = `${w}px`;
  stage.style.height = `${h}px`;
  const vars: Record<string, string> = {
    '--cm-bg': p.colors.bg, '--cm-text': p.colors.text, '--cm-primary': p.colors.primary, '--cm-accent': p.colors.accent,
    '--cm-on-accent': contrast(p.colors.text, p.colors.accent) >= contrast(p.colors.bg, p.colors.accent)
      ? p.colors.text : p.colors.bg,
    '--cm-align': p.layout?.align ?? 'center', '--cm-y': String(p.layout?.y ?? 0.5),
  };
  for (const [role, key] of Object.entries({ headline: 'heading', body: 'body', cta: 'heading', ...p.fonts })) {
    const f = cfg.brand.fonts[key] ?? cfg.brand.fonts.body;
    if (f) vars[`--cm-font-${role}`] = stack(f);
  }
  for (const [k, v] of Object.entries(vars)) stage.style.setProperty(k, v);
  const faces = document.createElement('style');
  faces.textContent = fontFaces(cfg.brand.fonts, base.brand);
  document.head.appendChild(faces);

  const tdir = `${base.templates}${scene.template}/`;
  const [meta, html] = await Promise.all([
    fetch(`${tdir}template.json`).then(r => { if (!r.ok) throw new Error(`unknown template ${scene.template}`); return r.json(); }),
    fetch(`${tdir}template.html`).then(r => r.text()),
    loadCss(`${tdir}template.css`),
  ]) as [TemplateMeta, string, void];
  const root = document.createElement('div');
  root.className = 'cm-scene';
  root.dataset.template = scene.template;
  root.innerHTML = html;
  stage.appendChild(root);

  for (const el of Array.from(root.querySelectorAll<HTMLElement>('[data-slot]'))) {
    const text = scene.copy[el.dataset.slot as string] ?? '';
    el.textContent = text;
    if (!text) el.dataset.empty = '';
  }
  const imgs: HTMLImageElement[] = [];
  for (const img of Array.from(root.querySelectorAll<HTMLImageElement>('img[data-asset]'))) {
    const rel = p.assets?.[img.dataset.asset as 'logo' | 'product' | 'image'];
    if (rel) { img.src = `${base.brand}${rel}`; imgs.push(img); } else img.dataset.empty = '';
  }
  await document.fonts.ready;
  await Promise.all(imgs.map(i => i.decode()));
  fitText(root);

  const mod = await import(`${base.dist}templates/${scene.template}/template.js`) as SceneModule;
  const ctx: Ctx = {
    root, w, h, aspect, meta, copy: scene.copy, rng: mulberry32(p.seed),
    beat: (name: string) => resolveBeat(name, meta, p, scene.duration_ms),
    q: (sel: string) => root.querySelector<HTMLElement>(sel),
    qa: (sel: string) => Array.from(root.querySelectorAll<HTMLElement>(sel)),
  };
  const tl = mod.build({ id: scene.id, duration_ms: scene.duration_ms, params: p }, gsap.timeline({ paused: true }), ctx);
  const dur = scene.duration_ms / 1000;
  if (tl.duration() < dur) tl.set({}, {}, dur);
  tl.seek(tl.duration(), true).seek(0, true);   // render every tween once so t=0 is the true start state
  window.__cm = {
    ready: true, duration_ms: scene.duration_ms, template: scene.template,
    seek: (tMs: number) => { tl.seek(Math.max(0, Math.min(tMs, scene.duration_ms)) / 1000, true); },
    snapshot: () => snapshot(stage),
  };
}

boot().catch((e: unknown) => {
  window.__cm = { ready: false, error: e instanceof Error ? e.message : String(e) };
});
