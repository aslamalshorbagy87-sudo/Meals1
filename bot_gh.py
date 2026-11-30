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

HELP = ("أهلاً 👋 ابعتلي:\n"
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


# ---------- تيليجرام ----------
def tg(method, **kw):
    return requests.post(f"{API}/{method}", data=kw, timeout=60).json()


def say(chat, text):
    tg("sendMessage", chat_id=chat, text=text)


# ---------- تخزين مشفر في ريبو Private ----------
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


# ---------- الخطوة 1: قراءة الرسائل ----------
def check():
    store, sha = load_store()
    updates = tg("getUpdates", timeout=0).get("result", [])
    jobs, changed, last = {}, False, None

    for u in updates:
        last = u["update_id"]
        m = u.get("message")
        if not m or m.get("chat", {}).get("type") != "private":
            continue
        chat = str(m["chat"]["id"])
        text = (m.get("text") or "").strip()
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        user = store.get(chat, {})

        # رسالة بيانات الدخول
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
                else:
                    say(chat, "✅ اتحفظت. ابعت: احجز أو حجز يومي أو اطبع")
            else:
                say(chat, "الرقم القومي لازم يكون 14 رقم. جرب تاني.")
            continue

        if "الغاء حجز" in text or "إلغاء حجز" in text or "الغاء الحجز" in text or "إلغاء الحجز" in text:
            store[chat] = {**user, "auto_book": False}
            changed = True
            say(chat, "🛑 تم إيقاف الحجز اليومي التلقائي. لو حبيت ترجعه ابعت: حجز يومي")
        elif "حجز يومي" in text or "احجز كل يوم" in text:
            if user.get("id"):
                store[chat] = {**user, "auto_book": True}
                changed = True
                jobs[chat] = "auto_book"
                say(chat, "🔁 تمام ✅ تم تفعيل الحجز اليومي التلقائي، وهبدأ أحجزلك وابعتلك الإيصال دلوقتي.")
            else:
                store[chat] = {**user, "pending": "auto_book"}
                changed = True
                say(chat, ASK)
        elif "احجز" in text or "اطبع" in text:
            act = "book" if "احجز" in text else "print"
            if user.get("id"):
                jobs[chat] = act
                say(chat, "تمام ✅ في الدور، هيجيلك الإيصال قريب ،استغل الوقت يا صديقي وصلِّ على النبي")
            else:
                store[chat] = {**user, "pending": act}
                changed = True
                say(chat, ASK)
        elif "تغيير" in text:
            store[chat] = {**user, "pending": "change"}
            changed = True
            say(chat, ASK)
        elif "مسح" in text:
            store.pop(chat, None)
            changed = True
            say(chat, "🗑 اتمسحت بياناتك.")
        else:
            say(chat, HELP)

    # إضافة المهام اليومية التلقائية للمستخدمين المفعلين (مرة واحدة في اليوم)
    today = today_str()
    for chat, user in store.items():
        if user.get("auto_book") and user.get("id") and user.get("last_auto_date") != today:
            if chat not in jobs:
                jobs[chat] = "auto_book"

    if changed:
        save_store(store, sha)
    if last is not None:
        tg("getUpdates", offset=last + 1, timeout=0)  # علّم الرسائل إنها اتقرت

    with open("jobs.json", "w") as f:
        json.dump(jobs, f)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"has_work={'true' if jobs else 'false'}\n")


# ---------- الخطوة 2: التنفيذ بمتصفح حقيقي ----------
async def run_booking(nid, pw, mode):
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await browser.new_context(viewport={"width": 480, "height": 900},
                                        device_scale_factor=2)
        page = await ctx.new_page()
        page.set_default_timeout(20000)
        try:
            await page.goto(os.environ["LOGIN_URL"])
            await page.get_by_placeholder("الرقم القومي").fill(nid)
            await page.get_by_placeholder("كلمة المرور").fill(pw)

            login_btn = page.locator(
                "button:has-text('تسجيل الدخول'), "
                "input[type='submit'][value*='تسجيل الدخول'], "
                "input[type='button'][value*='تسجيل الدخول']"
            ).last
            await login_btn.click()
            await page.wait_for_load_state("networkidle")

            if await page.get_by_text("تسجيل الخروج").count() == 0:
                return None  # بيانات غلط

            if mode in ("book", "auto_book"):
                await page.get_by_text("حجز الوجبات").first.click()
                await page.wait_for_load_state("networkidle")
                boxes = page.locator("input[type=checkbox]")
                for i in range(await boxes.count()):
                    await boxes.nth(i).check()
                await page.get_by_role("button", name="تسجيل الحجز", exact=True).click()
                await page.wait_for_load_state("networkidle")

            await page.get_by_text("طباعة إيصال الحجز").first.click()
            await page.wait_for_load_state("networkidle")
            await page.get_by_text("طباعة إيصال الغد").click()
            await page.wait_for_timeout(2000)

            last = ctx.pages[-1]
            await last.wait_for_load_state("networkidle")
            try:
                await last.wait_for_function(
                    "Array.from(document.images).every(i => i.complete)", timeout=10000)
            except Exception:
                pass
            await last.wait_for_timeout(2000)  # وقت لرسم QR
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
                say(chat, "❌ الرقم القومي أو كلمة المرور غلط. ابعت: تغيير")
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
            print("job failed")  # من غير تفاصيل عشان اللوجز عامة

    if store_changed:
        save_store(store, sha)


if __name__ == "__main__":
    check() if sys.argv[1] == "check" else run()
            
