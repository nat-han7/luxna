import io
import unittest
from unittest.mock import patch

from PIL import Image

from tests.support import client, storage, db


def form(**fields):
    image = io.BytesIO()
    Image.new("RGB", (16, 16)).save(image, "PNG")
    image.seek(0)
    return dict(title="Moment", text="Schön", date="2024-02-29", media=(image, "test.png")) | fields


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
