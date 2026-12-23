import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch

from tests.support import client, db, main, storage
from tests.test_delivery import sub
from tests.test_entries import form
from utils import delivery, media


class Recovery(unittest.TestCase):
    def setUp(self):
        main._maintenance = None
        self.c = client()
        db.table("media_cleanup").delete().not_.is_("path", "null").execute()

    def test_two_writers(self):
        item = self.c.post("/add_entry", data=form()).json["id"]

        def write(user):
            c = client(user, False)
            return c.post(
                f"/edit_entry/{item}", data=form(version=1, title=user)
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(write, ["nathan", "luisa"])), [200, 409])
        self.assertEqual(self.c.get(f"/api/entries/{item}").json["entry"]["version"], 2)

    def test_image_cleanup_survives_write_failure(self):
        item = self.c.post("/add_entry", data=form()).json["id"]
        original = next(iter(storage.files))
        storage.files["untracked.jpg"] = b"preserve"
        with patch.object(main, "insert_once", side_effect=TimeoutError):
            failed = self.c.post("/add_entry", data=form())
            self.assertGreaterEqual(failed.status_code, 500)
        self.assertEqual(len(storage.files), 3)
        media.collect(db, "images", main.app.logger)
        self.assertEqual(len(storage.files), 3)
        db.table("media_cleanup").update(
            {"available_at": "2020-01-01T00:00:00Z"}
        ).not_.is_("path", "null").execute()
        media.collect(db, "images", main.app.logger)
        self.assertEqual(set(storage.files), {original, "untracked.jpg"})
        self.assertEqual(self.c.get(f"/api/entries/{item}/photo").status_code, 302)

    def test_offline_db_does_not_fake_success(self):
        with patch.object(db, "table", side_effect=ConnectionError):
            self.assertEqual(self.c.get("/ping").status_code, 200)
            result = self.c.get("/api/chat/unread_count")
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("unread_count", result.json)

    def test_recover_worker_lease(self):
        subscription = sub("web.push.apple.com")
        db.table("push_subscriptions").insert(
            {
                "user": "luisa",
                "endpoint": subscription["endpoint"],
                "subscription_data": subscription,
            }
        ).execute()
        payload = dict(request_id=str(uuid.uuid4()), message="Hallo")
        self.c.post("/api/chat/send", json=payload)

        def claim(_):
            return db.rpc("luxna_claim_push", {}).execute().data

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(claim, range(2))
        self.assertEqual(len(first) + len(second), 1)
        job = (first + second)[0]
        self.assertEqual(job["attempts"], 1)
        db.table("push_jobs").update(
            {"available_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", job["id"]).execute()
        resumed = claim(1)[0]
        self.assertEqual(resumed["attempts"], 2)
        self.assertNotEqual(job["lease"], resumed["lease"])
        with patch.object(delivery, "webpush", side_effect=TimeoutError):
            delivery.deliver(db, resumed, main.app.logger)
        self.assertFalse(claim(1))
        self.assertIsNone(
            db.table("push_jobs").select("lease").execute().data[0]["lease"]
        )

    def test_hidden_tab_does_not_clear_other_device(self):
        self.c.post("/api/presence/ping")
        self.c.post("/api/presence/offline")
        other = client("luisa", False)
        self.assertTrue(other.post("/api/presence/ping").json["partner_online"])
