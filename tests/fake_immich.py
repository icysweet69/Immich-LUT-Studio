"""A small in-memory stand-in for the Immich API client (tests only)."""
import os
import shutil
import uuid

from app.immich import OUTPUT_DEVICE_ID


class FakeImmich:
    def __init__(self, folder):
        self.folder = folder
        self.albums = {}        # name -> id
        self.members = {}       # album id -> [asset ids]
        self.assets = {}        # id -> asset dict (+ "_path")
        self.uploaded = {}      # id -> path of the uploaded file
        self.trash = []

    def add_photo(self, path, album, name=None, date="2026-12-01T10:00:00", type_="IMAGE"):
        aid = str(uuid.uuid4())
        self.assets[aid] = {"id": aid, "type": type_, "originalFileName": name or os.path.basename(path),
                            "localDateTime": date, "fileCreatedAt": date + "Z", "_path": path}
        self.add_to_album(self.ensure_album(album), [aid])
        return aid

    # ---- the methods LUT Studio uses ----
    def ping(self):
        return {"email": "owner@example.com"}

    def find_album(self, name):
        return self.albums.get(name)

    def ensure_album(self, name):
        if name not in self.albums:
            self.albums[name] = str(uuid.uuid4())
            self.members[self.albums[name]] = []
        return self.albums[name]

    def album_assets(self, album_id):
        return [{k: v for k, v in self.assets[a].items() if k != "_path"} for a in self.members[album_id]]

    def add_to_album(self, album_id, ids):
        for i in ids:
            if i not in self.members[album_id]:
                self.members[album_id].append(i)

    def remove_from_album(self, album_id, ids):
        self.members[album_id] = [i for i in self.members[album_id] if i not in ids]

    def asset(self, asset_id):
        return {k: v for k, v in self.assets[asset_id].items() if k != "_path"}

    def download_original(self, asset_id, dest):
        shutil.copy(self.assets[asset_id]["_path"], dest)

    def thumbnail(self, asset_id, size="thumbnail"):
        return open(self.assets[asset_id]["_path"], "rb").read(), "image/jpeg"

    def upload(self, path, filename, created_at, mime="image/jpeg"):
        aid = str(uuid.uuid4())
        keep = os.path.join(self.folder, aid + "_" + filename)
        shutil.copy(path, keep)
        self.assets[aid] = {"id": aid, "type": "IMAGE", "originalFileName": filename,
                            "deviceId": OUTPUT_DEVICE_ID, "fileCreatedAt": created_at, "_path": keep}
        self.uploaded[aid] = keep
        return aid

    def delete_assets(self, ids):
        for i in ids:
            self.trash.append(i)
            for m in self.members.values():
                if i in m:
                    m.remove(i)


def install(folder):
    """Replace the Immich client everywhere in the app with a FakeImmich."""
    from app import immich, main, video, worker
    fake = FakeImmich(folder)
    for mod in (immich, main, video, worker):
        mod.client = fake
    return fake
