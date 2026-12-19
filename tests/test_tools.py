"""Tests for the 0.14.0 editing tools (crop, straighten, lens, auto, detail, curve, HSL,
split toning) and the log-LUT strength change. Run from the project folder:

    python -m pytest tests/test_tools.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="ils-tools-")
os.environ["DATA_DIR"] = DATA
os.environ.setdefault("BUILTIN_LUT_DIR", os.path.join(DATA, "builtin"))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from app import db, look, luts, processing, tools  # noqa: E402

db.init()


def _img(h=300, w=450):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return (np.stack([xx / w, yy / h, 0.5 + 0.3 * np.sin(xx / 9)], -1) ** 2.2).astype(np.float32)


def test_defaults_change_nothing():
    img = _img()
    s = look.clean({})
    assert not look.has_geometry(s) and not look.has_curve(s) and not look.has_hsl(s) and not look.has_split(s)
    assert tools.apply_geometry(img, s) is img
    assert np.array_equal(processing.render(img, None, s), processing.render(img, None, None))
    # an explicit straight curve is still "off"
    s2 = look.clean({"curve": {"rgb": [[0, 0], [1, 1]]}, "hsl": {"red_h": 0}})
    assert np.array_equal(processing.render(img, None, s2), processing.render(img, None, None))


def test_clean_ranges():
    s = look.clean({"crop": {"x": 0.9, "w": 0.5, "aspect": "bogus"}, "rotate": {"angle": 99, "quarter": 7, "flip_h": "yes"},
                    "lens": {"distortion": -500}, "auto": {"wb": 1}, "curve": {"rgb": [[0.5, 2], "x", [0.2, 0.1]]}})
    assert s["crop"] == {"x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0, "aspect": "free"}
    assert s["rotate"] == {"angle": 45.0, "quarter": 3, "flip_h": False, "flip_v": False}
    assert s["lens"]["distortion"] == -100 and s["auto"]["wb"] is False
    assert s["curve"]["rgb"] == [[0.2, 0.1], [0.5, 1.0]]


def test_crop_aspect_and_sizes_match_preview():
    s = look.clean({"crop": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8, "aspect": "4:5"}, "rotate": {"quarter": 1}})
    full = (3000, 4500)
    fh, fw = tools.geo_frame(full, s)
    assert abs(fw / fh - 0.8) < 0.002
    small = tools.apply_geometry(_img(300, 450), s)
    assert abs(small.shape[1] / small.shape[0] - 0.8) < 0.02
    big = tools.apply_geometry(_img(3000, 4500), s)
    assert big.shape[:2] == (fh, fw)


def test_straighten_and_lens_fill_the_frame():
    img = np.ones((200, 300, 3), np.float32) * 0.5
    for st in ({"rotate": {"angle": 12}}, {"lens": {"distortion": 100}}, {"lens": {"distortion": -100}},
               {"rotate": {"angle": -30}, "lens": {"distortion": 60}}):
        out = tools.apply_geometry(img, look.clean(st))
        assert out.shape == img.shape and np.allclose(out, 0.5, atol=1e-4), st  # no empty corners
    v = tools.apply_geometry(img, look.clean({"lens": {"vignetting": 100}}))
    assert v[0, 0, 0] > v[100, 150, 0] > 0.49


def test_colour_tools_and_auto():
    img = _img()
    base = processing.render(img, None, look.clean({}))
    for st in ({"curve": {"rgb": [[0, 0.1], [1, 0.9]]}}, {"hsl": {"blue_s": -80}}, {"split": {"hi_sat": 60}},
               {"detail": {"sharpen": 80, "clarity": 50}}, {"auto": {"wb": True, "exposure": True}}):
        out = processing.render(img, None, look.clean(st))
        assert out.shape == base.shape and np.abs(out.astype(int) - base).mean() > 0.3, st
    faded = processing.render(img, None, look.clean({"curve": {"rgb": [[0, 0.1], [1, 0.9]]}}))
    assert faded.min() >= 24 and faded.max() <= 232
    grey = np.full((50, 50, 3), 0.2, np.float32)
    g = processing.render(grey, None, look.clean({"hsl": {k: 80 for k in look.DEFAULTS["hsl"]}}))
    assert np.ptp(g[25, 25]) <= 1  # neutral greys are not tinted by HSL


def test_log_luts_raised_to_100_once():
    db.set_setting("lut_meta", {"user:a.cube": {"input": "flog2", "ev": 0, "strength": 70.0},
                                "user:b.cube": {"input": "cineon", "ev": 0, "strength": 55.0}})
    db.set_setting("lut_strength_100", False)
    assert luts.upgrade_log_strength() == 1
    assert luts.get_meta("user:a.cube")["strength"] == 100.0 and luts.get_meta("user:b.cube")["strength"] == 55.0
    luts.set_meta("user:a.cube", strength=70.0)  # chosen later on purpose: kept
    assert luts.upgrade_log_strength() == 0 and luts.get_meta("user:a.cube")["strength"] == 70.0
    assert luts.get_meta("user:new.cube")["strength"] == 100.0
