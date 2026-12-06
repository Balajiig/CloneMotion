// call-to-action: logo scales in, closing headline rises, CTA button pops then pulses (finite) to the end.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter, pulse } from '../../engine/motion/src/motion.js';

export function build(config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const logo = ctx.q('.cta-logo');
  if (logo && config.params.assets?.logo) enter(tl, logo, ctx.beat('logo'), ctx);
  enter(tl, ctx.q('.cta-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const btn = ctx.q('.cta-button') as HTMLElement;
  const b = ctx.beat('button');
  enter(tl, btn, b, ctx);
  pulse(tl, btn, b.t + b.dur + 0.15, config.duration_ms / 1000);
  return tl;
}
