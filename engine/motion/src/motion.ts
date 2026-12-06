// Component library: reusable, deterministic tween recipes. Every tween is fromTo on the shared paused
// timeline at an absolute position, so seek(t) gives the same state whatever was seeked before.
// Rule: the first tween of a property on an element renders immediately (sets the start state); any later
// tween of the same property uses immediateRender: false.
import type { Beat, Ctx, Dir } from './types.js';

type Tl = gsap.core.Timeline;
type El = Element | Element[];

/** Unit vector of a motion direction (screen coordinates, y down). */
export function dirVec(dir: Dir): [number, number] {
  return dir === 'left' ? [-1, 0] : dir === 'right' ? [1, 0] : dir === 'up' ? [0, -1] : dir === 'down' ? [0, 1] : [0, 0];
}

const WIPE_FROM: Record<string, string> = {
  right: 'inset(0% 100% 0% 0%)', left: 'inset(0% 0% 0% 100%)', down: 'inset(0% 0% 100% 0%)', up: 'inset(100% 0% 0% 0%)',
};

/** Distance (px, along the motion direction) that puts `el` just outside the stage before it slides in. */
function offscreen(el: El, dx: number, dy: number, ctx: Ctx): [number, number] {
  const els = Array.isArray(el) ? el : [el];
  const st = ctx.root.getBoundingClientRect();
  let need = 0;
  for (const e of els) {
    const r = e.getBoundingClientRect();
    const d = dx > 0 ? r.right - st.left : dx < 0 ? st.right - r.left : dy > 0 ? r.bottom - st.top : st.bottom - r.top;
    need = Math.max(need, d);
  }
  const m = need + 0.02 * Math.max(ctx.w, ctx.h);
  return [dx * m, dy * m];
}

/** Entry of `el` according to a beat. `reach` scales slide/move distance (fraction of the stage). */
export function enter(tl: Tl, el: El, b: Beat, ctx: Ctx, opts: { reach?: number; stagger?: number } = {}): void {
  const to = { duration: b.dur, ease: b.ease, stagger: opts.stagger ?? 0 };
  const [vx, vy] = dirVec(b.dir);
  switch (b.type) {
    case 'none':
      tl.set(el, { opacity: 1 }, 0);
      return;
    case 'fade':
      tl.fromTo(el, { opacity: 0 }, { opacity: 1, ...to }, b.t);
      return;
    case 'slide':
    case 'move': {
      const [dx, dy] = vx || vy ? [vx, vy] : [0, -1];
      // slide without an explicit reach starts fully outside the frame; otherwise offset by reach and fade in
      const off = b.type === 'slide' && opts.reach === undefined ? offscreen(el, dx, dy, ctx)
        : [dx * (opts.reach ?? 0.08) * ctx.w, dy * (opts.reach ?? 0.08) * ctx.h];
      const fadeIn = b.type === 'move' || opts.reach !== undefined;
      tl.fromTo(el, { x: -off[0], y: -off[1], opacity: fadeIn ? 0 : 1 }, { x: 0, y: 0, opacity: 1, ...to }, b.t);
      return;
    }
    case 'scale':
      tl.fromTo(el, { scale: b.dir === 'out' ? 1.35 : 0.6, opacity: 0 }, { scale: 1, opacity: 1, ...to }, b.t);
      return;
    case 'pop':
      tl.fromTo(el, { scale: 0, opacity: 1 }, { scale: 1, opacity: 1, ...to }, b.t);
      return;
    case 'wipe':
      tl.fromTo(el, { clipPath: WIPE_FROM[b.dir] ?? WIPE_FROM.right, opacity: 1 },
        { clipPath: 'inset(0% 0% 0% 0%)', opacity: 1, ...to }, b.t);
      return;
    case 'draw':
      tl.fromTo(el, { strokeDashoffset: 100, opacity: 1 }, { strokeDashoffset: 0, opacity: 1, ...to }, b.t);
      return;
  }
}

/** Travel along a beat's normalised path (start/end centres). Places `el` at the start first. */
export function travel(tl: Tl, el: HTMLElement, b: Beat, ctx: Ctx): void {
  const [[x0, y0], [x1, y1]] = b.path ?? [[0.2, 0.8], [0.8, 0.8]];
  el.style.left = `${x0 * 100}%`;
  el.style.top = `${y0 * 100}%`;
  tl.fromTo(el, { x: 0, y: 0, xPercent: -50, yPercent: -50, opacity: 1 },
    { x: (x1 - x0) * ctx.w, y: (y1 - y0) * ctx.h, xPercent: -50, yPercent: -50, opacity: 1, duration: b.dur, ease: b.ease }, b.t);
}

/** Split an element's text into word spans (inline-block) for per-word animation. */
export function splitWords(el: HTMLElement): HTMLElement[] {
  const words = (el.textContent ?? '').split(/\s+/).filter(Boolean);
  el.textContent = '';
  return words.map((w, i) => {
    const s = document.createElement('span');
    s.className = 'cm-word';
    s.textContent = w;
    el.appendChild(s);
    if (i < words.length - 1) el.appendChild(document.createTextNode(' '));
    return s;
  });
}

/** Finite yoyo pulse from `t` until `end` (seconds); finite repeats keep seek() exact. */
export function pulse(tl: Tl, el: El, t: number, end: number, period = 0.9, scale = 1.05): void {
  const half = period / 2;
  for (let s = t; s + period <= end; s += period) {
    // immediateRender false: later tweens must not overwrite the entry's start state at build time
    tl.fromTo(el, { scale: 1 }, { scale, duration: half, ease: 'sine.inOut', immediateRender: false }, s);
    tl.fromTo(el, { scale }, { scale: 1, duration: half, ease: 'sine.inOut', immediateRender: false }, s + half);
  }
}

/** Finite float on y from `t` until `end` (seconds): 0 -> +amp, then alternating half swings between +amp and
 *  -amp (sine.inOut). Each swing is a separate fromTo, so seek(t) lands on the same pose from any direction. */
export function drift(tl: Tl, el: Element, t: number, end: number, amp: number, period: number): void {
  const half = period / 2;
  if (t + half / 2 > end) return;
  tl.fromTo(el, { y: 0 }, { y: amp, duration: half / 2, ease: 'sine.out', immediateRender: false }, t);
  let s = t + half / 2;
  for (let sign = -1; s + half <= end; s += half, sign = -sign) {
    tl.fromTo(el, { y: -sign * amp }, { y: sign * amp, duration: half, ease: 'sine.inOut', immediateRender: false }, s);
  }
}

/** Incoming-scene transition over the previous scene's layer (rendered inside the incoming scene's clip).
 *  `dir` is the motion direction of the incoming content (none -> left). The under layer hides at the end. */
export function transitionIn(tl: Tl, main: HTMLElement, under: HTMLElement,
                             tr: { type: string; dur_ms: number; ease: string; dir?: Dir }, w: number, h: number): void {
  const d = Math.max(tr.dur_ms, 1) / 1000;
  const dir: Dir = !tr.dir || tr.dir === 'none' ? 'left' : tr.dir;
  const [vx, vy] = dirVec(dir === 'in' || dir === 'out' ? 'left' : dir);
  const to = { duration: d, ease: tr.ease };
  switch (tr.type) {
    case 'fade':
      tl.fromTo(main, { opacity: 0 }, { opacity: 1, ...to }, 0);
      break;
    case 'wipe':
      tl.fromTo(main, { clipPath: WIPE_FROM[dir] ?? WIPE_FROM.left }, { clipPath: 'inset(0% 0% 0% 0%)', ...to }, 0);
      break;
    case 'slide':
      tl.fromTo(main, { x: -vx * w, y: -vy * h }, { x: 0, y: 0, ...to }, 0);
      break;
    case 'push':
      tl.fromTo(main, { x: -vx * w, y: -vy * h }, { x: 0, y: 0, ...to }, 0);
      tl.fromTo(under, { x: 0, y: 0 }, { x: vx * w, y: vy * h, ...to }, 0);
      break;
    case 'zoom':
      tl.fromTo(main, { scale: tr.dir === 'out' ? 0.85 : 1.2, opacity: 0 }, { scale: 1, opacity: 1, ...to }, 0);
      break;
    case 'mask':
      tl.fromTo(main, { clipPath: 'circle(0% at 50% 50%)' }, { clipPath: 'circle(75% at 50% 50%)', ...to }, 0);
      tl.set(main, { clipPath: 'none' }, d);
      break;
  }
  tl.fromTo(under, { visibility: 'visible' }, { visibility: 'hidden', duration: 0, immediateRender: false }, d);
}
