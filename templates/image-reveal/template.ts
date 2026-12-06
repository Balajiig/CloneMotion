// image-reveal (split screen): image wipes open in the reference mover's direction; bar, headline, sub follow.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export function build(_config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  enter(tl, ctx.q('.ir-media') as HTMLElement, ctx.beat('image'), ctx);
  tl.fromTo(ctx.q('.ir-img') as HTMLElement, { scale: 1.12 }, { scale: 1, duration: ctx.beat('image').dur * 2, ease: 'power2.out' },
    ctx.beat('image').t);
  enter(tl, ctx.q('.ir-bar') as HTMLElement, ctx.beat('bar'), ctx, { reach: 0.25 });
  enter(tl, ctx.q('.ir-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const sub = ctx.q('.ir-sub');
  if (sub && ctx.copy.sub) enter(tl, sub, ctx.beat('sub'), ctx);
  return tl;
}
