import base64
import os
import unittest
import uuid
from unittest.mock import patch

from requests import Response

from tests.support import client, db, main
from utils import delivery


def sub(host):
    return {
        "endpoint": f"https://{host}/a",
        "keys": {
            "auth": base64.urlsafe_b64encode(bytes(16)).decode(),
            "p256dh": base64.urlsafe_b64encode(bytes([4]) * 65).decode(),
        },
    }


@patch.dict(os.environ, VAPID_PRIVATE_KEY="local", VAPID_MAILTO="qa@example.invalid")
@patch.object(main, "VAPID_PUBLIC_KEY", "local")
class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.sender = client()
        self.c = client("luisa", False)

    def subscribe(self, host, c=None):
        self.assertEqual(
            (c or self.c)
            .post("/api/subscribe", json={"subscription": sub(host)})
            .status_code,
            200,
        )

    def test_outbox_per_device(self):
        other = client("luisa", False)
        self.subscribe("web.push.apple.com")
        self.subscribe("fcm.googleapis.com", other)
        payload = dict(request_id=str(uuid.uuid4()), message="privat")
        for _ in range(2):
            self.assertEqual(
                self.sender.post("/api/chat/send", json=payload).status_code, 200
            )
        self.assertEqual(len(db.table("push_jobs").select("id").execute().data), 2)
        jobs = [db.rpc("luxna_claim_push", {}).execute().data[0] for _ in range(2)]
        self.assertFalse(db.rpc("luxna_claim_push", {}).execute().data)
        with patch.object(delivery, "webpush") as web:
            for j in jobs:
                delivery.deliver(db, j, main.app.logger)
            self.assertEqual(
                {call.kwargs["vapid_claims"]["aud"] for call in web.call_args_list},
                {"https://web.push.apple.com", "https://fcm.googleapis.com"},
            )
            self.assertNotIn("privat", web.call_args.kwargs["data"])
            self.assertGreater(web.call_args.kwargs["ttl"], 0)
        self.assertFalse(db.table("push_jobs").select("*").execute().data)
        self.assertEqual(other.post("/logout").status_code, 302)
        self.assertEqual(
            len(db.table("push_subscriptions").select("id").execute().data), 1
        )

    def test_permanent_and_temporary_failures(self):
        self.assertEqual(self.c.post("/api/push/test").status_code, 400)
        for status in (404, 410, 429, 503):
            self.subscribe("web.push.apple.com")
            self.assertEqual(self.c.post("/api/push/test").status_code, 202)
            j = db.rpc("luxna_claim_push", {}).execute().data[0]
            r = Response()
            r.status_code = status
            with patch.object(
                delivery,
                "webpush",
                side_effect=delivery.WebPushException("local", response=r),
            ):
                delivery.deliver(db, j, main.app.logger)
            self.assertEqual(
                bool(db.table("push_subscriptions").select("id").execute().data),
                status in (429, 503),
            )
            self.assertFalse(db.rpc("luxna_claim_push", {}).execute().data)
            self.c.post("/api/unsubscribe")
