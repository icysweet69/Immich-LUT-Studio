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
      # 0.14.0 editing tools, all optional and off by default:
      "crop": {"x", "y", "w", "h", "aspect"},            # 0..1 of the straightened photo; aspect "free"/"original"/"4:5"...
      "rotate": {"angle", "quarter", "flip_h", "flip_v"},  # straighten -45..45 deg, quarter turns 0..3
      "lens": {"distortion", "vignetting", "auto"},     # -100..100 (+ = fixes barrel), 0..100;
                                                        # auto = camera's own correction (RAW), default on
      "auto": {"wb", "exposure"},                       # one-tap fixes, bool
      "detail": {"sharpen", "radius", "clarity"},       # 0..100, 0..100, -100..100
      "curve": {"rgb", "r", "g", "b"},                  # point lists [[x, y], ...] in 0..1
      "hsl": {"<band>_h", "<band>_s", "<band>_l"},       # -100..100 for 8 colour bands
      "split": {"hi_hue", "hi_sat", "sh_hue", "sh_sat", "balance"},
      # 0.17.0 Lightroom-style tools, all optional and off by default:
      "basic": {"contrast", "highlights", "shadows", "whites", "blacks"},   # -100..100, before the LUT
      "detail": {..., "texture", "dehaze"},              # -100..100 each
      "pcurve": {"shadows", "darks", "lights", "highlights", "split1", "split2", "split3"},
                                                        # parametric curve -100..100, splits 0..100
      "split": {..., "sh_lum", "hi_lum", "mid_hue", "mid_sat", "mid_lum",
                "gl_hue", "gl_sat", "gl_lum", "blending"},   # full colour grading (3 wheels + global)
      "calib": {"red_hue", "red_sat", "green_hue", "green_sat", "blue_hue", "blue_sat", "shadow_tint"},
      "vignette": -100..100,                            # < 0 = lighter corners
      "vig": {"midpoint", "roundness", "feather", "highlights"},   # 0..100, -100..0, 0..100, 0..100
      "grain": {..., "roughness"},                      # 0..100, 50 = the grain before 0.17.0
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
HSL_BANDS = ("red", "orange", "yellow", "green", "aqua", "blue", "purple", "magenta")
CURVE_ID = [[0.0, 0.0], [1.0, 1.0]]
DEFAULTS.update({
    "crop": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "aspect": "free"},
    "rotate": {"angle": 0.0, "quarter": 0, "flip_h": False, "flip_v": False},
    "lens": {"distortion": 0.0, "vignetting": 0.0, "auto": True},
    "auto": {"wb": False, "exposure": False},
    "detail": {"sharpen": 0.0, "radius": 30.0, "clarity": 0.0},
    "curve": {k: copy.deepcopy(CURVE_ID) for k in ("rgb", "r", "g", "b")},
    "hsl": {f"{b}_{c}": 0.0 for b in HSL_BANDS for c in "hsl"},
    "split": {"hi_hue": 45.0, "hi_sat": 0.0, "sh_hue": 200.0, "sh_sat": 0.0, "balance": 0.0,
              "sh_lum": 0.0, "hi_lum": 0.0, "mid_hue": 30.0, "mid_sat": 0.0, "mid_lum": 0.0,
              "gl_hue": 30.0, "gl_sat": 0.0, "gl_lum": 0.0, "blending": 50.0},
})
DEFAULTS["detail"].update({"texture": 0.0, "dehaze": 0.0})
DEFAULTS["grain"]["roughness"] = 50.0
DEFAULTS.update({
    "basic": {"contrast": 0.0, "highlights": 0.0, "shadows": 0.0, "whites": 0.0, "blacks": 0.0},
    "pcurve": {"shadows": 0.0, "darks": 0.0, "lights": 0.0, "highlights": 0.0,
               "split1": 25.0, "split2": 50.0, "split3": 75.0},
    "calib": {k: 0.0 for k in ("red_hue", "red_sat", "green_hue", "green_sat", "blue_hue", "blue_sat", "shadow_tint")},
    "vig": {"midpoint": 50.0, "roundness": 0.0, "feather": 50.0, "highlights": 0.0},
})
ASPECTS = {"free": None, "original": None, "1:1": 1.0, "4:5": 4 / 5, "5:4": 5 / 4, "3:2": 3 / 2, "2:3": 2 / 3,
           "4:3": 4 / 3, "3:4": 3 / 4, "16:9": 16 / 9, "9:16": 9 / 16, "65:24": 65 / 24}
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
    d["vignette"] = _num(s.get("vignette", 0), -100, 100, 0)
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
    _clean_tools(s, d)
    return d


def _part(s, k):
    return s.get(k) if isinstance(s.get(k), dict) else {}


def _curve(pts):
    """Sorted list of 2..16 points in 0..1 with distinct x; anything odd -> straight line."""
    out = []
    for p in (pts[:16] if isinstance(pts, list) else []):
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            continue
        x, y = _num(p[0], 0, 1, -1), _num(p[1], 0, 1, -1)
        if x >= 0 and y >= 0:
            out.append([round(x, 4), round(y, 4)])
    out.sort()
    ded = []
    for p in out:
        if ded and p[0] - ded[-1][0] < 0.01:
            continue
        ded.append(p)
    return ded if len(ded) >= 2 else copy.deepcopy(CURVE_ID)


def _clean_tools(s, d):
    c, cd = _part(s, "crop"), d["crop"]
    cd["w"] = _num(c.get("w", 1), 0.02, 1, 1)
    cd["h"] = _num(c.get("h", 1), 0.02, 1, 1)
    cd["x"] = _num(c.get("x", 0), 0, 1 - cd["w"], 0)
    cd["y"] = _num(c.get("y", 0), 0, 1 - cd["h"], 0)
    for k in ("x", "y", "w", "h"):
        cd[k] = round(cd[k], 5)
    cd["aspect"] = c.get("aspect") if c.get("aspect") in ASPECTS else "free"
    r, rd = _part(s, "rotate"), d["rotate"]
    rd["angle"] = round(_num(r.get("angle", 0), -45, 45, 0), 2)
    try:
        rd["quarter"] = int(r.get("quarter", 0)) % 4
    except (TypeError, ValueError):
        rd["quarter"] = 0
    rd["flip_h"] = r.get("flip_h") is True
    rd["flip_v"] = r.get("flip_v") is True
    ln = _part(s, "lens")
    d["lens"]["distortion"] = _num(ln.get("distortion", 0), -100, 100, 0)
    d["lens"]["vignetting"] = _num(ln.get("vignetting", 0), 0, 100, 0)
    d["lens"]["auto"] = ln.get("auto") is not False
    a = _part(s, "auto")
    d["auto"] = {"wb": a.get("wb") is True, "exposure": a.get("exposure") is True}
    dt = _part(s, "detail")
    d["detail"]["sharpen"] = _num(dt.get("sharpen", 0), 0, 100, 0)
    d["detail"]["radius"] = _num(dt.get("radius", 30), 0, 100, 30)
    d["detail"]["clarity"] = _num(dt.get("clarity", 0), -100, 100, 0)
    cv = _part(s, "curve")
    for k in d["curve"]:
        if k in cv:
            d["curve"][k] = _curve(cv[k])
    h = _part(s, "hsl")
    for k in d["hsl"]:
        d["hsl"][k] = _num(h.get(k, 0), -100, 100, 0)
    sp, sd = _part(s, "split"), d["split"]
    for k in ("hi_hue", "sh_hue"):
        sd[k] = _num(sp.get(k, sd[k]), 0, 360, sd[k])
    for k in ("hi_sat", "sh_sat"):
        sd[k] = _num(sp.get(k, 0), 0, 100, 0)
    sd["balance"] = _num(sp.get("balance", 0), -100, 100, 0)
    for k in ("mid_hue", "gl_hue"):
        sd[k] = _num(sp.get(k, sd[k]), 0, 360, sd[k])
    for k in ("mid_sat", "gl_sat"):
        sd[k] = _num(sp.get(k, 0), 0, 100, 0)
    for k in ("sh_lum", "hi_lum", "mid_lum", "gl_lum"):
        sd[k] = _num(sp.get(k, 0), -100, 100, 0)
    sd["blending"] = _num(sp.get("blending", 50), 0, 100, 50)
    d["detail"]["texture"] = _num(dt.get("texture", 0), -100, 100, 0)
    d["detail"]["dehaze"] = _num(dt.get("dehaze", 0), -100, 100, 0)
    for part in ("basic", "calib"):
        src = _part(s, part)
        for k in d[part]:
            d[part][k] = _num(src.get(k, 0), -100, 100, 0)
    pc, pd = _part(s, "pcurve"), d["pcurve"]
    for k in ("shadows", "darks", "lights", "highlights"):
        pd[k] = _num(pc.get(k, 0), -100, 100, 0)
    # the three splits stay in order with a little room between them
    s1 = _num(pc.get("split1", 25), 5, 85, 25)
    s2 = _num(pc.get("split2", 50), s1 + 5, 90, 50)
    s3 = _num(pc.get("split3", 75), s2 + 5, 95, 75)
    pd.update(split1=s1, split2=s2, split3=s3)
    v, vd = _part(s, "vig"), d["vig"]
    vd["midpoint"] = _num(v.get("midpoint", 50), 0, 100, 50)
    vd["roundness"] = _num(v.get("roundness", 0), -100, 0, 0)
    vd["feather"] = _num(v.get("feather", 50), 0, 100, 50)
    vd["highlights"] = _num(v.get("highlights", 0), 0, 100, 0)


def has_geometry(s):
    c, r, ln = s["crop"], s["rotate"], s["lens"]
    return (c["w"] < 1 or c["h"] < 1 or c["aspect"] not in ("free", "original") or r["angle"] != 0
            or r["quarter"] or r["flip_h"] or r["flip_v"] or ln["distortion"] != 0 or ln["vignetting"] > 0)


def has_curve(s):
    return any(v != CURVE_ID for v in s["curve"].values())


def has_hsl(s):
    return any(v != 0 for v in s["hsl"].values())


def has_split(s):
    sp = s["split"]
    return any(sp[k] != 0 for k in ("hi_sat", "sh_sat", "mid_sat", "gl_sat", "sh_lum", "hi_lum", "mid_lum", "gl_lum"))


def has_basic(s):
    return any(v != 0 for v in s["basic"].values())


def has_pcurve(s):
    return any(s["pcurve"][k] != 0 for k in ("shadows", "darks", "lights", "highlights"))


def has_calib(s):
    return any(v != 0 for v in s["calib"].values())


def geometry_only(s):
    """Just the crop / rotate / lens part (for the "before" picture, so both halves line up)."""
    return {k: copy.deepcopy(s[k]) for k in ("crop", "rotate", "lens")}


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
    if has_basic(s):
        parts.append("tone sliders")
    if s["detail"]["dehaze"]:
        parts.append(f"dehaze {s['detail']['dehaze']:+g}")
    if s["detail"]["texture"]:
        parts.append(f"texture {s['detail']['texture']:+g}")
    if s["crop"]["w"] < 1 or s["crop"]["h"] < 1 or s["crop"]["aspect"] not in ("free", "original"):
        parts.append("crop" + (f" {s['crop']['aspect']}" if s["crop"]["aspect"] not in ("free", "original") else ""))
    r = s["rotate"]
    if r["angle"]:
        parts.append(f"straightened {r['angle']:+g}°")
    if r["quarter"]:
        parts.append(f"turned {r['quarter'] * 90}°")
    if r["flip_h"] or r["flip_v"]:
        parts.append("flipped")
    if s["lens"]["distortion"] or s["lens"]["vignetting"]:
        parts.append("lens fix")
    if s["auto"]["wb"]:
        parts.append("auto WB")
    if s["auto"]["exposure"]:
        parts.append("auto exposure")
    if s["detail"]["sharpen"]:
        parts.append(f"sharpen {s['detail']['sharpen']:g}")
    if s["detail"]["clarity"]:
        parts.append(f"clarity {s['detail']['clarity']:+g}")
    if has_curve(s) or has_pcurve(s):
        parts.append("tone curve")
    if has_hsl(s):
        parts.append("HSL")
    if has_split(s):
        parts.append("colour grading")
    if has_calib(s):
        parts.append("calibration")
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
    "vignette": ("vignette", "vig"),
    "border": ("border",),
    "crop": ("crop", "rotate"),
    "lens": ("lens",),
    "auto": ("auto",),
    "detail": ("detail",),
    "curve": ("curve", "pcurve"),
    "basic": ("basic",),
    "calib": ("calib",),
    "hsl": ("hsl",),
    "split": ("split",),
}


def merge(base, source, groups):
    """Copy the chosen setting groups (COPY_GROUPS keys) from source onto base."""
    out = copy.deepcopy(base)
    for g in groups:
        for k in COPY_GROUPS.get(g, ()):
            out[k] = copy.deepcopy(source.get(k))
    return clean(out)
