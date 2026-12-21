# Changelog

One version for the whole product (central manager, media node, web app, desktop app). The number is written only in
`VERSION`. Format: `MAJOR.MINOR.PATCH` = breaks older nodes or desktop apps / new features / fixes only.

## [Unreleased]

### Added
- Web playback: snapshot of the selected camera, saved as a PNG named by the recorded time.

## [1.0.0] - 2026-12-19

First numbered version.

### Added
- One version number for every part, shown with the exact commit: Settings → About (web and desktop), the sidebar, the
  media node pages and the start-up logs.
- Licensing: Small, Medium and Large editions, a 30-day trial, signed offline keys and a License page.
- Evidence export packages for several cameras, with a digital signature and an offline check tool.

### Update note
- Restart the central manager and every media node, and rebuild the web app. A node shows `0.1.0` until it is updated.
