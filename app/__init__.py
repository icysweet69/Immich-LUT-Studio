"""Immich LUT Studio."""
import os

_here = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(_here, "..", "VERSION")) as _f:
        __version__ = _f.read().strip()
except OSError:
    __version__ = os.environ.get("APP_VERSION", "dev")
