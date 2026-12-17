"""
Support bot (live-chat style).

• Every student who starts the bot gets a personal topic in the linked admin group.
• Student messages are copied into their topic; replies inside the topic go back to the student.
• Optional custom buttons on the welcome message can hold any content (text, PDFs, videos…).
"""
import asyncio
import time

from telegram import Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

import core
import student
import texts
from core import btn, esc, fill, kb

DIV = texts.DIVIDER
ACK_COOLDOWN = 60  # seconds between "message delivered" confirmations per student

_locks = {}
_last_ack = {}


# ─────────────────────────── Helpers ───────────────────────────

def full_name(user):
    name = " ".join(part for part in (user.first_name, user.last_name) if part).strip()
    return name or f"User {user.id}"


def topic_missing(error):
    text = str(error).lower()
    return any(key in text for key in ("thread not found", "topic_deleted", "topic deleted", "topic_id_invalid"))


def info_card(user):
    username = f"@{esc(user.username)}" if user.username else "<i>Not set</i>"
    return (
        f"👤 <b>Student Details</b>\n{DIV}\n"
        f"🙍 Name: <a href=\"tg://user?id={user.id}\">{esc(full_name(user))}</a>\n"
        f"🔗 Username: {username}\n"
        f"🆔 User ID: <code>{user.id}</code>\n"
        f"🕒 Started: {core.now_local().strftime('%d %b %Y, %I:%M %p')}\n{DIV}\n"
        "💬 Reply in this topic to chat with the student."
    )


def ban_markup(user_id, banned):
    if banned:
        return kb([[btn("✅ Unban Student", cb=f"u:unban:{user_id}", style="success")]])
    return kb([[btn("🚫 Ban Student", cb=f"u:ban:{user_id}", style="danger")]])


async def send_item(bot, chat_id, item, protect):
    """Send one stored button item (text or media)."""
    kind = item.get("kind")
    if kind == "text":
        return await bot.send_message(chat_id, item["text"], protect_content=protect)
    senders = {
        "photo": bot.send_photo, "video": bot.send_video, "animation": bot.send_animation,
        "audio": bot.send_audio, "voice": bot.send_voice, "document": bot.send_document,
    }
    sender = senders.get(kind, bot.send_document)
    return await sender(chat_id, item["file_id"], caption=item.get("caption") or None, protect_content=protect)


# ─────────────────────────── Topics ───────────────────────────

async def ensure_topic(context, doc, user, force=False):
    """Return the student's topic ID, creating the topic (and info card) when needed."""
    group = doc["settings"]["group_id"]
    if not group:
        return None
    lock = _locks.setdefault((doc["_id"], user.id), asyncio.Lock())
    async with lock:
        record = await core.get_user(doc["_id"], user.id) or {}
        if record.get("topic_id") and not force:
            return record["topic_id"]
        try:
            topic = await context.bot.create_forum_topic(group, full_name(user)[:120])
        except TelegramError as error:
            await core.alert(
                f"⚠️ <b>Could not create a topic</b> in @{esc(context.bot.username)}'s support group.\n"
                f"Reason: <code>{esc(str(error))}</code>\n\n"
                "Make sure Topics are enabled and the bot is an admin with the Manage Topics permission.",
                key=f"topic:{doc['_id']}",
            )
            return None
        topic_id = topic.message_thread_id
        await core.set_user(doc["_id"], user.id, topic_id=topic_id)
        try:
            await context.bot.send_message(group, info_card(user), message_thread_id=topic_id,
                                            reply_markup=ban_markup(user.id, record.get("banned", False)))
        except TelegramError:
            pass
        return topic_id


async def post_note(context, doc, user, text):
    """Post an internal note into the student's topic."""
    topic = await ensure_topic(context, doc, user)
    if not topic:
        return
    try:
        await context.bot.send_message(doc["settings"]["group_id"], text, message_thread_id=topic)
    except BadRequest as error:
        if topic_missing(error):
            await ensure_topic(context, doc, user, force=True)
    except TelegramError:
        pass


# ─────────────────────────── Student side ───────────────────────────

def home_view(doc, user):
    s = doc["settings"]
    text = fill(s["welcome_text"] or texts.SUPPORT_WELCOME,
                name=esc(student.coaching_name(doc)), first_name=esc(user.first_name or "Student"))
    rows = [[btn(b["name"][:60], cb=f"s:b:{b['id']}", style="primary")] for b in s["buttons"]]
    markup = kb(rows) if rows else None

    def build(icons):
        return text, markup
    return build


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    doc = await core.get_bot(context.bot_data["bot_id"])
    user = update.effective_user
    if not doc:
        return
    record = await core.get_user(doc["_id"], user.id) or {}
    await core.touch_user(doc["_id"], user)
    admin = student.is_admin(doc, user.id)
    if not doc["live"] and not admin:
        await update.effective_message.reply_text(
            fill(texts.SETUP_MODE, name=esc(student.coaching_name(doc))), protect_content=student.protected(doc))
        return
    banner = doc["settings"]["banner_file_id"] or None
    await student.show(update, context, doc, home_view(doc, user), photo=banner, fresh=True)
    if not doc["live"] and admin:
        await update.effective_message.reply_text(texts.ADMIN_PREVIEW_NOTE)
    if record.get("topic_id"):
        await post_note(context, doc, user, "▶️ <i>The student restarted the bot.</i>")
    else:
        await ensure_topic(context, doc, user)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    doc = await core.get_bot(context.bot_data["bot_id"])
    user = update.effective_user
    if not doc:
        await query.answer()
        return
    await core.touch_user(doc["_id"], user)
    if not doc["live"] and not student.is_admin(doc, user.id):
        await query.answer("This bot is being set up. Please check back shortly.", show_alert=True)
        return
    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else "home"

    if action == "b":
        button = core.find_button(doc, parts[2] if len(parts) > 2 else "")
        if not button:
            await query.answer("This option is no longer available.", show_alert=True)
            return
        if not button["items"]:
            await query.answer(texts.BUTTON_EMPTY, show_alert=True)
            return
        await query.answer("📤 Sending…")
        protect = student.protected(doc)
        for item in button["items"]:
            status, error = await core.safe_call(lambda i=item: send_item(context.bot, user.id, i, protect))
            if status == "failed":
                await core.alert(
                    f"⚠️ <b>Button content failed</b> in @{esc(context.bot.username)}\n"
                    f"Button: {esc(button['name'])}\nReason: <code>{esc(str(error))}</code>",
                    key=f"btn:{doc['_id']}:{button['id']}",
                )
            await asyncio.sleep(0.05)
        return

    await query.answer()
    banner = doc["settings"]["banner_file_id"] or None
    await student.show(update, context, doc, home_view(doc, user), photo=banner, fresh=(action == "open"))


async def user_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A student sent a message in private chat: copy it into their topic."""
    message = update.effective_message
    user = update.effective_user
    doc = await core.get_bot(context.bot_data["bot_id"])
    if not doc or not user:
        return
    protect = student.protected(doc)
    record = await core.get_user(doc["_id"], user.id) or {}
    await core.touch_user(doc["_id"], user)
    if not doc["live"] and not student.is_admin(doc, user.id):
        await message.reply_text(fill(texts.SETUP_MODE, name=esc(student.coaching_name(doc))), protect_content=protect)
        return
    if record.get("banned"):
        await message.reply_text(texts.SUPPORT_BANNED, protect_content=protect)
        return
    group = doc["settings"]["group_id"]
    if not group:
        await message.reply_text(texts.SUPPORT_NOT_READY, protect_content=protect)
        await core.alert(
            f"⚠️ @{esc(context.bot.username)} received a student message, but no support group is linked.\n"
            "Add the bot to a group with Topics enabled and send /setgroup there.",
            key=f"nogroup:{doc['_id']}",
        )
        return

    delivered = False
    for attempt in range(2):
        topic = await ensure_topic(context, doc, user, force=(attempt == 1))
        if not topic:
            break
        try:
            await message.copy(group, message_thread_id=topic)
            delivered = True
            break
        except BadRequest as error:
            if topic_missing(error) and attempt == 0:
                continue
            await core.alert(
                f"⚠️ <b>Message relay failed</b> in @{esc(context.bot.username)}\n"
                f"Student: <code>{user.id}</code>\nReason: <code>{esc(str(error))}</code>",
                key=f"relay:{doc['_id']}:{type(error).__name__}",
            )
            break
        except TelegramError:
            break

    if not delivered:
        await message.reply_text(texts.SUPPORT_FAILED, protect_content=protect)
        return
    key = (doc["_id"], user.id)
    if time.monotonic() - _last_ack.get(key, 0) > ACK_COOLDOWN:
        _last_ack[key] = time.monotonic()
        await message.reply_text(texts.AUTO_REPLY, protect_content=protect)


# ─────────────────────────── Group side ───────────────────────────

async def is_group_admin(context, doc, chat_id, user_id):
    if user_id in core.OWNER_IDS or user_id in doc["admins"]:
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


async def admin_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A message inside a student's topic: deliver it to that student."""
    message = update.effective_message
    if not message or not message.is_topic_message or not message.from_user or message.from_user.is_bot:
        return
    doc = await core.get_bot(context.bot_data["bot_id"])
    if not doc or message.chat_id != doc["settings"]["group_id"]:
        return
    record = await core.find_user_by_topic(doc["_id"], message.message_thread_id)
    if not record:
        return
    protect = student.protected(doc)
    status, error = await core.safe_call(lambda: message.copy(record["user_id"], protect_content=protect))
    if status == "ok":
        try:
            await message.set_reaction("👍")
        except TelegramError:
            pass
    elif status == "blocked":
        await core.mark_blocked(doc["_id"], record["user_id"])
        await message.reply_text("⚠️ Not delivered: the student has blocked the bot or deleted their account.")
    else:
        await message.reply_text(f"⚠️ Not delivered: <code>{esc(str(error))}</code>")


async def on_group_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ban / unban buttons on the student info card."""
    query = update.callback_query
    doc = await core.get_bot(context.bot_data["bot_id"])
    if not doc:
        await query.answer()
        return
    if not await is_group_admin(context, doc, update.effective_chat.id, update.effective_user.id):
        await query.answer("Only admins can do this.", show_alert=True)
        return
    parts = query.data.split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await query.answer()
        return
    banned = parts[1] == "ban"
    user_id = int(parts[2])
    await core.set_user(doc["_id"], user_id, banned=banned)
    await query.answer("🚫 Student banned." if banned else "✅ Student unbanned.")
    try:
        await query.edit_message_reply_markup(ban_markup(user_id, banned))
    except BadRequest:
        pass
    who = esc(update.effective_user.first_name or "Admin")
    await context.bot.send_message(
        update.effective_chat.id,
        f"{'🚫' if banned else '✅'} <i>Student {'banned' if banned else 'unbanned'} by {who}.</i>",
        message_thread_id=query.message.message_thread_id if query.message else None,
    )


async def set_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/setgroup inside the admin group links it as the support desk."""
    chat = update.effective_chat
    message = update.effective_message
    doc = await core.get_bot(context.bot_data["bot_id"])
    if not doc:
        return
    user_id = update.effective_user.id
    if not (user_id in core.OWNER_IDS or user_id in doc["admins"]):
        return
    if chat.type != "supergroup":
        await message.reply_text("ℹ️ Please send /setgroup inside a group with <b>Topics</b> enabled.")
        return
    if not chat.is_forum:
        await message.reply_text(
            "⚠️ Topics are not enabled in this group.\n"
            "Open <b>Group Settings → Topics</b>, turn them on, then send /setgroup again."
        )
        return
    try:
        me = await context.bot.get_chat_member(chat.id, context.bot.id)
    except TelegramError:
        me = None
    if not me or me.status != "administrator" or not getattr(me, "can_manage_topics", False):
        await message.reply_text(
            "⚠️ Please make me an <b>admin</b> with the <b>Manage Topics</b> permission, then send /setgroup again."
        )
        return
    await core.set_setting(doc["_id"], "group_id", chat.id)
    await message.reply_text(
        f"✅ <b>Support desk connected!</b>\n{DIV}\n"
        f"Every student who starts @{esc(context.bot.username)} will get a personal topic here.\n"
        "💬 Reply inside a topic to answer that student."
    )
