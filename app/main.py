"""Web interface + API."""
import hmac
import ipaddress
import os

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

import json

from . import __version__, config, db, look, lrpreset, lutconvert, luts, processing, recipes, video, worker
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
    if config.needs_setup():  # first start without an API key: only the setup page works
        if path in ("/setup", "/static/style.css"):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Setup not finished"}, status_code=401)
        return RedirectResponse("/setup", status_code=303)
    if path in ("/login", "/setup", "/static/style.css") or request.session.get("ok"):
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
    backup = db.migrate(recipes.from_old_favourite)
    if backup:
        db.log(f"Stored data upgraded to schema {db.SCHEMA} (backup: {os.path.basename(backup)})")
    raised = luts.upgrade_log_strength()
    if raised:
        db.log(f"{raised} log LUT(s) raised from the old 70 % default to 100 % strength")
    try:
        import rawpy
        db.log(f"RAW support: rawpy {rawpy.__version__}, LibRaw {rawpy.libraw_version}")
    except Exception as e:
        db.log(f"RAW support is NOT available ({e}). Only JPEG/HEIC will work.", "error")
    if config.AUTH_MODE == "local" and not config.APP_PASSWORD:
        db.log("APP_PASSWORD is not set: nobody can log in until you set it.", "error")
    if config.needs_setup():
        db.log("No Immich API key yet: open the web page to finish the first-run setup.", "warning")
    else:
        _connect()
    if not recipes.favorite_id():  # fresh install: start with the built-in default look
        ids = [l["id"] for l in luts.list_luts()]
        default = "builtin:Disposable Flash.cube"
        if ids:
            lut = default if default in ids else ids[0]
            recipes.create("Favourite (" + lut.split(":", 1)[1].rsplit(".", 1)[0] + ")",
                           recipes.from_old_favourite(lut, {}))
    v = video.ffmpeg_version()
    db.log(f"Video support: ffmpeg {v}" if v else "Video support is NOT available (ffmpeg missing).",
           "info" if v else "error")
    worker.clear_cache()
    worker.start()
    video.start()


def _connect():
    try:
        client.ping()
        client.ensure_album(config.AUTO_ALBUM)
        client.ensure_album(config.MANUAL_ALBUM)
        db.log(f"Connected to Immich. Watching '{config.AUTO_ALBUM}' every {config.POLL_SECONDS}s.")
    except Exception as e:
        db.log(f"Cannot reach Immich yet: {e}", "error")


# ---------------- first-run setup ----------------
SETUP_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LUT Studio · Setup</title><link rel="stylesheet" href="/static/style.css">
<script>try{{if(localStorage.getItem("ils-theme")==="light")document.documentElement.dataset.theme="light"}}catch(e){{}}</script></head>
<body class="login setup">{body}</body></html>"""

SETUP_FORM = """<form method="post" action="/setup" class="card">
<h1>Welcome</h1><p class="muted" style="margin:0">One-time setup: connect LUT Studio to your Immich server.</p>{error}
<label for="url">Immich address</label>
<input type="url" id="url" name="url" value="{url}" placeholder="http://192.168.1.50:2283" required>
<p class="hint">Immich in Docker on the same machine and network: <code>http://immich_server:2283</code>.
Otherwise the address you open Immich with, e.g. <code>http://192.168.1.50:2283</code>.</p>
<label for="key">Immich API key</label>
<input type="password" id="key" name="key" placeholder="Paste the key here" autocomplete="off" required>
<details class="hint"><summary>How do I get a key?</summary>
<p>In Immich open <b>Account Settings → API Keys → New API Key</b>, give it a name (e.g. LUT Studio) and tick
<b>only</b> these 10 permissions:</p>
<p><code>user.read</code> <code>album.read</code> <code>album.create</code> <code>albumAsset.create</code>
<code>albumAsset.delete</code> <code>asset.read</code> <code>asset.view</code> <code>asset.download</code>
<code>asset.upload</code> <code>asset.delete</code></p>
<p>Copy the key Immich shows (it is shown only once). LUT Studio keeps it in its <code>data</code> folder on
this machine and never shows it again.</p></details>
<button type="submit">Connect</button>
<p class="muted" style="margin:0;font-size:12px">v{version}</p></form>"""

SETUP_DONE = """<div class="card">
<h1>All set</h1><p class="ok">Connected to Immich as <b>{who}</b>.</p>
<p class="muted" style="margin:0">The albums <b>{auto}</b> and <b>{manual}</b> are ready in Immich.
Put photos into them, then log in here {login_hint}.</p>
<a class="btn" href="/login">Continue to log in</a>
<p class="muted" style="margin:0;font-size:12px">v{version}</p></div>"""


def _setup_page(error="", url=None, status=200):
    import html as H
    body = SETUP_FORM.format(error=f'<p class="err">{H.escape(error)}</p>' if error else "",
                             url=H.escape(url if url is not None else config.IMMICH_URL), version=__version__)
    return HTMLResponse(SETUP_HTML.format(body=body), status_code=status)


def _check_immich_url(url):
    """The setup page works before anyone can log in, so only accept a plain server address that
    can be Immich. Returns (clean address, error message)."""
    import socket
    from urllib.parse import urlsplit
    hint = "Enter the address with http:// or https://, e.g. http://192.168.1.50:2283"
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None, hint
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc or parts.query or parts.fragment:
        return None, hint
    if parts.path not in ("", "/", "/api", "/api/"):
        return None, "Enter only the server address, without anything after the port, e.g. http://192.168.1.50:2283"
    port = port or (443 if parts.scheme == "https" else 80)
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return None, f"Cannot find a server called {host}. Check the address."
    for addr in found:
        ip = ipaddress.ip_address(addr.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        # link-local includes the cloud metadata address 169.254.169.254
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return None, "This address can't be an Immich server. " + hint
    return f"{parts.scheme}://{f'[{host}]' if ':' in host else host}:{port}", None


def _test_connection(url, key):
    """Try the address and key. Returns (user, error message)."""
    import requests
    from .immich import Immich, ImmichError
    test = Immich(url, key)
    test.s.max_redirects = 0  # never carry the key on to another address
    try:
        me = test.ping()
    except requests.TooManyRedirects:
        return None, f"{url} forwards to another address. Enter the final address (often the https:// one)."
    except requests.RequestException:
        return None, (f"Cannot reach Immich at {url}. Check the address and port, and that this container "
                      "can reach it (same Docker network or the server's IP address).")
    except ImmichError as e:
        msg = str(e)
        if "-> 401" in msg:
            return None, "Immich did not accept this API key. Copy it again (without spaces) and retry."
        if "-> 403" in msg:
            return None, "The key is missing the user.read permission."
        if "-> 404" in msg:
            return None, f"{url} answers, but it does not look like Immich. Check the address and port."
        db.log(f"Setup: connection test failed: {msg[:300]}", "warning")
        return None, "Immich answered with an error. The details are in the container log (docker logs)."
    except ValueError:
        return None, f"{url} answers, but it does not look like Immich. Check the address and port."
    try:
        test.find_album(config.AUTO_ALBUM)
    except (ImmichError, requests.RequestException):
        return None, "The key is missing the album.read permission (see the list of 10 permissions below)."
    return me, None


@app.get("/setup", response_class=HTMLResponse)
def setup_page():
    if not config.needs_setup():
        return RedirectResponse("/login", status_code=303)
    return _setup_page()


@app.post("/setup")
def setup(request: Request, url: str = Form(...), key: str = Form(...)):
    import html as H
    import re
    import time
    if not config.needs_setup():  # only ever on the very first start
        return RedirectResponse("/login", status_code=303)
    ip = request.client.host if request.client else "?"
    count, first = _failed.get(ip, (0, time.time()))
    if time.time() - first > 900:
        count, first = 0, time.time()
    if count >= 10:
        return _setup_page("Too many attempts. Try again in 15 minutes.", url, 429)
    url, key = url.strip(), key.strip()
    clean, error = _check_immich_url(url)
    if error:
        return _setup_page(error, url, 400)
    url = clean
    if not re.fullmatch(r"[A-Za-z0-9_\-+/=.]{16,200}", key):
        return _setup_page("That doesn't look like an Immich API key. Copy it again from Immich.", url, 400)
    me, error = _test_connection(url, key)
    if error:
        _failed[ip] = (count + 1, first)
        return _setup_page(error, url, 400)
    try:
        config.save_connection(url, key)
    except OSError as e:
        print(f"Setup: cannot write {config.CONNECTION_FILE}: {e}", flush=True)
        return _setup_page("Could not save the settings in the data folder. Check that ./data belongs to root "
                           "(see Troubleshooting in the README) and look at the container log.", url, 500)
    _failed.pop(ip, None)
    client.configure(url, key)
    who = me.get("name") or me.get("email") or "your account"
    db.log(f"First-run setup finished: connected to Immich as {who}.")
    _connect()
    immich = config.AUTH_MODE == "immich"
    body = SETUP_DONE.format(
        who=H.escape(who), auto=H.escape(config.AUTO_ALBUM), manual=H.escape(config.MANUAL_ALBUM),
        login_hint="with the same Immich email and password" if immich else "with APP_USERNAME and APP_PASSWORD",
        version=__version__)
    return HTMLResponse(SETUP_HTML.format(body=body))


# ---------------- login ----------------
LOGIN_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LUT Studio · Login</title><link rel="stylesheet" href="/static/style.css">
<script>try{{if(localStorage.getItem("ils-theme")==="light")document.documentElement.dataset.theme="light"}}catch(e){{}}</script></head>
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
    try:
        path = config.safe_join(STATIC, os.path.basename(name))
    except ValueError:
        raise HTTPException(404)
    if not os.path.isfile(path):
        raise HTTPException(404)
    return FileResponse(path)


# ---------------- API ----------------
def _check_id(asset_id):
    if not UUID_RE.fullmatch(asset_id):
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
        "favorite_recipe": recipes.favorite_id(),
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


def _settings_arg(s):
    if not s:
        return {}
    try:
        v = json.loads(s)
    except ValueError:
        raise HTTPException(400, "Bad settings")
    if not isinstance(v, dict):
        raise HTTPException(400, "Bad settings")
    return v


def _render_errors(fn, what="Preview"):
    try:
        return fn()
    except worker.OutOfScope as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        db.log(f"{what} failed: {e}", "error")
        raise HTTPException(502, f"{what} failed: {e}")


@app.get("/api/preview/{asset_id}")
def preview(asset_id: str, s: str = "", size: int = 1200, before: bool = False):
    """Preview with complete settings (s = JSON, see look.py). The header X-Final-Size
    gives the size of the finished JPEG (border included)."""
    _check_id(asset_id)
    size = max(160, min(1600, size))
    settings = _settings_arg(s)
    data, info = _render_errors(lambda: worker.render_preview(asset_id, settings, size, before))
    return Response(data, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Final-Size": "%dx%d" % info["final"],
                             "X-Photo-Size": "%dx%d" % info["photo"], "X-Format-Extra": "%dx%d" % info["extra"],
                             "X-Photo-ISO": "%g" % info["iso"] if info.get("iso") else "",
                             "X-Denoise": "%d" % round(100 * info.get("denoise", 0)),
                             "X-Lens-Auto": "1" if info.get("lens_auto") else "0"})


@app.get("/api/crop/{asset_id}")
def crop(asset_id: str, s: str = "", cx: float = 0.5, cy: float = 0.5, w: int = 900, h: int = 640,
         before: bool = False):
    """100 % view of the full-size result around (cx, cy), to judge grain."""
    _check_id(asset_id)
    settings = _settings_arg(s)
    w, h = max(100, min(1600, w)), max(100, min(1600, h))
    cx, cy = min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy))
    data = _render_errors(lambda: worker.render_crop(asset_id, settings, cx, cy, w, h, before), "100 % view")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class ProcessBody(BaseModel):
    asset_ids: list[str]
    settings: dict | None = None
    recipe: str | None = None     # recipe name, kept in the history
    lut: str | None = None        # older clients: LUT + flat params
    params: dict = {}


def _manual_only(ids, what="picture(s)"):
    for a in ids:
        _check_id(a)
    if not ids:
        raise HTTPException(400, "Nothing selected")
    # Manual runs and sets may only take pictures from the manual input album.
    try:
        manual = worker.input_scope(fresh=True)["manual"]
    except Exception as e:
        raise HTTPException(502, f"Immich: {e}")
    outside = [a for a in ids if a not in manual]
    if outside:
        db.log(f"Refused to process {len(outside)} {what} that are not in '{config.MANUAL_ALBUM}'", "warning")
        raise HTTPException(403, f"{len(outside)} {what} are not in '{config.MANUAL_ALBUM}'")


def _check_lut(settings):
    lut = (settings or {}).get("lut")
    if lut and not recipes.lut_exists(lut):
        raise HTTPException(400, f"The LUT '{lut.split(':', 1)[-1]}' is missing")


@app.post("/api/process")
def process(body: ProcessBody):
    _manual_only(body.asset_ids)
    settings = body.settings if body.settings is not None else dict(body.params, lut=body.lut)
    _check_lut(settings)
    return worker.submit_manual(body.asset_ids, look.clean(settings), body.recipe)


@app.get("/api/jobs")
def jobs():
    return worker.jobs()


@app.get("/api/progress")
def progress():
    return worker.progress()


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


# ---------------- recipes ----------------
def _recipe_errors(fn):
    try:
        return fn()
    except recipes.RecipeError as e:
        raise HTTPException(400, str(e))


@app.get("/api/recipes")
def recipe_list():
    return recipes.list_all()


class RecipeBody(BaseModel):
    name: str | None = None
    settings: dict | None = None


@app.post("/api/recipes")
def recipe_create(body: RecipeBody):
    _check_lut(body.settings)
    r = _recipe_errors(lambda: recipes.create(body.name, body.settings or {}))
    db.log(f"Recipe '{r['name']}' created: {look.summary(look.clean(r['settings']))}")
    return r


@app.put("/api/recipes/{rid}")
def recipe_update(rid: str, body: RecipeBody):
    if body.settings is not None:
        _check_lut(body.settings)
    old = _recipe_errors(lambda: recipes.get(rid))
    r = _recipe_errors(lambda: recipes.update(rid, body.name, body.settings))
    if body.name is not None and body.name != old["name"]:
        db.log(f"Recipe '{old['name']}' renamed to '{r['name']}'")
    if body.settings is not None:
        db.log(f"Recipe '{r['name']}' updated: {look.summary(look.clean(r['settings']))}")
    return r


@app.post("/api/recipes/{rid}/duplicate")
def recipe_duplicate(rid: str):
    r = _recipe_errors(lambda: recipes.duplicate(rid))
    db.log(f"Recipe '{r['name']}' created as a copy")
    return r


@app.delete("/api/recipes/{rid}")
def recipe_delete(rid: str):
    r = _recipe_errors(lambda: recipes.delete(rid))
    db.log(f"Recipe '{r['name']}' deleted")
    return {"ok": True}


@app.post("/api/recipes/{rid}/favorite")
def recipe_favorite(rid: str):
    _recipe_errors(lambda: recipes.set_favorite(rid))
    r = recipes.get(rid)
    db.log(f"Favourite recipe is now '{r['name']}' (used for automatic runs)")
    return {"ok": True}


@app.post("/api/recipes/import")
async def recipe_import(files: list[UploadFile] = File(...), lut: str = Form("")):
    """Lightroom / Camera Raw presets (.xmp, .lrtemplate) -> one new recipe each. The files are
    only read, never stored. Returns per file: the recipe, what was translated and what was skipped."""
    if len(files) > 50:
        raise HTTPException(400, "Up to 50 presets at a time")
    lut = lut or None
    _check_lut({"lut": lut})
    out = []
    for f in files:
        data = await f.read(lrpreset.MAX_BYTES + 1)
        try:
            p = lrpreset.parse(f.filename, data)
        except lrpreset.PresetError as e:
            out.append({"file": f.filename, "error": lrpreset.message(e)})
            continue
        s = dict(p["settings"], lut=lut, strength=None)
        r = _recipe_errors(lambda: recipes.create(p["name"], s))
        db.log(f"Recipe '{r['name']}' imported from a Lightroom preset: {look.summary(look.clean(r['settings']))}")
        out.append({"file": f.filename, "recipe": r, "imported": p["imported"], "skipped": p["skipped"],
                    "empty": p["empty"]})
    return out


@app.get("/api/favorite")
def favorite_get():
    fav = recipes.favorite()
    return fav or {}


# ---------------- Apply to set ----------------
class SetItem(BaseModel):
    asset_id: str
    name: str | None = None
    settings: dict


class SetBody(BaseModel):
    items: list[SetItem]
    reprocess: bool = False
    label: str | None = None


@app.post("/api/sets")
def set_create(body: SetBody):
    ids = [i.asset_id for i in body.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "A picture is in the set twice")
    _manual_only(ids)
    for i in body.items:
        _check_lut(i.settings)
    items = [{"asset_id": i.asset_id, "name": i.name, "settings": dict(look.clean(i.settings),
              **({"_recipe": i.settings["_recipe"]} if isinstance(i.settings.get("_recipe"), str) else {}))}
             for i in body.items]
    label = (body.label or f"{len(items)} picture(s)")[:80]
    db.log(f"Apply to set: {len(items)} picture(s){' (reprocess)' if body.reprocess else ''}")
    return worker.submit_set(items, body.reprocess, label)


@app.get("/api/sets")
def set_list():
    return db.list_sets()


@app.get("/api/sets/{set_id}")
def set_get(set_id: str):
    st = db.get_set(set_id)
    if not st:
        raise HTTPException(404, "Unknown set")
    return st


@app.post("/api/sets/{set_id}/retry")
def set_retry(set_id: str):
    try:
        worker.retry_set(set_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return db.get_set(set_id)


@app.post("/api/sets/{set_id}/undo")
def set_undo(set_id: str):
    try:
        n = worker.undo_set(set_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "undone": n}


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
def lut_delete(lut_id: str, force: bool = False):
    """Refuses (409, naming the recipes) while recipes use the LUT, unless force=1."""
    users = recipes.using_lut(lut_id)
    if users and not force:
        fav = recipes.favorite_id()
        names = ", ".join(f"'{r['name']}'" + (" (the favourite)" if r["id"] == fav else "") for r in users)
        raise HTTPException(409, f"Used by recipe {names}")
    try:
        luts.delete(lut_id)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))
    db.log(f"LUT '{lut_id.split(':', 1)[-1]}' deleted"
           + (f"; recipes still naming it: {', '.join(r['name'] for r in users)}" if users else ""))
    return {"ok": True}


class LutGroups(BaseModel):
    groups: list[dict]
    assign: dict[str, str]


@app.get("/api/luts/groups")
def lut_groups():
    return luts.get_groups()


@app.put("/api/luts/groups")
def lut_groups_save(body: LutGroups):
    try:
        return luts.save_groups(body.groups, body.assign)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/luts/deleted")
def luts_deleted():
    """Built-in LUTs that were deleted and can be restored."""
    return luts.deleted_builtins()


class LutRestore(BaseModel):
    id: str | None = None  # None = restore every deleted built-in LUT


@app.post("/api/luts/restore")
def luts_restore(body: LutRestore):
    try:
        luts.restore_builtins(body.id)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))
    db.log("Built-in LUTs restored: " + (body.id.split(":", 1)[-1] if body.id else "all"))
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
