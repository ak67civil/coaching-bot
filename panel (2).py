"""
Admin interface.

• Master bot: private control panel for the owner (clone bots, manage every bot,
  overall stats, premium emoji setup).
• Clone bots: /admin panel for that bot's admins.

Both use the same section views, so the owner and the coaching admins always see
and edit exactly the same settings.
"""
import asyncio
import io
import re
import uuid

from telegram import MessageEntity, Update
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import ContextTypes

import core
import student
import support
import texts
from core import btn, esc, fill, kb

DIV = texts.DIVIDER


class UserError(Exception):
    """An error message that should be shown to the admin as-is."""


# ─────────────────────────── Helpers ───────────────────────────

def is_master(context):
    return bool(context.bot_data.get("master"))


def is_owner(user_id):
    return user_id in core.OWNER_IDS


async def guard(update, context, target_id):
    """Return the bot document if the user may manage it from this bot, otherwise None."""
    user_id = update.effective_user.id
    if is_master(context):
        if not is_owner(user_id):
            return None
    elif target_id != context.bot_data["bot_id"]:
        return None
    doc = await core.get_bot(target_id)
    if not doc:
        return None
    if not is_master(context) and not (is_owner(user_id) or user_id in doc["admins"]):
        return None
    return doc


async def answer(query, text=None, alert=False):
    try:
        await query.answer(text, show_alert=alert)
    except BadRequest:
        pass


async def present(update, text, markup):
    """Edit the panel message when a button was pressed, otherwise send a new message."""
    query = update.callback_query
    if query and query.message and not query.message.photo:
        try:
            await query.message.edit_text(text, reply_markup=markup)
            return
        except BadRequest as error:
            if "not modified" in str(error).lower():
                return
    await update.effective_chat.send_message(text, reply_markup=markup)


def target_bot(context, doc):
    if doc["_id"] == context.bot_data["bot_id"]:
        return context.bot
    app = core.RUNNING.get(doc["_id"])
    if not app:
        raise UserError("This bot is currently stopped. Start it from the main bot first.")
    return app.bot


def fmt_time(value):
    if not value:
        return "—"
    return value.astimezone(core.TZ).strftime("%d %b, %I:%M %p")


def status_line(doc):
    if not doc["running"]:
        return "⛔ Stopped"
    return "🟢 Live" if doc["live"] else "🟡 Setup Mode"


def show_link(value):
    return esc(value) if value else "<i>Not set</i>"


# ─────────────────────────── Media helpers ───────────────────────────

def extract_media(message):
    if message.photo:
        return message.photo[-1].file_id, "photo", "image.jpg"
    if message.animation:
        return message.animation.file_id, "animation", message.animation.file_name or "animation.mp4"
    if message.video:
        return message.video.file_id, "video", message.video.file_name or "video.mp4"
    if message.audio:
        return message.audio.file_id, "audio", message.audio.file_name or "audio.mp3"
    if message.voice:
        return message.voice.file_id, "voice", "voice.ogg"
    if message.document:
        return message.document.file_id, "document", message.document.file_name or "file"
    return None


async def download(context, file_id):
    try:
        file = await context.bot.get_file(file_id)
    except BadRequest as error:
        if "too big" in str(error).lower():
            raise UserError(
                "Files larger than 20 MB cannot be transferred between bots. "
                "Please add this file from the coaching bot's own /admin panel."
            ) from error
        raise
    return bytes(await file.download_as_bytearray())


async def upload_bytes(bot, chat_id, data, kind, filename):
    """Upload raw bytes through a specific bot and return that bot's file_id."""
    try:
        if kind == "photo":
            sent = await bot.send_photo(chat_id, data)
            file_id = sent.photo[-1].file_id
        elif kind == "video":
            sent = await bot.send_video(chat_id, data, filename=filename)
            file_id = sent.video.file_id
        elif kind == "animation":
            sent = await bot.send_animation(chat_id, data, filename=filename)
            file_id = sent.animation.file_id
        elif kind == "audio":
            sent = await bot.send_audio(chat_id, data, filename=filename)
            file_id = sent.audio.file_id
        elif kind == "voice":
            sent = await bot.send_voice(chat_id, data)
            file_id = sent.voice.file_id
        else:
            sent = await bot.send_document(chat_id, data, filename=filename)
            file_id = sent.document.file_id
    except (BadRequest, TelegramError) as error:
        if "chat not found" in str(error).lower() or "forbidden" in type(error).__name__.lower():
            raise UserError(
                f"Please open @{bot.username} and tap <b>Start</b> once, then try again. "
                "This is required to upload files from the main bot."
            ) from error
        raise
    try:
        await sent.delete()
    except TelegramError:
        pass
    return file_id


async def to_target(context, doc, file_id, kind, filename, chat_id):
    """Make a file usable by the target bot (file IDs are unique per bot)."""
    if doc["_id"] == context.bot_data["bot_id"]:
        return file_id
    bot = target_bot(context, doc)
    data = await download(context, file_id)
    return await upload_bytes(bot, chat_id, data, kind, filename)


def make_banner(data):
    from PIL import Image, ImageOps

    image = Image.open(io.BytesIO(data))
    image = ImageOps.exif_transpose(image).convert("RGB")
    image = ImageOps.fit(image, (1280, 720), method=Image.LANCZOS, centering=(0.5, 0.5))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=95, optimize=True)
    return output.getvalue()


def image_file_id(message):
    if message.photo:
        return message.photo[-1].file_id
    if message.document and (message.document.mime_type or "").startswith("image/"):
        return message.document.file_id
    return None


# ─────────────────────────── Section views ───────────────────────────

def back(tid, section="main", label="🔙 Back"):
    return [btn(label, cb=f"p:{tid}:{section}")]


async def main_view(doc, master):
    tid, s = doc["_id"], doc["settings"]
    users = await core.count_users(tid)
    is_support = doc["type"] == "support"
    text = (
        f"⚙️ <b>Control Panel</b>\n{DIV}\n"
        f"🤖 Bot: @{esc(doc['username'])}\n"
        f"🧩 Type: {({'support': '💬 Support Bot', 'store': '🛍️ Course Store Bot'}).get(doc['type'], '🎓 Coaching Bot')}\n"
        f"🏫 Coaching: {esc(s['coaching_name']) or '<i>Not set</i>'}\n"
        f"📶 Status: {status_line(doc)}\n"
        f"👥 Students: {users}\n{DIV}\n"
        "Select a section to configure."
    )
    p = f"p:{tid}:"
    rows = [
        [btn("🏫 Coaching Name", cb=p + "name"), btn("✏️ Welcome Text", cb=p + "welcome")],
        [btn("🖼️ Welcome Banner", cb=p + "banner"), btn("🎨 Banner Maker", cb=p + "ask:maker")],
    ]
    if doc["type"] == "store":
        rows = [
            [btn("🏫 Store Name", cb=p + "name"), btn("🆘 Purchase Contact", cb=p + "sup")],
            [btn("💬 Support Group", cb=p + "group", style="primary"),
             btn("🛍️ Store Link", cb=p + "storelink", style="primary")],
        ]
    elif is_support:
        rows.append([btn("🔘 Custom Buttons", cb=p + "btns", style="primary"),
                     btn("💬 Support Group", cb=p + "group", style="primary")])
    else:
        rows.append([btn("📚 Courses", cb=p + "courses", style="primary"),
                     btn("📖 Study Materials", cb=p + "mat", style="primary")])
        rows.append([btn("📢 Official Channel", cb=p + "off", style="primary"),
                     btn("🆘 Student Support", cb=p + "sup", style="primary")])
    rows += [
        [btn("📥 Import Users", cb=p + "ask:import"), btn("📤 Export Users", cb=p + "export")],
        [btn("⏰ Daily Messages", cb=p + "daily"), btn("📣 Broadcast", cb=p + "ask:broadcast")],
        [btn("📊 Statistics", cb=p + "stats"), btn("👥 Admins", cb=p + "admins")],
        [btn("🤖 Bot Profile", cb=p + "profile"),
         btn(f"✨ Premium Emoji: {'ON' if s['premium_emoji'] else 'OFF'}", cb=p + "premium")],
        [btn(f"🔒 Content Protection: {'ON' if s.get('protect_content', True) else 'OFF'}", cb=p + "protect",
             style="success" if s.get("protect_content", True) else None)],
        [btn("⏸️ Pause Bot", cb=p + "live", style="danger") if doc["live"]
         else btn("✅ Go Live", cb=p + "live", style="success")],
    ]
    if master:
        rows.append([
            btn("⛔ Stop Bot" if doc["running"] else "▶️ Start Bot", cb=p + "run"),
            btn("🗑️ Delete Bot", cb=p + "del", style="danger"),
        ])
        rows.append([btn("🔙 All Bots", cb="m:bots")])
    else:
        rows.append([btn("❌ Close", cb=p + "close")])
    return text, kb(rows)


def name_view(doc):
    tid, name = doc["_id"], doc["settings"]["coaching_name"]
    text = (
        f"🏫 <b>Coaching Name</b>\n{DIV}\n"
        f"Current: <b>{esc(name) or '<i>Not set</i>'}</b>\n\n"
        "This name appears in the welcome message, file captions and daily messages."
    )
    return text, kb([[btn("✏️ Change Name", cb=f"p:{tid}:ask:name", style="primary")], back(tid)])


def welcome_view(doc):
    tid, s = doc["_id"], doc["settings"]
    custom = bool(s["welcome_text"])
    default = texts.SUPPORT_WELCOME if doc["type"] == "support" else texts.DEFAULT_WELCOME
    preview = fill(s["welcome_text"] or default,
                   name=esc(s["coaching_name"] or "Your Coaching"), first_name="Student")
    text = (
        f"✏️ <b>Welcome Message</b>\n{DIV}\n"
        f"Mode: <b>{'Custom' if custom else 'Default'}</b>\n\n"
        f"<b>Preview:</b>\n\n{preview}"
    )
    rows = [[btn("✏️ Change Message", cb=f"p:{tid}:ask:welcome", style="primary")]]
    if custom:
        rows.append([btn("♻️ Reset to Default", cb=f"p:{tid}:clr:welcome_text")])
    rows.append(back(tid))
    return text[:3800], kb(rows)


def banner_view(doc):
    tid, has = doc["_id"], bool(doc["settings"]["banner_file_id"])
    text = (
        f"🖼️ <b>Welcome Banner</b>\n{DIV}\n"
        f"Status: {'✅ Banner is set' if has else '❌ No banner (text-only welcome)'}\n\n"
        "Upload any photo and it will be auto-resized to a perfect 1280×720 banner.\n"
        "Open the bot and tap /start to see it."
    )
    rows = [[btn("📤 Upload Banner", cb=f"p:{tid}:ask:banner", style="primary")]]
    if has:
        rows.append([btn("🗑️ Remove Banner", cb=f"p:{tid}:clr:banner_file_id", style="danger")])
    rows.append(back(tid))
    return text, kb(rows)


def courses_view(doc):
    tid, s = doc["_id"], doc["settings"]
    preview = core.format_courses(s["courses"], limit=1800) if s["courses"] else "<i>No courses added yet.</i>"
    text = (
        f"📚 <b>Available Courses</b>\n{DIV}\n"
        f"Courses: <b>{len(s['courses'])}</b>\n"
        f"Batches channel: {show_link(s['courses_channel'])}\n{DIV}\n\n{preview}"
    )
    rows = [
        [btn("📝 Set Course List", cb=f"p:{tid}:ask:courses", style="primary")],
        [btn("🔗 Batches Channel", cb=f"p:{tid}:ask:courses_channel")],
    ]
    if s["courses"]:
        rows.append([btn("🗑️ Clear Course List", cb=f"p:{tid}:clrcourses", style="danger")])
    if s["courses_channel"]:
        rows.append([btn("🧹 Remove Channel Link", cb=f"p:{tid}:clr:courses_channel")])
    rows.append(back(tid))
    return text, kb(rows)


def materials_view(doc):
    tid, s = doc["_id"], doc["settings"]
    text = (
        f"📖 <b>Study Materials</b>\n{DIV}\n"
        f"📦 Files: <b>{len(s['materials'])}</b>\n"
        f"🔗 Test series channel: {show_link(s['test_channel'])}\n"
        f"🔗 Study material channel: {show_link(s['study_channel'])}\n{DIV}\n"
        "Files appear under <b>PDFs &amp; Test Series</b>, followed by the test series channel link. "
        "If no files are added, students go straight to the channel link."
    )
    rows = [
        [btn("➕ Add Files", cb=f"p:{tid}:ask:files", style="success"),
         btn("📋 Manage Files", cb=f"p:{tid}:fl:0")],
        [btn("🔗 Test Series Channel", cb=f"p:{tid}:ask:test_channel")],
        [btn("🔗 Study Material Channel", cb=f"p:{tid}:ask:study_channel")],
    ]
    if s["test_channel"]:
        rows.append([btn("🧹 Remove Test Series Link", cb=f"p:{tid}:clr:test_channel")])
    if s["study_channel"]:
        rows.append([btn("🧹 Remove Study Material Link", cb=f"p:{tid}:clr:study_channel")])
    rows.append(back(tid))
    return text, kb(rows)


def files_view(doc, page):
    tid, items = doc["_id"], doc["settings"]["materials"]
    size = 8
    pages = max(1, (len(items) + size - 1) // size)
    page = min(max(page, 0), pages - 1)
    chunk = items[page * size:(page + 1) * size]
    text = (
        f"📋 <b>Manage Files</b>\n{DIV}\n"
        + (f"Total: <b>{len(items)}</b> · Page {page + 1}/{pages}\n\nTap a file to <b>delete</b> it."
           if items else "<i>No files added yet.</i>")
    )
    rows = [[btn(f"🗑️ {item['name'][:45]}", cb=f"p:{tid}:fdel:{item['id']}:{page}")] for item in chunk]
    nav = []
    if page > 0:
        nav.append(btn("◀️ Previous", cb=f"p:{tid}:fl:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("Next ▶️", cb=f"p:{tid}:fl:{page + 1}"))
    rows.append(nav)
    rows.append(back(tid, "mat"))
    return text, kb(rows)


def official_view(doc):
    tid, link = doc["_id"], doc["settings"]["official_channel"]
    text = f"📢 <b>Official Channel</b>\n{DIV}\nLink: {show_link(link)}"
    rows = [[btn("🔗 Set Channel Link", cb=f"p:{tid}:ask:official_channel", style="primary")]]
    if link:
        rows.append([btn("🧹 Remove Link", cb=f"p:{tid}:clr:official_channel")])
    rows.append(back(tid))
    return text, kb(rows)


def support_view(doc):
    tid, username = doc["_id"], doc["settings"]["support_username"]
    text = (
        f"🆘 <b>Student Support</b>\n{DIV}\n"
        f"Username: {'@' + esc(username) if username else '<i>Not set</i>'}\n\n"
        "Students see this username and a button that opens a direct chat with it."
    )
    rows = [[btn("✏️ Set Username", cb=f"p:{tid}:ask:support_username", style="primary")]]
    if username:
        rows.append([btn("🧹 Remove Username", cb=f"p:{tid}:clr:support_username")])
    rows.append(back(tid))
    return text, kb(rows)


def daily_view(doc):
    tid, s, state = doc["_id"], doc["settings"], doc["state"]
    lines = [f"⏰ <b>Daily Messages</b>\n{DIV}"]
    rows = []
    for slot, icon, title in (("morning", "🌅", "Morning"), ("evening", "🌙", "Evening")):
        cfg = s[slot]
        last = state.get(f"{slot}_last") or {}
        mode = "Custom message" if cfg["custom"] else f"Rotating ({len(texts.MORNING if slot == 'morning' else texts.EVENING)} messages)"
        lines.append(
            f"{icon} <b>{title}:</b> {'🟢 ON' if cfg['enabled'] else '🔴 OFF'} at <b>{cfg['time']}</b>\n"
            f"      Message: {mode}\n"
            f"      Last run: {fmt_time(last.get('at'))}"
            + (f" · Sent {last.get('sent', 0)} · Failed {last.get('failed', 0)}" if last else "")
        )
        rows.append([
            btn(f"{icon} {title}: {'ON' if cfg['enabled'] else 'OFF'}", cb=f"p:{tid}:dtog:{slot}",
                style="success" if cfg["enabled"] else "danger"),
            btn("⏰ Set Time", cb=f"p:{tid}:ask:{slot}_time"),
        ])
        custom_row = [btn(f"✏️ Custom {title}", cb=f"p:{tid}:ask:{slot}_custom")]
        if cfg["custom"]:
            custom_row.append(btn("♻️ Use Rotating", cb=f"p:{tid}:dreset:{slot}"))
        rows.append(custom_row)
    channel = s.get("daily_channel", "")
    lines.append(f"📢 <b>Channel:</b> {show_link(channel)}\n      A Join button appears below every daily message.")
    channel_row = [btn("🔗 Daily Channel", cb=f"p:{tid}:ask:daily_channel")]
    if channel:
        channel_row.append(btn("🧹 Remove", cb=f"p:{tid}:clr:daily_channel"))
    rows.append(channel_row)
    rows.append([btn("👁️ Preview Morning", cb=f"p:{tid}:dprev:morning"),
                 btn("👁️ Preview Evening", cb=f"p:{tid}:dprev:evening")])
    rows.append(back(tid))
    lines.append(f"{DIV}\nEach message is auto-deleted after 24 hours, when the next one is sent.")
    return "\n\n".join(lines), kb(rows)


def buttons_view(doc):
    tid, buttons = doc["_id"], doc["settings"]["buttons"]
    text = (
        f"🔘 <b>Custom Buttons</b>\n{DIV}\n"
        + (f"Buttons: <b>{len(buttons)}</b>\n\nTap a button to add content, rename or delete it."
           if buttons else "<i>No buttons yet.</i> Students only see the welcome message.")
        + f"\n{DIV}\nButtons appear below the welcome message. Each one can hold text, photos, videos, PDFs or any file."
    )
    rows = [[btn(f"🔘 {b['name'][:40]} · {len(b['items'])} item(s)", cb=f"p:{tid}:bv:{b['id']}")] for b in buttons]
    rows.append([btn("➕ Add Button", cb=f"p:{tid}:ask:btn_name", style="success")])
    rows.append(back(tid))
    return text, kb(rows)


def button_view(doc, button_id):
    tid = doc["_id"]
    button = core.find_button(doc, button_id)
    if not button:
        return buttons_view(doc)
    kinds = {}
    for item in button["items"]:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    summary = ", ".join(f"{count} {kind}" for kind, count in kinds.items()) or "No content yet"
    text = (
        f"🔘 <b>{esc(button['name'])}</b>\n{DIV}\n"
        f"📦 Items: <b>{len(button['items'])}</b> ({esc(summary)})\n{DIV}\n"
        "Students receive all items in order when they tap this button."
    )
    p = f"p:{tid}:"
    return text, kb([
        [btn("➕ Add Content", cb=p + f"bitems:{button_id}", style="success"),
         btn("👁️ Preview", cb=p + f"bprev:{button_id}")],
        [btn("✏️ Rename", cb=p + f"bren:{button_id}"),
         btn("🧹 Clear Content", cb=p + f"bclear:{button_id}")],
        [btn("🗑️ Delete Button", cb=p + f"bdel:{button_id}", style="danger")],
        back(tid, "btns", "🔙 All Buttons"),
    ])


def group_view(doc):
    tid, group = doc["_id"], doc["settings"]["group_id"]
    text = (
        f"💬 <b>Support Group</b>\n{DIV}\n"
        f"Status: {'✅ Connected (<code>' + str(group) + '</code>)' if group else '❌ Not connected'}\n{DIV}\n"
        "<b>How to connect:</b>\n"
        "1️⃣ Create a Telegram group and enable <b>Topics</b> (Group Settings → Topics).\n"
        f"2️⃣ Add @{esc(doc['username'])} to the group and make it an <b>admin</b> with the <b>Manage Topics</b> permission.\n"
        "3️⃣ Send /setgroup in that group.\n\n"
        "Every student who starts the bot gets a personal topic with their details. "
        "Reply inside the topic to answer them. Use the Ban button on the details card to block a student."
    )
    rows = []
    if group:
        rows.append([btn("🔌 Disconnect Group", cb=f"p:{tid}:clr:group_id", style="danger")])
    rows.append(back(tid))
    return text, kb(rows)


async def stats_view(doc):
    tid = doc["_id"]
    st = await core.stats(tid)
    text = (
        f"📊 <b>Statistics</b> · @{esc(doc['username'])}\n{DIV}\n"
        f"👥 Total students: <b>{st['total']}</b>\n"
        f"🆕 Joined today: <b>{st['today']}</b>\n"
        f"⚡ Active (24 hours): <b>{st['active_24h']}</b>\n"
        f"📅 Active (7 days): <b>{st['active_7d']}</b>\n"
        f"🚫 Blocked the bot: <b>{st['blocked']}</b>\n{DIV}\n"
        f"🕒 Updated: {core.now_local().strftime('%d %b, %I:%M %p')}"
    )
    return text, kb([[btn("🔄 Refresh", cb=f"p:{tid}:stats")], back(tid)])


async def admins_view(doc):
    tid = doc["_id"]
    lines = [f"👥 <b>Admins</b> · @{esc(doc['username'])}\n{DIV}", "👑 Main owner: full access to every bot"]
    rows = [[btn("➕ Add Admin", cb=f"p:{tid}:ask:admin_add", style="success")]]
    if not doc["admins"]:
        lines.append("<i>No coaching admins added yet.</i>")
    for admin_id in doc["admins"]:
        name = await core.user_name(tid, admin_id)
        label = f"{name} ({admin_id})" if name else str(admin_id)
        lines.append(f"• {esc(label)}")
        rows.append([btn(f"➖ Remove {label[:30]}", cb=f"p:{tid}:adel:{admin_id}", style="danger")])
    lines.append(f"{DIV}\nAdmins can open /admin in this bot to manage it. They must start the bot once.")
    rows.append(back(tid))
    return "\n".join(lines), kb(rows)


async def profile_view(context, doc):
    tid = doc["_id"]
    try:
        bot = target_bot(context, doc)
        name = (await bot.get_my_name()).name
        desc = (await bot.get_my_description()).description
        about = (await bot.get_my_short_description()).short_description
    except UserError as error:
        return f"🤖 <b>Bot Profile</b>\n{DIV}\n⚠️ {error}", kb([back(tid)])
    except TelegramError:
        name = desc = about = ""
    text = (
        f"🤖 <b>Bot Profile</b> · @{esc(doc['username'])}\n{DIV}\n"
        f"<b>Name:</b> {esc(name) or '<i>Not set</i>'}\n\n"
        f"<b>Description</b> (shown before Start):\n{esc(desc) or '<i>Not set</i>'}\n\n"
        f"<b>About</b> (shown on profile):\n{esc(about) or '<i>Not set</i>'}\n{DIV}\n"
        "ℹ️ Profile photo and description picture can only be changed in @BotFather."
    )
    return text[:4000], kb([
        [btn("✏️ Name", cb=f"p:{tid}:ask:profile_name"), btn("✏️ Description", cb=f"p:{tid}:ask:profile_desc")],
        [btn("✏️ About", cb=f"p:{tid}:ask:profile_about")],
        back(tid),
    ])


async def section(context, doc, name, master, page=0):
    if name == "name":
        return name_view(doc)
    if name == "welcome":
        return welcome_view(doc)
    if name == "banner":
        return banner_view(doc)
    if name == "courses":
        return courses_view(doc)
    if name == "mat":
        return materials_view(doc)
    if name == "fl":
        return files_view(doc, page)
    if name == "off":
        return official_view(doc)
    if name == "sup":
        return support_view(doc)
    if name == "daily":
        return daily_view(doc)
    if name == "stats":
        return await stats_view(doc)
    if name == "admins":
        return await admins_view(doc)
    if name == "profile":
        return await profile_view(context, doc)
    if name == "btns":
        return buttons_view(doc)
    if name == "group":
        return group_view(doc)
    return await main_view(doc, master)


# Which section to return to after each input
RETURN_TO = {
    "name": "name", "welcome": "welcome", "banner": "banner", "maker": "main",
    "courses": "courses", "courses_channel": "courses", "files": "mat",
    "test_channel": "mat", "study_channel": "mat", "official_channel": "off",
    "support_username": "sup", "morning_time": "daily", "evening_time": "daily",
    "morning_custom": "daily", "evening_custom": "daily", "daily_channel": "daily", "admin_add": "admins",
    "profile_name": "profile", "profile_desc": "profile", "profile_about": "profile",
    "broadcast": "main", "btn_name": "btns", "import": "main",
}


async def finish(update, context, doc, field, note):
    """Clear the pending input and show the updated section as a new message."""
    context.user_data.pop("await", None)
    fresh = await core.get_bot(doc["_id"])
    text, markup = await section(context, fresh, RETURN_TO.get(field, "main"), is_master(context))
    await update.effective_chat.send_message(f"✅ {note}\n\n{text}"[:4096], reply_markup=markup)


# ─────────────────────────── Callback router (p:) ───────────────────────────

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    parts = query.data.split(":")
    try:
        tid = int(parts[1])
    except (IndexError, ValueError):
        await answer(query)
        return
    action = parts[2] if len(parts) > 2 else "main"
    args = parts[3:]
    doc = await guard(update, context, tid)
    if not doc:
        await answer(query, "You are not authorised to manage this bot.", True)
        return
    master = is_master(context)
    user_id = update.effective_user.id
    if action != "ask":
        context.user_data.pop("await", None)

    try:
        await _dispatch(update, context, query, doc, tid, action, args, master, user_id)
    except UserError as error:
        await answer(query)
        await update.effective_chat.send_message(f"⚠️ {error}")


async def _dispatch(update, context, query, doc, tid, action, args, master, user_id):
    s = doc["settings"]

    if action in ("main", "name", "welcome", "banner", "courses", "mat", "off", "sup",
                  "daily", "stats", "admins", "profile", "btns", "group"):
        await answer(query)
        await present(update, *await section(context, doc, action, master))
        return

    if action == "fl":
        await answer(query)
        page = int(args[0]) if args and args[0].isdigit() else 0
        await present(update, *files_view(doc, page))
        return

    if action == "ask":
        field = args[0] if args else ""
        if field not in texts.ASK:
            await answer(query)
            return
        if field == "admin_add" and not is_owner(user_id):
            await answer(query, "Only the main owner can manage admins.", True)
            return
        await answer(query)
        context.user_data["await"] = {"k": field, "t": tid}
        prompt = texts.ASK[field]
        if field == "broadcast":
            prompt += f"\n\n👥 Recipients: <b>{await core.count_users(tid)}</b> students of @{esc(doc['username'])}"
        if field == "files":
            markup = kb([[btn("✅ Done", cb=f"p:{tid}:mat", style="success")]])
        else:
            markup = kb([[btn("❌ Cancel", cb=f"p:{tid}:{RETURN_TO.get(field, 'main')}", style="danger")]])
        await present(update, prompt, markup)
        return

    if action == "clr":
        field = args[0] if args else ""
        if field in ("welcome_text", "banner_file_id", "courses_channel", "test_channel",
                     "study_channel", "official_channel", "support_username", "daily_channel"):
            await core.set_setting(tid, field, "")
        elif field == "group_id":
            await core.set_setting(tid, "group_id", 0)
        await answer(query, "Updated.")
        back_to = {"welcome_text": "welcome", "banner_file_id": "banner", "courses_channel": "courses",
                   "test_channel": "mat", "study_channel": "mat", "official_channel": "off",
                   "support_username": "sup", "group_id": "group",
                   "daily_channel": "daily"}.get(field, "main")
        await present(update, *await section(context, await core.get_bot(tid), back_to, master))
        return

    if action == "storelink":
        import store  # local import avoids a circular import at load time
        url = store.store_url(tid)
        await answer(query)
        await update.effective_chat.send_message(
            f"🛍️ <b>Store Link</b> · @{esc(doc['username'])}\n{DIV}\n"
            + (f"<code>{esc(url)}</code>\n\nThe <b>Open Store</b> menu button is already set in the bot. "
               "Use this link only if you want to set it manually in @BotFather → Bot Settings → Menu Button."
               if url else "⚠️ <code>WEB_URL</code> is not set in Heroku Config Vars.")
        )
        return

    if action == "export":
        await answer(query, "Preparing the users file…")
        await send_export(context, doc, update.effective_chat.id)
        return

    if action == "wbsend":
        batch = args[0] if args else ""
        await answer(query, "Sending welcome back message…")
        try:
            await query.message.edit_reply_markup(None)
        except BadRequest:
            pass
        context.application.create_task(run_welcome_back(context, doc, batch, update.effective_chat.id))
        return

    button_id = args[0] if args else ""

    if action == "bv":
        await answer(query)
        await present(update, *button_view(doc, button_id))
        return

    if action in ("bitems", "bren"):
        if not core.find_button(doc, button_id):
            await answer(query, "This button no longer exists.", True)
            return
        await answer(query)
        field = "btn_items" if action == "bitems" else "btn_rename"
        context.user_data["await"] = {"k": field, "t": tid, "b": button_id}
        label, style = ("✅ Done", "success") if action == "bitems" else ("❌ Cancel", "danger")
        await present(update, texts.ASK[field], kb([[btn(label, cb=f"p:{tid}:bv:{button_id}", style=style)]]))
        return

    if action == "bclear":
        await core.clear_button_items(tid, button_id)
        await answer(query, "Content cleared.")
        await present(update, *button_view(await core.get_bot(tid), button_id))
        return

    if action == "bdel":
        await core.delete_button(tid, button_id)
        await answer(query, "Button deleted.")
        await present(update, *buttons_view(await core.get_bot(tid)))
        return

    if action == "bprev":
        button = core.find_button(doc, button_id)
        if not button or not button["items"]:
            await answer(query, "This button has no content yet.", True)
            return
        if tid != context.bot_data["bot_id"]:
            await answer(query, f"Open @{doc['username']} and tap the button there to preview its content.", True)
            return
        await answer(query, "📤 Sending preview…")
        for item in button["items"]:
            await core.safe_call(lambda i=item: support.send_item(context.bot, update.effective_chat.id, i, False))
        return

    if action == "clrcourses":
        await core.set_setting(tid, "courses", [])
        await answer(query, "Course list cleared.")
        await present(update, *courses_view(await core.get_bot(tid)))
        return

    if action == "fdel":
        item_id = args[0] if args else ""
        page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
        await core.remove_material(tid, item_id)
        await answer(query, "File deleted.")
        await present(update, *files_view(await core.get_bot(tid), page))
        return

    if action == "dtog":
        slot = args[0] if args and args[0] in ("morning", "evening") else "morning"
        await core.set_setting(tid, f"{slot}.enabled", not s[slot]["enabled"])
        await answer(query, "Updated.")
        await present(update, *daily_view(await core.get_bot(tid)))
        return

    if action == "dreset":
        slot = args[0] if args and args[0] in ("morning", "evening") else "morning"
        await core.set_setting(tid, f"{slot}.custom", "")
        await answer(query, "Rotating messages enabled.")
        await present(update, *daily_view(await core.get_bot(tid)))
        return

    if action == "dprev":
        slot = args[0] if args and args[0] in ("morning", "evening") else "morning"
        await answer(query)
        index = doc["state"].get(f"{slot}_index", 0)
        text = student.daily_text(doc, slot, update.effective_user.first_name or "Student", index)
        await update.effective_chat.send_message(
            f"👁️ <b>Preview</b> (buttons: Start Studying, Contact Support)\n{DIV}\n\n{text}"
        )
        return

    if action == "adel":
        if not is_owner(user_id):
            await answer(query, "Only the main owner can manage admins.", True)
            return
        if args and args[0].isdigit():
            await core.remove_admin(tid, int(args[0]))
        await answer(query, "Admin removed.")
        await present(update, *await admins_view(await core.get_bot(tid)))
        return

    if action == "premium":
        enabled = not s["premium_emoji"]
        await core.set_setting(tid, "premium_emoji", enabled)
        if enabled:
            await answer(query, "Premium emoji enabled. Icons appear only if this bot was created from a "
                                "Telegram Premium account and emojis are configured in the main bot.", True)
        else:
            await answer(query, "Premium emoji disabled. Standard emojis will be used.")
        await present(update, *await main_view(await core.get_bot(tid), master))
        return

    if action == "protect":
        enabled = not s.get("protect_content", True)
        await core.set_setting(tid, "protect_content", enabled)
        if enabled:
            await answer(query, "🔒 Content protection is ON. Students cannot forward, save or copy anything "
                                "this bot sends, and screenshots are blocked on Android.", True)
        else:
            await answer(query, "🔓 Content protection is OFF. Students can now forward and save content.", True)
        await present(update, *await main_view(await core.get_bot(tid), master))
        return

    if action == "live":
        if not doc["live"] and not s["coaching_name"]:
            await answer(query, "Please set the coaching name before going live.", True)
            return
        await core.set_top(tid, live=not doc["live"])
        await answer(query, "🟢 The bot is now live for students!" if not doc["live"]
                     else "⏸️ The bot is paused. Students now see the setup message.", True)
        await present(update, *await main_view(await core.get_bot(tid), master))
        return

    if action == "setbanner":
        await answer(query, "Setting banner…")
        message = query.message
        if not message or not message.photo:
            raise UserError("Banner not found. Please create it again.")
        data = await download(context, message.photo[-1].file_id)
        file_id = await upload_bytes(target_bot(context, doc), update.effective_chat.id, data, "photo", "banner.jpg")
        await core.set_setting(tid, "banner_file_id", file_id)
        await message.edit_caption(caption="✅ <b>This banner is now the welcome banner.</b>")
        return

    if action == "bcgo":
        pending = context.user_data.pop("bc", None)
        if not pending or pending["t"] != tid:
            await answer(query, "This broadcast has expired. Please start again.", True)
            return
        await answer(query, "Preparing broadcast…")
        payload = await build_payload(context, doc, pending["msg"], update.effective_chat.id)
        await query.message.edit_text("📣 <b>Broadcast started.</b> You will receive a report when it finishes.")
        context.application.create_task(run_broadcast(context, doc, payload, update.effective_chat.id))
        return

    if action == "close":
        await answer(query)
        try:
            await query.message.delete()
        except BadRequest:
            pass
        return

    # ── Master-only actions ──
    if not master:
        await answer(query)
        return

    if action == "run":
        await answer(query, "Please wait…")
        if doc["running"]:
            await core.HOOKS["stop"](tid, persist=True)
        else:
            try:
                await core.HOOKS["start"](tid)
            except Exception as error:  # noqa: BLE001
                raise UserError(f"Could not start the bot: {esc(str(error))}") from error
        await present(update, *await main_view(await core.get_bot(tid), master))
        return

    if action == "del":
        await answer(query)
        await present(update, (
            f"🗑️ <b>Delete @{esc(doc['username'])}?</b>\n\n"
            "This stops the bot and permanently deletes its settings, files list and student data. "
            "This cannot be undone."
        ), kb([
            [btn("✅ Yes, Delete Permanently", cb=f"p:{tid}:delyes", style="danger")],
            [btn("❌ Cancel", cb=f"p:{tid}:main")],
        ]))
        return

    if action == "delyes":
        await answer(query, "Deleting…")
        await core.HOOKS["stop"](tid, persist=False)
        await core.delete_bot(tid)
        await present(update, *await bots_view())
        return

    await answer(query)


# ─────────────────────────── Text / media input ───────────────────────────

async def on_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    message = update.effective_message
    pending = context.user_data.get("await")
    if not pending:
        if context.bot_data.get("type") == "support":
            await support.user_message(update, context)
        elif not is_master(context):
            await message.reply_text(texts.USE_MENU)
        return
    kind = pending["k"]
    try:
        if kind == "clone":
            await input_clone(update, context)
            return
        if kind == "emoji":
            await input_emoji(update, context, pending)
            return
        doc = await guard(update, context, pending["t"])
        if not doc:
            context.user_data.pop("await", None)
            return
        handler = INPUTS.get(kind)
        if handler:
            await handler(update, context, doc, kind)
    except UserError as error:
        await message.reply_text(f"⚠️ {error}")


def need_text(message, limit=None):
    text = (message.text or "").strip()
    if not text:
        raise UserError("Please send text.")
    if limit and len(text) > limit:
        raise UserError(f"Too long. Maximum {limit} characters allowed.")
    return text


async def in_name(update, context, doc, field):
    name = need_text(update.effective_message, 64)
    await core.set_setting(doc["_id"], "coaching_name", name)
    await finish(update, context, doc, field, "Coaching name saved.")


async def in_welcome(update, context, doc, field):
    need_text(update.effective_message, 900)
    await core.set_setting(doc["_id"], "welcome_text", update.effective_message.text_html)
    await finish(update, context, doc, field, "Welcome message saved.")


async def in_link(update, context, doc, field):
    link = core.normalize_link(update.effective_message.text)
    if not link:
        raise UserError("Please send a valid link, e.g. https://t.me/yourchannel or @yourchannel")
    await core.set_setting(doc["_id"], field, link)
    await finish(update, context, doc, field, f"{texts.LINK_FIELDS.get(field, 'Link')} saved.")


async def in_support(update, context, doc, field):
    username = core.normalize_username(update.effective_message.text)
    if not username:
        raise UserError("Please send a valid username, e.g. @yourusername")
    await core.set_setting(doc["_id"], "support_username", username)
    await finish(update, context, doc, field, "Support username saved.")


async def in_time(update, context, doc, field):
    match = re.fullmatch(r"([01]?\d|2[0-3])[:.]([0-5]\d)", (update.effective_message.text or "").strip())
    if not match:
        raise UserError("Please send the time in 24-hour HH:MM format, e.g. 07:00 or 20:00")
    value = f"{int(match.group(1)):02d}:{match.group(2)}"
    slot = field.split("_")[0]
    await core.set_setting(doc["_id"], f"{slot}.time", value)
    await finish(update, context, doc, field, f"{slot.title()} message time set to {value}.")


async def in_custom(update, context, doc, field):
    need_text(update.effective_message, 3000)
    slot = field.split("_")[0]
    await core.set_setting(doc["_id"], f"{slot}.custom", update.effective_message.text_html)
    await finish(update, context, doc, field, f"Custom {slot} message saved.")


async def in_admin(update, context, doc, field):
    message = update.effective_message
    user_id = None
    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        sender = getattr(origin, "sender_user", None)
        if not sender:
            raise UserError("This user hides their account in forwarded messages. Please send their numeric ID.")
        user_id = sender.id
    elif (message.text or "").strip().isdigit():
        user_id = int(message.text.strip())
    if not user_id:
        raise UserError("Please send a numeric Telegram ID or forward a message from the user.")
    await core.add_admin(doc["_id"], user_id)
    await finish(update, context, doc, field, f"Admin {user_id} added.")


async def in_profile(update, context, doc, field):
    limits = {"profile_name": 64, "profile_desc": 512, "profile_about": 120}
    text = need_text(update.effective_message, limits[field])
    bot = target_bot(context, doc)
    try:
        if field == "profile_name":
            await bot.set_my_name(name=text)
        elif field == "profile_desc":
            await bot.set_my_description(description=text)
        else:
            await bot.set_my_short_description(short_description=text)
    except TelegramError as error:
        raise UserError(f"Telegram rejected the update: {esc(str(error))}") from error
    await finish(update, context, doc, field, "Bot profile updated.")


async def in_courses(update, context, doc, field):
    message = update.effective_message
    raw = ""
    if message.document:
        name = (message.document.file_name or "").lower()
        if not (name.endswith(".txt") or (message.document.mime_type or "").startswith("text/")):
            raise UserError("Please send a .txt file or plain text.")
        raw = (await download(context, message.document.file_id)).decode("utf-8", errors="ignore")
    else:
        raw = message.text or ""
    courses = core.parse_courses(raw)
    if not courses:
        raise UserError("No courses found. Please send at least one course name.")
    await core.set_setting(doc["_id"], "courses", courses)
    await finish(update, context, doc, field, f"{len(courses)} courses saved and formatted.")


async def in_banner(update, context, doc, field):
    message = update.effective_message
    file_id = image_file_id(message)
    if not file_id:
        raise UserError("Please send a photo.")
    status = await message.reply_text("⏳ Creating your banner…")
    data = await asyncio.to_thread(make_banner, await download(context, file_id))
    if field == "maker":
        context.user_data.pop("await", None)
        await status.delete()
        await message.reply_photo(
            data,
            caption="✅ <b>Your banner is ready</b> (1280×720).",
            reply_markup=kb([
                [btn("✅ Set as Welcome Banner", cb=f"p:{doc['_id']}:setbanner", style="success")],
                back(doc["_id"], "main", "🔙 Control Panel"),
            ]),
        )
        return
    file_id = await upload_bytes(target_bot(context, doc), update.effective_chat.id, data, "photo", "banner.jpg")
    await core.set_setting(doc["_id"], "banner_file_id", file_id)
    await status.delete()
    await finish(update, context, doc, field, "Welcome banner resized to 1280×720 and saved.")


async def in_files(update, context, doc, field):
    message = update.effective_message
    media = extract_media(message)
    if not media:
        raise UserError("Please send a file (PDF, document, image, video or audio), or tap Done.")
    file_id, kind, filename = media
    title = (message.caption or "").strip().split("\n")[0][:60]
    if not title and kind != "photo":
        title = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename or "").replace("_", " ").strip()[:60]
    if not title:
        title = f"{kind.title()} {len(doc['settings']['materials']) + 1}"
    usable = await to_target(context, doc, file_id, kind, filename, update.effective_chat.id)
    await core.add_material(doc["_id"], title, usable, kind)
    total = len(doc["settings"]["materials"]) + 1
    await message.reply_text(
        f"✅ Added: <b>{esc(title)}</b>\n📦 Total files: <b>{total}</b>\n\nSend more files or tap Done.",
        reply_markup=kb([[btn("✅ Done", cb=f"p:{doc['_id']}:mat", style="success")]]),
    )


async def in_broadcast(update, context, doc, field):
    message = update.effective_message
    if not (message.text or extract_media(message)):
        raise UserError("This message type cannot be broadcast. Send text, photo, video, audio or a document.")
    context.user_data.pop("await", None)
    context.user_data["bc"] = {"t": doc["_id"], "msg": message}
    count = await core.count_users(doc["_id"])
    await message.reply_text(
        f"👆 This message will be sent to <b>{count}</b> students of @{esc(doc['username'])}.\n\nConfirm?",
        reply_markup=kb([
            [btn("✅ Send Now", cb=f"p:{doc['_id']}:bcgo", style="success")],
            [btn("❌ Cancel", cb=f"p:{doc['_id']}:main", style="danger")],
        ]),
    )


async def in_btn_name(update, context, doc, field):
    if len(doc["settings"]["buttons"]) >= 30:
        raise UserError("You can add up to 30 buttons.")
    name = need_text(update.effective_message, 60)
    button = await core.add_button(doc["_id"], name)
    context.user_data["await"] = {"k": "btn_items", "t": doc["_id"], "b": button["id"]}
    await update.effective_chat.send_message(
        f"✅ Button <b>{esc(name)}</b> created.\n\n" + texts.ASK["btn_items"],
        reply_markup=kb([[btn("✅ Done", cb=f"p:{doc['_id']}:bv:{button['id']}", style="success")]]),
    )


async def in_btn_rename(update, context, doc, field):
    name = need_text(update.effective_message, 60)
    button_id = context.user_data.get("await", {}).get("b", "")
    await core.rename_button(doc["_id"], button_id, name)
    context.user_data.pop("await", None)
    text, markup = button_view(await core.get_bot(doc["_id"]), button_id)
    await update.effective_chat.send_message("✅ Button renamed.\n\n" + text, reply_markup=markup)


async def in_btn_items(update, context, doc, field):
    message = update.effective_message
    button_id = context.user_data.get("await", {}).get("b", "")
    button = core.find_button(doc, button_id)
    if not button:
        context.user_data.pop("await", None)
        raise UserError("This button no longer exists.")
    if len(button["items"]) >= 20:
        raise UserError("A button can hold up to 20 items. Tap Done.")
    if message.text:
        item = {"kind": "text", "text": message.text_html}
    else:
        media = extract_media(message)
        if not media:
            raise UserError("Please send text, a photo, video, audio or any file.")
        file_id, kind, filename = media
        usable = await to_target(context, doc, file_id, kind, filename, update.effective_chat.id)
        item = {"kind": kind, "file_id": usable, "caption": message.caption_html if message.caption else ""}
    await core.add_button_item(doc["_id"], button_id, item)
    await message.reply_text(
        f"✅ Added to <b>{esc(button['name'])}</b> · Total items: <b>{len(button['items']) + 1}</b>\n\n"
        "Send more content or tap Done.",
        reply_markup=kb([[btn("✅ Done", cb=f"p:{doc['_id']}:bv:{button_id}", style="success")]]),
    )


async def in_import(update, context, doc, field):
    message = update.effective_message
    if not message.document:
        raise UserError("Please send the users file (.csv or .txt) as a document.")
    status = await message.reply_text("⏳ Reading the file and importing students…")
    users = core.parse_user_file(await download(context, message.document.file_id))
    if not users:
        await status.delete()
        raise UserError("No valid user IDs were found in this file.")
    batch = uuid.uuid4().hex[:8]
    added, existing = await core.import_users(doc["_id"], users, batch)
    context.user_data.pop("await", None)
    await status.delete()
    preview = fill(texts.WELCOME_BACK, first_name="Student", name=esc(student.coaching_name(doc)))
    await message.reply_text(
        f"✅ <b>Import Complete</b> · @{esc(doc['username'])}\n{DIV}\n"
        f"📄 Users in file: <b>{len(users)}</b>\n"
        f"🆕 Newly added: <b>{added}</b>\n"
        f"♻️ Already present: <b>{existing}</b>\n"
        f"👥 Total students now: <b>{await core.count_users(doc['_id'])}</b>\n{DIV}\n"
        "Broadcasts and daily messages now reach these students. Their topics are created when they "
        "next start the bot or send a message.\n\n"
        f"<b>Ready-made welcome back message:</b>\n\n{preview}",
        reply_markup=kb([
            [btn("✅ Send Welcome Back Message", cb=f"p:{doc['_id']}:wbsend:{batch}", style="success")],
            [btn("✏️ Write My Own Broadcast", cb=f"p:{doc['_id']}:ask:broadcast")],
            [btn("⏭️ Skip", cb=f"p:{doc['_id']}:main")],
        ]),
    )


INPUTS = {
    "name": in_name,
    "welcome": in_welcome,
    "banner": in_banner,
    "maker": in_banner,
    "courses": in_courses,
    "courses_channel": in_link,
    "test_channel": in_link,
    "study_channel": in_link,
    "official_channel": in_link,
    "daily_channel": in_link,
    "support_username": in_support,
    "files": in_files,
    "morning_time": in_time,
    "evening_time": in_time,
    "morning_custom": in_custom,
    "evening_custom": in_custom,
    "admin_add": in_admin,
    "profile_name": in_profile,
    "profile_desc": in_profile,
    "profile_about": in_profile,
    "broadcast": in_broadcast,
    "import": in_import,
    "btn_name": in_btn_name,
    "btn_rename": in_btn_rename,
    "btn_items": in_btn_items,
}


# ─────────────────────────── Broadcast ───────────────────────────

async def build_payload(context, doc, source, chat_id):
    if doc["_id"] == context.bot_data["bot_id"]:
        return {"mode": "copy", "chat": source.chat_id, "mid": source.message_id}
    if source.text:
        return {"mode": "text", "text": source.text_html}
    media = extract_media(source)
    if not media:
        raise UserError("This message type cannot be broadcast.")
    file_id, kind, filename = media
    usable = await to_target(context, doc, file_id, kind, filename, chat_id)
    caption = source.caption_html if source.caption else None
    return {"mode": "media", "kind": kind, "fid": usable, "caption": caption}


async def send_payload(bot, chat_id, payload, protect=True):
    if payload["mode"] == "copy":
        return await bot.copy_message(chat_id, payload["chat"], payload["mid"], protect_content=protect)
    if payload["mode"] == "text":
        return await bot.send_message(chat_id, payload["text"], protect_content=protect)
    senders = {
        "photo": bot.send_photo, "video": bot.send_video, "animation": bot.send_animation,
        "audio": bot.send_audio, "voice": bot.send_voice, "document": bot.send_document,
    }
    return await senders[payload["kind"]](chat_id, payload["fid"], caption=payload["caption"],
                                          protect_content=protect)


async def run_broadcast(context, doc, payload, admin_chat):
    bot = target_bot(context, doc)
    protect = student.protected(doc)
    users = [u["user_id"] async for u in core.iter_users(doc["_id"])]
    sent = failed = blocked = 0
    status = await context.bot.send_message(admin_chat, f"📣 Broadcasting to <b>{len(users)}</b> students…")
    for index, user_id in enumerate(users, 1):
        result, _ = await core.safe_call(lambda uid=user_id: send_payload(bot, uid, payload, protect))
        if result == "ok":
            sent += 1
        elif result == "blocked":
            blocked += 1
            await core.mark_blocked(doc["_id"], user_id)
        else:
            failed += 1
        if index % 100 == 0:
            try:
                await status.edit_text(f"📣 Broadcasting… {index}/{len(users)}")
            except TelegramError:
                pass
        await asyncio.sleep(0.04)
    report = (
        f"📣 <b>Broadcast Complete</b> · @{esc(doc['username'])}\n{DIV}\n"
        f"✅ Delivered: <b>{sent}</b>\n"
        f"🚫 Blocked / unavailable: <b>{blocked}</b>\n"
        f"⚠️ Failed: <b>{failed}</b>\n"
        f"👥 Total: <b>{len(users)}</b>"
    )
    try:
        await status.edit_text(report)
    except TelegramError:
        await context.bot.send_message(admin_chat, report)


async def run_welcome_back(context, doc, batch, admin_chat):
    bot = target_bot(context, doc)
    protect = student.protected(doc)
    name = esc(student.coaching_name(doc))
    markup = kb([[btn("🚀 Open Menu", cb="s:open", style="primary")]])
    users = [u async for u in core.iter_batch(doc["_id"], batch)]
    sent = failed = blocked = 0
    status = await context.bot.send_message(admin_chat, f"👋 Sending welcome back message to <b>{len(users)}</b> students…")
    for index, user in enumerate(users, 1):
        text = fill(texts.WELCOME_BACK, first_name=esc(user.get("first_name") or "Student"), name=name)
        result, _ = await core.safe_call(
            lambda uid=user["user_id"], t=text: bot.send_message(uid, t, reply_markup=markup, protect_content=protect))
        if result == "ok":
            sent += 1
        elif result == "blocked":
            blocked += 1
            await core.mark_blocked(doc["_id"], user["user_id"])
        else:
            failed += 1
        if index % 100 == 0:
            try:
                await status.edit_text(f"👋 Sending… {index}/{len(users)}")
            except TelegramError:
                pass
        await asyncio.sleep(0.04)
    report = (
        f"👋 <b>Welcome Back Message Sent</b> · @{esc(doc['username'])}\n{DIV}\n"
        f"✅ Delivered: <b>{sent}</b>\n"
        f"🚫 Blocked / unavailable: <b>{blocked}</b>\n"
        f"⚠️ Failed: <b>{failed}</b>\n"
        f"👥 Total: <b>{len(users)}</b>"
    )
    try:
        await status.edit_text(report)
    except TelegramError:
        await context.bot.send_message(admin_chat, report)


async def send_export(context, doc, chat_id):
    data, count = await core.export_users_csv(doc["_id"])
    filename = f"{doc['username']}-users-{core.now_local().strftime('%Y-%m-%d')}.csv"
    await context.bot.send_document(
        chat_id, data, filename=filename,
        caption=f"📤 <b>Users export</b> · @{esc(doc['username'])}\n👥 Students: <b>{count}</b>",
    )


# ─────────────────────────── Commands ───────────────────────────

async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    context.user_data.pop("await", None)
    if is_master(context):
        if is_owner(update.effective_user.id):
            text, markup = await master_home_view()
            await update.effective_chat.send_message(text, reply_markup=markup)
        return
    doc = await guard(update, context, context.bot_data["bot_id"])
    if not doc:
        return
    text, markup = await main_view(doc, False)
    await update.effective_chat.send_message(text, reply_markup=markup)


async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    if is_master(context):
        if is_owner(update.effective_user.id):
            text, markup = await bots_view(pick_broadcast=True)
            await update.effective_chat.send_message(text, reply_markup=markup)
        return
    doc = await guard(update, context, context.bot_data["bot_id"])
    if not doc:
        return
    context.user_data["await"] = {"k": "broadcast", "t": doc["_id"]}
    prompt = texts.ASK["broadcast"] + f"\n\n👥 Recipients: <b>{await core.count_users(doc['_id'])}</b> students"
    await update.effective_chat.send_message(
        prompt, reply_markup=kb([[btn("❌ Cancel", cb=f"p:{doc['_id']}:main", style="danger")]])
    )


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    if is_master(context):
        if is_owner(update.effective_user.id):
            text, markup = await overall_stats_view()
            await update.effective_chat.send_message(text, reply_markup=markup)
        return
    doc = await guard(update, context, context.bot_data["bot_id"])
    if doc:
        text, markup = await stats_view(doc)
        await update.effective_chat.send_message(text, reply_markup=markup)


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("await", None)
    context.user_data.pop("bc", None)
    await update.effective_message.reply_text("❌ Cancelled.")


# ─────────────────────────── Master bot ───────────────────────────

async def master_home_view():
    bots = await core.list_bots()
    live = sum(1 for b in bots if b["live"] and b["running"])
    stopped = sum(1 for b in bots if not b["running"])
    totals = await core.global_stats()
    text = (
        f"👑 <b>Master Control Panel</b>\n{DIV}\n"
        f"🤖 Total bots: <b>{len(bots)}</b>\n"
        f"🟢 Live: <b>{live}</b> · ⛔ Stopped: <b>{stopped}</b>\n"
        f"👥 Total students: <b>{totals['users']}</b>\n{DIV}\n"
        "Manage every coaching bot from one place."
    )
    return text, kb([
        [btn("➕ Clone New Bot", cb="m:clone", style="success")],
        [btn("🤖 My Bots", cb="m:bots", style="primary"), btn("📊 Overall Stats", cb="m:stats")],
        [btn("📣 Broadcast", cb="m:bc"), btn("✨ Premium Emoji Setup", cb="m:emoji")],
        [btn("📤 Export All Users", cb="m:export")],
    ])


async def bots_view(pick_broadcast=False):
    bots = await core.list_bots()
    title = "📣 <b>Select a bot to broadcast from</b>" if pick_broadcast else "🤖 <b>My Bots</b>"
    text = f"{title}\n{DIV}\n" + (f"Total: <b>{len(bots)}</b>" if bots else "<i>No bots yet. Tap Clone New Bot to create one.</i>")
    rows = []
    for b in bots:
        icon = "⛔" if not b["running"] else ("🟢" if b["live"] else "🟡")
        kind = {"support": "💬", "store": "🛍️"}.get(b["type"], "🎓")
        label = f"{icon}{kind} {b['settings']['coaching_name'] or b.get('name') or b['username']} · @{b['username']}"
        rows.append([btn(label[:60], cb=f"p:{b['_id']}:ask:broadcast" if pick_broadcast else f"p:{b['_id']}:main")])
    rows.append([btn("🔙 Home", cb="m:home")])
    return text, kb(rows)


async def overall_stats_view():
    bots = await core.list_bots()
    totals = await core.global_stats()
    lines = [
        f"📊 <b>Overall Statistics</b>\n{DIV}",
        f"🤖 Bots: <b>{len(bots)}</b>",
        f"👥 Total students: <b>{totals['users']}</b>",
        f"⚡ Active (24 hours): <b>{totals['active_24h']}</b>\n{DIV}",
    ]
    for b in bots:
        lines.append(f"• @{esc(b['username'])}: <b>{await core.count_users(b['_id'])}</b> students")
    return "\n".join(lines)[:4000], kb([[btn("🔄 Refresh", cb="m:stats")], [btn("🔙 Home", cb="m:home")]])


async def emoji_view():
    emap = await core.emoji_map()
    lines = [f"✨ <b>Premium Emoji Setup</b>\n{DIV}",
             "Set animated premium emojis for the student buttons. They are shared by all bots.\n"]
    for key, emoji, label in core.EMOJI_KEYS:
        lines.append(f"{emoji} {label}: {'✅ Set' if emap.get(key) else '—'}")
    lines.append(
        f"{DIV}\nℹ️ Premium emojis show only in bots created from a Telegram Premium account. "
        "Enable <b>Premium Emoji</b> in each bot's control panel."
    )
    return "\n".join(lines), kb([
        [btn("▶️ Start Setup", cb="m:estart", style="success")],
        [btn("🧹 Reset All", cb="m:ereset", style="danger")],
        [btn("🔙 Home", cb="m:home")],
    ])


async def emoji_prompt(update, context, pending, note=""):
    index = pending["i"]
    if index >= len(core.EMOJI_KEYS):
        context.user_data.pop("await", None)
        text, markup = await emoji_view()
        await update.effective_chat.send_message("✅ <b>Premium emoji setup complete!</b>\n\n" + text, reply_markup=markup)
        return
    key, emoji, label = core.EMOJI_KEYS[index]
    text = (
        (f"{note}\n\n" if note else "")
        + f"✨ <b>Premium Emoji Setup</b> ({index + 1}/{len(core.EMOJI_KEYS)})\n{DIV}\n"
        f"Send a premium emoji for: <b>{label}</b>\nStandard emoji: {emoji}"
    )
    markup = kb([[btn("⏭️ Skip", cb="m:eskip"), btn("✅ Finish", cb="m:edone", style="success")]])
    if update.callback_query:
        await present(update, text, markup)
    else:
        await update.effective_chat.send_message(text, reply_markup=markup)


async def input_emoji(update, context, pending):
    message = update.effective_message
    entities = list(message.entities or []) + list(message.caption_entities or [])
    emoji_id = next((e.custom_emoji_id for e in entities if e.type == MessageEntity.CUSTOM_EMOJI), None)
    if not emoji_id and message.sticker and message.sticker.custom_emoji_id:
        emoji_id = message.sticker.custom_emoji_id
    if not emoji_id:
        raise UserError("That is a standard emoji. Please send a <b>premium</b> (animated) emoji, or tap Skip.")
    await core.set_emoji(core.EMOJI_KEYS[pending["i"]][0], emoji_id)
    pending["i"] += 1
    await emoji_prompt(update, context, pending, note="✅ Saved.")


async def input_clone(update, context):
    message = update.effective_message
    token = (message.text or "").strip()
    if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", token):
        raise UserError("That does not look like a bot token. Copy the full token from @BotFather and send it again.")
    try:
        await message.delete()  # Remove the token from the chat for security
    except TelegramError:
        pass
    if token == core.BOT_TOKEN:
        raise UserError("This is the main bot's own token. Please send a different bot token.")
    status = await update.effective_chat.send_message("⏳ Verifying the token and deploying your bot…")
    try:
        me = await core.HOOKS["verify"](token)
    except InvalidToken:
        await status.edit_text("❌ This token is invalid or has been revoked. Please check it in @BotFather.")
        return
    except TelegramError as error:
        await status.edit_text(f"❌ Could not verify the token: {esc(str(error))}")
        return
    if await core.get_bot(me.id):
        context.user_data.pop("await", None)
        await status.edit_text(f"ℹ️ @{esc(me.username)} is already deployed. Open <b>My Bots</b> to manage it.")
        return
    kind = (context.user_data.get("await") or {}).get("type", "coaching")
    await core.add_bot(me.id, token, me.username, me.first_name, update.effective_user.id, kind)
    try:
        await core.HOOKS["start"](me.id)
    except Exception as error:  # noqa: BLE001
        await core.delete_bot(me.id)
        await status.edit_text(f"❌ Deployment failed: {esc(str(error))}")
        return
    context.user_data.pop("await", None)
    if kind == "store":
        await core.set_top(me.id, live=True)
        await status.edit_text(
            f"✅ <b>@{esc(me.username)} is live as a Course Store!</b>\n{DIV}\n"
            f"1️⃣ Open @{esc(me.username)} and tap <b>Start</b>: you will see the full admin command list.\n"
            "2️⃣ Set the store name with /settitle and the purchase contact with /setcontact.\n"
            "3️⃣ Add courses with /addcourse or /importsyllabus.\n\n"
            "The <b>Open Store</b> menu button is set automatically.",
            reply_markup=kb([[btn("⚙️ Control Panel", cb=f"p:{me.id}:main")]]),
        )
        return
    text, markup = await main_view(await core.get_bot(me.id), True)
    await status.edit_text(
        f"✅ <b>@{esc(me.username)} deployed successfully!</b>\n\n"
        "The bot is in <b>Setup Mode</b>. Next steps:\n"
        f"1️⃣ Open @{esc(me.username)} and tap <b>Start</b> once (required to upload banners and files from here).\n"
        + ("2️⃣ Open <b>💬 Support Group</b> below and connect your topic group.\n"
           if kind == "support" else "2️⃣ Configure every section below.\n")
        + "3️⃣ Tap <b>Go Live</b> when you are ready.\n\n" + text,
        reply_markup=markup,
    )


async def master_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("🔒 This is a private control panel.")
        return
    context.user_data.pop("await", None)
    text, markup = await master_home_view()
    await update.effective_chat.send_message(text, reply_markup=markup)


async def master_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_owner(update.effective_user.id):
        await answer(query, "Not authorised.", True)
        return
    action = query.data.split(":")[1]
    pending = context.user_data.get("await") or {}

    if action not in ("eskip", "edone"):
        context.user_data.pop("await", None)

    if action == "home":
        await answer(query)
        await present(update, *await master_home_view())
    elif action == "bots":
        await answer(query)
        await present(update, *await bots_view())
    elif action == "bc":
        await answer(query)
        await present(update, *await bots_view(pick_broadcast=True))
    elif action == "stats":
        await answer(query)
        await present(update, *await overall_stats_view())
    elif action == "clone" and len(query.data.split(":")) < 3:
        await answer(query)
        await present(update, (
            f"➕ <b>Clone New Bot</b>\n{DIV}\n"
            "Choose the type of bot:\n\n"
            "🎓 <b>Coaching Bot</b>: courses, study materials, official channel and student support.\n\n"
            "💬 <b>Support Bot</b>: live chat. Every student gets a personal topic in your group, "
            "plus optional custom buttons with any content.\n\n"
            "🛍️ <b>Course Store Bot</b>: a Mini App storefront with categories and course details. "
            "Managed with commands inside the bot."
        ), kb([
            [btn("🎓 Coaching Bot", cb="m:clone:coaching", style="primary")],
            [btn("💬 Support Bot", cb="m:clone:support", style="primary")],
            [btn("🛍️ Course Store Bot", cb="m:clone:store", style="primary")],
            [btn("❌ Cancel", cb="m:home", style="danger")],
        ]))
    elif action == "clone":
        await answer(query)
        requested = query.data.split(":")[2]
        kind = requested if requested in ("support", "store") else "coaching"
        context.user_data["await"] = {"k": "clone", "type": kind}
        label = {"support": "Support", "store": "Course Store", "coaching": "Coaching"}[kind]
        await present(update, (
            f"➕ <b>Clone New {label} Bot</b>\n{DIV}\n"
            "1. Open @BotFather and create a new bot with /newbot\n"
            "2. Copy the bot token\n"
            "3. Send the token here\n\n"
            "💡 Create the bot from your <b>Telegram Premium</b> account to enable animated premium emojis.\n"
            "🔐 The token message is deleted automatically for security."
        ), kb([[btn("❌ Cancel", cb="m:home", style="danger")]]))
    elif action == "emoji":
        await answer(query)
        await present(update, *await emoji_view())
    elif action == "export":
        await answer(query, "Preparing files…")
        bots = await core.list_bots()
        if not bots:
            await update.effective_chat.send_message("ℹ️ No bots to export yet.")
        for b in bots:
            try:
                await send_export(context, b, update.effective_chat.id)
            except TelegramError as error:
                await update.effective_chat.send_message(f"⚠️ Export failed for @{esc(b['username'])}: {esc(str(error))}")
            await asyncio.sleep(0.5)
    elif action == "estart":
        await answer(query)
        context.user_data["await"] = {"k": "emoji", "i": 0}
        await emoji_prompt(update, context, context.user_data["await"])
    elif action == "eskip":
        await answer(query)
        if pending.get("k") == "emoji":
            pending["i"] += 1
            await emoji_prompt(update, context, pending)
    elif action == "edone":
        await answer(query, "Saved.")
        context.user_data.pop("await", None)
        await present(update, *await emoji_view())
    elif action == "ereset":
        await core.reset_emoji()
        await answer(query, "All premium emojis cleared.")
        await present(update, *await emoji_view())
    else:
        await answer(query)
