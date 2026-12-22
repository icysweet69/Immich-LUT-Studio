"""0.15.0: first-run setup page (no IMMICH_API_KEY). Run on its own: python -m pytest tests/test_setup.py"""
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="ils-setup-")
os.environ.update(DATA_DIR=DATA, POLL_SECONDS="100000", IMMICH_API_KEY="", IMMICH_URL="", SESSION_SECRET="")
os.environ.setdefault("BUILTIN_LUT_DIR", os.path.join(DATA, "builtin"))
sys.path.insert(0, ROOT)
if not os.path.isdir(os.environ["BUILTIN_LUT_DIR"]):
    subprocess.run([sys.executable, "-m", "app.gen_luts", os.environ["BUILTIN_LUT_DIR"]], cwd=ROOT, check=True,
                   capture_output=True)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, main, worker  # noqa: E402

KEY = "AbCdEf0123456789AbCdEf0123456789"


def test_setup_flow(monkeypatch):
    worker.start = lambda: None
    main.video.start = lambda: None
    monkeypatch.setattr(main, "_connect", lambda: None)
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, **kw: [(0, 0, 0, "", ("172.18.0.2", p))])
    assert len(config.SESSION_SECRET) >= 32 and os.path.isfile(config.SECRET_FILE)
    with TestClient(main.app, follow_redirects=False) as c:
        assert c.get("/").headers["location"] == "/setup"
        assert c.get("/login").headers["location"] == "/setup"
        assert c.get("/api/status").status_code == 401
        assert 'name="key"' in c.get("/setup").text
        # bad input is refused before anything is contacted
        assert c.post("/setup", data={"url": "ftp://x", "key": KEY}).status_code == 400
        assert c.post("/setup", data={"url": "http://immich:2283", "key": "short"}).status_code == 400
        # a failing connection test shows its message and saves nothing
        monkeypatch.setattr(main, "_test_connection", lambda u, k: (None, "Immich did not accept this API key."))
        r = c.post("/setup", data={"url": "http://immich:2283", "key": KEY})
        assert r.status_code == 400 and "did not accept" in r.text and not os.path.exists(config.CONNECTION_FILE)
        # success: saved privately, used from now on, setup page gone
        seen = {}
        monkeypatch.setattr(main, "_test_connection", lambda u, k: (seen.update(u=u, k=k) or {"name": "<Owner>"}, None))
        r = c.post("/setup", data={"url": " http://immich:2283/api/ ", "key": " " + KEY + " "})
        assert r.status_code == 200 and "&lt;Owner&gt;" in r.text and seen == {"u": "http://immich:2283", "k": KEY}
        assert json.load(open(config.CONNECTION_FILE)) == {"immich_url": "http://immich:2283", "api_key": KEY}
        assert stat.S_IMODE(os.stat(config.CONNECTION_FILE).st_mode) == 0o600
        assert main.client.base == "http://immich:2283/api" and main.client.s.headers["x-api-key"] == KEY
        assert c.get("/setup").headers["location"] == "/login"
        assert c.post("/setup", data={"url": "http://other:1", "key": KEY}).headers["location"] == "/login"
        assert c.get("/login").status_code == 200


@pytest.mark.parametrize("url, clean", [
    ("http://192.168.1.50:2283", "http://192.168.1.50:2283"),
    ("http://192.168.1.50:2283/api/", "http://192.168.1.50:2283"),
    ("https://192.168.1.50", "https://192.168.1.50:443"),
    ("http://[fd00::5]:2283", "http://[fd00::5]:2283"),
    ("http://127.0.0.1:2283", "http://127.0.0.1:2283"),
])
def test_address_accepted(url, clean):
    assert main._check_immich_url(url) == (clean, None)


@pytest.mark.parametrize("url", [
    "ftp://192.168.1.50", "http://", "http://a@192.168.1.50", "http://192.168.1.50:99999", "http://[::1",
    "http://192.168.1.50/admin", "http://192.168.1.50/?x=1", "http://192.168.1.50/#x",
    "http://169.254.169.254", "http://[::ffff:169.254.169.254]", "http://0.0.0.0", "http://224.0.0.1",
])
def test_address_refused(url):
    clean, error = main._check_immich_url(url)
    assert clean is None and error


def test_connection_test_does_not_follow_redirects():
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        me, error = main._test_connection(f"http://127.0.0.1:{server.server_port}", KEY)
    finally:
        server.shutdown()
    assert me is None and "forwards to another address" in error
    assert hits == ["/api/users/me"]
