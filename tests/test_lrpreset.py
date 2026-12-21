"""0.16.0: Lightroom preset import. The presets below were written for these tests (no third-party
presets). Run on its own: python -m pytest tests/test_lrpreset.py"""
import os
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="ils-lr-")
os.environ.update(DATA_DIR=DATA, POLL_SECONDS="100000")
os.environ.setdefault("BUILTIN_LUT_DIR", os.path.join(DATA, "builtin"))
os.environ.setdefault("IMMICH_API_KEY", "test-key-not-used-fake-immich")
sys.path.insert(0, ROOT)
if not os.path.isdir(os.environ["BUILTIN_LUT_DIR"]):
    subprocess.run([sys.executable, "-m", "app.gen_luts", os.environ["BUILTIN_LUT_DIR"]], cwd=ROOT, check=True,
                   capture_output=True)

import numpy as np  # noqa: E402

from app import db, look, lrpreset, processing  # noqa: E402

db.init()

WARM = """<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
   crs:PresetType="Normal" crs:Version="15.0" crs:ProcessVersion="11.0"
   crs:Exposure2012="+0.40" crs:Contrast2012="+20" crs:Highlights2012="-35" crs:Shadows2012="+25"
   crs:Whites2012="+5" crs:Blacks2012="-10" crs:IncrementalTemperature="+15" crs:IncrementalTint="+4"
   crs:Vibrance="+10" crs:Saturation="-5" crs:Clarity2012="+12" crs:Dehaze="+8" crs:Texture="0"
   crs:HueAdjustmentOrange="-6" crs:SaturationAdjustmentBlue="-30" crs:LuminanceAdjustmentOrange="+10"
   crs:SplitToningHighlightHue="45" crs:SplitToningHighlightSaturation="20" crs:SplitToningShadowHue="200"
   crs:SplitToningShadowSaturation="10" crs:SplitToningBalance="+10"
   crs:Sharpness="40" crs:SharpenRadius="+1.0" crs:SharpenDetail="25" crs:ColorNoiseReduction="25"
   crs:GrainAmount="25" crs:GrainSize="30" crs:GrainFrequency="60" crs:PostCropVignetteAmount="-20"
   crs:PostCropVignetteMidpoint="50" crs:HasCrop="False" crs:RedHue="+5">
   <crs:Name><rdf:Alt><rdf:li xml:lang="x-default">Test Warm Fade</rdf:li></rdf:Alt></crs:Name>
   <crs:Look><rdf:Description crs:Name="Adobe Vivid" crs:Amount="1">
     <crs:Parameters><rdf:Description crs:Contrast2012="+90"/></crs:Parameters></rdf:Description></crs:Look>
   <crs:ToneCurvePV2012><rdf:Seq><rdf:li>0, 20</rdf:li><rdf:li>128, 128</rdf:li><rdf:li>255, 240</rdf:li></rdf:Seq></crs:ToneCurvePV2012>
   <crs:ToneCurvePV2012Red><rdf:Seq><rdf:li>0, 0</rdf:li><rdf:li>128, 136</rdf:li><rdf:li>255, 255</rdf:li></rdf:Seq></crs:ToneCurvePV2012Red>
   <crs:MaskGroupBasedCorrections><rdf:Seq><rdf:li>x</rdf:li></rdf:Seq></crs:MaskGroupBasedCorrections>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>"""

MONO = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
 <rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:ConvertToGrayscale="True"
  crs:WhiteBalance="Custom" crs:Temperature="7500" crs:Tint="+10" crs:PostCropVignetteAmount="+15"/>
</rdf:RDF></x:xmpmeta>"""

LRTEMPLATE = """s = {
\tid = "0000", internalName = "Old Test", title = "Old Test",
\ttype = "Develop",
\tvalue = { settings = { Exposure2012 = -0.3, Contrast2012 = 15, GrainAmount = 10,
\t\tToneCurvePV2012 = { 0, 10, 255, 255, }, ProcessVersion = "6.7", },
\t\tuuid = "0000", },
\tversion = 0,
}"""


def test_xmp_translation():
    p = lrpreset.parse("warm.xmp", WARM.encode())
    s = p["settings"]
    assert p["name"] == "Test Warm Fade"
    assert s["exposure"] == pytest.approx(0.4) and s["temp"] == 15 and s["tint"] == 4
    assert s["split"]["hi_sat"] == 20 and s["split"]["sh_hue"] == 200 and s["split"]["balance"] == 10
    assert s["detail"]["clarity"] == 12 and 20 < s["detail"]["sharpen"] < 30
    assert s["grain"]["strength"] == 20 and s["grain"]["softness"] == 40 and s["grain"]["roughness"] == 60
    assert s["vignette"] == 20 and s["vig"]["roundness"] == -50  # Lightroom roundness 0 = frame ellipse
    assert s["basic"] == {"contrast": 20, "highlights": -35, "shadows": 25, "whites": 5, "blacks": -10}
    assert s["detail"]["dehaze"] == 8 and s["detail"]["texture"] == 0 and s["calib"]["red_hue"] == 5
    assert s["hsl"]["orange_h"] == -6 and s["hsl"]["orange_l"] == 10
    assert s["hsl"]["blue_s"] < s["hsl"]["red_s"] < 0.1  # -5 sat +10 vib (half) roughly cancel; blue far lower
    rgb = s["curve"]["rgb"]
    assert rgb[0][1] == pytest.approx(20 / 255, abs=0.01)  # faded blacks from the point curve
    ys = [y for _, y in rgb]
    assert ys == sorted(ys) and len(rgb) <= 16
    assert s["curve"]["r"] != look.CURVE_ID and s["curve"]["g"] == look.CURVE_ID
    sk = " ".join(p["skipped"])
    assert "Adobe Vivid" in sk and "Masks" in sk
    assert "Dehaze" not in sk and "calibration" not in sk.lower()
    # neutral defaults Lightroom always writes are not reported, nor the profile's own nested settings
    assert "Texture" not in sk and "noise" not in sk.lower() and "Vignette shape" not in sk
    assert s["exposure"] < 1 and look.has_curve(s)


def test_mono_and_absolute_wb():
    p = lrpreset.parse("mono.xmp", MONO.encode())
    s = p["settings"]
    assert p["name"] == "mono" and all(s["hsl"][f"{b}_s"] == -100 for b in look.HSL_BANDS)
    assert 30 < s["temp"] < 60 and s["tint"] == pytest.approx(6.7)
    assert s["vignette"] == -15 and not p["skipped"]  # lighter corners are a tool now
    img = (np.random.default_rng(1).random((40, 60, 3)) ** 2.2).astype(np.float32)
    out = processing.render(img, None, s).astype(np.int16)
    assert np.abs(out[..., 0] - out[..., 2]).max() <= 2  # really black & white


GRADE = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
 <rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:Texture="-20" crs:Dehaze="-15"
  crs:ColorGradeMidtoneHue="35" crs:ColorGradeMidtoneSat="12" crs:ColorGradeGlobalHue="210" crs:ColorGradeGlobalSat="5"
  crs:ColorGradeShadowLum="+8" crs:ColorGradeBlending="70" crs:ParametricDarks="-12" crs:ParametricLights="+9"
  crs:ParametricShadowSplit="20" crs:GreenSaturation="-25" crs:BlueHue="-30" crs:ShadowTint="+6"
  crs:PostCropVignetteAmount="-30" crs:PostCropVignetteRoundness="+100" crs:PostCropVignetteFeather="80"
  crs:PostCropVignetteHighlightContrast="40"/>
</rdf:RDF></x:xmpmeta>"""


def test_lightroom_tools_0170():
    p = lrpreset.parse("grade.xmp", GRADE.encode())
    s = p["settings"]
    assert not p["skipped"]
    assert s["detail"]["texture"] == -20 and s["detail"]["dehaze"] == -15
    sp = s["split"]
    assert (sp["mid_hue"], sp["mid_sat"], sp["gl_hue"], sp["gl_sat"], sp["sh_lum"], sp["blending"]) == (35, 12, 210, 5, 8, 70)
    assert s["pcurve"]["darks"] == -12 and s["pcurve"]["lights"] == 9 and s["pcurve"]["split1"] == 20
    assert s["calib"] == {"red_hue": 0, "red_sat": 0, "green_hue": 0, "green_sat": -25, "blue_hue": -30,
                          "blue_sat": 0, "shadow_tint": 6}
    assert s["vignette"] == 30 and s["vig"] == {"midpoint": 50, "roundness": 0, "feather": 80, "highlights": 40}
    img = (np.random.default_rng(2).random((40, 60, 3)) ** 2.2).astype(np.float32)
    assert np.abs(processing.render(img, None, s).astype(int) - processing.render(img, None, {})).mean() > 2


def test_lrtemplate():
    p = lrpreset.parse("old.lrtemplate", LRTEMPLATE.encode())
    s = p["settings"]
    assert p["name"] == "Old Test" and s["exposure"] == pytest.approx(-0.3) and s["grain"]["strength"] == 8
    assert s["curve"]["rgb"][0][1] > 0.03


def test_bad_files():
    for data in (b"hello", b"<x/>", b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', b"\x00" * 10):
        with pytest.raises(lrpreset.PresetError):
            lrpreset.parse("bad.xmp", data)
    with pytest.raises(lrpreset.PresetError):
        lrpreset.parse("big.xmp", b" " * (lrpreset.MAX_BYTES + 1))


def test_neutral_preset_changes_nothing():
    xmp = WARM.split("<rdf:Description", 1)[0] + """<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
      crs:Exposure2012="0" crs:Contrast2012="0" crs:ToneCurvePV2012="" crs:Sharpness="0"/></rdf:RDF></x:xmpmeta>"""
    p = lrpreset.parse("n.xmp", xmp.encode())
    assert p["empty"] and p["settings"] == look.clean({})


def test_import_endpoint():
    from fastapi.testclient import TestClient
    from app import main, worker
    worker.start = lambda: None
    main.video.start = lambda: None
    main._connect = lambda: None
    with TestClient(main.app) as c:
        main.config.AUTH_MODE = "local"
        main.config.APP_USERNAME, main.config.APP_PASSWORD = "admin", "pw"
        assert c.post("/login", data={"username": "admin", "password": "pw"}, follow_redirects=False).status_code == 303
        before = len(c.get("/api/recipes").json())
        files = [("files", ("warm.xmp", WARM.encode())), ("files", ("warm.xmp", WARM.encode())),
                 ("files", ("broken.xmp", b"nope"))]
        r = c.post("/api/recipes/import", files=files, data={"lut": "builtin:Golden Hour 200.cube"})
        assert r.status_code == 200, r.text
        res = r.json()
        assert res[0]["recipe"]["name"] == "Test Warm Fade" and res[1]["recipe"]["name"] == "Test Warm Fade 2"
        assert res[0]["recipe"]["settings"]["lut"] == "builtin:Golden Hour 200.cube"
        assert res[0]["recipe"]["settings"]["strength"] is not None
        assert "error" in res[2]
        assert len(c.get("/api/recipes").json()) == before + 2
        r = c.post("/api/recipes/import", files=[("files", ("w.xmp", WARM.encode()))], data={"lut": "builtin:Nope.cube"})
        assert r.status_code == 400
