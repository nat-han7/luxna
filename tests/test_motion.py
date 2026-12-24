"""Small, silent camera stand-ins. No user media or remote services."""

import io
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image

from tests.support import client, db, storage
from tests.test_entries import form


def sample(seconds=1, hevc=False):
    with TemporaryDirectory() as folder:
        target = Path(folder) / ("sample.mov" if hevc else "sample.mp4")
        codec = (
            [
                "-c:v",
                "libx265",
                "-x265-params",
                "pools=1:log-level=error",
                "-tag:v",
                "hvc1",
            ]
            if hevc
            else ["-c:v", "libx264"]
        )
        subprocess.run(
            [
                get_ffmpeg_exe(),
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=s=160x96:r=24:d={seconds}",
                *codec,
                "-threads",
                "1",
                "-metadata",
                "title=private-test-marker",
                target,
            ],
            check=True,
        )
        return target.read_bytes()


class LivePhotos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mov = sample(hevc=True)

    def setUp(self):
        self.c = client()
        db.table("media_cleanup").delete().not_.is_("path", "null").execute()

    def staged(self):
        return {
            r["path"] for r in db.table("media_cleanup").select("path").execute().data
        }

    def movie(self):
        return (io.BytesIO(self.mov), "IMG_0123.MOV")

    def test_mov_only(self):
        response = self.c.post("/add_entry", data=form(media=self.movie()))
        self.assertEqual(response.status_code, 201)
        entry = self.c.get("/api/entries?search=Moment").json["entries"][0]
        self.assertNotIn("motion_path", entry)
        self.assertEqual(self.c.get(entry["motion_url"]).status_code, 302)
        self.assertEqual(client(None, False).get(entry["motion_url"]).status_code, 401)
        self.assertFalse(self.staged())
        for path, body in storage.files.items():
            if path.endswith(".mp4"):
                self.assertIn(b"avc1", body)
                self.assertNotIn(b"private-test-marker", body)
            else:
                self.assertEqual(Image.open(io.BytesIO(body)).size, (160, 96))
        self.assertEqual(len(storage.files), 2)
        self.assertEqual(
            self.c.delete(
                f"/delete_entry/{entry['id']}", headers={"If-Match": "1"}
            ).status_code,
            200,
        )
        self.assertEqual(self.staged(), set(storage.files))
        self.assertEqual(self.c.get(entry["motion_url"]).status_code, 404)

    def test_pair_edit_and_remove(self):
        data = form()
        data["media"] = [self.movie(), data["media"]]
        key = self.c.post("/add_entry", data=data).json["id"]
        jpg = next(p for p in storage.files if p.endswith(".jpg"))
        self.assertEqual(Image.open(io.BytesIO(storage.files[jpg])).size, (16, 16))
        edit = form(version=1)
        edit.pop("media")
        url = f"/edit_entry/{key}"
        self.assertEqual(self.c.post(url, data=edit).status_code, 200)
        self.assertTrue(self.c.get(f"/api/entries/{key}").json["entry"]["motion_url"])
        self.assertFalse(self.staged())
        self.assertEqual(
            self.c.post(url, data=dict(edit, version=2, remove_motion="1")).status_code,
            200,
        )
        self.assertEqual(self.staged(), set(storage.files) - {jpg})
        self.assertEqual(self.c.get(f"/api/entries/{key}/motion").status_code, 404)
        self.assertEqual(self.c.get(f"/api/entries/{key}/photo").status_code, 302)

    def test_replace_with_photo(self):
        entry = self.c.post(
            "/add_entry", data=form(media=(io.BytesIO(sample()), "clip.mp4"))
        ).json["id"]
        before = set(storage.files)
        self.assertEqual(
            self.c.post(f"/edit_entry/{entry}", data=form(version=1)).status_code, 200
        )
        self.assertEqual(self.staged(), before)
        self.assertIsNone(
            self.c.get("/api/entries?sort=highlights").json["entries"][0]["motion_url"]
        )

    def test_invalid_or_too_long(self):
        for files in (
            [self.movie(), self.movie()],
            (io.BytesIO(b"bad"), "bad.mov"),
            (io.BytesIO(sample(7)), "long.mp4"),
        ):
            response = self.c.post("/add_entry", data=form(media=files))
            self.assertEqual(response.status_code, 400)
        self.assertIn("6 Sekunden", response.json["error"])
        self.assertFalse(storage.files)
        self.assertFalse(self.staged())

    def test_partial_upload(self):
        upload = storage.upload

        def fail_second(key, body, options):
            if key.endswith(".mp4"):
                raise TimeoutError
            return upload(key, body, options)

        with patch.object(storage, "upload", side_effect=fail_second):
            result = self.c.post("/add_entry", data=form(media=self.movie()))
            self.assertGreaterEqual(result.status_code, 500)
        self.assertFalse(self.c.get("/api/entries").json["entries"])
        self.assertEqual(len(self.staged()), 2)
        self.assertTrue(set(storage.files) < self.staged())
