import asyncio
import contextvars
import html
import json
import logging
import os
import re
import uuid

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

BOT_TOKEN = os.environ["BOT_TOKEN"]      # @BotFather se milega
OWNER_ID = int(os.environ["OWNER_ID"])   # aapki Telegram numeric ID
DB_FILE = os.environ.get("DB_FILE", "stock.json")  # Railway Volume: /data/stock.json
OWNER_USERNAME = "JACK_API18"
MAX_PER_REQUEST = 20                     # normal user ke liye ek baar me max files

CATS = ["HK", "USA", "MALAY", "KO"]
CTCS = ["50", "100"]

# mode: "100" = 100 CTC, "50S" = 50 CTC SIS CREATE, "50G" = 50 CTC WITH GROUP
MODE_LABEL = {
    "100": "100 CTC",
    "50S": "50 CTC - SIS CREATE",
    "50G": "50 CTC - WITH GROUP",
}
# kis mode me group link bhi chahiye (baaki me sirf screenshot)
NEEDS_LINK = {"100": True, "50S": True, "50G": False}

LINK_RE = re.compile(r"https?://(?:chat\.whatsapp\.com|t\.me|telegram\.me)/\S+", re.I)

BTN_HELP = "❓ Help"
BTN_OWNER = "👤 Owner"
BTN_STOCK = "📦 Stock"

BTN_PANEL = "🛠 Owner Panel"
BTN_USER_MODE = "🔁 User Mode"
BTN_STOP = "🛑 Stop Adding"

USER_ROWS = [
    ["HK", "USA"],
    ["MALAY", "KO"],
    [BTN_HELP, BTN_OWNER],
    [BTN_STOCK],
]

# Owner keyboard: ek tap me category chuno, phir .vcf files bhejte jao
OWNER_ROWS = [
    [f"➕ {c} 50" for c in CATS[:2]] + [f"➕ {c} 100" for c in CATS[:2]],
    [f"➕ {c} 50" for c in CATS[2:]] + [f"➕ {c} 100" for c in CATS[2:]],
    [BTN_STOCK, BTN_STOP],
    [BTN_USER_MODE, BTN_HELP],
]

# Owner abhi user mode me hai ya panel me (sirf ek owner hai)
OWNER_USER_MODE = False
CURRENT_UID = contextvars.ContextVar("current_uid", default=None)


def kb():
    """Jo user abhi message bhej raha hai uske hisaab se keyboard."""
    if CURRENT_UID.get() == OWNER_ID:
        if OWNER_USER_MODE:
            return ReplyKeyboardMarkup(USER_ROWS + [[BTN_PANEL]], resize_keyboard=True)
        return ReplyKeyboardMarkup(OWNER_ROWS, resize_keyboard=True)
    return ReplyKeyboardMarkup(USER_ROWS, resize_keyboard=True)


async def track_user(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    CURRENT_UID.set(user.id if user else None)

CTC_MENU = InlineKeyboardMarkup(
    [[
        InlineKeyboardButton("50 CTC", callback_data="ctc:50"),
        InlineKeyboardButton("100 CTC", callback_data="ctc:100"),
    ]]
)

MODE_MENU = InlineKeyboardMarkup(
    [[
        InlineKeyboardButton("SIS CREATE", callback_data="mode:S"),
        InlineKeyboardButton("WITH GROUP", callback_data="mode:G"),
    ]]
)

COUNT_MENU = InlineKeyboardMarkup(
    [[
        InlineKeyboardButton("1", callback_data="n:1"),
        InlineKeyboardButton("5", callback_data="n:5"),
        InlineKeyboardButton("10", callback_data="n:10"),
        InlineKeyboardButton("20", callback_data="n:20"),
    ]]
)

HELP_TEXT = (
    "❓ *Files kaise lein? (Tutorial)*\n\n"
    "1️⃣ Neeche se country button dabao: *HK*, *USA*, *MALAY* ya *KO*\n"
    "2️⃣ Type chuno: *100 CTC* ya *50 CTC*\n"
    "     • 50 CTC me aur chuno: *SIS CREATE* ya *WITH GROUP*\n"
    "3️⃣ Kitni files chahiye? Button (1 / 5 / 10 / 20) dabao ya number type karo, jaise `7`\n"
    "4️⃣ Bot VCF files bhejega. Har file ke neeche *Complete* aur *Cancel* button hoga\n"
    "5️⃣ File apne contacts me import karke kaam poora karo\n\n"
    "✅ *Complete / Submit* dabane ke baad:\n"
    "     • 100 CTC aur 50 CTC SIS CREATE: pehle *screenshot*, phir *group link* bhejo\n"
    "     • 50 CTC WITH GROUP: sirf *screenshot* bhejo (link nahi)\n\n"
    "❌ *Cancel* dabaoge to file wapas stock me chali jayegi.\n\n"
    f"Ek baar me max {MAX_PER_REQUEST} files milti hain. Ek file ek hi bande ko di jati hai.\n"
    "Koi dikkat ho to *Owner* button dabake owner se baat karo."
)


# ---------- storage ----------

def load():
    data = {}
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data = raw
    data.setdefault("stock", {})
    data.setdefault("taken", {})
    for c in CATS:
        for t in CTCS:
            data["stock"].setdefault(f"{c}:{t}", [])
    return data


def save(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)


def is_owner_id(uid) -> bool:
    return uid == OWNER_ID


def parse_target(text: str):
    m = re.match(r"^\s*(HK|USA|MALAY|KO)\s*[-_ ]?\s*(50|100)\s*$", (text or "").upper())
    return f"{m.group(1)}:{m.group(2)}" if m else None


def _fetch_group_name(url: str):
    """Group link ke page se name nikalne ki koshish (best effort)."""
    try:
        import urllib.request

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                )
            },
        )
        with urllib.request.urlopen(req, timeout=8) as r:
            body = r.read(300000).decode("utf-8", "ignore")
        patterns = [
            r'<meta[^>]+property=["\']og:title["\'][^>]*content=["\']([^"\']*)["\']',
            r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*property=["\']og:title["\']',
        ]
        for p in patterns:
            m = re.search(p, body, re.I)
            if m:
                name = html.unescape(m.group(1)).strip()
                if name and name.lower() not in ("whatsapp group invite", "whatsapp"):
                    return name
    except Exception as e:  # noqa: BLE001
        logging.warning("group name fetch failed: %s", e)
    return None


def user_label(user) -> str:
    name = user.full_name or "User"
    uname = f" (@{user.username})" if user.username else ""
    return f"{name}{uname} | ID: {user.id}"


# ---------- distribution ----------

async def distribute(message, user, cat: str, ctc: str, mode: str, n: int):
    if n < 1:
        await message.reply_text("Number 1 ya usse zyada hona chahiye.", reply_markup=kb())
        return
    if not is_owner_id(user.id):
        n = min(n, MAX_PER_REQUEST)

    key = f"{cat}:{ctc}"
    data = load()
    stock = data["stock"][key]
    if not stock:
        await message.reply_text(
            f"{cat} {ctc} CTC ka stock abhi khali hai.", reply_markup=kb()
        )
        return

    n = min(n, len(stock))
    batch, rest = stock[:n], stock[n:]
    failed = []
    sent = 0
    for item in batch:
        rid = uuid.uuid4().hex[:8]
        markup = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("✅ Complete / Submit", callback_data=f"done:{rid}"),
                InlineKeyboardButton("❌ Cancel", callback_data=f"cancel:{rid}"),
            ]]
        )
        try:
            sent_msg = await message.reply_document(
                item["file_id"],
                caption=f"{cat} | {MODE_LABEL[mode]}\n📄 {item['name']}",
                reply_markup=markup,
            )
        except Exception as e:  # noqa: BLE001
            logging.warning("send failed: %s", e)
            failed.append(item)
            continue
        data["taken"][rid] = {
            "file": item,
            "key": key,
            "cat": cat,
            "ctc": ctc,
            "mode": mode,
            "user_id": user.id,
            "user": user_label(user),
            "chat_id": sent_msg.chat_id,
            "msg_id": sent_msg.message_id,
            "status": "taken",
        }
        sent += 1

    data["stock"][key] = failed + rest  # jo nahi gayi wo stock me hi rahengi
    save(data)
    await message.reply_text(
        f"✅ {sent} file(s) bhej di.\nKaam poora hone par file ke neeche *Complete / Submit* dabao. "
        "Cancel karoge to file wapas stock me chali jayegi.\n"
        f"{cat} {ctc} CTC me bacha hua stock: {len(data['stock'][key])}",
        parse_mode="Markdown",
        reply_markup=kb(),
    )


# ---------- commands ----------

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text(
        "Namaste! 👋 Neeche se country chuno aur VCF files lo.\nHelp button me poora tutorial hai.",
        reply_markup=kb(),
    )


async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT, parse_mode="Markdown", reply_markup=kb())


async def owner_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton(f"💬 @{OWNER_USERNAME}", url=f"https://t.me/{OWNER_USERNAME}")]]
    )
    await update.message.reply_text(f"👤 Owner: @{OWNER_USERNAME}", reply_markup=markup)


async def stock_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    data = load()
    lines = []
    for c in CATS:
        lines.append(f"{c}: 50 CTC = {len(data['stock'][f'{c}:50'])} | 100 CTC = {len(data['stock'][f'{c}:100'])}")
    text = "📦 Available stock\n\n" + "\n".join(lines)
    if is_owner_id(update.effective_user.id):
        pending = sum(1 for r in data["taken"].values() if r.get("status") == "taken")
        text += f"\n\n⏳ Abhi users ke paas (pending): {pending}"
    await update.message.reply_text(text, reply_markup=kb())


async def cat_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner_id(update.effective_user.id):
        return
    target = parse_target(" ".join(ctx.args))
    if not target:
        await update.message.reply_text("Use: /cat HK 50   ya   /cat USA 100")
        return
    ctx.user_data["active_key"] = target
    await update.message.reply_text(f"Ab se upload hone wali files {target.replace(':', ' ')} CTC me jayengi.")


async def clear_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner_id(update.effective_user.id):
        return
    arg = " ".join(ctx.args).upper().strip()
    data = load()
    if arg == "ALL":
        for k in data["stock"]:
            data["stock"][k] = []
        msg = "Pura stock clear kar diya."
    elif arg in CATS:
        for t in CTCS:
            data["stock"][f"{arg}:{t}"] = []
        msg = f"{arg} ka pura stock clear kar diya."
    elif parse_target(arg):
        data["stock"][parse_target(arg)] = []
        msg = f"{arg} stock clear kar diya."
    else:
        await update.message.reply_text("Use: /clear HK 50   ya   /clear HK   ya   /clear ALL")
        return
    save(data)
    await update.message.reply_text(msg, reply_markup=kb())


# ---------- owner upload / user screenshot (document) ----------

async def on_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    user = update.effective_user

    if not is_owner_id(user.id):
        sub = ctx.user_data.get("sub")
        if sub and sub.get("step") == "photo" and (doc.mime_type or "").startswith("image/"):
            await accept_screenshot(update, ctx, doc.file_id, "document")
        else:
            await update.message.reply_text("Sirf owner files upload kar sakta hai.")
        return

    if not doc.file_name or not doc.file_name.lower().endswith(".vcf"):
        await update.message.reply_text("Sirf .vcf file bhejein.")
        return

    key = parse_target(update.message.caption or "") or ctx.user_data.get("active_key")
    if not key:
        await update.message.reply_text(
            "Category pata nahi chali.\nFile ke caption me likho: HK 50, HK 100, USA 50, USA 100, "
            "MALAY 50, MALAY 100, KO 50 ya KO 100.\nYa pehle /cat HK 50 chalao."
        )
        return

    data = load()
    data["stock"][key].append({"file_id": doc.file_id, "name": doc.file_name})
    save(data)
    label = key.replace(":", " ")
    await update.message.reply_text(
        f"Saved in {label} CTC: {doc.file_name}\n{label} CTC stock: {len(data['stock'][key])}",
        reply_markup=kb(),
    )


# ---------- user flow ----------

def ready(ctx) -> bool:
    ud = ctx.user_data
    return bool(ud.get("cat") and ud.get("ctc") and ud.get("mode"))


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    global OWNER_USER_MODE
    text = (update.message.text or "").strip()
    upper = text.upper()

    # ---- Owner panel buttons ----
    if is_owner_id(update.effective_user.id):
        if text == BTN_PANEL:
            OWNER_USER_MODE = False
            await update.message.reply_text("🛠 Owner Panel on hai.", reply_markup=kb())
            return
        if text == BTN_USER_MODE:
            OWNER_USER_MODE = True
            ctx.user_data["active_key"] = None
            await update.message.reply_text(
                "🔁 User mode on. Wapas jaane ke liye 🛠 Owner Panel dabao.", reply_markup=kb()
            )
            return
        if text == BTN_STOP:
            ctx.user_data["active_key"] = None
            await update.message.reply_text("🛑 File adding band kar di.", reply_markup=kb())
            return
        if text.startswith("➕"):
            key = parse_target(text[1:])
            if key:
                ctx.user_data["active_key"] = key
                label = key.replace(":", " ")
                count = len(load()["stock"][key])
                await update.message.reply_text(
                    f"➕ {label} CTC select ✅\nAb .vcf files bhejo (jitni chaho, ek ke baad ek).\n"
                    f"Abhi stock: {count}\nBand karne ke liye 🛑 Stop Adding dabao.",
                    reply_markup=kb(),
                )
                return

    if upper in CATS:
        ctx.user_data["sub"] = None
        ctx.user_data["cat"] = upper
        ctx.user_data["ctc"] = None
        ctx.user_data["mode"] = None
        await update.message.reply_text(
            f"{upper} select kiya ✅\nKonsa type chahiye?", reply_markup=CTC_MENU
        )
        return
    if text == BTN_HELP:
        ctx.user_data["sub"] = None
        await help_cmd(update, ctx)
        return
    if text == BTN_OWNER:
        await owner_cmd(update, ctx)
        return
    if text == BTN_STOCK:
        await stock_cmd(update, ctx)
        return

    sub = ctx.user_data.get("sub")
    if sub and sub.get("step") == "link":
        m = LINK_RE.search(text)
        if not m:
            await update.message.reply_text(
                "Valid group link bhejo (chat.whatsapp.com ya t.me wala)."
            )
            return
        sub["link"] = m.group(0)
        await finalize(update, ctx)
        return
    if sub and sub.get("step") == "photo":
        await update.message.reply_text("Pehle screenshot (photo) bhejo 📸")
        return

    if text.isdigit() and ready(ctx):
        ud = ctx.user_data
        await distribute(update.message, update.effective_user, ud["cat"], ud["ctc"], ud["mode"], int(text))
        return

    await update.message.reply_text("Pehle neeche se country button dabao.", reply_markup=kb())


async def on_ctc(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    cat = ctx.user_data.get("cat")
    if cat not in CATS:
        await query.message.reply_text("Pehle country button dabao.", reply_markup=kb())
        return
    ctc = query.data.split(":")[1]
    ctx.user_data["ctc"] = ctc
    if ctc == "100":
        ctx.user_data["mode"] = "100"
        await query.edit_message_text(
            f"{cat} • 100 CTC ✅\nKitni files chahiye?", reply_markup=COUNT_MENU
        )
    else:
        ctx.user_data["mode"] = None
        await query.edit_message_text(
            f"{cat} • 50 CTC ✅\nAb option chuno:", reply_markup=MODE_MENU
        )


async def on_mode(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    cat = ctx.user_data.get("cat")
    if cat not in CATS or ctx.user_data.get("ctc") != "50":
        await query.message.reply_text("Pehle country button dabao.", reply_markup=kb())
        return
    mode = "50S" if query.data.endswith("S") else "50G"
    ctx.user_data["mode"] = mode
    await query.edit_message_text(
        f"{cat} • {MODE_LABEL[mode]} ✅\nKitni files chahiye?", reply_markup=COUNT_MENU
    )


async def on_count(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not ready(ctx):
        await query.message.reply_text("Pehle country button dabao.", reply_markup=kb())
        return
    ud = ctx.user_data
    n = int(query.data.split(":")[1])
    await distribute(query.message, query.from_user, ud["cat"], ud["ctc"], ud["mode"], n)


# ---------- complete / cancel / submit ----------

async def on_done(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    rid = query.data.split(":")[1]
    data = load()
    rec = data["taken"].get(rid)
    if not rec or rec["status"] != "taken":
        await query.answer("Ye order ab active nahi hai.", show_alert=True)
        return
    if rec["user_id"] != query.from_user.id:
        await query.answer("Ye file aapki nahi hai.", show_alert=True)
        return
    await query.answer()

    ctx.user_data["sub"] = {"id": rid, "step": "photo"}
    if NEEDS_LINK[rec["mode"]]:
        hint = "Pehle apna 📸 screenshot bhejo, uske baad group link bhejna."
    else:
        hint = "Apna 📸 screenshot bhejo (is option me group link nahi chahiye)."
    await query.message.reply_text(
        f"✅ Submit: {rec['cat']} | {MODE_LABEL[rec['mode']]}\n📄 {rec['file']['name']}\n\n{hint}"
    )


async def on_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    rid = query.data.split(":")[1]
    data = load()
    rec = data["taken"].get(rid)
    if not rec or rec["status"] != "taken":
        await query.answer("Ye order ab active nahi hai.", show_alert=True)
        return
    if rec["user_id"] != query.from_user.id:
        await query.answer("Ye file aapki nahi hai.", show_alert=True)
        return
    await query.answer()

    data["stock"][rec["key"]].append(rec["file"])  # file wapas stock me
    del data["taken"][rid]
    save(data)

    sub = ctx.user_data.get("sub")
    if sub and sub.get("id") == rid:
        ctx.user_data["sub"] = None
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await query.message.reply_text("❌ Cancel ho gaya. File wapas stock me chali gayi.", reply_markup=kb())


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sub = ctx.user_data.get("sub")
    if not sub or sub.get("step") != "photo":
        await update.message.reply_text(
            "Pehle file ke neeche ✅ Complete / Submit dabao, phir screenshot bhejo.",
            reply_markup=kb(),
        )
        return
    await accept_screenshot(update, ctx, update.message.photo[-1].file_id, "photo")


async def accept_screenshot(update: Update, ctx: ContextTypes.DEFAULT_TYPE, file_id: str, kind: str):
    sub = ctx.user_data.get("sub")
    data = load()
    rec = data["taken"].get(sub["id"]) if sub else None
    if not rec or rec["status"] != "taken":
        ctx.user_data["sub"] = None
        await update.message.reply_text("Ye order ab active nahi hai.", reply_markup=kb())
        return
    sub["photo"] = file_id
    sub["kind"] = kind
    if NEEDS_LINK[rec["mode"]]:
        sub["step"] = "link"
        await update.message.reply_text(
            "✅ Screenshot mil gaya.\nAb group link bhejo (WhatsApp ya Telegram group link)."
        )
    else:
        await finalize(update, ctx)


async def finalize(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sub = ctx.user_data.get("sub")
    user = update.effective_user
    data = load()
    rec = data["taken"].get(sub["id"]) if sub else None
    if not rec or rec["status"] != "taken":
        ctx.user_data["sub"] = None
        await update.message.reply_text("Ye order ab active nahi hai.", reply_markup=kb())
        return

    link = sub.get("link")
    group_name = None
    if link:
        await update.message.reply_text("⏳ Group name check ho raha hai...")
        group_name = await asyncio.to_thread(_fetch_group_name, link)

    lines = [
        "📥 New Submission",
        f"👤 {rec['user']}",
        f"🌍 Country: {rec['cat']}",
        f"📦 Type: {MODE_LABEL[rec['mode']]}",
        f"📄 File: {rec['file']['name']}",
    ]
    if link:
        lines.append(f"🔗 Link: {link}")
        lines.append(f"👥 Group name: {group_name or 'fetch nahi ho paya'}")
    else:
        lines.append("🔗 Link: (is option me nahi chahiye)")
    caption = "\n".join(lines)[:1000]

    try:
        if sub.get("kind") == "document":
            await ctx.bot.send_document(OWNER_ID, sub["photo"], caption=caption)
        else:
            await ctx.bot.send_photo(OWNER_ID, sub["photo"], caption=caption)
    except Exception as e:  # noqa: BLE001
        logging.error("owner ko bhejne me error: %s", e)
        await update.message.reply_text(
            "Owner ko submission nahi ja paya. Thodi der baad dobara try karo.",
            reply_markup=kb(),
        )
        return

    rec["status"] = "submitted"
    rec["link"] = link
    rec["group_name"] = group_name
    save(data)
    ctx.user_data["sub"] = None

    try:
        await ctx.bot.edit_message_reply_markup(rec["chat_id"], rec["msg_id"], reply_markup=None)
    except Exception:  # noqa: BLE001
        pass

    done_text = "✅ Submit ho gaya! Owner ko bhej diya."
    if link:
        done_text += f"\n👥 Group: {group_name or 'name fetch nahi hua'}"
    await update.message.reply_text(done_text, reply_markup=kb())


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(TypeHandler(Update, track_user), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("stock", stock_cmd))
    app.add_handler(CommandHandler("cat", cat_cmd))
    app.add_handler(CommandHandler("clear", clear_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(CallbackQueryHandler(on_ctc, pattern=r"^ctc:(50|100)$"))
    app.add_handler(CallbackQueryHandler(on_mode, pattern=r"^mode:(S|G)$"))
    app.add_handler(CallbackQueryHandler(on_count, pattern=r"^n:\d+$"))
    app.add_handler(CallbackQueryHandler(on_done, pattern=r"^done:[0-9a-f]+$"))
    app.add_handler(CallbackQueryHandler(on_cancel, pattern=r"^cancel:[0-9a-f]+$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling()


if __name__ == "__main__":
    main()
