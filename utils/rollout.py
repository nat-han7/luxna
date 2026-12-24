"""One-off storage transition, gated by the exact production commit and maintenance flag."""

import hashlib
import json
import os
import traceback
from urllib.parse import urlsplit

import httpx

KEY = "private_storage_rollout"


def required(condition):
    if not condition:
        raise RuntimeError("Rollout precondition not met")


def inventory(bucket):
    files = bucket.list(options={"limit": 1000})
    required(all(row.get("id") and row.get("metadata") for row in files))
    return {f["name"]: (f["id"], f["updated_at"], f["metadata"]["size"]) for f in files}


def migrate(db, name, plan, log):
    storage = db.storage
    required(name == plan["bucket"])
    target = plan["backup"]
    required(target != name and target.startswith("private-archive-"))
    source = storage.from_(name)
    original = inventory(source)
    required(
        len(original) == plan["count"]
        and sum(f[2] for f in original.values()) == plan["bytes"]
    )
    source_info = storage.get_bucket(name)
    required(
        source_info.name == name
        and not source_info.allowed_mime_types
        and not source_info.file_size_limit
    )
    log.info("Rollout source verified")
    if target not in {b.id for b in storage.list_buckets()}:
        storage.create_bucket(target, options={"public": False})
    required(not storage.get_bucket(target).public)
    archive = storage.from_(target)
    existing = inventory(archive)
    digests = {}
    for path in original:
        data = source.download(path)
        required(len(data) == original[path][2])
        if path not in existing:
            archive.upload(path, data, {"content-type": "application/octet-stream"})
        digests[path] = hashlib.sha256(data).digest()
        required(hashlib.sha256(archive.download(path)).digest() == digests[path])
    required(inventory(archive).keys() == original.keys())
    required(inventory(source) == original)
    log.info("Rollout backup verified")
    # Verify that this worker is talking to the migrated database.
    db.rpc("luxna_search", {"term": ""}).select("id").limit(1).execute()
    flags = (
        db.table("app_settings")
        .select("key,value")
        .in_("key", ["maintenance_mode", KEY])
        .execute()
        .data
    )
    flags = {r["key"]: r["value"] for r in flags}
    required(flags.get("maintenance_mode") == "true" and json.loads(flags[KEY]) == plan)
    if source_info.public:
        storage.update_bucket(name, {"public": False})
    required(not storage.get_bucket(name).public)
    log.info("Rollout storage private")
    with httpx.Client(timeout=12) as http:
        for path, digest in digests.items():
            signed = source.create_signed_url(path, 120)["signedURL"]
            url = urlsplit(signed)
            required(
                url.scheme == "https"
                and url.netloc == urlsplit(os.environ["SUPABASE_URL"]).netloc
            )
            result = http.get(signed)
            required(
                result.status_code == 200
                and hashlib.sha256(result.content).digest() == digest
            )
    log.info("Rollout private downloads verified")
    db.table("app_settings").update({"value": "verified"}).eq("key", KEY).execute()


def run(log):
    from main import STORAGE_BUCKET, supabase

    try:
        rows = (
            supabase.table("app_settings").select("value").eq("key", KEY).execute().data
        )
        if not rows or rows[0]["value"] == "verified":
            return
        plan = json.loads(rows[0]["value"])
        required(os.environ.get("RENDER_GIT_COMMIT") == plan["commit"])
        required(os.environ.get("RENDER_SERVICE_ID") == plan["service"])
        required(
            supabase.table("app_settings")
            .select("key")
            .eq("key", "maintenance_mode")
            .eq("value", "true")
            .execute()
            .data
        )
        log.info("Rollout authorized")
        migrate(supabase, STORAGE_BUCKET, plan, log)
    except Exception as exc:  # noqa: BLE001
        # Never record customer data, storage paths, signed links or credentials.
        steps = [
            line.lineno
            for line in traceback.extract_tb(exc.__traceback__)
            if line.filename == __file__
        ]
        log.error("Rollout stopped (%s) at %s", type(exc).__name__, steps)
