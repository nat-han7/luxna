import hashlib
import os
import re
import secrets
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

import pi_heif
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from httpx import TransportError
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash

from supabase import Client, create_client
from utils import delivery, media
from utils.time_helpers import time_ago

# Schlüsselwörter, die auf besonders emotionale/bedeutsame Einträge hindeuten
EMOTIONAL_KEYWORDS = [
    "liebe",
    "geliebt",
    "immer",
    "für immer",
    "glücklich",
    "glück",
    "das erste mal",
    "premiere",
    "meilenstein",
    "jahrestag",
    "verlobt",
    "heirat",
    "vermisse",
    "vermisst",
    "wunderschön",
    "unglaublich",
    "perfekt",
    "magisch",
    "besonders",
    "unvergesslich",
    "danke",
    "dankbar",
    "stolz",
    "geschafft",
    "endlich",
]

EMOJI_PATTERN = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

# Loads a local ".env" file if present
load_dotenv()

# Register HEIF opener with Pillow to support HEIC files natively
pi_heif.register_heif_opener()

app = Flask(__name__)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=90)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Cookie darf nur über HTTPS übertragen werden (Render nutzt immer HTTPS).
# Lokal mit "flask run" ohne HTTPS ggf. auf False setzen, sonst funktioniert Login nicht.
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("FLASK_ENV") != "development"

# ---------------------------------------------------------------------------
# Secrets & config
# ---------------------------------------------------------------------------
app.secret_key = os.environ["SECRET_KEY"]
# Wichtig: Diese Variablen enthalten jetzt gehashte Passwörter (werkzeug
# generate_password_hash), keine Klartext-Passwörter mehr! Siehe
# generate_password_hash.py, um die Hashes zu erzeugen und in Render/​.env
# einzutragen.
NA_LOGIN_PASSWORD_HASH = os.environ["NA_LOGIN_PASSWORD_HASH"]
LU_LOGIN_PASSWORD_HASH = os.environ["LU_LOGIN_PASSWORD_HASH"]
# Separates Admin-Passwort fürs /admin-Panel. Nur zusammen mit user="nathan"
# gültig - siehe admin_login(). Genau wie die anderen: Hash, kein Klartext.
ADMIN_PASSWORD_HASH = os.environ["ADMIN_PASSWORD_HASH"]
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MiB request limit
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()

# ---------------------------------------------------------------------------
# Supabase client (Now used for BOTH Database and Storage!)
# ---------------------------------------------------------------------------
supabase: Client = create_client(
    os.environ["SUPABASE_URL"],
    os.environ["SUPABASE_SERVICE_KEY"],
)
STORAGE_BUCKET = os.environ.get("SUPABASE_BUCKET", "images")

# ---------------------------------------------------------------------------
# Rate limiting (v.a. gegen Brute-Force auf /login)
# ---------------------------------------------------------------------------
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],  # nur dort limitieren, wo explizit @limiter.limit(...) steht
    storage_uri="memory://",  # Process-local. Keep the single-worker deployment until a shared store is configured.
)


def member(view):
    @wraps(view)
    def checked(*args, **kwargs):
        if not is_logged_in() or session.get("user") not in ("nathan", "luisa"):
            abort(401)
        return view(*args, **kwargs)

    return checked


def is_logged_in():
    return session.get("logged_in", False)


def is_admin():
    return (
        is_logged_in()
        and session.get("user") == "nathan"
        and session.get("admin_until", 0) > time.time()
    )


def admin_required(view):
    @wraps(view)
    def checked(*args, **kwargs):
        if not is_admin():
            abort(404)
        return view(*args, **kwargs)

    return checked


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token
app.config["SESSION_REFRESH_EACH_REQUEST"] = False
DEFAULT_MAINTENANCE_MESSAGE = "Wir sind gerade kurz mit Wartungsarbeiten beschäftigt. Schau gleich nochmal vorbei! 💕"
_maintenance = None


def get_maintenance_state(fresh=False):
    global _maintenance
    if not fresh and _maintenance and _maintenance[0] > time.monotonic():
        return _maintenance[1]
    try:
        rows = (
            supabase.table("app_settings")
            .select("key,value")
            .in_("key", ["maintenance_mode", "maintenance_message"])
            .execute()
            .data
        )
    except Exception:
        app.logger.error("Maintenance state unavailable")
        abort(503)
    values = {r["key"]: r["value"] for r in rows}
    state = (
        values.get("maintenance_mode") == "true",
        values.get("maintenance_message") or DEFAULT_MAINTENANCE_MESSAGE,
    )
    _maintenance = (time.monotonic() + 5, state)
    return state


@app.before_request
def guard():
    if (
        request.endpoint in ("add_entry", "edit_entry")
        and request.mimetype == "multipart/form-data"
    ):
        request.max_content_length = 32 * 1024 * 1024
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        token = request.headers.get("X-CSRF-Token") or request.form.get(
            "csrf_token", ""
        )
        if not session.get("csrf") or not secrets.compare_digest(
            token.encode(), session["csrf"].encode()
        ):
            abort(403)
    if (
        not request.endpoint
        or request.endpoint in ("static", "ping", "serve_sw", "logout")
        or request.path.startswith("/admin")
        or is_admin()
    ):
        return
    enabled, message = get_maintenance_state()
    if enabled:
        if is_api():
            return jsonify(error="Wartungsarbeiten", detail=message), 503
        return render_template("maintenance.html", message=message), 503


def is_api():
    return request.path.startswith(
        ("/api/", "/add_entry", "/edit_entry/", "/delete_entry/")
    )


@app.after_request
def protect_private_data(response):
    if request.endpoint not in ("static", "ping"):
        response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def begin_session(user, admin=False):
    device = session.get("device")
    previous = session.get("user")
    if device and previous and previous != user:
        supabase.table("push_subscriptions").delete().eq("id", device).eq(
            "user", previous
        ).execute()
    session.clear()
    session.update(user=user, logged_in=True)
    if device and previous == user:
        session["device"] = device
    session.permanent = True
    if admin:
        session["admin_until"] = time.time() + 900


def login_target():
    if request.args.get("next") == "chat":
        return url_for("chat")
    if request.args.get("next") == "gallery":
        return url_for("gallery", id=number("id"))
    return url_for("index")


def schedule():
    if not app.testing:
        delivery.schedule(supabase, STORAGE_BUCKET, app.logger)


@app.context_processor
def inject_push_config():
    return {"vapid_public_key": VAPID_PUBLIC_KEY, "app_zone": APP_ZONE.key}


@app.route("/sw.js")
def serve_sw():
    return app.send_static_file("js/sw.js")


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per 15 minutes", methods=["POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        user = request.form.get("user", None)

        # check_password_hash vergleicht gegen den gespeicherten Hash (PBKDF2/scrypt,
        # je nach werkzeug-Version) und ist selbst schon timing-safe. Das Klartext-
        # Passwort landet damit nie mehr im Vergleich mit einem anderen Klartext.
        valid_nathan = user == "nathan" and check_password_hash(
            NA_LOGIN_PASSWORD_HASH, password
        )
        valid_luisa = user == "luisa" and check_password_hash(
            LU_LOGIN_PASSWORD_HASH, password
        )

        if valid_nathan or valid_luisa:
            begin_session(user)
            return redirect(login_target())
        else:
            return render_template(
                "login.html", error="Ungültige Anmeldedaten. Bitte versuche es erneut."
            )
    return render_template("login.html")


@app.post("/logout")
def logout():
    user = session.get("user")
    device = session.get("device")
    session.clear()
    if user and device:
        try:
            supabase.table("push_subscriptions").delete().eq("user", user).eq(
                "id", device
            ).execute()
        except Exception:
            app.logger.warning("Device unlink failed at logout")
            flash(
                "Abgemeldet. Bitte prüfe die Push-Berechtigung in den Geräteeinstellungen."
            )
    return redirect(url_for("login"))


@app.route("/admin/login", methods=["GET", "POST"])
@limiter.limit("5 per 15 minutes", methods=["POST"])
def admin_login():
    if is_admin():
        return redirect(url_for("admin_panel"))

    if request.method == "POST":
        password = request.form.get("password", "")

        if check_password_hash(ADMIN_PASSWORD_HASH, password):
            begin_session("nathan", admin=True)
            return redirect(url_for("admin_panel"))
        else:
            return render_template("admin_login.html", error="Falsches Admin-Passwort.")
    return render_template("admin_login.html")


def get_admin_stats():
    stats = {}
    for name, table in [
        ("entries", "journal_entry"),
        ("chat_messages", "chat_messages"),
        ("push_subscriptions", "push_subscriptions"),
    ]:
        try:
            stats[name] = (
                supabase.table(table)
                .select("id", count="exact", head=True)
                .execute()
                .count
            )
        except Exception:
            stats[name] = "–"
            app.logger.warning("Admin count unavailable")
    return stats


@app.get("/admin")
@admin_required
def admin_panel():
    enabled, message = get_maintenance_state(fresh=True)
    return render_template(
        "admin.html",
        stats=get_admin_stats(),
        maintenance_enabled=enabled,
        maintenance_message=message,
    )


@app.post("/admin/maintenance/toggle")
@admin_required
def admin_maintenance_toggle():
    global _maintenance
    message = request.form.get("message", "").strip() or DEFAULT_MAINTENANCE_MESSAGE
    if len(message) > 500:
        abort(400)
    supabase.table("app_settings").upsert(
        [
            {
                "key": "maintenance_mode",
                "value": "true" if request.form.get("enabled") == "on" else "false",
            },
            {"key": "maintenance_message", "value": message},
        ]
    ).execute()
    _maintenance = None
    flash("Wartungseinstellungen gespeichert.")
    return redirect(url_for("admin_panel"))


def clear_table(table):
    if not check_password_hash(
        ADMIN_PASSWORD_HASH, request.form.get("confirmation", "")
    ):
        abort(403)
    result = (
        supabase.table(table).delete(count="exact").not_.is_("id", "null").execute()
    )
    flash(f"{result.count} Datensätze entfernt.")
    return redirect(url_for("admin_panel"))


@app.post("/admin/chat/clear")
@admin_required
@limiter.limit("5 per 15 minutes")
def admin_clear_chat():
    return clear_table("chat_messages")


@app.post("/admin/push/clear")
@admin_required
@limiter.limit("5 per 15 minutes")
def admin_clear_push():
    return clear_table("push_subscriptions")


def compute_highlight_score(entry: dict, seed_date: date) -> float:
    """
    Schneller heuristischer 'Mini-Highlight-Algorithmus'. Kein ML-Modell, keine
    externen Calls - läuft in Mikrosekunden pro Eintrag. Kombiniert Content-Signale
    (Textlänge, emotionale Sprache, Bild vorhanden) mit Datums-Signalen (On-this-day,
    Jahrestags-Nähe) und einem tagesbasierten Zufalls-Seed für Abwechslung.
    """
    text = (entry.get("text") or "").lower()
    title = (entry.get("title") or "").lower()
    combined = f"{title} {text}"
    score = 0.0

    # --- Content-Signale ---
    keyword_hits = sum(1 for kw in EMOTIONAL_KEYWORDS if kw in combined)
    score += keyword_hits * 8

    score += min(text.count("!"), 5) * 2
    emoji_count = len(EMOJI_PATTERN.findall(combined))
    score += min(emoji_count, 5) * 3

    length = len(text)
    if 150 <= length <= 1200:
        score += 10
    elif length > 1200:
        score += 5

    if entry.get("storage_path"):
        score += 12

    # --- Datums-Signale ---
    entry_date_str = entry.get("date")
    if entry_date_str:
        try:
            y, m, d = map(int, entry_date_str.split("-"))
            entry_date = date(y, m, d)

            # "Am selben Tag vor X Jahren" - klassischer On-this-day-Bonus
            if entry_date.month == seed_date.month and entry_date.day == seed_date.day:
                score += 40

            # Nähe zum gemeinsamen Jahrestag (27. April)
            if entry_date.month == 4 and entry_date.day == 27:
                score += 20
        except (ValueError, TypeError):
            pass

    # --- Seed-basierte Variation ---
    # Deterministischer Pseudo-Zufall pro Tag + Eintrag: sorgt für Abwechslung
    # ohne dass echte Zufälligkeit bei jedem Reload die Reihenfolge durcheinanderwirbelt.
    seed_str = f"{entry.get('id')}-{seed_date.isoformat()}"
    seed_hash = int(hashlib.sha256(seed_str.encode()).hexdigest(), 16)
    jitter = (seed_hash % 1000) / 1000 * 15  # 0-15 Punkte Rauschen
    score += jitter

    return score


ENTRY_COLUMNS = (
    "id,title,text,date,storage_path,motion_path,img_placeholder_str,created_by,version"
)
APP_ZONE = ZoneInfo(os.getenv("APP_TIMEZONE", "Europe/Berlin"))


def number(name, default=None, maximum=2**63 - 1):
    raw = request.args.get(name)
    if raw is None:
        return default
    if (
        not raw.isascii()
        or not raw.isdigit()
        or len(raw) > 19
        or not 1 <= int(raw) <= maximum
    ):
        abort(400)
    return int(raw)


def display_entry(entry):
    path = entry.pop("storage_path", None)
    entry["motion_url"] = (
        url_for("motion", entry_id=entry["id"], v=entry["version"])
        if entry.pop("motion_path", None)
        else None
    )
    entry["image_url"] = (
        url_for("photo", entry_id=entry["id"], v=entry["version"]) if path else None
    )
    entry["time_ago"] = time_ago(entry["date"], today=datetime.now(APP_ZONE).date())
    return entry


def entry_by_id(entry_id, columns=ENTRY_COLUMNS):
    rows = (
        supabase.table("journal_entry")
        .select(columns)
        .eq("id", entry_id)
        .execute()
        .data
    )
    if not rows:
        abort(404)
    return rows[0]


@app.get("/api/entries/<int:entry_id>")
@member
def entry_detail(entry_id):
    return jsonify(entry=display_entry(entry_by_id(entry_id)))


@app.get("/api/entries/<int:entry_id>/photo")
@member
def photo(entry_id):
    return signed_media(entry_id, "storage_path")


@app.get("/api/entries/<int:entry_id>/motion")
@member
def motion(entry_id):
    return signed_media(entry_id, "motion_path")


def signed_media(entry_id, column):
    path = entry_by_id(entry_id, column)[column]
    if not path:
        abort(404)
    signed = supabase.storage.from_(STORAGE_BUCKET).create_signed_url(path, 120)
    if not signed.get("signedURL"):
        abort(503)
    return redirect(signed["signedURL"])


@app.get("/api/entries")
@member
def get_entries():
    sort = request.args.get("sort", "newest")
    limit = number("limit", 3 if sort == "highlights" else 30, 100)
    page = number("page", 1, 100000)
    term = request.args.get("search", "").strip()
    if sort not in ("newest", "oldest", "highlights") or len(term) > 150:
        abort(400)
    if sort == "highlights":
        # Score all pages in stable order, retaining only the top k.
        seed = datetime.now(APP_ZONE).date()
        top = []
        previous = None
        while True:
            q = (
                supabase.table("journal_entry")
                .select(ENTRY_COLUMNS)
                .order("id")
                .limit(100)
            )
            if previous is not None:
                q = q.gt("id", previous)
            rows = q.execute().data
            top = sorted(
                top + rows, key=lambda e: compute_highlight_score(e, seed), reverse=True
            )[:limit]
            if len(rows) < 100:
                break
            previous = rows[-1]["id"]
        return jsonify(entries=list(map(display_entry, top)), more=False)
    desc = sort == "newest"
    start = (page - 1) * limit
    rows = (
        supabase.rpc("luxna_search", {"term": term})
        .select(ENTRY_COLUMNS)
        .order("date", desc=desc)
        .order("id", desc=desc)
        .range(start, start + limit)
        .execute()
        .data
    )
    return jsonify(
        entries=list(map(display_entry, rows[:limit])), more=len(rows) > limit
    )


@app.route("/")
def index():
    if not is_logged_in():
        return redirect(url_for("login"))
    return render_template("index.html")


@app.route("/gallery")
def gallery():
    if not is_logged_in():
        return redirect(url_for("login", next="gallery", id=number("id")))
    return render_template("gallery.html")


@app.route("/chat")
def chat():
    if not is_logged_in():
        return redirect(url_for("login", next="chat"))

    return render_template(
        "chat.html",
        chat_partner=get_other_user(session.get("user")),
    )


def get_other_user(username):
    if username == "nathan":
        return "luisa"
    if username == "luisa":
        return "nathan"
    return None


# ---------------------------------------------------------------------------
# Online-Status ("Presence") - kein echtes Websocket-Setup, sondern ein
# leichtgewichtiges Polling: das Frontend "pingt" alle ~20s, wir speichern
# den Zeitstempel in app_settings (gleiche Tabelle wie Wartungsmodus) und
# gelten als "online", solange der letzte Ping nicht zu lange her ist.
# ---------------------------------------------------------------------------
PRESENCE_ONLINE_THRESHOLD_SECONDS = 45


def presence_key(username):
    return f"presence_last_seen_{username}"


@app.post("/api/presence/ping")
@member
def presence_ping():
    user = session["user"]
    supabase.table("app_settings").upsert(
        {"key": presence_key(user), "value": datetime.now(timezone.utc).isoformat()}
    ).execute()
    rows = (
        supabase.table("app_settings")
        .select("value")
        .eq("key", presence_key(get_other_user(user)))
        .execute()
        .data
    )
    online = False
    if rows:
        try:
            elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(
                rows[0]["value"]
            )
            online = 0 <= elapsed.total_seconds() <= PRESENCE_ONLINE_THRESHOLD_SECONDS
        except (ValueError, TypeError):
            online = None
    schedule()
    return jsonify(success=True, partner_online=online)


@app.post("/api/presence/offline")
@member
def presence_offline():
    # Earlier clients may still send a beacon. Let the shared heartbeat expire.
    return jsonify(success=True)


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


@app.get("/api/chat/messages")
@member
def get_chat_messages():
    user = session["user"]
    partner = get_other_user(user)
    before, after = number("before"), number("after")
    if before and after:
        abort(400)
    query = (
        supabase.table("chat_messages")
        .select("id,created_at,sender,message,kind,entry_id,read_at")
        .or_(
            f"and(sender.eq.{user},recipient.eq.{partner}),and(sender.eq.{partner},recipient.eq.{user})"
        )
    )
    if before:
        query = query.lt("id", before)
    if after:
        query = query.gt("id", after)
    rows = query.order("id", desc=not after).limit(51).execute().data
    messages = rows[:50]
    if not after:
        messages.reverse()
    for row in messages:
        if row["sender"] == user:
            row["delivery_status"] = "Gelesen" if row["read_at"] else "Gesendet"
    return jsonify(messages=messages, more=len(rows) > 50)


@app.post("/api/chat/read")
@member
def mark_read():
    ids = json_body().get("ids")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 50
        or not all(type(i) is int and 0 < i < 2**63 for i in ids)
    ):
        abort(400)
    (
        supabase.table("chat_messages")
        .update({"read_at": datetime.now(timezone.utc).isoformat()})
        .eq("recipient", session["user"])
        .eq("sender", get_other_user(session["user"]))
        .in_("id", ids)
        .is_("read_at", "null")
        .execute()
    )
    return jsonify(success=True)


@app.get("/api/chat/unread_count")
@member
def get_unread_chat_count():
    user = session["user"]
    result = (
        supabase.table("chat_messages")
        .select("id", count="exact", head=True)
        .eq("recipient", user)
        .eq("sender", get_other_user(user))
        .is_("read_at", "null")
        .execute()
    )
    return jsonify(unread_count=result.count)


@app.post("/api/chat/send")
@app.post("/api/remind/<int:entry_id>")
@member
def send_chat_message(entry_id=None):
    data = json_body()
    message = data.get("message", "")
    user = session["user"]
    fields = dict(sender=user, recipient=get_other_user(user), kind="message")
    if entry_id is not None:
        entry = entry_by_id(entry_id, "title")
        fields.update(kind="reminder", entry_id=entry_id, entry_title=entry["title"])
        if isinstance(message, str) and not message.strip():
            message = f"Schau dir diesen Moment an: {entry['title']}"
    fields["message"] = required_text(message, 4000)
    message_id = insert_once(
        "chat_messages", fields, request_id(data.get("request_id")), "sender"
    )
    schedule()
    return jsonify(success=True, id=message_id)


def request_id(raw):
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        abort(400)


def required_text(value, maximum):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or "\0" in value
    ):
        abort(400)
    return value.strip()


def check_version():
    version = request.form.get("version") or request.headers.get("If-Match", "").strip(
        '"'
    )
    if not re.fullmatch(r"[1-9][0-9]{0,8}", version):
        abort(400)
    return int(version)


def entry_fields(create):
    day = request.form.get("date", "")
    try:
        if date.fromisoformat(day).isoformat() != day:
            abort(400)
    except ValueError:
        abort(400)
    fields = dict(
        title=required_text(request.form.get("title"), 200),
        text=required_text(request.form.get("text"), 20000),
        date=day,
    )
    files = [file for file in request.files.getlist("media") if file.filename]
    if files:
        fields.update(media.upload(supabase, STORAGE_BUCKET, files))
    elif create:
        abort(400, description="Bitte wähle ein Foto oder ein Live Photo.")
    elif request.form.get("remove_motion") == "1":
        fields["motion_path"] = None
    return fields


def insert_once(table, fields, key, actor):
    # A repeated action cannot enqueue a second notification.
    rows = (
        supabase.table(table)
        .upsert(
            dict(fields, request_id=key),
            on_conflict="request_id",
            ignore_duplicates=True,
        )
        .execute()
        .data
    )
    if not rows:
        rows = (
            supabase.table(table)
            .select("id")
            .eq("request_id", key)
            .eq(actor, session["user"])
            .execute()
            .data
        )
        if not rows:
            abort(409)
    return rows[0]["id"]


@app.post("/add_entry")
@member
def add_entry():
    key = request_id(request.form.get("request_id"))
    existing = (
        supabase.table("journal_entry")
        .select("id")
        .eq("request_id", key)
        .eq("created_by", session["user"])
        .execute()
        .data
    )
    if existing:
        return jsonify(success=True, id=existing[0]["id"])
    fields = entry_fields(True)
    fields["created_by"] = session["user"]
    entry_id = insert_once("journal_entry", fields, key, "created_by")
    schedule()
    return jsonify(success=True, id=entry_id), 201


@app.post("/edit_entry/<int:entry_id>")
@member
def edit_entry(entry_id):
    version = check_version()
    fields = entry_fields(False)
    fields["version"] = version + 1
    rows = (
        supabase.table("journal_entry")
        .update(fields)
        .eq("id", entry_id)
        .eq("version", version)
        .execute()
        .data
    )
    if not rows:
        abort(409)
    return jsonify(success=True, id=entry_id)


@app.delete("/delete_entry/<int:entry_id>")
@member
def delete_entry(entry_id):
    rows = (
        supabase.table("journal_entry")
        .delete()
        .eq("id", entry_id)
        .eq("version", check_version())
        .execute()
        .data
    )
    if not rows:
        abort(409)
    return jsonify(success=True)


@app.get("/ping")
def ping():
    return "OK", 200


@app.post("/api/subscribe")
@member
def subscribe():
    data = json_body().get("subscription")
    if not delivery.valid_subscription(data):
        abort(400)
    if not VAPID_PUBLIC_KEY or not all(delivery.config()):
        abort(503)
    data = {
        "endpoint": data["endpoint"],
        "keys": {k: data["keys"][k] for k in ("auth", "p256dh")},
    }
    user = session["user"]
    rows = (
        supabase.table("push_subscriptions")
        .upsert(
            {"user": user, "subscription_data": data, "endpoint": data["endpoint"]},
            on_conflict="endpoint",
        )
        .execute()
        .data
    )
    if not rows:
        abort(503)
    previous = session.get("device")
    if previous != rows[0]["id"]:
        session["device"] = rows[0]["id"]
    if previous and previous != session["device"]:
        supabase.table("push_subscriptions").delete().eq("user", user).eq(
            "id", previous
        ).execute()
    return jsonify(success=True)


@app.post("/api/unsubscribe")
@member
def unsubscribe():
    if session.get("device"):
        supabase.table("push_subscriptions").delete().eq("user", session["user"]).eq(
            "id", session["device"]
        ).execute()
        session.pop("device", None)
    return jsonify(success=True)


@app.post("/api/push/test")
@member
@limiter.limit("5 per minute")
def test_push_notification():
    if not all(delivery.config()) or not VAPID_PUBLIC_KEY:
        abort(503)
    if not session.get("device") or not (
        supabase.table("push_subscriptions")
        .select("id")
        .eq("id", session["device"])
        .eq("user", session["user"])
        .execute()
        .data
    ):
        return jsonify(error="Für dieses Gerät ist kein Abo gespeichert."), 400
    supabase.table("push_jobs").insert(
        {
            "kind": "test",
            "recipient": session["user"],
            "subscription_id": session["device"],
        }
    ).execute()
    schedule()
    return jsonify(success=True, queued=True), 202


ERROR_MESSAGES = {
    400: (
        "Ungültige Anfrage",
        "Da ist wohl etwas durcheinandergeraten. Versuch es bitte nochmal.",
    ),
    401: ("Nicht angemeldet", "Bitte melde dich zuerst an, um diese Seite zu sehen."),
    403: ("Kein Zutritt", "Du hast leider keinen Zugriff auf diesen Bereich."),
    404: ("Seite nicht gefunden", "Diese Erinnerung scheint es nicht (mehr) zu geben."),
    405: ("Methode nicht erlaubt", "Bitte lade die Seite neu."),
    409: (
        "Eintrag wurde geändert",
        "Bitte kopiere deinen Entwurf und lade den Eintrag neu.",
    ),
    413: (
        "Datei zu groß",
        "Bitte verkleinere den Upload. Foto und Live-Clip dürfen zusammen mit dem Formular höchstens 32 MiB groß sein.",
    ),
    429: (
        "Zu viele Versuche",
        "Bitte warte einen Moment, bevor du es erneut versuchst.",
    ),
    500: (
        "Serverfehler",
        "Etwas ist bei uns schiefgelaufen. Bitte versuch es später nochmal.",
    ),
    503: (
        "Kurz nicht erreichbar",
        "Der Dienst ist gerade nicht verfügbar. Versuch es gleich nochmal.",
    ),
}


def handle_error(code):
    """Renders error.html for normal requests, JSON for /api/ requests."""
    title, desc = ERROR_MESSAGES.get(
        code, ("Unbekannter Fehler", "Etwas ist schiefgelaufen.")
    )

    if is_api():
        return jsonify({"error": title, "detail": desc}), code

    return (
        render_template(
            "error.html",
            error_code=code,
            error_title=title,
            error_desc=desc,
        ),
        code,
    )


@app.errorhandler(400)
def bad_request(e):
    if is_api() and e.description.startswith(
        ("Das Foto", "Dieses Foto", "Bitte wähle", "Das Live Photo")
    ):
        return jsonify(error=e.description), 400
    return handle_error(400)


@app.errorhandler(401)
def unauthorized(e):
    return handle_error(401)


@app.errorhandler(403)
def forbidden(e):
    return handle_error(403)


@app.errorhandler(404)
def not_found(e):
    return handle_error(404)


@app.errorhandler(413)
def request_entity_too_large(e):
    """Graceful error handler for oversized files."""
    return handle_error(413)


@app.errorhandler(429)
def too_many_requests(e):
    return handle_error(429)


@app.errorhandler(500)
def server_error(e):
    return handle_error(500)


@app.errorhandler(503)
def service_unavailable(e):
    return handle_error(503)


@app.errorhandler(Exception)
def unhandled_exception(e):
    """Catch-all for anything not explicitly handled above, so users never see a raw traceback."""
    if isinstance(e, HTTPException):
        response = app.make_response(handle_error(e.code))
        if e.code == 405:
            response.headers["Allow"] = ", ".join(e.valid_methods or [])
        return response
    app.logger.error("Request failed (%s)", type(e).__name__)
    if isinstance(e, (TransportError, ConnectionError, TimeoutError)):
        return handle_error(503)
    return handle_error(500)


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1")
