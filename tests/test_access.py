import time
import unittest

from tests.support import client, db, main


class AccessTest(unittest.TestCase):
    def setUp(self):
        main._maintenance = None
        self.c = client()

    def tearDown(self):
        main._maintenance = None

    def test_guest_auth_and_csrf(self):
        guest = client(None)
        self.assertEqual(guest.get("/api/entries").status_code, 401)
        target = guest.get("/gallery?id=9").location
        self.assertEqual(guest.get(target).status_code, 200)
        login = {"user": "luisa", "password": "test"}
        self.assertEqual(guest.post(target, data=login).status_code, 403)
        with guest.session_transaction() as s:
            login["csrf_token"] = s["csrf"]
        self.assertEqual(guest.post(target, data=login).location, "/gallery?id=9")
        self.assertEqual(guest.get("/logout").status_code, 405)
        self.assertEqual(guest.post("/logout", data=login).status_code, 403)
        self.assertEqual(self.c.get("/admin").status_code, 404)
        self.assertEqual(self.c.post("/admin/chat/clear").status_code, 404)

    def test_maintenance_and_admin(self):
        with self.c.session_transaction() as s:
            s["admin_until"] = time.time() + 30
        self.assertEqual(self.c.get("/admin").status_code, 200)
        self.assertEqual(
            self.c.post(
                "/admin/maintenance/toggle", data={"enabled": "on"}
            ).status_code,
            302,
        )
        guest = client("luisa", False)
        self.assertEqual(guest.get("/api/entries").status_code, 503)
        self.assertTrue(guest.get("/api/entries").is_json)
        self.assertEqual(self.c.post("/admin/push/clear").status_code, 403)
        db.table("push_subscriptions").insert(
            {"user": "luisa", "endpoint": "local", "subscription_data": {}}
        ).execute()
        self.assertEqual(
            self.c.post("/admin/push/clear", data={"confirmation": "test"}).status_code,
            302,
        )
        self.assertFalse(db.table("push_subscriptions").select("id").execute().data)
        with self.c.session_transaction() as s:
            s["admin_until"] = 0
        self.assertEqual(self.c.get("/admin").status_code, 404)
