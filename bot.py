import os
import html
import random
import asyncio
import logging
from datetime import datetime, timedelta

from aiohttp import web, ClientSession, ClientTimeout
from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorClient

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart, CommandObject, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
MONGO_URI = os.getenv("MONGO_URI")
PORT = int(os.getenv("PORT", 10000))
CHANNEL = os.getenv("CHANNEL", "@roblox_uzbekistan_script")
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "ASET_LE").lstrip("@")  # g'oliblar bog'lanadigan admin username
ADMIN_IDS = {8956093904} | {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x
}

mongo = AsyncIOMotorClient(MONGO_URI)
db = mongo["botdb"]
users = db["users"]
posts = db["posts"]
giveaways = db["giveaways"]
participants = db["participants"]


# ---------------- Tugmalar (primary=ko'k, success=yashil, danger=qizil) ----------------

def btn(text, style=None, **kw):
    return InlineKeyboardButton(text=text, style=style, **kw)


def main_menu(is_admin: bool):
    kb = InlineKeyboardBuilder()
    kb.row(btn("📢 Kanalga o'tish", "success", url=f"https://t.me/{CHANNEL.lstrip('@')}"))
    if is_admin:
        kb.row(btn("⚙️ Admin panel", "primary", callback_data="admin"))
    return kb.as_markup()


def admin_menu():
    kb = InlineKeyboardBuilder()
    kb.row(btn("📝 Kanalga post joylash", "success", callback_data="newpost"))
    kb.row(btn("🎁 Konkurs yaratish", "success", callback_data="newgive"))
    kb.row(btn("🏆 Faol konkurslar", "primary", callback_data="glist"))
    kb.row(btn("📊 Statistika", "primary", callback_data="stats"))
    kb.row(btn("📨 Hammaga xabar yuborish", "primary", callback_data="broadcast"))
    kb.row(btn("⬅️ Orqaga", "danger", callback_data="home"))
    return kb.as_markup()


def cancel_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="admin"))
    return kb.as_markup()


def confirm_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Joylash", "success", callback_data="publish"))
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="admin"))
    return kb.as_markup()


def gconfirm_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Konkursni joylash", "success", callback_data="gpublish"))
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="admin"))
    return kb.as_markup()


def sub_kb(post_id: str):
    kb = InlineKeyboardBuilder()
    kb.row(btn("📢 Kanalga obuna bo'lish", "primary", url=f"https://t.me/{CHANNEL.lstrip('@')}"))
    kb.row(btn("✅ Tekshirish", "success", callback_data=f"check:{post_id}"))
    return kb.as_markup()


def join_kb(gid: str, count: int):
    kb = InlineKeyboardBuilder()
    kb.row(btn(f"🎁 Qatnashish ({count})", "success", callback_data=f"join:{gid}"))
    return kb.as_markup()


# ---------------- Holatlar ----------------

class NewPost(StatesGroup):
    photo = State()
    text = State()
    secret = State()
    confirm = State()


class NewGiveaway(StatesGroup):
    photo = State()
    text = State()
    winners = State()
    duration = State()
    confirm = State()


class Broadcast(StatesGroup):
    msg = State()


# ---------------- Yordamchi funksiyalar ----------------

async def is_subscribed(bot: Bot, user_id: int) -> bool:
    try:
        m = await bot.get_chat_member(CHANNEL, user_id)
        return m.status in ("member", "administrator", "creator")
    except Exception as e:
        logging.error(f"Obunani tekshirishda xato: {e}")
        return False


async def send_secret(bot: Bot, chat_id: int, post_id: str):
    try:
        post = await posts.find_one({"_id": ObjectId(post_id)})
    except InvalidId:
        post = None
    if not post:
        await bot.send_message(chat_id, "❌ Bu script topilmadi yoki o'chirilgan.")
        return
    await bot.send_message(chat_id, post["secret"], parse_mode=None)


def fmt_time(dt: datetime) -> str:
    # bazada UTC saqlanadi, Toshkent vaqti = UTC+5
    return (dt + timedelta(hours=5)).strftime("%d.%m.%Y %H:%M")


def fmt_minutes(m: int) -> str:
    if m % 60 == 0:
        return f"{m // 60} soat"
    return f"{m} daqiqa"


def parse_duration(s: str):
    """'24' -> 24 soat, '30m' -> 30 daqiqa. Daqiqada qaytaradi."""
    s = s.strip().lower().replace(" ", "")
    try:
        if s.endswith("m"):
            minutes = int(s[:-1])
        elif s.endswith("h"):
            minutes = int(s[:-1]) * 60
        else:
            minutes = int(s) * 60
    except ValueError:
        return None
    if minutes < 1 or minutes > 60 * 24 * 30:
        return None
    return minutes


def giveaway_caption(text: str, winners: int, when: str) -> str:
    return (
        f"{text}\n\n"
        f"🏆 G'oliblar soni: <b>{winners}</b>\n"
        f"⏰ Tugash vaqti: <b>{when}</b>"
    )


async def finish_giveaway(bot: Bot, gid: ObjectId):
    """Konkursni tugatadi, g'oliblarni tanlaydi va e'lon qiladi."""
    g = await giveaways.find_one_and_update(
        {"_id": gid, "status": "active"},
        {"$set": {"status": "finished", "finished": datetime.utcnow()}},
    )
    if not g:
        return None  # allaqachon tugagan

    parts = await participants.find({"gid": gid}).to_list(None)
    count = len(parts)
    k = min(g["winners"], count)
    winners = random.SystemRandom().sample(parts, k) if k else []
    await giveaways.update_one({"_id": gid}, {"$set": {"winner_ids": [w["uid"] for w in winners]}})

    # Post tagidagi tugmani "tugadi" holatiga o'tkazamiz
    kb = InlineKeyboardBuilder()
    kb.row(btn(f"🏁 Konkurs tugadi ({count})", "danger", callback_data="gdone"))
    try:
        await bot.edit_message_reply_markup(
            chat_id=CHANNEL, message_id=g["channel_msg_id"], reply_markup=kb.as_markup()
        )
    except Exception as e:
        logging.error(f"Tugmani yangilashda xato: {e}")

    # Kanalga e'lon
    if winners:
        lines = []
        for i, w in enumerate(winners, 1):
            mention = f'<a href="tg://user?id={w["uid"]}">{html.escape(w["name"])}</a>'
            uname = f" (@{w['username']})" if w.get("username") else ""
            lines.append(f"{i}. {mention}{uname}")
        announce = (
            "🎉 <b>Konkurs yakunlandi!</b>\n\n"
            f"👥 Qatnashchilar soni: <b>{count}</b>\n\n"
            "🏆 <b>G'oliblar:</b>\n" + "\n".join(lines) +
            f"\n\nTabriklaymiz! 🥳 Sovrinni olish uchun @{ADMIN_CONTACT} ga yozing."
        )
    else:
        announce = "🏁 <b>Konkurs yakunlandi.</b>\n\nAfsuski, hech kim qatnashmadi."

    try:
        await bot.send_message(
            CHANNEL, announce, reply_to_message_id=g["channel_msg_id"]
        )
    except Exception as e:
        logging.error(f"E'lon yuborishda xato: {e}")

    # G'oliblarga shaxsiy xabar (botga start bosmagan bo'lsa yetib bormaydi)
    for w in winners:
        try:
            await bot.send_message(
                w["uid"],
                "🎉 <b>Tabriklaymiz!</b> Siz konkursda g'olib bo'ldingiz!\n\n"
                f"Sovrinni olish uchun @{ADMIN_CONTACT} ga yozing.",
            )
        except Exception:
            pass

    # Adminlarga hisobot
    report = f"🏁 Konkurs tugadi: {html.escape(g['title'])}\n👥 Qatnashchilar: {count}\n🏆 G'oliblar: {len(winners)}"
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, report)
        except Exception:
            pass

    return count, winners


async def giveaway_watcher(bot: Bot):
    """Har 20 soniyada muddati tugagan konkurslarni tekshiradi."""
    while True:
        try:
            items = await giveaways.find(
                {"status": "active", "ends_at": {"$lte": datetime.utcnow()}}
            ).to_list(None)
            for g in items:
                await finish_giveaway(bot, g["_id"])
        except Exception as e:
            logging.error(f"Konkurs tekshiruvida xato: {e}")
        await asyncio.sleep(20)


# ---------------- Foydalanuvchi qismi ----------------

user_router = Router()


@user_router.message(CommandStart())
async def start(message: Message, command: CommandObject, bot: Bot, state: FSMContext):
    await state.clear()
    u = message.from_user
    await users.update_one(
        {"_id": u.id},
        {"$set": {"name": u.full_name, "username": u.username},
         "$setOnInsert": {"joined": datetime.utcnow()}},
        upsert=True,
    )

    args = command.args
    if args and args.startswith("p_"):
        post_id = args[2:]
        if await is_subscribed(bot, u.id):
            await send_secret(bot, message.chat.id, post_id)
        else:
            await message.answer(
                "⚠️ Scriptni olish uchun avval kanalimizga obuna bo'ling, "
                "so'ng «Tekshirish» tugmasini bosing.",
                reply_markup=sub_kb(post_id),
            )
        return

    await message.answer(
        f"Salom, {u.full_name}! 👋\nScript olish uchun kanaldagi postlardagi "
        f"«Script olish» tugmasini bosing.",
        reply_markup=main_menu(u.id in ADMIN_IDS),
    )


@user_router.callback_query(F.data.startswith("check:"))
async def check_sub(call: CallbackQuery, bot: Bot):
    post_id = call.data.split(":", 1)[1]
    if await is_subscribed(bot, call.from_user.id):
        await call.message.delete()
        await send_secret(bot, call.message.chat.id, post_id)
        await call.answer()
    else:
        await call.answer("❌ Siz hali obuna bo'lmadingiz!", show_alert=True)


@user_router.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "Bosh menyu:", reply_markup=main_menu(call.from_user.id in ADMIN_IDS)
    )
    await call.answer()


# --- Konkursda qatnashish ---

@user_router.callback_query(F.data.startswith("join:"))
async def join_giveaway(call: CallbackQuery, bot: Bot):
    try:
        gid = ObjectId(call.data.split(":", 1)[1])
    except InvalidId:
        await call.answer()
        return

    g = await giveaways.find_one({"_id": gid})
    if not g or g["status"] != "active" or g["ends_at"] <= datetime.utcnow():
        await call.answer("🏁 Bu konkurs yakunlangan.", show_alert=True)
        return

    u = call.from_user
    if not await is_subscribed(bot, u.id):
        await call.answer(
            "❌ Qatnashish uchun avval kanalimizga obuna bo'ling!", show_alert=True
        )
        return

    res = await participants.update_one(
        {"gid": gid, "uid": u.id},
        {"$setOnInsert": {"name": u.full_name, "username": u.username, "joined": datetime.utcnow()}},
        upsert=True,
    )
    if res.upserted_id is None:
        await call.answer("✅ Siz allaqachon qatnashyapsiz!", show_alert=True)
        return

    await call.answer("🎉 Siz konkursda qatnashyapsiz! Omad tilaymiz!", show_alert=True)

    count = await participants.count_documents({"gid": gid})
    try:
        await bot.edit_message_reply_markup(
            chat_id=CHANNEL,
            message_id=g["channel_msg_id"],
            reply_markup=join_kb(str(gid), count),
        )
    except Exception:
        pass


@user_router.callback_query(F.data == "gdone")
async def giveaway_done(call: CallbackQuery):
    await call.answer("🏁 Bu konkurs yakunlangan.", show_alert=True)


# ---------------- Admin qismi (faqat ADMIN_IDS) ----------------

admin_router = Router()
admin_router.message.filter(F.from_user.id.in_(ADMIN_IDS))
admin_router.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))


@admin_router.message(Command("admin"))
async def admin_cmd(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("⚙️ Admin panel:", reply_markup=admin_menu())


@admin_router.callback_query(F.data == "admin")
async def admin_panel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    text = "⚙️ Admin panel:"
    if call.message.photo:
        await call.message.delete()
        await call.message.answer(text, reply_markup=admin_menu())
    else:
        await call.message.edit_text(text, reply_markup=admin_menu())
    await call.answer()


@admin_router.callback_query(F.data == "stats")
async def stats(call: CallbackQuery):
    total_users = await users.count_documents({})
    total_posts = await posts.count_documents({})
    total_give = await giveaways.count_documents({})
    active_give = await giveaways.count_documents({"status": "active"})
    await call.message.edit_text(
        "📊 Statistika\n\n"
        f"👥 Foydalanuvchilar: {total_users}\n"
        f"📝 Postlar: {total_posts}\n"
        f"🎁 Konkurslar: {total_give} (faol: {active_give})",
        reply_markup=admin_menu(),
    )
    await call.answer()


# --- Kanalga post joylash ---

@admin_router.callback_query(F.data == "newpost")
async def newpost(call: CallbackQuery, state: FSMContext):
    await state.set_state(NewPost.photo)
    await call.message.edit_text("🖼 1-qadam: Rasm yuboring.", reply_markup=cancel_kb())
    await call.answer()


@admin_router.message(NewPost.photo, F.photo)
async def got_photo(message: Message, state: FSMContext):
    await state.update_data(photo=message.photo[-1].file_id)
    await state.set_state(NewPost.text)
    await message.answer("📝 2-qadam: Kanalda ko'rinadigan matnni yuboring.", reply_markup=cancel_kb())


@admin_router.message(NewPost.photo)
async def bad_photo(message: Message):
    await message.answer("❗ Iltimos, rasm yuboring.", reply_markup=cancel_kb())


@admin_router.message(NewPost.text, F.text)
async def got_text(message: Message, state: FSMContext):
    if len(message.text) > 1000:
        await message.answer("❗ Matn juda uzun (1000 belgidan oshmasin). Qisqaroq yuboring.")
        return
    await state.update_data(text=message.html_text)
    await state.set_state(NewPost.secret)
    await message.answer(
        "🔒 3-qadam: Yashirin matnni yuboring (kanalda ko'rinmaydi, "
        "faqat «Script olish» bosganlarga beriladi).",
        reply_markup=cancel_kb(),
    )


@admin_router.message(NewPost.secret, F.text)
async def got_secret(message: Message, state: FSMContext):
    await state.update_data(secret=message.text)
    data = await state.get_data()
    await state.set_state(NewPost.confirm)
    await message.answer_photo(
        data["photo"],
        caption=data["text"],
        reply_markup=confirm_kb(),
    )
    await message.answer(
        "👆 Kanalga shunday joylanadi. Yashirin matn kanalda ko'rinmaydi. Joylaymizmi?"
    )


@admin_router.callback_query(NewPost.confirm, F.data == "publish")
async def publish(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    res = await posts.insert_one({
        "text": data["text"],
        "secret": data["secret"],
        "created": datetime.utcnow(),
    })
    post_id = str(res.inserted_id)
    me = await bot.get_me()

    kb = InlineKeyboardBuilder()
    kb.row(btn("🔑 Script olish", "success", url=f"https://t.me/{me.username}?start=p_{post_id}"))

    try:
        await bot.send_photo(CHANNEL, data["photo"], caption=data["text"], reply_markup=kb.as_markup())
    except Exception as e:
        await posts.delete_one({"_id": res.inserted_id})
        await call.message.answer(
            f"❌ Kanalga joylab bo'lmadi: {e}\n\nBot kanalda ADMIN ekanligini tekshiring."
        )
        await call.answer()
        return

    await state.clear()
    await call.message.answer("✅ Kanalga joylandi!", reply_markup=admin_menu())
    await call.answer()


# --- Konkurs yaratish ---

@admin_router.callback_query(F.data == "newgive")
async def newgive(call: CallbackQuery, state: FSMContext):
    await state.set_state(NewGiveaway.photo)
    await call.message.edit_text(
        "🎁 Konkurs yaratish\n\n🖼 1-qadam: Konkurs uchun rasm yuboring.",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@admin_router.message(NewGiveaway.photo, F.photo)
async def g_photo(message: Message, state: FSMContext):
    await state.update_data(photo=message.photo[-1].file_id)
    await state.set_state(NewGiveaway.text)
    await message.answer(
        "📝 2-qadam: Konkurs matnini yuboring (sovrin va shartlar).\n\n"
        "Masalan: «1000 Robux giveaway! Qatnashish uchun tugmani bosing».",
        reply_markup=cancel_kb(),
    )


@admin_router.message(NewGiveaway.photo)
async def g_bad_photo(message: Message):
    await message.answer("❗ Iltimos, rasm yuboring.", reply_markup=cancel_kb())


@admin_router.message(NewGiveaway.text, F.text)
async def g_text(message: Message, state: FSMContext):
    if len(message.text) > 800:
        await message.answer("❗ Matn juda uzun (800 belgidan oshmasin). Qisqaroq yuboring.")
        return
    await state.update_data(text=message.html_text, title=message.text[:30])
    await state.set_state(NewGiveaway.winners)
    await message.answer(
        "🏆 3-qadam: G'oliblar sonini yuboring (1 dan 100 gacha, masalan: 3).",
        reply_markup=cancel_kb(),
    )


@admin_router.message(NewGiveaway.winners, F.text)
async def g_winners(message: Message, state: FSMContext):
    t = message.text.strip()
    if not t.isdigit() or not (1 <= int(t) <= 100):
        await message.answer("❗ 1 dan 100 gacha butun son yuboring.", reply_markup=cancel_kb())
        return
    await state.update_data(winners=int(t))
    await state.set_state(NewGiveaway.duration)
    await message.answer(
        "⏰ 4-qadam: Konkurs muddatini yuboring.\n\n"
        "• <code>24</code> — 24 soat\n"
        "• <code>30m</code> — 30 daqiqa\n\n"
        "Muddat kanalga joylangan paytdan boshlab hisoblanadi.",
        reply_markup=cancel_kb(),
    )


@admin_router.message(NewGiveaway.duration, F.text)
async def g_duration(message: Message, state: FSMContext):
    minutes = parse_duration(message.text)
    if minutes is None:
        await message.answer(
            "❗ Noto'g'ri format. Masalan: <code>24</code> (soat) yoki <code>30m</code> (daqiqa). "
            "Eng ko'pi bilan 30 kun.",
            reply_markup=cancel_kb(),
        )
        return
    await state.update_data(minutes=minutes)
    data = await state.get_data()
    await state.set_state(NewGiveaway.confirm)
    when = f"joylangandan {fmt_minutes(minutes)} keyin"
    await message.answer_photo(
        data["photo"],
        caption=giveaway_caption(data["text"], data["winners"], when),
        reply_markup=join_kb("preview", 0),
    )
    await message.answer(
        "👆 Kanalga shunday joylanadi. Joylaymizmi?", reply_markup=gconfirm_kb()
    )


@admin_router.callback_query(NewGiveaway.confirm, F.data == "gpublish")
async def g_publish(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    ends_at = datetime.utcnow() + timedelta(minutes=data["minutes"])
    res = await giveaways.insert_one({
        "photo": data["photo"],
        "text": data["text"],
        "title": data["title"],
        "winners": data["winners"],
        "status": "active",
        "created": datetime.utcnow(),
        "ends_at": ends_at,
        "channel_msg_id": None,
    })
    gid = res.inserted_id

    try:
        sent = await bot.send_photo(
            CHANNEL,
            data["photo"],
            caption=giveaway_caption(data["text"], data["winners"], fmt_time(ends_at) + " (Toshkent vaqti)"),
            reply_markup=join_kb(str(gid), 0),
        )
    except Exception as e:
        await giveaways.delete_one({"_id": gid})
        await call.message.answer(
            f"❌ Kanalga joylab bo'lmadi: {e}\n\nBot kanalda ADMIN ekanligini tekshiring."
        )
        await call.answer()
        return

    await giveaways.update_one({"_id": gid}, {"$set": {"channel_msg_id": sent.message_id}})
    await state.clear()
    await call.message.answer(
        f"✅ Konkurs kanalga joylandi!\n⏰ Tugash vaqti: {fmt_time(ends_at)} (Toshkent vaqti)",
        reply_markup=admin_menu(),
    )
    await call.answer()


# --- Faol konkurslar ---

@admin_router.callback_query(F.data == "glist")
async def g_list(call: CallbackQuery):
    items = await giveaways.find({"status": "active"}).sort("created", -1).to_list(20)
    if not items:
        await call.message.edit_text("🏆 Hozir faol konkurslar yo'q.", reply_markup=admin_menu())
        await call.answer()
        return

    lines = []
    kb = InlineKeyboardBuilder()
    for i, g in enumerate(items, 1):
        cnt = await participants.count_documents({"gid": g["_id"]})
        lines.append(
            f"{i}. {html.escape(g['title'])}\n"
            f"   👥 {cnt} ta • 🏆 {g['winners']} g'olib • ⏰ {fmt_time(g['ends_at'])}"
        )
        kb.row(btn(f"🏁 {i}-konkursni tugatish", "danger", callback_data=f"gfin:{g['_id']}"))
    kb.row(btn("⬅️ Orqaga", "primary", callback_data="admin"))

    await call.message.edit_text(
        "🏆 <b>Faol konkurslar:</b>\n\n" + "\n\n".join(lines), reply_markup=kb.as_markup()
    )
    await call.answer()


@admin_router.callback_query(F.data.startswith("gfin:"))
async def g_finish_ask(call: CallbackQuery):
    gid = call.data.split(":", 1)[1]
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Ha, tugatish", "success", callback_data=f"gfinyes:{gid}"))
    kb.row(btn("❌ Yo'q", "danger", callback_data="glist"))
    await call.message.edit_text(
        "❓ Konkursni hozir tugatib, g'oliblarni tanlaymizmi?", reply_markup=kb.as_markup()
    )
    await call.answer()


@admin_router.callback_query(F.data.startswith("gfinyes:"))
async def g_finish_now(call: CallbackQuery, bot: Bot):
    try:
        gid = ObjectId(call.data.split(":", 1)[1])
    except InvalidId:
        await call.answer()
        return
    await call.answer("⏳ G'oliblar tanlanmoqda...")
    result = await finish_giveaway(bot, gid)
    if result is None:
        await call.message.edit_text("ℹ️ Bu konkurs allaqachon tugagan.", reply_markup=admin_menu())
    else:
        count, winners = result
        await call.message.edit_text(
            f"✅ Konkurs tugatildi!\n👥 Qatnashchilar: {count}\n🏆 G'oliblar: {len(winners)}",
            reply_markup=admin_menu(),
        )


# --- Hammaga xabar yuborish ---

@admin_router.callback_query(F.data == "broadcast")
async def broadcast_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(Broadcast.msg)
    await call.message.edit_text(
        "📨 Hammaga yuboriladigan xabarni yuboring (matn, rasm va h.k.).",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@admin_router.message(Broadcast.msg)
async def broadcast_send(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    ok = fail = 0
    status = await message.answer("⏳ Yuborilmoqda...")
    async for u in users.find({}):
        try:
            await bot.copy_message(u["_id"], message.chat.id, message.message_id)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await status.edit_text(f"✅ Yuborildi: {ok}\n❌ Yetib bormadi: {fail}", reply_markup=admin_menu())


# ---------------- Web server (Render uchun) va ishga tushirish ----------------

async def health(request):
    return web.Response(text="OK")


async def keep_alive():
    """Render uxlab qolmasligi uchun har 4 daqiqada o'z manziliga so'rov yuboradi."""
    url = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("SELF_URL")
    if not url:
        logging.warning("RENDER_EXTERNAL_URL topilmadi, keep-alive o'chiq.")
        return
    await asyncio.sleep(30)  # server to'liq ishga tushishini kutamiz
    while True:
        try:
            async with ClientSession(timeout=ClientTimeout(total=20)) as s:
                async with s.get(url) as r:
                    logging.info(f"Keep-alive: {r.status}")
        except Exception as e:
            logging.warning(f"Keep-alive xatosi: {e}")
        await asyncio.sleep(4 * 60)


async def main():
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin_router)
    dp.include_router(user_router)

    # Bir odam bir konkursda faqat bir marta qatnashishi uchun
    await participants.create_index([("gid", 1), ("uid", 1)], unique=True)

    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    tasks = [
        asyncio.create_task(giveaway_watcher(bot)),
        asyncio.create_task(keep_alive()),
    ]

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
