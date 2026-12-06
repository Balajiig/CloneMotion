// floating-elements: a seeded ring of brand shapes around the copy pops in (staggered), then everything floats with
// finite sine swings until the end. Optional brand product (on a primary disc) scales in at the centre.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { drift, enter } from '../../engine/motion/src/motion.js';

const KINDS = ['dot', 'ring', 'pill', 'tile', 'spark', 'ring', 'dot', 'pill'];

export function build(config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const end = config.duration_ms / 1000;
  const field = ctx.q('.fe-field') as HTMLElement;
  const pad = 0.015 * Math.max(ctx.w, ctx.h);
  const copy = ctx.qa('.fe-media, .fe-headline, .fe-sub:not([data-empty])').map(e => e.getBoundingClientRect());
  const hits = (r: DOMRect) => copy.some(c => r.left < c.right + pad && r.right > c.left - pad
    && r.top < c.bottom + pad && r.bottom > c.top - pad);
  const items = KINDS.map((kind, i) => {
    const el = document.createElement('span');
    el.className = `fe-item ${kind}`;
    const size = kind === 'spark' ? ctx.rng.range(2, 3.2) : ctx.rng.range(5, 11);
    el.style.width = `${kind === 'pill' ? size * 2.2 : size}cqmin`;
    el.style.height = `${size}cqmin`;
    // around an ellipse that keeps the centre (copy) clear; seeded jitter in angle and radius
    const a = (i / KINDS.length) * Math.PI * 2 + ctx.rng.range(-0.25, 0.25);
    const rx = ctx.rng.range(0.38, 0.44), ry = ctx.rng.range(0.36, 0.43);
    field.appendChild(el);
    // push outward along the angle until clear of the copy (layout is final here, so this is deterministic)
    for (let k = 0; k < 12; k++) {
      const f = 1 + 0.05 * k;
      el.style.left = `${Math.min(94, Math.max(2, (0.5 + rx * f * Math.cos(a)) * 100))}%`;
      el.style.top = `${Math.min(94, Math.max(3, (0.5 + ry * f * Math.sin(a)) * 100))}%`;
      if (!hits(el.getBoundingClientRect())) return el;
    }
    el.remove();                                          // no clear spot: drop it rather than cover the copy
    return null;
  }).filter((el): el is HTMLSpanElement => el !== null);
  const ib = ctx.beat('items');
  const step = items.length > 1 ? Math.min(0.08, (ib.dur * 0.5) / (items.length - 1)) : 0;
  const dur = Math.max(0.05, ib.dur - step * (items.length - 1));
  items.forEach((el, i) => {
    const b = { ...ib, t: ib.t + i * step, dur };
    enter(tl, el, b, ctx);
    drift(tl, el, b.t + b.dur, end, ctx.rng.range(0.008, 0.02) * ctx.h, ctx.rng.range(2.2, 3.6));
  });
  const product = ctx.q('.fe-media');
  if (product && config.params.assets?.product) {
    const pb = ctx.beat('product');
    enter(tl, product, pb, ctx);
    drift(tl, product, pb.t + pb.dur, end, 0.008 * ctx.h, 3.2);
  }
  enter(tl, ctx.q('.fe-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const sub = ctx.q('.fe-sub');
  if (sub && ctx.copy.sub) enter(tl, sub, ctx.beat('sub'), ctx);
  return tl;
}
