// بوت حجز الوجبات — Cloudflare Worker (ملف واحد)
// المتغيرات: BOT_TOKEN, ENC_KEY, LOGIN_URL, WEBHOOK_SECRET
// Bindings: USERS (KV)  +  BROWSER (Browser)  أو  CF_ACCOUNT_ID + CF_API_TOKEN
// اختياري: AUTO_HOUR (ساعة بدء الحجز اليومي بتوقيت القاهرة، الافتراضي 0)

const UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36";

const KEYBOARD = {
  inline_keyboard: [
    [{ text: "🍽 حجز وجبة الغد", callback_data: "act:book" }, { text: "🔁 حجز يومي", callback_data: "act:auto_book" }],
    [{ text: "🧾 إيصال الغد", callback_data: "act:print" }, { text: "🧾 إيصال اليوم", callback_data: "act:print_today" }],
    [{ text: "⏭ عدم حجز وجبة الغد فقط", callback_data: "act:skip_tomorrow" }],
    [{ text: "❌ إلغاء حجز الغد", callback_data: "act:cancel" }, { text: "🛑 إيقاف الحجز اليومي", callback_data: "act:stop_auto" }],
    [{ text: "🔑 تغيير بياناتي", callback_data: "act:change" }, { text: "🗑 مسح", callback_data: "act:delete" }],
  ],
};

const CONFIRM = {
  inline_keyboard: [[
    { text: "✅ أيوه ألغِ حجز الغد", callback_data: "act:cancel_yes" },
    { text: "↩️ رجوع", callback_data: "act:cancel_no" },
  ]],
};

const HELP =
  "أهلاً 👋 اختار من الأزرار أو ابعتلي:\n" +
  "• حجز وجبة الغد ← يحجز الإفطار والغداء والعشاء لبكرة ويبعتلك سكرين شوت الإيصال\n" +
  "• حجز يومي ← يحجزلك كل يوم تلقائياً لحد ما تبعت: إيقاف الحجز اليومي\n" +
  "• إيصال الغد ← يطبع إيصال بكرة بس\n" +
  "• إيصال اليوم ← يطبع إيصال النهاردة\n" +
  "• عدم حجز وجبة الغد فقط ← الحجز اليومي يتخطى بكرة بس ويكمل من اللي بعده\n" +
  "• إلغاء حجز الغد ← يلغي حجز بكرة (بعد ما تأكد)\n" +
  "• إيقاف الحجز اليومي ← يوقف الحجز التلقائي\n" +
  "• تغيير ← لتغيير الرقم القومي أو كلمة المرور\n" +
  "• مسح ← يمسح بياناتك";

// عبارات بتظهر مع رسالة الانتظار
const ADHKAR = [
  "اللَّهُمَّ صَلِّ وَسَلِّمْ عَلَى نَبِيِّنَا مُحَمَّدٍ ﷺ",
  "صَلَّى اللَّهُ عَلَيْهِ وَسَلَّمَ ﷺ",
  "سُبْحَانَ اللَّهِ وَبِحَمْدِهِ، سُبْحَانَ اللَّهِ الْعَظِيمِ",
  "سُبْحَانَ اللَّهِ، وَالْحَمْدُ لِلَّهِ، وَلَا إِلَٰهَ إِلَّا اللَّهُ، وَاللَّهُ أَكْبَرُ",
  "أَسْتَغْفِرُ اللَّهَ الْعَظِيمَ وَأَتُوبُ إِلَيْهِ",
  "رَبِّ اغْفِرْ لِي وَتُبْ عَلَيَّ إِنَّكَ أَنْتَ التَّوَّابُ الرَّحِيمُ",
  "لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ",
  "لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ، لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَىٰ كُلِّ شَيْءٍ قَدِيرٌ",
  "حَسْبِيَ اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ عَلَيْهِ تَوَكَّلْتُ وَهُوَ رَبُّ الْعَرْشِ الْعَظِيمِ",
  "اللَّهُمَّ إِنَّكَ عَفُوٌّ تُحِبُّ الْعَفْوَ فَاعْفُ عَنِّي",
];
const dhikr = () => "🤍 " + ADHKAR[Math.floor(Math.random() * ADHKAR.length)];

const ASK =
  "ابعت الرقم القومي (14 رقم) وكلمة المرور في رسالة واحدة، كل واحد في سطر:\n\n" +
  "الرقم القومي\nكلمة المرور\n\n" +
  "هتتمسح رسالتك تلقائياً، وبياناتك بتتحفظ مشفرة ومسألكش تاني.";

const enc = new TextEncoder();

// ---------------- تشفير ----------------
async function aesKey(env) {
  const h = await crypto.subtle.digest("SHA-256", enc.encode(env.ENC_KEY));
  return crypto.subtle.importKey("raw", h, "AES-GCM", false, ["encrypt", "decrypt"]);
}
function toB64(buf) {
  const a = new Uint8Array(buf);
  let s = "";
  for (let i = 0; i < a.length; i += 0x8000) s += String.fromCharCode.apply(null, a.subarray(i, i + 0x8000));
  return btoa(s);
}
function fromB64(s) {
  const bin = atob(s);
  const a = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i);
  return a;
}
async function seal(env, obj) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await aesKey(env), enc.encode(JSON.stringify(obj)));
  const out = new Uint8Array(12 + ct.byteLength);
  out.set(iv);
  out.set(new Uint8Array(ct), 12);
  return toB64(out);
}
async function unseal(env, s) {
  const raw = fromB64(s);
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: raw.slice(0, 12) }, await aesKey(env), raw.slice(12));
  return JSON.parse(new TextDecoder().decode(pt));
}

// ---------------- المستخدمين (KV) ----------------
async function getUser(env, chat) {
  const v = await env.USERS.get("u:" + chat);
  if (!v) return {};
  try {
    return await unseal(env, v);
  } catch {
    return {};
  }
}
const putUser = async (env, chat, u) => env.USERS.put("u:" + chat, await seal(env, u));
const delUser = (env, chat) => env.USERS.delete("u:" + chat);

// ---------------- تيليجرام ----------------
async function tg(env, method, params = {}) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(params),
  });
  return r.json().catch(() => ({}));
}
const say = (env, chat, text, buttons = true) =>
  tg(env, "sendMessage", { chat_id: chat, text, ...(buttons ? { reply_markup: KEYBOARD } : {}) });

async function sendPhoto(env, chat, bytes, caption) {
  const fd = new FormData();
  fd.append("chat_id", chat);
  fd.append("caption", caption);
  fd.append("reply_markup", JSON.stringify(KEYBOARD));
  fd.append("photo", new Blob([bytes], { type: "image/png" }), "receipt.png");
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendPhoto`, { method: "POST", body: fd });
  if (!r.ok) throw new Error("فشل إرسال الصورة: " + r.status);
}

// ---------------- أدوات HTML (من غير مكتبات) ----------------
const ENT = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'", "&#39;": "'", "&#x27;": "'", "&nbsp;": " " };
function unent(s) {
  if (!s.includes("&")) return s;
  return s.replace(/&(?:#(\d+)|#x([0-9a-f]+)|[a-z]+|#39|#x27);/gi, (m, d, h) =>
    d ? String.fromCharCode(+d) : h ? String.fromCharCode(parseInt(h, 16)) : ENT[m.toLowerCase()] || m
  );
}
function attrs(tag) {
  const a = {};
  const body = tag.replace(/^<\s*[\w:-]+/, "").replace(/\/?>$/, "");
  const re = /([^\s"'<>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(body))) a[m[1].toLowerCase()] = unent(m[2] ?? m[3] ?? m[4] ?? "");
  return a;
}
const norm = (s) => unent(s.replace(/<[^>]*>/g, " ")).replace(/\s+/g, " ").trim();
const inputsOf = (html) => (html.match(/<input\b[^>]*>/gi) || []).map(attrs);

function getForm(html) {
  const m = /<form\b[^>]*>/i.exec(html);
  if (!m) return null;
  const end = html.indexOf("</form>", m.index);
  return { open: attrs(m[0]), html: html.slice(m.index, end < 0 ? undefined : end) };
}

function formData(formHtml) {
  const data = {};
  for (const a of inputsOf(formHtml)) {
    if (!a.name) continue;
    const t = (a.type || "text").toLowerCase();
    if (["submit", "button", "image", "reset", "file"].includes(t)) continue;
    if (t === "checkbox" || t === "radio") {
      if ("checked" in a) data[a.name] = a.value ?? "on";
      continue;
    }
    data[a.name] = a.value ?? "";
  }
  for (const m of formHtml.matchAll(/<select\b[^>]*>[\s\S]*?<\/select>/gi)) {
    const sa = attrs(m[0].match(/<select\b[^>]*>/i)[0]);
    if (!sa.name) continue;
    const opts = [...m[0].matchAll(/<option\b[^>]*>/gi)].map((o) => attrs(o[0]));
    const pick = opts.find((o) => "selected" in o) || opts[0];
    data[sa.name] = pick ? pick.value ?? "" : "";
  }
  return data;
}

function findControl(html, label) {
  for (const a of inputsOf(html)) {
    const t = (a.type || "").toLowerCase();
    if ((t === "submit" || t === "button") && (a.value || "").includes(label)) return { kind: "input", a };
  }
  for (const m of html.matchAll(/<button\b[^>]*>([\s\S]*?)<\/button>/gi)) {
    if (norm(m[1]).includes(label)) return { kind: "button", a: attrs(m[0].match(/<button\b[^>]*>/i)[0]) };
  }
  for (const m of html.matchAll(/<a\b[^>]*>([\s\S]*?)<\/a>/gi)) {
    if (norm(m[1]).includes(label)) return { kind: "a", a: attrs(m[0].match(/<a\b[^>]*>/i)[0]) };
  }
  return null;
}

// ---------------- جلسة موقع الجامعة ----------------
class Site {
  constructor() {
    this.jar = {};
    this.url = "";
    this.html = "";
  }
  cookieHeader() {
    return Object.entries(this.jar).map(([k, v]) => `${k}=${v}`).join("; ");
  }
  absorb(res) {
    const list = res.headers.getSetCookie ? res.headers.getSetCookie() : [];
    for (const c of list) {
      const kv = c.split(";")[0];
      const i = kv.indexOf("=");
      if (i <= 0) continue;
      const k = kv.slice(0, i).trim();
      const v = kv.slice(i + 1).trim();
      if (v === "" || /expires=Thu, 01 Jan 1970/i.test(c)) delete this.jar[k];
      else this.jar[k] = v;
    }
  }
  decode(buf, ct) {
    let cs = (/charset=["']?([\w-]+)/i.exec(ct) || [])[1];
    if (!cs) cs = (/charset=["']?([\w-]+)/i.exec(new TextDecoder("latin1").decode(buf.slice(0, 2048))) || [])[1] || "utf-8";
    try {
      return new TextDecoder(cs).decode(buf);
    } catch {
      return new TextDecoder("utf-8").decode(buf);
    }
  }
  // طلب عام (بيمشي ورا التحويلات ويحفظ الكوكيز)
  async request(url, init = {}) {
    let method = init.method || "GET";
    let body = init.body;
    for (let i = 0; i < 6; i++) {
      const headers = { "user-agent": UA, "accept-language": "ar,en;q=0.8", cookie: this.cookieHeader() };
      if (this.url) headers.referer = this.url;
      if (body) headers["content-type"] = "application/x-www-form-urlencoded";
      const res = await fetch(url, { method, body, redirect: "manual", headers });
      this.absorb(res);
      if ([301, 302, 303, 307, 308].includes(res.status)) {
        const loc = res.headers.get("location");
        if (!loc) throw new Error("تحويل من غير مكان");
        url = new URL(loc, url).href;
        if (res.status !== 307 && res.status !== 308) {
          method = "GET";
          body = undefined;
        }
        continue;
      }
      const buf = await res.arrayBuffer();
      const ct = res.headers.get("content-type") || "";
      return { ok: res.ok, status: res.status, buf, ct, url };
    }
    throw new Error("تحويلات كتير");
  }
  async page(url, init) {
    const r = await this.request(url, init);
    if (!r.ok) throw new Error(`الموقع رد بـ HTTP ${r.status}`);
    this.html = this.decode(r.buf, r.ct);
    this.url = r.url;
  }
  async post(over) {
    const form = getForm(this.html);
    if (!form) throw new Error("مفيش فورم في الصفحة");
    const data = { ...formData(form.html), ...over };
    for (const k of Object.keys(data)) if (data[k] === null) delete data[k];
    const action = new URL(form.open.action || this.url, this.url).href;
    return this.page(action, { method: "POST", body: new URLSearchParams(data).toString() });
  }
  async click(label, extra = {}) {
    const ctl = findControl(this.html, label);
    if (!ctl) throw new Error("مش لاقي زرار: " + label);
    const a = ctl.a;
    const oc = a.onclick || "";
    const pb = /__doPostBack\('([^']*)','([^']*)'\)/.exec((a.href || "") + oc);
    if (pb) return this.post({ __EVENTTARGET: pb[1], __EVENTARGUMENT: pb[2], ...extra });
    if (ctl.kind === "a") {
      const href = a.href || "";
      if (href && href !== "#" && !/^javascript/i.test(href)) return this.page(new URL(href, this.url).href);
      throw new Error("زرار مش مدعوم: " + label);
    }
    const loc = /(?:location\.href|window\.location(?:\.href)?)\s*=\s*['"]([^'"]+)['"]/.exec(oc);
    if (loc) return this.page(new URL(loc[1], this.url).href);
    return this.post({ ...(a.name ? { [a.name]: a.value ?? "" } : {}), ...extra });
  }
}

// الصفحة النهائية: نحمّل الصور (QR) والـ CSS بجلسة الدخول عشان تظهر في السكرين شوت
async function prepareHtml(site) {
  let html = site.html;
  for (const m of [...html.matchAll(/<link\b[^>]*>/gi)].filter((x) => /stylesheet/i.test(x[0])).slice(0, 3)) {
    const href = attrs(m[0]).href;
    if (!href) continue;
    try {
      const r = await site.request(new URL(href, site.url).href);
      if (r.ok) html = html.replace(m[0], `<style>${site.decode(r.buf, r.ct)}</style>`);
    } catch {}
  }
  for (const m of [...html.matchAll(/<img\b[^>]*>/gi)].slice(0, 8)) {
    const src = attrs(m[0]).src;
    if (!src || src.startsWith("data:")) continue;
    try {
      const r = await site.request(new URL(src, site.url).href);
      const ct = r.ct.split(";")[0];
      if (r.ok && ct.startsWith("image")) {
        const tag = m[0].replace(/\bsrc\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/i, `src="data:${ct};base64,${toB64(r.buf)}"`);
        html = html.replace(m[0], tag);
      }
    } catch {}
  }
  return html;
}

// ---------------- الحجز ----------------
async function bookFlow(env, nid, pw, mode) {
  const s = new Site();
  await s.page(env.LOGIN_URL);
  const form = getForm(s.html);
  if (!form) throw new Error("مش لاقي صفحة تسجيل الدخول");
  const ins = inputsOf(form.html);
  const pwd = ins.find((a) => (a.type || "").toLowerCase() === "password");
  const txt = ins.find((a) => a.name && ["text", ""].includes((a.type || "text").toLowerCase()));
  if (!pwd || !txt) throw new Error("مش لاقي خانات الدخول");
  await s.click("تسجيل الدخول", { [txt.name]: nid, [pwd.name]: pw });
  if (!s.html.includes("تسجيل الخروج")) return { bad: true };

  if (mode === "book" || mode === "auto_book") {
    await s.click("حجز الوجبات");
    const f = getForm(s.html);
    const boxes = {};
    for (const a of inputsOf(f ? f.html : s.html)) {
      if ((a.type || "").toLowerCase() === "checkbox" && a.name && !("disabled" in a)) boxes[a.name] = a.value ?? "on";
    }
    await s.click("تسجيل الحجز", boxes);
  }
  if (mode === "cancel") {
    await s.click("حجز الوجبات");
    const f = getForm(s.html);
    const over = {};
    for (const a of inputsOf(f ? f.html : s.html)) {
      if ((a.type || "").toLowerCase() === "checkbox" && a.name) over[a.name] = null; // شيل العلامات
    }
    await s.click("تسجيل الحجز", over);
  }
  await s.click("طباعة إيصال الحجز");
  await s.click(mode === "print_today" ? "طباعة إيصال اليوم" : "طباعة إيصال الغد");
  const none = s.html.includes("لا يوجد حجز");
  if (mode === "cancel") return { bad: false, cancelled: none };
  return { bad: false, none, html: none ? "" : await prepareHtml(s), url: s.url };
}

async function screenshot(env, html, baseUrl) {
  const base = `<base href="${baseUrl}">`;
  html = /<head[^>]*>/i.test(html) ? html.replace(/<head[^>]*>/i, (m) => m + base) : base + html;
  const body = {
    html,
    viewport: { width: 480, height: 900, deviceScaleFactor: 2 },
    screenshotOptions: { fullPage: true, type: "png" },
    gotoOptions: { waitUntil: "networkidle0", timeout: 20000 },
  };
  let res;
  if (env.BROWSER && env.BROWSER.quickAction) {
    res = await env.BROWSER.quickAction("screenshot", body);
  } else if (env.CF_ACCOUNT_ID && env.CF_API_TOKEN) {
    for (const p of ["browser-rendering", "browser-run"]) {
      res = await fetch(`https://api.cloudflare.com/client/v4/accounts/${env.CF_ACCOUNT_ID}/${p}/screenshot`, {
        method: "POST",
        headers: { authorization: `Bearer ${env.CF_API_TOKEN}`, "content-type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.status !== 404) break;
    }
  } else {
    throw new Error("ضيف Browser binding اسمه BROWSER أو CF_ACCOUNT_ID و CF_API_TOKEN");
  }
  if (!res.ok) throw new Error(`فشل السكرين شوت (${res.status}): ${(await res.text()).slice(0, 120)}`);
  return res.arrayBuffer();
}

const cairoDate = () =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
const cairoHour = () =>
  Number(new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Cairo", hour: "2-digit", hourCycle: "h23" }).format(new Date()));

// تاريخ بكرة بتوقيت القاهرة (YYYY-MM-DD)
const cairoTomorrow = () => {
  const [y, m, d] = cairoDate().split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
};

// بيرجّع: "ok" | "bad" (بيانات غلط) | "fail"
async function runJob(env, chat, mode, userObj) {
  const lock = "lock:" + chat;
  if (await env.USERS.get(lock)) {
    await say(env, chat, "⏳ في طلب شغال لسه، استنى ثواني.\n\n" + dhikr(), false);
    return "fail";
  }
  await env.USERS.put(lock, "1", { expirationTtl: 90 });
  try {
    const user = userObj || (await getUser(env, chat));
    if (!user.id) return "fail";
    await say(env, chat, "⏳ جاري التنفيذ...\n\n" + dhikr(), false);
    const r = await bookFlow(env, user.id, user.pw, mode);
    if (r.bad) {
      await say(env, chat, "❌ الرقم القومي أو كلمة المرور غلط. اضغط: تغيير");
      return "bad";
    }
    if (mode === "cancel") {
      if (r.cancelled) {
        await say(env, chat, "✅ اتلغى حجز الغد." + (user.auto_book ? "\n🔁 الحجز اليومي لسه شغال وهيحجز لبكرة اللي بعده." : ""));
        return "ok";
      }
      await say(env, chat, "❌ الإلغاء ماتمش والحجز لسه موجود (ممكن الميعاد خلص). جرب من الموقع: تعديل أو إلغاء حجز.");
      return "fail";
    }
    if (r.none) {
      await say(
        env,
        chat,
        mode === "print_today"
          ? "❌ مفيش حجز ليوم النهارده."
          : mode === "print"
          ? "❌ مفيش حجز لبكرة لسه. دوس: حجز وجبة الغد"
          : "❌ الحجز ماتمش (ممكن الميعاد خلص أو الحجز مقفول). جرب تاني."
      );
      return "fail";
    }
    const png = await screenshot(env, r.html, r.url);
    await sendPhoto(
      env,
      chat,
      png,
      mode === "auto_book" ? "🧾 إيصال الغد (حجز يومي تلقائي)\n\n" + dhikr() : mode === "print_today" ? "🧾 إيصال اليوم" : "🧾 إيصال الغد"
    );
    return "ok";
  } catch (e) {
    await say(env, chat, "❌ فشل: " + String(e && e.message ? e.message : e).slice(0, 220));
    return "fail";
  } finally {
    await env.USERS.delete(lock);
  }
}

async function markAuto(env, chat) {
  const u = await getUser(env, chat);
  u.last_auto_date = cairoDate();
  await putUser(env, chat, u);
}

// ---------------- الأوامر ----------------
const normAr = (t) => t.replace(/[إأآ]/g, "ا").trim();

async function doAction(env, chat, action) {
  const user = await getUser(env, chat);
  const ask = async (pending) => {
    await putUser(env, chat, { ...user, pending });
    await say(env, chat, ASK, false);
  };
  if (action === "stop_auto") {
    if (user.auto_book !== false) await putUser(env, chat, { ...user, auto_book: false });
    return say(env, chat, "🛑 تم إيقاف الحجز اليومي التلقائي. لو حبيت ترجعه اضغط: حجز يومي");
  }
  if (action === "auto_book") {
    if (!user.id) return ask("auto_book");
    const u = { ...user, auto_book: true };
    delete u.skip_for;
    await putUser(env, chat, u);
    await say(env, chat, "🔁 تمام ✅ تم تفعيل الحجز اليومي التلقائي، وجاري التنفيذ الآن.\n\n" + dhikr(), false);
    if ((await runJob(env, chat, "auto_book", u)) === "ok") await markAuto(env, chat);
    return;
  }
  if (action === "book" || action === "print" || action === "print_today") {
    if (!user.id) return ask(action);
    return runJob(env, chat, action, user);
  }
  if (action === "skip_tomorrow") {
    if (!user.auto_book)
      return say(env, chat, "الحجز اليومي مش مفعّل أصلاً، فمش هيتحجز حاجة تلقائي. لو حجزت بإيدك وعايز تلغي: دوس ❌ إلغاء حجز الغد.");
    const u = { ...user, skip_for: cairoTomorrow() };
    await putUser(env, chat, u);
    await say(env, chat, "⏭ تمام، مش هيتحجز لك وجبة الغد. الحجز اليومي هيكمل من اللي بعده 🔁", false);
    await runJob(env, chat, "cancel", u); // لو كان اتحجز فعلاً قبل كده نشيله
    return;
  }
  if (action === "cancel") {
    if (!user.id) return say(env, chat, "مفيش بيانات محفوظة. دوس: حجز وجبة الغد وسجّل بياناتك الأول.");
    return tg(env, "sendMessage", { chat_id: chat, text: "متأكد إنك عايز تلغي حجز الغد؟ ❌", reply_markup: CONFIRM });
  }
  if (action === "cancel_no") return say(env, chat, "تمام، محصلش إلغاء 👍");
  if (action === "cancel_yes") {
    if (!user.id) return;
    // لو الحجز اليومي شغال: نعتبر النهارده خلص عشان ميرجعش يحجز تاني بعد الإلغاء
    if ((await runJob(env, chat, "cancel", user)) === "ok" && user.auto_book) await markAuto(env, chat);
    return;
  }
  if (action === "change") return ask("change");
  if (action === "delete") {
    await delUser(env, chat);
    return say(env, chat, "🗑 ات
