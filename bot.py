import os
import asyncio
import logging
from datetime import datetime

from aiohttp import web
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
ADMIN_IDS = {8956093904} | {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}

mongo = AsyncIOMotorClient(MONGO_URI)
db = mongo["botdb"]
users = db["users"]
posts = db["posts"]

# ---------------- Tugmalar (ranglar: primary=ko'k, success=yashil, danger=qizil) ----------------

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


def sub_kb(post_id: str):
    kb = InlineKeyboardBuilder()
    kb.row(btn("📢 Kanalga obuna bo'lish", "primary", url=f"https://t.me/{CHANNEL.lstrip('@')}"))
    kb.row(btn("✅ Tekshirish", "success", callback_data=f"check:{post_id}"))
    return kb.as_markup()


# ---------------- Holatlar ----------------

class NewPost(StatesGroup):
    photo = State()
    text = State()
    secret = State()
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
    await call.message.edit_text(
        f"📊 Statistika\n\n👥 Foydalanuvchilar: {total_users}\n📝 Postlar: {total_posts}",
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


async def main():
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin_router)
    dp.include_router(user_router)

    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
