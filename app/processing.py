"""RAW development, LUT, grain and vignette.

Pipeline (render):
  RAW -> neutral linear conversion (camera white balance, no auto brightness)
      -> crop / straighten / lens correction (tools.apply_geometry, done by the caller)
      -> noise reduction (optional, scaled by the photo's ISO) -> sharpening
      -> auto white balance / exposure + exposure / white-balance sliders (linear light)
      -> halation and bloom (linear light)
      -> sRGB -> clarity -> LUT (with strength) -> tone curve -> HSL -> split toning
      -> vignette -> grain -> border -> JPEG
"""
import hashlib
import os
import subprocess
from collections import OrderedDict

import numpy as np
from PIL import Image, ImageOps

from . import config, tools

ROWS = 256  # process big images in strips to keep memory low
LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)

DEFAULT_PARAMS = {"exposure": 0.0, "temp": 0.0, "tint": 0.0, "grain": 0.0, "vignette": 0.0}


def clean_params(p):
    p = p or {}
    out = {}
    for key, lo, hi in (("exposure", -3, 3), ("temp", -100, 100), ("tint", -100, 100),
                        ("grain", 0, 100), ("vignette", 0, 100)):
        try:
            out[key] = float(min(hi, max(lo, float(p.get(key, 0) or 0))))
        except (TypeError, ValueError):
            out[key] = 0.0
    # LUT strength (0-100 %) is only kept when the caller chose one; otherwise the LUT's
    # saved default is filled in later (luts.with_strength).
    if p.get("strength") is not None:
        try:
            out["strength"] = float(min(100, max(0, float(p["strength"]))))
        except (TypeError, ValueError):
            pass
    return out


def apply_look(rgb, lut, strength=100.0):
    """LUT on sRGB values (n, 3); below 100 % it is blended with the picture without the LUT."""
    looked = _apply_lut(rgb, lut)
    s = float(strength) / 100.0
    if s >= 1.0:
        return looked  # exactly the pre-0.6.0 result
    return rgb + (looked - rgb) * s


def _linear_to_srgb(x):
    np.clip(x, 0.0, 1.0, out=x)
    low = x * 12.92
    high = 1.055 * np.power(x, 1 / 2.4) - 0.055
    return np.where(x <= 0.0031308, low, high).astype(np.float32)


def _srgb_to_linear(x):
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


try:  # HEIC/HEIF (iPhone) and AVIF support for Pillow
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        pillow_heif.register_avif_opener()
    except Exception:
        pass
except ImportError:
    pass


class UnsupportedImage(Exception):
    pass


def sniff(path):
    """Guess the file type from its first bytes (for error messages)."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
        size = os.path.getsize(path)
    except OSError as e:
        return f"unreadable ({e})"
    kinds = [
        (b"\xff\xd8\xff", "JPEG"), (b"\x89PNG", "PNG"), (b"IIRO", "Olympus ORF RAW"),
        (b"IIRS", "Olympus ORF RAW"), (b"MMOR", "Olympus ORF RAW"), (b"FUJIFILM", "Fuji RAF RAW"),
        (b"II*\x00", "TIFF-based (DNG/NEF/ARW/CR2 ...)"), (b"MM\x00*", "TIFF-based (DNG/NEF ...)"),
        (b"\x00\x00\x00\x0cJXL", "JPEG XL"), (b"\xff\x0a", "JPEG XL"),
        (b"<", "HTML/XML text, not an image"), (b"{", "JSON text, not an image"),
    ]
    kind = next((name for magic, name in kinds if head.startswith(magic)), None)
    if not kind and head[4:8] == b"ftyp":
        brand = head[8:12].decode("ascii", "replace")
        kind = {"heic": "HEIC", "heix": "HEIC", "mif1": "HEIF", "avif": "AVIF",
                "crx ": "Canon CR3 RAW"}.get(brand, f"ISO media '{brand}' (video?)")
    return f"{kind or 'unknown type, starts with ' + head[:8].hex()}, {size / 1e6:.1f} MB"


def decode(path, half_size=False):
    """Return a linear float32 RGB image (H, W, 3) in 0..1."""
    return decode_info(path, half_size)[0]


def decode_info(path, half_size=False):
    """Like decode, plus the (height, width) of the full-size picture (also for half_size)."""
    try:
        import rawpy
        with rawpy.imread(path) as raw:
            rgb = raw.postprocess(
                use_camera_wb=True,
                no_auto_bright=True,
                output_bps=16,
                gamma=(1, 1),
                half_size=half_size,
                output_color=rawpy.ColorSpace.sRGB,
            )
            sz = raw.sizes
        full = rgb.shape[:2]
        if half_size:
            fh, fw = sz.height, sz.width
            if sz.flip in (5, 6):
                fh, fw = fw, fh
            full = (fh, fw) if abs(fh / fw - rgb.shape[0] / rgb.shape[1]) < 0.02 else \
                (rgb.shape[0] * 2, rgb.shape[1] * 2)
        return rgb.astype(np.float32) / 65535.0, full
    except Exception as raw_error:
        # Not a RAW file (e.g. JPEG/HEIC from a phone): open it normally.
        try:
            img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        except Exception as img_error:
            raise UnsupportedImage(
                f"Cannot read this file ({sniff(path)}). "
                f"RAW reader: {type(raw_error).__name__}: {raw_error}. "
                f"Image reader: {img_error}"
            ) from img_error
        full = (img.height, img.width)
        if half_size:
            img.thumbnail((img.width // 2, img.height // 2))
        return _srgb_to_linear(np.asarray(img, np.float32) / 255.0), full


def resize_linear(lin, max_side):
    h, w = lin.shape[:2]
    scale = max_side / max(h, w)
    if scale >= 1:
        return lin
    size = (max(1, int(w * scale)), max(1, int(h * scale)))
    chans = [np.asarray(Image.fromarray(lin[..., c], "F").resize(size, Image.BILINEAR)) for c in range(3)]
    return np.stack(chans, -1).astype(np.float32)


def _apply_lut(rgb, lut):
    """Trilinear interpolation. rgb: (n, 3) float in 0..1."""
    t, n = lut.table, lut.size
    x = (rgb - lut.dmin) / (lut.dmax - lut.dmin)
    x = np.clip(x, 0.0, 1.0) * (n - 1)
    i0 = np.minimum(np.floor(x).astype(np.int32), n - 2)
    f = x - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    r1, g1, b1 = r0 + 1, g0 + 1, b0 + 1
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
    c00 = t[b0, g0, r0] * (1 - fr) + t[b0, g0, r1] * fr
    c01 = t[b1, g0, r0] * (1 - fr) + t[b1, g0, r1] * fr
    c10 = t[b0, g1, r0] * (1 - fr) + t[b0, g1, r1] * fr
    c11 = t[b1, g1, r0] * (1 - fr) + t[b1, g1, r1] * fr
    c0 = c00 * (1 - fg) + c10 * fg
    c1 = c01 * (1 - fg) + c11 * fg
    return c0 * (1 - fb) + c1 * fb


def wb_gain(p, base_ev=None):
    """Per-channel multiplier (linear light) for the exposure/temperature/tint sliders."""
    ev = config.BASE_EXPOSURE_EV if base_ev is None else base_ev
    return np.array([
        1 + 0.25 * p["temp"] / 100,
        1 - 0.15 * p["tint"] / 100,
        1 - 0.25 * p["temp"] / 100,
    ], np.float32) * (2.0 ** (p["exposure"] + ev))


def vignette_factor(h, w, strength):
    """Darkening multiplier (H, W) for the vignette slider (strength 0..1)."""
    xs = (np.arange(w, dtype=np.float32) - w / 2) / (w / 2)
    aspect = h / w
    ys = (np.arange(h, dtype=np.float32) - h / 2) / (h / 2) * aspect
    d = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2) / np.sqrt(1 + aspect ** 2)
    return 1 - strength * 0.75 * np.power(d, 2.2)


def look_defaults():
    from . import look
    return look.DEFAULTS


def vignette_shaped(block, xs, yf, aspect, amt, vo):
    """Vignette with Lightroom-style shape options. xs: -1..1 across the frame (columns),
    yf: -1..1 down the frame (these rows). amt -1..1 (< 0 = lighter corners).
    roundness 0 = round (the plain vignette), -50 = follows the frame's shape as an
    ellipse, -100 = rounded rectangle; midpoint moves where it starts; feather = softness;
    highlights keeps bright parts (lights, sky) from being darkened."""
    q = -vo["roundness"] / 100.0
    if q <= 0.5:
        yc = aspect * (1 - 2 * q) + 2 * q          # circle (q=0) -> frame ellipse (q=0.5)
        yy = yf * yc
        d = np.sqrt(xs[None, :] ** 2 + yy[:, None] ** 2) / np.sqrt(1 + yc ** 2)
    else:
        n = 2 + (q - 0.5) * 12                     # ellipse -> rounded rectangle
        d = ((np.abs(xs[None, :]) ** n + np.abs(yf[:, None]) ** n) / 2) ** (1 / n)
    d = d * 2.0 ** ((50.0 - vo["midpoint"]) / 50.0)
    g = np.power(np.minimum(d, 1.6), 2.2 * 2.0 ** ((50.0 - vo["feather"]) / 25.0))
    g = np.minimum(g, 1.0 / 0.75)
    if amt > 0:
        f = 1 - amt * 0.75 * g
        if vo["highlights"]:
            hl = _smoothstep(0.55, 0.95, block @ LUMA) * (vo["highlights"] / 100.0)
            f = f + (1 - f) * hl
        return block * np.maximum(f, 0.0)[..., None]
    k = (-amt * 0.75 * g)[..., None]
    return block + (1 - block) * k


# ---------------- shared pipeline ----------------
# One function renders previews (any size), 100 % crops, the Compare grid, manual, set and
# automatic runs. Everything that depends on position or size is defined relative to the
# photo's full-resolution frame (short edge), so a small preview is a scaled-down final file.

def seed_for(asset_id):
    """Grain pattern seed: different per photo, the same every time for one photo."""
    return int(hashlib.sha256(str(asset_id).encode()).hexdigest()[:8], 16)


def _resize_f(a, size, box=None, resample=Image.BICUBIC):
    """Resize one float channel (H, W) to size (w, h); box = source area (floats allowed)."""
    img = Image.fromarray(np.ascontiguousarray(a, np.float32), "F")
    return np.asarray(img.resize(size, resample, box=box), np.float32)


def _resize_rgb(a, size, box=None, resample=Image.BICUBIC):
    return np.stack([_resize_f(a[..., c], size, box, resample) for c in range(a.shape[2])], -1)


def _gauss1d(a, sigma, axis):
    r = int(3 * sigma + 0.5)
    if r < 1:
        return a
    r = min(r, a.shape[axis] - 1)
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r, r)
    ap = np.pad(a, pad, mode="reflect")
    out = np.zeros_like(a)
    n = a.shape[axis]
    sl = [slice(None)] * a.ndim
    for i, kv in enumerate(k):
        sl[axis] = slice(i, i + n)
        out += kv * ap[tuple(sl)]
    return out


def _blur(a, sigma):
    """Smooth Gaussian blur (sigma in pixels). Wide blurs run on a smaller copy."""
    if sigma <= 0.3:
        return a
    if sigma > 6:
        f = sigma / 4.0
        h, w = a.shape[:2]
        sw, sh = max(16, int(round(w / f))), max(16, int(round(h / f)))
        rs = _resize_rgb if a.ndim == 3 else _resize_f
        small = rs(a, (sw, sh), resample=Image.BOX)
        small = _blur(small, sigma * sw / w)
        return rs(small, (w, h))
    return _gauss1d(_gauss1d(a, sigma, 0), sigma, 1)


def _smoothstep(e0, e1, x):
    t = np.clip((x - e0) / max(e1 - e0, 1e-6), 0.0, 1.0)
    return t * t * (3 - 2 * t)


HAL_RED = np.array([1.0, 0.13, 0.04], np.float32)
HAL_ORANGE = np.array([1.0, 0.45, 0.08], np.float32)
HAL_GAIN = 2.2     # halation at strength 100
BLOOM_GAIN = 0.9   # bloom at strength 100
BLOOM_THRESHOLD = 0.35  # linear light (about 63 % in sRGB)


def halation_sigma(size):
    return 0.0025 + 0.03 * (size / 100.0) ** 1.5      # fraction of the short edge


def bloom_sigma(size):
    return 0.006 + 0.09 * (size / 100.0) ** 1.5


def glow_layer(context, wb, s):
    """Halation + bloom in linear light, worked out on a small copy of the whole photo
    (its size depends only on the glow size, so previews and full-size files match).
    Returns the linear RGB to add, at work resolution, or None."""
    hal, blo = s["halation"], s["bloom"]
    on_h, on_b = hal["strength"] > 0, blo["strength"] > 0
    if not (on_h or on_b):
        return None
    sig = min([halation_sigma(hal["size"])] * on_h + [bloom_sigma(blo["size"])] * on_b)
    ch, cw = context.shape[:2]
    work_short = int(np.clip(4.0 / sig, 64, 768))
    scale = min(1.0, work_short / min(ch, cw))
    size = (max(8, int(round(cw * scale))), max(8, int(round(ch * scale))))
    small = _resize_rgb(context, size, resample=Image.BOX) * wb
    short = min(size)
    Y = small @ LUMA
    add = np.zeros_like(small)
    if on_h:
        thr = float(_srgb_to_linear(np.float32(0.5 + 0.5 * hal["threshold"] / 100.0)))
        S = Y * _smoothstep(thr * 0.55, thr, Y)
        sp = halation_sigma(hal["size"]) * short
        H = 0.6 * _blur(S, sp) + 0.4 * _blur(S, 3 * sp)
        halo = np.maximum(H - S, 0.0)  # around bright areas, not inside them
        col = HAL_RED + (HAL_ORANGE - HAL_RED) * (hal["hue"] / 100.0)
        add += (hal["strength"] / 100.0 * HAL_GAIN) * halo[..., None] * col
    if on_b:
        B = small * _smoothstep(BLOOM_THRESHOLD * 0.4, BLOOM_THRESHOLD, Y)[..., None]
        sp = bloom_sigma(blo["size"]) * short
        add += (blo["strength"] / 100.0 * BLOOM_GAIN) * (0.6 * _blur(B, sp) + 0.4 * _blur(B, 2.5 * sp))
    return add


GRAIN_GAIN = 0.081  # calibrated: the new grain at the old slider value has the same strength (std) as before
_lattices = OrderedDict()


def grain_cell(size):
    return 0.0004 * 2.0 ** (size / 25.0)  # fraction of the short edge; 30 = old grain size


def _grain_lattice(fh, fw, g, seed, colour):
    """Noise on a grid of film "grains" laid over the full-size frame: two scales mixed
    (irregular clumps), softened, normalised. Same seed + settings = same pattern."""
    key = (fh, fw, g["size"], g["softness"], g.get("roughness", 50.0), seed, colour)
    if key in _lattices:
        _lattices.move_to_end(key)
        return _lattices[key]
    cell = grain_cell(g["size"]) * min(fh, fw)
    lh, lw = int(fh / cell) + 7, int(fw / cell) + 7
    rng = np.random.default_rng(seed)
    fields = []
    for _ in range(4 if colour else 1):
        f = rng.standard_normal((lh, lw), dtype=np.float32) * 0.8
        coarse = rng.standard_normal((lh // 2 + 3, lw // 2 + 3), dtype=np.float32)
        f += 1.2 * g.get("roughness", 50.0) / 100.0 * _resize_f(coarse, (lw, lh), box=(0, 0, lw / 2, lh / 2), resample=Image.BILINEAR)
        f = _blur(f, 1.2 * g["softness"] / 100.0)
        f -= f.mean()
        f /= max(float(f.std()), 1e-6)
        fields.append(f)
    out = (cell, fields)
    _lattices[key] = out
    while len(_lattices) > 3:
        _lattices.popitem(last=False)
    return out


# ---------------- noise reduction ----------------
DN_ISO_LOW, DN_ISO_HIGH = 200, 6400  # "follow ISO": nothing at or below the low ISO, full above the high one
DN_UNKNOWN_ISO = 0.5                 # ISO missing from the file: half of the chosen strength
DN_STRIP = 512                       # rows per strip (memory), each with DN_PAD extra rows above/below


def read_iso(path):
    """ISO of a photo from its metadata (exiftool reads ORF and every other RAW), or None."""
    try:
        res = subprocess.run(["exiftool", "-q", "-q", "-m", "-n", "-s3", "-ISO", path],
                             capture_output=True, text=True, timeout=20)
        iso = float(res.stdout.split()[0])
        return iso if 25 <= iso <= 1000000 else None
    except Exception:
        return None


RAW_LENS_TYPES = {"ORF", "ORI"}  # RAW types whose lens correction values we can read


def read_lens_profile(path):
    """The lens distortion correction a camera stored in its RAW file (the camera applies it to
    its own JPEGs, LibRaw does not), as (k2, k4, k6, scale), or None.
    Olympus / OM System ORF keep it in the ImageProcessing maker note, tag 0x150a: four numbers
    of the polynomial  r_in = r * s * (1 + k2 (r s)^2 + k4 (r s)^4 + k6 (r s)^6), radii in
    half-diagonals (same model as darktable's "embedded metadata" lens correction).
    "0 0 0 1" means no correction. JPEGs are never corrected again: they already are."""
    try:
        res = subprocess.run(["exiftool", "-q", "-q", "-m", "-n", "-u", "-s", "-FileType",
                              "-Olympus_ImageProcessing_0x150a", path],
                             capture_output=True, text=True, timeout=20)
        tags = {}
        for line in res.stdout.splitlines():
            k, _, v = line.partition(":")
            tags[k.strip().lower()] = v.strip()
        if tags.get("filetype", "").upper() not in RAW_LENS_TYPES:
            return None
        vals = tags.get("olympus_imageprocessing_0x150a", "").split()
        if len(vals) != 4:
            return None
        k2, k4, k6, scale = (float(v) for v in vals)
        if not (k2 or k4 or k6) or not 0.5 <= scale <= 1.5 or max(abs(k2), abs(k4), abs(k6)) > 2:
            return None
        return k2, k4, k6, scale
    except Exception:
        return None


def denoise_amount(dn, iso):
    """0..1 noise reduction for a photo: the chosen strength, scaled by ISO when "follow ISO" is on
    (ISO 200 -> 0, 400 -> 0.2, 800 -> 0.4, 1600 -> 0.6, 3200 -> 0.8, 6400 and up -> 1)."""
    a = dn["strength"] / 100.0
    if a <= 0 or not dn["iso"]:
        return a
    if not iso:
        return a * DN_UNKNOWN_ISO
    f = np.log2(max(iso, 1) / DN_ISO_LOW) / np.log2(DN_ISO_HIGH / DN_ISO_LOW)
    return a * float(min(1.0, max(0.0, f)))


def _box(a, r):
    """Mean over a (2r+1) square around each pixel (edges: smaller windows), any radius, fast."""
    if r < 1:
        return a
    out = a.astype(np.float64)
    for axis in (0, 1):
        n = out.shape[axis]
        c = np.cumsum(out, axis=axis)
        c = np.concatenate([np.zeros_like(c.take([0], axis=axis)), c], axis=axis)
        hi = np.minimum(np.arange(n) + r + 1, n)
        lo = np.maximum(np.arange(n) - r, 0)
        cnt = (hi - lo).astype(np.float64)
        shape = [1, 1]
        shape[axis] = n
        out = (c.take(hi, axis=axis) - c.take(lo, axis=axis)) / cnt.reshape(shape)
    return out.astype(np.float32)


def _guided(I, p, r, eps):
    """Guided filter (He et al.): smooths p in (2r+1) windows while keeping the edges of I."""
    mI, mp = _box(I, r), _box(p, r)
    cov = _box(I * p, r) - mI * mp
    var = cov if p is I else _box(I * I, r) - mI * mI
    a = cov / (np.maximum(var, 0) + eps)
    b = mp - a * mI
    return _box(a, r) * I + _box(b, r)


def _denoise_block(lin, amt, scale):
    """Noise reduction on linear RGB, in a square-root space (photon noise becomes even) split into
    brightness and colour: colour noise (the blotchy kind on small sensors) is smoothed hard,
    brightness noise gently, so fine detail and texture stay. Each part keeps its own edges.
    scale = pixels of lin per full-size pixel."""
    v = np.sqrt(np.maximum(lin, 0.0))
    y = v @ LUMA
    h, w = y.shape
    # colour: wide edge-preserving smoothing, done at half size (colour noise is coarse anyway)
    cr_r = (3.0 + 7.0 * amt) * scale
    ce = (0.006 + 0.03 * amt) ** 2
    small = cr_r > 2 and min(h, w) > 32
    cs = []
    for c in (0, 2):
        ch = v[..., c] - y
        if small:
            sw, sh = (w + 1) // 2, (h + 1) // 2
            lo = _resize_f(ch, (sw, sh), resample=Image.BOX)
            sm = _guided(lo, lo, int(round(cr_r / 2)), ce)
            ch = ch + _resize_f(sm - lo, (w, h), resample=Image.BILINEAR)
        else:
            ch = _guided(ch, ch, int(round(cr_r)), ce)
        cs.append(ch)
    # brightness: small edge-preserving filter, blended in by the amount
    lr = int(round((1.0 + 1.5 * amt) * scale))
    if lr >= 1:
        le = (0.004 + 0.03 * amt) ** 2
        y = y + (_guided(y, y, lr, le) - y) * min(1.0, 0.35 + 0.6 * amt)
    r, b = y + cs[0], y + cs[1]
    g = (y - LUMA[0] * r - LUMA[2] * b) / LUMA[1]
    out = np.stack([r, g, b], -1)
    np.maximum(out, 0.0, out=out)
    return out * out


def denoise(lin, amt, scale=1.0):
    """Noise reduction (amt 0..1) on a linear image, in strips to keep memory low."""
    if amt <= 0:
        return lin
    h = lin.shape[0]
    pad = int(2 * (3.0 + 7.0 * amt) * scale) + 8
    out = np.empty_like(lin)
    for r0 in range(0, h, DN_STRIP):
        r1 = min(h, r0 + DN_STRIP)
        a0, a1 = max(0, r0 - pad), min(h, r1 + pad)
        out[r0:r1] = _denoise_block(lin[a0:a1], amt, scale)[r0 - a0:r0 - a0 + (r1 - r0)]
    return out


def clean_settings(s, lut_id=None):
    from . import look
    return look.clean(s, lut_id)


def render(lin, lut=None, settings=None, seed=0, frame=None, region=None, context=None, border=True,
           iso=None):
    """Develop a linear image (H, W, 3) into uint8 RGB.

    frame   = (height, width) of the full-size photo (default: lin's own size)
    region  = (x0, y0, x1, y1) of the frame that lin shows (default: all of it; a 100 % crop
              passes its box), context = whole-photo linear image for halation/bloom when
              lin is only a crop. border=False leaves the border out (crops).
    iso     = the photo's ISO, for noise reduction that follows ISO (None = unknown).
    Order: noise reduction -> sharpen -> auto + exposure/WB -> halation/bloom -> sRGB -> clarity
    -> LUT -> curve/HSL/split toning -> vignette -> grain -> border. Crop/rotate/lens correction
    happen before (tools.apply_geometry); frame is then the cropped photo's full size.
    """
    s = clean_settings(settings)
    h, w = lin.shape[:2]
    fh, fw = frame or (h, w)
    x0, y0, x1, y1 = region or (0, 0, fw, fh)
    wb = wb_gain(s)
    strength = s["strength"] if s["strength"] is not None else 100.0

    dn = denoise_amount(s["denoise"], iso)
    if dn > 0:
        lin = denoise(lin, dn, h / max(1.0, y1 - y0))
        if context is not None:
            context = denoise(context, dn, context.shape[0] / fh)
    lin = tools.sharpen(lin, s, h / max(1.0, y1 - y0), _blur)
    lin = tools.texture(lin, s, h / max(1.0, y1 - y0), _blur)
    wb = wb * tools.auto_gain(lin if context is None else context, s, wb)

    clar = s["detail"]["clarity"] / 100.0
    if clar:
        src = lin if context is None else context
        f = min(1.0, tools.CLARITY_SIDE / min(src.shape[:2]))
        small = resize_linear(src, max(16, int(max(src.shape[:2]) * f))) if f < 1 else src
        clayer = tools.clarity_layer(_linear_to_srgb(small * wb), _blur)
        csx, csy = clayer.shape[1] / fw, clayer.shape[0] / fh
    dhz = s["detail"]["dehaze"] / 100.0
    if dhz:
        src = lin if context is None else context
        f = min(1.0, tools.DEHAZE_SIDE / min(src.shape[:2]))
        small = resize_linear(src, max(16, int(max(src.shape[:2]) * f))) if f < 1 else src
        hzmap, air = tools.dehaze_layer(np.clip(_linear_to_srgb(small * wb), 0, 1), dhz, _blur)
        hsx, hsy = hzmap.shape[1] / fw, hzmap.shape[0] / fh
    ptools = tools.prepare(s)
    pre = tools.prepare_pre(s)

    glow = glow_layer(lin if context is None else context, wb, s)
    if glow is not None:
        gh, gw = glow.shape[:2]
        gsx, gsy = gw / fw, gh / fh

    vig = s["vignette"] / 100.0
    vo = s["vig"]
    vshape = vo != look_defaults()["vig"]
    xs = (x0 + np.arange(w, dtype=np.float32) * ((x1 - x0) / w) - fw / 2) / (fw / 2)
    aspect = fh / fw

    g = s["grain"]
    gamt = g["strength"] / 100.0
    if gamt > 0:
        cell, fields = _grain_lattice(fh, fw, g, seed, g["colour"] > 0)
        c = g["colour"] / 100.0
        mix = (1 - c, c, 1.0 / np.hypot(1 - c, c))

    out = np.empty((h, w, 3), np.uint8)
    for r0 in range(0, h, ROWS):
        r1 = min(h, r0 + ROWS)
        fy0 = y0 + r0 * (y1 - y0) / h
        fy1 = y0 + r1 * (y1 - y0) / h
        block = lin[r0:r1] * wb
        if "calib" in pre:
            block = np.maximum(block @ pre["calib"].T, 0.0)
        if glow is not None:
            gbox = (x0 * gsx, fy0 * gsy, x1 * gsx, fy1 * gsy)
            block += np.maximum(_resize_rgb(glow, (w, r1 - r0), box=gbox), 0.0)
        block = _linear_to_srgb(block)
        if dhz:
            hb = _resize_f(hzmap, (w, r1 - r0), box=(x0 * hsx, fy0 * hsy, x1 * hsx, fy1 * hsy))
            block = np.clip(tools.apply_dehaze(block, hb, air, dhz), 0.0, 1.0)
        if clar:
            cbase = _resize_f(clayer, (w, r1 - r0), box=(x0 * csx, fy0 * csy, x1 * csx, fy1 * csy))
            block = np.clip(tools.apply_clarity(block, cbase, clar), 0.0, 1.0)
        if pre:
            block = np.clip(tools.pre_look(block, pre), 0.0, 1.0)
        if lut is not None:
            block = apply_look(block.reshape(-1, 3), lut, strength).reshape(block.shape)
        if ptools:
            block = tools.colour_tools(block, ptools)
        if vig > 0 and not vshape:
            ys = (y0 + np.arange(r0, r1, dtype=np.float32) * ((y1 - y0) / h) - fh / 2) / (fh / 2) * aspect
            d = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2) / np.sqrt(1 + aspect ** 2)
            block *= (1 - vig * 0.75 * np.power(d, 2.2))[..., None]
        elif vig:
            yf = (y0 + np.arange(r0, r1, dtype=np.float32) * ((y1 - y0) / h) - fh / 2) / (fh / 2)
            block = vignette_shaped(block, xs, yf, aspect, vig, vo)
        if gamt > 0:
            box = (x0 / cell + 3, fy0 / cell + 3, x1 / cell + 3, fy1 / cell + 3)
            luma = block @ LUMA
            weight = np.clip(4 * luma * (1 - luma), 0.15, 1.0) * (gamt * GRAIN_GAIN)
            mono = _resize_f(fields[0], (w, r1 - r0), box=box)
            if len(fields) == 1:
                block += (mono * weight)[..., None]
            else:
                for ch in range(3):
                    n = (mix[0] * mono + mix[1] * _resize_f(fields[ch + 1], (w, r1 - r0), box=box)) * mix[2]
                    block[..., ch] += n * weight
        out[r0:r1] = np.clip(block * 255 + 0.5, 0, 255).astype(np.uint8)
    if border:
        from . import look
        if look.has_border(s):
            out = add_border(out, s["border"], min(h, w) / min(fh, fw))
    return out


# ---------------- film border ----------------
def _hex(c):
    return np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], np.uint8)


def border_layout(w, h, b, px_scale=1.0):
    """Pixel sizes of the border around a w x h photo. % values are of the photo's short
    edge; pixel values are full-size pixels (px_scale shrinks them for previews).
    The format only ever adds border (split evenly), never takes any away."""
    from . import look
    short = min(w, h)
    conv = (lambda v: v / 100.0 * short) if b["unit"] == "pct" else (lambda v: v * px_scale)
    t, bo, l, r = (int(round(conv(b[k]))) for k in ("top", "bottom", "left", "right"))
    line = int(round(conv(b["line"]))) if b["line"] > 0 else 0
    if b["line"] > 0:
        line = max(1, line)
    radius = min(conv(b["radius"]), short / 2.0)
    W, H = w + l + r, h + t + bo
    ex = ey = 0
    ratio = look.FORMATS.get(b["format"])
    if ratio:
        o = b["orient"]
        portrait = h > w if o == "auto" else o == "portrait"
        ratio = min(ratio, 1 / ratio) if portrait else max(ratio, 1 / ratio)
        if W / H < ratio:
            ex = max(0, int(round(H * ratio)) - W)
        else:
            ey = max(0, int(round(W / ratio)) - H)
        l += ex // 2
        r += ex - ex // 2
        t += ey // 2
        bo += ey - ey // 2
    W, H = w + l + r, h + t + bo
    outer = min(conv(b.get("outer_radius", 0)), min(W, H) / 2.0)
    return {"top": t, "bottom": bo, "left": l, "right": r, "line": line, "radius": radius,
            "outer_radius": outer, "width": W, "height": H, "extra_x": ex, "extra_y": ey}


def _rrect_alpha(xs, ys, x0, y0, x1, y1, r):
    """Coverage (0..1) of a rounded rectangle [x0,x1)x[y0,y1) at pixel centres."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx = np.abs(xs + 0.5 - cx) - hx
    qy = np.abs(ys + 0.5 - cy) - hy
    sdf = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
    return np.clip(0.5 - sdf, 0.0, 1.0)


def _round_outer(canvas, r, bg):
    """Round the four outer corners of the finished picture onto the colour bg
    (a JPEG has no transparency)."""
    H, W = canvas.shape[:2]
    n = int(np.ceil(r)) + 2
    bg = bg.astype(np.float32)
    for x0, y0 in ((0, 0), (W - n, 0), (0, H - n), (W - n, H - n)):
        px0, py0, px1, py1 = max(0, x0), max(0, y0), min(W, x0 + n), min(H, y0 + n)
        ys, xs = np.mgrid[py0:py1, px0:px1].astype(np.float32)
        a = _rrect_alpha(xs, ys, 0, 0, W, H, r)[..., None]
        col = canvas[py0:py1, px0:px1].astype(np.float32) * a + bg * (1 - a)
        canvas[py0:py1, px0:px1] = np.clip(col + 0.5, 0, 255).astype(np.uint8)
    return canvas


def add_border(rgb8, b, px_scale=1.0):
    """Put the photo on a coloured card. The photo keeps every pixel (only optional
    rounded corners hide its very corners). Corners are square unless a radius is set:
    radius rounds the photo's own corners, outer_radius the corners of the whole picture
    (on corner_bg). Without any border the photo's round corners also sit on corner_bg."""
    h, w = rgb8.shape[:2]
    L = border_layout(w, h, b, px_scale)
    W, H, t, l, lt, rad = L["width"], L["height"], L["top"], L["left"], L["line"], L["radius"]
    outer = L["outer_radius"]
    if W == w and H == h and rad <= 0 and outer <= 0:
        return rgb8
    no_frame = W == w and H == h and lt == 0
    if no_frame:  # nothing around the photo: both radii round the same corners
        rad, outer = max(rad, outer), 0
    card = _hex(b.get("corner_bg", "#000000")) if no_frame else _hex(b["color"])
    canvas = np.empty((H, W, 3), np.uint8)
    canvas[:] = card
    if lt:
        canvas[max(0, t - lt):min(H, t + h + lt), max(0, l - lt):min(W, l + w + lt)] = _hex(b["line_color"])
    canvas[t:t + h, l:l + w] = rgb8
    if rad > 0:
        ro = rad + lt
        n = int(np.ceil(ro)) + 2
        bg = card.astype(np.float32)
        lc = _hex(b["line_color"]).astype(np.float32)
        ox0, oy0, ox1, oy1 = l - lt, t - lt, l + w + lt, t + h + lt
        for cx, cy in ((ox0, oy0), (ox1 - n, oy0), (ox0, oy1 - n), (ox1 - n, oy1 - n)):
            px0, py0 = max(0, cx), max(0, cy)
            px1, py1 = min(W, cx + n), min(H, cy + n)
            if px1 <= px0 or py1 <= py0:
                continue
            ys, xs = np.mgrid[py0:py1, px0:px1].astype(np.float32)
            a_in = _rrect_alpha(xs, ys, l, t, l + w, t + h, rad)[..., None]
            col = np.broadcast_to(bg, a_in.shape[:2] + (3,)).copy()
            if lt:
                a_out = _rrect_alpha(xs, ys, l - lt, t - lt, l + w + lt, t + h + lt, ro)[..., None]
                col = col * (1 - a_out) + lc * a_out
            iy = np.clip(np.arange(py0, py1) - t, 0, h - 1)
            ix = np.clip(np.arange(px0, px1) - l, 0, w - 1)
            photo = rgb8[iy][:, ix].astype(np.float32)
            col = col * (1 - a_in) + photo * a_in
            canvas[py0:py1, px0:px1] = np.clip(col + 0.5, 0, 255).astype(np.uint8)
    if outer > 0:
        _round_outer(canvas, outer, _hex(b.get("corner_bg", "#000000")))
    return canvas


def save_jpeg(rgb8, path, quality=None):
    Image.fromarray(rgb8).save(path, "JPEG", quality=quality or config.JPEG_QUALITY,
                               subsampling=0, optimize=False)


def copy_metadata(src, dst, size=None):
    """Copy all EXIF/XMP from the original into the JPEG (date, camera, GPS ...).
    size = (width, height) of the new JPEG: written into the EXIF image size tags."""
    cmd = [
        "exiftool", "-q", "-q", "-overwrite_original", "-m",
        "-TagsFromFile", src, "-all:all",
        "--PreviewImage", "--ThumbnailImage", "--JpgFromRaw", "--OtherImage",
        "-Orientation#=1",  # pixels are already rotated
    ]
    if size:
        w, h = size
        cmd += [f"-ExifIFD:ExifImageWidth#={w}", f"-ExifIFD:ExifImageHeight#={h}",
                "-IFD0:ImageWidth=", "-IFD0:ImageHeight=",
                "-XMP-exif:PixelXDimension=", "-XMP-exif:PixelYDimension=",
                "-XMP-tiff:ImageWidth=", "-XMP-tiff:ImageLength="]
    cmd.append(dst)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode not in (0, 1):
        raise RuntimeError(f"exiftool failed: {res.stderr.strip()[:300]}")


def jpeg_bytes(rgb8, quality=88):
    import io
    buf = io.BytesIO()
    Image.fromarray(rgb8).save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def output_name(original_name):
    stem = os.path.splitext(original_name or "photo")[0]
    return f"{stem}{config.OUTPUT_SUFFIX}.jpg"
