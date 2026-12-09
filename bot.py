import json
import logging
import os

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

BOT_TOKEN = os.environ["BOT_TOKEN"]      # @BotFather se milega
OWNER_ID = int(os.environ["OWNER_ID"])   # aapki Telegram numeric ID (@userinfobot se pata karein)
DB_FILE = os.environ.get("DB_FILE", "stock.json")  # Railway Volume use karo: /data/stock.json
MAX_PER_REQUEST = 20                     # ek baar me max kitni files (owner ke liye limit nahi)

logging.basicConfig(level=logging.INFO)

# Keyboard ke buttons
BTN_1 = "📥 1 File"
BTN_5 = "📥 5 Files"
BTN_10 = "📥 10 Files"
BTN_20 = "📥 20 Files"
BTN_CUSTOM = "🔢 Custom Number"
BTN_STOCK = "📦 Stock"

BUTTON_COUNTS = {BTN_1: 1, BTN_5: 5, BTN_10: 10, BTN_20: 20}

KEYBOARD = ReplyKeyboardMarkup(
    [
        [BTN_1, BTN_5],
        [BTN_10, BTN_20],
        [BTN_CUSTOM, BTN_STOCK],
    ],
    resize_keyboard=True,
)


def load():
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def save(stock):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(stock, f)


def is_owner(update: Update) -> bool:
    return bool(update.effective_user) and update.effective_user.id == OWNER_ID


async def distribute(update: Update, n: int):
    if n < 1:
        await update.message.reply_text("Number 1 ya usse zyada hona chahiye.", reply_markup=KEYBOARD)
        return
    if not is_owner(update):
        n = min(n, MAX_PER_REQUEST)

    stock = load()
    if not stock:
        await update.message.reply_text("Stock khali hai.", reply_markup=KEYBOARD)
        return

    n = min(n, len(stock))
    batch, remaining = stock[:n], stock[n:]
    for item in batch:
        await update.message.reply_document(item["file_id"], caption=item["name"])
    save(remaining)  # jo files de di gayi unhe stock se hata do
    await update.message.reply_text(
        f"{n} file(s) bhej di. Bacha hua stock: {len(remaining)}", reply_markup=KEYBOARD
    )


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["await_n"] = False
    await update.message.reply_text(
        "Namaste! Neeche ke buttons se chuno kitni VCF files chahiye.",
        reply_markup=KEYBOARD,
    )


async def stock_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Available VCF files: {len(load())}", reply_markup=KEYBOARD)


async def upload(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        await update.message.reply_text("Sirf owner files upload kar sakta hai.")
        return
    doc = update.message.document
    if not doc.file_name or not doc.file_name.lower().endswith(".vcf"):
        await update.message.reply_text("Sirf .vcf file bhejein.")
        return
    stock = load()
    stock.append({"file_id": doc.file_id, "name": doc.file_name})
    save(stock)
    await update.message.reply_text(
        f"Saved: {doc.file_name}\nTotal stock: {len(stock)}", reply_markup=KEYBOARD
    )


async def get_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        n = int(ctx.args[0])
    except (IndexError, ValueError):
        await update.message.reply_text("Use: /get <number>  (e.g. /get 3)", reply_markup=KEYBOARD)
        return
    await distribute(update, n)


async def clear_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return
    save([])
    await update.message.reply_text("Stock clear kar diya.", reply_markup=KEYBOARD)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()

    if text in BUTTON_COUNTS:
        ctx.user_data["await_n"] = False
        await distribute(update, BUTTON_COUNTS[text])
    elif text == BTN_STOCK:
        ctx.user_data["await_n"] = False
        await stock_cmd(update, ctx)
    elif text == BTN_CUSTOM:
        ctx.user_data["await_n"] = True
        await update.message.reply_text("Kitni files chahiye? Number bhejo (e.g. 7).")
    elif ctx.user_data.get("await_n"):
        if text.isdigit():
            ctx.user_data["await_n"] = False
            await distribute(update, int(text))
        else:
            await update.message.reply_text("Sirf number bhejo, jaise 7.")
    else:
        await update.message.reply_text("Neeche ke buttons use karo.", reply_markup=KEYBOARD)


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stock", stock_cmd))
    app.add_handler(CommandHandler("get", get_cmd))
    app.add_handler(CommandHandler("clear", clear_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, upload))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling()


if __name__ == "__main__":
    main()
