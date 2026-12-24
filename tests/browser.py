"""Run separately with Playwright, using the disposable PostgREST integration DB."""

import io
import logging
import os
from datetime import datetime
from threading import Thread

from flask import send_file
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from tests.support import client, db, main, storage
from tests.test_motion import sample


@main.app.get("/test-storage/<key>")
def asset(key):
    return send_file(
        io.BytesIO(storage.files[key]), download_name=key, conditional=True
    )


storage.create_signed_url = lambda key, seconds: {"signedURL": "/test-storage/" + key}

client()
logging.getLogger("werkzeug").setLevel(logging.ERROR)
server = make_server("127.0.0.1", 0, main.app, threaded=True)
Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"
image = io.BytesIO()
Image.new("RGB", (32, 32), "red").save(image, "PNG")
errors = []


def login(p, user):
    p.goto(base + "/login")
    p.select_option("#user", user)
    p.fill("#password", "test")
    p.click("button[type=submit]")
    expect(p.locator("#hero-title")).to_be_visible()


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"), headless=True)
    ctx = browser.new_context(
        timezone_id="Europe/Berlin", locale="de-DE", service_workers="block"
    )

    def route(r):
        if r.request.url.startswith(base + "/"):
            r.continue_()
        elif r.request.url.startswith("https://storage.invalid/"):
            r.fulfill(body=image.getvalue(), content_type="image/png")
        elif r.request.url.endswith("all.min.css"):
            r.fulfill(body='i::before { content:"x"; }', content_type="text/css")
        else:
            r.abort()

    ctx.route("**/*", route)
    p = ctx.new_page()
    p.set_default_timeout(5000)
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: d.accept())
    p.clock.set_fixed_time(datetime.fromisoformat("2026-07-14T00:30:00+02:00"))
    p.set_viewport_size({"width": 390, "height": 844})
    login(p, "nathan")
    expect(p.locator("#date")).to_have_value("2026-07-14")
    for moment in ("2026-03-30T00:30:00+02:00", "2026-10-26T00:30:00+01:00"):
        p.clock.set_fixed_time(datetime.fromisoformat(moment))
        p.reload()
        expect(p.locator("#date")).to_have_value(moment[:10])
    p.clock.set_fixed_time(datetime.fromisoformat("2026-10-25T16:00:00+01:00"))
    p.set_viewport_size({"width": 1366, "height": 900})
    p.reload()
    expect(p.locator(".counter-value")).to_have_text(["0", "5", "4", "0", "0", "0"])
    p.set_viewport_size({"width": 390, "height": 844})
    p.click("#open-modal-btn")
    p.keyboard.press("Escape")
    expect(p.locator("#entry-modal")).not_to_be_visible()
    p.click("#open-modal-btn")
    p.fill("#title", "Test, (100%)")
    p.fill("#text", "Original")
    p.set_input_files(
        "#media",
        {"name": "test.png", "mimeType": "image/png", "buffer": image.getvalue()},
    )
    p.route(
        "**/add_entry",
        lambda r: r.fulfill(status=503, json={"error": "Testfehler"}),
        times=1,
    )
    p.click("#entry-modal button[type=submit]")
    expect(p.locator("#status-message")).to_contain_text("Testfehler")
    expect(p.locator("#text")).to_have_value("Original")
    p.click("#entry-modal button[type=submit]")
    expect(p.locator("#detail-modal")).to_be_visible()
    expect(p.locator("#detail-text")).to_have_text("Original")
    p.click("#detail-edit-btn")
    p.fill("#edit-text", "Bearbeitet")
    p.click("#edit-form button[type=submit]")
    expect(p.locator("#detail-text")).to_have_text("Bearbeitet")
    p.click("#detail-remind-btn")
    p.click("#send-remind-btn")
    expect(p.locator("#remind-modal")).not_to_be_visible()
    p.fill("#search-input", "keine Treffer")
    expect(p.locator("#entries-container")).to_contain_text("Keine passenden")
    p.fill("#search-input", "(100%)")
    expect(p.locator(".memory-card")).to_have_count(1)
    p.locator(".memory-card").press("Enter")
    expect(p.locator("#detail-modal")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator("#detail-modal")).not_to_be_visible()
    p.goto(base + "/chat")
    expect(p.locator(".chat-link")).to_be_visible()
    p.click("#push-status-btn")
    expect(p.locator("#push-modal")).to_be_visible()
    p.keyboard.press("Escape")
    p.fill("#chat-input", "Hallo")
    p.press("#chat-input", "Enter")
    expect(p.locator(".chat-bubble")).to_have_count(2)
    p.click("#chat-remind-shortcut")
    p.select_option("#chat-remind-entry", index=1)
    p.click("#chat-send-remind-btn")
    expect(p.locator(".chat-bubble")).to_have_count(3)
    p.click("#logout-form button")
    expect(p.locator("#password")).to_be_visible()
    login(p, "luisa")
    p.goto(base + "/chat")
    expect(p.locator(".chat-bubble")).to_have_count(3)
    p.wait_for_function("document.querySelectorAll('[data-message-id]').length === 3")
    p.wait_for_timeout(450)
    assert (
        db.table("chat_messages")
        .select("id")
        .not_.is_("read_at", "null")
        .execute()
        .data
    )
    for w, h in [(320, 568), (390, 844), (768, 1024), (1366, 900)]:
        p.set_viewport_size({"width": w, "height": h})
        for path in ["/", "/gallery", "/chat"]:
            p.goto(base + path)
            p.wait_for_selector(
                ".chat-bubble" if path == "/chat" else ".memory-card[data-id]"
            )
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                w,
                path,
            )
        print("layout OK", w)
    p.locator(".chat-link").first.click()
    expect(p.locator("#detail-text")).to_have_text("Bearbeitet")
    p.click("#detail-delete-btn")
    expect(p.locator("#entries-container")).to_contain_text("Keine passenden")
    assert not db.table("journal_entry").select("id").execute().data
    p.set_viewport_size({"width": 320, "height": 650})
    p.click("#open-modal-btn")
    p.fill("#title", "Live Photo")
    p.fill("#text", "Testclip")
    p.click("#media-tip summary")
    expect(p.locator("#media-tip")).to_contain_text("Als Video sichern")
    assert p.eval_on_selector(
        "#entry-modal .modal-content", "el => el.scrollWidth <= el.clientWidth"
    )
    p.set_input_files(
        "#media",
        {
            "name": "live.mov",
            "mimeType": "video/quicktime",
            "buffer": sample(2, hevc=True),
        },
    )
    expect(p.locator("#media-status")).to_contain_text("Titelbild")
    p.click("#entry-modal button[type=submit]")
    expect(p.locator(".live-play")).to_be_visible()
    expect(p.locator(".live-badge")).to_have_count(1)
    expect(p.locator("#detail-image-container video")).to_have_count(0)
    p.click(".live-play")
    if p.evaluate(
        """!!document.createElement('video').canPlayType('video/mp4; codecs="avc1.42E01E"')"""
    ):
        p.wait_for_function(
            "document.querySelector('#detail-image-container video')?.currentTime > 0"
        )
        expect(p.locator(".live-play")).to_be_visible()
        p.click(".live-play")
        p.wait_for_function(
            "document.querySelector('#detail-image-container video')?.currentTime > 0"
        )
        print("MP4 playback and replay OK")
    else:
        expect(p.locator("#status-message")).to_contain_text("Clip")
        print("Unsupported codec fallback OK")
    p.click("#detail-edit-btn")
    expect(p.locator("#detail-image-container video")).to_have_count(0)
    p.check("input[name=remove_motion]")
    p.click("#edit-form button[type=submit]")
    expect(p.locator("#detail-modal")).to_be_visible()
    expect(p.locator(".live-play")).to_have_count(0)
    expect(p.locator(".live-badge")).to_have_count(0)
    p.goto(base + "/admin/login")
    p.fill("#password", "test")
    p.click("button[type=submit]")
    expect(p.locator(".admin-shell")).to_be_visible()
    p.check("#enabled")
    p.click(".admin-form button")
    expect(p.locator(".maintenance-status")).to_contain_text("Aktiv")
    p.uncheck("#enabled")
    p.click(".admin-form button")
    expect(p.locator(".maintenance-status")).to_contain_text("Inaktiv")
    assert not errors, errors
    print("Browser journeys OK")
    browser.close()
server.shutdown()
