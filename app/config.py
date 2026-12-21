"""Settings, read from environment variables (see .env.example)."""
import json
import os
import secrets


def safe_join(base, name):
    """base/name, refusing anything that would leave base (.., /, NUL)."""
    base = os.path.normpath(base)
    path = os.path.normpath(os.path.join(base, name))
    if "\0" in path or not path.startswith(base + os.sep):
        raise ValueError("Bad file name")
    return path


def _env(name, default=None):
    value = os.environ.get(name)
    return value if value not in (None, "") else default


DEFAULT_IMMICH_URL = "http://immich_server:2283"
IMMICH_URL = _env("IMMICH_URL", DEFAULT_IMMICH_URL).rstrip("/")
IMMICH_API_KEY = _env("IMMICH_API_KEY", "")
# Where the Immich connection comes from: "env" (.env), "setup" (first-run setup page) or "" (not set yet).
CONNECTION_SOURCE = "env" if IMMICH_API_KEY else ""

# Login: "immich" = log in with your Immich email + password,
#        "local"  = APP_USERNAME + APP_PASSWORD below.
AUTH_MODE = _env("AUTH_MODE", "immich").lower()
# Immich mode: which Immich accounts may log in. Empty = only the owner of the API key.
ALLOWED_EMAILS = [e.strip() for e in _env("ALLOWED_EMAILS", "").split(",") if e.strip()]
APP_USERNAME = _env("APP_USERNAME", "admin")
APP_PASSWORD = _env("APP_PASSWORD", "")
# A fixed secret keeps you logged in across container restarts (made once and stored in DATA_DIR if not set).
SESSION_SECRET = _env("SESSION_SECRET", "")

AUTO_ALBUM = _env("AUTO_ALBUM", "To Be Processed (Auto)")
MANUAL_ALBUM = _env("MANUAL_ALBUM", "To Be Processed (Manual)")
FINISHED_ALBUM_PREFIX = _env("FINISHED_ALBUM_PREFIX", "")
OUTPUT_SUFFIX = _env("OUTPUT_SUFFIX", "_film")

POLL_SECONDS = int(_env("POLL_SECONDS", "300"))
JPEG_QUALITY = int(_env("JPEG_QUALITY", "95"))
# Extra exposure (in stops) added to every neutral RAW conversion.
# 0 = untouched sensor data. Raise to e.g. 0.5 if all results look too dark.
BASE_EXPOSURE_EV = float(_env("BASE_EXPOSURE_EV", "0"))

ALLOWED_NETWORKS = [
    n.strip()
    for n in _env(
        "ALLOWED_NETWORKS",
        "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fc00::/7,fe80::/10",
    ).split(",")
    if n.strip()
]

DATA_DIR = _env("DATA_DIR", "/data")
USER_LUT_DIR = os.path.join(DATA_DIR, "luts")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
DB_PATH = os.path.join(DATA_DIR, "state.db")
BUILTIN_LUT_DIR = _env(
    "BUILTIN_LUT_DIR", os.path.join(os.path.dirname(__file__), "luts_builtin")
)
CACHE_MAX_FILES = int(_env("CACHE_MAX_FILES", "40"))

# Videos (ffmpeg, CPU only). Originals are cached in VIDEO_DIR/cache while you
# edit; renders are written to VIDEO_DIR/work (on disk, not in RAM).
VIDEO_DIR = os.path.join(DATA_DIR, "video")
VIDEO_CODEC = _env("VIDEO_CODEC", "h264").lower()      # h264 (plays everywhere) or hevc (smaller, slower)
VIDEO_CRF = int(_env("VIDEO_CRF", "18"))                 # lower = better quality, bigger file
VIDEO_PRESET = _env("VIDEO_PRESET", "medium")            # x264/x265 speed: veryfast ... slow
VIDEO_THREADS = int(_env("VIDEO_THREADS", "0"))          # 0 = all cores (ffmpeg runs at low priority)
# HDR (iPhone HLG/Dolby Vision, PQ) is tone-mapped to normal video. Lower = brighter result.
VIDEO_HDR_NPL = int(_env("VIDEO_HDR_NPL", "80"))
VIDEO_CACHE_MAX = int(_env("VIDEO_CACHE_MAX", "3"))      # originals kept for previews

for _d in (DATA_DIR, USER_LUT_DIR, CACHE_DIR, VIDEO_DIR):
    os.makedirs(_d, exist_ok=True)

# ---- first-run setup ----
# Without IMMICH_API_KEY in .env, the web page asks for the Immich address and API key once and keeps
# them here (readable only by the container's user). IMMICH_API_KEY in .env always wins.
CONNECTION_FILE = os.path.join(DATA_DIR, "connection.json")
SECRET_FILE = os.path.join(DATA_DIR, "session_secret")


def _write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def needs_setup():
    return not IMMICH_API_KEY


def save_connection(url, key):
    """Store the connection from the setup page and use it from now on."""
    global IMMICH_URL, IMMICH_API_KEY, CONNECTION_SOURCE
    _write_private(CONNECTION_FILE, json.dumps({"immich_url": url, "api_key": key}))
    IMMICH_URL, IMMICH_API_KEY, CONNECTION_SOURCE = url, key, "setup"


if not IMMICH_API_KEY and os.path.isfile(CONNECTION_FILE):
    try:
        with open(CONNECTION_FILE) as _f:
            _c = json.load(_f)
        if _c.get("api_key"):
            IMMICH_URL = str(_c.get("immich_url") or IMMICH_URL).rstrip("/")
            IMMICH_API_KEY = str(_c["api_key"])
            CONNECTION_SOURCE = "setup"
    except (OSError, ValueError):
        pass

if not SESSION_SECRET:
    try:
        with open(SECRET_FILE) as _f:
            SESSION_SECRET = _f.read().strip()
    except OSError:
        pass
    if len(SESSION_SECRET) < 32:
        SESSION_SECRET = secrets.token_hex(32)
        try:
            _write_private(SECRET_FILE, SESSION_SECRET)
        except OSError:
            pass  # still works, logins just end at the next restart
