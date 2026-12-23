import unittest
import uuid

from tests.support import client, db
from tests.test_entries import form


class ChatTest(unittest.TestCase):
    def setUp(self):
        self.c = client()

    def test_paging_and_explicit_read(self):
        db.table("chat_messages").insert(
            [
                {"sender": "luisa", "recipient": "nathan", "message": str(i)}
                for i in range(1001)
            ]
        ).execute()
        rows = self.c.get("/api/chat/messages").json["messages"]
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[-1]["message"], "1000")
        self.assertEqual(
            self.c.get("/api/chat/unread_count").json["unread_count"], 1001
        )
        older = self.c.get("/api/chat/messages?before=" + str(rows[0]["id"])).json
        self.assertEqual(older["messages"][-1]["message"], "950")
        after = self.c.get("/api/chat/messages?after=" + str(rows[-2]["id"])).json
        self.assertEqual([m["id"] for m in after["messages"]], [rows[-1]["id"]])
        ids = [rows[-1]["id"]]
        for c in [client("luisa", False), self.c, self.c]:
            self.assertEqual(
                c.post("/api/chat/read", json={"ids": ids}).status_code, 200
            )
        self.assertEqual(
            self.c.get("/api/chat/unread_count").json["unread_count"], 1000
        )

    def test_reminder_is_idempotent_and_link_can_disappear(self):
        item = self.c.post("/add_entry", data=form()).json["id"]
        payload = {"request_id": str(uuid.uuid4())}
        for _ in range(2):
            self.assertEqual(
                self.c.post(f"/api/remind/{item}", json=payload).status_code, 200
            )
        self.assertEqual(len(self.c.get("/api/chat/messages").json["messages"]), 1)
        self.c.delete(f"/delete_entry/{item}", headers={"If-Match": '"1"'})
        self.assertIsNone(
            self.c.get("/api/chat/messages").json["messages"][0]["entry_id"]
        )
        self.assertEqual(
            self.c.post("/api/chat/send", json={"message": 42}).status_code, 400
        )
