"""Tests for 0.7.0 (recipes, halation/bloom, grain, borders, Apply to set). Run from the
project folder, on its own (each test file uses its own temporary DATA_DIR):

    python -m pytest tests/test_v070.py

Uses a fake Immich (tests/fake_immich.py) and generated JPEGs. Optional: ILS_OLD_APP=<path to
the 0.6.0 project folder> also checks byte-identical output against 0.6.0, and
ILS_OLD050=<0.5.0 folder> checks the migration of a real 0.5.0 database.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="ils-v070-")
os.environ["DATA_DIR"] = DATA
os.environ.setdefault("BUILTIN_LUT_DIR", os.path.join(DATA, "builtin"))
os.environ["POLL_SECONDS"] = "100000"
os.environ.setdefault("IMMICH_API_KEY", "test-key-not-used-fake-immich")  # skip the first-run setup page
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

if not os.path.isdir(os.environ["BUILTIN_LUT_DIR"]):
    subprocess.run([sys.executable, "-m", "app.gen_luts", os.environ["BUILTIN_LUT_DIR"]], cwd=ROOT, check=True,
                   capture_output=True)

from app import config, db, look, luts, processing as P, recipes, worker  # noqa: E402
import fake_immich  # noqa: E402

LUT = "builtin:Warm Portrait 400.cube"
PHOTOS = os.path.join(DATA, "photos")
os.makedirs(PHOTOS, exist_ok=True)
HAVE_EXIFTOOL = subprocess.run(["sh", "-c", "command -v exiftool"], capture_output=True).returncode == 0


def scene(h, w, seed=0):
    """Linear test picture: gradients, texture, bright lights next to dark areas."""
    rng = np.random.default_rng(seed)
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    img = 0.03 + 0.35 * (x * y) * np.array([1.0, 0.8, 0.6], np.float32)
    img = img + 0.04 * rng.random((h, w, 3), dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    for cx, cy in ((0.3, 0.3), (0.7, 0.4), (0.5, 0.75)):
        d = np.hypot(xx - cx * w, yy - cy * h) / min(h, w)
        img += (np.clip(1.5 - d / 0.02, 0, 1) * 1.2)[..., None]
    img[int(h * .55):int(h * .65), int(w * .1):int(w * .3)] = 1.0
    return np.clip(img, 0, 1.2).astype(np.float32)


def jpeg(name, h, w, seed=0):
    path = os.path.join(PHOTOS, name)
    srgb = P._linear_to_srgb(np.clip(scene(h, w, seed), 0, 1))
    Image.fromarray((srgb * 255 + 0.5).astype(np.uint8)).save(path, quality=95)
    return path


ALL = {"lut": LUT, "strength": 80, "exposure": 0.2, "temp": 10,
       "halation": {"strength": 50}, "bloom": {"strength": 40}, "grain": {"strength": 40, "colour": 30},
       "vignette": 25, "border": {"top": 3, "bottom": 12, "left": 3, "right": 3, "color": "#f3ead8",
                                  "line": 0.3, "radius": 1.0}}


# ---------------- pipeline ----------------
def test_all_off_is_the_old_pipeline():
    """With every new effect off, render() is the 0.6.0 maths (old flat params)."""
    lin = scene(300, 400)
    lut = luts.load(LUT)
    old_style = {"exposure": 0.3, "temp": 20, "tint": -5, "vignette": 30}
    a = P.render(lin, lut, old_style, seed=1)
    b = P.render(lin, lut, look.clean(dict(old_style, lut=LUT)), seed=1)
    assert np.array_equal(a, b)
    assert a.shape == (300, 400, 3)


@pytest.mark.skipif(not os.environ.get("ILS_OLD_APP"), reason="set ILS_OLD_APP to the 0.6.0 folder")
def test_byte_identical_to_060():
    """Same input through 0.6.0 and 0.7.0 (effects off, LUT, sliders, vignette): same pixels."""
    lin = scene(900, 1200)
    np.save(os.path.join(DATA, "in.npy"), lin)
    params = {"exposure": 0.3, "temp": 20, "tint": -5, "vignette": 30, "strength": 100}
    code = ("import sys,numpy as np,json;sys.path.insert(0,sys.argv[1]);from app import processing,luts;"
            "lin=np.load(sys.argv[2]);r=processing.render(lin,luts.load(sys.argv[3]),json.loads(sys.argv[4]),seed=1);"
            "np.save(sys.argv[5],r)")
    out = os.path.join(DATA, "old.npy")
    subprocess.run([sys.executable, "-c", code, os.environ["ILS_OLD_APP"], os.path.join(DATA, "in.npy"), LUT,
                    json.dumps(params), out], check=True, env=dict(os.environ))
    new = P.render(lin, luts.load(LUT), look.clean(dict(params, lut=LUT)), seed=1)
    assert np.array_equal(np.load(out), new)


def test_same_photo_same_pixels():
    lin = scene(600, 800)
    lut = luts.load(LUT)
    s = look.clean(ALL)
    a = P.render(lin, lut, s, seed=P.seed_for("photo-a"))
    P._lattices.clear()
    b = P.render(lin, lut, s, seed=P.seed_for("photo-a"))
    c = P.render(lin, lut, s, seed=P.seed_for("photo-b"))
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)  # another photo gets another grain pattern


def _downscale(rgb8, size):
    return np.asarray(Image.fromarray(rgb8).resize(size, Image.LANCZOS), np.float32)


@pytest.mark.parametrize("name,settings,tol", [
    ("halation", {"halation": {"strength": 70, "size": 40}}, 1.0),
    ("bloom", {"bloom": {"strength": 60, "size": 50}}, 1.0),
    ("grain", {"grain": {"strength": 60, "size": 60}}, 1.5),
    ("border", {"border": {"top": 4, "bottom": 15, "left": 4, "right": 4, "radius": 2, "line": 0.4}}, 1.5),
])
def test_preview_matches_final(name, settings, tol):
    """A 1200 px preview of a 4000 x 3000 photo equals the final file scaled down
    (mean difference in 8-bit levels, after subtracting the same check with the effect off)."""
    H, W = 3000, 4000
    full = scene(H, W)
    prev = P.resize_linear(full, 1200)
    s = look.clean(dict(settings, lut=LUT))
    lut = luts.load(LUT)
    fin = P.render(full, lut, s, seed=5)
    pre = P.render(prev, lut, s, seed=5, frame=(H, W))
    assert abs(pre.shape[0] / pre.shape[1] - fin.shape[0] / fin.shape[1]) < 0.003
    diff = np.abs(_downscale(fin, (pre.shape[1], pre.shape[0])) - pre).mean()
    base = np.abs(_downscale(P.render(full, lut, look.clean({"lut": LUT}), seed=5), (prev.shape[1], prev.shape[0]))
                  - P.render(prev, lut, look.clean({"lut": LUT}), seed=5, frame=(H, W))).mean()
    print(f"{name}: preview vs final {diff:.2f} levels (resize alone {base:.2f})")
    assert diff - base < tol


def test_effects_change_the_picture_but_not_its_tint():
    lin = scene(600, 800)
    off = P.render(lin, None, {}, seed=1).astype(np.float32)
    hal = P.render(lin, None, {"halation": {"strength": 60}}, seed=1).astype(np.float32)
    d = hal - off
    assert d.max() > 20  # visible glow around the lights
    # most of the picture (away from lights) is untouched: no overall tint
    assert np.median(np.abs(d)) < 0.5
    assert d[..., 0].mean() > d[..., 2].mean()  # red-orange, not blue


def test_grain_strongest_in_midtones():
    ramp = np.repeat(P._srgb_to_linear(np.linspace(0, 1, 1200, dtype=np.float32))[None, :, None], 800, 0)
    ramp = np.repeat(ramp, 3, 2)
    clean = P.render(ramp, None, {}, seed=1).astype(np.float32)
    g = P.render(ramp, None, {"grain": {"strength": 60}}, seed=1).astype(np.float32) - clean
    sd = [g[:, a:a + 100, 1].std() for a in (20, 550, 1080)]
    assert sd[1] > 1.8 * sd[0] and sd[1] > 1.8 * sd[2], sd


def test_old_grain_value_similar_strength():
    """Old grain 30 and new grain strength 30 have about the same strength at full size."""
    flat = np.full((1728, 2304, 3), 0.18, np.float32)
    new = P.render(flat, None, {"grain": 30}, seed=3)[..., 1].std()
    assert 4.5 < new < 6.7, new  # 0.6.0: 5.6 levels (std) at grain 30 on 18 % grey


# ---------------- borders ----------------
@pytest.mark.parametrize("h,w", [(600, 900), (900, 600)])
def test_border_exact_and_photo_complete(h, w):
    lin = scene(h, w)
    photo = P.render(lin, None, {}, seed=1)
    b = {"unit": "px", "top": 11, "bottom": 57, "left": 23, "right": 5, "color": "#ff0000"}
    out = P.render(lin, None, {"border": b}, seed=1)
    assert out.shape == (h + 11 + 57, w + 23 + 5, 3)
    assert np.array_equal(out[11:11 + h, 23:23 + w], photo)  # photo untouched, not scaled or cropped
    assert (out[:11] == [255, 0, 0]).all() and (out[11 + h:] == [255, 0, 0]).all()
    assert (out[:, :23] == [255, 0, 0]).all() and (out[:, 23 + w:] == [255, 0, 0]).all()
    # % of the short edge
    out = P.render(lin, None, {"border": {"top": 10, "bottom": 2.5}}, seed=1)
    assert out.shape[0] == h + round(0.1 * min(h, w)) + round(0.025 * min(h, w))


def test_corners_square_by_default_round_on_request():
    """0.11.0: corners are square unless asked; photo and outer corners are separate."""
    lin = scene(300, 450)
    photo = P.render(lin, None, {}, seed=1)
    assert look.clean({})["border"]["radius"] == 0 and look.clean({})["border"]["outer_radius"] == 0
    b = {"unit": "px", "top": 20, "bottom": 20, "left": 20, "right": 20, "color": "#ffffff"}
    sq = P.render(lin, None, {"border": b}, seed=1)
    assert (sq[0, 0] == 255).all() and np.array_equal(sq[20:320, 20:470], photo)
    out = P.render(lin, None, {"border": {**b, "outer_radius": 15, "corner_bg": "#000000"}}, seed=1)
    assert (out[0, 0] == 0).all() and (out[0, -1] == 0).all() and (out[-1, 0] == 0).all()
    assert (out[0, 245] == 255).all() and np.array_equal(out[20:320, 20:470], photo)  # photo untouched
    out = P.render(lin, None, {"border": {**b, "radius": 15}}, seed=1)
    assert (out[0, 0] == 255).all() and (out[20, 20] == 255).all()  # photo corner rounded onto the card
    # no border: round photo corners sit on corner_bg, the size stays
    out = P.render(lin, None, {"border": {"radius": 5, "corner_bg": "#ff0000"}}, seed=1)
    assert out.shape == photo.shape and (out[0, 0] == [255, 0, 0]).all()
    assert np.array_equal(out[150], photo[150])


@pytest.mark.parametrize("fmt,orient,h,w,ratio", [
    ("4:5", "auto", 900, 600, 4 / 5), ("4:5", "auto", 600, 900, 5 / 4), ("1:1", "auto", 600, 900, 1.0),
    ("9:16", "landscape", 900, 600, 16 / 9), ("3:2", "portrait", 600, 900, 2 / 3)])
def test_format_only_adds(fmt, orient, h, w, ratio):
    b = look.clean({"border": {"top": 2, "bottom": 8, "left": 2, "right": 2, "format": fmt, "orient": orient}})["border"]
    L = P.border_layout(w, h, b)
    assert abs(L["width"] / L["height"] - ratio) < 0.005
    short = min(h, w)
    assert L["top"] >= round(0.02 * short) and L["bottom"] >= round(0.08 * short)
    assert L["left"] >= round(0.02 * short) and L["right"] >= round(0.02 * short)


def test_unit_switch_keeps_size():
    """2.5 % of a 3000 px short edge = 75 px; preview pixel units scale with the preview."""
    pct = P.border_layout(4000, 3000, look.clean({"border": {"top": 2.5}})["border"])
    px = P.border_layout(4000, 3000, look.clean({"border": {"top": 75, "unit": "px"}})["border"])
    assert pct["top"] == px["top"] == 75
    small = P.border_layout(1200, 900, look.clean({"border": {"top": 75, "unit": "px"}})["border"], 900 / 3000)
    assert small["top"] == round(75 * 900 / 3000)


# ---------------- end to end with a fake Immich ----------------
@pytest.fixture(scope="module")
def app():
    from fastapi.testclient import TestClient
    from app import main
    fake = fake_immich.install(os.path.join(DATA, "immich"))
    os.makedirs(fake.folder, exist_ok=True)
    worker.start = lambda: None  # run jobs inline below
    main.video.start = lambda: None
    with TestClient(main.app) as c:
        _login(c)
        yield c, fake, main


def run_queue():
    while not worker._queue.empty():
        job, fn = worker._queue.get()
        job["status"] = "running"
        fn()
        job["status"] = "finished" if not job["errors"] else "finished with errors"


def _login(c):
    from app import main
    main.config.AUTH_MODE = "local"
    main.config.APP_USERNAME, main.config.APP_PASSWORD = "admin", "pw"
    r = c.post("/login", data={"username": "admin", "password": "pw"}, follow_redirects=False)
    assert r.status_code == 303


def test_fresh_install_has_favourite_recipe(app):
    c, fake, main = app
    r = c.get("/api/recipes").json()
    assert len(r) == 1 and r[0]["favorite"] and r[0]["settings"]["lut"] == "builtin:Disposable Flash.cube"


def test_recipes_crud_and_lut_warning(app):
    c, fake, main = app
    r = c.post("/api/recipes", json={"name": "Night", "settings": ALL}).json()
    assert r["settings"]["halation"]["strength"] == 50
    r2 = c.post(f"/api/recipes/{r['id']}/duplicate").json()
    assert r2["name"] == "Night copy"
    assert c.put(f"/api/recipes/{r2['id']}", json={"name": "Night"}).status_code == 400  # name taken
    assert c.put(f"/api/recipes/{r2['id']}", json={"name": "Night 2", "settings": dict(ALL, vignette=60)}).json()["settings"]["vignette"] == 60
    # a user LUT used by a recipe: deleting it is refused with the recipe's name
    luts.save_upload("mine.cube", open(os.path.join(os.environ["BUILTIN_LUT_DIR"], "Golden Hour 200.cube"), "rb").read())
    c.put(f"/api/recipes/{r2['id']}", json={"settings": dict(ALL, lut="user:mine.cube")})
    res = c.delete("/api/luts/user:mine.cube")
    assert res.status_code == 409 and "Night 2" in res.json()["detail"]
    assert c.delete(f"/api/recipes/{r2['id']}").json()["ok"]
    assert c.delete("/api/luts/user:mine.cube").json()["ok"]


def test_delete_and_restore_builtin_lut(app):
    """0.10.0: built-in LUTs can be deleted (hidden) and restored; recipes see them as missing meanwhile."""
    c, fake, main = app
    lid = "builtin:Sunset Fade.cube"
    r = c.post("/api/recipes", json={"name": "Uses sunset", "settings": {"lut": lid}}).json()
    res = c.delete("/api/luts/" + lid)
    assert res.status_code == 409 and "Uses sunset" in res.json()["detail"]
    assert c.delete("/api/luts/" + lid + "?force=1").json()["ok"]
    assert lid not in [l["id"] for l in c.get("/api/luts").json()]
    assert c.get("/api/luts/deleted").json() == [{"id": lid, "name": "Sunset Fade"}]
    assert next(x for x in c.get("/api/recipes").json() if x["id"] == r["id"])["lut_missing"]
    assert os.path.isfile(os.path.join(os.environ["BUILTIN_LUT_DIR"], "Sunset Fade.cube"))  # file kept
    assert c.post("/api/luts/restore", json={"id": lid}).json()["ok"]
    assert lid in [l["id"] for l in c.get("/api/luts").json()]
    assert not next(x for x in c.get("/api/recipes").json() if x["id"] == r["id"])["lut_missing"]
    c.delete("/api/luts/" + lid + "?force=1"); c.delete("/api/luts/builtin:Warm Mono 400.cube")
    assert len(c.get("/api/luts/deleted").json()) == 2
    c.post("/api/luts/restore", json={})
    assert c.get("/api/luts/deleted").json() == []
    assert c.post("/api/luts/restore", json={"id": "builtin:../x.cube"}).status_code == 400
    c.delete(f"/api/recipes/{r['id']}")


def test_favourite_missing_lut_stops_auto(app):
    c, fake, main = app
    luts.save_upload("gone.cube", open(os.path.join(os.environ["BUILTIN_LUT_DIR"], "Golden Hour 200.cube"), "rb").read())
    r = c.post("/api/recipes", json={"name": "Uses gone", "settings": {"lut": "user:gone.cube"}}).json()
    old_fav = recipes.favorite_id()
    c.post(f"/api/recipes/{r['id']}/favorite")
    c.delete("/api/luts/user:gone.cube?force=1")
    aid = fake.add_photo(jpeg("auto1.jpg", 400, 600), config.AUTO_ALBUM)
    worker.auto_pass()
    assert not db.is_processed(aid)
    assert "missing" in db.recent_log(5)[0]["message"] and "Uses gone" in db.recent_log(5)[0]["message"]
    c.post(f"/api/recipes/{old_fav}/favorite")
    worker._last_warn["msg"] = None
    worker.auto_pass()  # now with a valid favourite
    assert db.is_processed(aid)
    assert db.get_processed(aid)["recipe"].startswith("Favourite")


def test_manual_run_twice_identical_and_metadata(app):
    c, fake, main = app
    path = jpeg("twice.jpg", 900, 1200, 3)
    aid = fake.add_photo(path, config.MANUAL_ALBUM)
    c.post("/api/process", json={"asset_ids": [aid], "settings": ALL, "recipe": "test"})
    run_queue()
    row = db.get_processed(aid)
    first = np.asarray(Image.open(fake.uploaded[row["output_id"]]))
    assert row["params"] and json.loads(row["params"])["halation"]["strength"] == 50  # settings copy in history
    c.post(f"/api/undo/{aid}")
    worker._previews.clear()
    P._lattices.clear()
    c.post("/api/process", json={"asset_ids": [aid], "settings": ALL})
    run_queue()
    second_path = fake.uploaded[db.get_processed(aid)["output_id"]]
    second = Image.open(second_path)
    # JPEG of identical pixels is identical; compare decoded pixels anyway
    assert np.array_equal(first, np.asarray(second))
    # final size: 900 + 3 % + 12 % of 900 ...
    assert second.size == (1200 + 2 * 27, 900 + 27 + 108)
    if HAVE_EXIFTOOL:
        out = subprocess.run(["exiftool", "-j", "-ExifImageWidth", "-ExifImageHeight", second_path],
                             capture_output=True, text=True).stdout
        tags = json.loads(out)[0]
        assert (tags.get("ExifImageWidth"), tags.get("ExifImageHeight")) == second.size


def test_preview_endpoint_and_crop(app):
    c, fake, main = app
    aid = fake.add_photo(jpeg("prev.jpg", 1500, 2000, 4), config.MANUAL_ALBUM)
    s = json.dumps(ALL)
    r = c.get(f"/api/preview/{aid}", params={"s": s, "size": 800})
    assert r.status_code == 200 and r.headers["x-final-size"] == f"{2000 + 90}x{1500 + 45 + 180}"
    assert r.headers["x-photo-size"] == "2000x1500"
    r = c.get(f"/api/crop/{aid}", params={"s": s, "cx": 0.3, "cy": 0.3, "w": 600, "h": 400})
    assert r.status_code == 200 and Image.open(__import__("io").BytesIO(r.content)).size == (600, 400)
    # a picture outside the input albums is refused
    other = fake.add_photo(jpeg("other.jpg", 300, 400), "Holiday")
    assert c.get(f"/api/preview/{other}", params={"s": s}).status_code == 403


def test_apply_to_set_with_broken_file_retry_and_undo(app):
    c, fake, main = app
    good = [fake.add_photo(jpeg(f"set{i}.jpg", 600, 800, 10 + i), config.MANUAL_ALBUM, date="2026-11-05T12:00:00")
            for i in range(3)]
    bad_path = os.path.join(PHOTOS, "broken.jpg")
    open(bad_path, "wb").write(b"\xff\xd8\xff not really a jpeg")
    bad = fake.add_photo(bad_path, config.MANUAL_ALBUM, date="2026-11-05T13:00:00")
    items = [{"asset_id": a, "name": fake.assets[a]["originalFileName"], "settings": dict(ALL, exposure=0.1 * i)}
             for i, a in enumerate(good + [bad])]
    st = c.post("/api/sets", json={"items": items, "label": "Nov 5"}).json()
    run_queue()
    st = c.get(f"/api/sets/{st['id']}").json()
    status = {i["asset_id"]: i["status"] for i in st["items"]}
    assert [status[a] for a in good] == ["done"] * 3 and status[bad] == "failed"
    assert "Cannot read" in next(i for i in st["items"] if i["asset_id"] == bad)["error"]
    # each photo kept its own exposure
    assert json.loads(db.get_processed(good[2])["params"])["exposure"] == pytest.approx(0.2)
    # retry: fix the file, then only the failed one runs again
    open(bad_path, "wb").write(open(jpeg("fixed.jpg", 600, 800), "rb").read())
    c.post(f"/api/sets/{st['id']}/retry")
    run_queue()
    st = c.get(f"/api/sets/{st['id']}").json()
    assert all(i["status"] == "done" for i in st["items"])
    outputs = [db.get_processed(a)["output_id"] for a in good + [bad]]
    # reprocess: the old result goes to the trash only after the new one is uploaded
    a0 = good[0]
    # processed photos left the manual album, so they can't be picked until put back
    assert c.post("/api/sets", json={"items": [items[0]], "reprocess": True}).status_code == 403
    fake.add_to_album(fake.albums[config.MANUAL_ALBUM], [a0])  # back into the manual album
    st2 = c.post("/api/sets", json={"items": [items[0]], "reprocess": False}).json()
    run_queue()
    assert c.get(f"/api/sets/{st2['id']}").json()["items"][0]["status"] == "skipped"
    st3 = c.post("/api/sets", json={"items": [items[0]], "reprocess": True}).json()
    run_queue()
    assert c.get(f"/api/sets/{st3['id']}").json()["items"][0]["status"] == "done"
    assert outputs[0] in fake.trash and db.get_processed(a0)["output_id"] != outputs[0]
    # undo the first set: the three others are reverted, a0 belongs to the newer set now
    r = c.post(f"/api/sets/{st['id']}/undo").json()
    assert r["undone"] == 3
    assert all(not db.is_processed(a) for a in good[1:] + [bad]) and db.is_processed(a0)
    assert all(o in fake.trash for o in outputs[1:])
    manual = fake.members[fake.albums[config.MANUAL_ALBUM]]
    assert all(a in manual for a in good[1:] + [bad])


def test_set_refuses_pictures_outside_manual_album(app):
    c, fake, main = app
    other = fake.add_photo(jpeg("o2.jpg", 300, 400), "Holiday")
    r = c.post("/api/sets", json={"items": [{"asset_id": other, "settings": {}}]})
    assert r.status_code == 403


def test_recipes_survive_restart(app):
    """A new process with the same DATA_DIR sees the recipes and the favourite."""
    code = ("import sys;sys.path.insert(0,sys.argv[1]);from app import db,recipes;db.init();"
            "print(len(db.list_recipes()), recipes.favorite()['name'])")
    out = subprocess.run([sys.executable, "-c", code, ROOT], capture_output=True, text=True,
                         env=dict(os.environ), check=True).stdout.split()
    assert int(out[0]) >= 2 and out[1].startswith("Favourite")


# ---------------- migration ----------------
def _old_db(tmp, old_root, fav_params):
    code = ("import sys,json;sys.path.insert(0,sys.argv[1]);from app import db;db.init();"
            "db.set_setting('favorite_lut',sys.argv[2]);db.set_setting('favorite_params',json.loads(sys.argv[3]));"
            "db.add_processed('r1','o1','a1','2026-01-01','x','manual',{'grain':10},'x_film.jpg');"
            "db.set_setting('auto_enabled',False)")
    subprocess.run([sys.executable, "-c", code, old_root, LUT, json.dumps(fav_params)],
                   env=dict(os.environ, DATA_DIR=tmp), check=True)


@pytest.mark.parametrize("which", ["ILS_OLD050", "ILS_OLD_APP"])
def test_migration_from_old_versions(which):
    old_root = os.environ.get(which)
    if not old_root:
        pytest.skip(f"set {which}")
    tmp = tempfile.mkdtemp(prefix="ils-mig-")
    fav_params = {"exposure": 0.2, "temp": 15, "tint": 0, "grain": 0, "vignette": 20}
    _old_db(tmp, old_root, fav_params)
    code = ("import sys,json;sys.path.insert(0,sys.argv[1]);from app import db,recipes;db.init();"
            "b=db.migrate(recipes.from_old_favourite);db.migrate(recipes.from_old_favourite);"
            "f=recipes.favorite();print(json.dumps([b,f['name'],f['settings'],db.get_setting('auto_enabled'),"
            "len(db.history()),len(db.list_recipes())]))")
    out = subprocess.run([sys.executable, "-c", code, ROOT], env=dict(os.environ, DATA_DIR=tmp),
                         capture_output=True, text=True, check=True).stdout
    backup, name, s, auto, hist, n = json.loads(out)
    assert backup.endswith("state.db.before-schema-3") and os.path.exists(backup)
    assert name == "Favourite (Warm Portrait 400)" and n == 1
    assert s["lut"] == LUT and s["strength"] == 100 and s["exposure"] == 0.2 and s["vignette"] == 20
    assert auto is False and hist == 1
    # migrated favourite = same pixels as the old favourite
    lin = scene(400, 600)
    code = ("import sys,numpy as np,json;sys.path.insert(0,sys.argv[1]);from app import processing,luts;"
            "lin=np.load(sys.argv[2]);r=processing.render(lin,luts.load(sys.argv[3]),json.loads(sys.argv[4]),seed=1);"
            "np.save(sys.argv[5],r)")
    np.save(os.path.join(tmp, "in.npy"), lin)
    subprocess.run([sys.executable, "-c", code, old_root, os.path.join(tmp, "in.npy"), LUT, json.dumps(fav_params),
                    os.path.join(tmp, "old.npy")], check=True, env=dict(os.environ, DATA_DIR=tmp))
    assert np.array_equal(np.load(os.path.join(tmp, "old.npy")), P.render(lin, luts.load(LUT), look.clean(s), seed=1))
    # rollback: the old version still runs on the migrated database
    code = ("import sys;sys.path.insert(0,sys.argv[1]);from app import db;db.init();"
            "db.add_processed('r2','o2','a1','x','x','manual',{},'y.jpg');print(len(db.history()),db.get_setting('favorite_lut'),sep='|')")
    out = subprocess.run([sys.executable, "-c", code, old_root], env=dict(os.environ, DATA_DIR=tmp),
                         capture_output=True, text=True, check=True).stdout.strip().split("|")
    assert out[0] == "2" and out[1] == LUT


def test_timing_full_resolution():
    """Processing time for one 16 MP photo (4608 x 3456), effects off vs all on."""
    lin = scene(3456, 4608)
    lut = luts.load(LUT)
    t = time.time()
    P.render(lin, lut, look.clean({"lut": LUT}), seed=1)
    off = time.time() - t
    P._lattices.clear()
    t = time.time()
    P.render(lin, lut, look.clean(ALL), seed=1)
    on = time.time() - t
    print(f"16 MP render: effects off {off:.1f} s, all effects on {on:.1f} s")
    assert on < off * 4 + 10
