# Immich LUT Studio

A small self-hosted add-on for [Immich](https://immich.app) that gives your RAW photos a
warm film / disposable-camera look.

* **Automatic:** drop pictures into the album **"To Be Processed (Auto)"**. Every few minutes
  LUT Studio develops them with your **favourite settings** (look plus grain, vignette, exposure and colour) and puts the JPEG into an album named after
  the day the photo was taken (for example `2026-12-14`).
* **Manual:** drop pictures into **"To Be Processed (Manual)"** and work on them in the web page.
  You can pick a LUT, set exposure, white balance, grain and vignette with sliders, and drag a
  before/after split.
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
# copy the folder to the VM, e.g. into /opt
cd /opt/immich-lut-studio
cp .env.example .env
nano .env            # fill in IMMICH_URL, IMMICH_API_KEY, SESSION_SECRET
./update.sh          # builds the image and starts the container
```

Then open `http://<vm-ip>:8080` in a browser **on your home network**.

### The settings you must fill in (`.env`)

| Setting | What to put |
|---|---|
| `IMMICH_URL` | The address of your Immich server, e.g. `http://192.168.1.50:2283` |
| `IMMICH_API_KEY` | The key from step 1 |
| `SESSION_SECRET` | Any long random text (e.g. the output of `openssl rand -hex 32`) |
| `AUTH_MODE` | `immich` (log in with your Immich email + password) or `local` |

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
| **Manual** | Thumbnails of the manual album. Click one to open the editor: drag the line across the picture to compare before and after, pick a look, and adjust Light, Colour and Film finish. Tick several pictures to process them all with the current settings. |
| **Video** | Videos from the manual album. Click one to pick a look and adjust Light, Colour and Film finish while you watch a frame (drag the time slider to choose which one). "Hold for before" shows the frame without the look, "▶ 4-second preview" renders a short clip so you can judge grain and motion. **Render** runs in the background with a progress bar, time left and Cancel. A switch decides whether videos in the auto album are rendered with the ★ look too (on by default). |
| **Favourite** | The favourite settings: a look plus Light, Colour and Film finish (grain, vignette). They are used for everything in the auto album (photos and videos) and are the starting values of the photo and video editors, so changing the favourite changes the defaults. A preview shows them on a picture from the manual album; nothing changes until **Save favourite**. In the photo editor, **★ Save as favourite** saves the current look and sliders the same way. |
| **Compare** | A grid of your pictures × every LUT, to help you choose a favourite. Click ★ to make that look the favourite (the other favourite settings stay). |
| **LUTs** | The built-in looks plus your own. Upload `.cube` files or HaldCLUT `.png` files (e.g. the free RawTherapee film simulation collection). ★ = the favourite look (changing it keeps the favourite's grain and other settings). Each look has a default **strength** (see "Log LUTs and strength" below). |
| **History** | Everything processed. **Undo** moves the JPEG to the Immich trash and puts the RAW back into the manual album, so you can redo it. |
| **Activity** | Connection status, pause/resume automatic processing, "check now", and the log. |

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
* **Not sure**: the LUT is uploaded as a normal LUT, then a window shows the picture without the LUT and the
  results as Normal, Cineon and LogC3 side by side. Pick the one that looks like a normal photo.

If the file name contains 2383, 2393, 3510, 3513, PFE, Cineon or LogC, a hint says it may be a log LUT,
unless the file's comments say its input is display-referred, sRGB or Rec.709. LUT Studio never chooses for you.
S-Log3, V-Log and other camera log formats are not supported.

**Exposure lift:** LUT Studio suggests an EV (−2 to +2) that keeps 18 % grey at the same brightness through the
converted LUT. Adjust it with the slider and the live before/after preview.

**Change input type:** every uploaded `.cube` has a **Change input type** button on the LUTs page. LUT Studio keeps
the original file (`data/luts/originals/`), so you can change the type or EV later without uploading again;
it always converts from the original, so changes never stack. Converted looks show a "Converted: Cineon" or
"Converted: LogC3" badge.

**Strength (0–100 %):** blends the look with the picture without it. Each look has a saved default
(built-in and normal looks 100 %, converted looks start at 70 %), set with the **Strength** /
**Change input type** button on the LUTs page. Automatic runs, previews and the Compare grid use that default.
The photo and video editors start at it, and their Strength slider changes it just for that run.

**Good to know**

* RAWs get a *neutral* conversion: the camera's white balance and no automatic brightening, so
  every picture keeps its own character. If everything comes out too dark, set
  `BASE_EXPOSURE_EV=0.5` in `.env` and run `./update.sh`.
* Automatic runs use the whole favourite: look and sliders. **Reset** in the editors goes back to the favourite's values.
* Each picture is processed only once. Use **Undo** to redo it.
* JPEGs and HEICs (e.g. from a phone) work too, but RAW gives the best results.
* In the editor, tap or click anywhere on the picture to move the before/after line there; double-click
  puts it back in the middle.
* Film finish presets (Clean, Subtle, Film, Disposable) set grain and vignette in one tap.
* ↺ next to a slider, or double-clicking it, puts it back to 0. The value turns amber when it is not 0.
* **Videos:** rendered on the CPU with ffmpeg (no GPU needed), at low priority so Immich stays responsive.
  Expect very roughly real time to 3× the clip length for 1080p, and longer for 4K. Resolution, frame
  rate and sound are kept; the result is an H.264 MP4 (`VIDEO_CODEC=hevc` for smaller files).
  iPhone HDR videos (HLG / Dolby Vision) are tone-mapped to normal video, because the looks are made for
  normal (SDR) pictures. If they come out too dark or bright, change `VIDEO_HDR_NPL` (lower = brighter).
  Date, GPS and camera tags are copied. The colour maths is the same as for photos; grain on video
  is moving film grain, so it can look a little different from the still grain.
* Short messages ("Started…", errors) appear at the bottom of the page and fade away by themselves.
* The page works on a phone too: the tabs sit in a row under the title and the History list turns into cards.
  Opening a picture on a phone shows a full-screen editor with the settings in tabs below the picture;
  "‹ Album" or the phone's back button returns to the album.

## 5. Updating to a new version

1. Replace the program files with the new version (keep your `.env` and the `data/` folder:
   they hold your settings, your uploaded LUTs and the history).
2. Run `./update.sh`.
3. The new version number appears in the page header. `CHANGELOG.md` lists what changed.

If you keep the folder in git: `git pull && ./update.sh`.

**Going back to an older version:** put the old files back and run `./update.sh` again.
Older images also stay on the machine as `immich-lut-studio:<version>`.

## 6. Backup

Back up the `data/` folder. It contains `state.db` (history, favourite, settings, per-look input type and strength)
and `luts/` (your uploaded LUTs; `luts/originals/` keeps the files as you uploaded them). The `data/cache/` and `data/video/` folders can be deleted at any time
(`data/video/` holds up to `VIDEO_CACHE_MAX` downloaded videos while you edit, plus renders in progress,
so leave some free disk space for big 4K clips).

## 7. Troubleshooting

* **"Immich unreachable"** → check `IMMICH_URL` from inside the container:
  `docker exec immich-lut-studio python -c "import os,requests;print(requests.get(os.environ['IMMICH_URL']+'/api/server/ping').text)"`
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
the key secret: it lives only in `.env` on the VM, is never shown in the web page and never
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

## Roadmap

* Multi-user: let other Immich users on the server use LUT Studio with their own albums,
  favourites and history (each with their own API key).
* Optional grain / vignette / exposure settings for automatic runs.

## Versioning

The version lives in `VERSION` and follows *major.minor.patch*:
patch = fixes, minor = new features, major = changes that need you to do something
(for example new required settings). Every release is listed in `CHANGELOG.md`.
