// Common scene interface. Everything a template needs arrives as JSON (storyboard + brand profile).
export type Aspect = '16:9' | '9:16' | '1:1';
export type Dir = 'none' | 'left' | 'right' | 'up' | 'down' | 'in' | 'out';
export type BeatType = 'none' | 'fade' | 'slide' | 'move' | 'scale' | 'pop' | 'wipe' | 'draw';
export type XY = [number, number];

export interface BeatParams {
  type: BeatType; t_ms: number; dur_ms: number; ease: string; dir?: Dir; path?: [XY, XY];
  ref?: string; src?: string; conf?: number;
}

export interface Params {
  colors: { bg: string; text: string; primary: string; accent: string };
  fonts: { headline?: string; body?: string; cta?: string };
  assets?: { logo?: string; product?: string; image?: string };
  layout?: { align?: 'left' | 'center' | 'right'; y?: number };
  transition_in?: { type: string; dur_ms: number; ease?: string; dir?: Dir };
  beats: Record<string, BeatParams>;
  seed: number;
  ambient?: number;
  icons?: string[];
}

/** The scene config every template receives: {id, duration_ms, params}. */
export interface SceneConfig { id: string; duration_ms: number; params: Params }

/** A beat resolved to timeline units (seconds), with defaults from template.json applied. */
export interface Beat { type: BeatType; t: number; dur: number; ease: string; dir: Dir; path?: [XY, XY] }

export interface BeatDefault { type: BeatType; t: number; dur: number; ease: string; dir?: Dir; path?: [XY, XY] }

export interface TemplateMeta {
  id: string; version: string; title: string;
  copy: Record<string, { max: number; required?: boolean }>;
  assets: Record<string, { required?: boolean }>;
  text_on?: 'primary' | 'accent';
  beats: Record<string, BeatDefault & { from?: 'text' | 'mover' | 'logo' | 'product' | 'image' }>;
}

export interface Prng { next(): number; range(a: number, b: number): number }

export interface Ctx {
  root: HTMLElement;
  w: number; h: number; aspect: Aspect;
  rng: Prng;
  copy: Record<string, string>;
  meta: TemplateMeta;
  beat(name: string): Beat;
  q(sel: string): HTMLElement | null;
  qa(sel: string): HTMLElement[];
}

export interface SceneModule {
  build(config: SceneConfig, tl: gsap.core.Timeline, ctx: Ctx): gsap.core.Timeline;
}
