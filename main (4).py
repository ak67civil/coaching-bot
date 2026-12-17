"""
Entry point.

Runs the master bot and every cloned coaching bot in a single process,
plus the scheduler for the daily morning and evening messages.
"""
import asyncio
import signal
from datetime import timedelta

from telegram import Bot, BotCommand, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict, Forbidden, InvalidToken, NetworkError, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, Defaults, MessageHandler, filters

import core
import panel
import store
import student
import support
from core import esc, log

DEFAULTS = Defaults(parse_mode=ParseMode.HTML, link_preview_options=LinkPreviewOptions(is_disabled=True))

IGNORED_ERRORS = (
    "message is not modified",
    "query is too old",
    "query id is invalid",
    "message to delete not found",
    "message can't be deleted",
)


# ─────────────────────────── Error handling ───────────────────────────

async def on_error(update, context):
    error = context.error
    if isinstance(error, Forbidden):
        return
    if isinstance(error, BadRequest) and any(text in str(error).lower() for text in IGNORED_ERRORS):
        return
    if isinstance(error, NetworkError) and not isinstance(error, BadRequest):
        log.warning("Temporary network issue: %s", error)
        return
    log.error("Unhandled error", exc_info=error)
    name = context.bot.username if context.bot else "unknown"
    user = ""
    if isinstance(update, Update) and update.effective_user:
        user = f"\nUser ID: <code>{update.effective_user.id}</code>"
    await core.alert(
        f"⚠️ <b>Error in @{esc(name)}</b>{user}\n"
        f"<code>{esc(type(error).__name__)}: {esc(str(error)[:600])}</code>",
        key=f"err:{name}:{type(error).__name__}:{str(error)[:60]}",
    )


def polling_error_callback(label):
    def callback(error):
        if isinstance(error, InvalidToken):
            asyncio.create_task(core.alert(
                f"🚨 <b>@{esc(label)} has stopped.</b>\nIts token was revoked or is invalid. "
                "Please delete it from <b>My Bots</b> and clone it again with a new token.",
                key=f"token:{label}",
            ))
        elif isinstance(error, Conflict):
            log.warning("Polling conflict for @%s (another instance is running).", label)
        else:
            log.warning("Polling issue for @%s: %s", label, error)
    return callback


# ─────────────────────────── Application lifecycle ───────────────────────────

def build_app(token, bot_id, master, kind="coaching"):
    app = Application.builder().token(token).defaults(DEFAULTS).concurrent_updates(True).build()
    app.bot_data["bot_id"] = bot_id
    app.bot_data["master"] = master
    app.bot_data["type"] = kind
    private = filters.ChatType.PRIVATE

    if master:
        app.add_handler(CommandHandler(["start", "admin"], panel.master_start, filters=private))
        app.add_handler(CallbackQueryHandler(panel.master_callback, pattern=r"^m:"))
    elif kind == "store":
        app.add_handler(CommandHandler("start", store.start, filters=private))
        app.add_handler(CommandHandler("setgroup", support.set_group))
        app.add_handler(CommandHandler("admin", panel.cmd_admin, filters=private))
        for name, handler in (
            ("help", store.cmd_help), ("addcourse", store.cmd_addcourse),
            ("importsyllabus", store.cmd_importsyllabus), ("listcourses", store.cmd_listcourses),
            ("removecourse", store.cmd_removecourse), ("settitle", store.cmd_settitle),
            ("setcontact", store.cmd_setcontact), ("visitors", store.cmd_visitors),
            ("exportvisitors", store.cmd_exportvisitors), ("exportusers", store.cmd_exportusers),
            ("exportcourses", store.cmd_exportcourses), ("addadmin", store.cmd_addadmin),
            ("removeadmin", store.cmd_removeadmin), ("listadmins", store.cmd_listadmins),
            ("cancel", store.cmd_cancel),
        ):
            app.add_handler(CommandHandler(name, handler, filters=private))
        app.add_handler(CallbackQueryHandler(store.on_callback, pattern=r"^s:"))
        app.add_handler(CallbackQueryHandler(support.on_group_callback, pattern=r"^u:"))
        app.add_handler(MessageHandler(
            filters.ChatType.SUPERGROUP & filters.IS_TOPIC_MESSAGE & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
            support.admin_reply,
        ))
        app.add_handler(MessageHandler(private & ~filters.COMMAND, store.on_message))
    elif kind == "support":
        app.add_handler(CommandHandler("start", support.start, filters=private))
        app.add_handler(CommandHandler("setgroup", support.set_group))
        app.add_handler(CommandHandler("admin", panel.cmd_admin, filters=private))
        app.add_handler(CallbackQueryHandler(support.on_callback, pattern=r"^s:"))
        app.add_handler(CallbackQueryHandler(support.on_group_callback, pattern=r"^u:"))
        app.add_handler(MessageHandler(
            filters.ChatType.SUPERGROUP & filters.IS_TOPIC_MESSAGE & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
            support.admin_reply,
        ))
    else:
        app.add_handler(CommandHandler("start", student.start))
        app.add_handler(CommandHandler("admin", panel.cmd_admin, filters=private))
        app.add_handler(CallbackQueryHandler(student.on_callback, pattern=r"^s:"))

    app.add_handler(CommandHandler("broadcast", panel.cmd_broadcast, filters=private))
    app.add_handler(CommandHandler("stats", panel.cmd_stats, filters=private))
    app.add_handler(CommandHandler("cancel", panel.cmd_cancel, filters=private))
    app.add_handler(CallbackQueryHandler(panel.on_callback, pattern=r"^p:"))
    app.add_handler(MessageHandler(private & ~filters.COMMAND, panel.on_input))
    app.add_error_handler(on_error)
    return app


async def begin_polling(app):
    callback = polling_error_callback(app.bot.username)
    try:
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES, error_callback=callback)
    except TypeError:
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)


async def shutdown_app(app):
    for step in (app.updater.stop, app.stop, app.shutdown):
        try:
            await step()
        except Exception as error:  # noqa: BLE001
            log.warning("Shutdown step failed: %s", error)


async def start_clone(bot_id):
    if bot_id in core.RUNNING:
        return
    doc = await core.get_bot(bot_id)
    if not doc:
        raise ValueError("Bot not found in the database.")
    app = build_app(doc["token"], bot_id, master=False, kind=doc["type"])
    await app.initialize()
    try:
        await app.bot.set_my_commands([BotCommand("start", "Open the main menu")])
    except TelegramError:
        pass
    if doc["type"] == "store":
        await store.setup_menu_button(app.bot, bot_id)
    await app.start()
    await begin_polling(app)
    core.RUNNING[bot_id] = app
    await core.set_top(bot_id, running=True, username=app.bot.username)
    log.info("Clone @%s started", app.bot.username)


async def stop_clone(bot_id, persist=True):
    app = core.RUNNING.pop(bot_id, None)
    if app:
        await shutdown_app(app)
    if persist:
        await core.set_top(bot_id, running=False)


async def verify_token(token):
    async with Bot(token) as bot:
        return await bot.get_me()


# ─────────────────────────── Daily messages ───────────────────────────

async def run_daily(bot_id, slot):
    title = "Morning" if slot == "morning" else "Evening"
    doc = await core.get_bot(bot_id)
    app = core.RUNNING.get(bot_id)
    if not doc or not app:
        return
    username = doc["username"]
    try:
        bot = app.bot
        index = doc["state"].get(f"{slot}_index", 0)
        await core.set_state(bot_id, f"{slot}_index", index + 1)
        emap = await core.emoji_map()
        icons = doc["settings"]["premium_emoji"]
        protect = student.protected(doc)
        previous = {d["user_id"]: d["message_id"]
                    async for d in core.db.daily.find({"bot_id": bot_id, "slot": slot})}
        users = [u async for u in core.iter_users(bot_id)]
        sent = failed = blocked = delete_failed = 0
        reasons = []

        for user in users:
            user_id = user["user_id"]

            # 1) Remove yesterday's message
            old_id = previous.get(user_id)
            if old_id:
                result, error = await core.safe_call(lambda: bot.delete_message(user_id, old_id))
                if result == "failed" and error and not any(t in str(error).lower() for t in IGNORED_ERRORS):
                    delete_failed += 1
                    reasons.append(f"Delete: {error}")

            # 2) Send today's message
            text = student.daily_text(doc, slot, user.get("first_name"), index)
            result, value = await core.safe_call(
                lambda: bot.send_message(user_id, text, reply_markup=student.daily_markup(doc, icons, emap),
                                         protect_content=protect))
            if result == "failed" and icons:
                icons = False  # Premium icons rejected: continue with standard emoji
                result, value = await core.safe_call(
                    lambda: bot.send_message(user_id, text, reply_markup=student.daily_markup(doc, False, emap),
                                             protect_content=protect))

            if result == "ok":
                sent += 1
                await core.db.daily.update_one(
                    {"bot_id": bot_id, "user_id": user_id, "slot": slot},
                    {"$set": {"message_id": value.message_id, "sent_at": core.now_utc()}},
                    upsert=True,
                )
            elif result == "blocked":
                blocked += 1
                await core.mark_blocked(bot_id, user_id)
                await core.db.daily.delete_one({"bot_id": bot_id, "user_id": user_id, "slot": slot})
            else:
                failed += 1
                reasons.append(f"Send: {value}")
            await asyncio.sleep(0.04)

        await core.set_state(bot_id, f"{slot}_last", {
            "at": core.now_utc(), "sent": sent, "failed": failed, "blocked": blocked,
        })
        log.info("%s message @%s: sent=%s failed=%s blocked=%s", title, username, sent, failed, blocked)

        if failed or delete_failed:
            sample = "\n".join(f"• {esc(str(r)[:150])}" for r in reasons[:3])
            await core.alert(
                f"⚠️ <b>{title} message issue</b> · @{esc(username)}\n"
                f"✅ Sent: {sent}\n❌ Failed to send: {failed}\n🗑️ Failed to delete: {delete_failed}\n"
                f"🚫 Blocked: {blocked}\n\n<b>Reasons:</b>\n{sample}",
                key=f"daily:{bot_id}:{slot}",
            )
    except Exception as error:  # noqa: BLE001
        log.exception("Daily %s job failed for @%s", slot, username)
        await core.alert(
            f"🚨 <b>{title} message failed</b> · @{esc(username)}\n"
            f"<code>{esc(type(error).__name__)}: {esc(str(error)[:500])}</code>",
            key=f"dailycrash:{bot_id}:{slot}",
        )


async def scheduler():
    """Checks every 30 seconds whether a morning or evening message is due."""
    while True:
        try:
            current = core.now_local()
            today = current.strftime("%Y-%m-%d")
            for doc in await core.list_bots():
                if not (doc["live"] and doc["running"] and doc["_id"] in core.RUNNING):
                    continue
                for slot in ("morning", "evening"):
                    cfg = doc["settings"][slot]
                    if not cfg["enabled"] or doc["state"].get(f"{slot}_date") == today:
                        continue
                    hour, minute = (int(x) for x in cfg["time"].split(":"))
                    due = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    if current < due:
                        continue
                    await core.set_state(doc["_id"], f"{slot}_date", today)
                    if current - due > timedelta(hours=2):
                        continue  # Scheduled time passed long ago (e.g. bot created later today)
                    asyncio.create_task(run_daily(doc["_id"], slot))
        except Exception as error:  # noqa: BLE001
            log.exception("Scheduler error")
            await core.alert(f"🚨 <b>Scheduler error</b>\n<code>{esc(str(error)[:500])}</code>", key="scheduler")
        await asyncio.sleep(30)


# ─────────────────────────── Main ───────────────────────────

async def main():
    missing = [name for name, value in (("BOT_TOKEN", core.BOT_TOKEN), ("MONGO_URL", core.MONGO_URL)) if not value]
    if not core.OWNER_IDS:
        missing.append("OWNER_ID")
    if missing:
        raise SystemExit(f"Missing config vars: {', '.join(missing)}")

    await core.connect()
    web_runner = await store.start_web_server()  # Bind the web port first (Heroku requires it within 60s)
    core.HOOKS.update(start=start_clone, stop=stop_clone, verify=verify_token)

    master = build_app(core.BOT_TOKEN, int(core.BOT_TOKEN.split(":")[0]), master=True)
    await master.initialize()
    try:
        await master.bot.set_my_commands([
            BotCommand("start", "Open the master control panel"),
            BotCommand("broadcast", "Broadcast from a coaching bot"),
            BotCommand("stats", "Overall statistics"),
            BotCommand("cancel", "Cancel the current action"),
        ])
    except TelegramError:
        pass
    await master.start()
    await begin_polling(master)
    core.MASTER["app"] = master
    log.info("Master bot @%s started", master.bot.username)

    failures = []
    for doc in await core.list_bots():
        if not doc["running"]:
            continue
        try:
            await start_clone(doc["_id"])
        except Exception as error:  # noqa: BLE001
            log.exception("Could not start @%s", doc["username"])
            failures.append(f"• @{esc(doc['username'])}: {esc(str(error)[:120])}")
    if failures:
        await core.alert("🚨 <b>Some bots failed to start</b>\n\n" + "\n".join(failures), key="boot", cooldown=0)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    schedule_task = asyncio.create_task(scheduler())
    log.info("System ready: %s clone(s) running", len(core.RUNNING))
    await stop_event.wait()

    log.info("Shutting down…")
    schedule_task.cancel()
    for bot_id in list(core.RUNNING):
        await stop_clone(bot_id, persist=False)
    await shutdown_app(master)
    if web_runner:
        await web_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
