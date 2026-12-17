"""
All student-facing and admin-facing message texts.
Placeholders: {name} = coaching name, {first_name} = student's first name.
"""

DIVIDER = "━━━━━━━━━━━━━━━━━━"

# ─────────────────────────── Student texts ───────────────────────────

DEFAULT_WELCOME = (
    "🎓 <b>Welcome to {name}</b>\n\n"
    "Your complete preparation partner, from day one to exam day.\n\n"
    "📚 Expert-designed courses\n"
    "📝 Test series &amp; premium study material\n"
    "🎯 Dedicated student support\n\n"
    "<b>Everything you need to crack your exam, all in one place.</b>\n"
    "Your journey to success starts here. 👇"
)

SUPPORT_WELCOME = (
    "🎓 <b>Welcome to {name}, {first_name}!</b>\n\n"
    "We are here to help you with admissions, batches, study materials and every doubt "
    "on your preparation journey.\n\n"
    "💬 <b>Send your message below</b> and our team will reply to you personally.\n\n"
    "Your success is our priority. 🎯"
)

AUTO_REPLY = "✅ <b>Message delivered!</b>\nOur team will reply to you shortly."
SUPPORT_BANNED = "🚫 You are currently restricted from contacting our support team."
SUPPORT_NOT_READY = "⏳ Our support desk is being set up. Please try again shortly."
SUPPORT_FAILED = "⚠️ Your message could not be delivered. Please try again in a moment."
BUTTON_EMPTY = "Content for this section will be available soon."

WELCOME_BACK = (
    "👋 <b>Hello {first_name}, welcome back!</b>\n\n"
    "<b>{name}</b> is now live with a brand-new experience, built to support your preparation every day.\n\n"
    "📚 Courses, study materials and updates\n"
    "💬 Direct support from our team\n"
    "🌅 Daily motivation and study tasks\n\n"
    "Tap below to explore. 👇"
)

STORE_WELCOME = (
    "🎓 <b>Welcome to {name}, {first_name}!</b>\n\n"
    "Explore all our courses in one place: batch details, subjects, lectures and pricing.\n\n"
    "🛍️ Tap <b>Open Store</b> to browse courses.\n"
    "💬 Have a question? Just send a message here and our team will reply personally."
)

STORE_HELP = (
    "🛍️ <b>Course Store · How It Works</b>\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "Courses you add here appear in the store instantly. No redeploy needed.\n\n"
    "<b>1. /addcourse · Manual entry</b>\n"
    "The bot asks one question at a time: name, category, price, batch start, lectures, "
    "subjects, description and a cover photo.\n\n"
    "<b>2. /importsyllabus · From an app .txt file</b>\n"
    "Send a thumbnail URL, then the .txt file exported from your app "
    "(lines like <code>(Topic) Caption : URL</code>). The bot counts items per topic and "
    "sub-topic, at any depth. Links are never shown to students, only the counts.\n\n"
    "<b>Managing courses</b>\n"
    "/listcourses shows every course with its ID. /removecourse &lt;id&gt; deletes one. "
    "To change a course, remove it and add it again.\n\n"
    "<b>Store settings</b>\n"
    "/settitle sets the store name. /setcontact sets the username that receives "
    "\"Message to Purchase\" chats.\n\n"
    "<b>Visitors</b>\n"
    "/visitors shows unique visitors and the 20 most recent. /exportvisitors downloads the full list.\n\n"
    "<b>Support desk</b>\n"
    "Enable Topics in a group, add this bot as an admin with Manage Topics, then send /setgroup there. "
    "Every student who messages the bot gets a personal topic; reply inside it to answer them.\n\n"
    "<b>More tools</b>\n"
    "/admin opens the control panel: daily morning and evening messages, broadcast, statistics, "
    "import and export of users, content protection and the bot profile.\n\n"
    "<b>The storefront</b>\n"
    "Students tap the <b>Open Store</b> menu button (set automatically), browse by category, open a "
    "course for full details and tap \"Message to Purchase\" to chat with you directly."
)

SETUP_MODE = (
    "🛠️ <b>{name} is getting ready for you!</b>\n\n"
    "We are setting up something special for your preparation.\n"
    "Please check back shortly."
)

ADMIN_PREVIEW_NOTE = (
    "👁️ <b>Preview Mode</b>\n"
    "This bot is in Setup Mode, so students cannot see it yet.\n"
    "Use /admin to configure it and tap <b>Go Live</b> when ready."
)

USE_MENU = "Please use the menu buttons to navigate. Tap /start to open the main menu."

COURSES_INTRO = (
    "📚 <b>Available Courses</b>\n"
    f"{DIVIDER}\n"
    "Explore our current batches, carefully designed to take you from the basics to exam-ready."
)
COURSES_EMPTY = "<i>Our upcoming batches will be announced here very soon. Stay tuned!</i>"
COURSES_JOIN = (
    f"\n\n{DIVIDER}\n"
    "🎯 <b>All batches are available on our channel.</b>\n"
    "Join now and message us to enroll."
)

MATERIALS_INTRO = (
    "📖 <b>Study Materials</b>\n"
    f"{DIVIDER}\n"
    "Everything you need to study smarter: notes, PDFs, workbooks and test series, "
    "curated by our expert faculty.\n\n"
    "Choose an option below. 👇"
)

FILES_INTRO = (
    "🗂️ <b>PDFs &amp; Test Series</b>\n"
    f"{DIVIDER}\n"
    "Tap any file below to receive it instantly."
)
FILES_MORE = "\n\n📢 <b>Looking for more?</b> Join our channel for the complete collection of PDFs and test series."
FILES_ONLY_CHANNEL = (
    "🗂️ <b>PDFs &amp; Test Series</b>\n"
    f"{DIVIDER}\n"
    "Our complete collection of PDFs and test series is available on our channel.\n\n"
    "Join now to access everything. 👇"
)
FILES_EMPTY = (
    "🗂️ <b>PDFs &amp; Test Series</b>\n"
    f"{DIVIDER}\n"
    "<i>New study materials are being uploaded. Please check back soon.</i>"
)

OFFICIAL_INTRO = (
    "📢 <b>Official Channel</b>\n"
    f"{DIVIDER}\n"
    "Stay ahead with the latest announcements, exam updates, class schedules and important notices.\n\n"
    "Tap below to join our official channel. 👇"
)
OFFICIAL_EMPTY = "\n\n<i>Our official channel link will be available soon.</i>"

SUPPORT_INTRO = (
    "🆘 <b>Student Support</b>\n"
    f"{DIVIDER}\n"
    "Have a doubt, an admission query or need guidance? Our team is here to help you.\n\n"
    "👤 Contact: {mention}\n\n"
    "Tap below to start a chat directly. 👇"
)
SUPPORT_EMPTY = (
    "🆘 <b>Student Support</b>\n"
    f"{DIVIDER}\n"
    "<i>Our support contact will be available soon.</i>"
)

FILE_CAPTION = "📄 <b>{file}</b>\n\n— <i>{name}</i>"

# ─────────────────────────── Daily messages ───────────────────────────

MORNING_HEADER = "🌅 <b>Good Morning, {first_name}!</b>"
EVENING_HEADER = "🌙 <b>Good Evening, {first_name}!</b>"
SIGN_OFF = "\n\n— <b>Team {name}</b>"
DAILY_CHANNEL_LINE = "\n\n📢 <b>Join our channel for daily updates:</b> {channel}"

MORNING = [
    "Every topper you admire started exactly where you are today. The difference is simple: they showed up every single day.\n\n🎯 <b>Today's task:</b> Set one clear target and complete it before evening.",
    "Discipline will take you where motivation cannot. You do not need to feel ready; you only need to begin.\n\n📖 <b>Today's task:</b> Study for the first 30 minutes without your phone.",
    "Small steps taken daily build unstoppable results. One chapter today is one chapter closer to your selection.\n\n✅ <b>Today's task:</b> Revise yesterday's topic before starting a new one.",
    "Your competition is already studying. Make today count.\n\n📝 <b>Today's task:</b> Attempt at least 25 practice questions.",
    "Success is not luck. It is the result of a plan followed with consistency.\n\n🗓️ <b>Today's task:</b> Write down three goals for today and tick them off one by one.",
    "One focused hour is worth more than a distracted day. Protect your attention the way you protect your goals.\n\n🔕 <b>Today's task:</b> Keep notifications off during every study session.",
    "Mistakes in practice are lessons. Mistakes in the exam are costly. Practise today so you can perform tomorrow.\n\n🧠 <b>Today's task:</b> Review every question you got wrong this week.",
    "The exam rewards smart preparation, not just long hours.\n\n📌 <b>Today's task:</b> Prioritise the high-weightage topics of your syllabus.",
    "Every page you read today builds the confidence you will carry into the examination hall.\n\n💡 <b>Today's task:</b> Make short notes of today's key points.",
    "Consistency beats intensity. Focused hours spread across the week will always outperform one exhausting night.\n\n⏱️ <b>Today's task:</b> Study in 45-minute blocks with short breaks.",
    "Today is another opportunity to move closer to your dream rank. Do not let it pass unused.\n\n📚 <b>Today's task:</b> Complete one pending topic from your syllabus.",
    "Strong basics create strong scores. Master the fundamentals and the difficult questions will follow.\n\n🔁 <b>Today's task:</b> Revisit one concept you still find confusing.",
    "Your future self will thank you for the effort you put in today.\n\n🎯 <b>Today's task:</b> Give your first hour to your toughest subject.",
    "Champions are built in the quiet hours, long before the results are announced.\n\n✍️ <b>Today's task:</b> Solve previous years' questions for at least one topic.",
    "Stay calm, stay consistent and trust the process. Every expert was once a beginner.\n\n🌱 <b>Today's task:</b> Start with an easy win to build momentum for the day.",
]

EVENING = [
    "Time for a quick check-in. Did you complete today's study target?\n\n📋 <b>Tonight:</b> Spend 15 minutes revising everything you learned today.",
    "Revision turns today's learning into tomorrow's marks.\n\n🔁 <b>Tonight:</b> Go through your notes once before sleeping.",
    "Reflect on your day: what went well, and what can be better tomorrow?\n\n🗓️ <b>Tonight:</b> Plan tomorrow's three key tasks so you start strong.",
    "A day without practice is a day your competition moves ahead.\n\n📝 <b>Tonight:</b> Attempt 10 quick questions before calling it a day.",
    "Rest is part of preparation. A fresh mind learns faster and remembers longer.\n\n😴 <b>Tonight:</b> Wrap up on time and get a full night's sleep.",
    "Doubts left unsolved become marks lost. Clear them while they are fresh.\n\n🆘 <b>Tonight:</b> Have a doubt from today? Our support team is one tap away.",
    "Celebrate small wins. Every completed topic is real progress towards your goal.\n\n✅ <b>Tonight:</b> Tick off what you finished today and be proud of it.",
    "The gap between average and outstanding is often just one extra hour of focused effort.\n\n⏱️ <b>Tonight:</b> Can you give one more focused session?",
    "Quick revision tonight means sharper recall tomorrow.\n\n🧠 <b>Tonight:</b> Recall today's topics without notes, then check what you missed.",
    "Your goal is not to study more than others. It is to study better than yesterday.\n\n📈 <b>Tonight:</b> Find one small thing to improve tomorrow.",
    "Formulas, facts and key points fade unless you revisit them.\n\n📌 <b>Tonight:</b> Revise your short notes and formula sheets for 10 minutes.",
    "Stay connected with your preparation, even on difficult days. Showing up is what matters most.\n\n💪 <b>Tonight:</b> Even 20 minutes of revision keeps your momentum alive.",
    "The best preparation for tomorrow is doing today's work well.\n\n📚 <b>Tonight:</b> Finish any pending topic from today before you rest.",
    "Your hard work is building something great, even when you cannot see it yet.\n\n🌟 <b>Tonight:</b> Trust the process. Tomorrow is another step forward.",
    "Mock tests reveal what textbooks cannot. Find your weak areas before the exam does.\n\n📝 <b>Tonight:</b> Schedule your next practice test for this week.",
]

# ─────────────────────────── Admin prompts ───────────────────────────

ASK = {
    "name": "🏫 Send the <b>coaching name</b>.",
    "welcome": (
        "✏️ Send the new <b>welcome message</b>.\n\n"
        "Bold, italic and other formatting is preserved.\n"
        "Use <code>{name}</code> for the coaching name and <code>{first_name}</code> for the student's name."
    ),
    "banner": "🖼️ Send a <b>photo</b>. It will be resized to a perfect 1280×720 banner and set as the welcome banner.",
    "maker": "🎨 Send any <b>photo</b>. I will return it as a perfect 1280×720 banner.",
    "courses": (
        "📚 Send your <b>course list</b> as text or as a <b>.txt file</b>.\n\n"
        "• One course per line.\n"
        "• Start a line with <code>-</code> to add a detail under the previous course.\n\n"
        "<b>Example:</b>\n<code>SSC CGL Complete Batch\n- Duration: 6 Months\n- Live + Recorded Classes\nBank PO Foundation\n- Starts 15 January</code>"
    ),
    "courses_channel": "🔗 Send the <b>batches channel</b> link (e.g. https://t.me/yourchannel or @yourchannel).",
    "files": (
        "➕ Send <b>PDFs, workbooks, HTML files, images or videos</b>.\n\n"
        "You can send multiple files one after another. The caption (or file name) becomes the button title.\n"
        "Tap <b>Done</b> when finished."
    ),
    "test_channel": "🔗 Send the <b>test series channel</b> link. Students see it below the PDFs &amp; Test Series list.",
    "study_channel": "🔗 Send the <b>study material channel</b> link.",
    "official_channel": "🔗 Send the <b>official channel</b> link.",
    "daily_channel": "🔗 Send the <b>channel link</b> to show below every morning and evening message.",
    "support_username": "🆘 Send the <b>support username</b> (e.g. @yourusername).",
    "morning_time": "⏰ Send the <b>morning message time</b> in 24-hour format (e.g. <code>07:00</code>).",
    "evening_time": "⏰ Send the <b>evening message time</b> in 24-hour format (e.g. <code>20:00</code>).",
    "morning_custom": "✏️ Send the <b>custom morning message</b>. It replaces the rotating messages.\nUse <code>{first_name}</code> and <code>{name}</code> if needed.",
    "evening_custom": "✏️ Send the <b>custom evening message</b>. It replaces the rotating messages.\nUse <code>{first_name}</code> and <code>{name}</code> if needed.",
    "admin_add": "👥 Send the new admin's <b>numeric Telegram ID</b>, or <b>forward</b> any message from them.",
    "profile_name": "🤖 Send the bot's <b>display name</b> (max 64 characters).",
    "profile_desc": "🤖 Send the bot's <b>description</b>. It appears before a user taps Start (max 512 characters).",
    "profile_about": "🤖 Send the bot's <b>About</b> text, shown on its profile (max 120 characters).",
    "broadcast": "📣 Send the message to <b>broadcast</b>: text, photo, video, PDF or any document.",
    "import": (
        "📥 Send the <b>users file</b> from your old bot (.csv or .txt).\n\n"
        "Supported: CSV exports with a <code>telegram_id</code> / <code>user_id</code> column, "
        "or a plain list with one user ID per line.\n\n"
        "⚠️ The bot must use the <b>same token</b> as the old bot, so it can message these students."
    ),
    "btn_name": "🔘 Send the <b>button name</b> (e.g. <code>📚 Free Notes</code>).",
    "btn_rename": "✏️ Send the new <b>button name</b>.",
    "btn_items": (
        "➕ Send the <b>content</b> for this button: text, photo, video, PDF or any file.\n\n"
        "You can send multiple items. Students receive them in the same order.\n"
        "Tap <b>Done</b> when finished."
    ),
}

LINK_FIELDS = {
    "courses_channel": "Batches channel",
    "test_channel": "Test series channel",
    "study_channel": "Study material channel",
    "official_channel": "Official channel",
    "daily_channel": "Daily message channel",
}
