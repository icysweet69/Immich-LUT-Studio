"""Tests for the log LUT conversion (0.6.0). Run from the project folder:

    python -m pytest tests            (or)   python tests/test_lutconvert.py

Uses a temporary DATA_DIR and generated LUTs; no Immich needed.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="ils-test-")
os.environ["DATA_DIR"] = DATA
os.environ.setdefault("BUILTIN_LUT_DIR", os.path.join(DATA, "builtin"))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from app import config, db, lutconvert as lc, luts, processing  # noqa: E402

db.init()


def cube(fn, n=17, header=""):
    """Write a .cube from fn(rgb (k,3)) -> (k,3), red changing fastest."""
    pts = lc.grid_points(n)
    out = fn(pts)
    body = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in out)
    return f"{header}LUT_3D_SIZE {n}\n{body}\n".encode()


IDENTITY = cube(lambda p: p, 33)
TINTED = cube(lambda p: np.stack([p[:, 0], 0.5 * p[:, 1], 0.25 * p[:, 2]], -1), 33)


def lookup(lut_id, srgb):
    return processing._apply_lut(np.array([srgb], np.float32), luts.load(lut_id))[0]


def upload(name, data, kind, ev=None):
    return luts.save_upload(name, data, kind, ev)


def test_identity_numbers():
    gi = float(lc.linear_to_srgb(0.18))
    for kind, black, grey, white in (("cineon", 0.093, 0.457, 0.670), ("logc3", 0.093, 0.391, 0.571)):
        lut_id = upload(f"ident_{kind}.cube", IDENTITY, kind, 0.0)
        assert luts.get_meta(lut_id) == {"input": kind, "ev": 0.0, "strength": 100.0}
        for v, want in ((0.0, black), (gi, grey), (1.0, white)):
            got = lookup(lut_id, [v, v, v])
            assert np.allclose(got, want, atol=0.0015), (kind, v, got, want)
        # exact maths without the grid
        assert abs(float(lc.encode_cineon(0.18)) - 0.4573) < 1e-3
        assert abs(float(lc.encode_logc3(0.18)) - 0.3910) < 1e-3


def test_comments_written():
    text = open(os.path.join(config.USER_LUT_DIR, "ident_cineon.cube")).read()
    assert "# Source: ident_cineon.cube" in text and "# Input type: cineon" in text and "# EV: +0.00" in text
    assert "LUT_3D_SIZE 65" in text


def test_channel_order_red_blue():
    lut_id = upload("tinted.cube", TINTED, "logc3", 0.0)
    lo, hi = float(lc.encode_logc3(0.0)), float(lc.encode_logc3(1.0))
    red = lookup(lut_id, [1, 0, 0])
    blue = lookup(lut_id, [0, 0, 1])
    assert np.allclose(red, [hi, 0.5 * lo, 0.25 * lo], atol=1e-4), red
    assert np.allclose(blue, [lo, 0.5 * lo, 0.25 * hi], atol=1e-4), blue
    # a swapped red/blue would give (0.25*lo..., hi) for pure red: make sure the test can tell
    assert not np.allclose(red, [lo, 0.5 * lo, 0.25 * hi], atol=1e-3)
    # also check the raw file order: 2nd data line = r step 1, g = b = 0
    lines = [l for l in open(os.path.join(config.USER_LUT_DIR, "tinted.cube")) if l[:1].isdigit()]
    r1 = float(lc.encode_logc3(lc.srgb_to_linear(1 / 64)))
    assert np.allclose([float(x) for x in lines[1].split()], [r1, 0.5 * lo, 0.25 * lo], atol=1e-5)


def test_normal_unchanged_and_parity():
    lut_id = upload("plain.cube", TINTED, "normal")
    assert open(os.path.join(config.USER_LUT_DIR, "plain.cube"), "rb").read() == TINTED
    assert luts.get_meta(lut_id) == {"input": "normal", "ev": 0.0, "strength": 100.0}
    # identical pixels to 0.5.0's processing.py
    rng = np.random.default_rng(1)
    lin = rng.random((64, 96, 3), dtype=np.float32)
    lut = luts.load(lut_id)
    # grain 0: the grain was replaced in 0.7.0 (similar strength, new pattern), the rest is unchanged
    params = luts.with_strength(lut_id, {"exposure": 0.3, "temp": 20, "tint": -5, "grain": 0, "vignette": 20})
    new = processing.render(lin, lut, processing.clean_params(params), seed=3)
    if OLD:
        old_proc = _load_old_processing()
        old = old_proc.render(lin, old_proc_lut(old_proc, lut_id), params, seed=3)
        assert np.array_equal(new, old), "normal LUT output changed"
    else:
        print("  (old processing.py not given: skipped byte parity)")


def test_reconvert_same_file_no_stacking():
    lut_id = upload("again.cube", TINTED, "cineon", 0.35)
    path = os.path.join(config.USER_LUT_DIR, "again.cube")
    first = open(path, "rb").read()
    luts.apply_input_type(lut_id, "cineon", 0.35)
    assert open(path, "rb").read() == first
    luts.apply_input_type(lut_id, "logc3", -0.5)
    luts.apply_input_type(lut_id, "cineon", 0.35)
    assert open(path, "rb").read() == first
    luts.apply_input_type(lut_id, "normal")
    assert open(path, "rb").read() == TINTED
    assert luts.get_meta(lut_id)["strength"] == 100.0
    luts.apply_input_type(lut_id, "cineon", 0.35)
    assert open(path, "rb").read() == first and luts.get_meta(lut_id)["strength"] == 100.0
    # an old (pre-0.6.0) normal LUT without a kept original can be converted later
    os.remove(os.path.join(luts.ORIG_DIR, "plain.cube"))
    luts.apply_input_type("user:plain.cube", "cineon", 0.35)
    assert open(os.path.join(config.USER_LUT_DIR, "plain.cube"), "rb").read() == first.replace(
        b"again", b"plain")


def test_default_ev_keeps_grey():
    src = lc.parse_cube(TINTED.decode())
    ident = lc.parse_cube(IDENTITY.decode())
    for s in (ident,):
        for kind in ("cineon", "logc3"):
            ev = lc.default_ev(s, kind)
            assert -2 <= ev <= 2
            y = float(lc.grey_luminance(s, kind, ev)[0])
            assert abs(np.log2(y / 0.18)) < 0.02, (kind, ev, y)
    # a dark LUT needs more than +2 EV: clamped
    dark = lc.parse_cube(cube(lambda p: p * 0.05, 9).decode())
    assert lc.default_ev(dark, "cineon") == 2.0
    assert lc.default_ev(src, "normal") == 0.0


def test_shaper_and_domain():
    # 1D shaper (squares) + 3D identity with LUT_3D_INPUT_RANGE 0..1, and DOMAIN on a 3D-only file
    n1 = 1024
    t = np.linspace(0, 1, n1)
    shaper = "\n".join(f"{v:.8f} {v:.8f} {v:.8f}" for v in t ** 2)
    pts = lc.grid_points(17)
    body = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in pts)
    text = (f"LUT_1D_SIZE {n1}\nLUT_1D_INPUT_RANGE 0 1\nLUT_3D_SIZE 17\nLUT_3D_INPUT_RANGE 0 1\n"
            f"{shaper}\n{body}\n")
    s = lc.parse_cube(text)
    x = np.array([[0.3, 0.6, 0.9]])
    assert np.allclose(s.evaluate(x), x ** 2, atol=1e-4)
    # DOMAIN_MIN/MAX: table covers -0.5..1.5, output = input
    g = np.linspace(-0.5, 1.5, 9)
    b_, g_, r_ = np.meshgrid(g, g, g, indexing="ij")
    vals = np.stack([r_, g_, b_], -1).reshape(-1, 3)
    text = "LUT_3D_SIZE 9\nDOMAIN_MIN -0.5 -0.5 -0.5\nDOMAIN_MAX 1.5 1.5 1.5\n" + \
        "\n".join(f"{r} {gg} {b}" for r, gg, b in vals)
    s = lc.parse_cube(text)
    assert np.allclose(s.evaluate(np.array([[0.2, 0.4, 0.8]])), [[0.2, 0.4, 0.8]], atol=1e-6)
    # a shaper LUT uploaded as normal is baked into a plain .cube LUT Studio can read
    lut_id = upload("domain.cube", text.encode(), "cineon", 0.0)
    assert luts.load(lut_id).size == 65
    shaped = (f"LUT_1D_SIZE {n1}\nLUT_3D_SIZE 17\n{shaper}\n{body}\n").encode()
    lut_id = upload("shaper.cube", shaped, "normal")
    assert luts.load(lut_id).size == 65
    assert np.allclose(lookup(lut_id, [0.5, 0.25, 1.0]), [0.25, 0.0625, 1.0], atol=2e-3)


def test_bad_files_rejected():
    for data, msg in ((b"hello", "no LUT_3D_SIZE"), (b"LUT_3D_SIZE 2\n0 0 0\n1 1 1\n", "expected 8"),
                      (b"LUT_3D_SIZE 2\n" + b"0 0 x\n" * 8, "must be numbers"),
                      (b"LUT_3D_SIZE 2\n" + b"0 0 nan\n" * 8, "NaN")):
        try:
            upload("bad.cube", data, "cineon")
        except ValueError as e:
            assert msg in str(e), str(e)
        else:
            raise AssertionError("accepted a broken file")
    assert not os.path.exists(os.path.join(config.USER_LUT_DIR, "bad.cube"))


def test_hint():
    h = lc.log_hint
    assert h("Kodak 2383 D65.cube", []) and h("FujiF3513.cube", ["# by someone"])
    assert h("MyCineon.cube", []) and h("thing_LogC_to_709.cube", [])
    assert h("Portra.cube", []) is None
    assert h("Kodak 2383.cube", ["Input: Rec.709 gamma 2.4"]) is None
    assert h("2383.cube", ["display-referred input"]) is None
    assert h("2383.cube", ["Output: Rec709"]) is not None  # output colour space says nothing about the input


def test_strength_blend():
    lut_id = "user:tinted.cube"
    lin = np.random.default_rng(2).random((8, 8, 3), dtype=np.float32)
    lut = luts.load(lut_id)
    none = processing.render(lin, None, {}).astype(int)
    full = processing.render(lin, lut, {"strength": 100}).astype(int)
    zero = processing.render(lin, lut, {"strength": 0}).astype(int)
    half = processing.render(lin, lut, {"strength": 50}).astype(int)
    assert np.array_equal(zero, none)
    assert np.abs(half - (none + full) / 2).max() <= 1
    assert luts.with_strength(lut_id, {})["strength"] == 100.0
    assert luts.with_strength(lut_id, {"strength": 40})["strength"] == 40
    # video bakes the same blend into its .cube
    from app import video
    tmp = os.path.join(DATA, "v.cube")
    video.write_cube(lut, {"strength": 50}, tmp, n=9)
    v = processing.load_cube if hasattr(processing, "load_cube") else luts.load_cube
    vt = v(tmp).table
    s = np.array([[0.2, 0.5, 0.8]], np.float32)
    want = processing.apply_look(s, lut, 50)
    got = processing._apply_lut(s, luts.Lut(vt))
    assert np.allclose(got, want, atol=0.01)


def test_restart_and_migration():
    # an 0.5.0 database: favourite + settings, no schema version
    path = config.DB_PATH
    db.set_setting("favorite_lut", "user:again.cube")
    db.set_setting("favorite_params", {"exposure": 0.5, "temp": 0, "tint": 0, "grain": 10, "vignette": 0})
    db.set_setting("schema_version", 1)
    backup = db.migrate()
    assert backup and os.path.exists(backup)
    assert db.migrate() is None
    # fresh process with the same /data = container restart / update
    code = ("import os,sys;sys.path.insert(0,%r);os.environ['DATA_DIR']=%r;os.environ['BUILTIN_LUT_DIR']=%r;"
            "from app import db,luts,processing;db.init();db.migrate();"
            "L={l['id']:l for l in luts.list_luts()};"
            "print(L['user:again.cube']['input'],L['user:again.cube']['ev'],L['user:again.cube']['strength'],"
            "L['user:again.cube']['favorite'],db.get_setting('favorite_params')['exposure'],"
            "L['user:plain.cube']['input'],round(float(luts.load('user:again.cube').table.mean()),6))"
            ) % (ROOT, DATA, os.environ["BUILTIN_LUT_DIR"])
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    here = round(float(luts.load("user:again.cube").table.mean()), 6)
    assert out == ["cineon", "0.35", "100.0", "True", "0.5", "cineon", str(here)], out


OLD = os.environ.get("ILS_OLD_APP")  # path to the 0.5.0 project folder, for byte parity


def _load_old_processing():
    import importlib.util
    import types
    pkg = types.ModuleType("oldapp")
    pkg.__path__ = [os.path.join(OLD, "app")]
    sys.modules["oldapp"] = pkg
    sys.modules["oldapp.config"] = config
    spec = importlib.util.spec_from_file_location("oldapp.processing", os.path.join(OLD, "app", "processing.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def old_proc_lut(mod, lut_id):
    import importlib.util
    spec = importlib.util.spec_from_file_location("oldapp.luts", os.path.join(OLD, "app", "luts.py"))
    old_luts = importlib.util.module_from_spec(spec)
    sys.modules["oldapp.db"] = db
    spec.loader.exec_module(old_luts)
    return old_luts.load_cube(os.path.join(config.USER_LUT_DIR, lut_id.split(":", 1)[1]))


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("ok", t.__name__)
    shutil.rmtree(DATA, ignore_errors=True)
    print(f"{len(tests)} tests passed")


# ---------------- camera logs: F-Log/F-Log2/F-Log2 C, S-Log3, V-Log (0.13.0) ----------------
def test_fuji_code_values():
    # Fujifilm data sheets, 10-bit code values for 0 %, 18 %, 90 % reflection
    # (Sony S-Log3 technical summary: 95 / 420 / 598; Panasonic V-Log: 128 / 433 / 602)
    for enc, want in ((lc.encode_flog, (95, 470, 705)), (lc.encode_flog2, (95, 400, 570)),
                      (lc.encode_slog3, (95, 420, 598)), (lc.encode_vlog, (128, 433, 602))):
        got = [float(enc(x)) * 1023 for x in (0.0, 0.18, 0.90)]
        assert np.allclose(got, want, atol=0.6), (got, want)
    # Rec.709 -> F-Gamut (= Rec.2020 primaries) is the standard BT.2087 matrix; white stays white
    assert np.allclose(lc.GAMUT["flog"][0], [0.6274, 0.3293, 0.0433], atol=1e-4)
    for m in lc.GAMUT.values():
        assert np.allclose(m.sum(1), 1.0, atol=1e-6)


def _decode_fuji(v, enc):
    """Numerical inverse of a Fujifilm encode (monotonic), for test LUTs only."""
    xs = np.linspace(-0.01, 16, 400001)
    return np.interp(v, enc(xs), xs)


def test_fuji_roundtrip():
    """A LUT that decodes F-Log2 / F-Gamut back to sRGB becomes an identity after conversion at 0 EV."""
    for kind in ("flog", "flog2", "flog2c", "slog3cine", "slog3", "vlog"):
        enc, back = lc.ENCODERS[kind], np.linalg.inv(lc.GAMUT[kind])
        fuji = cube(lambda p: lc.linear_to_srgb(_decode_fuji(p, enc) @ back.T), 65)
        lut_id = upload(f"XT_{kind}_to_709.cube", fuji, kind, 0.0)
        assert luts.get_meta(lut_id)["input"] == kind
        for v in ([0.18, 0.18, 0.18], [0.5, 0.3, 0.2], [0.8, 0.6, 0.4], [0.2, 0.4, 0.7]):
            got = lookup(lut_id, v)
            # F-Gamut C / S-Gamut3 / V-Gamut are very wide: 709 colours use a small part of the cube, so grid error is larger
            assert np.allclose(got, v, atol=0.015 if kind != "flog" and kind != "flog2" else 0.01), (kind, v, got)
        assert abs(lc.default_ev(lc.parse_cube(fuji.decode()), kind)) <= 0.02


def test_fuji_hint_and_suggest():
    s = lc.suggest_input
    assert s("XH2S_FLog2_FGamut_to_ETERNA_BT.709_33grid_V.1.00.cube") == "flog2"
    assert s("GFX_F-Log2C_to_ETERNA.cube") == "flog2c"
    assert s("XT3_FLog_FGamut_to_WDR_BT.709.cube") == "flog"
    assert s("Kodak 2383.cube") is None and s("Fuji Velvia.cube") is None
    assert "F-Log2" in lc.log_hint("X_FLog2_to_PROVIA.cube", [])
    assert s("SLog3SGamut3.CineToLC-709.cube") == "slog3cine" and s("S-Log3_S-Gamut3_to_709.cube") == "slog3"
    assert s("Film_SLog3.cube") == "slog3cine" and "gamut" in lc.log_hint("Film_SLog3.cube", [])
    assert "gamut" not in lc.log_hint("SLog3SGamut3.CineToLC-709.cube", [])
    assert s("VLog_to_V709_forV35_ver100.cube") == "vlog" and s("Look_V-Log.cube") == "vlog"
