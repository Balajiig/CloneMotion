# Workflow: brand profile

Goal: `projects/<p>/brand/brand.json` + assets that pass `brand validate`. The profile is the ONLY source of
logos, copy, colours, fonts and imagery in the output. Never take any of them from the reference.

## Steps
1. Start from what the user gave you:
   - a folder with a profile: `bin/clonemotion brand init <p> --from <dir>` (copies brand.json + assets)
   - nothing: `bin/clonemotion brand init <p>` writes a template; ask the user for logo files, colours,
     fonts, headline, tagline, bullets and CTA. Copy their files into `projects/<p>/brand/` and edit brand.json.
   - `brand init` never overwrites an existing brand.json (`--force` does).
2. Fill brand.json (schema: `schemas/brand-profile.schema.json`, example: `tests/fixtures/brand/brand.json`):
   - `colors`: primary, secondary, accent, background, text (#rrggbb). text on background must reach 4.5:1.
   - `fonts.heading|body|mono`: `family`, optional local `files` (woff2/ttf/otf under brand/, never a URL),
     `fallbacks` ending in a generic family (`sans-serif`, `serif`, `monospace`).
   - `logo.path` (+ `path_on_dark` for dark scenes), `images[]`, `product_images[]`: relative paths, svg/png/jpg/webp.
   - `messaging.headline`, `tagline`, `bullets[]` and `cta.text`: the user's own words. Do not invent claims.
3. `bin/clonemotion brand validate <p> --json`. Fix every error, then mention the warnings to the user:
   | error / warning | fix |
   |---|---|
   | `asset missing: brand/x.svg` | copy the file in or correct the path |
   | `contrast 2.1 < 4.5` | ask for a darker/lighter text or background colour; do not just pick one |
   | `SVG with scripts or external refs` | ask for a flattened SVG or a PNG |
   | `no fallbacks` / not generic | add e.g. `["Arial", "sans-serif"]` |
   | `not installed; renders with ...` (warning) | add the font files to brand/fonts/ or accept the fallback |
4. Report: brand name, the 5 colours with text/bg contrast, the fonts (installed or fallback) and the asset counts.

## How the brand is mapped later (storyboard)
- Reference scene backgrounds -> brand colours by (luminance, chroma) rank. Brand colours that cannot carry
  readable text are skipped. Text colour = brand text, or the brand colour with the best contrast.
- font_class display/headline -> `heading`; body/serif -> `body`; mono -> `mono` (else body).
- Asset slots: logo (path_on_dark on dark backgrounds), product -> product_images, image -> images (rotating).

## Don'ts
- Never use reference frames, crops or colours sampled from the reference as brand assets.
- Never fetch fonts or images from the web at render time. Everything lives under brand/.
