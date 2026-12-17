"""Background worker: one job at a time, plus the album watcher."""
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

from . import config, db, luts, processing
from .immich import OUTPUT_DEVICE_ID, client

_jobs = OrderedDict()
_jobs_lock = threading.Lock()
_queue = queue.Queue()
_state = {"busy": False, "last_auto_run": None, "next_auto_run": None}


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
            raise OutOfScope("This picture is not in a LUT Studio input album")


def thumbnail(asset_id, size):
    require_input(asset_id)
    return client.thumbnail(asset_id, size)


def album_name_for(asset):
    return f"{config.FINISHED_ALBUM_PREFIX}{_taken_date(asset).strftime('%Y-%m-%d')}"


def _cache_path(asset_id):
    return os.path.join(config.CACHE_DIR, asset_id)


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
    except OSError:
        pass
    with _preview_lock:
        _previews.pop(asset_id, None)


def clear_cache():
    """Remove every cached original (done at startup)."""
    for f in os.listdir(config.CACHE_DIR):
        try:
            os.remove(os.path.join(config.CACHE_DIR, f))
        except OSError:
            pass


def decode_original(asset_id, half_size=False):
    """Decode the cached original; if the cached copy is broken, download it again once."""
    try:
        return processing.decode(fetch_original(asset_id), half_size=half_size)
    except Exception as first:
        db.log(f"Could not read cached original {asset_id} ({first}); downloading again", "warning")
        drop_cached(asset_id)
        return processing.decode(fetch_original(asset_id), half_size=half_size)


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
    require_input(asset_id)
    # The lock makes parallel previews of the same picture wait for one decode.
    with _asset_lock(asset_id):
        with _preview_lock:
            if asset_id in _previews:
                _previews.move_to_end(asset_id)
                return _previews[asset_id]
        lin = decode_original(asset_id, half_size=True)
        lin = processing.resize_linear(lin, PREVIEW_SIDE)
        with _preview_lock:
            _previews[asset_id] = lin
            while len(_previews) > 12:
                _previews.popitem(last=False)
        return lin


def render_preview(asset_id, lut_id, params, max_side, before=False):
    lin = processing.resize_linear(preview_base(asset_id), max_side)
    if before:
        return processing.jpeg_bytes(processing.render(lin, None, None))
    lut = luts.load(lut_id) if lut_id else None
    params = luts.with_strength(lut_id, params)
    return processing.jpeg_bytes(processing.render(lin, lut, params, seed=7))


def render_trial(asset_id, lut, params, max_side):
    """Preview with an in-memory LUT (LUT settings dialog). asset_id None = built-in test chart."""
    lin = processing.resize_linear(preview_base(asset_id), max_side) if asset_id else test_chart()
    return processing.jpeg_bytes(processing.render(lin, lut, params, seed=7))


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
def process_asset(raw_id, lut_id, params, mode, source_album_id):
    # Always a fresh check against the album this run takes pictures from.
    require_input(raw_id, (mode,), fresh=True)
    if db.is_processed(raw_id):
        db.log(f"Skipped {raw_id}: already processed (undo it first to redo)", "info")
        return "skipped"
    asset = client.asset(raw_id)
    if not _is_image(asset):
        db.log(f"Skipped {asset.get('originalFileName')}: not a photo", "info")
        return "skipped"
    name = asset.get("originalFileName") or f"{raw_id}.jpg"
    lut = luts.load(lut_id) if lut_id else None
    params = processing.clean_params(luts.with_strength(lut_id, params))

    lin = decode_original(raw_id)
    src = fetch_original(raw_id)
    rgb8 = processing.render(lin, lut, params, seed=hash(raw_id) & 0xFFFFFFFF)
    del lin

    out_name = processing.output_name(name)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, out_name)
        processing.save_jpeg(rgb8, out)
        del rgb8
        try:
            processing.copy_metadata(src, out)
        except Exception as e:  # keep going, the picture itself is fine
            db.log(f"Metadata copy failed for {name}: {e}", "warning")
        created = asset.get("fileCreatedAt") or datetime.now().isoformat()
        new_id = client.upload(out, out_name, created)

    album = album_name_for(asset)
    album_id = client.ensure_album(album)
    client.add_to_album(album_id, [new_id])
    if source_album_id:
        client.remove_from_album(source_album_id, [raw_id])
    db.add_processed(raw_id, new_id, album_id, album, lut_id, mode, params, out_name)
    drop_cached(raw_id)  # don't keep a copy of the original once it's done
    lut_name = os.path.splitext(lut_id.split(":", 1)[1])[0] if lut_id else "no LUT"
    db.log(f"{mode.capitalize()}: {name} -> {out_name} with '{lut_name}' in album '{album}'")
    return "done"


def auto_pass():
    if not db.get_setting("auto_enabled", True):
        return
    fav = db.get_setting("favorite_lut")
    fav_params = processing.clean_params(db.get_setting("favorite_params"))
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
    if not fav:
        db.log(f"{len(todo)} picture(s) waiting in '{config.AUTO_ALBUM}', "
               "but no favourite LUT is set. Set one on the Favourite page.", "warning")
        return
    db.log(f"Auto run: {len(todo)} new picture(s) in '{config.AUTO_ALBUM}'")
    for a in todo:
        try:
            # Automatic runs use the whole saved favourite (LUT + sliders).
            process_asset(a["id"], fav, fav_params, "auto", album_id)
        except Exception as e:
            db.log(f"Auto: failed on {a.get('originalFileName', a['id'])}: {e}", "error")


def undo(raw_id):
    row = db.get_processed(raw_id)
    if not row:
        raise ValueError("Nothing to undo for this picture")
    try:
        # Only ever delete a picture that LUT Studio uploaded itself.
        out = client.asset(row["output_id"])
        if out.get("deviceId") != OUTPUT_DEVICE_ID:
            raise OutOfScope(f"{row['output_id']} was not uploaded by LUT Studio, not deleting it")
        client.delete_assets([row["output_id"]])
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


def submit_manual(asset_ids, lut_id, params):
    job = _new_job("manual", len(asset_ids), f"{len(asset_ids)} picture(s)")
    _queue.put((job, lambda: _run_manual(job, asset_ids, lut_id, params)))
    return job


def submit_auto():
    job = _new_job("auto", 0, "Auto album check")
    _queue.put((job, auto_pass))
    return job


def _run_manual(job, asset_ids, lut_id, params):
    album_id = client.ensure_album(config.MANUAL_ALBUM)
    for raw_id in asset_ids:
        try:
            process_asset(raw_id, lut_id, params, "manual", album_id)
        except Exception as e:
            job["errors"] += 1
            db.log(f"Manual: failed on {raw_id}: {e}", "error")
        job["done"] += 1


def jobs():
    with _jobs_lock:
        return list(reversed(_jobs.values()))


def state():
    return dict(_state, queue=_queue.qsize())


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
        _state["last_auto_run"] = db.now()
        submit_auto()
        _state["next_auto_run"] = time.time() + config.POLL_SECONDS
        time.sleep(config.POLL_SECONDS)


def start():
    threading.Thread(target=_worker_loop, daemon=True, name="worker").start()
    threading.Thread(target=_watch_loop, daemon=True, name="watcher").start()
