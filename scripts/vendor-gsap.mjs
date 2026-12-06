// Copy GSAP from node_modules into engine/vendor/ so scenes never depend on npm or a CDN at render time.
// GSAP is distributed under the GSAP "Standard no-charge" licence (https://gsap.com/standard-license), not MIT.
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const src = join(root, 'node_modules', 'gsap');
const out = join(root, 'engine', 'vendor');
if (!existsSync(join(src, 'dist', 'gsap.min.js'))) {
  console.error('gsap not in node_modules. Run: npm i gsap && npm run vendor:gsap');
  process.exit(3);
}
const { version } = JSON.parse(readFileSync(join(src, 'package.json'), 'utf8'));
mkdirSync(out, { recursive: true });
copyFileSync(join(src, 'dist', 'gsap.min.js'), join(out, 'gsap.min.js'));
for (const f of ['LICENSE.md', 'LICENSE', 'README.md']) {
  if (existsSync(join(src, f))) { copyFileSync(join(src, f), join(out, `GSAP-${f}`)); break; }
}
writeFileSync(join(out, 'gsap.version'), version + '\n');
console.log(JSON.stringify({ ok: true, gsap: version, out: 'engine/vendor/gsap.min.js' }));
