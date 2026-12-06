// Minimal ambient types for the vendored GSAP global (engine/vendor/gsap.min.js); only what templates use.
declare namespace gsap {
  type Targets = Element | Element[] | NodeListOf<Element> | object | string;
  type Vars = { [key: string]: unknown };
  namespace core {
    interface Timeline {
      to(targets: Targets, vars: Vars, position?: number | string): Timeline;
      fromTo(targets: Targets, from: Vars, to: Vars, position?: number | string): Timeline;
      set(targets: Targets, vars: Vars, position?: number | string): Timeline;
      duration(): number;
      seek(position: number, suppressEvents?: boolean): Timeline;
    }
  }
}
declare const gsap: {
  timeline(vars?: gsap.Vars): gsap.core.Timeline;
  set(targets: gsap.Targets, vars: gsap.Vars): void;
  config(vars: gsap.Vars): void;
  version: string;
};
