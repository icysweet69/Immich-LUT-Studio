"""Settings, read from environment variables (see .env.example)."""
import os
import secrets


def _env(name, default=None):
    value = os.environ.get(name)
    return value if value not in (None, "") else default


IMMICH_URL = _env("IMMICH_URL", "http://immich_server:2283").rstrip("/")
IMMICH_API_KEY = _env("IMMICH_API_KEY", "")

# Login: "immich" = log in with your Immich email + password,
#        "local"  = APP_USERNAME + APP_PASSWORD below.
AUTH_MODE = _env("AUTH_MODE", "immich").lower()
# Immich mode: which Immich accounts may log in. Empty = only the owner of the API key.
ALLOWED_EMAILS = [e.strip() for e in _env("ALLOWED_EMAILS", "").split(",") if e.strip()]
APP_USERNAME = _env("APP_USERNAME", "admin")
APP_PASSWORD = _env("APP_PASSWORD", "")
# A fixed secret keeps you logged in across container restarts.
SESSION_SECRET = _env("SESSION_SECRET", secrets.token_hex(32))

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

for _d in (DATA_DIR, USER_LUT_DIR, CACHE_DIR):
    os.makedirs(_d, exist_ok=True)
