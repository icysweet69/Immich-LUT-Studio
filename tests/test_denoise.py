"""Tests for the optional noise reduction (0.8.0). Run from the project folder:

    python -m pytest tests/test_denoise.py
"""
import os
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import look, processing as P  # noqa: E402

HAVE_EXIFTOOL = subprocess.run(["sh", "-c", "command -v exiftool"], capture_output=True).returncode == 0


def chart(h=300, w=480):
    """Flat colour patches with hard edges (equal brightness neighbours too) and a fine stripe texture."""
    img = np.zeros((h, w, 3), np.float32)
    cols = [(0.40, 0.08, 0.05), (0.06, 0.22, 0.07), (0.18, 0.18, 0.18), (0.05, 0.08, 0.40)]
    pw = w // len(cols)
    for i, c in enumerate(cols):
        img[: h // 2, i * pw:(i + 1) * pw] = c
    xs = np.arange(w, dtype=np.float32)
    img[h // 2:] = (0.2 + 0.08 * np.sin(xs / 2.0))[None, :, None]
    return img


def noisy(img, k, seed=1):
    rng = np.random.default_rng(seed)
    n = rng.normal(0, 1, img.shape).astype(np.float32) * np.sqrt(k * img + (k * 0.02) ** 2)
    return np.clip(img + n, 0, 1).astype(np.float32)


def err(a, b):
    a, b = P._linear_to_srgb(a.copy()), P._linear_to_srgb(b.copy())
    return float(np.sqrt(np.mean((a - b) ** 2)))


def test_settings_default_off_and_cleaned():
    d = look.clean({})["denoise"]
    assert d == {"strength": 0.0, "iso": True}
    assert look.clean({"denoise": {"strength": 250, "iso": False}})["denoise"] == {"strength": 100.0, "iso": False}
    assert look.clean({"denoise": "junk"})["denoise"]["strength"] == 0
    assert "noise reduction 40 by ISO" in look.summary(look.clean({"denoise": {"strength": 40}}))
    assert look.merge(look.clean({}), look.clean({"denoise": {"strength": 60}}), ["denoise"])["denoise"]["strength"] == 60


def test_amount_follows_iso():
    on = {"strength": 100, "iso": True}
    got = [round(P.denoise_amount(on, i), 2) for i in (100, 200, 400, 800, 1600, 3200, 6400, 25600)]
    assert got == [0, 0, 0.2, 0.4, 0.6, 0.8, 1, 1]
    assert P.denoise_amount({"strength": 50, "iso": True}, None) == 0.25  # ISO unknown: half
    assert P.denoise_amount({"strength": 50, "iso": False}, 200) == 0.5   # fixed strength
    assert P.denoise_amount({"strength": 0, "iso": True}, 6400) == 0


def test_off_is_unchanged():
    lin = noisy(chart(), 0.003)
    a = P.render(lin, None, look.clean({}), iso=6400)
    b = P.render(lin, None, look.clean({"denoise": {"strength": 0}}), iso=6400)
    c = P.render(lin, None, look.clean({"denoise": {"strength": 100}}), iso=100)  # base ISO: nothing to do
    assert np.array_equal(a, b) and np.array_equal(a, c)


@pytest.mark.parametrize("k,iso", [(0.0008, 1600), (0.003, 3200), (0.006, 6400)])
def test_reduces_noise_keeps_edges(k, iso):
    clean = chart()
    n = noisy(clean, k)
    d = P.denoise(n, P.denoise_amount({"strength": 100, "iso": True}, iso))
    assert err(d, clean) < err(n, clean) * 0.92
    # colour stays put across an edge between patches of similar brightness (red | green)
    pw = clean.shape[1] // 4
    band = d[20:130, pw - 3:pw + 3].mean(0)
    assert band[:3, 0].mean() > band[:3, 1].mean() and band[-3:, 1].mean() > band[-3:, 0].mean()


def test_strips_and_crops_match_full():
    lin = noisy(chart(1300, 700), 0.004)
    s = look.clean({"denoise": {"strength": 80}})
    full = P.render(lin, None, s, iso=3200)
    crop = P.render(lin[400:900, 100:500], None, s, frame=(1300, 700), region=(100, 400, 500, 900),
                    border=False, iso=3200)
    assert np.abs(full[460:840, 160:440].astype(int) - crop[60:440, 60:340]).max() <= 1


@pytest.mark.skipif(not HAVE_EXIFTOOL, reason="exiftool not installed")
def test_read_iso(tmp_path):
    p = tmp_path / "a.jpg"
    Image.new("RGB", (32, 32), (90, 90, 90)).save(p)
    assert P.read_iso(str(p)) is None
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-ISO=3200", str(p)], check=True)
    assert P.read_iso(str(p)) == 3200
