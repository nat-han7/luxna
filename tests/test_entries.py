import io
import unittest
import uuid

from PIL import Image

from tests.support import client, storage


def form(**fields):
    image = io.BytesIO()
    Image.new("RGB", (16, 16)).save(image, "PNG")
    image.seek(0)
    return (
        dict(
            request_id=str(uuid.uuid4()),
            title="Moment",
            text="Schön",
            date="2024-02-29",
            media=(image, "test.png"),
        )
        | fields
    )


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.c = client()

    def test_create(self):
        result = self.c.post("/add_entry", data=form())
        self.assertEqual(result.status_code, 201)
        entries = self.c.get("/api/entries").json["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["created_by"], "nathan")
        self.assertEqual(entries[0]["date"], "2024-02-29")
        self.assertNotIn("storage_path", entries[0])
        self.assertEqual(len(storage.files), 1)

    def test_edit_conflict_delete_and_private_photo(self):
        entry = self.c.post("/add_entry", data=form()).json["id"]
        url = f"/api/entries/{entry}/photo"
        self.assertEqual(self.c.get(url).status_code, 302)
        self.assertEqual(client(None, False).get(url).status_code, 401)
        old = list(storage.files)[0]
        self.assertEqual(
            self.c.post(f"/edit_entry/{entry}", data=form(version=1)).status_code, 200
        )
        self.assertEqual(
            self.c.post(f"/edit_entry/{entry}", data=form(version=1)).status_code, 409
        )
        self.assertIn(old, storage.files)
        self.assertEqual(
            self.c.delete(
                f"/delete_entry/{entry}", headers={"If-Match": '"1"'}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.c.delete(
                f"/delete_entry/{entry}", headers={"If-Match": '"2"'}
            ).status_code,
            200,
        )
        self.assertEqual(self.c.get(url).status_code, 404)
        self.assertIn(old, storage.files)

    def test_validation_duplicate_and_search(self):
        for fields in [
            dict(date="2026-02-31"),
            dict(text=" "),
            dict(title="x" * 201),
            dict(media=(io.BytesIO(b"bad"), "a.jpg")),
        ]:
            self.assertEqual(
                self.c.post("/add_entry", data=form(**fields)).status_code, 400
            )
        self.assertFalse(storage.files)
        fields = form(title="Hallo, (100%)")
        self.c.post("/add_entry", data=fields)
        self.c.post("/add_entry", data=form(request_id=fields["request_id"]))
        self.assertEqual(len(self.c.get("/api/entries").json["entries"]), 1)
        self.assertEqual(
            len(
                self.c.get("/api/entries", query_string={"search": ", (100%)"}).json[
                    "entries"
                ]
            ),
            1,
        )
        self.assertEqual(self.c.get("/api/entries?limit=-1").status_code, 400)
        self.assertEqual(
            len(self.c.get("/api/entries?sort=highlights").json["entries"]), 1
        )

    def test_refuse_public_bucket(self):
        storage.public = True
        try:
            self.assertEqual(self.c.post("/add_entry", data=form()).status_code, 503)
            self.assertFalse(storage.files)
        finally:
            storage.public = False

    def test_size_and_methods(self):
        response = self.c.post(
            "/add_entry",
            data=bytes(16 * 1024 * 1024 + 1),
            content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response.status_code, 413)
        result = self.c.get("/api/chat/send")
        self.assertEqual(result.status_code, 405)
        self.assertIn("POST", result.headers["Allow"])
