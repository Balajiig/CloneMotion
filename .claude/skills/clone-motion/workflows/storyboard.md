# Workflow: storyboard

Goal: `projects/<p>/storyboard/storyboard.json` (schema `storyboard.schema.json`, params
`template-params.schema.json`). It must validate, carry the reference's timing, and contain only the brand's
identity and original copy.

Needs: `analysis/motion-spec.json` (analyze + reverse-engineer) and a brand that passes `brand validate`.

## Steps
1. `bin/clonemotion storyboard <p> [--aspect 16:9|9:16|1:1] [--duration-ms N] --json` writes (`--duration-ms`
   stretches scene holds to a target total; beats keep the reference timing):
   - `storyboard/draft.json`: deterministic, rewritten on every run
   - `storyboard/draft.md`: table to read; `mapping.json`: colour map and template reasons
   - `storyboard/storyboard.json`: copied from the draft only if absent. It is yours to edit, and reruns keep it
     (`--force` resets it to the draft).
2. Read `draft.md` (not the JSON). Each row is a B scene with ref scene, template, duration, beats, colours, copy.
   - `beats`: t_ms/dur_ms are scene-relative. `src` measured/inferred = taken from reference element `ref`;
     assumed = template default. Keep the measured beats. You may change assumed ones.
   - Template choice: last scene -> call-to-action; logo/product/image roles -> logo-reveal / product-showcase /
     image-reveal; a wide horizontal mover -> image-reveal; a large mover -> product-showcase; else
     kinetic-typography. Change `template` if the sheets show a better fit. Then the beats must match the new
     template.json `beats` names, so rerun on a copy or edit them by hand.
3. Write the copy (Edit storyboard.json; it is small, so Read it whole):
   - Use only `brand.json` messaging, tagline, bullets and CTA as source material. Rephrase to fit each scene's job:
     hook -> proof -> benefit -> CTA. Respect slot limits in `templates/<t>/template.json` (`copy.*.max`).
   - Never reuse reference text, even partially (validate rejects exact matches; you avoid near ones).
   - Optional `narration.text` per scene (voice milestone). Keep it ≤ ~2.5 words per second of duration_ms.
4. Optional per-scene tweaks in `params`: `layout.align|y`, `ambient` (0-0.1 scene drift, 0 = strict hold),
   `transition_in` (fade/wipe/slide/push/zoom/mask in-page; dissolve via ffmpeg), colours (brand only, text/bg ≥ 4.5),
   `assets` (paths under brand/), `seed` (changes seeded detail such as word tilt, never layout).
5. `bin/clonemotion validate <p> --json`. It checks spec + brand + storyboard: schema, template and slot names,
   copy length, required assets, beat inside the scene, brand-only colours, contrast, reference-text reuse.
6. Report: the scene table (B id, ref, template, duration, copy) and anything still assumed.
7. Next: `workflows/animate.md` (generate) and then `workflows/render.md`.

## Templates (templates/<id>/)
| id | copy slots | assets | beats |
|---|---|---|---|
| kinetic-typography | headline*, sub | - | headline, sub, accent (path) |
| logo-reveal | tagline* | logo* | ring, logo, tagline |
| product-showcase | headline*, b1-b3 | product* | panel, product, headline, bullets |
| image-reveal | headline*, sub | image* | image, bar, headline, sub |
| call-to-action | headline*, cta* | logo | logo, headline, button |
(* required) All templates support 16:9, 9:16 and 1:1, and long copy shrinks to fit inside its box.

## Errors
| validate message | fix |
|---|---|
| `unknown template` / `has no slot` / `has no beat` | use names from the table above |
| `N chars > max` | shorten the copy |
| `copies reference text` | write original copy |
| `not a brand colour` / `contrast` | choose another brand colour pair |
| `ends after the scene` | t_ms + dur_ms ≤ duration_ms |
