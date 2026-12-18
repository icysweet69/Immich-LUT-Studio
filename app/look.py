"""The complete settings of a look ("settings"), as stored in recipes and history.

    {
      "lut": "builtin:Disposable Flash.cube" | None,
      "strength": 0..100,                       # LUT strength (None = the LUT's default)
      "exposure": -3..3, "temp": -100..100, "tint": -100..100,
      "denoise": {"strength": 0..100, "iso": bool},   # noise reduction; iso = scale it by the photo's ISO
      "halation": {"strength", "size", "threshold", "hue"},     # 0..100 each
      "bloom": {"strength", "size"},
      "grain": {"strength", "size", "softness", "colour"},
      "vignette": 0..100,
      "border": {"top", "bottom", "left", "right", "unit", "link", "color",
                 "line", "line_color", "radius", "outer_radius", "corner_bg",
                 "format", "orient"},                   # radius = photo corners, outer_radius = card corners
    }

Every effect is off by default (strength 0, borders 0, format "free"); with all of them
off the output is the same as before 0.7.0. Older flat params ({exposure, temp, tint,
grain, vignette, strength}) are read too: the old grain value becomes the new grain strength.
"""
import copy
import re

DEFAULTS = {
    "lut": None,
    "strength": None,
    "exposure": 0.0, "temp": 0.0, "tint": 0.0,
    "denoise": {"strength": 0.0, "iso": True},
    "halation": {"strength": 0.0, "size": 30.0, "threshold": 70.0, "hue": 30.0},
    "bloom": {"strength": 0.0, "size": 40.0},
    "grain": {"strength": 0.0, "size": 30.0, "softness": 40.0, "colour": 0.0},
    "vignette": 0.0,
    "border": {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0, "unit": "pct", "link": "all",
               "color": "#ffffff", "line": 0.0, "line_color": "#1a1a1a", "radius": 0.0,
               "outer_radius": 0.0, "corner_bg": "#000000", "format": "free", "orient": "auto"},
}
FORMATS = {"free": None, "1:1": 1.0, "4:5": 4 / 5, "3:2": 3 / 2, "9:16": 9 / 16}
LINKS = ("all", "pairs", "none")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _num(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return float(default)
    if v != v:  # NaN
        return float(default)
    return float(min(hi, max(lo, v)))


def _color(v, default):
    return v.lower() if isinstance(v, str) and HEX.match(v) else default


def clean(s, lut=None):
    """Return complete, range-checked settings. Accepts new nested settings, old flat
    params, or a mix (missing parts get their "off" defaults)."""
    s = s if isinstance(s, dict) else {}
    d = copy.deepcopy(DEFAULTS)
    lut = s.get("lut", lut) if "lut" in s else lut
    d["lut"] = lut if isinstance(lut, str) and lut else None
    if s.get("strength") is not None:
        d["strength"] = _num(s["strength"], 0, 100, 100)
    d["exposure"] = _num(s.get("exposure", 0), -3, 3, 0)
    d["temp"] = _num(s.get("temp", 0), -100, 100, 0)
    d["tint"] = _num(s.get("tint", 0), -100, 100, 0)
    d["vignette"] = _num(s.get("vignette", 0), 0, 100, 0)
    dn = s.get("denoise") if isinstance(s.get("denoise"), dict) else {}
    d["denoise"]["strength"] = _num(dn.get("strength", 0), 0, 100, 0)
    d["denoise"]["iso"] = dn.get("iso") is not False
    g = s.get("grain")
    if isinstance(g, dict):
        for k in d["grain"]:
            d["grain"][k] = _num(g.get(k, d["grain"][k]), 0, 100, d["grain"][k])
    elif g is not None:  # old single grain slider -> new strength, other grain settings default
        d["grain"]["strength"] = _num(g, 0, 100, 0)
    for part in ("halation", "bloom"):
        src = s.get(part) if isinstance(s.get(part), dict) else {}
        for k in d[part]:
            d[part][k] = _num(src.get(k, d[part][k]), 0, 100, d[part][k])
    b = s.get("border") if isinstance(s.get("border"), dict) else {}
    bd = d["border"]
    bd["unit"] = b.get("unit") if b.get("unit") in ("pct", "px") else "pct"
    hi = 100.0 if bd["unit"] == "pct" else 20000.0
    for k in ("top", "bottom", "left", "right"):
        bd[k] = _num(b.get(k, 0), 0, hi, 0)
        bd[k] = round(bd[k], 1) if bd["unit"] == "pct" else round(bd[k])
    bd["line"] = _num(b.get("line", 0), 0, 10 if bd["unit"] == "pct" else 2000, 0)
    bd["radius"] = _num(b.get("radius", 0), 0, 50 if bd["unit"] == "pct" else 10000, 0)
    bd["outer_radius"] = _num(b.get("outer_radius", 0), 0, 50 if bd["unit"] == "pct" else 10000, 0)
    bd["corner_bg"] = _color(b.get("corner_bg"), DEFAULTS["border"]["corner_bg"])
    bd["link"] = b.get("link") if b.get("link") in LINKS else "all"
    bd["color"] = _color(b.get("color"), DEFAULTS["border"]["color"])
    bd["line_color"] = _color(b.get("line_color"), DEFAULTS["border"]["line_color"])
    bd["format"] = b.get("format") if b.get("format") in FORMATS else "free"
    bd["orient"] = b.get("orient") if b.get("orient") in ("auto", "portrait", "landscape") else "auto"
    return d


def has_border(s):
    b = s["border"]
    return any(b[k] > 0 for k in ("top", "bottom", "left", "right")) or b["format"] != "free" \
        or b["radius"] > 0 or b["line"] > 0 or b["outer_radius"] > 0


def legacy_params(s):
    """Flat params for the video pipeline and for rolling back to 0.5/0.6
    (halation, bloom and borders are photo-only)."""
    p = {"exposure": s["exposure"], "temp": s["temp"], "tint": s["tint"],
         "grain": s["grain"]["strength"], "vignette": s["vignette"]}
    if s.get("strength") is not None:
        p["strength"] = s["strength"]
    return p


def summary(s):
    """Short text for the log, e.g. "Warm Portrait 400 80 %, +0.3 EV, halation 40, grain 25"."""
    parts = []
    if s["lut"]:
        name = s["lut"].split(":", 1)[-1].rsplit(".", 1)[0]
        parts.append(name + (f" {s['strength']:g} %" if s.get("strength") not in (None, 100) else ""))
    else:
        parts.append("no LUT")
    if s["exposure"]:
        parts.append(f"{s['exposure']:+g} EV")
    if s["temp"] or s["tint"]:
        parts.append(f"WB {s['temp']:+g}/{s['tint']:+g}")
    if s["denoise"]["strength"]:
        parts.append(f"noise reduction {s['denoise']['strength']:g}" + (" by ISO" if s["denoise"]["iso"] else ""))
    for k in ("halation", "bloom", "grain"):
        if s[k]["strength"]:
            parts.append(f"{k} {s[k]['strength']:g}")
    if s["vignette"]:
        parts.append(f"vignette {s['vignette']:g}")
    if has_border(s):
        parts.append("border")
    return ", ".join(parts)


COPY_GROUPS = {
    "look": ("lut", "strength"),
    "exposure": ("exposure",),
    "wb": ("temp", "tint"),
    "denoise": ("denoise",),
    "glow": ("halation", "bloom"),
    "grain": ("grain",),
    "vignette": ("vignette",),
    "border": ("border",),
}


def merge(base, source, groups):
    """Copy the chosen setting groups (COPY_GROUPS keys) from source onto base."""
    out = copy.deepcopy(base)
    for g in groups:
        for k in COPY_GROUPS.get(g, ()):
            out[k] = copy.deepcopy(source.get(k))
    return clean(out)
