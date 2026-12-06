// logo-reveal: accent ring draws around the brand logo, logo pops, tagline rises.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export function build(_config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  enter(tl, ctx.q('.lr-ring circle') as Element, ctx.beat('ring'), ctx);
  enter(tl, ctx.q('.lr-logo') as HTMLElement, ctx.beat('logo'), ctx);
  enter(tl, ctx.q('.lr-tagline') as HTMLElement, ctx.beat('tagline'), ctx);
  return tl;
}
