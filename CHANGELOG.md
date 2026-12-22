# Changelog

All notable changes to Immich LUT Studio. Versions follow major.minor.patch.

## [0.18.0] - 2026-12-22

### Changed
- **New photo editor on phones.** The computer layout stays the same.
  - The nine tabs are all visible at the bottom. Each tab is split into tools, and only the picked tool's controls
    are shown, so there is no scrolling through long lists of sliders. The photo gets the space that is saved.
  - LUTs are shown as small pictures of your photo with that LUT.
  - Sliders move with the finger from anywhere on their row instead of jumping to it, have − / + buttons for
    single steps, and reset on a double tap. The photo updates while you drag.
  - The photo is shown without the before/after line: hold it to see the original. The line can be switched on.
  - Double-tap or pinch the photo for the 100 % view, and drag to look around in it.
  - New in the top bar: undo, previous / next photo, and Process. Apply to set and Reset all are in the "…" menu.
  - Crop corners and tone curve points are easier to grab; double-tap a curve point to remove it.
- Phone album: more photos on the first screen and larger tick boxes. Video editor on phones: compact sliders.
### Fixed
- The Tone tab's controls overlapped on phones.
- Previous / next photo stopped working once the open photo had been processed and left the album.

## [0.17.1] - 2026-12-22

### Security
- **First-run setup page** (only shown before LUT Studio is connected) is stricter about the Immich address: plain
  server addresses only, no link-local or multicast addresses, and the connection test no longer follows
  redirects, so the API key is never passed on to another address.

## [0.17.0] - 2026-12-21

### Added
- **Lightroom-style tools**, all optional and off by default (existing recipes look exactly the same):
  - Light tab: **Contrast, Highlights, Shadows, Whites, Blacks** (before the look).
  - Detail tab: **Texture** (medium detail, ±) and **Dehaze** (removes haze, or adds it below 0).
  - Tone tab: **parametric curve** (Highlights, Lights, Darks, Shadows and three region splits), before the point curve.
  - Colour tab: split toning became full **colour grading**: Shadows, Midtones, Highlights and Global wheels,
    each with amount, colour and brightness, plus Blending and Balance. **Calibration**: red, green and blue
    primary hue and saturation, and shadow tint.
  - Film tab: **vignette** now goes to −100 (lighter corners) and has Midpoint, Roundness, Feather and Highlights;
    **grain roughness** (50 = the grain so far).
  - Apply to set can copy the new groups ("Contrast, highlights, …", "Calibration").
### Changed
- **Lightroom import** maps to the new tools instead of approximating: tone sliders 1:1, parametric curve kept
  separate from the point curve, dehaze, texture, every colour grading setting, calibration, vignette shape and
  lighter vignettes, grain roughness (was mapped to softness). These are no longer listed as skipped.

## [0.16.0] - 2026-12-21

### Added
- **Import Lightroom presets as recipes**: Recipes → "Import Lightroom preset…" takes one or more `.xmp` presets
  (Lightroom / Camera Raw) or older `.lrtemplate` files and turns each into a new recipe, optionally with a LUT.
  Exposure, white balance (relative or Kelvin, or Auto), contrast, highlights, shadows, whites, blacks, the
  parametric and point tone curves (baked into the RGB curve), red/green/blue curves, vibrance, saturation, the HSL
  mixer, black & white, split toning / colour grading shadows + highlights, clarity, sharpening, luminance noise
  reduction, grain, post-crop vignette and manual lens correction are translated to LUT Studio's tools. The result
  is close to Lightroom, not identical. What can't be copied (Adobe profiles, masks, dehaze, texture, calibration,
  midtone/global colour wheels, crop, ...) is listed after the import. The files are only read, never stored.

 - 2026-12-21

### Added
- **First-run setup page**: without an API key in `.env`, the web page asks for the Immich address and API key
  on the first start, tests them (clear messages for an unreachable address, a rejected key or a missing
  permission), saves them in `data/connection.json` (readable only inside the container) and creates the input
  albums. The page exists only until setup is done. `IMMICH_API_KEY` in `.env` still works and always wins, so
  existing installs don't change.
- **Automatic lens correction for RAW files**: Olympus / OM System cameras store the lens distortion correction in
  the RAW file and apply it to their own JPEGs, but LibRaw ignores it, so wide RAW shots looked bulged next to the
  camera's JPEG. LUT Studio now reads those values (with exiftool) and applies them first, in previews, the 100 %
  view and every run. On by default (automatic runs too, and existing recipes); switch it off per photo or recipe
  under Crop → "Use the camera's own lens correction", which also says whether the photo has stored values.
  JPEG/HEIC files are never corrected twice; other RAW types are left as they were.

### Changed
- `./update.sh` creates `.env` from `.env.example` when there is none, instead of stopping. Every setting in it
  is now optional.
- Without `SESSION_SECRET`, a random one is made once and kept in `data/session_secret`, so logins survive
  restarts.
- Install instructions in the README: clone, `./update.sh`, open the page.

### Fixed
- Editor: LUTs with long names (e.g. `Kodak_2383_D65_Rec709_...`) made the LUT list wider than the panel, so picking
  one slid the list sideways and the other LUTs disappeared off the screen. Long names now wrap (two lines, full
  name on hover) and the list keeps its scroll position.

## [0.14.0] - 2026-12-19

### Added
- **Editing tools**, every one optional, off by default and non-destructive (only the finished copy changes; the
  original is never touched; each tab has a Reset, and processed results can still be undone in History):
  - **Crop** with a box on the photo and fixed ratios (Free, Original, 1:1, 4:5, 5:4, 3:2, 2:3, 4:3, 3:4, 16:9,
    9:16, 65:24), 90° turns and mirroring (new Crop tab).
  - **Straighten** (±20°, zooms in just enough to hide the corners) and **lens correction** (distortion,
    corner shading).
  - **Auto white balance** and **auto exposure** (Light tab), measured on the cropped photo, before the look.
  - **Tone curve** (Tone tab): RGB and per channel, drag/add/remove points, presets (Faded blacks, Soft
    highlights, Gentle S, Matte film).
  - **Single colours (HSL)** for eight colours and **split toning** (Colour tab).
  - **Sharpening** and **clarity** (Detail tab).
  - All of it is stored in recipes and history, works in previews, the 100 % view, manual, set and automatic
    runs, and can be copied with Apply to set. Photos only.
- **LUT groups**: fold a group on the LUTs page (remembered per device) and an **In editor** switch per group to
  hide its LUTs from the photo editor.

### Changed
- Uploaded log LUTs now start at **100 % strength** like every other LUT (was 70 %). Log LUTs still at the old
  70 % default (exactly 70 %) are raised to 100 % once on start-up; any other strength is kept.
- Editor settings panel: tabs in two rows (there are nine now), wider panel on large screens, recipe name no
  longer cut off.

## [0.13.0] - 2026-12-18

### Added
- **Camera log LUTs**: the "This LUT expects" choice (upload and Change input type) now also offers Fujifilm
  F-Log (F-Gamut), F-Log2 (F-Gamut), F-Log2 C (F-Gamut C), Sony S-Log3 (S-Gamut3.Cine), Sony S-Log3 (S-Gamut3) and
  Panasonic V-Log (V-Gamut). So camera makers' film-look LUTs (for example Fujifilm's film simulation LUTs, which
  you download yourself; none are included) work on normally developed photos. The conversion converts the
  photo's Rec.709/sRGB colours into the camera gamut (3×3 matrix) and encodes them with the maker's published curve
  (Fujifilm F-Log / F-Log2 / F-Log2 C data sheets, Sony S-Log3 technical summary, Panasonic V-Log/V-Gamut
  reference). EV suggestion, strength, badge and "change later" work as for Cineon and LogC3.
- When the file name says the input (e.g. `..._FLog2_FGamut_to_ETERNA_BT.709_...`, `SLog3SGamut3.Cine...`,
  `VLog_to_V709...`), that type is selected and a hint says why. An S-Log3 name without a gamut picks S-Gamut3.Cine,
  the common one, and says to check.

### Changed
- **Pop-ups match the theme**: every confirmation and name prompt (delete LUT/recipe/group, undo, new recipe,
  rename, switch recipe…) is now an in-page dialog in the Sunset Glow look (dark and light), instead of the
  browser's grey box. Delete and undo-set buttons are red. Enter confirms, Esc or a click outside cancels.
  The LUT and Apply-to-set dialogs get the same blurred backdrop, gradient top edge, soft open animation and
  sentence-case titles.

## [0.12.0] - 2026-12-18

### Added
- **Progress page** (Log › Progress; on a phone under More): shows live what LUT Studio is working on, for the
  auto album, manual runs and sets. The photo being rendered with its thumbnail and current step (developing,
  applying the look, saving, uploading), "4 of 12 done" with a progress bar and an estimate of the time left, the
  list of every photo in the run with its status and time, jobs waiting behind it and the last finished runs. When
  idle it says when the auto album is checked next. The "working…" note in the header links to it. New
  `GET /api/progress`.
- **LUT groups**: make your own groups on the LUTs page (+ New group, rename, move up/down, remove) and drag LUTs
  into them by their handle, or pick the group from each LUT's menu (works on every phone). The editor's LUT list
  gets a chip per group to show just that group, and Compare lists LUTs group by group. Removing a group keeps its
  LUTs. Stored in the settings (`lut_groups`); new `GET/PUT /api/luts/groups`.
- **+ New recipe** button on the Recipes page.

### Changed
- **Recipes: many recipes, one for auto runs, now easier to see.** You could already keep several recipes; the
  Recipes page now says so, the auto recipe carries a "Used for auto runs" label and every other recipe has a
  **★ Use for auto** button. "Make favourite" is called **Use for auto** throughout.
- **Compare looks**: the big picture is centred, and in LUTs mode every look is shown plain (only the LUT at its
  own strength), no longer with the editor's exposure, grain, border and other settings.

## [0.11.0] - 2026-12-18

### Added
- **Square or round corners, for the photo and for the whole picture.** The Border tab has **Photo corners** and
  **Outer corners**, each Square (the default) or Round with its own radius. Round outer corners sit on a
  **Behind round corners** colour (black by default, since a JPEG has no transparency); so do round photo corners
  when there is no border. The old "Rounded corners" slider is now Photo corners › Round; saved recipes keep their
  radius.

### Changed
- **Compare looks redesigned**: one photo large, a row of your photos above it and a strip of every look (LUTs or
  recipes) below. Tap a look to see it big, hold the picture for the original, ← / → step through the looks.
  **Open in editor** opens the photo with that look; **★ Make favourite** for recipes. It renders as soon as the
  page opens (no more "Render grid" button).
- **The preview shows exactly what the file will look like**: the editor preview, 100 % view, LUT dialog, recipe
  and set previews no longer round off the picture's corners in the browser.
- **Clear message when there is no photo to preview on**: the Compare page, the Recipes page, the LUT settings
  dialog (which falls back to a test chart) and the editor now say to add a photo to the manual album in Immich.
  A preview of a photo that has meanwhile left the input albums says the same instead of "not in a LUT Studio input
  album". The LUT dialog always reloads the album, so finished photos no longer show up there.

## [0.10.0] - 2026-12-18

### Changed
- **Sidebar navigation on desktop**: the pages are in a left sidebar with icons, grouped into Edit (Photos, Videos),
  Looks (Recipes, Compare, LUTs) and Log (History, Activity). "Manual" is now called Photos and "Video" Videos.
- **Bottom tab bar on phones**: Photos, Videos, Recipes, LUTs and More (Compare, History, Activity). No more
  sideways-scrolling tabs. The bar hides while the full-screen phone editor is open.
- **Desktop photo editor fills the screen**: picture in the middle, settings in a full-height panel on the right and
  the album as a filmstrip along the bottom (click a thumbnail to switch photos). ‹ › buttons and the arrow keys step
  through the album. **Full screen** (or the F key) hides the sidebar and the filmstrip; Exit full screen (or Esc)
  brings them back. The choice is remembered. Back (‹ Album, or the browser's back button) returns to the album.
- **Album toolbar** on Photos and Videos: count, number selected, a thumbnail **size slider** (remembered per
  browser), Select all, Reload and Process / Render. It stays at the top while you scroll. Bigger thumbnails in 3:2.

### Added
- **Delete any LUT, including the built-in ones.** Uploaded LUTs are removed from disk as before; built-in LUTs are
  hidden (they come with the app and return with every update otherwise) and listed under the table as "Deleted
  built-in LUTs" with **Restore** and **Restore all**. A LUT that recipes use still asks first and names them;
  those recipes show the LUT as missing until it is restored or replaced.

## [0.9.0] - 2026-12-18

### Changed
- **New look ("Sunset Glow")**: warm dark plum background with a soft glow, coral-to-amber gradient buttons and
  active tabs, rounder cards and pill-shaped buttons, one modern sans-serif font. The film-grain overlay over the
  page is gone. Layout and features are unchanged.
- The before/after line and handle are white so they stand out on any photo.
- Desktop editor: the buttons under the settings wrap instead of running out of the panel.

### Added
- **Light mode** (sun/moon button in the header): near-neutral greys and white panels, so the page does not tint how
  a photo looks while you judge colours. Remembered per browser; the login page follows it.

## [0.8.0] - 2026-12-18

Also contains the image workflow, license and security hardening that had not been released yet.

### Added
- **Noise reduction** (Light tab, optional, off by default): edge-preserving smoothing before exposure and the LUT,
  strong on colour noise and gentle on brightness noise. **Follow ISO** (on by default) scales the strength by the
  photo's ISO, read from its metadata with ExifTool (none at ISO 200, full from 6400, half if the ISO is unknown).
  Saved in recipes, used by automatic runs, the 100 % view and Apply to set ("Noise reduction" copy option).
  The editor shows the photo's ISO and the strength applied. Photos only.
- MIT `LICENSE` and a "License / Third-party software" section in the README (documentation only, no app change).
- README note: unofficial community project, not affiliated with or endorsed by Immich or FUTO.
- **Ready-made Docker image**: a GitHub Actions workflow builds the image for every published release and pushes it to
  `ghcr.io/icysweet69/immich-lut-studio` (tags: version and `latest`, amd64).
- README: install from the image, and where the source of the GPL components (ffmpeg, ExifTool from Debian) is.

### Changed
- `docker-compose.yml` uses the published image; the `build:` section stays for building it yourself.
- `./update.sh` now pulls the image for the version in `VERSION` and only builds locally if there is none
  (or with `./update.sh --build`). Local images are now named `ghcr.io/icysweet69/immich-lut-studio:<version>`.

### Security
- Hardened file paths flagged by GitHub code scanning (CodeQL): LUT names, LUT originals, the picture cache and
  static files are now joined through one helper that refuses anything leaving its folder (`..`, `/`, NUL).
- Asset ids must match the UUID pattern in full (before, a trailing newline was accepted); the cache checks this too.
- LUT dialog: preview type names are HTML-escaped.

## [0.7.0] - 2026-12-17

Includes everything from 0.6.0 (log LUT conversion, LUT strength), which was not installed separately.

### Added
- **Recipes**: a complete look saved under one name (LUT, strength, exposure, white balance, halation, bloom, grain,
  vignette, border). Create from the current sliders ("Save as new…"), rename, duplicate, update, delete; "Reset to
  recipe" and a "● changed" marker. One **favourite recipe** is used by automatic runs with all its settings
  (videos: LUT, strength, exposure, white balance, grain, vignette). New **Recipes** page (replaces the Favourite page).
- If the favourite recipe's LUT is missing, automatic runs stop and the log says which recipe and LUT; no other LUT is used.
- Deleting a LUT that recipes use asks first and names the recipes.
- Each processed photo stores a copy of its settings (and the recipe name) in the history.
- **Halation** (strength, size, threshold, red–orange colour) and **bloom** (strength, size), in linear light
  before the LUT. Sizes relative to the short edge; smooth falloff; glows around highlights, not inside them.
- **New grain** (replaces the old one): strength, size, softness, colour amount. Midtone-weighted, irregular,
  slightly soft, sized relative to the short edge. Pattern seeded from the photo (stable across restarts).
  Old grain values keep their intensity (calibrated: same standard deviation at full size).
- **100 % view** in the photo editor (full-size crop of the finished result, with "Hold for before").
- **Film borders**: separate sliders and number fields per side, link all / pairs / each side, % or px (switching
  keeps the size), colour picker with white / warm cream / black, inner line, rounded corners, final format
  (free, 1:1, 4:5, 3:2, 9:16; only adds border; turns with the photo or fixed portrait/landscape), presets Thin
  white, Classic print, Instant photo, Black film edge. Final size in pixels under the preview. EXIF image
  width/height are set to the new size.
- **Apply to set**: copy the edited photo's settings to the same day, the manual album or hand-picked photos;
  choose what to copy (exposure and white balance unticked by default); preview grid with exclude and per-photo
  exposure/white balance; progress, failures with reasons, Retry failed, **Undo this set**, optional Reprocess
  (the old result is trashed only after the new one is uploaded). Sets are listed on the History page.
- Compare grid: LUTs or recipes.
- API: `/api/recipes` (GET, POST, PUT, DELETE, `/duplicate`, `/favorite`), `/api/sets` (POST, GET, `/retry`,
  `/undo`), `/api/crop/{id}`; `/api/preview` takes the complete settings as `s` (JSON) and returns
  `X-Final-Size`, `X-Photo-Size`, `X-Format-Extra`; `/api/process` takes `settings` and `recipe`;
  `DELETE /api/luts/...` answers 409 with the recipe names unless `force=1`.
- `tests/test_v070.py` (fake Immich; not part of the Docker image).

### Changed
- One shared render function for previews, 100 % view, Compare grid, manual, set and automatic runs:
  develop → halation/bloom → LUT with strength → vignette → grain → border.
- The preview's grain now uses the photo's own pattern (before 0.7.0 previews used a fixed pattern and final files
  a pattern that changed after every restart).
- The photo editor uses tabs on every screen size: Look, Light, Glow, Film, Border.
- The ★ on the LUTs page is gone; the favourite is a recipe.
- "Before" in the editor shows the untouched photo on the same border, so both halves line up.

### Unchanged
- With every new effect off, output pixels are identical to 0.6.0 (and 0.5.0) (tested).
- No automatic exposure or white balance. Originals are never changed; output is a full-resolution JPEG with all
  metadata, in the day album. Only photos in the two input albums are touched.

### Upgrading
- Run `./update.sh` as usual (no new settings). On first start `data/state.db` is copied to
  `data/state.db.before-schema-3`, then (coming from 0.5.0 also the 0.6.0 step) your favourite LUT and favourite
  sliders become the favourite recipe "Favourite (<LUT name>)" with the LUT's strength. The result is the same
  as before, except that a favourite with grain gets the new grain at the same intensity.
- New data goes into new tables only. 0.5.0 and 0.6.0 still run on the upgraded database (tested), so going back
  is: put the old files back and run `./update.sh`. The favourite LUT and sliders stay in step with the favourite
  recipe, so an older version keeps a sensible favourite.

## [0.6.0] - 2026-12-17 (not installed separately; part of 0.7.0)

### Added
- **Log LUT conversion.** The upload has a "This LUT expects" choice: Normal photo (sRGB/Rec.709, default, stored unchanged), Cineon film log, ARRI LogC3 (EI800), or Not sure. Cineon/LogC3 LUTs (e.g. Kodak 2383 print emulations) are converted once into a normal 65×65×65 `.cube`: sRGB decode (the exact inverse of LUT Studio's own sRGB encoding; RAWs are developed linear, not with rawpy's BT.709 curve), × 2^EV, Cineon or LogC3 encode, lookup in the original LUT (1D shaper, DOMAIN_MIN/MAX and LUT_*_INPUT_RANGE respected), output stored as is. The source name, input type and EV are written into the new file as comments.
- **Not sure**: shows the picture without the LUT next to the Normal, Cineon and LogC3 results, each with its suggested EV; "Use this" picks one.
- Hint when the file name contains 2383, 2393, 3510, 3513, PFE, Cineon or LogC (not shown when the file's comments say its input is display-referred, sRGB or Rec.709). Note that S-Log3, V-Log and other camera logs are not supported.
- **Exposure lift**: a suggested EV (−2 to +2) that keeps 18 % grey at the same brightness, with a slider and live before/after preview (on a picture from the manual album, or a built-in test chart).
- **Change input type** for every uploaded `.cube`: the original upload is kept in `data/luts/originals/`, and conversions always start from it, so they never stack. "Converted: Cineon / LogC3" badge in the LUT list.
- **LUT strength** (0–100 %, blends the look with the picture without it). Saved per look: existing and normal looks 100 %, converted looks start at 70 %. Used by automatic runs (photos and videos), previews, the Compare grid and the Favourite page; the photo and video editors start at it and have a Strength slider.
- Clear error messages for `.cube` files that can't be read (missing size, wrong number of entries, non-numbers, NaN).
- `.cube` files with a 1D shaper, which LUT Studio could not read before, can now be uploaded. They are baked into a plain 65³ `.cube`.
- `tests/test_lutconvert.py` (not part of the Docker image).
- API: `POST /api/luts/inspect`, `POST /api/luts/settings`, `GET /api/luts/default_ev`, `GET /api/luts/trial`; `POST /api/luts/upload` takes `input` (and optional `ev`); `strength` on the preview, video and process endpoints; `/api/luts` returns `input`, `ev`, `strength`, `convertible`.

### Unchanged
- Photo pipeline (decode, exposure/white balance, sRGB, LUT, vignette, grain, JPEG). At 100 % strength the output pixels are identical to 0.5.0 (tested).
- Normal uploads are stored unchanged. Existing LUTs, the favourite, albums, settings and login are kept.
- The favourite preset does not store a strength. Automatic runs use the favourite look's own default strength.

### Upgrading
- Run `./update.sh` as usual. On first start, `data/state.db` is copied to `data/state.db.before-schema-2` and the new per-look settings are added (all existing looks: normal, 100 %). Nothing else changes. To go back to 0.5.0, put the old files back and run `./update.sh`. 0.5.0 ignores the new settings and `data/luts/originals/`. A converted look stays converted, because its file is the converted `.cube`.

## [0.5.0] - 2026-12-15

### Added
- **Favourite page**: the favourite is now a full preset, not just a LUT: look plus exposure, temperature, tint, grain and vignette (with the Film finish presets). Edit it with a live preview on a picture from the manual album, then **Save favourite**.
- Automatic runs (photos and videos in "To Be Processed (Auto)") apply the whole favourite.
- The favourite is the default of the manual photo and video editors: they open with its look and sliders, and Reset goes back to the favourite's values. After you change the favourite, an editor you have not touched moves to the new values.
- Photo editor: **★ Save as favourite** saves the current look and sliders as the favourite.
- API: `GET/POST /api/favorite` (`{lut, params}`); `/api/status` also returns `favorite_params`.

### Changed
- The ★ on the LUTs and Compare pages still changes only the favourite look; the other favourite settings stay.

### Upgrading
- Nothing to do. The existing favourite LUT is kept, with all sliders at 0 until you change them, so automatic results are the same as before until you save new favourite settings. No rebuild needed beyond the usual `./update.sh` (if 0.4.0 is not installed yet, this update also does its ffmpeg rebuild).

## [0.4.0] - 2026-12-15

### Added
- **Video tab**: videos get the same looks as photos: LUT, exposure, temperature, tint, grain and vignette, with the Film finish presets. It is separate from the photo editor but uses the same albums: videos in "To Be Processed (Manual)" show up here, results go into the same day album (`YYYY-MM-DD`) as `<name>_film.mp4`, and the original leaves the input album.
- Live frame preview (pick any moment with the time slider), "Hold for before", and a 4-second preview clip to judge grain and motion before the full render.
- Background rendering with ffmpeg on the CPU: progress bar, time left and Cancel, in its own queue so photos are not held up by a long video. ffmpeg runs at low priority so Immich stays responsive.
- Sound is kept (copied when possible), as are resolution, frame rate, date, GPS and camera tags. Phone rotation is applied.
- iPhone HDR (HLG / Dolby Vision) and other HDR videos are tone-mapped to normal BT.709 video (`VIDEO_HDR_NPL` to tune brightness).
- Videos in "To Be Processed (Auto)" are rendered with the ★ look (LUT only, like photos). Switch on the Video tab; also paused by the global auto switch.
- New optional settings: `VIDEO_CODEC`, `VIDEO_CRF`, `VIDEO_PRESET`, `VIDEO_THREADS`, `VIDEO_HDR_NPL`, `VIDEO_CACHE_MAX`.
- Works on every screen size like the photo editor: on a phone the video editor opens full screen with the frame on top and the settings in Look / Light / Colour / Film tabs below, so "Render this video" is always visible without scrolling; held sideways the video sits left and the settings right; "‹ Videos" or the phone's back gesture closes it. Tablets and desktops show frame and settings side by side or stacked.
- History and Undo work for videos too (the MP4 goes to the Immich trash, the original back into the manual album).

### Changed
- Docker image now includes ffmpeg (bigger image, full rebuild needed: `./update.sh` does it).
- The colour maths for exposure/white balance and vignette is shared between photos and videos (photo results are unchanged).

### Security
- Videos follow the same rule as photos: only videos in the two input albums can be previewed, downloaded or processed, originals are never changed. Video downloads are kept in `data/video/` and wiped after processing and at startup.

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
