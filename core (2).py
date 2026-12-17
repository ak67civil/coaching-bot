"""
Core module: configuration, MongoDB access, shared UI helpers and alerting.
"""
import asyncio
import csv
import html
import io
import logging
import os
import re
import time
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import UpdateOne
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

# ─────────────────────────── Configuration ───────────────────────────

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("coachbot")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MONGO_URL = os.environ.get("MONGO_URL", "").strip()
OWNER_IDS = {int(x) for x in re.findall(r"\d+", os.environ.get("OWNER_ID", ""))}
DB_NAME = os.environ.get("DB_NAME", "coaching_bots").strip()
TZ = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Kolkata"))

# Running applications: {bot_id: Application}. The master app is stored separately.
RUNNING = {}
MASTER = {"app": None}
# Lifecycle hooks registered by main.py (start, stop, verify) to avoid circular imports.
HOOKS = {}

esc = html.escape


def now_local():
    return datetime.now(TZ)


def now_utc():
    return datetime.now(timezone.utc)


def fill(template, **values):
    """Safely replace {placeholders} without breaking on other braces."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def retry_seconds(error):
    value = error.retry_after
    return value.total_seconds() if hasattr(value, "total_seconds") else float(value)


# ─────────────────────────── Database ───────────────────────────

_client = None
db = None

DEFAULT_SETTINGS = {
    "coaching_name": "",
    "welcome_text": "",
    "banner_file_id": "",
    "courses": [],
    "courses_channel": "",
    "materials": [],
    "test_channel": "",
    "study_channel": "",
    "official_channel": "",
    "support_username": "",
    "daily_channel": "",
    "premium_emoji": False,
    "protect_content": True,
    "group_id": 0,
    "buttons": [],
    "morning": {"enabled": True, "time": "07:00", "custom": ""},
    "evening": {"enabled": True, "time": "20:00", "custom": ""},
}


async def connect():
    global _client, db
    _client = AsyncIOMotorClient(MONGO_URL, tz_aware=True)
    db = _client[DB_NAME]
    await db.users.create_index([("bot_id", 1), ("user_id", 1)], unique=True)
    await db.users.create_index([("bot_id", 1), ("last_active", -1)])
    await db.users.create_index([("bot_id", 1), ("topic_id", 1)])
    await db.daily.create_index([("bot_id", 1), ("user_id", 1), ("slot", 1)], unique=True)
    log.info("Connected to MongoDB database '%s'", DB_NAME)


def _merge(doc):
    if not doc:
        return None
    settings = deepcopy(DEFAULT_SETTINGS)
    stored = doc.get("settings", {}) or {}
    for key, value in stored.items():
        if isinstance(settings.get(key), dict) and isinstance(value, dict):
            settings[key].update(value)
        else:
            settings[key] = value
    doc["settings"] = settings
    doc.setdefault("admins", [])
    doc.setdefault("live", False)
    doc.setdefault("running", True)
    doc.setdefault("state", {})
    doc.setdefault("type", "coaching")
    return doc


async def get_bot(bot_id):
    return _merge(await db.bots.find_one({"_id": bot_id}))


async def list_bots():
    return [_merge(d) async for d in db.bots.find().sort("created_at", 1)]


async def add_bot(bot_id, token, username, name, added_by, kind="coaching"):
    await db.bots.insert_one({
        "_id": bot_id,
        "type": kind,
        "token": token,
        "username": username,
        "name": name,
        "added_by": added_by,
        "admins": [],
        "live": False,
        "running": True,
        "state": {},
        "settings": {},
        "created_at": now_utc(),
    })


async def set_setting(bot_id, path, value):
    await db.bots.update_one({"_id": bot_id}, {"$set": {f"settings.{path}": value}})


async def set_top(bot_id, **fields):
    await db.bots.update_one({"_id": bot_id}, {"$set": fields})


async def set_state(bot_id, key, value):
    await db.bots.update_one({"_id": bot_id}, {"$set": {f"state.{key}": value}})


async def delete_bot(bot_id):
    await db.bots.delete_one({"_id": bot_id})
    await db.users.delete_many({"bot_id": bot_id})
    await db.daily.delete_many({"bot_id": bot_id})
    await db.courses.delete_many({"bot_id": bot_id})
    await db.visitors.delete_many({"bot_id": bot_id})


async def add_admin(bot_id, user_id):
    await db.bots.update_one({"_id": bot_id}, {"$addToSet": {"admins": user_id}})


async def remove_admin(bot_id, user_id):
    await db.bots.update_one({"_id": bot_id}, {"$pull": {"admins": user_id}})


async def add_material(bot_id, name, file_id, kind):
    item = {"id": uuid.uuid4().hex[:8], "name": name, "file_id": file_id, "kind": kind}
    await db.bots.update_one({"_id": bot_id}, {"$push": {"settings.materials": item}})
    return item


async def remove_material(bot_id, item_id):
    await db.bots.update_one({"_id": bot_id}, {"$pull": {"settings.materials": {"id": item_id}}})


# ── Custom buttons (support bots) ──

async def add_button(bot_id, name):
    item = {"id": uuid.uuid4().hex[:8], "name": name, "items": []}
    await db.bots.update_one({"_id": bot_id}, {"$push": {"settings.buttons": item}})
    return item


async def rename_button(bot_id, button_id, name):
    await db.bots.update_one({"_id": bot_id, "settings.buttons.id": button_id},
                             {"$set": {"settings.buttons.$.name": name}})


async def delete_button(bot_id, button_id):
    await db.bots.update_one({"_id": bot_id}, {"$pull": {"settings.buttons": {"id": button_id}}})


async def add_button_item(bot_id, button_id, item):
    await db.bots.update_one({"_id": bot_id, "settings.buttons.id": button_id},
                             {"$push": {"settings.buttons.$.items": item}})


async def clear_button_items(bot_id, button_id):
    await db.bots.update_one({"_id": bot_id, "settings.buttons.id": button_id},
                             {"$set": {"settings.buttons.$.items": []}})


def find_button(doc, button_id):
    return next((b for b in doc["settings"]["buttons"] if b["id"] == button_id), None)


# ── Users ──

async def get_user(bot_id, user_id):
    return await db.users.find_one({"bot_id": bot_id, "user_id": user_id})


async def set_user(bot_id, user_id, **fields):
    await db.users.update_one({"bot_id": bot_id, "user_id": user_id}, {"$set": fields}, upsert=True)


async def find_user_by_topic(bot_id, topic_id):
    return await db.users.find_one({"bot_id": bot_id, "topic_id": topic_id})


async def touch_user(bot_id, user):
    stamp = now_utc()
    await db.users.update_one(
        {"bot_id": bot_id, "user_id": user.id},
        {
            "$set": {
                "first_name": user.first_name or "",
                "last_name": user.last_name or "",
                "username": user.username or "",
                "language_code": user.language_code or "",
                "last_active": stamp,
                "blocked": False,
            },
            "$setOnInsert": {"joined_at": stamp},
        },
        upsert=True,
    )


# ── Import / export ──

_ID_COLUMNS = ("telegram_id", "user_id", "userid", "id", "chat_id", "tg_id")


def _parse_date(value):
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_user_file(raw):
    """Read a CSV export (or a plain list of IDs) and return a list of user dicts."""
    text = raw.decode("utf-8-sig", errors="ignore")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    header = [h.strip().lower() for h in rows[0]]
    id_col = next((header.index(c) for c in _ID_COLUMNS if c in header), None)
    body = rows[1:] if id_col is not None else rows

    def col(row, name):
        if name in header and header.index(name) < len(row):
            return row[header.index(name)].strip()
        return ""

    users, seen = [], set()
    for row in body:
        if not row:
            continue
        if id_col is not None:
            raw_id = row[id_col].strip() if id_col < len(row) else ""
        else:
            raw_id = next((cell.strip() for cell in row if cell.strip().isdigit()), "")
        if not raw_id.isdigit() or int(raw_id) in seen:
            continue
        seen.add(int(raw_id))
        users.append({
            "user_id": int(raw_id),
            "username": col(row, "username").lstrip("@"),
            "first_name": col(row, "first_name"),
            "last_name": col(row, "last_name"),
            "language_code": col(row, "language_code"),
            "joined_at": _parse_date(col(row, "date") or col(row, "joined_at")),
        })
    return users


async def import_users(bot_id, users, batch):
    """Upsert imported users. Returns (added, already_present)."""
    added = 0
    stamp = now_utc()
    for start in range(0, len(users), 1000):
        chunk = users[start:start + 1000]
        operations = [
            UpdateOne(
                {"bot_id": bot_id, "user_id": u["user_id"]},
                {
                    "$setOnInsert": {
                        "first_name": u["first_name"], "last_name": u["last_name"],
                        "username": u["username"], "language_code": u["language_code"],
                        "joined_at": u["joined_at"] or stamp, "last_active": u["joined_at"] or stamp,
                        "blocked": False,
                    },
                    "$set": {"import_batch": batch},
                },
                upsert=True,
            )
            for u in chunk
        ]
        result = await db.users.bulk_write(operations, ordered=False)
        added += result.upserted_count
    return added, len(users) - added


def iter_batch(bot_id, batch):
    return db.users.find({"bot_id": bot_id, "import_batch": batch, "blocked": {"$ne": True}},
                         {"user_id": 1, "first_name": 1})


async def export_users_csv(bot_id):
    """Return the bot's users as CSV bytes (same format as common Telegram exports)."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["telegram_id", "username", "first_name", "last_name", "language_code", "date"])
    count = 0
    async for u in db.users.find({"bot_id": bot_id}).sort("joined_at", 1):
        joined = u.get("joined_at")
        date = joined.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{joined.microsecond // 1000:03d}Z" if joined else ""
        writer.writerow([u["user_id"], u.get("username", ""), u.get("first_name", ""),
                         u.get("last_name", ""), u.get("language_code", ""), date])
        count += 1
    return output.getvalue().encode("utf-8"), count


async def mark_blocked(bot_id, user_id):
    await db.users.update_one({"bot_id": bot_id, "user_id": user_id}, {"$set": {"blocked": True}})


def iter_users(bot_id):
    return db.users.find({"bot_id": bot_id, "blocked": {"$ne": True}}, {"user_id": 1, "first_name": 1})


async def count_users(bot_id):
    return await db.users.count_documents({"bot_id": bot_id})


async def user_name(bot_id, user_id):
    doc = await db.users.find_one({"bot_id": bot_id, "user_id": user_id})
    return (doc or {}).get("first_name", "")


async def stats(bot_id):
    users = db.users
    current = now_utc()
    midnight = now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    query = {"bot_id": bot_id}
    return {
        "total": await users.count_documents(query),
        "today": await users.count_documents({**query, "joined_at": {"$gte": midnight}}),
        "active_24h": await users.count_documents({**query, "last_active": {"$gte": current - timedelta(hours=24)}}),
        "active_7d": await users.count_documents({**query, "last_active": {"$gte": current - timedelta(days=7)}}),
        "blocked": await users.count_documents({**query, "blocked": True}),
    }


async def global_stats():
    current = now_utc()
    return {
        "users": await db.users.count_documents({}),
        "active_24h": await db.users.count_documents({"last_active": {"$gte": current - timedelta(hours=24)}}),
    }


# ── Premium emoji map (shared by all bots) ──

EMOJI_KEYS = [
    ("courses", "📚", "Available Courses"),
    ("materials", "📖", "Study Materials"),
    ("official", "📢", "Official Channel"),
    ("support", "🆘", "Student Support"),
    ("files", "🗂️", "PDFs & Test Series"),
    ("file", "📄", "Individual Files"),
    ("join", "✅", "Join Channel Buttons"),
    ("message", "💬", "Message Support Button"),
    ("study", "🚀", "Start Studying (Daily Message)"),
    ("back", "🔙", "Back Buttons"),
]
DEFAULT_EMOJI = {key: emoji for key, emoji, _ in EMOJI_KEYS}
_emoji_cache = {"map": None}


async def emoji_map():
    if _emoji_cache["map"] is None:
        doc = await db.config.find_one({"_id": "emoji"}) or {}
        _emoji_cache["map"] = doc.get("map", {})
    return _emoji_cache["map"]


async def set_emoji(key, emoji_id):
    await db.config.update_one({"_id": "emoji"}, {"$set": {f"map.{key}": emoji_id}}, upsert=True)
    _emoji_cache["map"] = None


async def reset_emoji():
    await db.config.delete_one({"_id": "emoji"})
    _emoji_cache["map"] = None


# ─────────────────────────── UI helpers ───────────────────────────

def btn(text, cb=None, url=None, style=None, icon=None):
    """Inline button with optional colour style and premium emoji icon."""
    kwargs = {}
    if cb:
        kwargs["callback_data"] = cb
    if url:
        kwargs["url"] = url
    extra = {}
    if style:
        extra["style"] = style
    if icon:
        extra["icon_custom_emoji_id"] = icon
    try:
        return InlineKeyboardButton(text, **kwargs, **extra)
    except TypeError:
        return InlineKeyboardButton(text, **kwargs, api_kwargs=extra or None)


def ebtn(key, text, icons, emap, cb=None, url=None, style=None):
    """Button that shows a premium emoji icon when available, otherwise a standard emoji."""
    icon = emap.get(key) if icons else None
    label = text if icon else f"{DEFAULT_EMOJI.get(key, '')} {text}".strip()
    return btn(label, cb=cb, url=url, style=style, icon=icon)


def kb(rows):
    clean = [[b for b in row if b] for row in rows if row]
    return InlineKeyboardMarkup([row for row in clean if row])


def normalize_link(text):
    """Accept @username, t.me links or full URLs and return a clean https URL."""
    value = (text or "").strip()
    if not value:
        return ""
    if re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{3,31}", value):
        return f"https://t.me/{value.lstrip('@')}"
    if re.match(r"^(t\.me|telegram\.me)/", value, re.I):
        value = "https://" + value
    if re.match(r"^https?://\S+$", value, re.I):
        return value.replace("http://", "https://", 1)
    return ""


def normalize_username(text):
    value = (text or "").strip()
    match = re.search(r"(?:t\.me/|telegram\.me/|@)?([A-Za-z][A-Za-z0-9_]{3,31})/?$", value)
    return match.group(1) if match else ""


# ── Course list parsing and formatting ──

_NUMBER = re.compile(r"^\s*\d{1,3}\s*[\.\)\-:]\s*")
_BULLET = re.compile(r"^\s*[-•*>▪◦●➤→✓✔]\s*")


def parse_courses(raw):
    courses = []
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        bullet = bool(_BULLET.match(line))
        indented = line[:1] in (" ", "\t")
        clean = (_BULLET.sub("", line) if bullet else _NUMBER.sub("", line)).strip()
        if not clean:
            continue
        if (bullet or indented) and courses:
            courses[-1]["details"].append(clean[:200])
        else:
            courses.append({"title": clean[:150], "details": []})
    return courses[:100]


def format_courses(courses, limit=3200):
    blocks, used = [], 0
    for index, course in enumerate(courses, 1):
        block = f"<b>{index:02d}. {esc(course['title'])}</b>"
        for detail in course.get("details", []):
            block += f"\n      ▸ {esc(detail)}"
        if used + len(block) > limit:
            blocks.append(f"<i>…and {len(courses) - index + 1} more courses. Join our batches channel for the complete list.</i>")
            break
        blocks.append(block)
        used += len(block) + 2
    return "\n\n".join(blocks)


# ─────────────────────────── Safe delivery ───────────────────────────

_GONE = ("chat not found", "user is deactivated", "bot was blocked", "user not found", "peer_id_invalid")


async def safe_call(factory, attempts=3):
    """Run a Telegram call with flood-wait handling. Returns (status, result_or_error)."""
    last = None
    for _ in range(attempts):
        try:
            return "ok", await factory()
        except RetryAfter as error:
            await asyncio.sleep(retry_seconds(error) + 1)
            last = error
        except Forbidden as error:
            return "blocked", error
        except BadRequest as error:
            if any(word in str(error).lower() for word in _GONE):
                return "blocked", error
            return "failed", error
        except (TimedOut, NetworkError) as error:
            last = error
            await asyncio.sleep(2)
    return "failed", last


# ─────────────────────────── Owner alerts ───────────────────────────

_alert_seen = {}


async def alert(text, key=None, cooldown=600):
    """Send an alert to every owner through the master bot (deduplicated)."""
    key = key or text[:120]
    stamp = time.monotonic()
    if stamp - _alert_seen.get(key, -cooldown - 1) < cooldown:
        return
    _alert_seen[key] = stamp
    app = MASTER["app"]
    if not app:
        return
    for owner in OWNER_IDS:
        try:
            await app.bot.send_message(owner, text)
        except Exception as error:  # noqa: BLE001
            log.warning("Could not deliver alert to %s: %s", owner, error)
