"""Load .cube and HaldCLUT (.png) LUTs, keep a registry of built-in and uploaded ones."""
import os
import re
import threading

import numpy as np
from PIL import Image

from . import config, db

_cache = {}
_cache_lock = threading.Lock()
SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()+-]")


class Lut:
    def __init__(self, table, dmin=(0, 0, 0), dmax=(1, 1, 1)):
        # table is indexed [b, g, r] -> rgb, float32
        self.table = np.ascontiguousarray(table, dtype=np.float32)
        self.size = self.table.shape[0]
        self.dmin = np.array(dmin, np.float32)
        self.dmax = np.array(dmax, np.float32)


def load_cube(path):
    size, dmin, dmax, values = None, [0, 0, 0], [1, 1, 1], []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key = line.split()[0].upper()
            if key == "LUT_3D_SIZE":
                size = int(line.split()[1])
            elif key == "LUT_1D_SIZE":
                raise ValueError("1D LUTs are not supported, please use a 3D .cube")
            elif key == "DOMAIN_MIN":
                dmin = [float(v) for v in line.split()[1:4]]
            elif key == "DOMAIN_MAX":
                dmax = [float(v) for v in line.split()[1:4]]
            elif key in ("TITLE", "LUT_3D_INPUT_RANGE", "LUT_IN_VIDEO_RANGE", "LUT_OUT_VIDEO_RANGE"):
                continue
            else:
                parts = line.split()
                if len(parts) >= 3:
                    try:
                        values.append([float(p) for p in parts[:3]])
                    except ValueError:
                        continue
    if not size:
        raise ValueError("No LUT_3D_SIZE found")
    arr = np.array(values, np.float32)
    if arr.shape[0] != size ** 3:
        raise ValueError(f"Expected {size ** 3} entries, found {arr.shape[0]}")
    return Lut(arr.reshape(size, size, size, 3), dmin, dmax)


def load_hald(path):
    img = Image.open(path).convert("RGB")
    w, h = img.size
    level = round(w ** (1 / 3))
    if w != h or level ** 3 != w:
        raise ValueError("Not a HaldCLUT image (must be square, size = level^3)")
    size = level * level
    arr = np.asarray(img, np.float32).reshape(-1, 3) / 255.0
    return Lut(arr.reshape(size, size, size, 3))


def _path_for(lut_id):
    source, _, name = lut_id.partition(":")
    base = config.BUILTIN_LUT_DIR if source == "builtin" else config.USER_LUT_DIR
    if source not in ("builtin", "user") or not name or name != os.path.basename(name):
        raise ValueError("Unknown LUT")
    return os.path.join(base, name)


def load(lut_id):
    path = _path_for(lut_id)
    mtime = os.path.getmtime(path)
    with _cache_lock:
        hit = _cache.get(lut_id)
        if hit and hit[0] == mtime:
            return hit[1]
    lut = load_hald(path) if path.lower().endswith(".png") else load_cube(path)
    with _cache_lock:
        _cache[lut_id] = (mtime, lut)
    return lut


def list_luts():
    fav = db.get_setting("favorite_lut")
    out = []
    for source, folder in (("builtin", config.BUILTIN_LUT_DIR), ("user", config.USER_LUT_DIR)):
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith((".cube", ".png")):
                lut_id = f"{source}:{name}"
                out.append({
                    "id": lut_id,
                    "name": os.path.splitext(name)[0],
                    "source": source,
                    "favorite": lut_id == fav,
                })
    return out


def save_upload(filename, data):
    name = SAFE_NAME.sub("_", os.path.basename(filename or "lut.cube")).strip() or "lut.cube"
    if not name.lower().endswith((".cube", ".png")):
        raise ValueError("Only .cube or HaldCLUT .png files are supported")
    dest = os.path.join(config.USER_LUT_DIR, name)
    tmp = dest + ".upload"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        (load_hald if name.lower().endswith(".png") else load_cube)(tmp)
    except Exception:
        os.remove(tmp)
        raise
    os.replace(tmp, dest)
    return f"user:{name}"


def delete_user(lut_id):
    if not lut_id.startswith("user:"):
        raise ValueError("Built-in LUTs cannot be deleted")
    os.remove(_path_for(lut_id))
    if db.get_setting("favorite_lut") == lut_id:
        db.set_setting("favorite_lut", None)
