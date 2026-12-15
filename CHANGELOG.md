# Changelog

All notable changes to Immich LUT Studio. Versions follow major.minor.patch.

## [0.3.1] - 2026-12-15

### Changed
- Phone editor: opening a picture on a phone now shows a full-screen editor, so you never have to scroll to reach the controls. The picture fills the top, the settings sit below it in four tabs (Look, Light, Colour, Film) and "Process this picture" is always visible at the bottom. A dot on a tab means something in it is changed. "‹ Album" (or the phone's back gesture/button) returns to the album.
- Looks on the phone editor scroll sideways in three rows; Film finish presets stay on one line.
- Phone held sideways: picture on the left, settings on the right.
- In the phone editor, messages appear at the top so they don't cover the controls.
- Desktop is unchanged.

## [0.3.0] - 2026-12-15 (released as part of 0.3.1)

### Changed
- Before/after: the slider under the picture is gone. Drag the line on the picture itself (it has a round handle), or tap/click anywhere on the picture to move the line there. Double-click puts it back in the middle; arrow keys move it when the handle is focused. On a phone a sideways swipe moves the line and an up/down swipe still scrolls the page. The "Before"/"After" labels hide when the line is close to them.
- The preview gets a little more height, since the slider below it is gone. It still fits the window (0.1.3 fix kept).
- Settings panel redesigned around what each control actually does in the pipeline (exposure and white balance before the look, grain and vignette after it):
  - **Look**: all looks shown as buttons instead of a drop-down, with the favourite marked ★ and your uploads marked "yours". A "Make favourite" button sits next to the heading.
  - **Light**: exposure, shown in EV, filled from the 0 mark, with "Darker / Brighter" at the ends.
  - **Colour**: temperature and tint tracks show their colours (blue to amber, green to magenta) with a 0 mark, plus a note that the looks are already warm so small steps are enough.
  - **Film finish**: one-tap presets Clean, Subtle, Film and Disposable set grain and vignette together. Values read "30 · Medium" etc.
  - Each slider has a ↺ reset that appears once it is changed, each group has its own Reset, and "Reset all (n)" shows how many settings are changed. Double-click on a slider still resets it.

### Not changed
- Slider ranges, processing, routes and security behaviour are the same.

## [0.2.1] - 2026-12-15 (released as part of 0.3.0)

### Changed
- Polished interface with a warm film look: new colour palette, a faint film-grain texture, serif headings, a small logo, and consistent spacing, buttons and form fields everywhere. The login page got the same look.
- Tabs are now a segmented control on desktop and an underlined tab bar on phones. On a phone the header takes one line plus the tabs instead of three lines, and the connection status shrinks to a coloured dot.
- Manual album: clearer page header, larger tick boxes, picture name and date on separate lines, processed pictures are dimmed with a "Done" badge, the picture open in the editor is highlighted, and the button now reads "Process 3 selected".
- Editor: sliders show their value (amber when changed) and colour the track; double-click a slider to reset it. On desktop the settings panel stays in view while you scroll.
- Buttons show a spinner while they work. "Started…" messages and errors now appear as a short message at the bottom of the page instead of a pop-up you have to click away. Deleting a LUT and Undo still ask for confirmation.
- History turns into cards on a phone (no more sideways scrolling). Tables have headers, pills for mode/source and right-aligned actions.
- Compare grid: the look names stay visible while scrolling sideways, all tiles have the same size (portrait photos no longer make rows tall), and the favourite row is highlighted.
- Activity: switch for automatic processing, jobs with status pills and a progress bar, log lines marked by level (warnings amber, errors red).

### Not changed
- No features, routes, settings or security behaviour changed. The before/after preview still fits the window (0.1.3 fix kept).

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
