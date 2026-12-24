import os
import html
import random
import asyncio
import logging
from types import SimpleNamespace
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
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardButton, InputMediaPhoto,
    ReplyKeyboardMarkup, KeyboardButton, ChatMemberUpdated,
)
from aiogram.exceptions import TelegramBadRequest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.utils.keyboard import InlineKeyboardBuilder

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
MONGO_URI = os.getenv("MONGO_URI")
PORT = int(os.getenv("PORT", 10000))
CHANNEL = os.getenv("CHANNEL", "@roblox_uzbekistan_script")
ACC_CHANNEL = os.getenv("ACC_CHANNEL", "@roblox_akkaunt_savdoo")  # akkaunt e'lonlari kanali
ROBUX_CHANNEL = os.getenv("ROBUX_CHANNEL", "@robux_market_uz")
OTZIV_CHANNEL = os.getenv("OTZIV_CHANNEL", "@aset_oztivlar")  # robux isbotlari kanali
REQUIRED = [CHANNEL, ACC_CHANNEL, ROBUX_CHANNEL]  # majburiy obuna kanallari
WEEKLY_LIMIT = 2  # bir foydalanuvchi haftasiga nechta akkaunt e'lon bera oladi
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
acc_posts = db["acc_posts"]
content = db["content"]  # admin qo'shgan APK va video (har biri bitta hujjat: _id = "apk" / "video")
channels = db["channels"]  # bot admin bo'lgan kanallar
otzivlar = db["otzivlar"]


# ---------------- Tugmalar (primary=ko'k, success=yashil, danger=qizil) ----------------

def btn(text, style=None, **kw):
    return InlineKeyboardButton(text=text, style=style, **kw)


def admin_menu():
    kb = InlineKeyboardBuilder()
    kb.row(btn("📝 Kanalga post joylash", "success", callback_data="newpost"))
    kb.row(btn("🎁 Konkurs yaratish", "success", callback_data="newgive"))
    kb.row(btn("🏆 Faol konkurslar", "primary", callback_data="glist"))
    kb.row(btn("⭐ Oztivlar", "success", callback_data="otz"))
    kb.row(btn("📲 APK boshqaruvi", "success", callback_data="cm:apk"))
    kb.row(btn("🎬 Video boshqaruvi", "success", callback_data="cm:video"))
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


def sub_kb(check_data: str):
    kb = InlineKeyboardBuilder()
    for ch in REQUIRED:
        kb.row(btn(f"📢 {ch}", "primary", url=f"https://t.me/{ch.lstrip('@')}"))
    kb.row(btn("✅ Tekshirish", "success", callback_data=check_data))
    return kb.as_markup()


def join_kb(gid: str, count: int):
    kb = InlineKeyboardBuilder()
    kb.row(btn(f"🎁 Qatnashish ({count})", "success", callback_data=f"join:{gid}"))
    return kb.as_markup()


# --- Akkaunt e'lon berish tugmalari ---

GAMES = {
    "blox": "🍎 Blox Fruit",
    "egg": "🥚 Steal an Egg",
    "brain": "🧠 Steal a Brainrot",
    "forest": "🌲 99 Nights in the Forest",
}


def back_kb(editing: bool = False):
    kb = InlineKeyboardBuilder()
    if editing:
        kb.row(btn("⬅️ Orqaga", "danger", callback_data="ae_back"))
    else:
        kb.row(btn("❌ Bekor qilish", "danger", callback_data="acc_cancel"))
    return kb.as_markup()


def photos_kb(editing: bool = False):
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Yuborish", "success", callback_data="ap_done"))
    kb.row(btn("🗑 Rasmlarni tozalash", "primary", callback_data="ap_clear"))
    kb.row(btn("⬅️ Orqaga" if editing else "❌ Bekor qilish", "danger",
               callback_data="ae_back" if editing else "acc_cancel"))
    return kb.as_markup()


def games_kb(sel, editing: bool = False):
    kb = InlineKeyboardBuilder()
    for key, name in GAMES.items():
        on = key in sel
        kb.row(btn(("✅ " if on else "") + name, "success" if on else "primary",
                   callback_data=f"ag:{key}"))
    all_on = len(sel) == len(GAMES)
    kb.row(btn("❎ Tanlovni tozalash" if all_on else "🎯 Hammasini tanlash", "primary",
               callback_data="ag_all"))
    kb.row(btn("✅ Yuborish", "success", callback_data="ag_done"))
    kb.row(btn("⬅️ Orqaga" if editing else "❌ Bekor qilish", "danger",
               callback_data="ae_back" if editing else "acc_cancel"))
    return kb.as_markup()


def acc_confirm_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Joylash", "success", callback_data="acc_publish"))
    kb.row(btn("✏️ Tahrirlash", "primary", callback_data="acc_edit"))
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="acc_cancel"))
    return kb.as_markup()


def acc_edit_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("🖼 Rasmlar", "primary", callback_data="ae:photos"),
           btn("🎮 O'yin", "primary", callback_data="ae:games"))
    kb.row(btn("📝 Ma'lumot", "primary", callback_data="ae:info"),
           btn("💰 Narx", "primary", callback_data="ae:price"))
    kb.row(btn("⬅️ Orqaga", "danger", callback_data="ae:back"))
    return kb.as_markup()


def acc_home_kb(post_url: str = None):
    kb = InlineKeyboardBuilder()
    if post_url:
        kb.row(btn("📢 E'lonni ko'rish", "success", url=post_url))
    kb.row(btn("🏠 Bosh menyu", "primary", callback_data="acc_home"))
    return kb.as_markup()


# ---------------- Holatlar ----------------

class NewPost(StatesGroup):
    photo = State()
    text = State()
    secret = State()
    confirm = State()


class Otziv(StatesGroup):
    amount = State()
    photos = State()
    confirm = State()


class NewGiveaway(StatesGroup):
    channel = State()
    add_channel = State()
    photo = State()
    text = State()
    winners = State()
    duration = State()
    confirm = State()


class Broadcast(StatesGroup):
    msg = State()


class ContentFlow(StatesGroup):
    file = State()
    text = State()


class AccPost(StatesGroup):
    photos = State()
    games = State()
    info = State()
    price = State()
    confirm = State()


# ---------------- Yordamchi funksiyalar ----------------

async def is_subscribed(bot: Bot, user_id: int) -> bool:
    """Barcha majburiy kanallarga obuna bo'lganmi."""
    for ch in REQUIRED:
        try:
            m = await bot.get_chat_member(ch, user_id)
            if m.status not in ("member", "administrator", "creator"):
                return False
        except Exception as e:
            logging.error(f"Obunani tekshirishda xato ({ch}): {e}")
            return False
    return True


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

    chat_id = g.get("chat_id") or CHANNEL  # eski konkurslar asosiy kanalda

    # Post tagidagi tugmani "tugadi" holatiga o'tkazamiz
    kb = InlineKeyboardBuilder()
    kb.row(btn(f"🏁 Konkurs tugadi ({count})", "danger", callback_data="gdone"))
    try:
        await bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=g["channel_msg_id"], reply_markup=kb.as_markup()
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
            chat_id, announce, reply_to_message_id=g["channel_msg_id"]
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
                "⚠️ Scriptni olish uchun avval quyidagi kanallarga obuna bo'ling, "
                "so'ng «Tekshirish» tugmasini bosing.",
                reply_markup=sub_kb(f"check:{post_id}"),
            )
        return

    # Pastdagi alohida panel (rangli tugmalar) + inline menyu
    await message.answer(
        f"Salom, {html.escape(u.full_name)}! 👋\n\n"
        "🔑 Script olish uchun kanaldagi postlardagi «Script olish» tugmasini bosing.\n"
        "📦 Akkaunt sotmoqchi bo'lsangiz, pastdagi «Akkaunt e'lon berish» tugmasini bosing.\n"
        "📲 Delta APK va 🎬 chit o'rnatish videosi pastdagi panelda.",
        reply_markup=bottom_panel(u.id in ADMIN_IDS),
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
    await call.message.edit_text("🏠 Bosh menyu: pastdagi tugmalardan birini tanlang.")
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
            "❌ Qatnashish uchun avval barcha kanallarga obuna bo'ling:\n"
            + "\n".join(REQUIRED),
            show_alert=True,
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
            chat_id=g.get("chat_id") or CHANNEL,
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
    if not call.message.text:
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
    total_acc = await acc_posts.count_documents({})
    await call.message.edit_text(
        "📊 Statistika\n\n"
        f"👥 Foydalanuvchilar: {total_users}\n"
        f"📝 Postlar: {total_posts}\n"
        f"🎁 Konkurslar: {total_give} (faol: {active_give})\n"
        f"📦 Akkaunt e'lonlari: {total_acc}",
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

async def check_channel(bot: Bot, chat_ref):
    """Bot shu kanalda admin va post joylay olsa, bazaga saqlab qaytaradi, aks holda None."""
    try:
        chat = await bot.get_chat(chat_ref)
        m = await bot.get_chat_member(chat.id, bot.id)
    except Exception as e:
        logging.warning(f"Kanalni tekshirib bo'lmadi ({chat_ref}): {e}")
        return None
    if chat.type != "channel" or m.status != "administrator" or not m.can_post_messages:
        return None
    doc = {"title": chat.title, "username": chat.username}
    await channels.update_one({"_id": chat.id}, {"$set": doc}, upsert=True)
    return {"_id": chat.id, **doc}


def channel_label(c: dict) -> str:
    return f"@{c['username']}" if c.get("username") else (c.get("title") or str(c["_id"]))


async def admin_channels(bot: Bot) -> list:
    saved = [c["_id"] async for c in channels.find({})]
    found = {}
    for ref in saved + [CHANNEL, ACC_CHANNEL, ROBUX_CHANNEL, OTZIV_CHANNEL]:
        c = await check_channel(bot, ref)
        if c:
            found[c["_id"]] = c
    return list(found.values())


@admin_router.callback_query(F.data == "newgive")
async def newgive(call: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await state.set_state(NewGiveaway.channel)
    await call.answer("⏳ Kanallar tekshirilmoqda...")
    items = await admin_channels(bot)
    kb = InlineKeyboardBuilder()
    for c in items:
        kb.row(btn(f"📢 {channel_label(c)}", "primary", callback_data=f"gch:{c['_id']}"))
    kb.row(btn("➕ Boshqa kanal qo'shish", "success", callback_data="gchadd"))
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="admin"))
    text = (
        "🎁 Konkurs yaratish\n\nQaysi kanalda o'tkazamiz?" if items else
        "🎁 Bot admin bo'lgan kanal topilmadi. Botni kanalga admin qiling yoki qo'shing."
    )
    await safe_edit(call.message, text, kb.as_markup())


async def ask_giveaway_photo(message: Message, state: FSMContext, c: dict):
    await state.update_data(chat_id=c["_id"], chat_label=channel_label(c))
    await state.set_state(NewGiveaway.photo)
    await message.answer(
        f"📢 Kanal: <b>{html.escape(channel_label(c))}</b>\n\n"
        "🖼 1-qadam: Konkurs uchun rasm yuboring.",
        reply_markup=cancel_kb(),
    )


@admin_router.callback_query(NewGiveaway.channel, F.data.startswith("gch:"))
async def g_channel(call: CallbackQuery, state: FSMContext, bot: Bot):
    c = await check_channel(bot, int(call.data.split(":", 1)[1]))
    if not c:
        await call.answer("❌ Bot bu kanalda admin emas.", show_alert=True)
        return
    await call.answer()
    await ask_giveaway_photo(call.message, state, c)


@admin_router.callback_query(NewGiveaway.channel, F.data == "gchadd")
async def g_channel_add(call: CallbackQuery, state: FSMContext):
    await state.set_state(NewGiveaway.add_channel)
    await safe_edit(
        call.message,
        "➕ Avval botni kanalga ADMIN qiling, keyin kanal <code>@username</code>ini yuboring "
        "yoki o'sha kanaldan bitta postni forward qiling.",
        cancel_kb(),
    )
    await call.answer()


@admin_router.message(NewGiveaway.add_channel, ~F.text.startswith("/"))
async def g_channel_save(message: Message, state: FSMContext, bot: Bot):
    origin_chat = getattr(message.forward_origin, "chat", None)
    if origin_chat:
        ref = origin_chat.id
    else:
        name = (message.text or "").strip().split("t.me/")[-1].lstrip("@").strip("/")
        ref = f"@{name}" if name else None
    c = await check_channel(bot, ref) if ref else None
    if not c:
        await message.answer(
            "❌ Kanal topilmadi yoki bot u yerda post joylash huquqiga ega admin emas.",
            reply_markup=cancel_kb(),
        )
        return
    await ask_giveaway_photo(message, state, c)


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
        f"👆 {html.escape(data['chat_label'])} kanaliga shunday joylanadi. Joylaymizmi?",
        reply_markup=gconfirm_kb(),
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
        "chat_id": data["chat_id"],
        "chat_label": data["chat_label"],
        "channel_msg_id": None,
    })
    gid = res.inserted_id

    try:
        sent = await bot.send_photo(
            data["chat_id"],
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
            f"   📢 {html.escape(g.get('chat_label') or CHANNEL)}\n"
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


# ---------------- Oztivlar (robux isbotlari) ----------------

def otziv_photos_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Tasdiqlash", "success", callback_data="otz_done"))
    kb.row(btn("🗑 Rasmlarni tozalash", "primary", callback_data="otz_clear"))
    kb.row(btn("❌ Bekor qilish", "danger", callback_data="admin"))
    return kb.as_markup()


# Premium emoji ID'lari
EMOJI_ROBUX = "5341732091111434749"
EMOJI_DONE = "5201992048781070529"
EMOJI_THANKS = "5371083214712480452"
EMOJI_ADMIN = "5199576245641184681"


def tg_emoji(emoji_id: str, fallback: str) -> str:
    """Premium emoji. U ko'rinmaydigan joyda oddiy (fallback) emoji chiqadi."""
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


def otziv_caption(amount: int) -> str:
    return (
        "⭐️ <b>ROBUX TUSHIRIB BERILDI</b> ⭐️\n\n"
        f"<b>{amount} Robux</b> tushirib berdik! {tg_emoji(EMOJI_ROBUX, '💎')}\n"
        f"Buyurtma muvaffaqiyatli bajarildi {tg_emoji(EMOJI_DONE, '✅')}\n"
        f"Ishonchingiz uchun rahmat! {tg_emoji(EMOJI_THANKS, '🤝')}\n\n"
        f"Robux olish uchun admin: @{ADMIN_CONTACT.lower()} {tg_emoji(EMOJI_ADMIN, '🛒')}"
    )


async def send_otziv(bot: Bot, chat_id, photos: list, caption: str):
    if len(photos) == 1:
        await bot.send_photo(chat_id, photos[0], caption=caption)
        return
    await bot.send_media_group(chat_id, [
        InputMediaPhoto(media=fid, caption=caption if i == 0 else None)
        for i, fid in enumerate(photos)
    ])


@admin_router.callback_query(F.data == "otz")
async def otz_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Otziv.amount)
    await safe_edit(call.message, "⭐ <b>Oztivlar</b>\n\nQancha Robux sotdingiz? (masalan: 40)", cancel_kb())
    await call.answer()


@admin_router.message(Otziv.amount, ~F.text.startswith("/"))
async def otz_amount(message: Message, state: FSMContext):
    t = (message.text or "").replace(" ", "")
    if not (t.isascii() and t.isdigit()) or not 1 <= int(t) <= 1_000_000:
        await message.answer("❗ Faqat son yuboring (masalan: 40).", reply_markup=cancel_kb())
        return
    await state.update_data(amount=int(t), photos=[], status_id=None)
    await state.set_state(Otziv.photos)
    await message.answer("🖼 Isbot rasmini yuboring (1 tadan 3 tagacha).", reply_markup=cancel_kb())


@admin_router.message(Otziv.photos, F.photo)
async def otz_photo(message: Message, state: FSMContext, bot: Bot):
    async with get_lock(message.from_user.id):
        data = await state.get_data()
        photos = list(data.get("photos", []))
        if len(photos) >= 3:
            return  # 3 tadan ortig'i olinmaydi
        photos.append(message.photo[-1].file_id)
        if data.get("status_id"):
            try:
                await bot.delete_message(message.chat.id, data["status_id"])
            except Exception:
                pass
        sent = await message.answer(
            f"📸 Qabul qilindi: <b>{len(photos)}/3</b>\n\n«✅ Tasdiqlash» ni bosing"
            + (" yoki yana rasm yuboring." if len(photos) < 3 else "."),
            reply_markup=otziv_photos_kb(),
        )
        await state.update_data(photos=photos, status_id=sent.message_id)


@admin_router.message(Otziv.photos, ~F.text.startswith("/"))
async def otz_bad_photo(message: Message):
    await message.answer("❗ Iltimos, oddiy rasm yuboring.", reply_markup=cancel_kb())


@admin_router.callback_query(Otziv.photos, F.data == "otz_clear")
async def otz_clear(call: CallbackQuery, state: FSMContext):
    await state.update_data(photos=[], status_id=None)
    await safe_edit(call.message, "🗑 Tozalandi. Rasmlarni qaytadan yuboring (1–3 ta).", cancel_kb())
    await call.answer()


@admin_router.callback_query(Otziv.photos, F.data == "otz_done")
async def otz_done(call: CallbackQuery, state: FSMContext, bot: Bot):
    async with get_lock(call.from_user.id):
        data = await state.get_data()
    if not data.get("photos"):
        await call.answer("❗ Avval kamida 1 ta rasm yuboring.", show_alert=True)
        return
    await state.set_state(Otziv.confirm)
    await call.answer()
    await send_otziv(bot, call.message.chat.id, data["photos"], otziv_caption(data["amount"]))
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Ha", "success", callback_data="otz_yes"),
           btn("❌ Yo'q", "danger", callback_data="otz_no"))
    await call.message.answer("❓ Tasdiqlaysizmi?", reply_markup=kb.as_markup())


@admin_router.callback_query(Otziv.confirm, F.data == "otz_no")
async def otz_no(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(call.message, "❌ Bekor qilindi.", admin_menu())
    await call.answer()


@admin_router.callback_query(Otziv.confirm, F.data == "otz_yes")
async def otz_yes(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.set_state(None)  # ikki marta bosilib ketmasligi uchun
    await call.answer()
    try:
        await send_otziv(bot, OTZIV_CHANNEL, data["photos"], otziv_caption(data["amount"]))
    except Exception as e:
        await state.set_state(Otziv.confirm)
        await call.message.answer(
            f"❌ Joylab bo'lmadi: {html.escape(str(e))}\n\n"
            f"Bot {OTZIV_CHANNEL} kanalida ADMIN ekanligini tekshirib, «Ha» ni qayta bosing."
        )
        return
    await state.clear()
    await otzivlar.insert_one({"amount": data["amount"], "created": datetime.utcnow()})
    await safe_edit(call.message, f"✅ {OTZIV_CHANNEL} kanaliga joylandi!", admin_menu())


@admin_router.callback_query(F.data.startswith(("otz_", "gch")))
async def admin_stale(call: CallbackQuery):
    await call.answer("⌛ Sessiya tugagan. Admin paneldan qaytadan boshlang.", show_alert=True)


# ---------------- APK va Video bo'limlari ----------------
# Admin panelda: yangi yuklash, yangilash (fayl yoki matn), ko'rish, o'chirish.
# Oddiy menyuda: «Delta APK» va «Chit o'rnatish» tugmalari admin qo'shganini chiqaradi.

CONTENT = {
    "apk": {"name": "APK", "icon": "📲", "ask": "📁 <b>APK faylni</b> yuboring (fayl sifatida)."},
    "video": {"name": "Video", "icon": "🎬", "ask": "🎥 <b>Videoni</b> yuboring."},
}


async def get_content(kind: str):
    return await content.find_one({"_id": kind})


async def send_content(bot: Bot, chat_id: int, c: dict):
    caption = c.get("text") or None
    if c.get("ftype") == "video":
        await bot.send_video(chat_id, c["file_id"], caption=caption, supports_streaming=True)
    else:
        await bot.send_document(chat_id, c["file_id"], caption=caption)


def content_menu_text(kind: str, c) -> str:
    info = CONTENT[kind]
    if c:
        has_text = "bor" if c.get("text") else "yo'q"
        status = (
            "✅ Yuklangan\n"
            f"🕒 Yangilangan: {fmt_time(c['updated'])} (Toshkent vaqti)\n"
            f"📝 Matn: {has_text}"
        )
    else:
        status = "❌ Hozircha hech narsa yuklanmagan"
    return f"{info['icon']} <b>{info['name']} boshqaruvi</b>\n\n{status}"


def content_menu_kb(kind: str):
    kb = InlineKeyboardBuilder()
    kb.row(btn("➕ Yangi yuklash", "success", callback_data=f"cu:{kind}"))
    kb.row(btn("🔄 Yangilash", "primary", callback_data=f"cr:{kind}"))
    kb.row(btn("👁 Ko'rish", "primary", callback_data=f"cv:{kind}"))
    kb.row(btn("🗑 O'chirish", "danger", callback_data=f"cd:{kind}"))
    kb.row(btn("⬅️ Orqaga", "primary", callback_data="admin"))
    return kb.as_markup()


def content_cancel_kb(kind: str):
    kb = InlineKeyboardBuilder()
    kb.row(btn("❌ Bekor qilish", "danger", callback_data=f"cm:{kind}"))
    return kb.as_markup()


def extract_file(kind: str, message: Message):
    """(file_id, turi) yoki None."""
    if kind == "apk":
        if message.document:
            return message.document.file_id, "document"
    else:
        if message.video:
            return message.video.file_id, "video"
        if message.document and (message.document.mime_type or "").startswith("video/"):
            return message.document.file_id, "document"
    return None


async def finish_content(bot: Bot, chat_id: int, state: FSMContext, kind: str, title: str):
    await state.clear()
    c = await get_content(kind)
    await bot.send_message(chat_id, f"{title}\n\n👇 Foydalanuvchilarga shunday ko'rinadi:")
    try:
        await send_content(bot, chat_id, c)
    except Exception as e:
        logging.error(f"Kontentni ko'rsatishda xato: {e}")
        await bot.send_message(chat_id, f"⚠️ Ko'rsatib bo'lmadi: {html.escape(str(e))}")
    await bot.send_message(chat_id, content_menu_text(kind, c), reply_markup=content_menu_kb(kind))


@admin_router.callback_query(F.data.startswith("cm:"))
async def c_menu(call: CallbackQuery, state: FSMContext):
    kind = call.data.split(":", 1)[1]
    if kind not in CONTENT:
        await call.answer()
        return
    await state.clear()
    c = await get_content(kind)
    await safe_edit(call.message, content_menu_text(kind, c), content_menu_kb(kind))
    await call.answer()


# --- Yangi yuklash: fayl, keyin matn ---

@admin_router.callback_query(F.data.startswith("cu:"))
async def c_new(call: CallbackQuery, state: FSMContext):
    kind = call.data.split(":", 1)[1]
    if kind not in CONTENT:
        await call.answer()
        return
    c = await get_content(kind)
    warn = "\n\n⚠️ Eski fayl va matn yangisi bilan almashtiriladi." if c else ""
    await state.clear()
    await state.set_state(ContentFlow.file)
    await state.update_data(kind=kind, mode="new")
    await safe_edit(
        call.message,
        f"{CONTENT[kind]['icon']} <b>1-qadam:</b> {CONTENT[kind]['ask']}{warn}",
        content_cancel_kb(kind),
    )
    await call.answer()


# --- Yangilash: faqat fayl yoki faqat matn ---

@admin_router.callback_query(F.data.startswith("cr:"))
async def c_update_menu(call: CallbackQuery):
    kind = call.data.split(":", 1)[1]
    if kind not in CONTENT:
        await call.answer()
        return
    if not await get_content(kind):
        await call.answer("❗ Avval «Yangi yuklash» orqali qo'shing.", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.row(btn("📁 Faylni almashtirish", "primary", callback_data=f"crf:{kind}"))
    kb.row(btn("📝 Matnni o'zgartirish", "primary", callback_data=f"crt:{kind}"))
    kb.row(btn("⬅️ Orqaga", "danger", callback_data=f"cm:{kind}"))
    await safe_edit(
        call.message,
        f"{CONTENT[kind]['icon']} <b>{CONTENT[kind]['name']}ni yangilash</b>\n\nNimani yangilaymiz?",
        kb.as_markup(),
    )
    await call.answer()


@admin_router.callback_query(F.data.startswith(("crf:", "crt:")))
async def c_update_start(call: CallbackQuery, state: FSMContext):
    what, kind = call.data.split(":", 1)
    if kind not in CONTENT:
        await call.answer()
        return
    if not await get_content(kind):
        await call.answer("❗ Avval «Yangi yuklash» orqali qo'shing.", show_alert=True)
        return
    await state.clear()
    if what == "crf":
        await state.set_state(ContentFlow.file)
        await state.update_data(kind=kind, mode="file")
        text = f"{CONTENT[kind]['ask']}\n\nEski fayl almashtiriladi, matn o'zgarmaydi."
    else:
        await state.set_state(ContentFlow.text)
        await state.update_data(kind=kind, mode="text")
        text = (
            "📝 Yangi matnni yuboring. Eski matn almashtiriladi, fayl o'zgarmaydi.\n\n"
            "Matnni butunlay olib tashlash uchun <code>-</code> yuboring."
        )
    await safe_edit(call.message, text, content_cancel_kb(kind))
    await call.answer()


# --- Fayl va matn qabul qilish ---

@admin_router.message(ContentFlow.file)
async def c_file(message: Message, state: FSMContext, bot: Bot):
    if message.text and message.text.startswith("/"):
        raise SkipHandler  # /start va boshqa buyruqlar o'z yo'liga o'tsin
    data = await state.get_data()
    kind, mode = data["kind"], data["mode"]
    f = extract_file(kind, message)
    if not f:
        hint = "APK faylni fayl (document) sifatida" if kind == "apk" else "videoni"
        await message.answer(f"❗ Iltimos, {hint} yuboring.", reply_markup=content_cancel_kb(kind))
        return
    file_id, ftype = f

    if mode == "file":
        await content.update_one(
            {"_id": kind},
            {"$set": {"file_id": file_id, "ftype": ftype, "updated": datetime.utcnow()}},
        )
        await finish_content(bot, message.chat.id, state, kind, "✅ Fayl almashtirildi!")
        return

    await state.update_data(file_id=file_id, ftype=ftype)
    await state.set_state(ContentFlow.text)
    await message.answer(
        "📝 <b>2-qadam:</b> Endi fayl tagida chiqadigan matnni yuboring (ko'pi bilan 1000 belgi).\n\n"
        "Matn kerak bo'lmasa <code>-</code> yuboring.",
        reply_markup=content_cancel_kb(kind),
    )


@admin_router.message(ContentFlow.text)
async def c_text(message: Message, state: FSMContext, bot: Bot):
    if message.text and message.text.startswith("/"):
        raise SkipHandler
    data = await state.get_data()
    kind, mode = data["kind"], data["mode"]
    if not message.text:
        await message.answer("❗ Iltimos, matn yuboring.", reply_markup=content_cancel_kb(kind))
        return
    if len(message.text) > 1000:
        await message.answer(
            f"❗ Matn juda uzun ({len(message.text)} belgi). 1000 belgidan oshmasin.",
            reply_markup=content_cancel_kb(kind),
        )
        return
    text = "" if message.text.strip() == "-" else message.html_text

    if mode == "text":
        await content.update_one(
            {"_id": kind}, {"$set": {"text": text, "updated": datetime.utcnow()}}
        )
        await finish_content(bot, message.chat.id, state, kind, "✅ Matn yangilandi!")
        return

    await content.update_one(
        {"_id": kind},
        {"$set": {
            "file_id": data["file_id"],
            "ftype": data["ftype"],
            "text": text,
            "updated": datetime.utcnow(),
            "by": message.from_user.id,
        }},
        upsert=True,
    )
    await finish_content(bot, message.chat.id, state, kind, "✅ Saqlandi!")


# --- Ko'rish va o'chirish ---

@admin_router.callback_query(F.data.startswith("cv:"))
async def c_view(call: CallbackQuery, bot: Bot):
    kind = call.data.split(":", 1)[1]
    c = await get_content(kind) if kind in CONTENT else None
    if not c:
        await call.answer("❗ Hozircha hech narsa yuklanmagan.", show_alert=True)
        return
    await call.answer()
    await send_content(bot, call.message.chat.id, c)


@admin_router.callback_query(F.data.startswith("cd:"))
async def c_del_ask(call: CallbackQuery):
    kind = call.data.split(":", 1)[1]
    if kind not in CONTENT or not await get_content(kind):
        await call.answer("❗ O'chirish uchun hech narsa yo'q.", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.row(btn("✅ Ha, o'chirish", "success", callback_data=f"cdy:{kind}"))
    kb.row(btn("❌ Yo'q", "danger", callback_data=f"cm:{kind}"))
    await safe_edit(
        call.message,
        f"❓ {CONTENT[kind]['name']}ni o'chiramizmi? Foydalanuvchilarga ko'rinmay qoladi.",
        kb.as_markup(),
    )
    await call.answer()


@admin_router.callback_query(F.data.startswith("cdy:"))
async def c_del_yes(call: CallbackQuery):
    kind = call.data.split(":", 1)[1]
    if kind not in CONTENT:
        await call.answer()
        return
    await content.delete_one({"_id": kind})
    await safe_edit(
        call.message,
        "🗑 O'chirildi!\n\n" + content_menu_text(kind, None),
        content_menu_kb(kind),
    )
    await call.answer()


# --- Oddiy foydalanuvchilar uchun: pastdagi alohida panel (rangli tugmalar) ---

BTN_APK = "📲 Delta APK"
BTN_VIDEO = "🎬 Chit o'rnatish"
BTN_SCRIPT = "📢 Script kanali"
BTN_SAVDO = "🛒 Akkaunt savdo"
BTN_ROBUX = "💎 Robux olish"
BTN_ACC = "📦 Akkaunt e'lon berish"
BTN_ADMIN = "⚙️ Admin panel"

# «Robux olish» bosilganda chiqadigan matn (o'zingiznikiga almashtiring)
ROBUX_TEXT = "💎 Robux olish bo'limi tez orada ishga tushadi."


def bottom_panel(is_admin: bool = False):
    """Chat pastidagi doimiy rangli panel."""
    rows = [
        [KeyboardButton(text=BTN_APK, style="primary"),      # ko'k
         KeyboardButton(text=BTN_VIDEO, style="success")],   # yashil
        [KeyboardButton(text=BTN_SCRIPT, style="danger"),    # qizil
         KeyboardButton(text=BTN_SAVDO, style="primary")],   # ko'k
        [KeyboardButton(text=BTN_ROBUX, style="success"),    # yashil
         KeyboardButton(text=BTN_ACC, style="danger")],      # qizil
    ]
    if is_admin:
        rows.append([KeyboardButton(text=BTN_ADMIN, style="primary")])  # eng pastda, yakka
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
    )


menu_router = Router()


@menu_router.message(F.text == BTN_ROBUX)
async def show_robux(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(ROBUX_TEXT)


@menu_router.message(F.text == BTN_ADMIN, F.from_user.id.in_(ADMIN_IDS))
async def open_admin(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("⚙️ Admin panel:", reply_markup=admin_menu())


@menu_router.message(F.text == BTN_ACC)
async def open_acc(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    if not await is_subscribed(bot, message.from_user.id):
        await message.answer(
            "⚠️ E'lon berish uchun avval quyidagi kanallarga obuna bo'ling, "
            "so'ng «Tekshirish» tugmasini bosing.",
            reply_markup=sub_kb("chk_acc"),
        )
        return
    # begin_acc xabar yubora olishi uchun bot xabari kerak
    msg = await message.answer("⏳")
    await begin_acc(SimpleNamespace(message=msg, from_user=message.from_user), state)


@menu_router.message(F.text.in_({BTN_SCRIPT, BTN_SAVDO}))
async def show_channel(message: Message, state: FSMContext):
    await state.clear()
    channel = CHANNEL if message.text == BTN_SCRIPT else ACC_CHANNEL
    kb = InlineKeyboardBuilder()
    kb.row(btn(message.text, "primary", url=f"https://t.me/{channel.lstrip('@')}"))
    await message.answer("👇 Kanalga o'tish uchun bosing:", reply_markup=kb.as_markup())


@menu_router.message(F.text.in_({BTN_APK, BTN_VIDEO}))
async def show_content(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    kind = "apk" if message.text == BTN_APK else "video"
    c = await get_content(kind)
    if not c:
        await message.answer("📭 Hozircha bu bo'limga hech narsa qo'shilmagan.")
        return
    try:
        await send_content(bot, message.chat.id, c)
    except Exception as e:
        logging.error(f"Kontentni yuborishda xato: {e}")
        await message.answer("❌ Yuborib bo'lmadi. Birozdan keyin qayta urinib ko'ring.")


# ---------------- Akkaunt e'lon berish ----------------

acc_router = Router()
photo_locks: dict = {}

GAMES_PROMPT = (
    "🎮 <b>2-qadam:</b> Qaysi o'yin uchun akkaunt?\n\n"
    "Bittasini, bir nechtasini yoki hammasini tanlashingiz mumkin. "
    "Tanlab bo'lgach «✅ Yuborish» tugmasini bosing."
)
INFO_PROMPT = (
    "📝 <b>3-qadam:</b> Akkaunt haqida ma'lumot yozing.\n\n"
    "Level, meva/itemlar, gamepass, qo'shimcha narsalar va h.k. (ko'pi bilan 500 belgi).\n\n"
    "Masalan: <i>Level 2450, Dragon, Leopard, God Human, 2 ta gamepass</i>"
)
PRICE_PROMPT = (
    "💰 <b>4-qadam:</b> Akkaunt narxini yozing.\n\n"
    "Masalan: <i>150 000 so'm</i> yoki <i>12$</i>"
)


def get_lock(uid: int) -> asyncio.Lock:
    return photo_locks.setdefault(uid, asyncio.Lock())


async def safe_edit(msg: Message, text: str, kb=None):
    try:
        await msg.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        try:
            await msg.delete()
        except Exception:
            pass
        await msg.answer(text, reply_markup=kb)


async def acc_limit(uid: int):
    """(ruxsat bormi, keyingi e'lon vaqti). Adminlarga limit yo'q."""
    if uid in ADMIN_IDS:
        return True, None
    since = datetime.utcnow() - timedelta(days=7)
    docs = await acc_posts.find(
        {"uid": uid, "created": {"$gte": since}}
    ).sort("created", 1).to_list(None)
    if len(docs) < WEEKLY_LIMIT:
        return True, None
    return False, docs[len(docs) - WEEKLY_LIMIT]["created"] + timedelta(days=7)


def acc_caption(d: dict) -> str:
    games = " • ".join(GAMES[k] for k in GAMES if k in d["games"])
    if d.get("seller_username"):
        seller = f"@{d['seller_username']}"
    else:
        seller = f'<a href="tg://user?id={d["seller_id"]}">{html.escape(d["seller_name"][:40], quote=False)}</a>'
    return (
        "🔥 <b>AKKAUNT SOTILADI</b> 🔥\n\n"
        f"🎮 <b>O'yin:</b> {games}\n\n"
        f"📋 <b>Ma'lumot:</b>\n{html.escape(d['info'], quote=False)}\n\n"
        f"💰 <b>Narxi:</b> {html.escape(d['price'], quote=False)}\n\n"
        f"👤 <b>Sotuvchi:</b> {seller}\n\n"
        "⚠️ <b>DIQQAT!</b> Adminsiz savdo qilmang! "
        "Aldanib qolsangiz, admin aybdor emas. 🙏\n"
        f"👮 <b>Admin:</b> @{ADMIN_CONTACT}"
    )


async def send_acc_post(bot: Bot, chat_id, d: dict) -> int:
    """E'lonni yuboradi va birinchi xabar ID'sini qaytaradi."""
    caption = acc_caption(d)
    photos = d["photos"]
    if len(photos) == 1:
        m = await bot.send_photo(chat_id, photos[0], caption=caption, parse_mode="HTML")
        return m.message_id
    media = [
        InputMediaPhoto(
            media=fid,
            caption=caption if i == 0 else None,
            parse_mode="HTML" if i == 0 else None,
        )
        for i, fid in enumerate(photos)
    ]
    msgs = await bot.send_media_group(chat_id, media)
    return msgs[0].message_id


async def show_preview(bot: Bot, chat_id: int, state: FSMContext):
    data = await state.get_data()
    await state.update_data(editing=False)
    await state.set_state(AccPost.confirm)
    await send_acc_post(bot, chat_id, data)
    await bot.send_message(
        chat_id,
        "👆 E'loningiz kanalda shunday ko'rinadi.\n\n"
        "Hammasi to'g'rimi? «Joylash» yoki «Tahrirlash» ni bosing.",
        reply_markup=acc_confirm_kb(),
    )


async def begin_acc(call: CallbackQuery, state: FSMContext):
    u = call.from_user
    ok, nxt = await acc_limit(u.id)
    if not ok:
        await safe_edit(
            call.message,
            f"⛔ Haftalik limit tugadi.\n\nHar haftada {WEEKLY_LIMIT} tadan ortiq e'lon "
            f"berib bo'lmaydi.\n⏰ Keyingi e'lonni <b>{fmt_time(nxt)}</b> dan keyin "
            "(Toshkent vaqti) bera olasiz.",
            acc_home_kb(),
        )
        return
    await state.clear()
    await state.set_state(AccPost.photos)
    await state.update_data(
        photos=[], pmids=[], games=[], editing=False, replace=False, status_id=None,
        seller_id=u.id, seller_name=u.full_name, seller_username=u.username,
    )
    note = ""
    if not u.username:
        note = (
            "\n\n⚠️ Sizda username yo'q. Xaridorlar sizga yozishi oson bo'lishi uchun "
            "Telegram sozlamalaridan username qo'yishni tavsiya qilamiz."
        )
    await safe_edit(
        call.message,
        "📸 <b>1-qadam:</b> Akkaunt rasmlarini yuboring.\n\n"
        "Kamida 1 ta, ko'pi bilan 5 ta rasm. Albom qilib yoki birma-bir yuborishingiz mumkin. "
        "Hammasini yuborgach «✅ Yuborish» tugmasini bosing." + note,
        back_kb(),
    )


@acc_router.callback_query(F.data == "acc_start")
async def acc_start(call: CallbackQuery, state: FSMContext, bot: Bot):
    if not await is_subscribed(bot, call.from_user.id):
        await safe_edit(
            call.message,
            "⚠️ E'lon berish uchun avval quyidagi kanallarga obuna bo'ling, "
            "so'ng «Tekshirish» tugmasini bosing.",
            sub_kb("chk_acc"),
        )
        await call.answer()
        return
    await begin_acc(call, state)
    await call.answer()


@acc_router.callback_query(F.data == "chk_acc")
async def chk_acc(call: CallbackQuery, state: FSMContext, bot: Bot):
    if not await is_subscribed(bot, call.from_user.id):
        await call.answer("❌ Siz hali barcha kanallarga obuna bo'lmadingiz!", show_alert=True)
        return
    await begin_acc(call, state)
    await call.answer()


@acc_router.callback_query(F.data.in_({"acc_cancel", "acc_home"}))
async def acc_cancel(call: CallbackQuery, state: FSMContext):
    cancelled = call.data == "acc_cancel"
    await state.clear()
    try:
        await call.message.delete()
    except Exception:
        pass
    await call.message.answer(
        "❌ Bekor qilindi." if cancelled else "Bosh menyu:",
        reply_markup=bottom_panel(call.from_user.id in ADMIN_IDS),
    )
    await call.answer()


# --- 1-qadam: rasmlar ---

def photos_text(n: int) -> str:
    if n >= 5:
        return "📸 Qabul qilindi: <b>5/5</b> (maksimum)\n\nRasm limiti to'ldi. «✅ Yuborish» ni bosing."
    return (
        f"📸 Qabul qilindi: <b>{n}/5</b>\n\n"
        "Yana rasm yuborishingiz mumkin yoki «✅ Yuborish» tugmasini bosing."
    )


@acc_router.message(AccPost.photos, F.photo)
async def acc_photo(message: Message, state: FSMContext, bot: Bot):
    async with get_lock(message.from_user.id):
        data = await state.get_data()
        photos = list(data.get("photos", []))
        mids = list(data.get("pmids", []))
        if data.get("replace"):
            photos, mids = [], []
        if len(photos) >= 5:
            return
        photos.append(message.photo[-1].file_id)
        mids.append(message.message_id)
        # albomdagi rasmlar tartibi buzilmasligi uchun xabar ID bo'yicha saralaymiz
        pairs = sorted(zip(mids, photos))
        mids = [m for m, _ in pairs]
        photos = [p for _, p in pairs]
        old = data.get("status_id")
        if old:
            try:
                await bot.delete_message(message.chat.id, old)
            except Exception:
                pass
        sent = await message.answer(
            photos_text(len(photos)), reply_markup=photos_kb(bool(data.get("editing")))
        )
        await state.update_data(photos=photos, pmids=mids, status_id=sent.message_id, replace=False)


@acc_router.message(AccPost.photos)
async def acc_bad_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    await message.answer(
        "❗ Iltimos, rasm yuboring (fayl emas, oddiy rasm sifatida).",
        reply_markup=back_kb(bool(data.get("editing"))),
    )


@acc_router.callback_query(AccPost.photos, F.data == "ap_clear")
async def ap_clear(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.update_data(photos=[], pmids=[], status_id=None, replace=False)
    await safe_edit(
        call.message,
        "🗑 Rasmlar tozalandi. Rasmlarni qaytadan yuboring (1–5 ta).",
        back_kb(bool(data.get("editing"))),
    )
    await call.answer()


@acc_router.callback_query(AccPost.photos, F.data == "ap_done")
async def ap_done(call: CallbackQuery, state: FSMContext, bot: Bot):
    async with get_lock(call.from_user.id):
        data = await state.get_data()
    if not data.get("photos") or data.get("replace"):
        await call.answer("❗ Avval kamida 1 ta rasm yuboring.", show_alert=True)
        return
    if data.get("editing"):
        try:
            await call.message.delete()
        except Exception:
            pass
        await show_preview(bot, call.message.chat.id, state)
    else:
        await state.set_state(AccPost.games)
        await safe_edit(call.message, GAMES_PROMPT, games_kb(data.get("games", [])))
    await call.answer()


# --- 2-qadam: o'yin ---

@acc_router.callback_query(AccPost.games, F.data.startswith("ag:"))
async def ag_toggle(call: CallbackQuery, state: FSMContext):
    key = call.data.split(":", 1)[1]
    if key not in GAMES:
        await call.answer()
        return
    data = await state.get_data()
    sel = list(data.get("games", []))
    if key in sel:
        sel.remove(key)
    else:
        sel.append(key)
    await state.update_data(games=sel)
    await call.message.edit_reply_markup(reply_markup=games_kb(sel, bool(data.get("editing"))))
    await call.answer()


@acc_router.callback_query(AccPost.games, F.data == "ag_all")
async def ag_all(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    sel = [] if len(data.get("games", [])) == len(GAMES) else list(GAMES)
    await state.update_data(games=sel)
    await call.message.edit_reply_markup(reply_markup=games_kb(sel, bool(data.get("editing"))))
    await call.answer()


@acc_router.callback_query(AccPost.games, F.data == "ag_done")
async def ag_done(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    if not data.get("games"):
        await call.answer("❗ Kamida bitta o'yinni tanlang.", show_alert=True)
        return
    if data.get("editing"):
        try:
            await call.message.delete()
        except Exception:
            pass
        await show_preview(bot, call.message.chat.id, state)
    else:
        await state.set_state(AccPost.info)
        await safe_edit(call.message, INFO_PROMPT, back_kb())
    await call.answer()


# --- 3-qadam: ma'lumot ---

@acc_router.message(AccPost.info, F.text, ~F.text.startswith("/"))
async def acc_info(message: Message, state: FSMContext, bot: Bot):
    t = message.text.strip()
    if len(t) < 3:
        await message.answer("❗ Ma'lumot juda qisqa. Batafsilroq yozing.")
        return
    if len(t) > 500:
        await message.answer(f"❗ Matn juda uzun ({len(t)} belgi). 500 belgidan oshmasin, qisqartiring.")
        return
    await state.update_data(info=t)
    data = await state.get_data()
    if data.get("editing"):
        await show_preview(bot, message.chat.id, state)
    else:
        await state.set_state(AccPost.price)
        await message.answer(PRICE_PROMPT, reply_markup=back_kb())


@acc_router.message(AccPost.info)
async def acc_info_bad(message: Message, state: FSMContext):
    data = await state.get_data()
    await message.answer("❗ Iltimos, matn yuboring.", reply_markup=back_kb(bool(data.get("editing"))))


# --- 4-qadam: narx ---

@acc_router.message(AccPost.price, F.text, ~F.text.startswith("/"))
async def acc_price(message: Message, state: FSMContext, bot: Bot):
    t = message.text.strip()
    if len(t) > 50:
        await message.answer("❗ Narx juda uzun. 50 belgidan oshmasin.")
        return
    await state.update_data(price=t)
    await show_preview(bot, message.chat.id, state)


@acc_router.message(AccPost.price)
async def acc_price_bad(message: Message, state: FSMContext):
    data = await state.get_data()
    await message.answer("❗ Iltimos, narxni matn bilan yuboring.", reply_markup=back_kb(bool(data.get("editing"))))


# --- Tahrirlash ---

@acc_router.callback_query(AccPost.confirm, F.data == "acc_edit")
async def acc_edit(call: CallbackQuery):
    await call.message.edit_reply_markup(reply_markup=acc_edit_kb())
    await call.answer()


@acc_router.callback_query(AccPost.confirm, F.data.startswith("ae:"))
async def ae_choose(call: CallbackQuery, state: FSMContext):
    what = call.data.split(":", 1)[1]
    data = await state.get_data()
    if what == "back":
        await call.message.edit_reply_markup(reply_markup=acc_confirm_kb())
    elif what == "photos":
        await state.update_data(editing=True, replace=True, status_id=None)
        await state.set_state(AccPost.photos)
        await safe_edit(
            call.message,
            "🖼 Yangi rasmlarni yuboring (1–5 ta). Eski rasmlar yangilari bilan almashtiriladi.",
            back_kb(True),
        )
    elif what == "games":
        await state.update_data(editing=True)
        await state.set_state(AccPost.games)
        await safe_edit(call.message, GAMES_PROMPT, games_kb(data.get("games", []), True))
    elif what == "info":
        await state.update_data(editing=True)
        await state.set_state(AccPost.info)
        await safe_edit(call.message, INFO_PROMPT, back_kb(True))
    elif what == "price":
        await state.update_data(editing=True)
        await state.set_state(AccPost.price)
        await safe_edit(call.message, PRICE_PROMPT, back_kb(True))
    await call.answer()


@acc_router.callback_query(F.data == "ae_back")
async def ae_back(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    if not (data.get("photos") and data.get("price") and data.get("info") and data.get("games")):
        await call.answer("⌛ Sessiya tugagan. /start bosib qaytadan boshlang.", show_alert=True)
        return
    try:
        await call.message.delete()
    except Exception:
        pass
    await show_preview(bot, call.message.chat.id, state)
    await call.answer()


# --- Joylash ---

@acc_router.callback_query(AccPost.confirm, F.data == "acc_publish")
async def acc_publish(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    uid = call.from_user.id

    ok, nxt = await acc_limit(uid)
    if not ok:
        await state.clear()
        await safe_edit(
            call.message,
            f"⛔ Haftalik limit tugadi. Keyingi e'lon: <b>{fmt_time(nxt)}</b> (Toshkent vaqti).",
            acc_home_kb(),
        )
        await call.answer()
        return

    await state.clear()  # ikki marta bosilib ketmasligi uchun
    try:
        first_id = await send_acc_post(bot, ACC_CHANNEL, data)
    except Exception as e:
        logging.error(f"Akkaunt e'lonini joylashda xato: {e}")
        await state.set_state(AccPost.confirm)
        await state.set_data(data)
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    admin_id,
                    f"⚠️ Akkaunt e'lonini kanalga joylab bo'lmadi: {html.escape(str(e))}\n"
                    f"Bot {ACC_CHANNEL} kanalida ADMIN ekanligini tekshiring.",
                )
            except Exception:
                pass
        await call.message.answer(
            "❌ E'lonni joylab bo'lmadi. Birozdan keyin qayta urinib ko'ring "
            "yoki admin bilan bog'laning."
        )
        await call.answer()
        return

    await acc_posts.insert_one({
        "uid": uid,
        "created": datetime.utcnow(),
        "channel_msg_id": first_id,
        "games": data["games"],
        "price": data["price"],
    })
    link = f"https://t.me/{ACC_CHANNEL.lstrip('@')}/{first_id}"

    if uid in ADMIN_IDS:
        left_text = ""
    else:
        since = datetime.utcnow() - timedelta(days=7)
        used = await acc_posts.count_documents({"uid": uid, "created": {"$gte": since}})
        left_text = f"\n\n📊 Shu hafta qolgan e'lonlar: <b>{max(WEEKLY_LIMIT - used, 0)}</b>"

    await safe_edit(
        call.message,
        "✅ <b>E'loningiz kanalga joylandi!</b>" + left_text,
        acc_home_kb(link),
    )
    await call.answer()

    # Adminlarga xabar
    who = f"@{call.from_user.username}" if call.from_user.username else html.escape(call.from_user.full_name)
    for admin_id in ADMIN_IDS:
        if admin_id == uid:
            continue
        try:
            await bot.send_message(admin_id, f"📦 Yangi akkaunt e'loni: {who}\n{link}")
        except Exception:
            pass


# Sessiya tugab qolgan (bot qayta ishga tushgan) holatlar uchun
@acc_router.callback_query(F.data.startswith(("ap_", "ag:", "ag_", "ae:", "ae_", "acc_")))
async def acc_stale(call: CallbackQuery):
    await call.answer("⌛ Sessiya tugagan. /start bosib qaytadan boshlang.", show_alert=True)


# ---------------- Bot admin qilingan kanallarni eslab qolish ----------------

chat_router = Router()


@chat_router.my_chat_member()
async def bot_status_changed(event: ChatMemberUpdated):
    chat = event.chat
    if chat.type != "channel":
        return
    m = event.new_chat_member
    if m.status == "administrator" and m.can_post_messages:
        await channels.update_one(
            {"_id": chat.id},
            {"$set": {"title": chat.title, "username": chat.username}},
            upsert=True,
        )
    else:
        await channels.delete_one({"_id": chat.id})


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
    dp.include_router(menu_router)
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(acc_router)
    dp.include_router(chat_router)

    # Bir odam bir konkursda faqat bir marta qatnashishi uchun
    await participants.create_index([("gid", 1), ("uid", 1)], unique=True)
    await acc_posts.create_index([("uid", 1), ("created", -1)])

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
