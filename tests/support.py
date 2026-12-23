"""Integration suite. Only connects to a disposable local PostgREST."""

import atexit
import os
from unittest.mock import patch

from postgrest import SyncPostgrestClient
from werkzeug.security import generate_password_hash

if os.environ.get("LUXNA_TEST_DATABASE") != "disposable":
    raise RuntimeError(
        "Run the suite against a fresh local database per docs/DEPLOYMENT.md"
    )

password = generate_password_hash("test")
os.environ.update(
    PYTHON_DOTENV_DISABLED="1",
    SECRET_KEY="local-testing-only",
    SUPABASE_URL="http://127.0.0.1:55440",
    SUPABASE_SERVICE_KEY="local",
    NA_LOGIN_PASSWORD_HASH=password,
    LU_LOGIN_PASSWORD_HASH=password,
    ADMIN_PASSWORD_HASH=password,
    FLASK_ENV="development",
    VAPID_PRIVATE_KEY="",
)
with patch("supabase.create_client"):
    import main


class Storage:
    def from_(self, bucket):
        return self

    def upload(self, key, body, options):
        self.files[key] = body

    def remove(self, paths):
        for path in paths:
            self.files.pop(path, None)

    public = False

    def get_bucket(self, key):
        return self

    def create_signed_url(self, key, seconds):
        assert key in self.files
        return {"signedURL": "https://storage.invalid/signed/test"}


storage = Storage()
db = SyncPostgrestClient("http://127.0.0.1:55440", headers={"Connection": "close"})
atexit.register(db.aclose)
db.storage = storage
main.supabase = db
main.app.config.update(TESTING=True, SERVER_NAME="localhost")
main.limiter.enabled = False


def client(user="nathan", reset=True):
    if reset:
        storage.files = {}
        for table, field in [
            ("chat_messages", "id"),
            ("journal_entry", "id"),
            ("push_subscriptions", "id"),
            ("app_settings", "key"),
        ]:
            db.table(table).delete(returning="minimal").not_.is_(
                field, "null"
            ).execute()
    c = main.app.test_client()
    if user:
        with c.session_transaction() as s:
            s.update(user=user, logged_in=True, csrf="test")
        c.environ_base["HTTP_X_CSRF_TOKEN"] = "test"
    return c
