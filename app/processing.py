"""RAW development, LUT, grain and vignette.

Pipeline:
  RAW -> neutral linear conversion (camera white balance, no auto brightness)
      -> exposure / white-balance sliders (linear light)
      -> sRGB -> LUT -> vignette -> grain -> JPEG
"""
import os
import subprocess

import numpy as np
from PIL import Image, ImageOps

from . import config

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
        return rgb.astype(np.float32) / 65535.0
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
        if half_size:
            img.thumbnail((img.width // 2, img.height // 2))
        return _srgb_to_linear(np.asarray(img, np.float32) / 255.0)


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


def _grain_field(h, w, seed):
    """Soft, film-like monochrome noise, scaled to the image size."""
    rng = np.random.default_rng(seed)
    scale = max(1.0, min(h, w) / 1400.0) * 1.3
    sh, sw = int(h / scale) + 2, int(w / scale) + 2
    small = rng.standard_normal((sh, sw)).astype(np.float32)
    return np.asarray(Image.fromarray(small, "F").resize((w, h), Image.BILINEAR), np.float32)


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


def render(lin, lut=None, params=None, seed=None):
    """Develop a linear image. Returns uint8 RGB (H, W, 3)."""
    p = clean_params(params)
    h, w = lin.shape[:2]
    wb = wb_gain(p)

    vig = p["vignette"] / 100.0
    grain = p["grain"] / 100.0
    field = _grain_field(h, w, seed) if grain > 0 else None
    xs = (np.arange(w, dtype=np.float32) - w / 2) / (w / 2)
    aspect = h / w

    out = np.empty((h, w, 3), np.uint8)
    for y0 in range(0, h, ROWS):
        y1 = min(h, y0 + ROWS)
        block = lin[y0:y1] * wb
        block = _linear_to_srgb(block)
        if lut is not None:
            block = apply_look(block.reshape(-1, 3), lut, p.get("strength", 100.0)).reshape(block.shape)
        if vig > 0:
            ys = (np.arange(y0, y1, dtype=np.float32) - h / 2) / (h / 2) * aspect
            d = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2) / np.sqrt(1 + aspect ** 2)
            block *= (1 - vig * 0.75 * np.power(d, 2.2))[..., None]
        if field is not None:
            luma = block @ LUMA
            weight = np.clip(4 * luma * (1 - luma), 0.15, 1.0)
            block += (field[y0:y1] * grain * 0.11 * weight)[..., None]
        out[y0:y1] = np.clip(block * 255 + 0.5, 0, 255).astype(np.uint8)
    return out


def save_jpeg(rgb8, path, quality=None):
    Image.fromarray(rgb8).save(path, "JPEG", quality=quality or config.JPEG_QUALITY,
                               subsampling=0, optimize=False)


def copy_metadata(src, dst):
    """Copy all EXIF/XMP from the original into the JPEG (date, camera, GPS ...)."""
    cmd = [
        "exiftool", "-q", "-q", "-overwrite_original", "-m",
        "-TagsFromFile", src, "-all:all",
        "--PreviewImage", "--ThumbnailImage", "--JpgFromRaw", "--OtherImage",
        "-Orientation#=1",  # pixels are already rotated
        dst,
    ]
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
