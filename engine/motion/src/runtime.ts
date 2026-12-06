// Scene page runtime. Reads window.__CM_CONFIG__, mounts the scene (and optionally the previous scene as an
// "under" layer for an in-page transition), builds paused GSAP timelines and exposes
// window.__cm = {ready, duration_ms, seek(tMs), snapshot()}. No wall-clock time, no unseeded randomness:
// a frame is a pure function of (config, tMs).
import { mulberry32 } from './prng.js';
import { transitionIn } from './motion.js';
import type { Aspect, Beat, Ctx, Dir, Params, SceneConfig, SceneModule, TemplateMeta } from './types.js';

interface FontSpec { family: string; files?: string[]; weights?: number[]; fallbacks: string[] }
interface SceneSpec extends SceneConfig { template: string; copy: Record<string, string> }
export interface Transition { type: string; dur_ms: number; ease?: string; dir?: Dir }
interface PageConfig {
  aspect: Aspect;
  scene: SceneSpec;
  brand: { fonts: Record<string, FontSpec> };
  base?: { brand?: string; templates?: string; dist?: string };
  /** previous scene, seeked to offset_ms + t while the transition runs */
  under?: { scene: SceneSpec; offset_ms: number };
  transition?: Transition;
  /** output pixels / layout pixels (preview); layout itself never changes */
  scale?: [number, number];
  /** generated (file://) pages: template markup + meta inline, font files as URLs (data:) */
  inline?: { templates: Record<string, { meta: TemplateMeta; html: string }>; fonts?: Record<string, string> };
}
interface CmApi {
  ready: boolean; error?: string; duration_ms?: number; template?: string;
  seek?: (tMs: number) => void; snapshot?: () => string;
}
declare global {
  interface Window {
    __CM_CONFIG__?: PageConfig; __cm: CmApi; __CM_TEMPLATES__?: Record<string, SceneModule>; __CM_SCALE__?: [number, number];
  }
}

export const SIZES: Record<Aspect, [number, number]> = { '16:9': [1920, 1080], '9:16': [1080, 1920], '1:1': [1080, 1080] };
export const IN_PAGE = new Set(['fade', 'wipe', 'slide', 'push', 'zoom', 'mask']);
const GENERIC = new Set(['serif', 'sans-serif', 'monospace', 'cursive', 'fantasy', 'system-ui']);
const SNAP_PROPS = ['transform', 'opacity', 'clip-path', 'visibility', 'color', 'background-color', 'width', 'height',
  'left', 'top', 'stroke-dashoffset', 'font-family', 'font-size'];

window.__cm = { ready: false };

function stack(f: FontSpec): string {
  return [f.family, ...f.fallbacks].map(n => (GENERIC.has(n) ? n : `"${n.replace(/"/g, '')}"`)).join(', ');
}

function fontFaces(fonts: Record<string, FontSpec>, url: (file: string) => string): string {
  const out: string[] = [];
  for (const f of Object.values(fonts)) {
    for (const file of f.files ?? []) {
      const weight = /bold|700/i.test(file) ? 700 : (f.weights?.[0] ?? 400);
      out.push(`@font-face{font-family:"${f.family}";src:url("${url(file)}");font-weight:${weight};font-display:block}`);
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

export function easeName(e: string | undefined, fallback = 'power2.inOut'): string {
  return !e ? fallback : e === 'linear' ? 'none' : e;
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

interface Mounted { layer: HTMLElement; root: HTMLElement; meta: TemplateMeta; imgs: HTMLImageElement[]; spec: SceneSpec }

async function mount(cfg: PageConfig, spec: SceneSpec, stage: HTMLElement, base: Required<NonNullable<PageConfig['base']>>,
                     loaded: Set<string>): Promise<Mounted> {
  const p = spec.params;
  const layer = document.createElement('div');
  layer.className = 'cm-layer';
  layer.dataset.scene = spec.id;
  const vars: Record<string, string> = {
    '--cm-bg': p.colors.bg, '--cm-text': p.colors.text, '--cm-primary': p.colors.primary, '--cm-accent': p.colors.accent,
    '--cm-on-accent': contrast(p.colors.text, p.colors.accent) >= contrast(p.colors.bg, p.colors.accent)
      ? p.colors.text : p.colors.bg,
    '--cm-on-primary': contrast(p.colors.text, p.colors.primary) >= contrast(p.colors.bg, p.colors.primary)
      ? p.colors.text : p.colors.bg,
    '--cm-align': p.layout?.align ?? 'center', '--cm-y': String(p.layout?.y ?? 0.5),
  };
  for (const [role, key] of Object.entries({ headline: 'heading', body: 'body', cta: 'heading', ...p.fonts })) {
    const f = cfg.brand.fonts[key] ?? cfg.brand.fonts.body;
    if (f) vars[`--cm-font-${role}`] = stack(f);
  }
  for (const [k, v] of Object.entries(vars)) layer.style.setProperty(k, v);

  let meta: TemplateMeta;
  let html: string;
  const inl = cfg.inline?.templates[spec.template];
  if (inl) {
    ({ meta, html } = inl);
  } else {
    const tdir = `${base.templates}${spec.template}/`;
    [meta, html] = await Promise.all([
      fetch(`${tdir}template.json`).then(r => { if (!r.ok) throw new Error(`unknown template ${spec.template}`); return r.json(); }),
      fetch(`${tdir}template.html`).then(r => r.text()),
      loaded.has(spec.template) ? Promise.resolve() : loadCss(`${tdir}template.css`),
    ]) as [TemplateMeta, string, void];
    loaded.add(spec.template);
  }
  const root = document.createElement('div');
  root.className = 'cm-scene';
  root.dataset.template = spec.template;
  root.innerHTML = html;
  layer.appendChild(root);
  stage.appendChild(layer);
  for (const el of Array.from(root.querySelectorAll<HTMLElement>('[data-slot]'))) {
    const text = spec.copy[el.dataset.slot as string] ?? '';
    el.textContent = text;
    if (!text) el.dataset.empty = '';
  }
  const imgs: HTMLImageElement[] = [];
  for (const img of Array.from(root.querySelectorAll<HTMLImageElement>('img[data-asset]'))) {
    const rel = p.assets?.[img.dataset.asset as 'logo' | 'product' | 'image'];
    if (rel) { img.src = `${base.brand}${rel}`; imgs.push(img); } else img.dataset.empty = '';
  }
  return { layer, root, meta, imgs, spec };
}

// Returns {tl}, never the timeline itself: GSAP timelines are thenables that resolve on completion, so
// awaiting a paused one would hang forever.
async function timeline(m: Mounted, cfg: PageConfig, base: Required<NonNullable<PageConfig['base']>>): Promise<{ tl: gsap.core.Timeline }> {
  const [w, h] = SIZES[cfg.aspect];
  const mod = window.__CM_TEMPLATES__?.[m.spec.template]
    ?? await import(`${base.dist}templates/${m.spec.template}/template.js`) as SceneModule;
  const p = m.spec.params;
  const ctx: Ctx = {
    root: m.root, w, h, aspect: cfg.aspect, meta: m.meta, copy: m.spec.copy, rng: mulberry32(p.seed),
    beat: (name: string) => resolveBeat(name, m.meta, p, m.spec.duration_ms),
    q: (sel: string) => m.root.querySelector<HTMLElement>(sel),
    qa: (sel: string) => Array.from(m.root.querySelectorAll<HTMLElement>(sel)),
  };
  const tl = mod.build({ id: m.spec.id, duration_ms: m.spec.duration_ms, params: p }, gsap.timeline({ paused: true }), ctx);
  const dur = m.spec.duration_ms / 1000;
  if (p.ambient) {   // slow linear drift of the whole scene so long holds never freeze (root is never tweened by templates)
    tl.fromTo(m.root, { scale: 1 }, { scale: 1 + p.ambient, duration: dur, ease: 'none' }, 0);
  }
  if (tl.duration() < dur) tl.set({}, {}, dur);
  tl.seek(tl.duration(), true).seek(0, true);   // render every tween once so t=0 is the true start state
  return { tl };
}

async function boot(): Promise<void> {
  const cfg = window.__CM_CONFIG__;
  if (!cfg) throw new Error('window.__CM_CONFIG__ missing');
  const base = { brand: '/brand/', templates: '/templates/', dist: '/dist/', ...(cfg.base ?? {}) };
  gsap.config({ force3D: false });   // 2D transforms only: no compositor layer promotion -> stable raster
  const [w, h] = SIZES[cfg.aspect];
  const stage = document.getElementById('cm-stage') as HTMLElement;
  stage.dataset.aspect = cfg.aspect;
  stage.style.width = `${w}px`;
  stage.style.height = `${h}px`;
  const scale = window.__CM_SCALE__ ?? cfg.scale;   // the renderer injects __CM_SCALE__ for previews
  if (scale) {
    stage.style.transformOrigin = '0 0';
    stage.style.transform = `scale(${scale[0]}, ${scale[1]})`;
  }
  const faces = document.createElement('style');
  faces.textContent = fontFaces(cfg.brand.fonts, f => cfg.inline?.fonts?.[f] ?? `${base.brand}${f}`);
  document.head.appendChild(faces);

  const loaded = new Set<string>();
  const tr = cfg.under && cfg.transition && IN_PAGE.has(cfg.transition.type) ? cfg.transition : null;
  const under = tr && cfg.under ? await mount(cfg, cfg.under.scene, stage, base, loaded) : null;
  const main = await mount(cfg, cfg.scene, stage, base, loaded);
  await document.fonts.ready;
  await Promise.all([...main.imgs, ...(under?.imgs ?? [])].map(i => i.decode()));
  fitText(main.root);
  if (under) fitText(under.root);
  const { tl } = await timeline(main, cfg, base);
  const utl = under ? (await timeline(under, cfg, base)).tl : null;
  const ttl = gsap.timeline({ paused: true });
  if (under && tr) transitionIn(ttl, main.layer, under.layer, { ...tr, ease: easeName(tr.ease) }, w, h);
  ttl.seek(ttl.duration(), true).seek(0, true);
  const durMs = cfg.scene.duration_ms;
  const underMs = cfg.under?.scene.duration_ms ?? 0;
  const off = cfg.under?.offset_ms ?? 0;
  window.__cm = {
    ready: true, duration_ms: durMs, template: cfg.scene.template,
    seek: (tMs: number) => {
      const t = Math.max(0, Math.min(tMs, durMs));
      tl.seek(t / 1000, true);
      if (utl) utl.seek(Math.min(off + t, underMs) / 1000, true);
      ttl.seek(t / 1000, true);
    },
    snapshot: () => snapshot(stage),
  };
}

boot().catch((e: unknown) => {
  window.__cm = { ready: false, error: e instanceof Error ? e.message : String(e) };
});
