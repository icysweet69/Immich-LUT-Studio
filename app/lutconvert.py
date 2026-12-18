"""Bake a log-to-display conversion into a LUT, once per LUT (not per photo).

Some film-print LUTs (e.g. Kodak 2383 emulations) expect a log film scan
(Cineon) or ARRI LogC3 with Rec.709 primaries. LUT Studio feeds every LUT the
developed photo encoded with the sRGB curve (processing._linear_to_srgb; RAWs
are developed with rawpy gamma=(1,1), i.e. linear, NOT rawpy's default BT.709
curve). So for every grid point we:
  1. decode sRGB -> linear (exact inverse of processing._linear_to_srgb)
  2. multiply by 2^EV (no clip above 1.0)
  3. for camera logs with their own gamut (Fujifilm F-Gamut / F-Gamut C, Sony
     S-Gamut3 / S-Gamut3.Cine, Panasonic V-Gamut): convert the linear
     Rec.709/sRGB primaries into that gamut (3x3 matrix, D65)
  4. encode to Cineon, LogC3 (EI 800), F-Log, F-Log2, F-Log2 C, S-Log3 or V-Log,
     clip to 0..1
  5. look the result up in the source LUT (1D shaper, DOMAIN_MIN/MAX respected)
  6. store the result as-is: the source LUT's output is already display-ready.
sRGB and Rec.709 share primaries, so Cineon and LogC3 need no gamut matrix (LogC3
LUTs for Rec.709 primaries are the common case).
Camera curves and gamuts follow the makers' published specifications: Fujifilm
F-Log / F-Log2 / F-Log2 C data sheets, Sony's S-Log3 / S-Gamut3(.Cine)
technical summary, Panasonic's V-Log/V-Gamut reference manual. Their input is
scene reflection, 18 % grey = 0.18. No camera maker's LUTs are included; users
upload their own copies.
"""
import os
import re

import numpy as np

GRID = 65
INPUT_TYPES = {
    "normal": "Normal photo (sRGB/Rec.709)",
    "cineon": "Cineon film log",
    "logc3": "ARRI LogC3 (EI800)",
    "flog": "Fujifilm F-Log (F-Gamut)",
    "flog2": "Fujifilm F-Log2 (F-Gamut)",
    "flog2c": "Fujifilm F-Log2 C (F-Gamut C)",
    "slog3cine": "Sony S-Log3 (S-Gamut3.Cine)",
    "slog3": "Sony S-Log3 (S-Gamut3)",
    "vlog": "Panasonic V-Log (V-Gamut)",
}
BADGE = {"cineon": "Cineon", "logc3": "LogC3", "flog": "F-Log", "flog2": "F-Log2", "flog2c": "F-Log2 C",
         "slog3cine": "S-Log3 Cine", "slog3": "S-Log3", "vlog": "V-Log"}
EV_MIN, EV_MAX = -2.0, 2.0
GREY = 0.18
LUMA = np.array([0.2126, 0.7152, 0.0722])


class CubeError(ValueError):
    pass


# ---------------- curves ----------------
def srgb_to_linear(v):
    v = np.asarray(v, np.float64)
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def linear_to_srgb(x):
    x = np.clip(np.asarray(x, np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


CINEON_OFF = 10 ** ((95 - 685) / 300)


def encode_cineon(x):
    x = np.asarray(x, np.float64)
    arg = np.maximum(x * (1 - CINEON_OFF) + CINEON_OFF, 1e-10)
    return (685 + 300 * np.log10(arg)) / 1023


def encode_logc3(x):
    x = np.asarray(x, np.float64)
    hi = 0.247190 * np.log10(np.maximum(5.555556 * x + 0.052272, 1e-10)) + 0.385537
    lo = 5.367655 * x + 0.092809
    return np.where(x > 0.010591, hi, lo)


def _fuji_log(cut1, a, b, c, d, e, f):
    def encode(x):
        x = np.asarray(x, np.float64)
        hi = c * np.log10(np.maximum(a * x + b, 1e-10)) + d
        return np.where(x >= cut1, hi, e * x + f)
    return encode


# Fujifilm data sheets: out = c*log10(a*in + b) + d (in >= cut1), else e*in + f
encode_flog = _fuji_log(0.00089, 0.555556, 0.009468, 0.344676, 0.790453, 8.735631, 0.092864)
encode_flog2 = _fuji_log(0.000889, 5.555556, 0.064829, 0.245281, 0.384316, 8.799461, 0.092864)



def encode_slog3(x):
    """Sony S-Log3 (technical summary), full-range 0..1 code value."""
    x = np.asarray(x, np.float64)
    hi = (420 + np.log10(np.maximum((x + 0.01) / 0.19, 1e-10)) * 261.5) / 1023
    lo = (x * (171.2102946929 - 95) / 0.01125 + 95) / 1023
    return np.where(x >= 0.01125, hi, lo)


def encode_vlog(x):
    """Panasonic V-Log."""
    x = np.asarray(x, np.float64)
    hi = 0.241514 * np.log10(np.maximum(x + 0.00873, 1e-10)) + 0.598206
    return np.where(x >= 0.01, hi, 5.6 * x + 0.125)


ENCODERS = {"cineon": encode_cineon, "logc3": encode_logc3,
            "flog": encode_flog, "flog2": encode_flog2, "flog2c": encode_flog2,  # F-Log2 C = F-Log2 curve
            "slog3cine": encode_slog3, "slog3": encode_slog3, "vlog": encode_vlog}


def rgb_to_xyz(primaries, white=(0.3127, 0.3290)):
    """3x3 linear RGB -> XYZ matrix from xy chromaticities (Y of white = 1)."""
    xyz = np.array([[x / y, 1.0, (1 - x - y) / y] for x, y in primaries]).T
    w = np.array([white[0] / white[1], 1.0, (1 - white[0] - white[1]) / white[1]])
    return xyz * np.linalg.solve(xyz, w)


REC709 = ((0.640, 0.330), (0.300, 0.600), (0.150, 0.060))
F_GAMUT = ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046))  # = Rec.2020 primaries
F_GAMUT_C = ((0.7347, 0.2653), (0.0263, 0.9737), (0.1173, -0.0224))
S_GAMUT3 = ((0.730, 0.280), (0.140, 0.855), (0.100, -0.050))
S_GAMUT3_CINE = ((0.766, 0.275), (0.225, 0.800), (0.089, -0.087))
V_GAMUT = ((0.730, 0.280), (0.165, 0.840), (0.100, -0.030))
_TO_709 = rgb_to_xyz(REC709)
GAMUT = {k: np.linalg.solve(rgb_to_xyz(g), _TO_709)  # linear Rec.709 -> linear target gamut
         for k, g in (("flog", F_GAMUT), ("flog2", F_GAMUT), ("flog2c", F_GAMUT_C),
                      ("slog3cine", S_GAMUT3_CINE), ("slog3", S_GAMUT3), ("vlog", V_GAMUT))}


def to_log(srgb, kind, ev):
    """sRGB-encoded LUT Studio input -> what the source LUT expects."""
    if kind == "normal":
        return np.asarray(srgb, np.float64)
    lin = srgb_to_linear(srgb) * (2.0 ** ev)  # no clip above 1.0 here
    if kind in GAMUT:
        lin = lin @ GAMUT[kind].T
    return np.clip(ENCODERS[kind](lin), 0.0, 1.0)


# ---------------- .cube parsing ----------------
class Source:
    """A parsed .cube: optional 1D (shaper or plain 1D LUT), optional 3D."""

    def __init__(self):
        self.title = None
        self.comments = []
        self.size1 = self.size3 = None
        self.range1 = (np.zeros(3), np.ones(3))
        self.range3 = (np.zeros(3), np.ones(3))
        self.lut1 = None  # (n, 3)
        self.lut3 = None  # (n, n, n, 3) indexed [b, g, r]

    def evaluate(self, rgb):
        """rgb: (n, 3) in the source's input space -> (n, 3) output."""
        v = np.asarray(rgb, np.float64)
        if self.lut1 is not None:
            lo, hi = self.range1
            t = np.clip((v - lo) / (hi - lo), 0, 1)
            grid = np.linspace(0, 1, self.size1)
            v = np.stack([np.interp(t[:, c], grid, self.lut1[:, c]) for c in range(3)], -1)
        if self.lut3 is not None:
            lo, hi = self.range3
            v = trilinear(self.lut3, np.clip((v - lo) / (hi - lo), 0, 1))
        return v


def trilinear(t, x):
    """t: [b, g, r] table, x: (n, 3) rgb in 0..1."""
    n = t.shape[0]
    x = np.clip(x, 0.0, 1.0) * (n - 1)
    i0 = np.minimum(np.floor(x).astype(np.int64), n - 2)
    f = x - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    r1, g1, b1 = r0 + 1, g0 + 1, b0 + 1
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
    c00 = t[b0, g0, r0] * (1 - fr) + t[b0, g0, r1] * fr
    c01 = t[b1, g0, r0] * (1 - fr) + t[b1, g0, r1] * fr
    c10 = t[b0, g1, r0] * (1 - fr) + t[b0, g1, r1] * fr
    c11 = t[b1, g1, r0] * (1 - fr) + t[b1, g1, r1] * fr
    return (c00 * (1 - fg) + c10 * fg) * (1 - fb) + (c01 * (1 - fg) + c11 * fg) * fb


def _floats(parts, n, line_no, what):
    try:
        vals = [float(p) for p in parts[:n]]
    except ValueError:
        raise CubeError(f"line {line_no}: {what} must be numbers")
    if len(vals) != n:
        raise CubeError(f"line {line_no}: {what} needs {n} numbers")
    return vals


def parse_cube(text):
    """Parse a .cube (Adobe / Resolve, incl. a 1D shaper). Raises CubeError with a clear message."""
    s = Source()
    dmin = dmax = None
    values = []
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            s.comments.append(line.lstrip("#").strip())
            continue
        parts = line.split()
        key = parts[0].upper()
        if key == "TITLE":
            s.title = line[5:].strip().strip('"')
        elif key == "LUT_3D_SIZE":
            s.size3 = int(_floats(parts[1:], 1, no, key)[0])
        elif key == "LUT_1D_SIZE":
            s.size1 = int(_floats(parts[1:], 1, no, key)[0])
        elif key == "DOMAIN_MIN":
            dmin = _floats(parts[1:], 3, no, key)
        elif key == "DOMAIN_MAX":
            dmax = _floats(parts[1:], 3, no, key)
        elif key == "LUT_1D_INPUT_RANGE":
            a, b = _floats(parts[1:], 2, no, key)
            s.range1 = (np.full(3, a), np.full(3, b))
        elif key == "LUT_3D_INPUT_RANGE":
            a, b = _floats(parts[1:], 2, no, key)
            s.range3 = (np.full(3, a), np.full(3, b))
        elif key in ("LUT_IN_VIDEO_RANGE", "LUT_OUT_VIDEO_RANGE"):
            continue
        elif re.match(r"^[-+.0-9eE]", parts[0]):
            values.append(_floats(parts, 3, no, "a LUT entry"))
        else:
            continue  # unknown keyword: ignore, like other tools do
    if not s.size3 and not s.size1:
        raise CubeError("no LUT_3D_SIZE or LUT_1D_SIZE found, this is not a .cube LUT")
    if s.size3 is not None and not 2 <= s.size3 <= 256:
        raise CubeError(f"LUT_3D_SIZE {s.size3} is out of range (2-256)")
    if s.size1 is not None and not 2 <= s.size1 <= 65536:
        raise CubeError(f"LUT_1D_SIZE {s.size1} is out of range (2-65536)")
    n1 = s.size1 or 0
    n3 = s.size3 ** 3 if s.size3 else 0
    if len(values) != n1 + n3:
        want = " + ".join(str(x) for x in (n1, n3) if x)
        raise CubeError(f"expected {want} entries, found {len(values)}")
    arr = np.array(values, np.float64)
    if not np.all(np.isfinite(arr)):
        raise CubeError("contains NaN or infinite values")
    if n1:
        s.lut1 = arr[:n1]
    if n3:
        s.lut3 = arr[n1:].reshape(s.size3, s.size3, s.size3, 3)
    # DOMAIN_MIN/MAX (Adobe) applies to whichever table is the first stage.
    if dmin is not None or dmax is not None:
        rng = (np.array(dmin or [0, 0, 0], np.float64), np.array(dmax or [1, 1, 1], np.float64))
        if s.lut1 is not None:
            s.range1 = rng
        else:
            s.range3 = rng
    for lo, hi in (s.range1, s.range3):
        if np.any(hi <= lo):
            raise CubeError("DOMAIN_MAX / INPUT_RANGE must be larger than the minimum")
    return s


def read_source(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return parse_cube(f.read())


# ---------------- conversion ----------------
def grid_points(n=GRID):
    g = np.linspace(0, 1, n)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")  # .cube order: red changes fastest
    return np.stack([r, gg, b], -1).reshape(-1, 3)


def convert(src, kind, ev=0.0, n=GRID):
    """Return the (n^3, 3) table of the converted LUT, red fastest."""
    if kind not in INPUT_TYPES:
        raise ValueError(f"Unknown input type '{kind}'")
    return src.evaluate(to_log(grid_points(n), kind, ev))


def grey_luminance(src, kind, ev):
    """Linear luminance of 18 % grey after the converted LUT (vectorised over ev)."""
    ev = np.atleast_1d(np.asarray(ev, np.float64))
    grey_in = linear_to_srgb(GREY)
    pts = np.stack([to_log(np.full(3, grey_in), kind, e) for e in ev])
    out = np.clip(src.evaluate(pts), 0, 1)
    return srgb_to_linear(out) @ LUMA


def default_ev(src, kind):
    """EV (-2..+2) so that 18 % grey keeps its brightness through the converted LUT."""
    if kind == "normal":
        return 0.0
    evs = np.round(np.arange(EV_MIN, EV_MAX + 1e-9, 0.01), 2)
    err = np.abs(np.log2(np.maximum(grey_luminance(src, kind, evs), 1e-6) / GREY))
    return float(evs[int(np.argmin(err))])


def clean_ev(ev):
    try:
        ev = float(ev)
    except (TypeError, ValueError):
        return 0.0
    if not np.isfinite(ev):
        return 0.0
    return float(round(min(EV_MAX, max(EV_MIN, ev)), 2))


def cube_text(table, source_name, kind, ev, n=GRID):
    head = [
        f'TITLE "{os.path.splitext(source_name)[0]} ({BADGE.get(kind, "normal")})"',
        f"# Converted by Immich LUT Studio",
        f"# Source: {source_name}",
        f"# Input type: {kind} ({INPUT_TYPES[kind]})",
        f"# EV: {ev:+.2f}",
        "# Input of this file: sRGB-encoded photo (LUT Studio). Output: the source LUT's output, unchanged.",
        f"LUT_3D_SIZE {n}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    body = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in np.asarray(table, np.float64))
    return "\n".join(head) + "\n" + body + "\n"


# ---------------- "may be a log LUT" hint ----------------
LOG_NAME = re.compile(r"2383|2393|3510|3513|pfe|cineon|logc", re.I)
_S = r"[\s_.-]?"
CAMERA_NAME = [("flog2c", re.compile(rf"f{_S}log{_S}2{_S}c", re.I)),
               ("flog2", re.compile(rf"f{_S}log{_S}2", re.I)),
               ("flog", re.compile(rf"f{_S}log", re.I)),
               ("slog3cine", re.compile(rf"s{_S}gamut{_S}3{_S}cine", re.I)),
               ("slog3", re.compile(rf"s{_S}gamut{_S}3", re.I)),
               ("slog3cine", re.compile(rf"s{_S}log{_S}3", re.I)),  # gamut not named: .Cine is the common one
               ("vlog", re.compile(rf"v{_S}log|v{_S}gamut", re.I))]
DISPLAY_IN = re.compile(r"display[\s_-]*referred", re.I)
NORMAL_WORD = re.compile(r"\bsrgb\b|rec\.?\s*709|bt\.?\s*709|\b709\b", re.I)
INPUT_WORD = re.compile(r"\binput\b|\bin\s*:|\bfrom\b|\bsource\b", re.I)


def suggest_input(filename):
    """Camera LUT names usually say their input (e.g. ..._FLog2_FGamut_to_ETERNA_BT.709_...): that type or None."""
    for kind, rx in CAMERA_NAME:
        if rx.search(filename or ""):
            return kind
    return None


def log_hint(filename, comments):
    """Return a hint text if the name suggests a log LUT, unless its comments say the input is display/sRGB/709."""
    cam = suggest_input(filename)
    if cam:
        extra = (" The name doesn't say the gamut; S-Gamut3.Cine is the most common, but check the LUT's notes."
                 if cam == "slog3cine" and not CAMERA_NAME[3][1].search(filename) else "")
        return (f"The name says this LUT expects {INPUT_TYPES[cam].split(' (')[0]}, so '{INPUT_TYPES[cam]}' is "
                f"selected.{extra} Check where you got it; you can change it.")
    m = LOG_NAME.search(filename or "")
    if not m:
        return None
    for c in comments:
        if DISPLAY_IN.search(c) or (INPUT_WORD.search(c) and NORMAL_WORD.search(c)):
            return None
    return (f"The name contains '{m.group(0)}', so this may be a LUT for log film scans "
            f"(Cineon or LogC). Check where you got it; LUT Studio does not choose for you.")
