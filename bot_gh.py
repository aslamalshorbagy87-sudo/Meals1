import asyncio
import base64
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from cryptography.fernet import Fernet

BOT_TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DATA_REPO = os.environ.get("DATA_REPO", "")   # مثال: username/meals-data (ريبو Private)
DATA_PAT = os.environ.get("DATA_PAT", "")
FERNET = Fernet(
    base64.urlsafe_b64encode(
        hashlib.sha256(os.environ.get("ENC_KEY", "x").encode()).digest()
    )
)

CAIRO_TZ = timezone(timedelta(hours=2))
MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "3"))

KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "🍽 احجز", "callback_data": "act:book"},
            {"text": "🔁 حجز يومي", "callback_data": "act:auto_book"},
        ],
        [
            {"text": "🧾 اطبع", "callback_data": "act:print"},
            {"text": "🛑 الغاء حجز", "callback_data": "act:stop_auto"},
        ],
        [
            {"text": "🔑 تغيير", "callback_data": "act:change"},
            {"text": "🗑 مسح", "callback_data": "act:delete"},
        ],
    ]
}

HELP = (
    "أهلاً 👋 اختار من الأزرار أو ابعتلي:\n"
    "• احجز ← يحجز الإفطار والغداء والعشاء لبكرة ويبعتلك سكرين شوت الإيصال\n"
    "• حجز يومي ← يحجزلك ويبعتلك الإيصال كل يوم تلقائياً لحد ما تبعت: الغاء حجز\n"
    "• الغاء حجز ← يوقف الحجز اليومي التلقائي\n"
    "• اطبع ← يطبع إيصال الغد بس\n"
    "• تغيير ← لتغيير الرقم القومي أو كلمة المرور\n"
    "• مسح ← يمسح بياناتك\n\n"
    "⚡ الرد على الأزرار والرسائل سريع؛ وتنفيذ الحجز بيبدأ فوراً أول ما يوصلك طلب."
)

ASK = (
    "ابعت الرقم القومي (14 رقم) وكلمة المرور في رسالة واحدة، كل واحد في سطر:\n\n"
    "الرقم القومي\nكلمة المرور\n\n"
    "هتتمسح رسالتك تلقائياً، وبياناتك بتتحفظ مشفرة ومسألكش تاني."
)

HTTP = requests.Session()


def tg(method, **kw):
    try:
        return HTTP.post(f"{API}/{method}", data=kw, timeout=30).json()
    except Exception:
        return {}


def typing(chat, action="typing"):
    tg("sendChatAction", chat_id=chat, action=action)


def say(chat, text, with_buttons=True):
    payload = {"chat_id": chat, "text": text}
    if with_buttons:
        payload["reply_markup"] = json.dumps(KEYBOARD, ensure_ascii=False)
    tg("sendMessage", **payload)


def _gh(method, body=None):
    return HTTP.request(
        method,
        f"https://api.github.com/repos/{DATA_REPO}/contents/users.bin",
        headers={
            "Authorization": f"Bearer {DATA_PAT}",
            "Accept": "application/vnd.github+json",
        },
        json=body,
        timeout=20,
    )


def load_store():
    if not DATA_REPO or not DATA_PAT:
        return {}, None
    r = _gh("GET")
    if r.status_code == 404:
        return {}, None
    r.raise_for_status()
    j = r.json()
    raw = json.loads(FERNET.decrypt(base64.b64decode(j["content"])))
    return raw, j["sha"]


def save_store(data, sha):
    if not DATA_REPO or not DATA_PAT:
        return None
    body = {
        "message": "update",
        "content": base64.b64encode(
            FERNET.encrypt(json.dumps(data, ensure_ascii=False).encode())
        ).decode(),
    }
    if sha:
        body["sha"] = sha
    resp = _gh("PUT", body)
    resp.raise_for_status()
    return resp.json().get("content", {}).get("sha") or sha


def today_str():
    return datetime.now(CAIRO_TZ).strftime("%Y-%m-%d")


def normalize_ar(text: str) -> str:
    return text.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا").strip()


def handle_action(action, chat, user, store, jobs):
    changed = False

    if action == "stop_auto":
        if user.get("auto_book") is not False:
            store[chat] = {**user, "auto_book": False}
            changed = True
        say(chat, "🛑 تم إيقاف الحجز اليومي التلقائي. لو حبيت ترجعه اضغط: حجز يومي")

    elif action == "auto_book":
        if user.get("id"):
            store[chat] = {**user, "auto_book": True}
            changed = True
            jobs[chat] = "auto_book"
            typing(chat, "upload_photo")
            say(chat, "🔁 تمام ✅ تم تفعيل الحجز اليومي التلقائي، وجاري التنفيذ الآن.")
        else:
            store[chat] = {**user, "pending": "auto_book"}
            changed = True
            say(chat, ASK, with_buttons=False)

    elif action in ("book", "print"):
        if user.get("id"):
            jobs[chat] = action
            typing(chat, "upload_photo")
            say(chat, "تمام ✅ في الدور، هيجيلك الإيصال قريب؛ استغل الوقت وصلِّ على النبي ﷺ")
        else:
            store[chat] = {**user, "pending": action}
            changed = True
            say(chat, ASK, with_buttons=False)

    elif action == "change":
        store[chat] = {**user, "pending": "change"}
        changed = True
        say(chat, ASK, with_buttons=False)

    elif action == "delete":
        if chat in store:
            store.pop(chat, None)
            changed = True
        say(chat, "🗑 اتمسحت بياناتك.")

    return changed


def check():
    store, sha = load_store()
    jobs = {}
    last = None
    start_time = time.time()

    while time.time() - start_time < 240:
        updates = tg(
            "getUpdates",
            offset=(last + 1) if last is not None else None,
            timeout=20,
            allowed_updates=["message", "callback_query"],
        ).get("result", [])

        changed = False
        for u in updates:
            last = u["update_id"]

            cq = u.get("callback_query")
            if cq:
                tg("answerCallbackQuery", callback_query_id=cq["id"])
                msg = cq.get("message") or {}
                if msg.get("chat", {}).get("type") != "private":
                    continue
                chat = str(msg["chat"]["id"])
                data = cq.get("data", "")
                user = store.get(chat, {})
                if data.startswith("act:"):
                    action = data.split(":", 1)[1]
                    if handle_action(action, chat, user, store, jobs):
                        changed = True
                continue

            m = u.get("message")
            if not m or m.get("chat", {}).get("type") != "private":
                continue
            chat = str(m["chat"]["id"])
            raw_text = (m.get("text") or "").strip()
            text = normalize_ar(raw_text)
            lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
            user = store.get(chat, {})

            if len(lines) == 2 and user.get("pending"):
                if re.fullmatch(r"\d{14}", lines[0]):
                    tg("deleteMessage", chat_id=chat, message_id=m["message_id"])
                    pending = user.pop("pending")
                    store[chat] = {
                        **user,
                        "id": lines[0],
                        "pw": lines[1],
                    }
                    changed = True
                    if pending in ("book", "print", "auto_book"):
                        if pending == "auto_book":
                            store[chat]["auto_book"] = True
                        jobs[chat] = pending
                        typing(chat, "upload_photo")
                        say(chat, "✅ اتحفظت بياناتك وجاري التنفيذ دلوقتي.")
                    else:
                        say(chat, "✅ اتحفظت. اختار من الأزرار:")
                else:
                    say(chat, "الرقم القومي لازم يكون 14 رقم. جرب تاني.", with_buttons=False)
                continue

            if "الغاء حجز" in text:
                if handle_action("stop_auto", chat, user, store, jobs):
                    changed = True
            elif "حجز يومي" in text or "احجز كل يوم" in text:
                if handle_action("auto_book", chat, user, store, jobs):
                    changed = True
            elif "احجز" in text:
                if handle_action("book", chat, user, store, jobs):
                    changed = True
            elif "اطبع" in text:
                if handle_action("print", chat, user, store, jobs):
                    changed = True
            elif "تغيير" in text:
                if handle_action("change", chat, user, store, jobs):
                    changed = True
            elif "مسح" in text:
                if handle_action("delete", chat, user, store, jobs):
                    changed = True
            else:
                say(chat, HELP)

        if changed:
            sha = save_store(store, sha)

        if jobs:
            break

    today = today_str()
    for chat, user in store.items():
        if user.get("auto_book") and user.get("id") and user.get("last_auto_date") != today:
            if chat not in jobs:
                jobs[chat] = "auto_book"

    if last is not None:
        tg("getUpdates", offset=last + 1, timeout=0)

    with open("jobs.json", "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False)

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"has_work={'true' if jobs else 'false'}\n")


async def safe_click(locator, timeout=8000):
    target = locator.first
    await target.scroll_into_view_if_needed(timeout=timeout)
    try:
        await target.click(timeout=timeout)
    except Exception:
        await target.click(force=True, timeout=5000)


async def _route_block_heavy_assets(route):
    if route.request.resource_type in ("image", "media", "font"):
        await route.abort()
    else:
        await route.continue_()


async def run_booking(browser, nid, pw, mode):
    ctx = await browser.new_context(
        viewport={"width": 480, "height": 900},
        device_scale_factor=2,
    )
    page = await ctx.new_page()
    page.set_default_timeout(12000)

    await page.route("**/*", _route_block_heavy_assets)

    try:
        await page.goto(os.environ["LOGIN_URL"], wait_until="domcontentloaded")
        await page.get_by_placeholder("الرقم القومي").fill(nid)
        await page.get_by_placeholder("كلمة المرور").fill(pw)

        login_btn = (
            page.locator("button", has_text="تسجيل الدخول")
            .or_(page.locator("input[type='submit'][value*='تسجيل الدخول']"))
            .or_(page.locator("input[type='button'][value*='تسجيل الدخول']"))
        ).last
        await safe_click(login_btn)
        await page.get_by_text("تسجيل الخروج").first.wait_for(state="visible", timeout=10000)

        if mode in ("book", "auto_book"):
            await safe_click(page.get_by_text("حجز الوجبات").first)
            boxes = page.locator("input[type=checkbox]")
            count = await boxes.count()
            for i in range(count):
                box = boxes.nth(i)
                if not await box.is_checked():
                    await box.check()

            save_btn = (
                page.locator("button", has_text="تسجيل الحجز")
                .or_(page.locator("input[type='submit'][value*='تسجيل الحجز']"))
                .or_(page.locator("input[type='button'][value*='تسجيل الحجز']"))
                .or_(page.locator("a", has_text="تسجيل الحجز"))
                .or_(page.get_by_text("تسجيل الحجز", exact=True))
            ).last
            await safe_click(save_btn)
            await page.wait_for_timeout(400)

        await page.unroute("**/*")

        await safe_click(page.get_by_text("طباعة إيصال الحجز").first)
        print_tomorrow = (
            page.locator("button", has_text="طباعة إيصال الغد")
            .or_(page.locator("a", has_text="طباعة إيصال الغد"))
            .or_(page.locator("input[value*='طباعة إيصال الغد']"))
            .or_(page.get_by_text("طباعة إيصال الغد"))
        ).first
        await print_tomorrow.wait_for(state="visible", timeout=10000)

        pages_before = len(ctx.pages)
        async with ctx.expect_page(timeout=4000) as new_page_info:
            await safe_click(print_tomorrow)
            try:
                target_page = await new_page_info.value
            except Exception:
                target_page = ctx.pages[-1] if len(ctx.pages) > pages_before else page

        await target_page.wait_for_load_state("domcontentloaded", timeout=10000)
        try:
            await target_page.wait_for_function(
                "Array.from(document.images).every(i => i.complete)", timeout=4000
            )
        except Exception:
            pass
        await target_page.wait_for_timeout(500)
        return await target_page.screenshot(full_page=True)
    except Exception as exc:
        if "تسجيل الخروج" not in await page.content():
            return None
        raise exc
    finally:
        await ctx.close()


async def _process_jobs(jobs, store, today):
    from playwright.async_api import async_playwright

    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    changed_chats = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--no-zygote",
            ]
        )

        async def worker(chat, mode):
            user = store.get(chat, {})
            if not user.get("id"):
                return
            async with sem:
                try:
                    typing(chat, "upload_photo")
                    shot = await run_booking(browser, user["id"], user["pw"], mode)
                    if shot is None:
                        say(chat, "❌ الرقم القومي أو كلمة المرور غلط. اضغط: تغيير")
                        return

                    caption = (
                        "🧾 إيصال الغد (حجز يومي تلقائي)"
                        if mode == "auto_book"
                        else "🧾 إيصال الغد"
                    )
                    HTTP.post(
                        f"{API}/sendPhoto",
                        data={"chat_id": chat, "caption": caption},
                        files={"photo": ("receipt.png", shot)},
                        timeout=30,
                    )
                    if mode == "auto_book" and user.get("last_auto_date") != today:
                        changed_chats.append(chat)
                except Exception as e:
                    say(chat, f"❌ فشل: {str(e).splitlines()[0][:200]}")
                    print(f"job failed for {chat}: {e}")

        await asyncio.gather(*(worker(chat, mode) for chat, mode in jobs.items()))
        await browser.close()

    return changed_chats


def run():
    store, sha = load_store()
    with open("jobs.json", encoding="utf-8") as f:
        jobs = json.load(f)

    if not jobs:
        return

    today = today_str()
    changed_chats = asyncio.run(_process_jobs(jobs, store, today))

    if changed_chats:
        for chat in changed_chats:
            store[chat] = {**store[chat], "last_auto_date": today}
        save_store(store, sha)


if __name__ == "__main__":
    check() if (len(sys.argv) > 1 and sys.argv[1] == "check") else run()
    
