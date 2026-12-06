// shape-animation: brand-colour shapes pop in one after another with a seeded spin, a ring draws around the circle,
// then the copy. Shapes keep a slow seeded rotation through the hold.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export function build(config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const end = config.duration_ms / 1000;
  const shapes = ctx.qa('.sa-shape');
  const sb = ctx.beat('shapes');
  const step = shapes.length > 1 ? Math.min(0.15, (sb.dur * 0.5) / (shapes.length - 1)) : 0;
  const dur = Math.max(0.05, sb.dur - step * (shapes.length - 1));
  shapes.forEach((el, i) => {
    const b = { ...sb, t: sb.t + i * step, dur };
    enter(tl, el, b, ctx);
    tl.fromTo(el, { rotation: ctx.rng.range(-120, 120) }, { rotation: 0, duration: b.dur, ease: b.ease }, b.t);
    const settle = b.t + b.dur;
    if (end > settle + 0.1) {
      tl.fromTo(el, { rotation: 0 }, { rotation: ctx.rng.range(-12, 12), duration: end - settle, ease: 'none',
        immediateRender: false }, settle);
    }
  });
  enter(tl, ctx.q('.sa-ring circle') as Element, ctx.beat('ring'), ctx);
  enter(tl, ctx.q('.sa-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const sub = ctx.q('.sa-sub');
  if (sub && ctx.copy.sub) enter(tl, sub, ctx.beat('sub'), ctx);
  return tl;
}
