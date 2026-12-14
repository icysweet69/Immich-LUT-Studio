# Changelog

All notable changes to Immich LUT Studio. Versions follow major.minor.patch.

## [0.2.0] - 2026-12-14

### Security
- LUT Studio can now only touch pictures in its two input albums. Before, the thumbnail, preview and process routes accepted any picture id, so someone logged in to LUT Studio could have viewed or processed any photo the API key's account can see. Now every thumbnail, preview, compare tile, download and processing step checks that the picture is in an input album (processing: checked again with Immich right before the download). Refused requests return 403 and are written to the log.
- Manual runs only accept pictures from the manual album; automatic runs only from the auto album.
- Undo only deletes JPEGs that LUT Studio uploaded itself (checked by their Immich device id).
- Downloaded originals are deleted from `data/cache/` as soon as they are processed, and the cache is emptied at every start.
- The container is hardened: read-only system files, no Linux capabilities, no privilege escalation, `/tmp` in memory. `./data` stays its only folder.

### Docs
- README: new "Security" section with the exact 10 API key permissions and what each is for, and the limit that Immich API keys can't be restricted to albums.

## [0.1.3] - 2026-12-14

### Fixed
- The before/after preview no longer runs off the page. The picture now scales to fit the browser window (width and height, keeping its shape), adjusts when the window is resized or a phone is turned, and works for both portrait and landscape photos.
- The split slider is now exactly as wide as the picture, so the divider lines up with the slider handle.
- After a picture opens, the page scrolls so the whole preview is visible below the header.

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
