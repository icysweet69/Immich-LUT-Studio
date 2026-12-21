"""Minimal Immich API client (works with Immich v1.1xx and v2)."""
import os
import re
import threading
import time

import requests

from . import config

OUTPUT_DEVICE_ID = "immich-lut-studio"
UUID_RE = re.compile(r"[0-9a-fA-F-]{36}")  # always use fullmatch


class ImmichError(Exception):
    pass


class Immich:
    def __init__(self, base_url, api_key):
        self._album_lock = threading.Lock()
        self.configure(base_url, api_key)

    def configure(self, base_url, api_key):
        """(Re)connect, e.g. after the first-run setup page."""
        self.base = base_url.rstrip("/") + "/api"
        self.s = requests.Session()
        self.s.headers.update({"x-api-key": api_key, "Accept": "application/json"})
        self._albums = {}

    def _req(self, method, path, **kw):
        kw.setdefault("timeout", 60)
        r = self.s.request(method, self.base + path, **kw)
        if r.status_code >= 400:
            raise ImmichError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r

    # ---- general ----
    def ping(self):
        return self._req("GET", "/users/me", timeout=10).json()

    def login_check(self, email, password):
        """Check Immich credentials. Returns the user's email or None.
        The temporary Immich session is logged out straight away."""
        r = requests.post(self.base + "/auth/login",
                          json={"email": email, "password": password}, timeout=15)
        if r.status_code >= 400:
            return None
        data = r.json()
        token = data.get("accessToken")
        if token:
            try:
                requests.post(self.base + "/auth/logout",
                              headers={"Authorization": f"Bearer {token}"}, timeout=10)
            except requests.RequestException:
                pass
        return data.get("userEmail") or email

    # ---- albums ----
    def find_album(self, name):
        if name in self._albums:
            return self._albums[name]
        for a in self._req("GET", "/albums").json():
            if a.get("albumName") == name:
                self._albums[name] = a["id"]
                return a["id"]
        return None

    def ensure_album(self, name):
        with self._album_lock:
            album_id = self.find_album(name)
            if album_id:
                return album_id
            a = self._req("POST", "/albums", json={"albumName": name}).json()
            self._albums[name] = a["id"]
            return a["id"]

    def album_assets(self, album_id):
        album = self._req("GET", f"/albums/{album_id}").json()
        assets = album.get("assets") or []
        expected = album.get("assetCount", len(assets))
        if len(assets) >= expected:
            return assets
        # Newer Immich versions may not embed assets: fall back to search.
        out, page = [], 1
        while page:
            res = self._req(
                "POST", "/search/metadata",
                json={"albumIds": [album_id], "size": 250, "page": page, "withExif": True},
            ).json()
            block = res.get("assets", {})
            out.extend(block.get("items", []))
            nxt = block.get("nextPage")
            page = int(nxt) if nxt else None
        return out

    def add_to_album(self, album_id, ids):
        self._req("PUT", f"/albums/{album_id}/assets", json={"ids": ids})

    def remove_from_album(self, album_id, ids):
        self._req("DELETE", f"/albums/{album_id}/assets", json={"ids": ids})

    # ---- assets ----
    def asset(self, asset_id):
        return self._req("GET", f"/assets/{asset_id}").json()

    def download_original(self, asset_id, dest):
        tmp = f"{dest}.{threading.get_ident()}.part"
        with self._req("GET", f"/assets/{asset_id}/original", stream=True, timeout=300) as r:
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1024 * 1024):
                    f.write(chunk)
        os.replace(tmp, dest)
        return dest

    def thumbnail(self, asset_id, size="thumbnail"):
        r = self._req("GET", f"/assets/{asset_id}/thumbnail", params={"size": size}, timeout=30)
        return r.content, r.headers.get("Content-Type", "image/jpeg")

    def upload(self, path, filename, created_at, mime="image/jpeg"):
        with open(path, "rb") as f:
            data = {
                "deviceAssetId": f"lut-studio-{filename}-{int(time.time() * 1000)}",
                "deviceId": OUTPUT_DEVICE_ID,
                "fileCreatedAt": created_at,
                "fileModifiedAt": created_at,
                "filename": filename,
            }
            r = self._req(
                "POST", "/assets", data=data,
                files={"assetData": (filename, f, mime)}, timeout=1800,
            )
        return r.json()["id"]

    def delete_assets(self, ids):
        # force=False -> goes to Immich's trash, can be restored there.
        self._req("DELETE", "/assets", json={"ids": ids, "force": False})


client = Immich(config.IMMICH_URL, config.IMMICH_API_KEY)
