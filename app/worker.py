"""Background worker: one job at a time, plus the album watcher."""
import json
import os
import queue
import tempfile
import threading
import time
import traceback
import uuid

import numpy as np
from collections import OrderedDict
from datetime import datetime

from . import config, db, look, luts, processing, recipes, tools
from .immich import OUTPUT_DEVICE_ID, UUID_RE, client

_jobs = OrderedDict()
_jobs_lock = threading.Lock()
_queue = queue.Queue()
_state = {"busy": False, "last_auto_run": None, "next_auto_run": None}
# The photo being rendered right now (Progress page): job id, item, stage, start time.
_now = {}


# ---------------- helpers ----------------
def _is_image(asset):
    return asset.get("type", "IMAGE") == "IMAGE"


def _taken_date(asset):
    for value in (
        asset.get("localDateTime"),
        (asset.get("exifInfo") or {}).get("dateTimeOriginal"),
        asset.get("fileCreatedAt"),
    ):
        if value:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                continue
    return datetime.now()


# ---------------- access scope ----------------
# LUT Studio may only touch pictures that are in one of its two input albums
# (plus its own outputs, for undo). Immich API keys cannot be limited to
# albums, so this check is the boundary: every route and every download goes
# through it.
class OutOfScope(Exception):
    pass


_scope = {"auto": frozenset(), "manual": frozenset(), "ts": 0.0}
_scope_lock = threading.Lock()
SCOPE_TTL = 15  # seconds a membership list may be reused for previews/thumbnails


def input_scope(fresh=False):
    """Asset ids currently in the auto and manual input albums."""
    with _scope_lock:
        if fresh or time.time() - _scope["ts"] > SCOPE_TTL:
            auto = client.album_assets(client.ensure_album(config.AUTO_ALBUM))
            manual = client.album_assets(client.ensure_album(config.MANUAL_ALBUM))
            _scope.update(auto=frozenset(a["id"] for a in auto),
                          manual=frozenset(a["id"] for a in manual), ts=time.time())
        return dict(_scope)


def require_input(asset_id, albums=("auto", "manual"), fresh=False):
    """Raise OutOfScope unless the picture is in one of the given input albums."""
    scope = input_scope(fresh)
    if not any(asset_id in scope[a] for a in albums):
        if not fresh:  # maybe it was added a moment ago
            scope = input_scope(fresh=True)
        if not any(asset_id in scope[a] for a in albums):
            db.log(f"Refused access to {asset_id}: not in the input album(s)", "warning")
            raise OutOfScope(f"This photo is no longer in '{config.MANUAL_ALBUM}' or '{config.AUTO_ALBUM}' "
                             "(finished photos leave it). Add a photo to the manual album in Immich and reload.")


def thumbnail(asset_id, size):
    require_input(asset_id)
    return client.thumbnail(asset_id, size)


def album_name_for(asset):
    return f"{config.FINISHED_ALBUM_PREFIX}{_taken_date(asset).strftime('%Y-%m-%d')}"


def _cache_path(asset_id):
    if not UUID_RE.fullmatch(asset_id):
        raise ValueError("Bad asset id")
    return config.safe_join(config.CACHE_DIR, asset_id)


def fetch_original(asset_id):
    """Download the original once and keep a small on-disk cache.
    Only pictures in an input album can be downloaded."""
    require_input(asset_id)
    path = _cache_path(asset_id)
    with _asset_lock(asset_id):  # one download per picture, even with parallel requests
        if not os.path.exists(path):
            client.download_original(asset_id, path)
            files = sorted(
                (os.path.join(config.CACHE_DIR, f) for f in os.listdir(config.CACHE_DIR)
                 if not f.endswith(".part")),
                key=os.path.getmtime,
            )
            for old in files[:-config.CACHE_MAX_FILES]:
                if old != path:
                    try:
                        os.remove(old)
                    except OSError:
                        pass
        else:
            os.utime(path)
    return path


def drop_cached(asset_id):
    try:
        os.remove(_cache_path(asset_id))
    except (OSError, ValueError):
        pass
    with _preview_lock:
        _previews.pop(asset_id, None)
    if _full["id"] == asset_id:
        _full.update(id=None, lin=None)


def clear_cache():
    """Remove every cached original (done at startup)."""
    for f in os.listdir(config.CACHE_DIR):
        try:
            os.remove(os.path.join(config.CACHE_DIR, f))
        except OSError:
            pass


def decode_original(asset_id, half_size=False):
    """Decode the cached original -> (linear image, full-size (h, w)).
    If the cached copy is broken, download it again once."""
    try:
        return processing.decode_info(fetch_original(asset_id), half_size=half_size)
    except Exception as first:
        db.log(f"Could not read cached original {asset_id} ({first}); downloading again", "warning")
        drop_cached(asset_id)
        return processing.decode_info(fetch_original(asset_id), half_size=half_size)


_isos = OrderedDict()


def photo_iso(asset_id):
    """ISO from the cached original's metadata (remembered per photo), or None."""
    if asset_id not in _isos:
        _isos[asset_id] = processing.read_iso(fetch_original(asset_id))
        while len(_isos) > 500:
            _isos.popitem(last=False)
    return _isos[asset_id]


_lens = OrderedDict()


def lens_profile(asset_id):
    """The camera's own lens correction from the cached RAW original (remembered), or None."""
    if asset_id not in _lens:
        _lens[asset_id] = processing.read_lens_profile(fetch_original(asset_id))
        while len(_lens) > 500:
            _lens.popitem(last=False)
    return _lens[asset_id]


def lens_for(asset_id, s):
    """Lens profile to apply for these settings (None when off or the photo has none)."""
    return lens_profile(asset_id) if s["lens"]["auto"] else None


# ---------------- preview cache ----------------
_previews = OrderedDict()
_preview_lock = threading.Lock()
_asset_locks = {}
_asset_locks_guard = threading.Lock()
PREVIEW_SIDE = 1600


def _asset_lock(asset_id):
    with _asset_locks_guard:
        return _asset_locks.setdefault(asset_id, threading.RLock())


def preview_base(asset_id):
    """(linear image of at most PREVIEW_SIDE, full-size (h, w) of the photo)."""
    require_input(asset_id)
    # The lock makes parallel previews of the same picture wait for one decode.
    with _asset_lock(asset_id):
        with _preview_lock:
            if asset_id in _previews:
                _previews.move_to_end(asset_id)
                return _previews[asset_id]
        lin, full = decode_original(asset_id, half_size=True)
        lin = processing.resize_linear(lin, PREVIEW_SIDE)
        with _preview_lock:
            _previews[asset_id] = (lin, full)
            while len(_previews) > 12:
                _previews.popitem(last=False)
        return lin, full


def resolve(settings, lut_id=None):
    """Complete settings with the LUT's default strength filled in, plus the loaded LUT.
    Raises ValueError if the LUT is missing (never falls back to another LUT)."""
    s = look.clean(settings, lut_id)
    lut = None
    if s["lut"]:
        try:
            lut = luts.load(s["lut"])
        except Exception:
            raise ValueError(f"LUT '{look.summary(look.clean({'lut': s['lut']}))}' is missing")
        if s["strength"] is None:
            s["strength"] = luts.default_strength(s["lut"])
    return s, lut


def final_size(full, s):
    """Size info of the finished JPEG: photo (w, h), final (w, h) with border, extra from the format."""
    fh, fw = full
    info = {"photo": (fw, fh), "final": (fw, fh), "extra": (0, 0)}
    if look.has_border(s):
        L = processing.border_layout(fw, fh, s["border"])
        info.update(final=(L["width"], L["height"]), extra=(L["extra_x"], L["extra_y"]))
    return info


def geometry(lin, full, s, cam=None):
    """Crop / rotate / lens correction -> (image, full size of the cropped photo)."""
    return tools.apply_geometry(lin, s, cam), tools.geo_frame(full, s)


def render_preview(asset_id, settings, max_side, before=False):
    """Preview JPEG + size info. Exactly the processing of the final file, on a smaller copy."""
    base, full = preview_base(asset_id)
    lin = processing.resize_linear(base, max_side)
    if before:  # the untouched photo, same crop and border so before/after line up
        settings = settings or {}
        s = look.clean({"border": settings.get("border"), "crop": settings.get("crop"),
                        "rotate": settings.get("rotate"), "lens": settings.get("lens")})
        lin, full = geometry(lin, full, s, lens_for(asset_id, s))
        return processing.jpeg_bytes(processing.render(lin, None, s, frame=full)), final_size(full, s)
    s, lut = resolve(settings)
    cam = lens_for(asset_id, s)
    lin, full = geometry(lin, full, s, cam)
    iso = photo_iso(asset_id)
    rgb = processing.render(lin, lut, s, seed=processing.seed_for(asset_id), frame=full, iso=iso)
    info = final_size(full, s)
    info["iso"] = iso
    info["denoise"] = processing.denoise_amount(s["denoise"], iso)
    info["lens_auto"] = bool(cam)
    return processing.jpeg_bytes(rgb), info


_full = {"id": None, "lin": None, "geo": None, "glin": None}
_full_lock = threading.Lock()


def full_res(asset_id, s=None):
    """Full-size decode of one picture for 100 % views (only the last one is kept),
    with the crop / rotation / lens correction of s (the last one is kept too)."""
    require_input(asset_id)
    with _full_lock:
        if _full["id"] != asset_id:
            _full.update(id=None, lin=None, geo=None, glin=None)
            lin, _ = decode_original(asset_id)
            _full.update(id=asset_id, lin=lin)
        cam = lens_for(asset_id, s) if s is not None else None
        if s is None or not (look.has_geometry(s) or cam):
            return _full["lin"]
        key = json.dumps([look.geometry_only(s), cam], sort_keys=True)
        if _full["geo"] != key:
            _full.update(geo=None, glin=None)
            _full.update(geo=key, glin=tools.apply_geometry(_full["lin"], s, cam))
        return _full["glin"]


def render_crop(asset_id, settings, cx, cy, w=900, h=640, before=False):
    """100 % view: a crop of the full-size result around (cx, cy) (0..1), without border."""
    s, lut = resolve(settings)
    lin = full_res(asset_id, s)
    fh, fw = lin.shape[:2]
    w, h = min(w, fw), min(h, fh)
    x0 = int(min(max(0, cx * fw - w / 2), fw - w))
    y0 = int(min(max(0, cy * fh - h / 2), fh - h))
    crop = lin[y0:y0 + h, x0:x0 + w]
    if before:
        return processing.jpeg_bytes(processing.render(crop, None, None, border=False), 92)
    base, _ = preview_base(asset_id)
    base = tools.apply_geometry(base, s, lens_for(asset_id, s))
    rgb = processing.render(crop, lut, s, seed=processing.seed_for(asset_id), frame=(fh, fw),
                            region=(x0, y0, x0 + w, y0 + h), context=base, border=False,
                            iso=photo_iso(asset_id))
    return processing.jpeg_bytes(rgb, 92)


def render_trial(asset_id, lut, params, max_side):
    """Preview with an in-memory LUT (LUT settings dialog). asset_id None = built-in test chart."""
    if asset_id:
        base, full = preview_base(asset_id)
        lin = processing.resize_linear(base, max_side)
    else:
        lin, full = test_chart(), None
    return processing.jpeg_bytes(processing.render(lin, lut, params, seed=7, frame=full))


_chart = None


def test_chart():
    """A small linear-light test picture: grey ramp, skin, sky, foliage and colour patches."""
    global _chart
    if _chart is None:
        h, w = 360, 640
        img = np.zeros((h, w, 3), np.float32)
        ramp = np.linspace(0, 1, w, dtype=np.float32) ** 2.2
        img[:90] = ramp[None, :, None]
        sky = np.linspace(0, 1, 90, dtype=np.float32)[:, None, None]
        img[90:180] = (np.array([0.10, 0.22, 0.55]) * (1 - sky) + np.array([0.45, 0.55, 0.70]) * sky)
        patches = [(0.45, 0.30, 0.22), (0.18, 0.18, 0.18), (0.12, 0.20, 0.06), (0.55, 0.10, 0.06),
                   (0.06, 0.25, 0.08), (0.05, 0.08, 0.40), (0.70, 0.55, 0.12), (0.30, 0.12, 0.35),
                   (0.90, 0.90, 0.88), (0.03, 0.03, 0.03), (0.60, 0.35, 0.20), (0.20, 0.30, 0.40)]
        pw = w // 6
        for i, c in enumerate(patches):
            y0 = 180 + (i // 6) * 90
            x0 = (i % 6) * pw
            img[y0:y0 + 90, x0:x0 + pw] = c
        _chart = img
    return _chart


# ---------------- processing ----------------
def _delete_output(output_id):
    """Move a LUT Studio result to the Immich trash (never anything LUT Studio didn't upload)."""
    out = client.asset(output_id)
    if out.get("deviceId") != OUTPUT_DEVICE_ID:
        raise OutOfScope(f"{output_id} was not uploaded by LUT Studio, not deleting it")
    client.delete_assets([output_id])


def process_asset(raw_id, settings, mode, source_album_id, reprocess=False, recipe=None, set_id=None):
    """Render one photo at full size with the shared pipeline, upload it, sort it into the day
    album and record a copy of the settings used. With reprocess, an earlier result is
    replaced, but only after the new one was uploaded."""
    # Always a fresh check against the album this run takes pictures from.
    require_input(raw_id, (mode if mode in ("auto", "manual") else "manual",), fresh=True)
    old = db.get_processed(raw_id)
    if old and not reprocess:
        db.log(f"Skipped {raw_id}: already processed (undo it first, or tick reprocess)", "info")
        return "skipped", None
    asset = client.asset(raw_id)
    if not _is_image(asset):
        db.log(f"Skipped {asset.get('originalFileName')}: not a photo", "info")
        return "skipped", None
    name = asset.get("originalFileName") or f"{raw_id}.jpg"
    s, lut = resolve(settings)
    if _now.get("item") is not None and _now["item"].get("id") == raw_id:
        _now["item"]["name"] = name

    _stage("Downloading and developing")
    lin, _ = decode_original(raw_id)
    cam = lens_for(raw_id, s)
    if look.has_geometry(s) or cam:
        _stage("Cropping and straightening" if look.has_geometry(s) else "Correcting the lens")
        lin = tools.apply_geometry(lin, s, cam)
    src = fetch_original(raw_id)
    _stage("Applying the look")
    rgb8 = processing.render(lin, lut, s, seed=processing.seed_for(raw_id), iso=photo_iso(raw_id))
    del lin

    out_name = processing.output_name(name)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, out_name)
        size = (rgb8.shape[1], rgb8.shape[0])
        _stage("Saving the JPEG")
        processing.save_jpeg(rgb8, out)
        del rgb8
        try:
            processing.copy_metadata(src, out, size)
        except Exception as e:  # keep going, the picture itself is fine
            db.log(f"Metadata copy failed for {name}: {e}", "warning")
        created = asset.get("fileCreatedAt") or datetime.now().isoformat()
        _stage("Uploading to Immich")
        new_id = client.upload(out, out_name, created)

    album = album_name_for(asset)
    album_id = client.ensure_album(album)
    client.add_to_album(album_id, [new_id])
    if old:  # reprocess: the new file is safely in Immich, now retire the old one
        try:
            _delete_output(old["output_id"])
        except Exception as e:
            db.log(f"Reprocess: could not move the earlier result of {name} to the trash ({e})", "warning")
    if source_album_id:
        client.remove_from_album(source_album_id, [raw_id])
    db.add_processed(raw_id, new_id, album_id, album, s["lut"], mode, s, out_name)
    db.set_processed_extra(raw_id, recipe, set_id)
    drop_cached(raw_id)  # don't keep a copy of the original once it's done
    db.log(f"{mode.capitalize()}: {name} -> {out_name} ({look.summary(s)}) in album '{album}'"
           + (" · replaced the earlier result" if old else ""))
    return "done", new_id


_last_warn = {"msg": None, "ts": 0.0}


def _warn_once(msg, level="warning"):
    """Log a waiting/blocked message at most once an hour (the album is checked every 5 min)."""
    if msg != _last_warn["msg"] or time.time() - _last_warn["ts"] > 3600:
        db.log(msg, level)
        _last_warn.update(msg=msg, ts=time.time())


def favourite_for_auto(count, what="picture(s)"):
    """The favourite recipe if automatic runs may use it, else None (reason logged)."""
    fav = recipes.favorite()
    if not fav:
        _warn_once(f"{count} {what} waiting in '{config.AUTO_ALBUM}', but no favourite recipe is set. "
                   "Pick one on the Recipes page.")
        return None
    lut_id = fav["settings"]["lut"]
    if not recipes.lut_exists(lut_id):
        _warn_once(f"Automatic run stopped: the favourite recipe '{fav['name']}' uses the LUT "
                   f"'{lut_id.split(':', 1)[-1]}', which is missing. {count} {what} wait in "
                   f"'{config.AUTO_ALBUM}'. Upload the LUT again or pick another favourite recipe.", "error")
        return None
    return fav


def auto_pass(job=None):
    if not db.get_setting("auto_enabled", True):
        return
    album_id = client.ensure_album(config.AUTO_ALBUM)
    assets = [a for a in client.album_assets(album_id) if _is_image(a)]
    done = db.processed_ids()
    todo = [a for a in assets if a["id"] not in done]
    # Already processed pictures just get taken out of the album.
    leftovers = [a["id"] for a in assets if a["id"] in done]
    if leftovers:
        client.remove_from_album(album_id, leftovers)
    if not todo:
        return
    fav = favourite_for_auto(len(todo))
    if not fav:
        return
    db.log(f"Auto run: {len(todo)} new picture(s) in '{config.AUTO_ALBUM}' with recipe '{fav['name']}'")
    job = job if job is not None else _new_job("auto", 0, "Auto album check")
    _track(job, [(a["id"], a.get("originalFileName")) for a in todo])
    job["label"] = f"Auto: {len(todo)} picture(s) · {fav['name']}"
    for i, a in enumerate(todo):
        try:
            # Automatic runs use the whole favourite recipe.
            _run_item(job, i, lambda: process_asset(a["id"], fav["settings"], "auto", album_id, recipe=fav["name"]))
        except Exception as e:
            job["errors"] += 1
            db.log(f"Auto: failed on {a.get('originalFileName', a['id'])}: {e}", "error")


def undo(raw_id):
    row = db.get_processed(raw_id)
    if not row:
        raise ValueError("Nothing to undo for this picture")
    try:
        # Only ever delete a picture that LUT Studio uploaded itself.
        _delete_output(row["output_id"])
    except Exception as e:
        db.log(f"Undo: could not delete output in Immich ({e}); removing the record anyway", "warning")
    db.delete_processed(raw_id)
    # Put the original back into the manual album so it can be redone.
    try:
        client.add_to_album(client.ensure_album(config.MANUAL_ALBUM), [raw_id])
    except Exception as e:
        db.log(f"Undo: could not re-add original to manual album: {e}", "warning")
    db.log(f"Undo: removed {row['filename']} (moved to Immich trash). "
           f"Original is back in '{config.MANUAL_ALBUM}'.")


# ---------------- job queue ----------------
def _new_job(kind, total, label):
    job = {"id": uuid.uuid4().hex[:8], "kind": kind, "label": label, "status": "queued",
           "done": 0, "total": total, "errors": 0, "created": db.now()}
    with _jobs_lock:
        _jobs[job["id"]] = job
        while len(_jobs) > 50:
            _jobs.popitem(last=False)
    return job


def _stage(text):
    if _now:
        _now["stage"] = text


def _track(job, ids_names):
    """Give a job its list of photos, so the Progress page can show the queue."""
    job["items"] = [{"id": i, "name": n, "status": "waiting", "secs": None, "error": None} for i, n in ids_names]
    job["total"] = len(job["items"])


def _run_item(job, idx, fn):
    """Run one photo of a job, keeping its status, time and the current stage up to date.
    Returns fn's result; a failure is recorded on the item and raised again."""
    it = job["items"][idx]
    it["status"] = "running"
    t0 = time.time()
    _now.clear()
    _now.update(job=job["id"], item=it, stage="Starting", started=t0)
    try:
        res = fn()
        it["status"] = res[0] if isinstance(res, tuple) and res[0] == "skipped" else "done"
        return res
    except Exception as e:
        it["status"] = "failed"
        it["error"] = str(e)[:300]
        raise
    finally:
        it["secs"] = round(time.time() - t0, 1)
        job["done"] = idx + 1
        _now.clear()


def submit_manual(asset_ids, settings, recipe=None):
    job = _new_job("manual", len(asset_ids), f"Manual: {len(asset_ids)} picture(s)")
    _track(job, [(i, None) for i in asset_ids])
    _queue.put((job, lambda: _run_manual(job, asset_ids, settings, recipe)))
    return job


def submit_auto():
    job = _new_job("auto", 0, "Auto album check")
    _queue.put((job, lambda: auto_pass(job)))
    return job


def _run_manual(job, asset_ids, settings, recipe):
    album_id = client.ensure_album(config.MANUAL_ALBUM)
    for i, raw_id in enumerate(asset_ids):
        try:
            _run_item(job, i, lambda: process_asset(raw_id, settings, "manual", album_id, recipe=recipe))
        except Exception as e:
            job["errors"] += 1
            db.log(f"Manual: failed on {job['items'][i]['name'] or raw_id}: {e}", "error")


# ---------------- Apply to set ----------------
def submit_set(items, reprocess, label):
    """items: [{asset_id, name, settings}] (each photo's own complete settings)."""
    set_id = uuid.uuid4().hex[:10]
    db.add_set(set_id, label, reprocess, items)
    _queue_set(set_id, [it["asset_id"] for it in items])
    return db.get_set(set_id)


def _queue_set(set_id, asset_ids):
    job = _new_job("set", len(asset_ids), f"Set: {len(asset_ids)} picture(s)")
    job["set_id"] = set_id
    names = {it["asset_id"]: it.get("name") for it in db.get_set(set_id)["items"]}
    _track(job, [(i, names.get(i)) for i in asset_ids])
    _queue.put((job, lambda: _run_set(job, set_id, asset_ids)))
    return job


def _run_set(job, set_id, asset_ids):
    st = db.get_set(set_id)
    items = {it["asset_id"]: it for it in st["items"]}
    db.set_status(set_id, "running")
    album_id = client.ensure_album(config.MANUAL_ALBUM)
    for n, aid in enumerate(asset_ids):
        it = items.get(aid)
        if not it:
            job["items"][n]["status"] = "skipped"
            job["done"] = n + 1
            continue
        db.update_set_item(set_id, aid, "running")
        try:
            # One failed photo never stops the others.
            res, out_id = _run_item(job, n, lambda: process_asset(
                aid, it["settings"], "manual", album_id, reprocess=st["reprocess"],
                recipe=it["settings"].get("_recipe"), set_id=set_id))
            db.update_set_item(set_id, aid, "done" if res == "done" else "skipped",
                               None if res == "done" else "Already processed (tick reprocess to replace it)",
                               out_id)
        except Exception as e:
            job["errors"] += 1
            db.update_set_item(set_id, aid, "failed", str(e)[:300])
            db.log(f"Set: failed on {it.get('name') or aid}: {e}", "error")
    final = db.get_set(set_id)
    n_fail = sum(i["status"] == "failed" for i in final["items"])
    db.set_status(set_id, "finished with errors" if n_fail else "finished")
    db.log(f"Set {st['label']}: {sum(i['status'] == 'done' for i in final['items'])} done, "
           f"{n_fail} failed, {sum(i['status'] == 'skipped' for i in final['items'])} skipped")


def retry_set(set_id):
    st = db.get_set(set_id)
    if not st:
        raise ValueError("Unknown set")
    failed = [i["asset_id"] for i in st["items"] if i["status"] == "failed"]
    if not failed:
        raise ValueError("Nothing failed in this set")
    for aid in failed:
        db.update_set_item(set_id, aid, "queued")
    db.set_status(set_id, "queued")
    return _queue_set(set_id, failed)


def undo_set(set_id):
    """Undo every photo of the set that is still processed by this set."""
    st = db.get_set(set_id)
    if not st:
        raise ValueError("Unknown set")
    n = 0
    for it in st["items"]:
        if it["status"] != "done":
            continue
        row = db.get_processed(it["asset_id"])
        if row and row.get("set_id") != set_id:
            continue  # processed again since (another set or run): leave that result alone
        if row:
            try:
                undo(it["asset_id"])
                n += 1
            except Exception as e:
                db.log(f"Undo set: {it.get('name')}: {e}", "error")
                continue
        db.update_set_item(set_id, it["asset_id"], "undone")
    db.set_status(set_id, "undone")
    db.log(f"Undo set {st['label']}: {n} picture(s) reverted")
    return n


def jobs():
    with _jobs_lock:
        return list(reversed(_jobs.values()))


def state():
    return dict(_state, queue=_queue.qsize())


def progress():
    """What the worker is doing: the running job (with its photos), jobs waiting behind it,
    the last finished jobs, the photo being rendered and the average time per photo."""
    with _jobs_lock:
        all_jobs = list(_jobs.values())
    def brief(j):
        return {k: j.get(k) for k in ("id", "kind", "label", "status", "done", "total", "errors", "created",
                                     "progress", "set_id")}
    running = [j for j in all_jobs if j["status"] == "running"]
    times = [it["secs"] for j in reversed(all_jobs) for it in j.get("items", [])
             if it["status"] == "done" and it["secs"]][:20]
    cur, now = None, dict(_now)  # copy: the worker thread changes it
    it = now.get("item")
    if it is not None:
        cur = {"job": now.get("job"), "id": it["id"], "name": it.get("name"), "stage": now.get("stage"),
               "secs": round(time.time() - now.get("started", time.time()), 1)}
    finished = [j for j in reversed(all_jobs) if j["status"] not in ("running", "queued")
                and (j.get("total") or j["kind"] not in ("auto", "video"))]
    return {
        "running": [dict(brief(j), items=j.get("items", [])) for j in running],
        "queued": [brief(j) for j in all_jobs if j["status"] == "queued"],
        "recent": [dict(brief(j), items=j.get("items", [])) for j in finished[:5]],
        "current": cur,
        "avg_secs": round(sum(times) / len(times), 1) if times else None,
        "busy": _state["busy"],
        "auto_enabled": db.get_setting("auto_enabled", True),
        "auto_album": config.AUTO_ALBUM,
        "next_auto_run": _state["next_auto_run"],
        "now": time.time(),
    }


def _worker_loop():
    while True:
        job, fn = _queue.get()
        _state["busy"] = True
        job["status"] = "running"
        try:
            fn()
            job["status"] = "finished" if not job["errors"] else "finished with errors"
        except Exception as e:
            job["status"] = "failed"
            db.log(f"Job failed: {e}", "error")
            traceback.print_exc()
        finally:
            _state["busy"] = False


def _watch_loop():
    time.sleep(5)
    while True:
        if config.needs_setup():  # first-run setup not done yet
            time.sleep(10)
            continue
        _state["last_auto_run"] = db.now()
        submit_auto()
        _state["next_auto_run"] = time.time() + config.POLL_SECONDS
        time.sleep(config.POLL_SECONDS)


def start():
    threading.Thread(target=_worker_loop, daemon=True, name="worker").start()
    threading.Thread(target=_watch_loop, daemon=True, name="watcher").start()
