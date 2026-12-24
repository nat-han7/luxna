"""Private photo and clip storage. Never delete an original in a request handler."""

import base64
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import BadRequest, ServiceUnavailable

from utils import motion


def photo_bytes(stream):
    try:
        with Image.open(
            stream, formats=["PNG", "JPEG", "GIF", "HEIF", "WEBP"]
        ) as source:
            if source.width * source.height > 25_000_000:
                raise BadRequest("Das Foto darf höchstens 25 Megapixel haben.")
            if getattr(source, "is_animated", False) and source.format != "HEIF":
                raise BadRequest("Bitte wähle ein einzelnes Foto ohne Animation.")
            image = ImageOps.exif_transpose(source)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")
            image.thumbnail((4096, 4096))
            jpeg = BytesIO()
            image.save(jpeg, "JPEG", quality=85)
            image.thumbnail((20, 20))
            tiny = BytesIO()
            image.save(tiny, "JPEG", quality=20)
    except (
        OSError,
        ValueError,
        Image.DecompressionBombError,
        UnidentifiedImageError,
    ) as exc:
        raise BadRequest(
            "Dieses Foto ist beschädigt, zu groß oder hat ein unbekanntes Format."
        ) from exc

    return jpeg.getvalue(), base64.b64encode(tiny.getvalue()).decode()


def upload(db, bucket, files):
    photos, movies = [], []
    for file in files:
        is_video = file.mimetype.startswith("video/") or file.filename.lower().endswith(
            (".mov", ".mp4", ".m4v")
        )
        (movies if is_video else photos).append(file)
    if len(photos) > 1 or len(movies) > 1:
        raise BadRequest("Bitte wähle höchstens ein Foto und einen Live-Clip.")

    clip, poster = motion.prepare(movies[0], not photos) if movies else (None, None)
    jpeg, tiny = photo_bytes(photos[0].stream if photos else poster)
    if db.storage.get_bucket(bucket).public:
        raise ServiceUnavailable()
    path = f"{uuid.uuid4().hex}.jpg"
    motion_path = f"{uuid.uuid4().hex}.mp4" if clip else None
    # Stage both before the first upload. Failed writes leave no partial entry.
    objects = [(path, jpeg, "image/jpeg")]
    if clip:
        objects.append((motion_path, clip, "video/mp4"))
    db.table("media_cleanup").insert([{"path": key} for key, _, _ in objects]).execute()
    for key, body, mime in objects:
        db.storage.from_(bucket).upload(key, body, {"content-type": mime})
    return dict(
        storage_path=path,
        motion_path=motion_path,
        image_url=None,
        img_placeholder_str="data:image/jpeg;base64," + tiny,
    )


def collect(db, bucket, logger):
    now = datetime.now(timezone.utc)
    rows = (
        db.table("media_cleanup")
        .select("path")
        .lte("available_at", now.isoformat())
        .order("available_at")
        .limit(5)
        .execute()
        .data
    )
    for row in rows:
        path = row["path"]
        if (
            db.table("journal_entry")
            .select("id")
            .eq("motion_path" if path.endswith(".mp4") else "storage_path", path)
            .limit(1)
            .execute()
            .data
        ):
            continue
        try:
            db.storage.from_(bucket).remove([path])
        except Exception:
            logger.warning("Media cleanup deferred")
            db.table("media_cleanup").update(
                {"available_at": (now + timedelta(hours=1)).isoformat()}
            ).eq("path", path).execute()
        else:
            db.table("media_cleanup").delete().eq("path", path).execute()
