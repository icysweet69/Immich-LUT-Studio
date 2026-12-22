# Immich LUT Studio

A small self-hosted add-on for [Immich](https://immich.app) that gives your RAW photos a
warm film / disposable-camera look.

> Unofficial community project, not affiliated with or endorsed by Immich or FUTO.

* **Automatic:** drop pictures into the album **"To Be Processed (Auto)"**. Every few minutes
  LUT Studio develops them with your **favourite recipe** (a complete look: LUT, strength, exposure, colour,
  halation, bloom, grain, vignette and film border) and puts the JPEG into an album named after
  the day the photo was taken (for example `2026-12-14`).
* **Manual:** drop pictures into **"To Be Processed (Manual)"** and work on them in the web page.
  You can pick a recipe or a LUT, set exposure, white balance, halation, bloom, grain, vignette and a film
  border with sliders, drag a before/after split, check grain in a 100 % view, and copy the settings of one
  photo to a whole set ("Apply to set").
* Your **RAW originals are never changed.** They stay in your library and only leave the
  "to be processed" album.
* Finished JPEGs are full resolution and keep **all original metadata** (date, camera, GPS).
  They sit next to the RAW in your timeline.
* **Videos** (new in 0.4.0) get the same looks, exposure, colour, grain and vignette, on their own
  **Video** tab. They use the same two albums and land in the same day albums, as MP4 with sound.

Current version: see `VERSION` (also shown in the web page header and on the login page).

---

## 1. What you need

* A Linux machine (or VM) with Docker that can reach your Immich server, usually the one that runs Immich.
* Docker with the compose plugin (`docker compose version` should work).
* An **Immich API key**: in Immich, open *Account Settings → API Keys → New API Key*.
  Tick **only** these 10 permissions (don't use "all"):
  `album.read`, `album.create`, `albumAsset.create`, `albumAsset.delete`,
  `asset.read`, `asset.view`, `asset.download`, `asset.upload`, `asset.delete`, `user.read`.
  See [Security](#8-security-what-lut-studio-can-see) for why each one is needed.

## 2. Install

```bash
cd /opt
git clone https://github.com/icysweet69/Immich-Lut-Studio.git immich-lut-studio
cd immich-lut-studio
./update.sh          # creates .env, downloads the ready-made image and starts the container
```

Then open `http://<vm-ip>:8080` in a browser **on your home network**. On the very first start a
**setup page** asks for two things:

1. **Immich address**: `http://immich_server:2283` if Immich runs in Docker on the same machine and you
   joined its network (see below), otherwise the address you open Immich with, e.g. `http://192.168.1.50:2283`.
2. **Immich API key**: the key from step 1 (the page lists the 10 permissions again).

LUT Studio tests both right away and tells you what is wrong (address not reachable, key not accepted,
permission missing). Once they work it saves them in `data/connection.json` (readable only inside the
container), creates the two input albums in Immich and sends you to the login page. The setup page only
exists until this is done; after that it is gone.

`./update.sh` pulls the published image `ghcr.io/icysweet69/immich-lut-studio:<version>` for the
version in `VERSION`, which takes seconds. If that version has no published image yet, it builds the
image on your machine instead (a few minutes). To always build it yourself, run `./update.sh --build`.

Without `update.sh`, plain Docker Compose works too: `docker compose pull && docker compose up -d`
uses the newest published image (`latest`). The image is built for amd64 (x86-64) machines; on other
machines (e.g. ARM) use `./update.sh --build`.

### Optional settings (`.env`)

Nothing in `.env` has to be filled in; the defaults work. `./update.sh` creates it from `.env.example` the
first time. Change it with `nano .env`, then run `./update.sh` again.

| Setting | What to put |
|---|---|
| `IMMICH_URL`, `IMMICH_API_KEY` | Instead of the setup page (handy for scripted installs). When `IMMICH_API_KEY` is set here, it always wins and the setup page never shows. |
| `SESSION_SECRET` | Any long random text. Empty = LUT Studio makes one and keeps it in `data/session_secret`. |
| `AUTH_MODE` | `immich` (log in with your Immich email + password, default) or `local` |

**Changing the address or key later:** put the new values in `.env` (they win), or delete
`data/connection.json` (`sudo rm data/connection.json`, the folder belongs to root) and run `docker restart immich-lut-studio`; the setup page then shows again.

**Same Docker network as Immich (optional):** if Immich runs in Docker on the same VM, you can
uncomment the `networks` lines in `docker-compose.yml` and use
`IMMICH_URL=http://immich_server:2283`. Check the network name with `docker network ls`
(usually `immich_default`).

## 3. Logging in

* **`AUTH_MODE=immich` (default):** use your normal Immich email and password. LUT Studio checks
  them against Immich and logs that temporary Immich session out right away. By default only
  the Immich account that owns the API key may log in. To allow more, list them in `ALLOWED_EMAILS`.
* **`AUTH_MODE=local`:** set `APP_USERNAME` and `APP_PASSWORD` in `.env`.

After 10 wrong attempts from the same address, logins are blocked for 15 minutes.

**Home network only:** the page refuses connections from outside the networks in
`ALLOWED_NETWORKS` (private ranges by default). Don't forward port 8080 on your router or put it
behind a public reverse proxy.

## 4. Using it

| Page | What it does |
|---|---|
| **Photos** | Thumbnails of the manual album, with a toolbar (count, thumbnail size, Select all, Reload, Process). Click one to open the editor (on a computer it fills the screen, with the album as a filmstrip at the bottom, ‹ › or the arrow keys for the previous/next photo and a Full screen button): drag the line across the picture to compare before and after. The settings are in tabs: **Look** (recipe, LUT, strength), **Light** (exposure, temperature, tint, noise reduction), **Glow** (halation, bloom), **Film** (grain, vignette) and **Border**. RAW files from Olympus / OM System cameras get the lens correction the camera stored in the file (like the camera's own JPEGs); the Crop tab has a switch to turn it off. **100 % view** shows the finished photo at full size (tap the small preview to move it). **Apply to set…** copies the settings to other photos. Tick several pictures to process them all with the current settings. |
| **Videos** | Videos from the manual album. Click one to pick a look and adjust Light, Colour and Film finish while you watch a frame (drag the time slider to choose which one). "Hold for before" shows the frame without the look, "▶ 4-second preview" renders a short clip so you can judge grain and motion. **Render** runs in the background with a progress bar, time left and Cancel. A switch decides whether videos in the auto album are rendered with the ★ look too (on by default). |
| **Recipes** | All your saved looks (as many as you like), each with a preview: **+ New recipe**, **Import Lightroom preset…** (see below), **★ Use for auto**, Edit in editor, Rename, Duplicate, Delete. Exactly one recipe is the ★ auto recipe: it is used for everything in the auto album and is where the editors start. |
| **Compare** | One photo large (centred), with a strip of every LUT (plain: just the LUT at its own strength, without the editor's settings) or every recipe below it: tap a look to see it big, pick another photo from the row on top, hold the picture to see the original, ← / → step through the looks. **Open in editor** opens that photo with the look; in Recipes mode **★ Use for auto** makes it the auto recipe. |
| **LUTs** | The built-in looks plus your own. Upload `.cube` files or HaldCLUT `.png` files (e.g. the free RawTherapee film simulation collection). Each LUT has a default **strength** (see "Log LUTs and strength" below). Any LUT can be deleted, the built-in ones too: those are only hidden and can be restored under the table. Deleting a LUT that a recipe uses asks first and names the recipe. **Groups**: "+ New group" makes your own groups (rename, reorder, remove); drag a LUT by its handle onto a group, or pick the group in its menu (handy on a phone). The editor's LUT list then has a chip per group to show just that group. Click a group's name to fold it away (remembered on that device); its **In editor** switch hides the group's LUTs from the photo editor without deleting anything. |
| **History** | Everything processed, with the recipe used. **Undo** moves the JPEG to the Immich trash and puts the RAW back into the manual album, so you can redo it. **Sets** lists the "Apply to set" runs: Details shows progress, failures with the reason, **Retry failed** and **Undo this set**. |
| **Progress** | Live view of the work being done: the photo being rendered now (with its step: developing, applying the look, saving, uploading), "4 of 12 done" with a progress bar and an estimate of the time left, every photo of the run with its status, jobs waiting behind it and the last finished runs. Works for the auto album, manual runs and sets; updates every 2 seconds. The "working…" note in the header opens it. |
| **Activity** | Connection status, pause/resume automatic processing, "check now", and the log. |

On a computer the pages are in a sidebar on the left; on a phone they are in a bar at the bottom (Compare, Progress, History and Activity are under More). The sun/moon button switches between the dark theme and a light mode with neutral greys, which is better for judging colours. The choice is remembered per browser.

**Built-in looks (all on the warm side):** Disposable Flash (the default favourite),
Warm Portrait 400, Golden Hour 200, Honey Expired, Sunset Fade, Warm Vivid 100,
Amber Night 800, Warm Mono 400. These are original looks made for this tool.

**Log LUTs and strength**

Some `.cube` film-print LUTs (for example Kodak 2383 / 2393 print emulations) expect a **log film scan**,
not a normal photo. Used directly they look flat and far too bright. When uploading, choose what the LUT expects:

* **Normal photo (sRGB/Rec.709)** (default): stored unchanged, like before.
* **Cineon film log** or **ARRI LogC3 (EI800)**: LUT Studio converts the LUT **once** into a normal 65×65×65
  `.cube` that works on your developed photos like every other look. The conversion decodes the photo's sRGB
  curve (LUT Studio feeds every LUT sRGB-encoded pictures; RAWs are developed linear and then sRGB-encoded,
  not with rawpy's BT.709 curve), lifts it by the chosen EV, encodes it to Cineon or LogC3 and looks it up
  in the original LUT. The LUT's output is used as it is.
* **Camera logs**: Fujifilm **F-Log**, **F-Log2**, **F-Log2 C**, Sony **S-Log3** (S-Gamut3.Cine or S-Gamut3) and
  Panasonic **V-Log**. Same one-time conversion, plus a 3×3 matrix from Rec.709/sRGB primaries into the camera's
  gamut, using each maker's published curve. This makes, for example, Fujifilm's official film simulation LUTs
  (download them from Fujifilm yourself) work on your photos. If the file name says the input
  (`FLog2_FGamut`, `SLog3SGamut3.Cine`, `VLog`…), it is selected for you.
* **Not sure**: the LUT is uploaded as a normal LUT, then a window shows the picture without the LUT and the
  results as Normal, Cineon and LogC3 side by side. Pick the one that looks like a normal photo.

If the file name contains 2383, 2393, 3510, 3513, PFE, Cineon or LogC, a hint says it may be a log LUT,
unless the file's comments say its input is display-referred, sRGB or Rec.709. LUT Studio never chooses for you.
Canon Log, ARRI LogC4, Blackmagic Film and other camera logs are not supported yet.

**Exposure lift:** LUT Studio suggests an EV (−2 to +2) that keeps 18 % grey at the same brightness through the
converted LUT. Adjust it with the slider and the live before/after preview.

**Change input type:** every uploaded `.cube` has a **Change input type** button on the LUTs page. LUT Studio keeps
the original file (`data/luts/originals/`), so you can change the type or EV later without uploading again;
it always converts from the original, so changes never stack. Converted looks show a badge such as
"Converted: Cineon" or "Converted: F-Log2".

**Strength (0–100 %):** blends the look with the picture without it. Each look has a saved default
(every look starts at 100 %), set with the **Strength** /
**Change input type** button on the LUTs page. Automatic runs, previews and the Compare page use that default.
The photo and video editors start at it, and their Strength slider changes it just for that run.

**Recipes**

A recipe saves a complete look under one name: LUT and strength, exposure, white balance, halation, bloom,
grain, vignette and border. In the editor's Look tab:

* **Recipe** list: picking one loads all its settings. "● changed" appears as soon as a slider differs from
  the saved recipe, and the changed tabs get a dot.
* **Reset to recipe**, **Update recipe** (save the changes into it), **Save as new…**, **Use for auto**.
* Rename, duplicate and delete are on the Recipes page. The favourite can't be deleted (make another one the
  favourite first).
* Automatic runs use the favourite recipe with **all** its settings. If its LUT is missing, the automatic run
  stops and the log says why; LUT Studio never picks another LUT.
* Every processed photo keeps a copy of the settings it was made with (in the history), so changing a recipe
  later never changes what happened before.

**Lightroom presets**

Recipes → **Import Lightroom preset…** turns `.xmp` presets (Lightroom Classic / Lightroom / Camera Raw; export
them from Lightroom with right-click → Export) or older `.lrtemplate` files into recipes, one per preset, named
after the preset. Pick a LUT for them or leave "No LUT". Exposure, white balance, contrast, highlights, shadows,
whites, blacks, point and parametric tone curves, vibrance, saturation, HSL, black & white, colour grading (all
wheels, blending, balance), calibration, texture, clarity, dehaze, sharpening, noise reduction, grain (with
roughness) and vignette (with its shape) are translated to LUT Studio's tools, so the look is close but not
identical. Adobe camera profiles (e.g. "Adobe Vivid" or creative profiles), masks, defringe and transform have no
equivalent; the import lists what was left out for each preset. Fine-tune the result in the editor like any recipe.

**Noise reduction** (Light tab, optional, off by default): smooths digital noise before everything else,
colour noise (the blotchy kind small sensors make at high ISO) strongly and brightness noise gently, keeping edges
and fine texture. With **Follow ISO** ticked (the default) the strength you set is scaled by the photo's ISO from
its metadata: nothing at ISO 200 or lower, 20 % at 400, 40 % at 800, 60 % at 1600, 80 % at 3200 and the full
strength from ISO 6400. A photo without an ISO gets half. So one recipe can clean up night shots and leave base-ISO
photos untouched. Untick it for a fixed strength. The editor shows the photo's ISO and the strength applied.
Grain is added afterwards, so you can trade digital noise for film grain. It adds a few seconds per 16 MP photo.
Photos only (not videos).

**Editing tools** (all optional and off by default; they only change the finished copy, never the original,
and every tab has a Reset)

* **Crop** (Crop tab): drag the box on the photo; fixed ratios Free, Original, 1:1, 4:5, 5:4, 3:2, 2:3, 4:3, 3:4,
  16:9, 9:16 and 65:24, plus 90° turns and mirroring. While the Crop tab is open you see the whole photo with the
  box; the crop shows when you leave the tab. **Reset** (or Reset all) gives back the whole photo. A recipe can
  hold a ratio: on another photo the box is centred and fitted to that ratio. Apply to set copies the crop only
  when "Crop and straighten" is ticked.
* **Straighten** (Crop tab, ±20°): levels a tilted horizon; the picture zooms in just enough to hide the corners.
* **Lens correction** (Crop tab): Distortion straightens lines a lens bends outwards (barrel) or inwards
  (pincushion); Corner shading brightens dark corners.
* **Auto white balance / Auto exposure** (Light tab): one-tap fixes measured on the (cropped) photo before the look.
  Auto exposure never brightens so far that new highlights clip. The manual sliders still work on top.
* **Contrast, Highlights, Shadows, Whites, Blacks** (Light tab): like Lightroom's Basic panel, before the look.
* **Tone curve** (Tone tab): RGB or single channels; drag points, tap to add, double-tap to remove. Presets:
  Faded blacks, Soft highlights, Gentle S, Matte film. Below it the **parametric curve** (Highlights, Lights,
  Darks, Shadows and the three region splits) runs first. Applied after the LUT.
* **Single colours (HSL)** and **Colour grading** (Colour tab): hue, saturation and brightness for eight colours;
  colour grading has Shadows, Midtones, Highlights and Global wheels (amount, colour, brightness each) plus
  Blending and Balance. After the LUT.
* **Calibration** (Colour tab): turns and (de)saturates the red, green and blue primaries, plus a shadow tint, before
  the LUT. Neutral greys stay neutral.
* **Sharpening**, **Texture**, **Clarity** and **Dehaze** (Detail tab): sharpening and texture work at full size
  (judge them in the 100 % view); texture boosts or smooths medium detail (skin, leaves); clarity adds or softens
  local contrast in the midtones; dehaze cuts through haze, or adds it below 0.
* **Vignette** (Film tab) goes from −100 (lighter corners) to +100, with Midpoint, Roundness (round to frame
  shape), Feather and Highlights (keeps bright lights from being darkened). **Grain roughness** makes the grain
  more even or clumpier; 50 is the grain from before 0.17.0.
* Order: crop/straighten/lens → noise reduction → sharpening, texture → auto fixes, exposure, white balance →
  calibration → halation/bloom → dehaze → clarity → contrast/highlights/shadows/whites/blacks → LUT → parametric and
  point curve → HSL → colour grading → vignette → grain → border. Photos only (not videos).

**Halation and bloom** (Glow tab, worked out in linear light before the LUT)

* **Halation:** a red-orange glow around bright lights and high-contrast edges, like light scattering back
  through film. Strength, Size, Threshold (lower = more of the picture glows) and Colour (red to orange).
  It glows *around* bright areas, not inside them, so a bright sky does not turn red.
* **Bloom:** a soft neutral haze around highlights. Strength and Size.
* Sizes are a share of the photo's short edge, so a preview and the full-size file look the same.

**Grain** (Film tab): Strength, Size, Softness and Colour (0 = monochrome). Strongest in the midtones and weaker
in deep shadows and bright highlights, with irregular, slightly soft grains instead of per-pixel noise. Each
photo gets its own pattern, always the same for that photo, so processing it again with the same settings gives
identical pixels. Size is a share of the short edge. A scaled-down preview hides most grain, so use
**100 % view** to judge it. The old grain value of 0.6 and earlier becomes the same new strength (same
intensity at full size; the pattern itself is new).

**Film borders** (Border tab, always added last, so the border gets no LUT, grain or vignette)

* Top, bottom, left and right each have a slider and a number field (0–100 % in steps of 0.1 %).
* **All sides / Pairs / Each side** links the sides. **% / px** switches the unit (% of the photo's short edge,
  or pixels of the full-size photo); switching keeps the visible size.
* Colour picker with white, warm cream and black; optional thin **inner line** (colour, thickness).
* **Corners** are square by default. **Photo corners** (the photo inside the border) and **Outer corners** (the
  whole finished picture) can each be set to **Round** with their own radius. A JPEG can't be see-through, so outer
  round corners sit on a colour of your choice (**Behind round corners**, black by default); so do the photo's
  corners when there is no border around it. The preview shows exactly the corners the file will have.
* **Final format** Free, 1:1, 4:5, 3:2 or 9:16. It only ever *adds* border (split evenly) to reach the format,
  never makes your borders smaller. By default the format turns with the photo (3:2 on a portrait photo is 2:3);
  choose "Always portrait" or "Always landscape" to fix it. The panel shows the extra size.
* Presets: Thin white, Classic print, Instant photo (wide bottom), Black film edge. All freely adjustable.
* The border never crops, covers or shrinks the photo (cropping is the Crop tab's job). The final size in pixels shows under the preview, and the
  JPEG's EXIF width and height are set to the new size.

**Apply to set** (editor button)

1. Choose the photos: everything from the same day, the whole manual album, or hand-picked. Already processed
   photos are only included with **Reprocess** (they must be back in the manual album, because LUT Studio
   only ever touches photos in its input albums).
2. Tick what to copy: LUT and strength, exposure, white balance, halation/bloom, grain, vignette, border,
   crop and straighten, lens correction, auto fixes, contrast/highlights/shadows/whites/blacks, sharpening/texture/
   clarity/dehaze, tone curve, single colours, colour grading, calibration.
   Exposure, white balance and crop are unticked by default, so each photo keeps its own light and framing. Unticked settings
   come from the recipe selected in the editor.
3. **Show preview**: a grid of every photo with its result. Untick photos to leave them out; **Adjust** changes
   exposure and white balance of a single photo.
4. **Process**: a progress bar, then a list of failures with the reason. One broken file never stops the
   rest. **Retry failed** runs only the failed ones again. **Undo this set** reverts the whole batch.
   Reprocessing replaces the old result only after the new one is uploaded (the old one goes to the Immich trash).

**Good to know**

* RAWs get a *neutral* conversion: the camera's white balance and no automatic brightening, so
  every picture keeps its own character. If everything comes out too dark, set
  `BASE_EXPOSURE_EV=0.5` in `.env` and run `./update.sh`.
* Automatic runs use the whole favourite recipe. **Reset** in the editors goes back to the selected recipe.
* Each picture is processed only once. Use **Undo** to redo it, or "Apply to set" with **Reprocess**.
* Processing order: develop (RAW, white balance, exposure) → halation and bloom → LUT with strength →
  vignette → grain → border. Previews, the Compare grid, manual, set and automatic runs all use the same function.
* JPEGs and HEICs (e.g. from a phone) work too, but RAW gives the best results.
* In the editor, tap or click anywhere on the picture to move the before/after line there; double-click
  puts it back in the middle.
* Film finish presets (Clean, Subtle, Film, Disposable) set grain and vignette in one tap; the Glow presets
  (Off, Halation, Bloom, Both) set halation and bloom.
* ↺ next to a slider, or double-clicking it, puts it back to the recipe's value. The value turns amber when it differs.
* **Videos** use the favourite recipe's LUT, strength, exposure, white balance, grain and vignette.
  Halation, bloom and borders are for photos only.
* **Videos:** rendered on the CPU with ffmpeg (no GPU needed), at low priority so Immich stays responsive.
  Expect very roughly real time to 3× the clip length for 1080p, and longer for 4K. Resolution, frame
  rate and sound are kept; the result is an H.264 MP4 (`VIDEO_CODEC=hevc` for smaller files).
  iPhone HDR videos (HLG / Dolby Vision) are tone-mapped to normal video, because the looks are made for
  normal (SDR) pictures. If they come out too dark or bright, change `VIDEO_HDR_NPL` (lower = brighter).
  Date, GPS and camera tags are copied. The colour maths is the same as for photos; grain on video
  is moving film grain, so it can look a little different from the still grain.
* Short messages ("Started…", errors) appear at the bottom of the page and fade away by themselves.
* The page works on a phone too: the tabs sit in a row under the title and the History list turns into cards.
  Opening a picture on a phone shows a full-screen editor: tabs at the bottom, a strip of tools above them, and only
  the picked tool's controls in between. Hold the photo to see it without the look, double-tap or pinch it for the
  100 % view (drag to look around). Put a finger anywhere on a slider's row and move it; double-tap the row to
  reset it. The top bar has previous / next photo, undo, the before/after line, a menu (100 % view, Apply to set,
  Reset all) and Process. "‹ Album" or the phone's back button returns to the album.

## 5. Updating to a new version

1. Replace the program files with the new version (keep your `.env` and the `data/` folder:
   they hold your settings, your uploaded LUTs and the history).
2. Run `./update.sh`.
3. The new version number appears in the page header. `CHANGELOG.md` lists what changed.

If you installed with `git clone`: `git pull && ./update.sh`.
With plain Docker Compose: `docker compose pull && docker compose up -d`.

**Going back to an older version:** put the old files back and run `./update.sh` again.
Older images also stay on the machine as `ghcr.io/icysweet69/immich-lut-studio:<version>`. Before an update changes stored data,
LUT Studio copies `data/state.db` to `data/state.db.before-schema-N`; older versions also run on the upgraded
database (new data is only in new tables), so a backup copy is only needed if you want the old state exactly.

## 6. Backup

Back up the `data/` folder. It contains `state.db` (history, recipes, sets, settings, per-look input type and strength)
and `luts/` (your uploaded LUTs; `luts/originals/` keeps the files as you uploaded them). The `data/cache/` and `data/video/` folders can be deleted at any time
(`data/video/` holds up to `VIDEO_CACHE_MAX` downloaded videos while you edit, plus renders in progress,
so leave some free disk space for big 4K clips).

## 7. Troubleshooting

* **"Immich unreachable"** → check the Immich address from inside the container:
  `docker exec immich-lut-studio python -c "from app import config;import requests;print(config.IMMICH_URL, requests.get(config.IMMICH_URL+'/api/server/ping').text)"`
* **401/403 errors in the log** → the API key is missing a permission (see step 1).
* **"Permission denied" on `/data` in the log** → the container runs without Linux capabilities
  (see Security), so `data/` must belong to root, as Docker creates it:
  `sudo chown -R root:root data && ./update.sh`
* **"not in a LUT Studio input album" (403)** → the picture was removed from the input album
  (or was never in it). Put it into "To Be Processed (Manual)" and reload the page.
* **Video preview or render fails** → the Activity log shows the end of the ffmpeg message. Check that the
  startup log says "Video support: ffmpeg …".
* **Logs:** `docker logs -f immich-lut-studio`

## 8. Security: what LUT Studio can see

**LUT Studio only works with pictures in its two input albums** ("To Be Processed (Auto)" and
"To Be Processed (Manual)") and with the JPEGs it uploaded itself (for Undo).

* **Every picture access is checked.** Thumbnails, previews, the compare grid, processing and
  downloads of originals are refused (HTTP 403, logged as a warning) for any picture that is not
  currently in an input album. Manual processing only accepts pictures from the manual album,
  automatic processing only from the auto album, and the album membership is checked again with
  Immich right before each picture is downloaded.
* **Undo only deletes LUT Studio's own uploads** (Immich `deviceId` = `immich-lut-studio`), and
  only those recorded in its history. Deleted JPEGs go to the Immich trash.
* **No copies are kept:** the downloaded original is removed from `data/cache/` as soon as the
  picture is processed, and the whole cache is emptied at every start.
* **No access to your files:** the container's only folder is `./data`. It never mounts the
  Immich library, upload folder or database. Its system files are read-only, it runs without
  Linux capabilities and cannot gain privileges.
* **Originals are never changed or deleted.** The key needs `asset.delete` only for Undo.

**The limit you should know about:** Immich API keys can be limited to *kinds* of actions
(permissions), but not to albums. A key with `asset.read`, `asset.view` and `asset.download`
can technically read every photo of the account that created it (and photos shared with that
account). The album restriction above is enforced by LUT Studio's code, not by Immich. So keep
the key secret: it lives only on the VM (in `data/connection.json` from the setup page, or in `.env`), is never shown in the web page and never
sent anywhere except to your Immich server.

**What each permission is for**

| Permission | Used for |
|---|---|
| `user.read` | Connection check, and finding the key owner's email for the login check |
| `album.read` | Finding the input albums and listing their pictures |
| `album.create` | Creating the input albums and the per-day result albums |
| `albumAsset.create` | Adding results to the day album; putting a picture back into the manual album on Undo |
| `albumAsset.delete` | Taking a processed picture out of its input album |
| `asset.read` | Picture details (date, file name) and searching album contents |
| `asset.view` | Thumbnails in the Manual page |
| `asset.download` | Downloading the original (RAW/HEIC/JPEG) to develop it |
| `asset.upload` | Uploading the finished JPEG |
| `asset.delete` | Undo (moves LUT Studio's own JPEG to the Immich trash) |

Everything else (sharing, people, faces, admin, server settings, other users, libraries,
deleting albums, changing pictures) is not needed: leave it unticked.

## License

LUT Studio's own code is released under the MIT License (see `LICENSE`).
It is an unofficial community project, not affiliated with or endorsed by Immich or FUTO.

### Third-party software and looks

* **Built-in looks** are original: `app/gen_luts.py` computes them when the Docker image is built.
  No `.cube` files, sample photos or other images from other people are included. Names such as
  "Kodak 2383" in the docs only describe LUT types you may upload yourself; this project is not
  affiliated with Kodak or anyone else.
* **LUTs you upload** stay under their own licences. Many free film LUTs may be used but not
  redistributed, so don't commit them to a fork.
* **Libraries** are not part of this repository; they are downloaded when the image is built:
  FastAPI (MIT), Uvicorn (BSD-3), python-multipart (Apache-2.0), itsdangerous (BSD-3),
  Requests (Apache-2.0), NumPy (BSD-3), Pillow (MIT-CMU), pillow-heif (BSD-3, its wheels bundle
  libheif/libde265 under LGPL), rawpy (MIT, bundles LibRaw under LGPL-2.1/CDDL-1.0), and from
  Debian ffmpeg (LGPL/GPL) and ExifTool (Perl Artistic/GPL). If you publish a built Docker image,
  those licences apply to the image.

### The published Docker image

The image on `ghcr.io/icysweet69/immich-lut-studio` is built by GitHub Actions
(`.github/workflows/docker-image.yml`) from this repository's `Dockerfile`, unchanged, for each release.
Besides LUT Studio's own code (MIT) it contains the `python:3.12-slim` base image (Debian), the Python
libraries listed above, and **ffmpeg** and **ExifTool**, installed unmodified from Debian's package
archive (`apt-get install ffmpeg libimage-exiftool-perl`). ffmpeg is distributed under the GPL/LGPL and
ExifTool under the GPL or Perl Artistic License. Their complete source code is available from Debian:
<https://sources.debian.org/src/ffmpeg/> and <https://sources.debian.org/src/libimage-exiftool-perl/>
(or `apt-get source ffmpeg libimage-exiftool-perl` on a Debian system with source repositories enabled);
the exact package versions in an image are listed by
`docker run --rm --entrypoint dpkg-query ghcr.io/icysweet69/immich-lut-studio -W ffmpeg libimage-exiftool-perl`.
Licence texts for the Debian packages are inside the image under `/usr/share/doc/<package>/copyright`.

## Roadmap

* Multi-user: let other Immich users on the server use LUT Studio with their own albums,
  favourites and history (each with their own API key).

## Versioning

The version lives in `VERSION` and follows *major.minor.patch*:
patch = fixes, minor = new features, major = changes that need you to do something
(for example new required settings). Every release is listed in `CHANGELOG.md`.
