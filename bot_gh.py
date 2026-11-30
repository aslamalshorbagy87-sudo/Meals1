import asyncio
import base64
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

import requests
from cryptography.fernet import Fernet

BOT_TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DATA_REPO = os.environ.get("DATA_REPO", "")   # مثال: username/meals-data (ريبو Private)
DATA_PAT = os.environ.get("DATA_PAT", "")
FERNET = Fernet(base64.urlsafe_b64encode(
    hashlib.sha256(os.environ.get("ENC_KEY", "x").encode()).digest()))

CAIRO_TZ = timezone(timedelta(hours=2))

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

HELP = ("أهلاً 👋 اختار من الأزرار أو ابعتلي:\n"
        "• احجز ← يحجز الإفطار والغداء والعشاء لبكرة ويبعتلك سكرين شوت الإيصال\n"
        "• حجز يومي ← يحجزلك ويبعتلك الإيصال كل يوم تلقائياً لحد ما تبعت: الغاء حجز\n"
        "• الغاء حجز ← يوقف الحجز اليومي التلقائي\n"
        "• اطبع ← يطبع إيصال الغد بس\n"
        "• تغيير ← لتغيير الرقم القومي أو كلمة المرور\n"
        "• مسح ← يمسح بياناتك\n\n"
        "⏱ الرد بيتأخر من 5 لـ 15 دقيقة.")
ASK = ("ابعت الرقم القومي (14 رقم) وكلمة المرور في رسالة واحدة، كل واحد في سطر:\n\n"
       "الرقم القومي\nكلمة المرور\n\n"
       "هتتمسح رسالتك تلقائياً، وبياناتك بتتحفظ مشفرة ومسألكش تاني.")


def tg(method, **kw):
    return requests.post(f"{API}/{method}", data=kw, timeout=60).json()


def say(chat, text, with_buttons=True):
    payload = {"chat_id": chat, "text": text}
    if with_buttons:
        payload["reply_markup"] = json.dumps(KEYBOARD)
    tg("sendMessage", **payload)


def _gh(method, body=None):
    return requests.request(
        method, f"https://api.github.com/repos/{DATA_REPO}/contents/users.bin",
        headers={"Authorization": f"Bearer {DATA_PAT}",
                 "Accept": "application/vnd.github+json"},
        json=body, timeout=30)


def load_store():
    r = _gh("GET")
    if r.status_code == 404:
        return {}, None
    r.raise_for_status()
    j = r.json()
    return json.loads(FERNET.decrypt(base64.b64decode(j["content"]))), j["sha"]


def save_store(data, sha):
    body = {"message": "update",
            "content": base64.b64encode(FERNET.encrypt(json.dumps(data).encode())).decode()}
    if sha:
        body["sha"] = sha
    _gh("PUT", body).raise_for_status()


def today_str():
    return datetime.now(CAIRO_TZ).strftime("%Y-%m-%d")


def handle_action(action, chat, user, store, jobs):
    changed = False

    if action == "stop_auto":
        store[chat] = {**user, "auto_book": False}
        changed = True
        say(chat, "🛑 تم إيقاف الحجز اليومي التلقائي. لو حبيت ترجعه اضغط: حجز يومي")
    elif action == "auto_book":
        if user.get("id"):
            store[chat] = {**user, "auto_book": True}
            changed = True
            jobs[chat] = "auto_book"
            say(chat, "🔁 تمام ✅ تم تفعيل الحجز اليومي التلقائي، وهبدأ أحجزلك وابعتلك الإيصال دلوقتي.")
        else:
            store[chat] = {**user, "pending": "auto_book"}
            changed = True
            say(chat, ASK, with_buttons=False)
    elif action in ("book", "print"):
        if user.get("id"):
            jobs[chat] = action
            say(chat, "تمام ✅ في الدور، هيجيلك الإيصال قريب ،استغل الوقت يا صديقي وصلِّ على النبي")
        else:
            store[chat] = {**user, "pending": action}
            changed = True
            say(chat, ASK, with_buttons=False)
    elif action == "change":
        store[chat] = {**user, "pending": "change"}
        changed = True
        say(chat, ASK, with_buttons=False)
    elif action == "delete":
        store.pop(chat, None)
        changed = True
        say(chat, "🗑 اتمسحت بياناتك.")

    return changed


def check():
    store, sha = load_store()
    updates = tg("getUpdates", timeout=0).get("result", [])
    jobs, changed, last = {}, False, None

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
        text = (m.get("text") or "").strip()
        lines = [l.strip() for l in text.splitlines() if l.strip()]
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
                    say(chat, "✅ اتحفظت بياناتك وجاري التنفيذ دلوقتي.")
                else:
                    say(chat, "✅ اتحفظت. اختار من الأزرار:")
            else:
                say(chat, "الرقم القومي لازم يكون 14 رقم. جرب تاني.", with_buttons=False)
            continue

        if "الغاء حجز" in text or "إلغاء حجز" in text or "الغاء الحجز" in text or "إلغاء الحجز" in text:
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

    today = today_str()
    for chat, user in store.items():
        if user.get("auto_book") and user.get("id") and user.get("last_auto_date") != today:
            if chat not in jobs:
                jobs[chat] = "auto_book"

    if changed:
        save_store(store, sha)
    if last is not None:
        tg("getUpdates", offset=last + 1, timeout=0)

    with open("jobs.json", "w") as f:
        json.dump(jobs, f)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"has_work={'true' if jobs else 'false'}\n")


async def safe_click(locator, timeout=15000):
    target = locator.first
    await target.scroll_into_view_if_needed(timeout=timeout)
    try:
        await target.click(timeout=timeout)
    except Exception:
        await target.click(force=True, timeout=10000)


async def run_booking(nid, pw, mode):
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await browser.new_context(viewport={"width": 480, "height": 900},
                                        device_scale_factor=2)
        page = await ctx.new_page()
        page.set_default_timeout(25000)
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
            await page.wait_for_load_state("networkidle")

            if await page.get_by_text("تسجيل الخروج").count() == 0:
                return None

            if mode in ("book", "auto_book"):
                await safe_click(page.get_by_text("حجز الوجبات").first)
                await page.wait_for_load_state("networkidle")
                boxes = page.locator("input[type=checkbox]")
                for i in range(await boxes.count()):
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
                await page.wait_for_load_state("networkidle")

            await safe_click(page.get_by_text("طباعة إيصال الحجز").first)
            await page.wait_for_load_state("networkidle")

            print_tomorrow = (
                page.locator("button", has_text="طباعة إيصال الغد")
                .or_(page.locator("a", has_text="طباعة إيصال الغد"))
                .or_(page.locator("input[value*='طباعة إيصال الغد']"))
                .or_(page.get_by_text("طباعة إيصال الغد"))
            ).first

            pages_before = len(ctx.pages)
            await safe_click(print_tomorrow)
            await page.wait_for_timeout(2000)

            last = ctx.pages[-1] if len(ctx.pages) > pages_before else page
            await last.wait_for_load_state("networkidle")
            try:
                await last.wait_for_function(
                    "Array.from(document.images).every(i => i.complete)", timeout=10000)
            except Exception:
                pass
            await last.wait_for_timeout(2000)
            return await last.screenshot(full_page=True)
        finally:
            await browser.close()


def run():
    store, sha = load_store()
    with open("jobs.json") as f:
        jobs = json.load(f)

    today = today_str()
    store_changed = False

    for chat, mode in jobs.items():
        user = store.get(chat, {})
        if not user.get("id"):
            continue
        try:
            shot = asyncio.run(run_booking(user["id"], user["pw"], mode))
            if shot is None:
                say(chat, "❌ الرقم القومي أو كلمة المرور غلط. اضغط: تغيير")
            else:
                caption = "🧾 إيصال الغد (حجز يومي تلقائي)" if mode == "auto_book" else "🧾 إيصال الغد"
                requests.post(f"{API}/sendPhoto",
                              data={"chat_id": chat, "caption": caption},
                              files={"photo": ("receipt.png", shot)}, timeout=60)
                if mode == "auto_book" and user.get("last_auto_date") != today:
                    store[chat] = {**user, "last_auto_date": today}
                    store_changed = True
        except Exception as e:
            say(chat, f"❌ فشل: {str(e).splitlines()[0][:200]}")
            print("job failed")

    if store_changed:
        save_store(store, sha)


if __name__ == "__main__":
    check() if sys.argv[1] == "check" else run()
                    
