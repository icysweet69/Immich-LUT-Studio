"""Web interface + API."""
import hmac
import ipaddress
import os

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, config, db, lutconvert, luts, processing, video, worker
from .immich import UUID_RE, client

STATIC = os.path.join(os.path.dirname(__file__), "static")
NETWORKS = [ipaddress.ip_network(n, strict=False) for n in config.ALLOWED_NETWORKS]

app = FastAPI(title="Immich LUT Studio", docs_url=None, redoc_url=None, openapi_url=None)


def _allowed_ip(host):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host in ("testclient", "localhost")
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in NETWORKS)


@app.middleware("http")
async def guard(request: Request, call_next):
    host = request.client.host if request.client else ""
    if not _allowed_ip(host):
        return Response("Only reachable from the home network.", status_code=403)
    path = request.url.path
    if path in ("/login", "/static/style.css") or request.session.get("ok"):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Not logged in"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


# Added after the guard, so it runs first (outer middleware).
app.add_middleware(SessionMiddleware, secret_key=config.SESSION_SECRET,
                   max_age=60 * 60 * 24 * 30, same_site="strict", https_only=False)


@app.on_event("startup")
def startup():
    db.init()
    db.log(f"LUT Studio v{__version__} starting (login mode: {config.AUTH_MODE})")
    backup = db.migrate()
    if backup:
        db.log(f"Stored data upgraded to schema {db.SCHEMA} (backup: {os.path.basename(backup)})")
    try:
        import rawpy
        db.log(f"RAW support: rawpy {rawpy.__version__}, LibRaw {rawpy.libraw_version}")
    except Exception as e:
        db.log(f"RAW support is NOT available ({e}). Only JPEG/HEIC will work.", "error")
    if config.AUTH_MODE == "local" and not config.APP_PASSWORD:
        db.log("APP_PASSWORD is not set: nobody can log in until you set it.", "error")
    if not config.IMMICH_API_KEY:
        db.log("IMMICH_API_KEY is not set.", "error")
    try:
        client.ping()
        client.ensure_album(config.AUTO_ALBUM)
        client.ensure_album(config.MANUAL_ALBUM)
        db.log(f"Connected to Immich. Watching '{config.AUTO_ALBUM}' every {config.POLL_SECONDS}s.")
    except Exception as e:
        db.log(f"Cannot reach Immich yet: {e}", "error")
    if not db.get_setting("favorite_lut"):
        ids = [l["id"] for l in luts.list_luts()]
        default = "builtin:Disposable Flash.cube"
        if ids:
            db.set_setting("favorite_lut", default if default in ids else ids[0])
    v = video.ffmpeg_version()
    db.log(f"Video support: ffmpeg {v}" if v else "Video support is NOT available (ffmpeg missing).",
           "info" if v else "error")
    worker.clear_cache()
    worker.start()
    video.start()


# ---------------- login ----------------
LOGIN_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LUT Studio · Login</title><link rel="stylesheet" href="/static/style.css"></head>
<body class="login"><form method="post" action="/login" class="card">
<h1>LUT Studio</h1><p class="muted" style="margin:0">{hint}</p>{error}
<input type="text" name="username" placeholder="{user_label}" autocomplete="username" autofocus required>
<input type="password" name="password" placeholder="Password" autocomplete="current-password" required>
<button type="submit">Log in</button>
<p class="muted" style="margin:0;font-size:12px">v{version}</p></form></body></html>"""

_failed = {}  # ip -> (count, first_ts): simple brute-force brake


def _login_html(error=""):
    immich = config.AUTH_MODE == "immich"
    return LOGIN_HTML.format(
        hint="Log in with your Immich account" if immich else "Log in",
        user_label="Immich email" if immich else "Username",
        error=f'<p class="err">{error}</p>' if error else "",
        version=__version__,
    )


def _check_credentials(username, password):
    if config.AUTH_MODE == "immich":
        email = client.login_check(username, password)
        if not email:
            return None
        allowed = config.ALLOWED_EMAILS or [_owner_email()]
        return email if email.lower() in [a.lower() for a in allowed if a] else None
    ok_user = hmac.compare_digest(username, config.APP_USERNAME)
    ok_pw = bool(config.APP_PASSWORD) and hmac.compare_digest(password, config.APP_PASSWORD)
    return username if ok_user and ok_pw else None


def _owner_email():
    try:
        return client.ping().get("email")
    except Exception:
        return None


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return _login_html()


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    import time
    ip = request.client.host if request.client else "?"
    count, first = _failed.get(ip, (0, time.time()))
    if time.time() - first > 900:
        count, first = 0, time.time()
    if count >= 10:
        return HTMLResponse(_login_html("Too many attempts. Try again in 15 minutes."), status_code=429)
    user = _check_credentials(username.strip(), password)
    if user:
        _failed.pop(ip, None)
        request.session["ok"] = True
        request.session["user"] = user
        db.log(f"Login: {user}")
        return RedirectResponse("/", status_code=303)
    _failed[ip] = (count + 1, first)
    return HTMLResponse(_login_html("Wrong login or not allowed"), status_code=401)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/static/{name}")
def static(name: str):
    path = os.path.join(STATIC, os.path.basename(name))
    if not os.path.isfile(path):
        raise HTTPException(404)
    return FileResponse(path)


# ---------------- API ----------------
def _check_id(asset_id):
    if not UUID_RE.match(asset_id):
        raise HTTPException(400, "Bad asset id")


@app.get("/api/status")
def status():
    try:
        client.ping()
        ok = True
    except Exception:
        ok = False
    return {
        "version": __version__,
        "immich_ok": ok,
        "auto_enabled": db.get_setting("auto_enabled", True),
        "favorite_lut": db.get_setting("favorite_lut"),
        "favorite_params": processing.clean_params(db.get_setting("favorite_params")),
        "auto_album": config.AUTO_ALBUM,
        "manual_album": config.MANUAL_ALBUM,
        "poll_seconds": config.POLL_SECONDS,
        **worker.state(),
        **video.state(),
    }


class Toggle(BaseModel):
    enabled: bool


@app.post("/api/auto/toggle")
def auto_toggle(body: Toggle):
    db.set_setting("auto_enabled", body.enabled)
    db.log(f"Automatic processing {'enabled' if body.enabled else 'paused'}")
    return {"ok": True}


@app.post("/api/auto/run")
def auto_run():
    return worker.submit_auto()


@app.get("/api/album/{which}")
def album(which: str):
    if which not in ("auto", "manual"):
        raise HTTPException(404)
    name = config.AUTO_ALBUM if which == "auto" else config.MANUAL_ALBUM
    try:
        assets = client.album_assets(client.ensure_album(name))
    except Exception as e:
        raise HTTPException(502, f"Immich: {e}")
    done = db.processed_ids()
    return [{
        "id": a["id"],
        "name": a.get("originalFileName"),
        "date": (a.get("localDateTime") or a.get("fileCreatedAt") or "")[:10],
        "processed": a["id"] in done,
    } for a in assets if a.get("type", "IMAGE") == "IMAGE"]


@app.get("/api/thumb/{asset_id}")
def thumb(asset_id: str, size: str = "thumbnail"):
    _check_id(asset_id)
    try:
        data, ctype = worker.thumbnail(asset_id, "preview" if size == "preview" else "thumbnail")
    except worker.OutOfScope as e:
        raise HTTPException(403, str(e))
    except Exception:
        raise HTTPException(404)
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/preview/{asset_id}")
def preview(asset_id: str, lut: str = "", exposure: float = 0, temp: float = 0, tint: float = 0,
            grain: float = 0, vignette: float = 0, size: int = 1200, before: bool = False,
            strength: float | None = None):
    _check_id(asset_id)
    size = max(200, min(1600, size))
    params = {"exposure": exposure, "temp": temp, "tint": tint, "grain": grain, "vignette": vignette,
              "strength": strength}
    try:
        data = worker.render_preview(asset_id, lut or None, params, size, before)
    except worker.OutOfScope as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        db.log(f"Preview failed for {asset_id}: {e}", "error")
        raise HTTPException(502, f"Preview failed: {e}")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class ProcessBody(BaseModel):
    asset_ids: list[str]
    lut: str | None = None
    params: dict = {}


@app.post("/api/process")
def process(body: ProcessBody):
    for a in body.asset_ids:
        _check_id(a)
    if not body.asset_ids:
        raise HTTPException(400, "No pictures selected")
    # Manual runs may only take pictures from the manual input album.
    try:
        manual = worker.input_scope(fresh=True)["manual"]
    except Exception as e:
        raise HTTPException(502, f"Immich: {e}")
    outside = [a for a in body.asset_ids if a not in manual]
    if outside:
        db.log(f"Refused to process {len(outside)} picture(s) that are not in "
               f"'{config.MANUAL_ALBUM}'", "warning")
        raise HTTPException(403, f"{len(outside)} picture(s) are not in '{config.MANUAL_ALBUM}'")
    return worker.submit_manual(body.asset_ids, body.lut, body.params)


@app.get("/api/jobs")
def jobs():
    return worker.jobs()


@app.get("/api/history")
def history():
    return db.history()


@app.post("/api/undo/{raw_id}")
def undo(raw_id: str):
    _check_id(raw_id)
    try:
        worker.undo(raw_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.get("/api/log")
def log():
    return db.recent_log()


@app.get("/api/luts")
def lut_list():
    return luts.list_luts()


class Fav(BaseModel):
    id: str


@app.post("/api/luts/favorite")
def lut_favorite(body: Fav):
    try:
        luts.load(body.id)
    except Exception:
        raise HTTPException(404, "Unknown LUT")
    db.set_setting("favorite_lut", body.id)
    db.log(f"Favourite LUT is now '{body.id.split(':', 1)[1]}'")
    return {"ok": True}


@app.get("/api/favorite")
def favorite_get():
    return {"lut": db.get_setting("favorite_lut"),
            "params": processing.clean_params(db.get_setting("favorite_params"))}


class Favorite(BaseModel):
    lut: str
    params: dict = {}


@app.post("/api/favorite")
def favorite_set(body: Favorite):
    """Save the whole favourite: LUT + sliders. Used for automatic runs and as the editor defaults."""
    try:
        luts.load(body.lut)
    except Exception:
        raise HTTPException(404, "Unknown LUT")
    params = processing.clean_params(body.params)
    params.pop("strength", None)  # strength is saved per LUT (LUTs page), not in the favourite
    db.set_setting("favorite_lut", body.lut)
    db.set_setting("favorite_params", params)
    extras = ", ".join(f"{k} {v:g}" for k, v in params.items() if v) or "no extra settings"
    db.log(f"Favourite saved: '{body.lut.split(':', 1)[1]}' with {extras}")
    return favorite_get()


async def _read_upload(file):
    data = await file.read()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "File too large")
    return data


@app.post("/api/luts/inspect")
async def lut_inspect(file: UploadFile = File(...)):
    """Read a LUT without storing it: parse errors and the "may be a log LUT" hint."""
    data = await _read_upload(file)
    try:
        return luts.inspect_upload(file.filename, data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/luts/upload")
async def lut_upload(file: UploadFile = File(...), input: str = Form("normal"), ev: str = Form("")):
    data = await _read_upload(file)
    if input not in lutconvert.INPUT_TYPES:
        raise HTTPException(400, "Unknown input type")
    try:
        lut_id = luts.save_upload(file.filename, data, input, lutconvert.clean_ev(ev) if ev else None)
    except Exception as e:
        raise HTTPException(400, f"Not a valid LUT: {e}")
    m = luts.get_meta(lut_id)
    extra = "" if m["input"] == "normal" else f", converted from {m['input']} at {m['ev']:+.2f} EV"
    db.log(f"Uploaded LUT '{lut_id.split(':', 1)[1]}'{extra}")
    return {"id": lut_id, **m}


class LutSettings(BaseModel):
    id: str
    input: str | None = None
    ev: float | None = None
    strength: float | None = None


@app.post("/api/luts/settings")
def lut_settings(body: LutSettings):
    """Change input type / EV (converts again from the kept original) and the default strength."""
    try:
        luts.load(body.id)
    except Exception:
        raise HTTPException(404, "Unknown LUT")
    name = body.id.split(":", 1)[1]
    try:
        cur = luts.get_meta(body.id)
        if body.input is not None and (body.input != cur["input"] or
                                       (body.ev is not None and lutconvert.clean_ev(body.ev) != cur["ev"])):
            m = luts.apply_input_type(body.id, body.input, body.ev, body.strength)
            db.log(f"LUT '{name}': input type {m['input']}"
                   + ("" if m["input"] == "normal" else f", {m['ev']:+.2f} EV") + f", strength {m['strength']:g} %")
        elif body.strength is not None:
            m = luts.set_meta(body.id, strength=min(100.0, max(0.0, float(body.strength))))
            db.log(f"LUT '{name}': default strength {m['strength']:g} %")
        else:
            m = cur
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": body.id, **m}


@app.get("/api/luts/default_ev")
def lut_default_ev(id: str):
    """Suggested EV per input type (18 % grey keeps its brightness)."""
    try:
        src = luts.read_original(id)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {k: lutconvert.default_ev(src, k) for k in lutconvert.INPUT_TYPES}


@app.get("/api/luts/trial")
def lut_trial(id: str, input: str = "normal", ev: float = 0, asset: str = "", strength: float = 100,
              size: int = 700, before: bool = False):
    """Live preview of a LUT with another input type / EV, without saving anything."""
    if asset:
        _check_id(asset)
    size = max(200, min(1200, size))
    try:
        lut = None if before else luts.trial_lut(id, input, ev)
        data = worker.render_trial(asset or None, lut, {"strength": strength}, size)
    except worker.OutOfScope as e:
        raise HTTPException(403, str(e))
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        db.log(f"LUT preview failed: {e}", "error")
        raise HTTPException(502, f"Preview failed: {e}")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.delete("/api/luts/{lut_id:path}")
def lut_delete(lut_id: str):
    try:
        luts.delete_user(lut_id)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---------------- videos ----------------
def _video_errors(fn):
    try:
        return fn()
    except worker.OutOfScope as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        db.log(f"Video preview failed: {e}", "error")
        raise HTTPException(502, f"Video preview failed: {e}")


@app.get("/api/videos/{which}")
def video_album(which: str):
    if which not in ("auto", "manual"):
        raise HTTPException(404)
    name = config.AUTO_ALBUM if which == "auto" else config.MANUAL_ALBUM
    try:
        assets = client.album_assets(client.ensure_album(name))
    except Exception as e:
        raise HTTPException(502, f"Immich: {e}")
    done = db.processed_ids()
    return [{
        "id": a["id"],
        "name": a.get("originalFileName"),
        "date": (a.get("localDateTime") or a.get("fileCreatedAt") or "")[:10],
        "duration": a.get("duration"),
        "processed": a["id"] in done,
    } for a in assets if video.is_video(a)]


@app.get("/api/video/info/{asset_id}")
def video_info(asset_id: str):
    _check_id(asset_id)
    i = _video_errors(lambda: video.info(asset_id))
    return {k: i[k] for k in ("width", "height", "duration", "hdr", "codec", "fps", "audio")}


def _vparams(exposure, temp, tint, grain, vignette, strength=None):
    return {"exposure": exposure, "temp": temp, "tint": tint, "grain": grain, "vignette": vignette,
            "strength": strength}


@app.get("/api/video/frame/{asset_id}")
def video_frame(asset_id: str, t: float = 0, lut: str = "", exposure: float = 0, temp: float = 0,
                tint: float = 0, grain: float = 0, vignette: float = 0, size: int = 1200,
                before: bool = False, strength: float | None = None):
    _check_id(asset_id)
    size = max(200, min(1600, size))
    params = _vparams(exposure, temp, tint, grain, vignette, strength)
    data = _video_errors(lambda: video.preview_frame(asset_id, t, lut or None, params, size, before))
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/video/clip/{asset_id}")
def video_clip(asset_id: str, t: float = 0, lut: str = "", exposure: float = 0, temp: float = 0,
               tint: float = 0, grain: float = 0, vignette: float = 0, strength: float | None = None):
    _check_id(asset_id)
    params = _vparams(exposure, temp, tint, grain, vignette, strength)
    data = _video_errors(lambda: video.preview_clip(asset_id, t, lut or None, params))
    return Response(data, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/api/video/process")
def video_process(body: ProcessBody):
    for a in body.asset_ids:
        _check_id(a)
    if not body.asset_ids:
        raise HTTPException(400, "No videos selected")
    try:
        manual = worker.input_scope(fresh=True)["manual"]
    except Exception as e:
        raise HTTPException(502, f"Immich: {e}")
    outside = [a for a in body.asset_ids if a not in manual]
    if outside:
        db.log(f"Refused to process {len(outside)} video(s) that are not in "
               f"'{config.MANUAL_ALBUM}'", "warning")
        raise HTTPException(403, f"{len(outside)} video(s) are not in '{config.MANUAL_ALBUM}'")
    return video.submit(body.asset_ids, body.lut, body.params)


@app.post("/api/video/cancel/{job_id}")
def video_cancel(job_id: str):
    if not video.cancel(job_id):
        raise HTTPException(404, "No running video job with that id")
    return {"ok": True}


@app.post("/api/video/auto")
def video_auto(body: Toggle):
    db.set_setting("auto_video", body.enabled)
    db.log(f"Automatic video processing {'enabled' if body.enabled else 'paused'}")
    return {"ok": True}
