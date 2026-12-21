"""0.17.0 Lightroom-style tools: off by default, unchanged output for old settings, sane effects."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from app import look, processing as P, tools  # noqa: E402

RNG = np.random.default_rng(7)
Y, X = np.mgrid[0:120, 0:180] / 180.0
IMG = (np.stack([X, Y * 1.4, (X + Y) / 2], -1) ** 2.2 * 0.8 + RNG.random((120, 180, 3)) * 0.02).astype(np.float32)
BASE = P.render(IMG, None, {})


def diff(s):
    return np.abs(P.render(IMG, None, s).astype(int) - BASE).mean()


def test_defaults_are_off():
    d = look.clean({})
    assert not (look.has_basic(d) or look.has_pcurve(d) or look.has_calib(d) or look.has_split(d))
    assert d["detail"]["texture"] == d["detail"]["dehaze"] == 0 and d["grain"]["roughness"] == 50
    neutral = {"basic": {}, "pcurve": {"split1": 30}, "calib": {}, "split": {"blending": 80, "mid_hue": 90},
               "vig": {"feather": 10}, "detail": {"texture": 0, "dehaze": 0}}
    assert diff(neutral) == 0


@pytest.mark.parametrize("s", [
    {"detail": {"dehaze": 60}}, {"detail": {"dehaze": -60}}, {"detail": {"texture": 80}},
    {"basic": {"contrast": 40}}, {"basic": {"shadows": 60}}, {"basic": {"highlights": -60}},
    {"basic": {"whites": 50}}, {"basic": {"blacks": -50}},
    {"pcurve": {"darks": 40}}, {"split": {"mid_sat": 50}}, {"split": {"gl_lum": 30}},
    {"calib": {"red_hue": 60}}, {"calib": {"shadow_tint": 50}},
    {"vignette": -50}, {"vignette": 40, "vig": {"roundness": -100}},
])
def test_each_tool_changes_the_picture(s):
    assert diff(s) > 0.2


def test_old_vignette_and_grain_unchanged():
    # shape defaults run the pre-0.17.0 vignette; roughness 50 = the old grain
    s = {"vignette": 40, "grain": {"strength": 30}}
    a = P.render(IMG, None, s, seed=3)
    b = P.render(IMG, None, {**s, "vig": dict(look.DEFAULTS["vig"]), "grain": {"strength": 30, "roughness": 50}}, seed=3)
    assert np.array_equal(a, b)


def test_tone_sliders_direction():
    y = lambda s: P.render(IMG, None, s).astype(float).mean()  # noqa: E731
    assert y({"basic": {"shadows": 80}}) > y({}) > y({"basic": {"shadows": -80}})
    assert y({"detail": {"dehaze": -60}}) > y({})  # added haze lifts the picture
    t = tools.basic_table(look.clean({"basic": {"contrast": 100, "whites": 100, "blacks": -100}})["basic"])
    assert np.all(np.diff(t) >= 0) and t[0] == 0 and t[-1] == 1


def test_calibration_keeps_greys():
    grey = np.full((4, 4, 3), 0.2, np.float32)
    out = P.render(grey, None, {"calib": {"red_hue": 100, "green_sat": -100, "blue_hue": -70}})
    assert out.max() - out.min() <= 1
    m = tools.calib_matrix(look.clean({"calib": {"red_hue": 60}})["calib"])
    red = m @ np.array([1, 0, 0], np.float32)
    assert red[1] > red[2]  # + hue turns red towards orange (green up, blue down)


def test_crop_matches_full_render():
    s = {"detail": {"dehaze": 50}, "vignette": 30, "vig": {"roundness": -80, "midpoint": 30}}
    full = P.render(IMG, None, s)
    part = P.render(IMG[30:90, 40:140], None, s, frame=(120, 180), region=(40, 30, 140, 90), context=IMG)
    assert np.abs(full[30:90, 40:140].astype(int) - part).mean() < 0.5


def test_summary_and_copy_groups():
    s = look.clean({"basic": {"shadows": 5}, "calib": {"red_hue": 1}, "detail": {"texture": 10},
                    "pcurve": {"darks": 5}, "split": {"mid_sat": 5}})
    txt = look.summary(s)
    assert "tone sliders" in txt and "calibration" in txt and "texture +10" in txt and "colour grading" in txt
    out = look.merge(look.clean({}), s, ["basic", "calib", "curve"])
    assert out["basic"]["shadows"] == 5 and out["calib"]["red_hue"] == 1 and out["pcurve"]["darks"] == 5
