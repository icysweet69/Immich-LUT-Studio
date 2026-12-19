"""Load .cube and HaldCLUT (.png) LUTs, keep a registry of built-in and uploaded ones."""
import os
import re
import threading

import numpy as np
from PIL import Image

from . import config, db, lutconvert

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


# Built-in LUTs come with the image and are regenerated on every update, so "deleting" one
# only hides it (settings key "hidden_builtin_luts"); it can be restored on the LUTs page.
HIDDEN_KEY = "hidden_builtin_luts"


def hidden_builtins():
    try:
        return set(db.get_setting(HIDDEN_KEY, []) or [])
    except Exception:  # no database yet (e.g. rendering before init): nothing is hidden
        return set()


def _path_for(lut_id, allow_hidden=False):
    source, _, name = lut_id.partition(":")
    base = config.BUILTIN_LUT_DIR if source == "builtin" else config.USER_LUT_DIR
    if source not in ("builtin", "user") or not name or name != os.path.basename(name):
        raise ValueError("Unknown LUT")
    try:
        path = config.safe_join(base, name)
    except ValueError:
        raise ValueError("Unknown LUT")
    if source == "builtin" and not allow_hidden and name in hidden_builtins():
        raise FileNotFoundError(f"Built-in LUT '{name}' was deleted")
    return path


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


# ---------------- per-LUT settings (input type, EV, strength) ----------------
# Stored in the settings table as "lut_meta": {lut_id: {"input", "ev", "strength"}}.
# A LUT without an entry is a normal LUT at 100 % strength, exactly as before 0.6.0.
ORIG_DIR = os.path.join(config.USER_LUT_DIR, "originals")
_meta_lock = threading.Lock()


def _all_meta():
    return db.get_setting("lut_meta", {}) or {}


def get_meta(lut_id):
    m = dict(_all_meta().get(lut_id) or {})
    kind = m.get("input") if m.get("input") in lutconvert.INPUT_TYPES else "normal"
    try:
        strength = float(m.get("strength", 100))
    except (TypeError, ValueError):
        strength = 100.0
    return {"input": kind, "ev": lutconvert.clean_ev(m.get("ev", 0)),
            "strength": min(100.0, max(0.0, strength))}


def set_meta(lut_id, **changes):
    with _meta_lock:
        allm = _all_meta()
        m = get_meta(lut_id)
        m.update({k: v for k, v in changes.items() if v is not None})
        allm[lut_id] = m
        db.set_setting("lut_meta", allm)
    return m


def upgrade_log_strength():
    """0.14.0: imported LUTs default to 100 % strength. Log LUTs still at the old 70 %
    default are raised to 100 % once (a value you picked yourself is left alone)."""
    if db.get_setting("lut_strength_100", False):
        return 0
    n = 0
    with _meta_lock:
        allm = _all_meta()
        for m in allm.values():
            if isinstance(m, dict) and m.get("input", "normal") != "normal" and m.get("strength") == 70.0:
                m["strength"] = 100.0
                n += 1
        if n:
            db.set_setting("lut_meta", allm)
    db.set_setting("lut_strength_100", True)
    return n


def drop_meta(lut_id):
    with _meta_lock:
        allm = _all_meta()
        if allm.pop(lut_id, None) is not None:
            db.set_setting("lut_meta", allm)


def default_strength(lut_id):
    return get_meta(lut_id)["strength"] if lut_id else 100.0


def with_strength(lut_id, params):
    """Fill in the LUT's saved default strength when the caller did not choose one."""
    p = dict(params or {})
    if lut_id and p.get("strength") is None:
        p["strength"] = default_strength(lut_id)
    return p


def _orig_path(name):
    return config.safe_join(ORIG_DIR, name)


def original_path(lut_id):
    """The untouched upload of a user .cube (for converting again without re-uploading)."""
    path = _path_for(lut_id)
    name = os.path.basename(path)
    orig = _orig_path(name)
    return orig if os.path.isfile(orig) else path


def convertible(lut_id):
    return lut_id.startswith("user:") and lut_id.lower().endswith(".cube")


def read_original(lut_id):
    if not convertible(lut_id):
        raise ValueError("Only uploaded .cube LUTs can change their input type")
    if not os.path.isfile(_orig_path(os.path.basename(_path_for(lut_id)))) \
            and get_meta(lut_id)["input"] != "normal":
        raise ValueError("The original of this LUT is missing; upload it again")
    try:
        return lutconvert.read_source(original_path(lut_id))
    except lutconvert.CubeError as e:
        raise ValueError(f"Cannot read this .cube: {e}")


def _write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def apply_input_type(lut_id, kind, ev=None, strength=None):
    """(Re)build the served LUT from the kept original. Never stacks conversions."""
    if kind not in lutconvert.INPUT_TYPES:
        raise ValueError("Unknown input type")
    if not convertible(lut_id):
        raise ValueError("Only uploaded .cube LUTs can change their input type")
    path = _path_for(lut_id)
    if not os.path.isfile(_orig_path(os.path.basename(path))):
        if not os.path.isfile(path):
            raise ValueError("Unknown LUT")
        if get_meta(lut_id)["input"] != "normal":  # never treat a converted file as the original
            raise ValueError("The original of this LUT is missing; upload it again")
    src = None if (kind == "normal" and _readable(original_path(lut_id))) else read_original(lut_id)
    name = os.path.basename(path)
    os.makedirs(ORIG_DIR, exist_ok=True)
    orig = _orig_path(name)
    if not os.path.isfile(orig):  # first change: keep the current (unconverted) file as the original
        with open(path, "rb") as f:
            _write_atomic(orig, f.read())
    if kind == "normal":
        ev = 0.0
        if src is None:
            with open(orig, "rb") as f:
                data = f.read()  # unchanged
        else:
            data = lutconvert.cube_text(lutconvert.convert(src, "normal"), name, "normal", 0.0).encode()
    else:
        ev = lutconvert.default_ev(src, kind) if ev is None else lutconvert.clean_ev(ev)
        table = lutconvert.convert(src, kind, ev)
        data = lutconvert.cube_text(table, name, kind, ev).encode()
    _write_atomic(path, data)
    with _cache_lock:
        _cache.pop(lut_id, None)
    return set_meta(lut_id, input=kind, ev=ev,
                    strength=None if strength is None else min(100.0, max(0.0, float(strength))))


_trial_cache = {}


def trial_lut(lut_id, kind, ev):
    """A converted LUT in memory, for live previews (nothing is written)."""
    ev = lutconvert.clean_ev(ev)
    if kind not in lutconvert.INPUT_TYPES:
        raise ValueError("Unknown input type")
    if not convertible(lut_id):
        if kind == "normal":
            return load(lut_id)  # built-in / HaldCLUT: only the strength can change
        raise ValueError("Only uploaded .cube LUTs can change their input type")
    orig = original_path(lut_id)
    if orig == _path_for(lut_id) and get_meta(lut_id)["input"] != "normal":
        raise ValueError("The original of this LUT is missing; upload it again")
    key = (lut_id, kind, ev, os.path.getmtime(orig))
    with _cache_lock:
        if key in _trial_cache:
            return _trial_cache[key]
    if kind == "normal" and _readable(orig):
        lut = load_cube(orig)  # exactly what a normal LUT gives
    else:
        src = read_original(lut_id)
        table = lutconvert.convert(src, kind, 0.0 if kind == "normal" else ev).astype(np.float32)
        n = lutconvert.GRID
        lut = Lut(table.reshape(n, n, n, 3))
    with _cache_lock:
        if len(_trial_cache) > 8:
            _trial_cache.pop(next(iter(_trial_cache)))
        _trial_cache[key] = lut
    return lut


def list_luts():
    fav = db.get_setting("favorite_lut")
    assign = get_groups()["assign"]
    out = []
    for source, folder in (("builtin", config.BUILTIN_LUT_DIR), ("user", config.USER_LUT_DIR)):
        if not os.path.isdir(folder):
            continue
        hidden = hidden_builtins() if source == "builtin" else set()
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith((".cube", ".png")) and name not in hidden:
                lut_id = f"{source}:{name}"
                m = get_meta(lut_id)
                out.append({
                    "id": lut_id,
                    "name": os.path.splitext(name)[0],
                    "source": source,
                    "favorite": lut_id == fav,
                    "input": m["input"],
                    "ev": m["ev"],
                    "strength": m["strength"],
                    "convertible": convertible(lut_id),
                    "group": assign.get(lut_id),
                })
    return out


# ---------------- custom groups (settings key "lut_groups") ----------------
GROUP_ID = re.compile(r"^[a-z0-9]{1,16}$")


def get_groups():
    """{"groups": [{"id", "name", "hidden"}], "assign": {lut_id: group_id}}, in the user's order.
    hidden = the group's LUTs are not offered in the photo editor (they stay usable elsewhere)."""
    g = db.get_setting("lut_groups") or {}
    groups = [{"id": x["id"], "name": x.get("name", ""), "hidden": x.get("hidden") is True}
              for x in g.get("groups", []) if isinstance(x, dict) and GROUP_ID.match(str(x.get("id", "")))]
    ids = {x["id"] for x in groups}
    assign = {k: v for k, v in (g.get("assign") or {}).items() if v in ids}
    return {"groups": groups, "assign": assign}


def save_groups(groups, assign):
    """Check and store the whole group layout. Assignments of unknown groups are dropped."""
    clean, seen = [], set()
    for x in groups or []:
        gid = str(x.get("id", ""))
        name = " ".join(str(x.get("name") or "").split())[:40]
        if not GROUP_ID.match(gid) or gid in seen:
            raise ValueError("Bad group id")
        if not name:
            raise ValueError("Give the group a name")
        if name.lower() in {c["name"].lower() for c in clean}:
            raise ValueError(f"There is already a group called '{name}'")
        seen.add(gid)
        clean.append({"id": gid, "name": name, "hidden": x.get("hidden") is True})
    if len(clean) > 50:
        raise ValueError("At most 50 groups")
    amap = {}
    for k, v in (assign or {}).items():
        if v in seen and isinstance(k, str) and len(k) <= 300 and ":" in k:
            amap[k] = v
    db.set_setting("lut_groups", {"groups": clean, "assign": amap})
    return get_groups()


def safe_name(filename):
    name = SAFE_NAME.sub("_", os.path.basename(filename or "lut.cube")).strip() or "lut.cube"
    if not name.lower().endswith((".cube", ".png")):
        raise ValueError("Only .cube or HaldCLUT .png files are supported")
    return name


def inspect_upload(filename, data):
    """Check a file before upload: can it be read, and may it be a log LUT?"""
    name = safe_name(filename)
    if name.lower().endswith(".png"):
        return {"name": name, "cube": False, "hint": None}
    try:
        src = lutconvert.parse_cube(data.decode("utf-8", errors="replace"))
    except lutconvert.CubeError as e:
        raise ValueError(f"Cannot read this .cube: {e}")
    comments = src.comments + ([src.title] if src.title else [])
    return {"name": name, "cube": True, "hint": lutconvert.log_hint(name, comments),
            "suggest": lutconvert.suggest_input(name), "size": src.size3, "shaper": src.lut1 is not None}


def save_upload(filename, data, kind="normal", ev=None):
    """Store an upload. Normal LUTs are stored unchanged (as before 0.6.0); log LUTs are
    converted once. The untouched upload of a .cube is always kept in luts/originals/."""
    name = safe_name(filename)
    if kind not in lutconvert.INPUT_TYPES:
        raise ValueError("Unknown input type")
    lut_id = f"user:{name}"
    dest = os.path.join(config.USER_LUT_DIR, name)
    tmp = dest + ".upload"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        if name.lower().endswith(".png"):
            if kind != "normal":
                raise ValueError("Only .cube LUTs can be converted from log")
            load_hald(tmp)
            os.replace(tmp, dest)
            drop_meta(lut_id)
        else:
            readable = _readable(tmp)
            if kind != "normal" or not readable:
                try:
                    lutconvert.read_source(tmp)  # clear message if it cannot be parsed
                except lutconvert.CubeError as e:
                    raise ValueError(f"Cannot read this .cube: {e}")
            os.makedirs(ORIG_DIR, exist_ok=True)
            os.replace(tmp, _orig_path(name))
            drop_meta(lut_id)
            if kind == "normal" and readable:
                with open(_orig_path(name), "rb") as f:
                    _write_atomic(dest, f.read())  # stored unchanged
            else:
                apply_input_type(lut_id, kind, ev)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    with _cache_lock:
        _cache.pop(lut_id, None)
    return lut_id


def _readable(path):
    try:
        load_cube(path)
        return True
    except Exception:
        return False


def delete(lut_id):
    """Uploaded LUTs are removed from disk; built-in ones are hidden (see restore_builtins)."""
    path = _path_for(lut_id)
    if lut_id.startswith("builtin:"):
        if not os.path.isfile(path):
            raise FileNotFoundError("Unknown LUT")
        db.set_setting(HIDDEN_KEY, sorted(hidden_builtins() | {os.path.basename(path)}))
        with _cache_lock:
            _cache.pop(lut_id, None)
    else:
        os.remove(path)
        orig = _orig_path(os.path.basename(path))
        if os.path.isfile(orig):
            os.remove(orig)
    drop_meta(lut_id)
    if db.get_setting("favorite_lut") == lut_id:
        db.set_setting("favorite_lut", None)


def deleted_builtins():
    """Built-in LUTs that were deleted and can be restored, as list_luts-like entries."""
    folder = config.BUILTIN_LUT_DIR
    present = set(os.listdir(folder)) if os.path.isdir(folder) else set()
    return [{"id": f"builtin:{n}", "name": os.path.splitext(n)[0]} for n in sorted(hidden_builtins() & present)]


def restore_builtins(lut_id=None):
    """Bring back one deleted built-in LUT, or all of them when lut_id is None."""
    if lut_id is None:
        db.set_setting(HIDDEN_KEY, [])
        return
    _path_for(lut_id, allow_hidden=True)  # validates the id
    if not lut_id.startswith("builtin:"):
        raise ValueError("Only built-in LUTs can be restored")
    db.set_setting(HIDDEN_KEY, sorted(hidden_builtins() - {lut_id.split(":", 1)[1]}))
