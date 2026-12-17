"""
Student-facing interface: home screen and the four sections.
Navigation edits the same message, so the bot feels like an app.
"""
import re

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

import core
import texts
from core import ebtn, esc, fill, kb

PAGE_SIZE = 8


def is_admin(doc, user_id):
    return user_id in core.OWNER_IDS or user_id in doc.get("admins", [])


def coaching_name(doc):
    return doc["settings"]["coaching_name"] or doc.get("name") or "Our Coaching"


def protected(doc):
    """Content protection blocks forwarding, saving and copying (and screenshots on Android)."""
    return bool(doc["settings"].get("protect_content", True))


# ─────────────────────────── Views ───────────────────────────
# Each view returns a builder: icons(bool) -> (text, markup)

def home_view(doc, user, emap):
    s = doc["settings"]
    template = s["welcome_text"] or texts.DEFAULT_WELCOME
    text = fill(template, name=esc(coaching_name(doc)), first_name=esc(user.first_name or "Student"))

    def build(icons):
        return text, kb([
            [ebtn("courses", "Available Courses", icons, emap, cb="s:courses", style="primary")],
            [ebtn("materials", "Study Materials", icons, emap, cb="s:mat", style="primary")],
            [
                ebtn("official", "Official Channel", icons, emap, cb="s:off", style="success"),
                ebtn("support", "Student Support", icons, emap, cb="s:sup", style="success"),
            ],
        ])
    return build


def courses_view(doc, emap):
    s = doc["settings"]
    text = texts.COURSES_INTRO + "\n\n"
    text += core.format_courses(s["courses"]) if s["courses"] else texts.COURSES_EMPTY
    if s["courses_channel"]:
        text += texts.COURSES_JOIN

    def build(icons):
        rows = []
        if s["courses_channel"]:
            rows.append([ebtn("join", "Join Batches Channel", icons, emap, url=s["courses_channel"], style="success")])
        rows.append([ebtn("back", "Back to Home", icons, emap, cb="s:home")])
        return text, kb(rows)
    return build


def materials_view(doc, emap):
    s = doc["settings"]

    def build(icons):
        rows = [[ebtn("files", "PDFs & Test Series", icons, emap, cb="s:files:0", style="primary")]]
        if s["study_channel"]:
            rows.append([ebtn("join", "Join Study Material Channel", icons, emap, url=s["study_channel"], style="success")])
        rows.append([ebtn("back", "Back to Home", icons, emap, cb="s:home")])
        return texts.MATERIALS_INTRO, kb(rows)
    return build


def files_view(doc, emap, page):
    s = doc["settings"]
    items = s["materials"]
    channel = s["test_channel"]
    pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    chunk = items[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    if items:
        text = texts.FILES_INTRO
        if pages > 1:
            text += f"\n<i>Page {page + 1} of {pages}</i>"
        if channel:
            text += texts.FILES_MORE
    elif channel:
        text = texts.FILES_ONLY_CHANNEL
    else:
        text = texts.FILES_EMPTY

    def build(icons):
        rows = [[ebtn("file", item["name"][:48], icons, emap, cb=f"s:file:{item['id']}")] for item in chunk]
        nav = []
        if page > 0:
            nav.append(core.btn("◀️ Previous", cb=f"s:files:{page - 1}"))
        if page < pages - 1:
            nav.append(core.btn("Next ▶️", cb=f"s:files:{page + 1}"))
        rows.append(nav)
        if channel:
            rows.append([ebtn("join", "Join Test Series Channel", icons, emap, url=channel, style="success")])
        rows.append([ebtn("back", "Back to Study Materials", icons, emap, cb="s:mat")])
        return text, kb(rows)
    return build


def official_view(doc, emap):
    link = doc["settings"]["official_channel"]
    text = texts.OFFICIAL_INTRO if link else texts.OFFICIAL_INTRO.split("\n\nTap")[0] + texts.OFFICIAL_EMPTY

    def build(icons):
        rows = []
        if link:
            rows.append([ebtn("join", "Join Official Channel", icons, emap, url=link, style="success")])
        rows.append([ebtn("back", "Back to Home", icons, emap, cb="s:home")])
        return text, kb(rows)
    return build


def support_view(doc, emap):
    username = doc["settings"]["support_username"]
    if username:
        text = fill(texts.SUPPORT_INTRO, mention=f"@{esc(username)}")
    else:
        text = texts.SUPPORT_EMPTY

    def build(icons):
        rows = []
        if username:
            rows.append([ebtn("message", f"Message @{username}", icons, emap,
                              url=f"https://t.me/{username}", style="success")])
        rows.append([ebtn("back", "Back to Home", icons, emap, cb="s:home")])
        return text, kb(rows)
    return build


def daily_text(doc, slot, first_name, index):
    cfg = doc["settings"][slot]
    pool = texts.MORNING if slot == "morning" else texts.EVENING
    header = texts.MORNING_HEADER if slot == "morning" else texts.EVENING_HEADER
    body = cfg["custom"] or pool[index % len(pool)]
    channel = doc["settings"].get("daily_channel", "")
    line = ""
    if channel:
        match = re.match(r"^https://t\.me/([A-Za-z][A-Za-z0-9_]{3,31})/?$", channel)
        mention = f"@{match.group(1)}" if match else f'<a href="{esc(channel)}">Tap here</a>'
        line = fill(texts.DAILY_CHANNEL_LINE, channel=mention)
    return fill(f"{header}\n\n{body}{line}{texts.SIGN_OFF}",
                first_name=esc(first_name or "Student"), name=esc(coaching_name(doc)))


def daily_markup(doc, icons, emap):
    username = doc["settings"]["support_username"]
    channel = doc["settings"].get("daily_channel", "")
    rows = [[ebtn("study", "Start Studying", icons, emap, cb="s:open", style="primary")]]
    if channel:
        rows.append([ebtn("join", "Join Our Channel", icons, emap, url=channel, style="success")])
    if username:
        rows.append([ebtn("support", "Contact Support", icons, emap,
                          url=f"https://t.me/{username}", style="success")])
    return kb(rows)


# ─────────────────────────── Rendering ───────────────────────────

async def _send(bot, chat_id, text, markup, photo, protect):
    if photo:
        if len(text) <= 1024:
            return await bot.send_photo(chat_id, photo, caption=text, reply_markup=markup, protect_content=protect)
        await bot.send_photo(chat_id, photo, protect_content=protect)
    return await bot.send_message(chat_id, text, reply_markup=markup, protect_content=protect)


async def _render(update, context, text, markup, photo, fresh, protect):
    query = update.callback_query
    chat_id = update.effective_chat.id
    message = query.message if query else None
    if fresh or message is None:
        await _send(context.bot, chat_id, text, markup, photo, protect)
        return
    has_photo = bool(message.photo)
    if has_photo and len(text) <= 1024:
        await message.edit_caption(caption=text, reply_markup=markup)
        return
    if photo or has_photo:
        try:
            await message.delete()
        except BadRequest:
            pass
        await _send(context.bot, chat_id, text, markup, photo, protect)
        return
    await message.edit_text(text, reply_markup=markup)


async def show(update, context, doc, build, photo=None, fresh=False):
    """Render a view; if premium emoji icons are rejected, retry with standard emoji."""
    attempts = [True, False] if doc["settings"]["premium_emoji"] else [False]
    for icons in attempts:
        text, markup = build(icons)
        try:
            await _render(update, context, text, markup, photo, fresh, protected(doc))
            return
        except BadRequest as error:
            if "not modified" in str(error).lower():
                return
            if icons:
                core.log.warning("Premium emoji rejected, using standard emoji: %s", error)
                continue
            raise


# ─────────────────────────── Handlers ───────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await core.get_bot(context.bot_data["bot_id"])
    user = update.effective_user
    if not doc or update.effective_chat.type != "private":
        return
    await core.touch_user(doc["_id"], user)
    admin = is_admin(doc, user.id)
    if not doc["live"] and not admin:
        await update.effective_message.reply_text(
            fill(texts.SETUP_MODE, name=esc(coaching_name(doc))), protect_content=protected(doc))
        return
    emap = await core.emoji_map()
    banner = doc["settings"]["banner_file_id"] or None
    await show(update, context, doc, home_view(doc, user, emap), photo=banner, fresh=True)
    if not doc["live"] and admin:
        await update.effective_message.reply_text(texts.ADMIN_PREVIEW_NOTE)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    doc = await core.get_bot(context.bot_data["bot_id"])
    user = update.effective_user
    if not doc:
        await query.answer()
        return
    await core.touch_user(doc["_id"], user)
    if not doc["live"] and not is_admin(doc, user.id):
        await query.answer("This bot is being set up. Please check back shortly.", show_alert=True)
        return

    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    emap = await core.emoji_map()
    banner = doc["settings"]["banner_file_id"] or None

    if action == "file":
        await send_file(update, context, doc, parts[2] if len(parts) > 2 else "")
        return

    await query.answer()
    if action in ("home", "open"):
        await show(update, context, doc, home_view(doc, user, emap), photo=banner, fresh=(action == "open"))
    elif action == "courses":
        await show(update, context, doc, courses_view(doc, emap))
    elif action == "mat":
        await show(update, context, doc, materials_view(doc, emap))
    elif action == "files":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await show(update, context, doc, files_view(doc, emap, page))
    elif action == "off":
        await show(update, context, doc, official_view(doc, emap))
    elif action == "sup":
        await show(update, context, doc, support_view(doc, emap))


async def send_file(update, context, doc, item_id):
    query = update.callback_query
    item = next((m for m in doc["settings"]["materials"] if m["id"] == item_id), None)
    if not item:
        await query.answer("This file is no longer available.", show_alert=True)
        return
    await query.answer("📤 Sending your file…")
    caption = fill(texts.FILE_CAPTION, file=esc(item["name"]), name=esc(coaching_name(doc)))
    chat_id = update.effective_chat.id
    senders = {
        "photo": context.bot.send_photo,
        "video": context.bot.send_video,
        "audio": context.bot.send_audio,
        "animation": context.bot.send_animation,
    }
    sender = senders.get(item["kind"], context.bot.send_document)
    try:
        await sender(chat_id, item["file_id"], caption=caption, protect_content=protected(doc))
    except BadRequest as error:
        await context.bot.send_message(chat_id, "⚠️ This file is temporarily unavailable. Please try again later.",
                                       protect_content=protected(doc))
        await core.alert(
            f"⚠️ <b>File delivery failed</b> in @{esc(context.bot.username)}\n"
            f"File: {esc(item['name'])}\nReason: <code>{esc(str(error))}</code>",
            key=f"file:{doc['_id']}:{item_id}",
        )
