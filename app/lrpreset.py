"""Import Lightroom / Camera Raw presets (.xmp, older .lrtemplate) as recipe settings.

A preset is a list of "crs:" develop settings. Each one that LUT Studio has a tool for is
translated to that tool; the rest (Adobe camera profiles, masks, defringe, transform, ...) is
listed as skipped, so the user knows where the result will differ from Lightroom.

    parse(filename, data) -> {"name", "settings", "imported": [...], "skipped": [...]}

The result is an approximation: Lightroom works on its own colour space and profile; here the
values are scaled to LUT Studio's sliders. Since 0.17.0 every basic tone slider, the parametric
curve, dehaze, texture, full colour grading, calibration and the vignette shape have their own
tool (before, tone was baked into the RGB curve and the rest was skipped).
"""
import math
import os
import re
import xml.etree.ElementTree as ET

import numpy as np

from . import look

MAX_BYTES = 2 * 1024 * 1024
NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
NS_CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
BANDS = ("Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple", "Magenta")

# Settings that have no LUT Studio equivalent: (keys, what to tell the user). Listed only when
# one of the keys is set to something other than 0 (Lightroom writes many neutral defaults).
SKIP = [
    (("DefringePurpleAmount", "DefringeGreenAmount"), "Defringe"),
    (("AutoLateralCA",), "Chromatic aberration removal"),
    (("LensProfileEnable",), "Lens profile (LUT Studio uses the camera's own RAW correction instead)"),
    (("PerspectiveVertical", "PerspectiveHorizontal", "PerspectiveRotate", "PerspectiveAspect",
      "PerspectiveX", "PerspectiveY", "PerspectiveUpright"), "Transform / perspective"),
]
LOCAL = ("MaskGroupBasedCorrections", "GradientBasedCorrections", "CircularGradientBasedCorrections",
         "PaintBasedCorrections", "RetouchAreas", "RedEyeInfo")


# The only messages a PresetError carries (the web page shows them; nothing else from the parser does).
BAD_DOCTYPE = "This file has a DOCTYPE/ENTITY block, which presets never have"
NOT_XMP = "Not a readable XMP file"
NO_SETTINGS = "No Lightroom settings found in this file"
TOO_BIG = "File too large for a preset"
MESSAGES = (BAD_DOCTYPE, NOT_XMP, NO_SETTINGS, TOO_BIG)


class PresetError(ValueError):
    pass


def message(err):
    """The fixed user message for a PresetError (never the text of an underlying exception)."""
    return next((m for m in MESSAGES if m == str(err)), NOT_XMP)


# ---------------- reading the file ----------------
def _num(v):
    try:
        f = float(str(v).strip().replace("+", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _bool(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _read_xmp(text):
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        raise PresetError(BAD_DOCTYPE)
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        raise PresetError(NOT_XMP) from None
    rdf = root if _local(root.tag) == "RDF" else root.find(f".//{{{NS_RDF}}}RDF")
    if rdf is None:
        raise PresetError(NO_SETTINGS)
    vals, curves, extra = {}, {}, {}
    for desc in rdf.findall(f"{{{NS_RDF}}}Description"):  # top level only: profiles nest their own
        for k, v in desc.attrib.items():
            if k.startswith(f"{{{NS_CRS}}}"):
                vals[_local(k)] = v
        for el in desc:
            if not el.tag.startswith(f"{{{NS_CRS}}}"):
                continue
            key = _local(el.tag)
            lis = [li.text or "" for li in el.iter(f"{{{NS_RDF}}}li")]
            if key.startswith("ToneCurve"):
                curves[key] = lis
            elif key in ("Name", "Group"):
                if lis:
                    vals[key] = lis[0]
            elif key == "Look":
                d = el.find(f"{{{NS_RDF}}}Description")
                name = d.get(f"{{{NS_CRS}}}Name") if d is not None else None
                if name is None and d is not None:
                    n = d.find(f"{{{NS_CRS}}}Name")
                    name = n.text if n is not None else None
                extra["look"] = name or "a profile"
            elif el.text and el.text.strip() and not len(el):
                vals[key] = el.text.strip()
            else:
                extra.setdefault("elements", set()).add(key)
    if not vals and not curves:
        raise PresetError(NO_SETTINGS)
    return vals, curves, extra


def _read_lrtemplate(text):
    """Old Lightroom (up to 7) Lua presets: settings = { Exposure2012 = 0.5, ToneCurvePV2012 = { 0, 0, ... } }."""
    m = re.search(r"\bsettings\s*=\s*\{", text)
    if not m:
        raise PresetError(NO_SETTINGS)
    body = text[m.end():]
    vals, curves, extra = {}, {}, {}
    for k, lst in re.findall(r"\b(ToneCurve\w*)\s*=\s*\{([^{}]*)\}", body):
        nums = [n for n in re.findall(r"-?\d+(?:\.\d+)?", lst)]
        curves[k] = [f"{nums[i]}, {nums[i + 1]}" for i in range(0, len(nums) - 1, 2)]
    for k, v in re.findall(r"\b([A-Z]\w*)\s*=\s*(\"[^\"]*\"|true|false|-?\d+(?:\.\d+)?)", body):
        if not k.startswith("ToneCurve"):
            vals.setdefault(k, v.strip('"'))
    for k in LOCAL:
        if re.search(rf"\b{k}\s*=\s*\{{", body):
            extra.setdefault("elements", set()).add(k)
    t = re.search(r"\btitle\s*=\s*\"([^\"]*)\"", text)
    if t:
        vals.setdefault("Name", t.group(1))
    return vals, curves, extra


# ---------------- tone ----------------
def _points(lis):
    pts = []
    for s in lis:
        parts = [p for p in re.split(r"[,\s]+", str(s).strip()) if p]
        if len(parts) == 2 and _num(parts[0]) is not None and _num(parts[1]) is not None:
            pts.append((min(255, max(0, _num(parts[0]))) / 255.0, min(255, max(0, _num(parts[1]))) / 255.0))
    pts.sort()
    return pts if len(pts) >= 2 else None


def _apply_points(x, pts):
    if not pts:
        return x
    xs, ys = zip(*pts)
    return np.interp(x, xs, ys)


def _is_straight(pts):
    return not pts or all(abs(a - b) < 1e-3 for a, b in pts)


def _basic(v, done):
    """Contrast / highlights / shadows / whites / blacks -> LUT Studio's tone sliders (1:1)."""
    g = lambda k: _num(v.get(k + "2012", v.get(k))) or 0.0  # noqa: E731  (PV2012 name, else older one)
    b = {"contrast": g("Contrast"), "highlights": g("Highlights"), "shadows": g("Shadows"),
         "whites": g("Whites"), "blacks": g("Blacks")}
    if not _num(v.get("Highlights2012")) and _num(v.get("HighlightRecovery")):
        b["highlights"] = -_num(v["HighlightRecovery"])
    if not _num(v.get("Shadows2012")) and _num(v.get("FillLight")):
        b["shadows"] = _num(v["FillLight"])
    for k, amt in b.items():
        if amt:
            done.append(f"{k.capitalize()} {amt:+g}")
    return {k: max(-100.0, min(100.0, x)) for k, x in b.items()} if any(b.values()) else None


def _pcurve(v, done):
    par = {k.lower(): _num(v.get("Parametric" + k)) or 0.0 for k in ("Shadows", "Darks", "Lights", "Highlights")}
    if not any(par.values()):
        return None
    for i, (k, d) in enumerate((("Shadow", 25), ("Midtone", 50), ("Highlight", 75))):
        par[f"split{i + 1}"] = _num(v.get(f"Parametric{k}Split")) or d
    done.append("Parametric tone curve")
    return par


def _sample(y, n=14):
    xs = np.linspace(0, 1, n)
    ys = np.interp(xs, np.linspace(0, 1, len(y)), y)
    return [[round(float(a), 4), round(float(b), 4)] for a, b in zip(xs, ys)]


def _channel(lis):
    pts = _points(lis or [])
    if _is_straight(pts):
        return None
    if len(pts) > 16:
        return _sample(_apply_points(np.linspace(0, 1, 256), pts))
    return [[round(a, 4), round(b, 4)] for a, b in pts]


# ---------------- translation ----------------
def translate(v, curves, extra):
    s, done, skipped = {}, [], []
    n = lambda k, d=0.0: _num(v.get(k)) if _num(v.get(k)) is not None else d  # noqa: E731

    ev = n("Exposure2012", n("Exposure"))
    if ev:
        s["exposure"] = max(-3.0, min(3.0, ev))
        done.append(f"Exposure {ev:+g} EV" + (" (limited to ±3)" if abs(ev) > 3 else ""))

    wb = str(v.get("WhiteBalance", "")).strip().lower()
    if wb == "auto":
        s["auto"] = {"wb": True}
        done.append("White balance: Auto")
    if v.get("IncrementalTemperature") is not None or v.get("IncrementalTint") is not None:
        s["temp"], s["tint"] = n("IncrementalTemperature"), n("IncrementalTint")
        done.append("Temperature / tint (relative)")
    elif wb == "custom" and v.get("Temperature") is not None:
        # Absolute Kelvin: shift relative to daylight. 100 on our slider is about 117 mired.
        k = max(2000.0, min(50000.0, n("Temperature", 5500)))
        s["temp"] = max(-100.0, min(100.0, (1e6 / 5500 - 1e6 / k) / 117 * 100))
        s["tint"] = max(-100.0, min(100.0, n("Tint") * 0.67))
        done.append(f"White balance {k:g} K (as a shift from daylight)")
    if _bool(v.get("AutoTone")) or _bool(v.get("AutoExposure2012")):
        s.setdefault("auto", {})["exposure"] = True
        done.append("Auto tone (as auto exposure)")

    basic = _basic(v, done)
    if basic:
        s["basic"] = basic
    par = _pcurve(v, done)
    if par:
        s["pcurve"] = par
    curve = {}
    pc = _channel(curves.get("ToneCurvePV2012") or curves.get("ToneCurve"))
    if pc:
        curve["rgb"] = pc
        done.append("Point tone curve")
    for k, key in (("r", "Red"), ("g", "Green"), ("b", "Blue")):
        c = _channel(curves.get(f"ToneCurvePV2012{key}") or curves.get(f"ToneCurve{key}"))
        if c:
            curve[k] = c
            done.append(f"{key} curve")
    if curve:
        s["curve"] = curve

    hsl = {}
    sat, vib = n("Saturation") / 100.0, n("Vibrance") / 100.0
    for b in BANDS:
        lb = b.lower()
        hsl[f"{lb}_h"] = n(f"HueAdjustment{b}")
        band = n(f"SaturationAdjustment{b}") / 100.0
        hsl[f"{lb}_s"] = ((1 + band) * (1 + sat) * (1 + 0.5 * vib) - 1) * 100
        hsl[f"{lb}_l"] = n(f"LuminanceAdjustment{b}")
    if sat:
        done.append(f"Saturation {sat * 100:+g}")
    if vib:
        done.append(f"Vibrance {vib * 100:+g} (as half as much saturation)")
    if any(n(f"{p}Adjustment{b}") for p in ("Hue", "Saturation", "Luminance") for b in BANDS):
        done.append("HSL colour mixer")
    if _bool(v.get("ConvertToGrayscale")):
        for b in BANDS:
            hsl[f"{b.lower()}_s"] = -100.0
        done.append("Black & white")
    if any(abs(x) > 1e-6 for x in hsl.values()):
        s["hsl"] = {k: max(-100.0, min(100.0, round(x, 1))) for k, x in hsl.items()}

    grade = {"hi_hue": n("SplitToningHighlightHue", 45), "hi_sat": n("SplitToningHighlightSaturation"),
             "sh_hue": n("SplitToningShadowHue", 200), "sh_sat": n("SplitToningShadowSaturation"),
             "balance": n("SplitToningBalance", n("ColorGradeBalance")),
             "mid_hue": n("ColorGradeMidtoneHue", 30), "mid_sat": n("ColorGradeMidtoneSat"),
             "gl_hue": n("ColorGradeGlobalHue", 30), "gl_sat": n("ColorGradeGlobalSat"),
             "sh_lum": n("ColorGradeShadowLum"), "mid_lum": n("ColorGradeMidtoneLum"),
             "hi_lum": n("ColorGradeHighlightLum"), "gl_lum": n("ColorGradeGlobalLum"),
             "blending": n("ColorGradeBlending", 50)}
    if grade["hi_sat"] or grade["sh_sat"]:
        done.append("Split toning / colour grading shadows + highlights")
    if grade["mid_sat"] or grade["mid_lum"]:
        done.append("Colour grading: midtones")
    if grade["gl_sat"] or grade["gl_lum"]:
        done.append("Colour grading: global")
    if grade["sh_lum"] or grade["hi_lum"]:
        done.append("Colour grading: luminance")
    if any(grade[k] for k in ("hi_sat", "sh_sat", "mid_sat", "gl_sat", "sh_lum", "mid_lum", "hi_lum", "gl_lum")):
        s["split"] = grade
        if grade["blending"] != 50:
            done.append(f"Colour grading blending {grade['blending']:g}")

    calib = {"red_hue": n("RedHue"), "red_sat": n("RedSaturation"), "green_hue": n("GreenHue"),
             "green_sat": n("GreenSaturation"), "blue_hue": n("BlueHue"), "blue_sat": n("BlueSaturation"),
             "shadow_tint": n("ShadowTint")}
    if any(calib.values()):
        s["calib"] = calib
        done.append("Calibration (red / green / blue primaries" + (", shadow tint)" if calib["shadow_tint"] else ")"))

    detail = {}
    for k, label in (("Texture", "texture"), ("Dehaze", "dehaze")):
        if n(k):
            detail[label] = n(k)
            done.append(f"{k} {n(k):+g}")
    if n("Clarity2012", n("Clarity")):
        detail["clarity"] = n("Clarity2012", n("Clarity"))
        done.append(f"Clarity {detail['clarity']:+g}")
    if n("Sharpness"):
        detail["sharpen"] = min(100.0, n("Sharpness") / 1.5)
        detail["radius"] = max(0.0, min(100.0, (n("SharpenRadius", 1.0) - 0.5) / 2.5 * 100))
        done.append(f"Sharpening {n('Sharpness'):g}")
    if detail:
        s["detail"] = detail

    if n("LuminanceSmoothing"):
        s["denoise"] = {"strength": n("LuminanceSmoothing"), "iso": False}
        done.append("Noise reduction (luminance)")

    if n("GrainAmount"):
        s["grain"] = {"strength": n("GrainAmount") * 0.8, "size": n("GrainSize", 25),
                      "roughness": n("GrainFrequency", 50), "colour": 0}
        done.append(f"Grain {n('GrainAmount'):g}")

    vig = n("PostCropVignetteAmount")
    if vig:
        s["vignette"] = -vig  # Lightroom: negative = darker corners; LUT Studio: positive
        # Lightroom roundness: +100 circle, 0 frame ellipse, -100 rounded rectangle.
        # LUT Studio: 0 circle, -50 frame ellipse, -100 rounded rectangle.
        s["vig"] = {"midpoint": n("PostCropVignetteMidpoint", 50),
                    "roundness": (n("PostCropVignetteRoundness") - 100) / 2,
                    "feather": n("PostCropVignetteFeather", 50),
                    "highlights": n("PostCropVignetteHighlightContrast")}
        done.append(f"Vignette {vig:g}" + (" (lighter corners)" if vig > 0 else "") + " with its shape")

    if n("LensManualDistortionAmount") or n("VignetteAmount") > 0:
        s["lens"] = {"distortion": n("LensManualDistortionAmount"), "vignetting": max(0.0, n("VignetteAmount"))}
        done.append("Manual lens correction")
    elif n("VignetteAmount") < 0:
        skipped.append("Lens vignetting (darkening)")

    if _bool(v.get("HasCrop")):
        skipped.append("Crop (a preset is used on many photos)")

    # what's left
    if extra.get("look") and extra["look"] not in ("Adobe Standard", "Adobe Color"):
        skipped.append(f"Adobe profile \"{extra['look']}\" (try a LUT with a similar look)")
    elif v.get("CameraProfile") and v["CameraProfile"] not in ("Adobe Standard", "Embedded"):
        skipped.append(f"Camera profile \"{v['CameraProfile']}\"")
    if any(e in LOCAL for e in extra.get("elements", ())):
        skipped.append("Masks and local adjustments")
    for keys, label in SKIP:
        if any(_num(v.get(k)) for k in keys):
            skipped.append(label)
    if _bool(v.get("ConvertToGrayscale")) and any(_num(val) for k, val in v.items() if k.startswith("GrayMixer")):
        skipped.append("Black & white mix (converted to plain black & white)")
    return s, done, skipped


def parse(filename, data):
    if len(data) > MAX_BYTES:
        raise PresetError(TOO_BIG)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".lrtemplate" or (ext != ".xmp" and "settings" in text and "<" not in text[:200]):
        v, curves, extra = _read_lrtemplate(text)
    else:
        v, curves, extra = _read_xmp(text)
    settings, done, skipped = translate(v, curves, extra)
    name = (v.get("Name") or os.path.splitext(os.path.basename(filename or ""))[0] or "Lightroom preset").strip()
    return {"name": name, "settings": look.clean(settings), "imported": done, "skipped": skipped,
            "empty": not done}
