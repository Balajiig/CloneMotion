// product-showcase: primary panel wipes in, the brand product slides in (reference mover timing), copy follows.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export function build(_config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  enter(tl, ctx.q('.ps-panel') as HTMLElement, ctx.beat('panel'), ctx);
  enter(tl, ctx.q('.ps-product') as HTMLElement, ctx.beat('product'), ctx);
  enter(tl, ctx.q('.ps-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const items = ctx.qa('.ps-bullets li:not([data-empty])');
  const b = ctx.beat('bullets');
  if (items.length) enter(tl, items, { ...b, dur: b.dur / Math.max(1, items.length * 0.6) }, ctx,
    { stagger: items.length > 1 ? (b.dur * 0.4) / (items.length - 1) : 0 });
  return tl;
}
