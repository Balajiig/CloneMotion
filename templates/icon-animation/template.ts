// icon-animation: headline rises, then up to three badges draw (staggered), their line icons draw inside, labels
// follow. Icons are a small built-in set of original geometric glyphs chosen by params.icons.
import type { Ctx, SceneConfig } from '../../engine/motion/src/types.js';
import { enter } from '../../engine/motion/src/motion.js';

export const ICONS: Record<string, string> = {
  check: 'M15 25 L21 31 L33 17',
  leaf: 'M15 33 C15 21 23 15 34 14 C34 26 27 33 15 33 Z M15 33 L26 22',
  drop: 'M24 13 C28 19 32 23 32 28 A8 8 0 0 1 16 28 C16 23 20 19 24 13 Z',
  bolt: 'M26 12 L16 26 L23 26 L21 36 L32 21 L25 21 Z',
  star: 'M24 13 L27.2 20.6 L35.4 21.3 L29.2 26.7 L31.1 34.7 L24 30.5 L16.9 34.7 L18.8 26.7 L12.6 21.3 L20.8 20.6 Z',
  heart: 'M24 34 C14 27 13 21 16.5 17.5 C19.5 14.5 23 16 24 19 C25 16 28.5 14.5 31.5 17.5 C35 21 34 27 24 34 Z',
  clock: 'M24 14 A10 10 0 1 1 23.99 14 Z M24 18 L24 24 L29 27',
  box: 'M14 19 L24 14 L34 19 L34 30 L24 35 L14 30 Z M14 19 L24 24 L34 19 M24 24 L24 35',
  arrow: 'M14 24 L33 24 M26 17 L33 24 L26 31',
  spark: 'M24 13 L24 35 M13 24 L35 24 M16.5 16.5 L31.5 31.5 M31.5 16.5 L16.5 31.5',
};
const DEFAULT = ['check', 'leaf', 'star'];

export function build(config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline {
  const names = config.params.icons ?? [];
  const items = ctx.qa('.ia-item').filter(el => !el.querySelector('.ia-label[data-empty]'));
  items.forEach((el, i) => {
    (el.querySelector('.ia-glyph') as SVGPathElement).setAttribute('d', ICONS[names[i]] ?? ICONS[DEFAULT[i]]);
  });
  enter(tl, ctx.q('.ia-headline') as HTMLElement, ctx.beat('headline'), ctx);
  const stag = (b: { dur: number }) => (items.length > 1 ? (b.dur * 0.5) / (items.length - 1) : 0);
  const part = <T extends { dur: number }>(b: T): T => ({ ...b, dur: Math.max(0.05, b.dur - stag(b) * (items.length - 1)) });
  for (const [beat, sel] of [['badges', '.ia-badge'], ['icons', '.ia-glyph'], ['labels', '.ia-label']] as const) {
    const b = ctx.beat(beat);
    if (items.length) enter(tl, items.map(el => el.querySelector(sel) as Element), part(b), ctx, { stagger: stag(b) });
  }
  return tl;
}
