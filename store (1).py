"""
Course Store bot: a Telegram Mini App storefront per bot.

• Admins manage courses with commands (/addcourse, /importsyllabus, /listcourses, …).
• Students open the store from the bot's menu button, browse courses by category,
  and tap "Message to Purchase" to contact the configured username.
• Students can also message the bot; messages are relayed to the linked support group.
• The Mini App page and its JSON API are served by the same process (aiohttp).
"""
import asyncio
import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import time
from urllib.parse import parse_qsl

from aiohttp import web
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Update, WebAppInfo
from telegram.error import TelegramError
from telegram.ext import ContextTypes

import core
import panel
import student
import support
import texts
from core import esc, fill

DIV = texts.DIVIDER
WEB_URL = os.environ.get("WEB_URL", "").strip().rstrip("/")
PORT = int(os.environ.get("PORT", "0") or 0)
WEBAPP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "store_index.html")

WIZARD_STEPS = [
    ("name", "📘 What is the <b>course name</b>?"),
    ("category", "🗂️ Which <b>category / exam</b> does it belong to? (e.g. MPSC, SSC, UPSC)"),
    ("price", "💰 What is the <b>price</b>? (e.g. ₹1999, or any text)"),
    ("batch_start", "📅 When does the <b>batch start</b>? (e.g. Jan 2026, or send <code>skip</code>)"),
    ("lecture_count", "🎬 How many <b>lectures</b> does it include? (a number, or <code>skip</code>)"),
    ("subjects", "📚 Which <b>subjects / topics</b> does it cover? (short text, or <code>skip</code>)"),
    ("description", "📝 Write a short <b>description</b> for the course page."),
    ("photo", "🖼️ Send a <b>cover photo</b> for this course, or send <code>skip</code>."),
]

SYLLABUS_LINE_RE = re.compile(r"^((?:\([^()]*\)\s*)+)(.*?)\s*:\s*(https?://\S+)\s*$")
SYLLABUS_BRACKET_RE = re.compile(r"\(([^()]*)\)")


# ─────────────────────────── Helpers ───────────────────────────

def store_url(bot_id):
    return f"{WEB_URL}/store/{bot_id}/" if WEB_URL else ""


def store_title(doc):
    return doc["settings"]["coaching_name"] or doc.get("name") or "Course Store"


def is_admin(doc, user_id):
    return user_id in core.OWNER_IDS or user_id in doc["admins"]


def open_store_markup(doc):
    url = store_url(doc["_id"])
    if not url:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("🛍️ Open Store", web_app=WebAppInfo(url))]])


async def current_doc(context):
    return await core.get_bot(context.bot_data["bot_id"])


async def guard_admin(update, context):
    """Return the bot document if the sender is an admin of this store bot."""
    if update.effective_chat.type != "private":
        return None
    doc = await current_doc(context)
    if doc and is_admin(doc, update.effective_user.id):
        return doc
    return None


async def setup_menu_button(bot, bot_id):
    """Attach the 'Open Store' Mini App to the bot's menu button."""
    url = store_url(bot_id)
    if not url:
        await core.alert(
            "⚠️ <b>WEB_URL is not set.</b>\nAdd your Heroku app URL as the <code>WEB_URL</code> config var "
            "so Course Store bots can open their storefront.",
            key="weburl",
        )
        return
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp("🛍️ Open Store", WebAppInfo(url)))
    except TelegramError as error:
        core.log.warning("Could not set the menu button for %s: %s", bot_id, error)


def build_topic_tree(path_counts):
    root = {}

    def node_for(container, name):
        if name not in container:
            container[name] = {"name": name, "count": 0, "_children": {}}
        return container[name]

    for path, count in path_counts.items():
        container = root
        for level in path:
            node = node_for(container, level)
            node["count"] += count
            container = node["_children"]

    def finalize(container):
        return [{"name": n["name"], "count": n["count"], "children": finalize(n["_children"])}
                for n in container.values()]

    return finalize(root)


def render_tree(nodes, indent=0):
    lines = []
    for node in nodes:
        lines.append(f"{'  ' * indent}• {node['name']}: {node['count']}")
        lines.extend(render_tree(node["children"], indent + 1))
    return lines


async def save_course(bot_id, pending):
    course_id = str(int(time.time() * 1000))
    lecture_count = pending.get("lecture_count")
    if isinstance(lecture_count, str):
        lecture_count = int(lecture_count) if lecture_count.strip().isdigit() else None
    await core.db.courses.insert_one({
        "_id": course_id,
        "bot_id": bot_id,
        "name": pending.get("name") or "Untitled Course",
        "category": pending.get("category") or "General",
        "price": pending.get("price") or "Contact for price",
        "batch_start": pending.get("batch_start", ""),
        "lecture_count": lecture_count,
        "subjects": pending.get("subjects", ""),
        "topics": pending.get("topics", []),
        "description": pending.get("description", ""),
        "image_data": pending.get("image_data"),
        "image_mime": pending.get("image_mime"),
        "image_url": pending.get("image_url"),
        "created_at": time.time(),
    })
    return course_id


async def list_courses(bot_id):
    return [c async for c in core.db.courses.find({"bot_id": bot_id}, {"image_data": 0}).sort("created_at", 1)]


async def send_long(message, text):
    """Send text in chunks below Telegram's 4096-character limit."""
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 3900:
            await message.reply_text(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await message.reply_text(chunk)


# ─────────────────────────── Student side ───────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    doc = await current_doc(context)
    user = update.effective_user
    if not doc:
        return
    record = await core.get_user(doc["_id"], user.id) or {}
    await core.touch_user(doc["_id"], user)
    if is_admin(doc, user.id):
        await update.effective_message.reply_text(admin_menu(doc, user.id), reply_markup=open_store_markup(doc))
    else:
        await send_welcome(context.bot, user, doc)
    if record.get("topic_id"):
        await support.post_note(context, doc, user, "▶️ <i>The student restarted the bot.</i>")
    else:
        await support.ensure_topic(context, doc, user)


async def send_welcome(bot, user, doc):
    text = fill(texts.STORE_WELCOME, name=esc(store_title(doc)), first_name=esc(user.first_name or "Student"))
    await bot.send_message(user.id, text, reply_markup=open_store_markup(doc), protect_content=student.protected(doc))


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Buttons on daily messages ('Start Studying') open the store welcome."""
    query = update.callback_query
    await query.answer()
    doc = await current_doc(context)
    if doc:
        await core.touch_user(doc["_id"], update.effective_user)
        await send_welcome(context.bot, update.effective_user, doc)


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Private messages: admin wizards first, then panel input, otherwise relay to support."""
    if update.effective_chat.type != "private":
        return
    doc = await current_doc(context)
    if not doc:
        return
    state = context.user_data.get("store")
    if state and is_admin(doc, update.effective_user.id):
        try:
            if state["mode"] == "add":
                await wizard_add(update, context, doc, state)
            else:
                await wizard_syllabus(update, context, doc, state)
        except panel.UserError as error:
            await update.effective_message.reply_text(f"⚠️ {error}")
        return
    if context.user_data.get("await"):
        await panel.on_input(update, context)
        return
    await support.user_message(update, context)


# ─────────────────────────── Admin commands ───────────────────────────

def admin_menu(doc, user_id):
    url = store_url(doc["_id"])
    owner_block = (
        "<b>👑 Owner</b>\n"
        "/addadmin &lt;user_id&gt; · /removeadmin &lt;user_id&gt; · /listadmins\n"
        "/exportcourses: Course names by category (.txt)\n\n"
        if user_id in core.OWNER_IDS else ""
    )
    return (
        f"🛍️ <b>{esc(store_title(doc))} · Admin Panel</b>\n{DIV}\n"
        "<b>➕ Add a Course</b>\n"
        "/addcourse: Add a course step by step\n"
        "/importsyllabus: Build a course from an app syllabus .txt file\n\n"
        "<b>📋 Manage Courses</b>\n"
        "/listcourses: View all courses\n"
        "/removecourse &lt;id&gt;: Remove a course\n\n"
        "<b>⚙️ Store Settings</b>\n"
        "/settitle &lt;name&gt;: Store name shown in the app\n"
        "/setcontact @username: Who receives \"Message to Purchase\"\n"
        "/admin: Full control panel (daily messages, broadcast, stats…)\n\n"
        "<b>💬 Support Desk</b>\n"
        "/setgroup: Send inside a Topics-enabled group to link it\n\n"
        "<b>👥 Students</b>\n"
        "/visitors · /exportvisitors · /exportusers\n"
        "/broadcast: Message everyone who started this bot\n\n"
        + owner_block +
        f"{DIV}\n🔗 <b>Store link:</b> {esc(url) if url else '<i>WEB_URL is not configured</i>'}\n"
        "The <b>Open Store</b> menu button is set automatically.\n\n"
        "Send /help for a full guide."
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await guard_admin(update, context):
        return
    await update.effective_message.reply_text(texts.STORE_HELP)


async def cmd_addcourse(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await guard_admin(update, context):
        return
    context.user_data.pop("await", None)
    context.user_data["store"] = {"mode": "add", "i": 0, "p": {}}
    await update.effective_message.reply_text(
        f"➕ <b>Add New Course</b>\n{DIV}\nSend /cancel at any time to stop.\n\n{WIZARD_STEPS[0][1]}"
    )


async def wizard_add(update, context, doc, state):
    message = update.effective_message
    field = WIZARD_STEPS[state["i"]][0]
    text = (message.text or "").strip()

    if field == "photo":
        file_id = panel.image_file_id(message)
        if file_id:
            data = await panel.download(context, file_id)
            state["p"]["image_data"] = base64.b64encode(data).decode("ascii")
            state["p"]["image_mime"] = "image/jpeg"
        elif text.lower() != "skip":
            await message.reply_text("🖼️ Please send a photo, or send <code>skip</code>.")
            return
    else:
        if not text:
            await message.reply_text("Please send text, or <code>skip</code>.")
            return
        if text.lower() != "skip":
            state["p"][field] = text

    state["i"] += 1
    if state["i"] < len(WIZARD_STEPS):
        await message.reply_text(WIZARD_STEPS[state["i"]][1])
        return

    course_id = await save_course(doc["_id"], state["p"])
    context.user_data.pop("store", None)
    await message.reply_text(
        f"✅ <b>Course added and live!</b>\nID: <code>{course_id}</code>", reply_markup=open_store_markup(doc)
    )


async def cmd_importsyllabus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await guard_admin(update, context):
        return
    context.user_data.pop("await", None)
    context.user_data["store"] = {"mode": "syl", "step": "thumbnail", "p": {}}
    await update.effective_message.reply_text(
        f"📄 <b>Import Course from Syllabus File</b>\n{DIV}\n"
        "<b>Step 1:</b> Send the course <b>thumbnail image URL</b> (a direct image link), "
        "or send <code>skip</code>.\n\nSend /cancel at any time to stop."
    )


async def wizard_syllabus(update, context, doc, state):
    message = update.effective_message
    text = (message.text or "").strip()
    step = state["step"]
    pending = state["p"]

    if step == "thumbnail":
        if text.lower() == "skip":
            pass
        elif text.lower().startswith("http"):
            pending["image_url"] = text
        else:
            await message.reply_text("That does not look like a link. Send an image URL starting with http, or <code>skip</code>.")
            return
        state["step"] = "file"
        await message.reply_text(
            "<b>Step 2:</b> Send the <b>.txt file</b> exported from the app.\n\n"
            "Lines should look like <code>(Topic) Caption : URL</code> or "
            "<code>(Topic) (Sub Topic) Caption : URL</code>. Any number of topic levels is supported."
        )
        return

    if step == "file":
        if not message.document:
            await message.reply_text("📄 Please send the syllabus <b>.txt file</b> as a document.")
            return
        status = await message.reply_text("📄 Reading the file…")
        lines = (await panel.download(context, message.document.file_id)).decode("utf-8", errors="ignore").splitlines()
        path_counts, total = {}, 0
        for raw in lines:
            match = SYLLABUS_LINE_RE.match(raw.strip())
            if not match:
                continue
            path = tuple(b.strip() for b in SYLLABUS_BRACKET_RE.findall(match.group(1)) if b.strip())
            if not path or path[0].lower() == "course thumbnail":
                continue
            path_counts[path] = path_counts.get(path, 0) + 1
            total += 1
        if not path_counts:
            await status.edit_text(
                "❌ No recognisable lines found. Check that the format is <code>(Topic) Caption : URL</code>, "
                "then send the file again."
            )
            return
        tree = build_topic_tree(path_counts)
        pending.update({
            "lecture_count": total,
            "subjects": ", ".join(t["name"] for t in tree),
            "topics": tree,
            "description": f"{total} lectures and study materials across {len(tree)} topics.",
        })
        preview = "\n".join(render_tree(tree))
        if len(preview) > 2800:
            preview = preview[:2800].rsplit("\n", 1)[0] + "\n… and more (the full list is saved in the store)."
        state["step"] = "name"
        await status.edit_text(
            f"✅ <b>File processed</b>\n{DIV}\n{total} items across {len(tree)} topics.\n\n"
            f"<code>{esc(preview)}</code>\n\n<b>Step 3:</b> What is the <b>course name</b>?"
        )
        return

    if not text:
        await message.reply_text("Please send text.")
        return
    pending[step] = text
    if step == "name":
        state["step"] = "category"
        await message.reply_text("🗂️ Which <b>category / exam</b> does it belong to? (e.g. MPSC, SSC, UPSC)")
        return
    if step == "category":
        state["step"] = "price"
        await message.reply_text("💰 What is the <b>price</b>? (e.g. ₹1999)")
        return

    course_id = await save_course(doc["_id"], pending)
    context.user_data.pop("store", None)
    await message.reply_text(
        f"✅ <b>Course imported and live!</b>\nID: <code>{course_id}</code>", reply_markup=open_store_markup(doc)
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("store", None)
    await panel.cmd_cancel(update, context)


async def cmd_listcourses(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    courses = await list_courses(doc["_id"])
    if not courses:
        await update.effective_message.reply_text("No courses yet. Use /addcourse or /importsyllabus to add one.")
        return
    lines = [f"📋 <b>Courses ({len(courses)})</b>\n{DIV}"]
    lines += [f"<code>{c['_id']}</code> · {esc(c['name'])} ({esc(c['category'])}) · {esc(str(c['price']))}"
              for c in courses]
    lines.append(f"{DIV}\nRemove one with /removecourse &lt;id&gt;")
    await send_long(update.effective_message, "\n".join(lines))


async def cmd_removecourse(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /removecourse &lt;id&gt;\nSee IDs with /listcourses.")
        return
    result = await core.db.courses.delete_one({"_id": context.args[0].strip(), "bot_id": doc["_id"]})
    await update.effective_message.reply_text("✅ Course removed." if result.deleted_count else "❌ Course not found.")


async def cmd_settitle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    title = " ".join(context.args).strip()
    if not title:
        await update.effective_message.reply_text(f"Usage: /settitle &lt;store name&gt;\nCurrent: <b>{esc(store_title(doc))}</b>")
        return
    await core.set_setting(doc["_id"], "coaching_name", title[:64])
    await update.effective_message.reply_text(f"✅ Store name set to <b>{esc(title[:64])}</b>.")


async def cmd_setcontact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    username = core.normalize_username(" ".join(context.args))
    if not username:
        current = doc["settings"]["support_username"]
        await update.effective_message.reply_text(
            "Usage: /setcontact @username\n"
            f"Current: {'@' + esc(current) if current else '<i>Not set</i>'}"
        )
        return
    await core.set_setting(doc["_id"], "support_username", username)
    await update.effective_message.reply_text(f"✅ \"Message to Purchase\" now opens a chat with @{esc(username)}.")


async def cmd_visitors(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    total = await core.db.visitors.count_documents({"bot_id": doc["_id"]})
    if not total:
        await update.effective_message.reply_text("No one has opened the store yet.")
        return
    lines = [f"👀 <b>Store Visitors</b>\n{DIV}\nTotal unique visitors: <b>{total}</b>\n\nMost recent:"]
    async for v in core.db.visitors.find({"bot_id": doc["_id"]}).sort("last_visit", -1).limit(20):
        uname = f"@{esc(v['username'])}" if v.get("username") else "no username"
        last = v["last_visit"].astimezone(core.TZ).strftime("%d %b, %I:%M %p") if v.get("last_visit") else "—"
        lines.append(f"• {esc(v.get('first_name') or 'Unknown')} ({uname}) · {v.get('visit_count', 1)} visit(s) · {last}")
    lines.append("\nUse /exportvisitors for the full list.")
    await update.effective_message.reply_text("\n".join(lines))


async def cmd_exportvisitors(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc:
        return
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["user_id", "first_name", "username", "visit_count", "first_visit", "last_visit"])
    count = 0
    async for v in core.db.visitors.find({"bot_id": doc["_id"]}).sort("last_visit", -1):
        fmt = lambda d: d.astimezone(core.TZ).strftime("%Y-%m-%d %H:%M") if d else ""  # noqa: E731
        writer.writerow([v["user_id"], v.get("first_name", ""), v.get("username", ""), v.get("visit_count", 1),
                         fmt(v.get("first_visit")), fmt(v.get("last_visit"))])
        count += 1
    if not count:
        await update.effective_message.reply_text("No one has opened the store yet.")
        return
    await update.effective_message.reply_document(
        output.getvalue().encode("utf-8"), filename=f"{doc['username']}-visitors.csv",
        caption=f"👀 {count} visitor(s)",
    )


async def cmd_exportusers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if doc:
        await panel.send_export(context, doc, update.effective_chat.id)


async def cmd_exportcourses(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc or update.effective_user.id not in core.OWNER_IDS:
        return
    courses = await list_courses(doc["_id"])
    if not courses:
        await update.effective_message.reply_text("No courses have been added to the store yet.")
        return
    by_category = {}
    for c in courses:
        by_category.setdefault((c.get("category") or "General").strip() or "General", []).append(c["name"])
    lines = [f"{store_title(doc)} - Course List", "=" * 40, ""]
    for category in sorted(by_category, key=str.lower):
        lines.append(category.upper())
        lines += [f"  {i}. {name}" for i, name in enumerate(by_category[category], 1)]
        lines.append("")
    lines += ["=" * 40, f"Total categories: {len(by_category)}", f"Total courses: {len(courses)}"]
    await update.effective_message.reply_document(
        "\n".join(lines).encode("utf-8"), filename=f"{doc['username']}-courses.txt",
        caption=f"📄 {len(courses)} course(s) across {len(by_category)} categories",
    )


async def cmd_addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc or update.effective_user.id not in core.OWNER_IDS:
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /addadmin &lt;user_id&gt;")
        return
    await core.add_admin(doc["_id"], int(context.args[0]))
    await update.effective_message.reply_text(f"✅ <code>{context.args[0]}</code> is now an admin of this bot.")


async def cmd_removeadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc or update.effective_user.id not in core.OWNER_IDS:
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /removeadmin &lt;user_id&gt;")
        return
    await core.remove_admin(doc["_id"], int(context.args[0]))
    await update.effective_message.reply_text(f"✅ Admin access removed for <code>{context.args[0]}</code>.")


async def cmd_listadmins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = await guard_admin(update, context)
    if not doc or update.effective_user.id not in core.OWNER_IDS:
        return
    lines = [f"👥 <b>Admins</b>\n{DIV}", "👑 Main owner (full access)"]
    for admin_id in doc["admins"]:
        name = await core.user_name(doc["_id"], admin_id)
        lines.append(f"• {esc(name) + ' · ' if name else ''}<code>{admin_id}</code>")
    if not doc["admins"]:
        lines.append("<i>No additional admins.</i>")
    await update.effective_message.reply_text("\n".join(lines))


# ─────────────────────────── Web server (Mini App + API) ───────────────────────────

async def _store_doc(request):
    try:
        bot_id = int(request.match_info["bot_id"])
    except (KeyError, ValueError):
        raise web.HTTPNotFound()
    doc = await core.get_bot(bot_id)
    if not doc or doc["type"] != "store":
        raise web.HTTPNotFound()
    return doc


async def page_index(request):
    await _store_doc(request)
    if not request.path.endswith("/"):
        raise web.HTTPFound(request.path + "/")
    return web.FileResponse(WEBAPP_FILE, headers={"Cache-Control": "no-cache"})


async def api_courses(request):
    doc = await _store_doc(request)
    payload = []
    async for c in core.db.courses.find({"bot_id": doc["_id"]}).sort("created_at", 1):
        payload.append({
            "id": c["_id"], "name": c["name"], "category": c["category"], "price": c["price"],
            "batch_start": c.get("batch_start", ""), "lecture_count": c.get("lecture_count"),
            "subjects": c.get("subjects", ""), "topics": c.get("topics", []),
            "description": c.get("description", ""), "has_image": bool(c.get("image_data")),
            "image_url": c.get("image_url"),
        })
    return web.json_response(payload)


async def api_config(request):
    doc = await _store_doc(request)
    return web.json_response({"owner_username": doc["settings"]["support_username"], "app_title": store_title(doc)})


async def api_image(request):
    doc = await _store_doc(request)
    course = await core.db.courses.find_one({"_id": request.match_info["course_id"], "bot_id": doc["_id"]})
    if not course or not course.get("image_data"):
        raise web.HTTPNotFound()
    return web.Response(body=base64.b64decode(course["image_data"]),
                        content_type=course.get("image_mime") or "image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


def verify_init_data(init_data, token):
    """Validate Telegram WebApp initData (signed with the bot token)."""
    try:
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
    except ValueError:
        return None
    received = parsed.pop("hash", None)
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), received):
        return None
    try:
        return json.loads(parsed.get("user", ""))
    except (json.JSONDecodeError, TypeError):
        return None


async def api_visit(request):
    doc = await _store_doc(request)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False}, status=400)
    user = verify_init_data(body.get("initData", ""), doc["token"])
    if not user or "id" not in user:
        return web.json_response({"ok": False}, status=403)
    stamp = core.now_utc()
    await core.db.visitors.update_one(
        {"bot_id": doc["_id"], "user_id": user["id"]},
        {"$set": {"first_name": user.get("first_name", ""), "username": user.get("username", ""), "last_visit": stamp},
         "$setOnInsert": {"first_visit": stamp}, "$inc": {"visit_count": 1}},
        upsert=True,
    )
    return web.json_response({"ok": True})


async def health(request):
    return web.Response(text="OK")


async def start_web_server():
    """Serve the Mini App when the process runs as a Heroku web dyno (PORT is set)."""
    if not PORT:
        core.log.info("PORT is not set: the store web server is disabled.")
        return None
    await core.db.courses.create_index([("bot_id", 1), ("created_at", 1)])
    await core.db.visitors.create_index([("bot_id", 1), ("user_id", 1)], unique=True)
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/store/{bot_id}", page_index)
    app.router.add_get("/store/{bot_id}/", page_index)
    app.router.add_get("/store/{bot_id}/api/courses", api_courses)
    app.router.add_get("/store/{bot_id}/api/config", api_config)
    app.router.add_get("/store/{bot_id}/api/image/{course_id}", api_image)
    app.router.add_post("/store/{bot_id}/api/visit", api_visit)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    core.log.info("Store web server running on port %s", PORT)
    return runner
