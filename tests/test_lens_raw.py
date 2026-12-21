"""0.15.0: automatic lens correction from the values the camera stores in its RAW file.
Run from the project folder:  python -m pytest tests/test_lens_raw.py"""
import os
import subprocess
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="ils-lens-")
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from app import look, processing, tools  # noqa: E402

PROF = (-0.099, 0.0215, -0.0013, 1.0)  # a real wide-angle Olympus profile (bulging corners)


def _exif(monkeypatch, out):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=out, returncode=0))


def test_read_profile(monkeypatch):
    _exif(monkeypatch, "FileType: ORF\nOlympus_ImageProcessing_0x150a: -0.099 0.0215 -0.0013 1\n")
    assert processing.read_lens_profile("x.orf") == PROF
    _exif(monkeypatch, "FileType: ORF\nOlympus_ImageProcessing_0x150a: 0 0 0 1\n")
    assert processing.read_lens_profile("x.orf") is None          # camera says: no correction
    _exif(monkeypatch, "FileType: JPEG\nOlympus_ImageProcessing_0x150a: -0.099 0.0215 -0.0013 1\n")
    assert processing.read_lens_profile("x.jpg") is None          # JPEGs are already corrected
    _exif(monkeypatch, "FileType: ORF\nOlympus_ImageProcessing_0x150a: 5 0 0 1\n")
    assert processing.read_lens_profile("x.orf") is None          # nonsense values are ignored
    _exif(monkeypatch, "FileType: ORF\n")
    assert processing.read_lens_profile("x.orf") is None


def test_setting_defaults_on_and_can_be_switched_off():
    assert look.clean({})["lens"]["auto"] is True                 # old recipes and new ones: on
    assert look.clean({"lens": {"auto": False}})["lens"]["auto"] is False
    assert not look.has_geometry(look.clean({}))                  # no crop/straighten work for it alone


def test_camera_lens_pulls_corners_in():
    h, w = 120, 160
    img = np.zeros((h, w, 3), np.float32)
    img[:, ::8] = 1.0                                             # vertical lines
    out = tools.camera_lens(img, PROF)
    assert out.shape == img.shape and np.isfinite(out).all()
    assert np.allclose(out[h // 2 - 1:h // 2 + 1, w // 2 - 4:w // 2 + 4], img[h // 2 - 1:h // 2 + 1, w // 2 - 4:w // 2 + 4], atol=0.05)
    assert not np.allclose(out[:10], img[:10], atol=0.05)          # corners changed
    assert out[0, 0].min() >= 0 and out[-1, -1].max() <= 1        # no empty edges (samples inside)
    assert np.allclose(tools.camera_lens(img, (0.0, 0.0, 0.0, 1.0)), img, atol=1e-4)


def test_apply_geometry_respects_the_switch():
    img = np.random.default_rng(1).random((60, 80, 3), dtype=np.float32)
    on, off = look.clean({}), look.clean({"lens": {"auto": False}})
    assert np.array_equal(tools.apply_geometry(img, off, PROF), img)
    assert np.array_equal(tools.apply_geometry(img, on, None), img)   # photo without a profile
    assert not np.array_equal(tools.apply_geometry(img, on, PROF), img)
