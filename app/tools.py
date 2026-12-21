"""Optional editing tools (0.14.0): crop, straighten/rotate, lens correction, auto white
balance/exposure, sharpening, clarity, tone curve, per-colour HSL and split toning.
0.17.0 adds the Lightroom-style tools: contrast/highlights/shadows/whites/blacks, texture,
dehaze, parametric curve, full colour grading (shadows/midtones/highlights/global, blending)
and calibration (red/green/blue primaries, shadow tint).

All of them are off by default and only change the rendered copy; the original is never
touched. Geometry (camera lens profile -> lens -> quarter turns/flips -> straighten -> crop) runs first, on the
linear image, and is defined in fractions of the photo so a preview and the full-size file
show the same part of the picture.
"""
import math

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
DIST_MAX = 0.25     # lens distortion at slider 100
LENS_VIG_MAX = 1.0  # corner brightening at slider 100 (+1 = twice as bright, i.e. +1 EV)
GEO_ROWS = 256


# ---------------- geometry ----------------
def _aspect_ratio(aspect, frame_ratio):
    from . import look
    if aspect == "original":
        return frame_ratio
    return look.ASPECTS.get(aspect)


def crop_box(s, w, h):
    """Crop rectangle (x0, y0, x1, y1) in pixels of a w x h straightened frame. A fixed
    aspect ratio is enforced by shrinking the chosen box around its centre."""
    c = s["crop"]
    x, y, cw, ch = c["x"] * w, c["y"] * h, c["w"] * w, c["h"] * h
    ratio = _aspect_ratio(c["aspect"], w / h)
    if ratio:
        if cw / ch > ratio:
            nw = ch * ratio
            x += (cw - nw) / 2
            cw = nw
        else:
            nh = cw / ratio
            y += (ch - nh) / 2
            ch = nh
    return x, y, x + cw, y + ch


def turned_size(h, w, s):
    """(h, w) after the quarter turns."""
    return (w, h) if s["rotate"]["quarter"] % 2 else (h, w)


def geo_frame(full, s):
    """Full-size (h, w) of the photo after crop/rotate (what the final JPEG is made of)."""
    from . import look
    if not look.has_geometry(s):
        return full
    h, w = turned_size(full[0], full[1], s)
    x0, y0, x1, y1 = crop_box(s, w, h)
    return max(1, int(round(y1 - y0))), max(1, int(round(x1 - x0)))


def _warp_params(s, w, h):
    """Rotation, distortion and the zoom that keeps the warped picture free of empty edges."""
    th = math.radians(s["rotate"]["angle"])
    k = -s["lens"]["distortion"] / 100.0 * DIST_MAX
    rd = math.hypot(w, h) / 2
    cos, sin = math.cos(th), math.sin(th)
    # boundary of the output frame (centred coordinates)
    n = 64
    t = np.linspace(-0.5, 0.5, n)
    bx = np.concatenate([t * w, t * w, np.full(n, -w / 2), np.full(n, w / 2)])
    by = np.concatenate([np.full(n, -h / 2), np.full(n, h / 2), t * h, t * h])

    def inside(z):
        px, py = bx / z, by / z
        qx, qy = cos * px - sin * py, sin * px + cos * py
        f = 1 + k * (qx * qx + qy * qy) / (rd * rd)
        return np.all(np.abs(qx * f) <= w / 2 + 1e-6) and np.all(np.abs(qy * f) <= h / 2 + 1e-6)

    lo, hi = 0.3, 6.0
    if inside(lo):
        return th, k, rd, lo
    for _ in range(40):
        mid = (lo + hi) / 2
        if inside(mid):
            hi = mid
        else:
            lo = mid
    return th, k, rd, hi


def camera_lens(lin, prof):
    """Undo the lens distortion with the camera's own correction values (see
    processing.read_lens_profile). Same size out; the camera's scale keeps the edges filled."""
    k2, k4, k6, sc = prof
    h, w = lin.shape[:2]
    rd = math.hypot(w, h) / 2
    src = np.ascontiguousarray(lin, np.float32)
    out = np.empty((h, w, 3), np.float32)
    px = np.arange(w, dtype=np.float32) + 0.5 - w / 2
    for r0 in range(0, h, GEO_ROWS):
        r1 = min(h, r0 + GEO_ROWS)
        py = (np.arange(r0, r1, dtype=np.float32) + 0.5 - h / 2)[:, None]
        rs2 = (px[None, :] ** 2 + py * py) * (sc * sc / (rd * rd))
        f = sc * (1 + rs2 * (k2 + rs2 * (k4 + rs2 * k6)))
        out[r0:r1] = _bilinear(src, px[None, :] * f + w / 2 - 0.5, py * f + h / 2 - 0.5)
    return out


def apply_geometry(lin, s, cam=None):
    """Crop / rotate / lens-correct a linear image (any size; all in fractions of the photo).
    cam = the camera's lens profile (RAW only), applied first when s["lens"]["auto"] is on."""
    from . import look
    if cam and s["lens"]["auto"]:
        lin = camera_lens(lin, cam)
    if not look.has_geometry(s):
        return lin
    r = s["rotate"]
    if r["quarter"]:
        lin = np.rot90(lin, -r["quarter"])  # clockwise
    if r["flip_h"]:
        lin = lin[:, ::-1]
    if r["flip_v"]:
        lin = lin[::-1]
    h, w = lin.shape[:2]
    x0, y0, x1, y1 = crop_box(s, w, h)
    ow, oh = max(1, int(round(x1 - x0))), max(1, int(round(y1 - y0)))
    if r["angle"] == 0 and s["lens"]["distortion"] == 0 and s["lens"]["vignetting"] == 0:
        xi, yi = int(round(x0)), int(round(y0))
        return np.ascontiguousarray(lin[yi:yi + oh, xi:xi + ow], np.float32)
    th, k, rd, z = _warp_params(s, w, h)
    vig = s["lens"]["vignetting"] / 100.0 * LENS_VIG_MAX
    cos, sin = math.cos(th), math.sin(th)
    src = np.ascontiguousarray(lin, np.float32)
    out = np.empty((oh, ow, 3), np.float32)
    px = (x0 + np.arange(ow, dtype=np.float32) + 0.5 - w / 2) / z
    for r0 in range(0, oh, GEO_ROWS):
        r1 = min(oh, r0 + GEO_ROWS)
        py = ((y0 + np.arange(r0, r1, dtype=np.float32) + 0.5 - h / 2) / z)[:, None]
        qx = cos * px[None, :] - sin * py
        qy = sin * px[None, :] + cos * py
        rr = (qx * qx + qy * qy) / (rd * rd)
        f = 1 + k * rr
        sx = qx * f + w / 2 - 0.5
        sy = qy * f + h / 2 - 0.5
        blk = _bilinear(src, sx, sy)
        if vig > 0:
            rs = ((sx - w / 2 + 0.5) ** 2 + (sy - h / 2 + 0.5) ** 2) / (rd * rd)
            blk *= (1 + vig * rs * rs ** 0.5)[..., None]
        out[r0:r1] = blk
    return out


def _bilinear(img, sx, sy):
    h, w = img.shape[:2]
    sx = np.clip(sx, 0, w - 1)
    sy = np.clip(sy, 0, h - 1)
    x0 = np.minimum(sx.astype(np.int32), w - 2) if w > 1 else np.zeros(sx.shape, np.int32)
    y0 = np.minimum(sy.astype(np.int32), h - 2) if h > 1 else np.zeros(sy.shape, np.int32)
    fx = (sx - x0)[..., None]
    fy = (sy - y0)[..., None]
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    top = img[y0, x0] * (1 - fx) + img[y0, x1] * fx
    bot = img[y1, x0] * (1 - fx) + img[y1, x1] * fx
    return top * (1 - fy) + bot * fy


# ---------------- auto white balance / exposure ----------------
def auto_gain(sample, s, wb):
    """Extra per-channel gain (linear) for auto white balance and auto exposure, from the
    statistics of the whole (cropped) photo. sample: linear image, any size."""
    a = s["auto"]
    if not (a["wb"] or a["exposure"]):
        return np.ones(3, np.float32)
    h, w = sample.shape[:2]
    step = max(1, int(math.sqrt(h * w / 60000)))
    px = sample[::step, ::step].reshape(-1, 3) * wb
    gain = np.ones(3, np.float32)
    lum = px @ LUMA
    if a["wb"]:
        lo, hi = np.percentile(lum, [10, 97])
        m = (lum >= lo) & (lum <= hi)
        mean = px[m].mean(0) if m.sum() > 100 else px.mean(0)
        mean = np.maximum(mean, 1e-5)
        g = mean[1] / mean
        g /= float(g @ LUMA)  # keep the brightness
        gain = np.clip(g, 0.6, 1.6).astype(np.float32)
        lum = (px * gain) @ LUMA
    if a["exposure"]:
        med = max(float(np.median(lum)), 1e-4)
        ev = math.log2(0.14 / med)
        if ev > 0:  # brighten only as far as the highlights allow (no new clipping)
            p99 = max(float(np.percentile(lum, 99)), 1e-4)
            ev = min(ev, max(0.0, math.log2(0.95 / p99)))
        ev = max(-2.0, min(1.5, ev))
        gain = gain * np.float32(2.0 ** ev)
    return gain.astype(np.float32)


# ---------------- sharpening and clarity ----------------
def sharpen(lin, s, scale, blur):
    """Unsharp mask on brightness (gamma-encoded, so no dark halos). scale = this image's
    pixels per full-size pixel, so the radius follows the photo."""
    d = s["detail"]
    amt = d["sharpen"] / 100.0
    if amt <= 0:
        return lin
    sigma = (0.5 + 2.5 * d["radius"] / 100.0) * scale
    y = np.maximum(lin @ LUMA, 1e-6)
    g = np.power(y, 1 / 2.2)
    detail = g - blur(g, sigma)
    g2 = np.maximum(g + 1.5 * amt * detail, 0.0)
    ratio = np.power(g2 / np.maximum(g, 1e-4), 2.2)
    return lin * np.clip(ratio, 0.0, 4.0)[..., None]


CLARITY_SIDE = 480  # clarity's blurred brightness layer is made at this short edge


def clarity_layer(srgb_small, blur):
    """Blurred brightness of the whole photo (small copy) for local contrast."""
    y = srgb_small @ LUMA
    sh = min(y.shape)
    return blur(y, 0.02 * sh)


def apply_clarity(block, base, amt):
    """block: sRGB (rows, w, 3); base: blurred brightness at the same pixels."""
    y = block @ LUMA
    mid = np.clip(4 * y * (1 - y), 0.0, 1.0)
    delta = (y - base) * mid * (1.2 * amt)
    return block + delta[..., None]


TEXTURE_SIGMAS = (0.8, 3.0)  # full-size pixels: the band of "medium" detail (skin, foliage, fabric)


def texture(lin, s, scale, blur):
    """Boost (or smooth, < 0) medium-sized detail on brightness. Finer than clarity, coarser
    than sharpening, and gentle in the shadows and highlights."""
    amt = s["detail"]["texture"] / 100.0
    if not amt:
        return lin
    y = np.maximum(lin @ LUMA, 1e-6)
    g = np.power(y, 1 / 2.2)
    a, b = (sg * scale for sg in TEXTURE_SIGMAS)
    fine = blur(g, a) if a > 0.3 else g
    band = fine - blur(g, b)
    mid = np.clip(4 * g * (1 - g), 0.2, 1.0)
    g2 = np.maximum(g + (1.6 if amt > 0 else 1.0) * amt * band * mid, 0.0)
    ratio = np.power(g2 / np.maximum(g, 1e-4), 2.2)
    return lin * np.clip(ratio, 0.0, 4.0)[..., None]


DEHAZE_SIDE = 320  # the haze map is worked out on a copy with this short edge


def dehaze_layer(srgb_small, amt, blur):
    """Haze map (dark channel, smoothed) of the whole photo and the haze colour.
    Returns (map 0..1 at the small size, airlight RGB)."""
    dark = srgb_small.min(-1)
    sh = min(dark.shape)
    r = max(1, int(0.012 * sh))
    # minimum filter over a square patch (separable)
    pad = np.pad(dark, r, mode="edge")
    m = pad[:, : dark.shape[1]].copy()
    for i in range(1, 2 * r + 1):
        np.minimum(m, pad[:, i: i + dark.shape[1]], out=m)
    m2 = m[: dark.shape[0]].copy()
    for i in range(1, 2 * r + 1):
        np.minimum(m2, m[i: i + dark.shape[0]], out=m2)
    flat = m2.ravel()
    n = max(1, flat.size // 1000)
    idx = np.argpartition(flat, -n)[-n:]
    air = srgb_small.reshape(-1, 3)[idx].mean(0)
    air = np.clip(np.maximum(air, 0.6), 0.6, 1.0).astype(np.float32)
    hz = blur(m2 / max(float(air.min()), 1e-3), 0.03 * sh)
    return np.clip(hz, 0.0, 1.0).astype(np.float32), air


def apply_dehaze(block, hz, air, amt):
    """block: sRGB (rows, w, 3); hz: haze map at the same pixels. amt -1..1."""
    if amt > 0:
        t = np.maximum(1.0 - 0.9 * amt * hz, 0.2)[..., None]
        return (block - air) / t + air
    k = (-amt * (0.15 + 0.45 * hz))[..., None]
    return block * (1 - k) + air * k


# ---------------- basic tone sliders (before the LUT) ----------------
def bump(x, centre, width):
    """Smooth bump that is 0 at both ends of the range (black stays black, white stays white)."""
    return np.exp(-((x - centre) / width) ** 2) * np.clip(4 * x * (1 - x), 0, 1) ** 0.5


def basic_table(b, n=1024):
    """Contrast, highlights, shadows, whites and blacks as one brightness curve (0..1 -> 0..1)."""
    x = np.linspace(0, 1, n)
    y = x.copy()
    c = b["contrast"] / 100.0
    if c:
        s = y * y * (3 - 2 * y)
        y = y + c * 0.6 * (s - y) if c > 0 else y + c * 0.45 * (s - y)
    for amt, centre, width, gain in ((b["shadows"], 0.25, 0.2, 0.22), (b["highlights"], 0.75, 0.2, 0.22),
                                     (b["blacks"], 0.06, 0.09, 0.12), (b["whites"], 0.94, 0.09, 0.12)):
        if amt:
            y = y + (amt / 100.0) * gain * bump(y, centre, width)
    if b["whites"] > 0:   # whites also move the white point down a little (brighter whites)
        y = np.minimum(y / (1 - 0.08 * b["whites"] / 100.0), 1.0) * 1.0
    if b["blacks"] < 0:   # and blacks the black point
        k = -0.05 * b["blacks"] / 100.0
        y = np.maximum((y - k) / (1 - k), 0.0)
    return np.maximum.accumulate(np.clip(y, 0, 1)).astype(np.float32)


def pcurve_table(pc, n=1024):
    """Lightroom-style parametric curve: four region sliders split at three points."""
    x = np.linspace(0, 1, n)
    y = x.copy()
    s1, s2, s3 = pc["split1"] / 100.0, pc["split2"] / 100.0, pc["split3"] / 100.0
    for k, c, w in (("shadows", s1 / 2, max(s1 / 2, 0.06)), ("darks", (s1 + s2) / 2, max((s2 - s1) / 1.4, 0.06)),
                    ("lights", (s2 + s3) / 2, max((s3 - s2) / 1.4, 0.06)), ("highlights", (s3 + 1) / 2, max((1 - s3) / 2, 0.06))):
        if pc[k]:
            y = y + (pc[k] / 100.0) * 0.18 * bump(x, c, w)
    return np.maximum.accumulate(np.clip(y, 0, 1)).astype(np.float32)


# ---------------- calibration ----------------
CAL_HUE_MAX = 25.0  # degrees a primary turns at hue +-100


def calib_matrix(c):
    """3x3 matrix (linear RGB) that turns and (de)saturates the red, green and blue primaries
    like Lightroom's calibration panel. Neutral greys stay neutral."""
    axis = np.ones(3) / math.sqrt(3)
    cols = []
    for i, name in enumerate(("red", "green", "blue")):
        p = np.eye(3)[i]
        th = math.radians(c[f"{name}_hue"] / 100.0 * CAL_HUE_MAX)
        # Rodrigues: rotate about the grey axis (positive = towards the next primary, hue up)
        p = p * math.cos(th) + np.cross(axis, p) * math.sin(th) + axis * (axis @ p) * (1 - math.cos(th))
        grey = p.mean()
        p = grey + (p - grey) * (1 + 0.6 * c[f"{name}_sat"] / 100.0)
        cols.append(p)
    m = np.stack(cols, 1)
    m = m / (m @ np.ones(3))[:, None]  # white stays white
    return m.astype(np.float32)


def pre_look(block, p):
    """Basic tone sliders and the calibration shadow tint on an sRGB block, before the LUT."""
    if "basic" in p:
        y = np.clip(block @ LUMA, 0.0, 1.0)
        tab = p["basic"]
        y2 = np.interp(y, np.linspace(0, 1, len(tab)), tab).astype(np.float32)
        ratio = y2 / np.maximum(y, 1e-3)
        # ratio keeps the colours; near black, where a ratio explodes, add instead
        w = np.clip(y / 0.04, 0.0, 1.0)
        block = np.clip(block, 0.0, None) * (w * ratio)[..., None] + ((1 - w) * (y2 - y))[..., None] + \
            np.clip(block, 0.0, None) * (1 - w)[..., None]
    if "shadow_tint" in p:
        y = np.clip(block @ LUMA, 0.0, 1.0)
        ws = np.clip(1 - y / 0.5, 0.0, 1.0) ** 1.5
        block = block + (ws[..., None] * p["shadow_tint"])
    return block


# ---------------- tone curve ----------------
def curve_table(pts, n=1024):
    """Monotone cubic (Fritsch-Carlson) through the points -> n samples of 0..1."""
    x = np.array([p[0] for p in pts], np.float64)
    y = np.array([p[1] for p in pts], np.float64)
    xs = np.linspace(0, 1, n)
    if len(x) == 2:
        return np.interp(xs, x, y).astype(np.float32)
    dx = np.diff(x)
    dk = np.diff(y) / dx
    m = np.empty_like(y)
    m[0], m[-1] = dk[0], dk[-1]
    for i in range(1, len(x) - 1):
        m[i] = 0.0 if dk[i - 1] * dk[i] <= 0 else \
            3 * (dx[i - 1] + dx[i]) / ((2 * dx[i] + dx[i - 1]) / dk[i - 1] + (dx[i] + 2 * dx[i - 1]) / dk[i])
    idx = np.clip(np.searchsorted(x, xs) - 1, 0, len(x) - 2)
    h = dx[idx]
    t = (xs - x[idx]) / h
    t2, t3 = t * t, t * t * t
    out = ((2 * t3 - 3 * t2 + 1) * y[idx] + (t3 - 2 * t2 + t) * h * m[idx]
           + (-2 * t3 + 3 * t2) * y[idx + 1] + (t3 - t2) * h * m[idx + 1])
    out = np.where(xs < x[0], y[0], np.where(xs > x[-1], y[-1], out))
    return np.clip(out, 0, 1).astype(np.float32)


def prepare(s):
    """Tables that stay the same for every strip of one render."""
    from . import look
    p = {}
    if look.has_curve(s) or look.has_pcurve(s):
        p["curve"] = {k: curve_table(v) for k, v in s["curve"].items() if v != look.CURVE_ID}
        if look.has_pcurve(s):  # parametric first, then the point curve (as in Lightroom)
            par = pcurve_table(s["pcurve"])
            pt = p["curve"].get("rgb")
            p["curve"]["rgb"] = par if pt is None else np.interp(par, np.linspace(0, 1, len(pt)), pt).astype(np.float32)
    if look.has_hsl(s):
        h = s["hsl"]
        p["hsl"] = np.array([[h[f"{b}_{c}"] / 100.0 for c in "hsl"] for b in look.HSL_BANDS], np.float32)
    if look.has_split(s):
        sp = s["split"]
        tint = lambda k: _tint(sp[f"{k}_hue"]) * (sp[f"{k}_sat"] / 100.0 * 0.22)  # noqa: E731
        p["split"] = (tint("hi"), tint("sh"), 0.5 - sp["balance"] / 250.0,
                      tint("mid") * 0.8, tint("gl") * 0.6,
                      np.array([sp[f"{k}_lum"] / 100.0 for k in ("sh", "mid", "hi", "gl")], np.float32),
                      2.0 ** ((50.0 - sp["blending"]) / 50.0))
    return p


def prepare_pre(s):
    """Tables for the steps before the LUT (pre_look) and the calibration matrix."""
    from . import look
    p = {}
    if look.has_basic(s):
        p["basic"] = basic_table(s["basic"])
    c = s["calib"]
    if c["shadow_tint"]:
        p["shadow_tint"] = np.array([-0.5, 1.0, -0.5], np.float32) * (-c["shadow_tint"] / 100.0 * 0.06)
    if any(c[k] for k in c if k != "shadow_tint"):
        p["calib"] = calib_matrix(c)
    return p


def _tint(hue):
    rgb = _hsv_to_rgb(np.array([hue / 360.0]), np.array([1.0]), np.array([1.0]))[0]
    return (rgb - float(rgb @ LUMA)).astype(np.float32)


# Hue centres (degrees) of the HSL colour bands, in look.HSL_BANDS order
HSL_CENTRES = np.array([0, 30, 60, 120, 180, 240, 280, 320], np.float32)


def _rgb_to_hsv(x):
    mx = x.max(-1)
    mn = x.min(-1)
    c = mx - mn
    safe = np.where(c > 1e-6, c, 1.0)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    hr = ((g - b) / safe) % 6
    hg = (b - r) / safe + 2
    hb = (r - g) / safe + 4
    h = np.where(mx == r, hr, np.where(mx == g, hg, hb)) / 6.0
    h = np.where(c > 1e-6, h, 0.0)
    s = np.where(mx > 1e-6, c / np.maximum(mx, 1e-6), 0.0)
    return h % 1.0, s, mx


def _hsv_to_rgb(h, s, v):
    i = np.floor(h * 6).astype(np.int32) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    r = np.choose(i, [v, q, p, p, t, v])
    g = np.choose(i, [t, v, v, q, p, p])
    b = np.choose(i, [p, p, t, v, v, q])
    return np.stack([r, g, b], -1)


def _band_values(hdeg, table):
    """Per-pixel (dh, ds, dl) interpolated between the neighbouring colour bands."""
    xp = np.concatenate([HSL_CENTRES - 360, HSL_CENTRES, HSL_CENTRES + 360])
    out = []
    for c in range(3):
        fp = np.tile(table[:, c], 3)
        out.append(np.interp(hdeg, xp, fp).astype(np.float32))
    return out


def colour_tools(block, p):
    """Tone curve -> HSL -> split toning on an sRGB block (rows, w, 3), after the LUT."""
    if "curve" in p:
        np.clip(block, 0.0, 1.0, out=block)
        cv = p["curve"]
        if "rgb" in cv:
            block = np.interp(block, np.linspace(0, 1, len(cv["rgb"])), cv["rgb"]).astype(np.float32)
        for i, k in enumerate("rgb"):
            if k in cv:
                block[..., i] = np.interp(block[..., i], np.linspace(0, 1, len(cv[k])), cv[k])
    if "hsl" in p:
        x = np.clip(block, 0.0, 1.0)
        h, s, v = _rgb_to_hsv(x)
        dh, ds, dl = _band_values(h * 360.0, p["hsl"])
        h2 = (h + dh * (30.0 / 360.0)) % 1.0
        s2 = np.clip(s * (1 + ds), 0.0, 1.0)
        v2 = np.clip(v * (1 + 0.5 * dl * s), 0.0, 1.0)
        block = _hsv_to_rgb(h2, s2, v2).astype(np.float32)
    if "split" in p:
        hi, sh, pivot, mid, gl, lum, ex = p["split"]
        y = np.clip(block @ LUMA, 0.0, 1.0)
        wh = np.clip((y - pivot) / max(1 - pivot, 1e-3), 0, 1)
        ws = np.clip((pivot - y) / max(pivot, 1e-3), 0, 1)
        if ex != 1.0:  # blending: < 50 keeps the wheels apart, > 50 lets them overlap
            wh, ws = wh ** ex, ws ** ex
        wm = np.clip(1 - wh - ws, 0, 1)
        block = block + wh[..., None] * hi + ws[..., None] * sh
        if mid.any():
            block = block + wm[..., None] * mid
        if gl.any():
            block = block + gl
        if lum.any():
            f = 1 + 0.35 * (ws * lum[0] + wm * lum[1] + wh * lum[2] + lum[3])
            block = block * f[..., None]
    return block
