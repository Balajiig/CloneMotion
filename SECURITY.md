# Security policy

## Supported versions
Only the latest commit on `main` gets fixes. There are no tagged releases yet.

## Reporting a vulnerability
Please **do not open a public issue.** Use GitHub's private reporting on this repository instead ("Security" tab
-> "Report a vulnerability"). Include the command you ran, the input involved (a synthetic reproduction if
possible; never attach third-party media), and what happened. Expect an acknowledgement within 7 days.

## Threat model (what CloneMotion does and does not do)
- It is a local CLI. It opens no network ports and makes no network calls during analysis or rendering. The only
  downloads are ones you run yourself: pip, npm, `playwright install`, and the optional Kokoro model files.
- **Untrusted input videos** are decoded by FFmpeg/FFprobe and OpenCV. Parser bugs in those libraries are the main
  attack surface, so keep them updated, and analyse videos from unknown sources in a sandbox or container.
- **Brand folders** are copied into the project and loaded by local `file://` scene pages in headless Chromium.
  Brand text is inserted as text, not HTML, and assets load as images. A malicious SVG still reaches the browser's
  image decoder, so only use brand folders you trust.
- The skill lets Claude Code run `bin/clonemotion` and read project files. Review any skill or plugin before you
  install it; it runs with your agent's permissions.

## Known advisories
- `playwright` (Python) is pinned to 1.48.0 so that frame output stays deterministic with its Chromium build.
  Versions below 1.55.1 are affected by GHSA-7mvr-c777-76hp: `playwright install` downloads browsers without
  verifying the TLS certificate. Run `python3 -m playwright install chromium` only on a network you trust, or
  install Chromium another way. The Node `playwright` package is not a dependency.
- The optional voice stack pulls in GPL-licensed phonemizer and eSpeak NG. That is a licensing note, not a
  vulnerability; see THIRD_PARTY_LICENSES.md.
