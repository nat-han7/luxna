"""Small, opportunistic worker backed by the Postgres outbox."""

import base64
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush

from utils import media


def valid_subscription(data):
    if not isinstance(data, dict):
        return False
    try:
        url = data["endpoint"]
        if not isinstance(url, str) or len(url) > 4096 or not url.isascii():
            return False
        parts = urlsplit(url)
        host = parts.hostname
        if not (
            host
            and parts.scheme == "https"
            and parts.netloc == host
            and parts.path.startswith("/")
            and not parts.fragment
            and not any(ch.isspace() for ch in url)
        ):
            return False
        if host not in {
            "fcm.googleapis.com",
            "updates.push.services.mozilla.com",
            "web.push.apple.com",
        } and not host.endswith(
            (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")
        ):
            return False
        for key, size in (("auth", 16), ("p256dh", 65)):
            raw = data["keys"][key]
            if not isinstance(raw, str) or len(raw) > 100:
                return False
            decoded = base64.b64decode(
                raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True
            )
            if len(decoded) != size or (key == "p256dh" and decoded[0] != 4):
                return False
        return True
    except (ValueError, TypeError, KeyError):
        return False


def config():
    key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    mail = (
        os.environ.get("VAPID_MAILTO", "")
        .strip()
        .strip('"')
        .strip("'")
        .removeprefix("mailto:")
    )
    return key, mail


def deliver(db, job, logger):
    """Update only the current lease. Never log device URLs, keys or content."""

    def leased(query):
        return query.eq("id", job["id"]).eq("lease", job["lease"])

    def finish():
        leased(db.table("push_jobs").delete()).execute()

    rows = (
        db.table("push_subscriptions")
        .select("endpoint,subscription_data")
        .eq("user", job["recipient"])
        .eq("id", job["subscription_id"])
        .execute()
        .data
    )
    if not rows:
        finish()
        return
    sub = rows[0]["subscription_data"]
    if not valid_subscription(sub) or sub["endpoint"] != rows[0]["endpoint"]:
        logger.warning("Skipped invalid subscription")
        finish()
        return
    kind = job["kind"]
    text = {
        "message": "Du hast eine neue Nachricht.",
        "entry": "Ein neuer Moment wartet auf dich.",
        "reminder": "Du hast eine Erinnerung.",
        "test": "Test-Benachrichtigung empfangen.",
    }[kind]
    target = (
        f"/gallery?id={job['entry_id']}"
        if job["entry_id"]
        else "/chat"
        if kind == "message"
        else "/"
    )
    payload = dict(
        title="Luxna", body=text, url=target, isTest=kind == "test", tag=job["id"]
    )
    key, mail = config()
    remaining = int(
        (
            datetime.fromisoformat(job["expires_at"]) - datetime.now(timezone.utc)
        ).total_seconds()
    )
    if remaining <= 0:
        finish()
        return
    try:
        webpush(
            subscription_info=sub,
            data=json.dumps(payload),
            vapid_private_key=key,
            vapid_claims={
                "sub": f"mailto:{mail}",
                "aud": "https://" + urlsplit(sub["endpoint"]).netloc,
            },
            ttl=min(remaining, 300 if kind == "test" else 3600),
            timeout=8,
        )
    except WebPushException as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status in (404, 410):
            # The FK removes queued jobs for a permanently expired binding.
            (
                db.table("push_subscriptions")
                .delete()
                .eq("id", job["subscription_id"])
                .eq("user", job["recipient"])
                .eq("endpoint", sub["endpoint"])
                .execute()
            )
            return
        logger.warning("Push service failure, status %s", status)
        if status and status < 500 and status not in (408, 429):
            finish()
            return
    except Exception as exc:
        logger.warning("Push unavailable (%s)", type(exc).__name__)
    else:
        finish()
        return
    if job["attempts"] >= 5:
        logger.warning("Push retry limit reached")
        finish()
        return
    retry_at = datetime.now(timezone.utc) + timedelta(
        seconds=30 * 2 ** (job["attempts"] - 1)
    )
    leased(
        db.table("push_jobs").update(
            {"available_at": retry_at.isoformat(), "lease": None}
        )
    ).execute()


_lock = threading.Lock()
_wake = threading.Event()
_last_cleanup = 0


def schedule(db, bucket, logger):
    # At most one drain per web process. A subsequent heartbeat resumes interrupted work.
    _wake.set()
    if not _lock.acquire(blocking=False):
        return

    def drain():
        global _last_cleanup
        try:
            _wake.clear()
            if all(config()):
                for _ in range(20):
                    jobs = db.rpc("luxna_claim_push", {}).execute().data
                    if not jobs:
                        break
                    deliver(db, jobs[0], logger)
            if time.monotonic() - _last_cleanup > 600:
                _last_cleanup = time.monotonic()
                media.collect(db, bucket, logger)
        except Exception as exc:
            logger.warning("Background work deferred (%s)", type(exc).__name__)
        finally:
            _lock.release()
            if _wake.is_set():
                schedule(db, bucket, logger)

    try:
        threading.Thread(target=drain, daemon=True).start()
    except RuntimeError:
        _lock.release()
        logger.warning("Background start deferred")
