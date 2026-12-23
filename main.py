from werkzeug.exceptions import HTTPException
from datetime import timezone
from zoneinfo import ZoneInfo
from postgrest.exceptions import APIError
from utils import media
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, abort
import os
import base64
import uuid
from io import BytesIO
from datetime import datetime
from datetime import timedelta
from functools import wraps
from PIL import Image
import pi_heif
from supabase import create_client, Client
from dotenv import load_dotenv
from pywebpush import webpush, WebPushException
import json
import threading
from urllib.parse import urlparse
import time
from utils.time_helpers import time_ago

import hashlib
import re
from datetime import date

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import check_password_hash

# Schlüsselwörter, die auf besonders emotionale/bedeutsame Einträge hindeuten
EMOTIONAL_KEYWORDS = [
    "liebe", "geliebt", "immer", "für immer", "glücklich", "glück",
    "das erste mal", "premiere", "meilenstein", "jahrestag", "verlobt",
    "heirat", "vermisse", "vermisst", "wunderschön", "unglaublich",
    "perfekt", "magisch", "besonders", "unvergesslich", "danke",
    "dankbar", "stolz", "geschafft", "endlich"
]

EMOJI_PATTERN = re.compile(r'[\U0001F300-\U0001FAFF\u2600-\u27BF]')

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
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB limitL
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
    storage_uri="memory://",  # reicht für eine Zwei-Personen-App auf einer Instanz
)


def member(view):
    @wraps(view)
    def checked(*args,**kwargs):
        if not is_logged_in() or session.get("user") not in ("nathan","luisa"):
            abort(401)
        return view(*args,**kwargs)
    return checked


def is_logged_in():
    return session.get("logged_in", False)


def is_admin():
    # Doppelt geprüft: sowohl das Admin-Flag als auch dass es wirklich Nathans
    # Session ist (falls sich jemals jemand anderes als "nathan" einloggen könnte).
    return bool(session.get("is_admin")) and session.get("user") == "nathan"


def admin_required(view):
    """
    Schützt Admin-Routen. Ohne gültige Admin-Session gibt es einen 404 -
    absichtlich KEIN 401/403, damit die Existenz des Panels nach außen nicht
    erkennbar ist (sieht aus wie jede andere nicht existierende Seite).
    """
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin():
            abort(404)
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# Wartungsmodus - Zustand liegt in Supabase (app_settings), damit er Neustarts
# der App übersteht. Tabelle muss einmalig angelegt werden, siehe README-Hinweis.
# ---------------------------------------------------------------------------
DEFAULT_MAINTENANCE_MESSAGE = "Wir sind gerade kurz mit Wartungsarbeiten beschäftigt. Schau gleich nochmal vorbei! 💕"


def get_maintenance_state():
    """Liest (enabled, message) in einem Rutsch aus app_settings."""
    enabled = False
    message = DEFAULT_MAINTENANCE_MESSAGE
    try:
        res = (
            supabase.table("app_settings")
            .select("key, value")
            .in_("key", ["maintenance_mode", "maintenance_message"])
            .execute()
        )
        data = {row["key"]: row["value"] for row in (res.data or [])}
        enabled = data.get("maintenance_mode") == "true"
        if data.get("maintenance_message"):
            message = data["maintenance_message"]
    except Exception as e:
        # Falls die Tabelle fehlt oder Supabase kurz nicht erreichbar ist:
        # sicherheitshalber NICHT die ganze Seite blockieren.
        print(f"Failed to read maintenance state: {e}")
        app.logger.error(f"Failed to read maintenance state: {e}")
    print(f"Maintenance mode: {'enabled' if enabled else 'disabled'}, message: {message}")
    return enabled, message


def set_maintenance_state(enabled, message):
    supabase.table("app_settings").upsert({
        "key": "maintenance_mode",
        "value": "true" if enabled else "false",
    }).execute()
    supabase.table("app_settings").upsert({
        "key": "maintenance_message",
        "value": message or DEFAULT_MAINTENANCE_MESSAGE,
    }).execute()


MAINTENANCE_EXEMPT_PREFIXES = ("/admin", "/static", "/ping", "/sw.js")


@app.before_request
def maintenance_gate():
    print(f"Checking maintenance mode for path: {request.path}")
    # Admin (Nathan, eingeloggt im Panel) umgeht den Wartungsmodus immer -
    # das ist das "sudo" für den Rest der Seite.
    if is_admin():
        print("Admin user detected, bypassing maintenance mode.")
        return
    if request.path.startswith(MAINTENANCE_EXEMPT_PREFIXES):
        return

    enabled, message = get_maintenance_state()
    if enabled:
        print(f"Maintenance mode active. Showing maintenance page with message: {message}")
        return render_template("maintenance.html", message=message), 503


def schedule():
    pass


@app.context_processor
def inject_push_config():
    return {"vapid_public_key": VAPID_PUBLIC_KEY}


@app.before_request
def keep_session_alive():
    if session.get("logged_in"):
        session.permanent = True
        session.modified = True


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
        valid_nathan = user == "nathan" and check_password_hash(NA_LOGIN_PASSWORD_HASH, password)
        valid_luisa = user == "luisa" and check_password_hash(LU_LOGIN_PASSWORD_HASH, password)

        if valid_nathan or valid_luisa:
            session["logged_in"] = True
            session["user"] = user
            session.permanent = True
            return redirect(url_for("index"))
        else:
            return render_template("login.html", error="Ungültige Anmeldedaten. Bitte versuche es erneut.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Admin-Bereich (nur Nathan). /admin/login ist die einzige Tür rein; jede
# andere /admin*-Route gibt ohne gültige Admin-Session einen 404 zurück statt
# auf den Login umzuleiten, damit das Panel nach außen nicht sichtbar ist.
# ---------------------------------------------------------------------------
@app.route("/admin/login", methods=["GET", "POST"])
@limiter.limit("5 per 15 minutes", methods=["POST"])
def admin_login():
    if is_admin():
        return redirect(url_for("admin_panel"))

    if request.method == "POST":
        password = request.form.get("password", "")

        if check_password_hash(ADMIN_PASSWORD_HASH, password):
            session["logged_in"] = True
            session["user"] = "nathan"
            session["is_admin"] = True
            session.permanent = True
            return redirect(url_for("admin_panel"))
        else:
            return render_template("admin_login.html", error="Falsches Admin-Passwort.")
    return render_template("admin_login.html")


def get_admin_stats():
    stats = {"entries": 0, "chat_messages": 0, "push_subscriptions": 0}
    try:
        res = supabase.table("journal_entry").select("id", count="exact").execute()
        stats["entries"] = res.count or 0
    except Exception as e:
        app.logger.error(f"Admin stats: failed to count entries: {e}")
    try:
        res = supabase.table("chat_messages").select("id", count="exact").execute()
        stats["chat_messages"] = res.count or 0
    except Exception as e:
        app.logger.error(f"Admin stats: failed to count chat messages: {e}")
    try:
        res = supabase.table("push_subscriptions").select("id", count="exact").execute()
        stats["push_subscriptions"] = res.count or 0
    except Exception as e:
        app.logger.error(f"Admin stats: failed to count push subscriptions: {e}")
    return stats


@app.route("/admin")
@admin_required
def admin_panel():
    maintenance_enabled, maintenance_message = get_maintenance_state()
    return render_template(
        "admin.html",
        stats=get_admin_stats(),
        maintenance_enabled=maintenance_enabled,
        maintenance_message=maintenance_message,
    )


@app.route("/admin/maintenance/toggle", methods=["POST"])
@admin_required
def admin_maintenance_toggle():
    enabled = request.form.get("enabled") == "on"
    message = request.form.get("message", "").strip()
    try:
        set_maintenance_state(enabled, message)
    except Exception as e:
        app.logger.error(f"Failed to update maintenance state: {e}")
    return redirect(url_for("admin_panel"))


@app.route("/admin/chat/clear", methods=["POST"])
@admin_required
def admin_clear_chat():
    try:
        # Supabase verlangt für DELETE einen Filter - "id größer als 0" trifft
        # (bei einer normalen auto-increment ID-Spalte) auf alle Zeilen zu.
        supabase.table("chat_messages").delete().gt("id", 0).execute()
    except Exception as e:
        app.logger.error(f"Failed to clear chat messages: {e}")
    return redirect(url_for("admin_panel"))


@app.route("/admin/push/clear", methods=["POST"])
@admin_required
def admin_clear_push():
    try:
        supabase.table("push_subscriptions").delete().gt("id", 0).execute()
    except Exception as e:
        app.logger.error(f"Failed to clear push subscriptions: {e}")
    return redirect(url_for("admin_panel"))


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


ENTRY_COLUMNS = "id,title,text,date,storage_path,img_placeholder_str,created_by,version"
APP_ZONE = ZoneInfo(os.getenv("APP_TIMEZONE","Europe/Berlin"))


def number(name, default=None, maximum=2**63-1):
    raw=request.args.get(name)
    if raw is None:
        return default
    if not raw.isascii() or not raw.isdigit() or len(raw)>19 or not 1<=int(raw)<=maximum:
        abort(400)
    return int(raw)


def display_entry(entry):
    path=entry.pop("storage_path",None)
    entry["image_url"]=url_for("photo",entry_id=entry["id"],v=entry["version"]) if path else None
    entry["time_ago"]=time_ago(entry["date"],today=datetime.now(APP_ZONE).date())
    return entry


def entry_by_id(entry_id, columns=ENTRY_COLUMNS):
    rows=supabase.table("journal_entry").select(columns).eq("id",entry_id).execute().data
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
    path=entry_by_id(entry_id,"storage_path")["storage_path"]
    if not path:
        abort(404)
    signed=supabase.storage.from_(STORAGE_BUCKET).create_signed_url(path,120)
    if not signed.get("signedURL"):
        abort(503)
    return redirect(signed["signedURL"])


@app.get("/api/entries")
@member
def get_entries():
    sort=request.args.get("sort","newest")
    limit=number("limit",3 if sort=="highlights" else 30,100)
    page=number("page",1,100000)
    term=request.args.get("search","").strip()
    if sort not in ("newest","oldest","highlights") or len(term)>150:
        abort(400)
    if sort=="highlights":
        # Score all pages in stable order, retaining only the top k.
        seed=datetime.now(APP_ZONE).date()
        top=[]
        previous=None
        while True:
            q=supabase.table("journal_entry").select(ENTRY_COLUMNS).order("id").limit(100)
            if previous is not None:
                q=q.gt("id",previous)
            rows=q.execute().data
            top=sorted(top+rows,key=lambda e:compute_highlight_score(e,seed),reverse=True)[:limit]
            if len(rows)<100:
                break
            previous=rows[-1]["id"]
        return jsonify(entries=list(map(display_entry,top)),more=False)
    desc=sort=="newest"
    start=(page-1)*limit
    rows=(supabase.rpc("luxna_search",{"term":term}).select(ENTRY_COLUMNS)
        .order("date",desc=desc).order("id",desc=desc).range(start,start+limit).execute().data)
    return jsonify(entries=list(map(display_entry,rows[:limit])),more=len(rows)>limit)


@app.route("/")
def index():
    if not is_logged_in():
        return redirect(url_for("login"))
    return render_template("index.html")


@app.route("/gallery")
def gallery():
    if not is_logged_in():
        return redirect(url_for("login"))
    return render_template("gallery.html")


@app.route("/chat")
def chat():
    if not is_logged_in():
        return redirect(url_for("login"))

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


def update_presence(username):
    try:
        supabase.table("app_settings").upsert({
            "key": presence_key(username),
            "value": datetime.utcnow().isoformat() + "Z",
        }).execute()
    except Exception as e:
        app.logger.error(f"Failed to update presence for {username}: {e}")


def get_last_seen(username):
    try:
        res = (
            supabase.table("app_settings")
            .select("value")
            .eq("key", presence_key(username))
            .execute()
        )
        if res.data:
            return res.data[0].get("value")
    except Exception as e:
        app.logger.error(f"Failed to read presence for {username}: {e}")
    return None


def clear_presence(username):
    """Löscht den Presence-Eintrag sofort, statt auf das Timeout zu warten -
    wird aufgerufen, wenn der Tab/die App aktiv verlassen wird."""
    try:
        supabase.table("app_settings").delete().eq("key", presence_key(username)).execute()
    except Exception as e:
        app.logger.error(f"Failed to clear presence for {username}: {e}")


def is_user_online(username):
    if not username:
        return False
    last_seen = get_last_seen(username)
    if not last_seen:
        return False
    try:
        last_seen_dt = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
        now = datetime.now(last_seen_dt.tzinfo)
        return (now - last_seen_dt).total_seconds() <= PRESENCE_ONLINE_THRESHOLD_SECONDS
    except Exception as e:
        app.logger.error(f"Failed to parse presence timestamp for {username}: {e}")
        return False


@app.route("/api/presence/ping", methods=["POST"])
def presence_ping():
    """Wird vom Frontend regelmäßig aufgerufen: markiert den eingeloggten
    User als 'online' und liefert gleichzeitig zurück, ob der Partner
    gerade online ist - spart einen zweiten Request."""
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    current_user = session.get("user")
    partner = get_other_user(current_user)

    update_presence(current_user)
    partner_online = is_user_online(partner)

    return jsonify({"success": True, "partner_online": partner_online})


@app.route("/api/presence/offline", methods=["POST"])
def presence_offline():
    """Wird per navigator.sendBeacon() beim Verlassen/Verstecken der Seite
    aufgerufen, damit der Partner sofort 'offline' sieht statt erst nach
    Ablauf des Presence-Timeouts."""
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    clear_presence(session.get("user"))
    return jsonify({"success": True})


def normalize_chat_message_row(row):
    row = dict(row)
    row["is_self"] = row.get("sender") == session.get("user")
    row["is_read"] = bool(row.get("read_at"))
    if row["is_self"]:
        row["delivery_status"] = "Gelesen" if row["is_read"] else "Gesendet"
    else:
        row["delivery_status"] = ""
    return row


def insert_chat_message(sender, recipient, message, kind="message", entry_id=None, entry_title=None):
    payload = {
        "sender": sender,
        "recipient": recipient,
        "message": message,
        "kind": kind,
    }
    if entry_id is not None:
        payload["entry_id"] = entry_id
    if entry_title:
        payload["entry_title"] = entry_title

    supabase.table("chat_messages").insert(payload).execute()


def mark_chat_messages_read(sender, recipient):
    try:
        response = (
            supabase.table("chat_messages")
            .select("id, read_at")
            .eq("sender", sender)
            .eq("recipient", recipient)
            .execute()
        )
        unread_ids = [row["id"] for row in (response.data or []) if not row.get("read_at")]
        if not unread_ids:
            return

        supabase.table("chat_messages").update({
            "read_at": datetime.utcnow().isoformat() + "Z",
        }).in_("id", unread_ids).execute()
    except Exception as e:
        app.logger.error(f"Failed to mark chat messages read: {e}")


@app.route("/api/chat/messages")
def get_chat_messages():
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    current_user = session.get("user")
    partner = get_other_user(current_user)
    if not partner:
        return jsonify({"messages": []})

    try:
        # Filtert direkt in der DB: (sender=A UND recipient=B) ODER (sender=B UND recipient=A)
        filter_str = f"and(sender.eq.{current_user},recipient.eq.{partner}),and(sender.eq.{partner},recipient.eq.{current_user})"
        
        response = (
            supabase.table("chat_messages")
            .select("*")
            .or_(filter_str)
            .order("created_at", desc=False)
            .limit(200)
            .execute()
        )
        
        rows = [normalize_chat_message_row(row) for row in (response.data or [])]

        if rows:
            mark_chat_messages_read(partner, current_user)
    except Exception as e:
        app.logger.error(f"Failed to fetch chat messages: {e}")
        rows = []

    return jsonify({"messages": rows})

@app.route("/api/chat/unread_count")
def get_unread_chat_count():
    if not is_logged_in():
        return jsonify({"unread_count": 0}), 401

    current_user = session.get("user")
    partner = get_other_user(current_user)
    if not partner:
        return jsonify({"unread_count": 0})

    try:
        response = (
            supabase.table("chat_messages")
            .select("id, read_at")
            .eq("sender", partner)
            .eq("recipient", current_user)
            .execute()
        )
        unread_count = sum(1 for row in (response.data or []) if not row.get("read_at"))
        return jsonify({"unread_count": unread_count})
    except Exception as e:
        app.logger.error(f"Failed to fetch unread chat count: {e}")
        return jsonify({"unread_count": 0})


@app.route("/api/chat/send", methods=["POST"])
def send_chat_message():
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    current_user = session.get("user")
    partner = get_other_user(current_user)
    if not partner:
        return jsonify({"error": "Unknown user"}), 400

    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()

    if not message:
        return jsonify({"error": "Message is required"}), 400

    try:
        insert_chat_message(current_user, partner, message, kind="message")
        threading.Thread(
            target=send_push_notifications_to_user,
            args=(
                partner,
                f"Neue Nachricht von {current_user.capitalize()}",
                message,
                "/chat",
            ),
            daemon=True,
        ).start()
        return jsonify({"success": True})
    except Exception as e:
        app.logger.error(f"Failed to send chat message: {e}")
        return jsonify({"error": "Database error"}), 500


def request_id(raw):
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        abort(400)


def required_text(value,maximum):
    if not isinstance(value,str) or not value.strip() or len(value)>maximum or "\0" in value:
        abort(400)
    return value.strip()


def check_version():
    version=request.form.get("version") or request.headers.get("If-Match","").strip('"')
    if not re.fullmatch(r"[1-9][0-9]{0,8}",version):
        abort(400)
    return int(version)


def entry_fields(create):
    day=request.form.get("date","")
    try:
        if date.fromisoformat(day).isoformat()!=day:
            abort(400)
    except ValueError:
        abort(400)
    fields=dict(title=required_text(request.form.get("title"),200),
                text=required_text(request.form.get("text"),20000),date=day)
    file=request.files.get("media")
    if file and file.filename:
        fields.update(media.upload(supabase,STORAGE_BUCKET,file))
    elif create:
        abort(400,description="Bitte wähle ein Foto.")
    return fields


def insert_once(table,fields,key,actor):
    # A repeated action cannot enqueue a second notification.
    try:
        rows=supabase.table(table).insert(dict(fields,request_id=key)).execute().data
    except APIError as exc:
        if exc.code!="23505":
            raise
        rows=(supabase.table(table).select("id").eq("request_id",key)
              .eq(actor,session["user"]).execute().data)
        if not rows:
            abort(409)
    if not rows:
        abort(503)
    return rows[0]["id"]


@app.post("/add_entry")
@member
def add_entry():
    key=request_id(request.form.get("request_id"))
    existing=(supabase.table("journal_entry").select("id").eq("request_id",key)
              .eq("created_by",session["user"]).execute().data)
    if existing:
        return jsonify(success=True,id=existing[0]["id"])
    fields=entry_fields(True)
    fields["created_by"]=session["user"]
    entry_id=insert_once("journal_entry",fields,key,"created_by")
    schedule()
    return jsonify(success=True,id=entry_id),201


@app.post("/edit_entry/<int:entry_id>")
@member
def edit_entry(entry_id):
    version=check_version()
    fields=entry_fields(False)
    fields["version"]=version+1
    rows=(supabase.table("journal_entry").update(fields).eq("id",entry_id)
            .eq("version",version).execute().data)
    if not rows:
        abort(409)
    return jsonify(success=True,id=entry_id)


@app.delete("/delete_entry/<int:entry_id>")
@member
def delete_entry(entry_id):
    rows=(supabase.table("journal_entry").delete().eq("id",entry_id)
          .eq("version",check_version()).execute().data)
    if not rows:
        abort(409)
    return jsonify(success=True)


@app.get("/ping")
def ping():
    return "OK",200


@app.route("/api/subscribe", methods=["POST"])
def subscribe():
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    subscription_data = payload.get("subscription") or payload
    current_user = session.get("user") or payload.get("user")

    if not subscription_data:
        return jsonify({"error": "Invalid subscription data"}), 400
    if not current_user:
        return jsonify({"error": "Missing user"}), 400

    endpoint = subscription_data.get("endpoint")
    if not endpoint:
        return jsonify({"error": "Invalid subscription endpoint"}), 400

    try:
        res = supabase.table("push_subscriptions").select("id").eq("endpoint", endpoint).execute()

        if res.data:
            supabase.table("push_subscriptions").update({
                "user": current_user,
                "subscription_data": subscription_data
            }).eq("endpoint", endpoint).execute()
        else:
            supabase.table("push_subscriptions").insert({
                "user": current_user,
                "endpoint": endpoint,
                "subscription_data": subscription_data
            }).execute()
        
        return jsonify({"success": True})
    except Exception as e:
        app.logger.error(f"Failed to save subscription: {e}")
        return jsonify({"error": "Database error"}), 500


@app.route("/api/push/test", methods=["POST"])
def test_push_notification():
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    current_user = session.get("user")
    if not current_user:
        return jsonify({"error": "Unknown user"}), 400

    threading.Thread(
        target=send_push_notifications_to_user,
        args=(
            current_user,
            "Test-Benachrichtigung 🔔",
            f"Hallo {current_user.capitalize()}! Deine Benachrichtigungen funktionieren perfekt. 💕",
            "/",
            True,  # isTest flag
        ),
        daemon=True,
    ).start()

    return jsonify({"success": True})


def send_push_notifications(title, message, url_path="/gallery", isTest=False):
    if message and len(message) > 120:
        message = message[:117] + "..."
    try:
        # Hole alle aktiven Abos aus der Datenbank
        res = supabase.table("push_subscriptions").select("*").execute()
        subscriptions = res.data or []
    except Exception as e:
        app.logger.error(f"Failed to fetch subscriptions for push: {e}")
        return

    vapid_private = os.environ["VAPID_PRIVATE_KEY"]

    # Web Push erwartet bei "sub" eine mailto:-Adresse.
    vapid_contact = os.environ.get("VAPID_MAILTO", "").strip().strip('"').strip("'")
    if not vapid_contact:
        app.logger.error("VAPID_MAILTO is missing; cannot send push notifications.")
        return
    if not vapid_contact.startswith("mailto:"):
        vapid_contact = f"mailto:{vapid_contact}"

    payload = json.dumps({
        "title": title,
        "body": message,
        "url": url_path,
        "isTest": isTest
    })

    seen_endpoints = set()
    for sub in subscriptions:
        sub_data = sub.get("subscription_data")
        endpoint = (sub_data or {}).get("endpoint")
        if not endpoint or endpoint in seen_endpoints:
            continue
        seen_endpoints.add(endpoint)
        parsed_url = urlparse(endpoint)
        audience = f"{parsed_url.scheme}://{parsed_url.netloc}"
        vapid_claims = {
            "sub": vapid_contact,
            "aud": audience,
            "exp": int(time.time()) + 12 * 3600
        }
        try:
            webpush(
                subscription_info=sub_data,
                data=payload,
                vapid_private_key=vapid_private,
                vapid_claims=vapid_claims
            )
        except WebPushException as ex:
            app.logger.error(f"WebPush error: {ex}")
            # Falls das Abo abgelaufen/ungültig ist (z.B. App deinstalliert), aus DB löschen
            if ex.response and ex.response.status_code in [410, 404]:
                supabase.table("push_subscriptions").delete().eq("id", sub.get("id")).execute()
        except Exception as e:
            app.logger.error(f"Unexpected push error: {e}")


def send_push_notifications_to_user(username, title, message, url_path="/gallery", isTest=False):
    if message and len(message) > 120:
        message = message[:117] + "..."
    try:
        res = supabase.table("push_subscriptions").select("*").eq("user", username).execute()
        subscriptions = res.data or []
    except Exception as e:
        app.logger.error(f"Failed to fetch user subscriptions for push: {e}")
        return

    vapid_private = os.environ["VAPID_PRIVATE_KEY"]
    vapid_contact = os.environ.get("VAPID_MAILTO", "").strip().strip('"').strip("'")
    if not vapid_contact:
        app.logger.error("VAPID_MAILTO is missing; cannot send push notifications.")
        return
    if not vapid_contact.startswith("mailto:"):
        vapid_contact = f"mailto:{vapid_contact}"

    vapid_claims = {"sub": vapid_contact}
    payload = json.dumps({
        "title": title,
        "body": message,
        "url": url_path,
        "isTest": isTest
    })

    seen_endpoints = set()
    for sub in subscriptions:
        sub_data = sub.get("subscription_data")
        endpoint = (sub_data or {}).get("endpoint")
        if not endpoint or endpoint in seen_endpoints:
            continue
        seen_endpoints.add(endpoint)
        try:
            webpush(
                subscription_info=sub_data,
                data=payload,
                vapid_private_key=vapid_private,
                vapid_claims=vapid_claims
            )
        except WebPushException as ex:
            app.logger.error(f"WebPush error: {ex}")
            if ex.response and ex.response.status_code in [410, 404]:
                supabase.table("push_subscriptions").delete().eq("id", sub.get("id")).execute()
        except Exception as e:
            app.logger.error(f"Unexpected push error: {e}")


@app.route("/api/remind/<int:entry_id>", methods=["POST"])
def remind_entry(entry_id):
    if not is_logged_in():
        return jsonify({"error": "Unauthorized"}), 401

    current_user = session.get("user")
    target_user = get_other_user(current_user)
    if not target_user:
        return jsonify({"error": "Unknown user"}), 400

    payload = request.get_json(silent=True) or {}
    custom_message = (payload.get("message") or "").strip()

    try:
        res = supabase.table("journal_entry").select("*").eq("id", entry_id).execute()
        if not res.data:
            return jsonify({"error": "Entry not found"}), 404
        entry = res.data[0]
    except Exception as e:
        app.logger.error(f"Failed to fetch entry for reminder: {e}")
        return jsonify({"error": "Database error"}), 500

    title = f"{current_user.capitalize()} erinnert dich an einen Moment"
    body = custom_message if custom_message else f"Schau dir diesen Moment an: {entry.get('title', 'Erinnerung')}"
    entry_url = f"/gallery?id={entry_id}"

    threading.Thread(
        target=send_push_notifications_to_user,
        args=(target_user, title, body, entry_url),
        daemon=True,
    ).start()

    try:
        insert_chat_message(
            current_user,
            target_user,
            body,
            kind="reminder",
            entry_id=entry_id,
            entry_title=entry.get("title"),
        )
    except Exception as e:
        app.logger.error(f"Failed to store reminder in chat: {e}")

    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------
ERROR_MESSAGES = {
    400: ("Ungültige Anfrage", "Da ist wohl etwas durcheinandergeraten. Versuch es bitte nochmal."),
    401: ("Nicht angemeldet", "Bitte melde dich zuerst an, um diese Seite zu sehen."),
    403: ("Kein Zutritt", "Du hast leider keinen Zugriff auf diesen Bereich."),
    404: ("Seite nicht gefunden", "Diese Erinnerung scheint es nicht (mehr) zu geben."),
    409: ("Eintrag wurde geändert", "Bitte kopiere deinen Entwurf und lade den Eintrag neu."),
    413: ("Datei zu groß", "Das hochgeladene Foto ist leider größer als die erlaubten 16 MB. Bitte verkleinere es und versuche es erneut."),
    429: ("Zu viele Versuche", "Bitte warte einen Moment, bevor du es erneut versuchst."),
    500: ("Serverfehler", "Etwas ist bei uns schiefgelaufen. Bitte versuch es später nochmal."),
    503: ("Kurz nicht erreichbar", "Der Dienst ist gerade nicht verfügbar. Versuch es gleich nochmal."),
}


def handle_error(code):
    """Renders error.html for normal requests, JSON for /api/ requests."""
    title, desc = ERROR_MESSAGES.get(code, ("Unbekannter Fehler", "Etwas ist schiefgelaufen."))

    if request.path.startswith(("/api/", "/add_entry", "/edit_entry/", "/delete_entry/")):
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
    """Graceful error handler for files exceeding the 16MB limit."""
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
        return handle_error(e.code)
    app.logger.error("Request failed (%s)", type(e).__name__)
    return handle_error(500)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")