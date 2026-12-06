// kinetic-typography: headline words enter one after another (seeded tilt), sub line, accent dot travels.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter, splitWords, travel } from '../../engine/motion/src/motion.js';

export function build(_config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const words = splitWords(ctx.q('.kt-headline') as HTMLElement);
  const hb = ctx.beat('headline');
  const step = words.length > 1 ? Math.min(0.12, (hb.dur * 0.5) / (words.length - 1)) : 0;
  const wordDur = Math.max(0.05, hb.dur - step * (words.length - 1));
  words.forEach((w, i) => {
    const b = { ...hb, t: hb.t + i * step, dur: wordDur };
    enter(tl, w, b, ctx);
    tl.fromTo(w, { rotation: ctx.rng.range(-6, 6) }, { rotation: 0, duration: b.dur, ease: b.ease }, b.t);
  });
  const sub = ctx.q('.kt-sub');
  if (sub && ctx.copy.sub) enter(tl, sub, ctx.beat('sub'), ctx);
  travel(tl, ctx.q('.kt-dot') as HTMLElement, ctx.beat('accent'), ctx);
  return tl;
}
