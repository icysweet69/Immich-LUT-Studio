"""Videos: the same looks as the photos, rendered with ffmpeg on the CPU.

Colour parity: exposure, temperature, tint and the LUT are baked into ONE
3D LUT with the exact photo maths (processing.py), which ffmpeg's lut3d then
applies to every frame. The vignette uses the same formula as the photos
(a darkening mask laid over each frame). Grain is ffmpeg's temporal noise on
the brightness channel, matched in strength to the photo grain.

Pipeline per frame:
  decode (auto-rotate) -> HDR (HLG/PQ, e.g. iPhone) tone-mapped to SDR BT.709
  -> combined LUT -> vignette -> grain -> H.264/HEVC, audio kept.

Access: same rule as photos. Only videos in the input albums can be read,
originals are never changed, outputs go into the day album like photos.
"""
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
from datetime import datetime

import numpy as np
from PIL import Image

from . import config, db, look, luts, processing, worker
from .immich import client

CACHE = os.path.join(config.VIDEO_DIR, "cache")
WORK = os.path.join(config.VIDEO_DIR, "work")
CUBE_SIZE = 33
CLIP_SECONDS = 4
PREVIEW_SIDE = 960
# ffmpeg noise strength per grain point, calibrated so that grain 100 gives about
# the same spread as the photo grain in the midtones.
GRAIN_TO_NOISE = 0.28
AUDIO_COPY = {"aac", "mp3", "alac", "ac3", "eac3"}

_queue = queue.Queue()
_state = {"busy": False, "current": None}
_preview_sem = threading.Semaphore(1)  # one preview render at a time (CPU only)


class VideoError(Exception):
    pass


def is_video(asset):
    return asset.get("type") == "VIDEO"


# ---------------- ffmpeg helpers ----------------
def ffmpeg_version():
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-version"], capture_output=True,
                             text=True, timeout=10).stdout
        return out.split("\n", 1)[0].replace("ffmpeg version ", "").split(" Copyright")[0]
    except Exception:
        return None


def _low_priority():
    try:
        os.nice(10)  # keep Immich responsive while a video renders
    except OSError:
        pass


def probe(path):
    res = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                          "-show_format", path], capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise VideoError(f"Cannot read this video ({processing.sniff(path)}): {res.stderr.strip()[:300]}")
    info = json.loads(res.stdout or "{}")
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise VideoError("This file has no video stream")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    trc = v.get("color_transfer") or ""
    return {
        "width": w, "height": h,
        "duration": float(info.get("format", {}).get("duration") or v.get("duration") or 0),
        "codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"),
        "fps": v.get("avg_frame_rate"),
        "transfer": trc, "primaries": v.get("color_primaries") or "",
        "matrix": v.get("color_space") or "",
        "hdr": trc in ("arib-std-b67", "smpte2084"),
        "audio": [s.get("codec_name") for s in streams if s.get("codec_type") == "audio"],
    }


def _even(x):
    return max(2, int(round(x / 2)) * 2)


def _fit(info, max_side):
    w, h = info["width"], info["height"]
    if not max_side or max(w, h) <= max_side:
        return _even(w), _even(h)
    s = max_side / max(w, h)
    return _even(w * s), _even(h * s)


def write_cube(lut, params, path, n=CUBE_SIZE):
    """Exposure + white balance + LUT as one .cube, using the photo maths exactly."""
    p = processing.clean_params(params)
    g = np.linspace(0, 1, n, dtype=np.float32)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")  # .cube order: red changes fastest
    rgb = np.stack([r, gg, b], -1).reshape(-1, 3)
    # Videos are already "developed" (like a JPEG), so BASE_EXPOSURE_EV (a RAW fix) is left out.
    s = processing._linear_to_srgb(processing._srgb_to_linear(rgb) * processing.wb_gain(p, 0.0))
    if lut is not None:
        s = processing.apply_look(s, lut, p.get("strength", 100.0))
    s = np.clip(s, 0, 1)
    with open(path, "w") as f:
        f.write(f"TITLE \"LUT Studio video\"\nLUT_3D_SIZE {n}\n")
        np.savetxt(f, s, fmt="%.6f")


def write_vignette(w, h, strength, path):
    """Black picture whose transparency darkens the corners like the photo vignette."""
    factor = processing.vignette_factor(h, w, strength)
    alpha = np.clip((1 - factor) * 255 + 0.5, 0, 255).astype(np.uint8)
    img = np.zeros((h, w, 4), np.uint8)
    img[..., 3] = alpha
    Image.fromarray(img, "RGBA").save(path)


def _tonemap(info):
    if not info["hdr"]:
        return []
    tin = info["transfer"]
    pin = info["primaries"] or "bt2020"
    mat = info["matrix"] or "bt2020nc"
    return [f"zscale=tin={tin}:pin={pin}:min={mat}:rin=tv:t=linear:npl={config.VIDEO_HDR_NPL}",
            "format=gbrpf32le", "zscale=p=bt709",
            "tonemap=tonemap=mobius:desat=0",  # soft roll-off, keeps skies
            "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p"]


def build_graph(info, work, lut, params, size, look=True, vignette_input=1):
    """Return (filter_complex, extra_inputs). Output label is [v]."""
    w, h = size
    chain = _tonemap(info)
    if (w, h) != (info["width"], info["height"]):
        chain.append(f"scale={w}:{h}:flags=bicubic")
    extra = []
    if not look:
        chain.append("format=yuv420p")
        return "[0:v]" + ",".join(chain) + "[v]", extra
    p = processing.clean_params(params)
    cube = os.path.join(work, "look.cube")
    write_cube(lut, p, cube)
    chain += ["scale=in_color_matrix=auto:in_range=auto", "format=gbrp",
              f"lut3d=file={cube}:interp=tetrahedral"]
    graph = "[0:v]" + ",".join(chain)
    if p["vignette"] > 0:
        mask = os.path.join(work, "vignette.png")
        write_vignette(w, h, p["vignette"] / 100.0, mask)
        extra = ["-i", mask]
        graph += f"[look];[look][{vignette_input}:v]overlay=format=gbrp:eof_action=repeat"
    # Tag the frames as BT.709 so every later conversion (JPEG preview, player) reads them right.
    tail = ["scale=out_color_matrix=bt709:out_range=tv", "format=yuv420p",
            "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"]
    if p["grain"] > 0:
        tail.append(f"noise=c0s={p['grain'] * GRAIN_TO_NOISE:.1f}:c0f=t")
    graph += "," + ",".join(tail) + "[v]"
    return graph, extra


def _run(cmd, timeout=None):
    res = subprocess.run(cmd, capture_output=True, timeout=timeout, preexec_fn=_low_priority)
    if res.returncode:
        raise VideoError("ffmpeg: " + res.stderr.decode("utf-8", "replace").strip()[-400:])
    return res


# ---------------- originals (album-checked) ----------------
def fetch(asset_id):
    """Download a video original (only from an input album) and keep a few cached."""
    worker.require_input(asset_id)
    path = os.path.join(CACHE, asset_id)
    with worker._asset_lock(asset_id):
        if not os.path.exists(path):
            client.download_original(asset_id, path)
            files = sorted((os.path.join(CACHE, f) for f in os.listdir(CACHE) if ".part" not in f),
                           key=os.path.getmtime)
            for old in files[:-max(1, config.VIDEO_CACHE_MAX)]:
                if old != path:
                    try:
                        os.remove(old)
                    except OSError:
                        pass
        else:
            os.utime(path)
    return path


_info_cache = {}


def info(asset_id):
    path = fetch(asset_id)
    key = (asset_id, os.path.getmtime(path))
    if key not in _info_cache:
        _info_cache[key] = probe(path)
    return _info_cache[key]


def drop_cached(asset_id):
    try:
        os.remove(os.path.join(CACHE, asset_id))
    except OSError:
        pass


def clear():
    for d in (CACHE, WORK):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)


# ---------------- previews ----------------
def _clamp_t(t, inf):
    return max(0.0, min(float(t or 0), max(0.0, inf["duration"] - 0.1)))


def preview_frame(asset_id, t, lut_id, params, max_side=1200, before=False):
    params = luts.with_strength(lut_id, params)
    src = fetch(asset_id)
    inf = info(asset_id)
    lut = luts.load(lut_id) if lut_id else None
    with _preview_sem, tempfile.TemporaryDirectory(dir=WORK) as work:
        size = _fit(inf, max_side)
        graph, extra = build_graph(inf, work, lut, params, size, look=not before)
        out = os.path.join(work, "frame.jpg")
        _run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-ss", f"{_clamp_t(t, inf):.3f}", "-i", src,
              *extra, "-filter_complex", graph, "-map", "[v]", "-frames:v", "1",
              "-q:v", "3", out], timeout=120)
        with open(out, "rb") as f:
            return f.read()


def preview_clip(asset_id, t, lut_id, params):
    params = luts.with_strength(lut_id, params)
    """A short, small MP4 with the look (no audio), to judge grain and motion."""
    src = fetch(asset_id)
    inf = info(asset_id)
    lut = luts.load(lut_id) if lut_id else None
    with _preview_sem, tempfile.TemporaryDirectory(dir=WORK) as work:
        graph, extra = build_graph(inf, work, lut, params, _fit(inf, PREVIEW_SIDE))
        out = os.path.join(work, "clip.mp4")
        _run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-ss", f"{_clamp_t(t, inf):.3f}",
              "-t", str(CLIP_SECONDS), "-i", src, *extra, "-filter_complex", graph,
              "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
              "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], timeout=300)
        with open(out, "rb") as f:
            return f.read()


# ---------------- full render ----------------
def output_name(original_name):
    stem = os.path.splitext(original_name or "video")[0]
    return f"{stem}{config.OUTPUT_SUFFIX}.mp4"


def render(src, inf, lut, params, out, job=None):
    with tempfile.TemporaryDirectory(dir=WORK) as work:
        graph, extra = build_graph(inf, work, lut, params, _fit(inf, None))
        if config.VIDEO_CODEC == "hevc":
            vcodec = ["-c:v", "libx265", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
        else:
            vcodec = ["-c:v", "libx264"]
        acodec = ["-c:a", "copy"] if set(inf["audio"]) <= AUDIO_COPY else ["-c:a", "aac", "-b:a", "192k"]
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", src, *extra,
               "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
               *vcodec, "-preset", config.VIDEO_PRESET, "-crf", str(config.VIDEO_CRF),
               "-threads", str(config.VIDEO_THREADS), "-pix_fmt", "yuv420p",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-color_range", "tv", "-fps_mode", "passthrough", *acodec,
               "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags",
               "-progress", "pipe:1", "-nostats", out]
        errlog = os.path.join(work, "ffmpeg.log")
        with open(errlog, "wb") as err:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True,
                                    preexec_fn=_low_priority)
            started = time.time()
            for line in proc.stdout:
                if job is not None and job.get("cancel"):
                    proc.terminate()
                    break
                if line.startswith("out_time_us=") and inf["duration"] and job is not None:
                    try:
                        done = int(line.split("=", 1)[1]) / 1e6
                    except ValueError:
                        continue
                    frac = max(0.0, min(1.0, done / inf["duration"]))
                    job["progress"] = round(frac, 3)
                    if frac > 0.02:
                        job["eta"] = int((time.time() - started) * (1 - frac) / frac)
            proc.wait()
        if job is not None and job.get("cancel"):
            raise VideoError("Cancelled")
        if proc.returncode:
            with open(errlog, "rb") as f:
                raise VideoError("ffmpeg: " + f.read().decode("utf-8", "replace").strip()[-400:])


def process_video(asset_id, lut_id, params, mode, source_album_id, job=None):
    worker.require_input(asset_id, (mode,), fresh=True)
    if db.is_processed(asset_id):
        db.log(f"Skipped {asset_id}: already processed (undo it first to redo)", "info")
        return "skipped"
    asset = client.asset(asset_id)
    if not is_video(asset):
        db.log(f"Skipped {asset.get('originalFileName')}: not a video", "info")
        return "skipped"
    name = asset.get("originalFileName") or f"{asset_id}.mov"
    if job is not None:
        job["current"] = name
        job["progress"] = 0
    lut = luts.load(lut_id) if lut_id else None
    params = processing.clean_params(luts.with_strength(lut_id, params))
    src = fetch(asset_id)
    inf = info(asset_id)
    out_name = output_name(name)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        out = os.path.join(tmp, out_name)
        render(src, inf, lut, params, out, job)
        created = asset.get("fileCreatedAt") or datetime.now().isoformat()
        new_id = client.upload(out, out_name, created, mime="video/mp4")
    album = worker.album_name_for(asset)
    album_id = client.ensure_album(album)
    client.add_to_album(album_id, [new_id])
    if source_album_id:
        client.remove_from_album(source_album_id, [asset_id])
    db.add_processed(asset_id, new_id, album_id, album, lut_id, mode, params, out_name)
    drop_cached(asset_id)
    lut_name = os.path.splitext(lut_id.split(":", 1)[1])[0] if lut_id else "no LUT"
    hdr = " (HDR tone-mapped)" if inf["hdr"] else ""
    db.log(f"{mode.capitalize()} video: {name} -> {out_name}{hdr} with '{lut_name}' in album '{album}'")
    return "done"


# ---------------- jobs ----------------
def _video_job(total, label):
    job = worker._new_job("video", total, label)
    job.update(progress=0, eta=None, current=None, cancel=False)
    return job


def submit(asset_ids, lut_id, params):
    job = _video_job(len(asset_ids), f"{len(asset_ids)} video(s)")
    _queue.put((job, lambda: _run_manual(job, asset_ids, lut_id, params)))
    return job


def _run_manual(job, asset_ids, lut_id, params):
    album_id = client.ensure_album(config.MANUAL_ALBUM)
    for vid in asset_ids:
        if job.get("cancel"):
            break
        try:
            process_video(vid, lut_id, params, "manual", album_id, job)
        except Exception as e:
            if job.get("cancel"):
                db.log(f"Video render cancelled ({job.get('current') or vid})", "warning")
                break
            job["errors"] += 1
            db.log(f"Manual video: failed on {job.get('current') or vid}: {e}", "error")
        job["done"] += 1


def auto_pass(job):
    if not (db.get_setting("auto_enabled", True) and db.get_setting("auto_video", True)):
        return
    album_id = client.ensure_album(config.AUTO_ALBUM)
    vids = [a for a in client.album_assets(album_id) if is_video(a)]
    done = db.processed_ids()
    leftovers = [a["id"] for a in vids if a["id"] in done]
    if leftovers:
        client.remove_from_album(album_id, leftovers)
    todo = [a for a in vids if a["id"] not in done]
    if not todo:
        return
    # Favourite recipe: LUT, strength, exposure, white balance, grain and vignette
    # (halation, bloom and borders are photo-only). Missing LUT = stop, never another LUT.
    fav_recipe = worker.favourite_for_auto(len(todo), "video(s)")
    if not fav_recipe:
        return
    fav = fav_recipe["settings"]["lut"]
    fav_params = look.legacy_params(fav_recipe["settings"])
    job["total"] = len(todo)
    job["label"] = f"Auto: {len(todo)} video(s)"
    db.log(f"Auto run: {len(todo)} new video(s) in '{config.AUTO_ALBUM}'")
    for a in todo:
        if job.get("cancel"):
            break
        try:
            process_video(a["id"], fav, fav_params, "auto", album_id, job)
        except Exception as e:
            if job.get("cancel"):
                break
            job["errors"] += 1
            db.log(f"Auto video: failed on {a.get('originalFileName', a['id'])}: {e}", "error")
        job["done"] += 1


def submit_auto():
    # Don't stack auto checks while a long render is still running.
    if any(j["kind"] == "video" and j["label"].startswith("Auto") and j["status"] in ("queued", "running")
           for j in worker.jobs()):
        return None
    job = _video_job(0, "Auto: video check")
    _queue.put((job, lambda: auto_pass(job)))
    return job


def cancel(job_id):
    for j in worker.jobs():
        if j["id"] == job_id and j["kind"] == "video" and j["status"] in ("queued", "running"):
            j["cancel"] = True
            if j["status"] == "queued":
                j["status"] = "cancelled"
            return True
    return False


def state():
    return {"video_busy": _state["busy"], "video_queue": _queue.qsize(),
            "auto_video": db.get_setting("auto_video", True)}


def _loop():
    while True:
        job, fn = _queue.get()
        if job.get("status") == "cancelled":
            continue
        _state["busy"] = True
        job["status"] = "running"
        try:
            fn()
            if job.get("cancel"):
                job["status"] = "cancelled"
            else:
                job["status"] = "finished" if not job["errors"] else "finished with errors"
        except Exception as e:
            job["status"] = "failed"
            db.log(f"Video job failed: {e}", "error")
            traceback.print_exc()
        finally:
            job["progress"] = 1 if job["status"] == "finished" else job.get("progress", 0)
            _state["busy"] = False


def _watch():
    time.sleep(20)
    while True:
        try:
            if not config.needs_setup():
                submit_auto()
        except Exception as e:
            db.log(f"Video watcher: {e}", "error")
        time.sleep(config.POLL_SECONDS)


def start():
    clear()
    threading.Thread(target=_loop, daemon=True, name="video-worker").start()
    threading.Thread(target=_watch, daemon=True, name="video-watcher").start()
