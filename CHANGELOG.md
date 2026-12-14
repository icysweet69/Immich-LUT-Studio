# Changelog

All notable changes to Immich LUT Studio. Versions follow major.minor.patch.

## [0.1.2] - 2026-12-14

### Added
- HEIC/HEIF (iPhone) and AVIF photos can now be read.
- At startup the log shows whether RAW support (rawpy/LibRaw) is working, and which version.

### Changed
- When a picture can't be read, the error now says what kind of file it is (e.g. ORF RAW, HEIC, video) and why the RAW reader rejected it.

## [0.1.1] - 2026-12-14

### Fixed
- Preview not showing: opening a picture requested the before and after previews at the same time, and both downloaded the RAW into the same temporary file. That could leave a broken copy in the cache. Downloads are now done once per picture, and a broken cached copy is downloaded again automatically.
- The preview area now has a minimum height, so the "Rendering…" note and errors are visible before the first image arrives.
- A failed preview now shows the actual error message in the page and in the Activity log.

## [0.1.0] - 2026-12-14

First version.

### Added
- Automatic processing of the album "To Be Processed (Auto)" with the favourite LUT (checks every 5 minutes, or on demand).
- Manual album "To Be Processed (Manual)" with a web editor: LUT picker, exposure, temperature, tint, grain and vignette sliders, and a before/after split preview.
- Output: full-resolution JPEG with all original metadata, uploaded to Immich into an album named after the day the photo was taken. RAW originals are kept untouched and leave the processing album.
- Compare grid: your pictures × every LUT.
- LUT manager: 8 built-in warm film looks, upload of `.cube` and HaldCLUT `.png`, favourite star.
- History with Undo (JPEG goes to the Immich trash, original returns to the manual album). Pictures are never processed twice.
- Activity page: status, pause/resume automatic processing, log.
- Login with the Immich account (default) or a local username/password. Brute-force brake. Home-network-only access.
- Version shown in the interface, `update.sh` for building and updating.
