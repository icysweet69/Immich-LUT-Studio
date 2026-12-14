# Immich LUT Studio

A small self-hosted add-on for [Immich](https://immich.app) that gives your RAW photos a
warm film / disposable-camera look.

* **Automatic:** drop pictures into the album **"To Be Processed (Auto)"**. Every few minutes
  LUT Studio develops them with your **favourite LUT** and puts the JPEG into an album named after
  the day the photo was taken (for example `2026-12-14`).
* **Manual:** drop pictures into **"To Be Processed (Manual)"** and work on them in the web page.
  You can pick a LUT, set exposure, white balance, grain and vignette with sliders, and drag a
  before/after split.
* Your **RAW originals are never changed.** They stay in your library and only leave the
  "to be processed" album.
* Finished JPEGs are full resolution and keep **all original metadata** (date, camera, GPS).
  They sit next to the RAW in your timeline.

Current version: see `VERSION` (also shown in the web page header and on the login page).

---

## 1. What you need

* A Linux machine (or VM) with Docker that can reach your Immich server, usually the one that runs Immich.
* Docker with the compose plugin (`docker compose version` should work).
* An **Immich API key**: in Immich, open *Account Settings → API Keys → New API Key*.
  Give it these permissions (or simply "all"):
  `album.read`, `album.create`, `albumAsset.create`, `albumAsset.delete`,
  `asset.read`, `asset.view`, `asset.download`, `asset.upload`, `asset.delete`, `user.read`.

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
| **Manual** | Thumbnails of the manual album. Click one to open the editor with the before/after split and sliders. Tick several to process them all with the current settings. |
| **Compare** | A grid of your pictures × every LUT, to help you choose a favourite. Click ★ to make one the favourite. |
| **LUTs** | The built-in looks plus your own. Upload `.cube` files or HaldCLUT `.png` files (e.g. the free RawTherapee film simulation collection). ★ = used for automatic runs. |
| **History** | Everything processed. **Undo** moves the JPEG to the Immich trash and puts the RAW back into the manual album, so you can redo it. |
| **Activity** | Connection status, pause/resume automatic processing, "check now", and the log. |

**Built-in looks (all on the warm side):** Disposable Flash (the default favourite),
Warm Portrait 400, Golden Hour 200, Honey Expired, Sunset Fade, Warm Vivid 100,
Amber Night 800, Warm Mono 400. These are original looks made for this tool.

**Good to know**

* RAWs get a *neutral* conversion: the camera's white balance and no automatic brightening, so
  every picture keeps its own character. If everything comes out too dark, set
  `BASE_EXPOSURE_EV=0.5` in `.env` and run `./update.sh`.
* Automatic runs use the LUT only for now. The sliders are for manual runs.
* Each picture is processed only once. Use **Undo** to redo it.
* JPEGs and HEICs (e.g. from a phone) work too, but RAW gives the best results.

## 5. Updating to a new version

1. Replace the program files with the new version (keep your `.env` and the `data/` folder:
   they hold your settings, your uploaded LUTs and the history).
2. Run `./update.sh`.
3. The new version number appears in the page header. `CHANGELOG.md` lists what changed.

If you keep the folder in git: `git pull && ./update.sh`.

**Going back to an older version:** put the old files back and run `./update.sh` again.
Older images also stay on the machine as `immich-lut-studio:<version>`.

## 6. Backup

Back up the `data/` folder. It contains `state.db` (history, favourite, settings) and `luts/`
(your uploaded LUTs). The `data/cache/` folder can be deleted at any time.

## 7. Troubleshooting

* **"Immich unreachable"** → check `IMMICH_URL` from inside the container:
  `docker exec immich-lut-studio python -c "import os,requests;print(requests.get(os.environ['IMMICH_URL']+'/api/server/ping').text)"`
* **401/403 errors in the log** → the API key is missing a permission (see step 1).
* **Logs:** `docker logs -f immich-lut-studio`

## Roadmap

* Multi-user: let other Immich users on the server use LUT Studio with their own albums,
  favourites and history (each with their own API key).
* Optional grain / vignette / exposure settings for automatic runs.

## Versioning

The version lives in `VERSION` and follows *major.minor.patch*:
patch = fixes, minor = new features, major = changes that need you to do something
(for example new required settings). Every release is listed in `CHANGELOG.md`.
