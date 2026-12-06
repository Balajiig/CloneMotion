# Third-party licences

CloneMotion is MIT-licensed (see [LICENSE](LICENSE)). **This repository bundles no third-party code, binaries,
fonts, models or media.** Every component below is installed by the user (pip, npm, apt, or a manual download)
and either imported at runtime or run as a separate program. Each keeps its own licence; if you redistribute a
bundle that includes any of them (a Docker image, an installer), you take on their terms.

| Component | Used for | How CloneMotion uses it | Licence |
|---|---|---|---|
| [OpenCV](https://opencv.org) (`opencv-python-headless`) | frame analysis, drawing sheets and compare video | Python import | Apache-2.0 (OpenCV 4.5+); the wheel also contains FFmpeg (LGPL) and other libraries, see its `LICENSE-3RD-PARTY` |
| [NumPy](https://numpy.org) | numerics | Python import | BSD-3-Clause |
| [jsonschema](https://github.com/python-jsonschema/jsonschema) | schema validation | Python import | MIT |
| [pytest](https://pytest.org) | tests only | test runner | MIT |
| [Playwright for Python](https://github.com/microsoft/playwright-python) | drives Chromium to capture frames | Python import | Apache-2.0 |
| Chromium (downloaded by `playwright install`) | renders scene pages | separate process | BSD-3-Clause plus bundled third-party licences (see `chrome://credits`) |
| [GSAP](https://gsap.com) | scene timelines | copied by `npm run vendor:gsap` into `engine/vendor/` on **your** machine and inlined into locally generated scene pages; `engine/vendor/` is gitignored | GSAP "Standard no-charge" licence (https://gsap.com/standard-license), **not** an OSI licence. Read it before shipping rendered pages or a bundle that contains `gsap.min.js` |
| [TypeScript](https://www.typescriptlang.org) | compiles `engine/motion/src` -> `dist/` | build tool (devDependency) | Apache-2.0 |
| [FFmpeg / FFprobe](https://ffmpeg.org) | decode, encode (libx264), mux, loudness | **external program** called through `subprocess`; not linked, not bundled | LGPL-2.1-or-later, or GPL-2.0-or-later when built with `--enable-gpl` (distribution builds with libx264 are GPL). Your copy's licence is printed by `ffmpeg -L` |

## Optional voice (Kokoro)

Only needed for `clonemotion voice`. Not installed by `requirements.txt`. `engine/voice/kokoro_worker.py` imports
kokoro-onnx in a separate Python process (`CM_VOICE_PYTHON`).

| Component | Licence |
|---|---|
| [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) 0.6.x | MIT ("kokoro-onnx: MIT" in its README) |
| Kokoro-82M model weights ([model card](https://huggingface.co/hexgrad/Kokoro-82M)); the ONNX files `kokoro-v1.0.onnx` and `voices-v1.0.bin` are downloaded from the kokoro-onnx releases | Apache-2.0. The card says the model "was trained exclusively on permissive/non-copyrighted audio data" and lists Creative Commons Attribution data used for v1.0 (Koniwa `tnc`, CC BY 3.0; SIWIS, CC BY 4.0) |
| [onnxruntime](https://github.com/microsoft/onnxruntime) | MIT |
| [phonemizer](https://github.com/bootphon/phonemizer) (dependency of kokoro-onnx) | GPL-3.0-or-later |
| [espeakng-loader](https://github.com/thewh1teagle/espeakng-loader) (dependency of kokoro-onnx; ships `libespeak-ng`) | eSpeak NG is GPL-3.0-or-later |
| [soundfile](https://github.com/bastibe/python-soundfile) | BSD-3-Clause |

Because phonemizer and eSpeak NG are GPL-3.0-or-later, keep the voice stack as a user-installed optional
component. That is how CloneMotion uses it: nothing from it is vendored, and the rest of the tool works without it.

## Ideas, not code

docs/REUSE.md records two local MIT projects (Reanimate, BeatReel) that were read for ideas. No code was copied
from either.

Licences were checked on 2026-12-06 from installed package metadata, the projects' READMEs and the Kokoro-82M
model card. Check again before you redistribute anything.
