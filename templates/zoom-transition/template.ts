// zoom-transition: a "zoom through" scene. The accent ring scales past the camera and fades, a primary portal grows
// from the centre until it covers the frame, then the copy zooms in (from larger) on the new colour.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export function build(_config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const rb = ctx.beat('ring'), pb = ctx.beat('portal');
  const base = 0.1 * Math.min(ctx.w, ctx.h);                          // portal diameter in px (10cqmin)
  const cover = (Math.hypot(ctx.w, ctx.h) / base) * 1.04;
  tl.fromTo(ctx.q('.zt-ring') as Element, { scale: 1, opacity: 1 }, { scale: 9, opacity: 0, duration: rb.dur, ease: rb.ease }, rb.t);
  tl.fromTo(ctx.q('.zt-portal') as Element, { scale: 0.5 }, { scale: cover, duration: pb.dur, ease: pb.ease }, pb.t);
  enter(tl, ctx.q('.zt-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const sub = ctx.q('.zt-sub');
  if (sub && ctx.copy.sub) enter(tl, sub, ctx.beat('sub'), ctx);
  return tl;
}
