import asyncio
import os
import logging
import json
import threading
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
from aiogram.filters import Command
from playwright.async_api import async_playwright
import html

from main import (
    main_spam_job,
    TelegramLogger, load_users_and_twitters, run_for_account, save_remaining_users,
    get_main_keyboard,
    list_accounts, set_account_field, delete_account,
    import_user_lines_from_file, get_user_lines, get_user_lines_count
)

# --- Background сервисы ---
def start_tg_parser():
    import tg_parser
    threading.Thread(target=tg_parser.start_tg_parser, daemon=True).start()

def start_tg2discord_outbox_reader():
    import discord_responder

    def reader_loop():
        import time
        OUTBOX_FILE = "tg2discord_outbox.jsonl"
        while True:
            if os.path.exists(OUTBOX_FILE):
                with open(OUTBOX_FILE, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                if lines:
                    open(OUTBOX_FILE, "w").close()
                for line in lines:
                    try:
                        entry = json.loads(line)
                        ollama_msg = entry["discord_msg"]
                        loop = asyncio.get_event_loop()
                        asyncio.run_coroutine_threadsafe(
                            discord_responder.send_to_discord_from_tg(ollama_msg),
                            loop
                        )
                    except Exception as e:
                        print(f"TG2Discord read error: {e}")
            time.sleep(5)
    threading.Thread(target=reader_loop, daemon=True).start()

def run_background_services():
    start_tg_parser()
    start_tg2discord_outbox_reader()

# --- Глобальные объекты ---
API_TOKEN = "7743891859:AAGnxfyKO5hYxUJVpBYf6qGtNqqoRsegDgE"
bot = Bot(token=API_TOKEN)
dp = Dispatcher()
tglogger = TelegramLogger(bot)
spammer_task = None
spammer_should_stop = asyncio.Event()
user_states = {}
discord_responders = {}
playwright = None

PROMPT_STATE = {}

# --- Универсальные утилиты аккаунтов ---
def get_account_field(acc_name, field, acc_type="discord"):
    acc_dir = os.path.join("accounts", acc_type, acc_name)
    fpath = os.path.join(acc_dir, f"{field}.txt")
    if os.path.exists(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""

def get_discord_username(acc_dir):
    username_file = os.path.join(acc_dir, "discord_username.txt")
    if os.path.exists(username_file):
        with open(username_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    login_file = os.path.join(acc_dir, "login.txt")
    if os.path.exists(login_file):
        with open(login_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    return "Unknown"

def get_account(acc_name, acc_type="discord"):
    acc_dir = os.path.join("accounts", acc_type, acc_name)
    if not os.path.isdir(acc_dir):
        return None
    acc_data = {"name": acc_name}
    for field in ("login.txt", "password.txt", "proxy.txt", "server_id.txt", "channel_id.txt"):
        fpath = os.path.join(acc_dir, field)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                acc_data[field.replace(".txt", "")] = f.read().strip()
        else:
            acc_data[field.replace(".txt", "")] = ""
    cookies_file = os.path.join(acc_dir, f"cookies_{acc_type}.json")
    if os.path.exists(cookies_file):
        with open(cookies_file, "r", encoding="utf-8") as f:
            acc_data["cookies"] = f.read()
    else:
        acc_data["cookies"] = ""
    return acc_data

def get_account_prompt(acc):
    acc_dir = os.path.join("accounts", "discord", acc)
    prompt_file = os.path.join(acc_dir, "prompt.txt")
    if os.path.exists(prompt_file):
        with open(prompt_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""

def save_account_prompt(acc, prompt):
    acc_dir = os.path.join("accounts", "discord", acc)
    os.makedirs(acc_dir, exist_ok=True)
    prompt_file = os.path.join(acc_dir, "prompt.txt")
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(prompt.strip())

# --- Клавиатуры ---
def get_main_keyboard():
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="▶️ Discord responder"), KeyboardButton(text="⏹ Остановить Discord responder")],
            [KeyboardButton(text="▶️ Twitter spam"), KeyboardButton(text="⏹ Остановить Twitter spam")],
            [KeyboardButton(text="👤 Аккаунты Discord"), KeyboardButton(text="🐦 Аккаунты Twitter")],
            [KeyboardButton(text="📄 Строки")]
        ],
        resize_keyboard=True
    )
    return kb

def get_discord_accounts_keyboard():
    accounts = list_accounts(acc_type="discord")
    rows = []
    for acc in accounts:
        rows.append([KeyboardButton(text=f"Discord: {acc['name']}")])
    rows.append([KeyboardButton(text="➕ Добавить Discord аккаунт")])
    rows.append([KeyboardButton(text="⬅️ Назад")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def get_twitter_accounts_keyboard():
    accounts = list_accounts(acc_type="twitter")
    rows = []
    for acc in accounts:
        rows.append([KeyboardButton(text=f"Twitter: {acc['name']}")])
    rows.append([KeyboardButton(text="➕ Добавить Twitter аккаунт")])
    rows.append([KeyboardButton(text="⬅️ Назад")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def get_account_main_keyboard(acc_type):
    if acc_type == "discord":
        return ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="📝 Добавить промт")],
                [KeyboardButton(text="⚙️ Настройки Discord")],
                [KeyboardButton(text="🔑 Ручной вход Discord (cookie)")],
                [KeyboardButton(text="⬅️ Назад к Discord аккаунтам")],
            ],
            resize_keyboard=True
        )
    else:
        return ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="⚙️ Настройки Twitter")],
                [KeyboardButton(text="🔑 Ручной вход Twitter (cookie)")],
                [KeyboardButton(text="⬅️ Назад к Twitter аккаунтам")],
            ],
            resize_keyboard=True
        )

def get_discord_settings_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✏️ Сменить прокси Discord")],
            [KeyboardButton(text="⚙️ Сменить сервер Discord"), KeyboardButton(text="⚙️ Сменить канал Discord")],
            [KeyboardButton(text="✏️ Сменить логин Discord"), KeyboardButton(text="✏️ Сменить пароль Discord")],
            [KeyboardButton(text="❌ Удалить аккаунт Discord")],
            [KeyboardButton(text="⬅️ Назад к Discord аккаунтам")],
        ],
        resize_keyboard=True
    )

def get_twitter_settings_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✏️ Сменить логин Twitter")],
            [KeyboardButton(text="✏️ Сменить пароль Twitter")],
            [KeyboardButton(text="✏️ Сменить прокси Twitter")],
            [KeyboardButton(text="❌ Удалить аккаунт Twitter")],
            [KeyboardButton(text="⬅️ Назад к Twitter аккаунтам")],
        ],
        resize_keyboard=True
    )

def get_stroki_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Загрузить строки")],
            [KeyboardButton(text="⬅️ Назад")]
        ],
        resize_keyboard=True
    )

# --- Главное меню и строки ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_states[message.from_user.id] = {"step": "main_menu"}
    await message.answer("👋 Выберите действие:", reply_markup=get_main_keyboard())

@dp.message(F.text == "📄 Строки")
async def menu_stroki(message: types.Message):
    user_states[message.from_user.id] = {"step": "stroki_menu"}
    await message.answer(f"Осталось строк: {get_user_lines_count()}", reply_markup=get_stroki_keyboard())

@dp.message(F.text == "Загрузить строки")
async def ask_for_stroki_file(message: types.Message):
    await message.answer("Пришли txt-файл со строками.")

@dp.message(lambda m: m.document and m.document.file_name.lower().endswith(".txt"))
async def stroki_file(message: types.Message, bot: Bot = bot):
    file = await bot.get_file(message.document.file_id)
    file_path = f"temp_{message.from_user.id}_stroki.txt"
    await bot.download_file(file.file_path, file_path)
    try:
        import_user_lines_from_file(file_path)
        await message.answer(f"✅ Файл загружен! Строк: {get_user_lines_count()}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        if os.path.exists(file_path): os.remove(file_path)
    await menu_stroki(message)

@dp.message(F.text == "⬅️ Назад")
async def back_to_main(message: types.Message):
    user_states[message.from_user.id] = {"step": "main_menu"}
    await message.answer("Главное меню:", reply_markup=get_main_keyboard())

# --- Discord аккаунты ---
@dp.message(F.text == "👤 Аккаунты Discord")
async def menu_discord_accounts(message: types.Message):
    user_states[message.from_user.id] = {"step": "discord_accounts_menu"}
    accs = list_accounts(acc_type="discord")
    if not accs:
        await message.answer("Аккаунтов Discord нет.", reply_markup=get_discord_accounts_keyboard())
    else:
        await message.answer("Список Discord аккаунтов:", reply_markup=get_discord_accounts_keyboard())

@dp.message(F.text == "➕ Добавить Discord аккаунт")
async def add_discord_acc_start(message: types.Message):
    user_states[message.from_user.id] = {"step": "discord_proxy"}
    await message.answer("Введите прокси (ip:port:login:password):")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_proxy")
async def add_discord_acc_proxy(message: types.Message):
    user_states[message.from_user.id]["proxy"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "discord_login"
    await message.answer("Введите логин Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_login")
async def add_discord_acc_login(message: types.Message):
    user_states[message.from_user.id]["login"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "discord_password"
    await message.answer("Введите пароль Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_password")
async def add_discord_acc_password(message: types.Message):
    state = user_states[message.from_user.id]
    login, password, proxy = state["login"], message.text.strip(), state["proxy"]
    acc_id = login.replace("@", "_").replace(".", "_")
    acc_dir = os.path.join("accounts", "discord", acc_id)
    os.makedirs(acc_dir, exist_ok=True)
    with open(os.path.join(acc_dir, "proxy.txt"), "w", encoding="utf-8") as f: f.write(proxy)
    with open(os.path.join(acc_dir, "login.txt"), "w", encoding="utf-8") as f: f.write(login)
    with open(os.path.join(acc_dir, "password.txt"), "w", encoding="utf-8") as f: f.write(password)
    await message.answer("Введите ID сервера Discord (server_id), куда бот будет заходить и писать:")
    user_states[message.from_user.id]["step"] = "discord_server_id"
    user_states[message.from_user.id]["acc_id"] = acc_id

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_server_id")
async def add_discord_acc_server_id(message: types.Message):
    acc_id = user_states[message.from_user.id]["acc_id"]
    acc_dir = os.path.join("accounts", "discord", acc_id)
    server_id = message.text.strip()
    with open(os.path.join(acc_dir, "server_id.txt"), "w", encoding="utf-8") as f:
        f.write(server_id)
    await message.answer("Теперь введите ID канала Discord (channel_id), куда бот будет писать:")
    user_states[message.from_user.id]["step"] = "discord_channel_id"

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_channel_id")
async def add_discord_acc_channel_id(message: types.Message):
    acc_id = user_states[message.from_user.id]["acc_id"]
    acc_dir = os.path.join("accounts", "discord", acc_id)
    channel_id = message.text.strip()
    with open(os.path.join(acc_dir, "channel_id.txt"), "w", encoding="utf-8") as f:
        f.write(channel_id)
    await message.answer("Discord аккаунт добавлен полностью!")
    user_states.pop(message.from_user.id, None)
    await menu_discord_accounts(message)

@dp.message(lambda m: m.text is not None and m.text.startswith("Discord: "))
async def open_discord_account_settings(message: types.Message):
    acc_name = message.text.replace("Discord: ", "")
    user_states[message.from_user.id] = {"step": "discord_account_main_menu", "acc": acc_name}
    acc = get_account(acc_name, acc_type="discord")
    if not acc:
        await message.answer("❌ Не удалось найти аккаунт.")
        return
    text = (
        f"<b>Discord аккаунт:</b> {acc['name']}\n"
        f"<b>Логин:</b> {acc.get('login', '')}\n"
        f"<b>Прокси:</b> {acc.get('proxy', '')}\n"
        f"<b>Server ID:</b> {acc.get('server_id', '')}\n"
        f"<b>Channel ID:</b> {acc.get('channel_id', '')}"
    )
    await message.answer(text, reply_markup=get_account_main_keyboard("discord"), parse_mode="HTML")

# --- Добавление индивидуального промта для Discord аккаунта ---
@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_account_main_menu" and m.text == "📝 Добавить промт")
async def add_prompt_start(message: types.Message):
    acc_name = user_states[message.from_user.id]["acc"]
    PROMPT_STATE[message.from_user.id] = acc_name
    await message.answer(f"Напишите промт для аккаунта <b>{acc_name}</b> в следующем сообщении. Старый промт будет перезаписан.", parse_mode="HTML")

@dp.message(lambda m: PROMPT_STATE.get(m.from_user.id))
async def receive_prompt_content(message: types.Message):
    acc_name = PROMPT_STATE.pop(message.from_user.id)
    text = message.text.strip()
    save_account_prompt(acc_name, text)
    await message.answer(f"Промт для аккаунта <b>{acc_name}</b> сохранён.", parse_mode="HTML")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_settings" and m.text == "⚙️ Сменить сервер Discord")
async def change_server_id_discord(message: types.Message):
    user_states[message.from_user.id]["step"] = "discord_server_id_change"
    await message.answer("Введи новый ID сервера Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_server_id_change")
async def save_server_id_discord(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    set_account_field(acc, "server_id", message.text.strip(), acc_type="discord")
    await message.answer("ID сервера успешно обновлён.")
    user_states[message.from_user.id]["step"] = "discord_settings"
    await open_discord_settings(message)

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_settings" and m.text == "⚙️ Сменить канал Discord")
async def change_channel_id_discord(message: types.Message):
    user_states[message.from_user.id]["step"] = "discord_channel_id_change"
    await message.answer("Введи новый ID канала Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_channel_id_change")
async def save_channel_id_discord(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    set_account_field(acc, "channel_id", message.text.strip(), acc_type="discord")
    await message.answer("ID канала успешно обновлён.")
    user_states[message.from_user.id]["step"] = "discord_settings"
    await open_discord_settings(message)

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_account_main_menu" and m.text == "⚙️ Настройки Discord")
async def open_discord_settings(message: types.Message):
    user_states[message.from_user.id]["step"] = "discord_settings"
    await message.answer("Настройки Discord:", reply_markup=get_discord_settings_keyboard())

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_account_main_menu" and m.text == "🔑 Ручной вход Discord (cookie)")
async def manual_discord_cookie(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    acc_dir = os.path.join("accounts", "discord", acc)
    cookies_file = os.path.join(acc_dir, "cookies_discord.json")
    user_states[message.from_user.id]["step"] = "manual_discord_proxy"
    await message.answer("Введи прокси (ip:port:login:password) для ручного входа в Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "manual_discord_proxy")
async def manual_discord_proxy(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    acc_dir = os.path.join("accounts", "discord", acc)
    cookies_file = os.path.join(acc_dir, "cookies_discord.json")
    proxy_str = message.text.strip()
    parts = proxy_str.split(":")
    if len(parts) != 4:
        await message.answer("Некорректный формат прокси. Введи в формате ip:port:login:password")
        return
    ip, port, user, pwd = parts
    proxy = {
        "server": f"http://{ip}:{port}",
        "username": user,
        "password": pwd
    }
    await message.answer(
        "⚠️ Сейчас откроется браузер для ручного входа в Discord.\n"
        "1. Залогинься в Discord в открывшемся окне.\n"
        "2. Дождись полной загрузки.\n"
        "3. Просто закрой браузер — куки сохранятся автоматически.\n"
        "⏳ Ожидание авторизации..."
    )
    await manual_discord_login(proxy, cookies_file, message, user_states, open_discord_settings)

async def manual_discord_login(proxy, cookies_file, message, user_states, open_discord_settings):
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(proxy=proxy, headless=False)
            context = await browser.new_context()
            page = await context.new_page()
            try:
                await page.goto("https://discord.com/login", timeout=60000)
            except Exception as e:
                await message.answer(f"❌ Discord не открылся через этот прокси!\nОшибка: {e}\nПопробуй другой прокси.")
                await context.close()
                await browser.close()
                return

            try:
                await message.answer("👀 Введи данные Discord и дождись загрузки. Когда войдёшь — закрой браузер.")
                await page.wait_for_selector('nav', timeout=10 * 60 * 1000)
                cookies = await context.cookies()
                with open(cookies_file, "w", encoding="utf-8") as f:
                    json.dump(cookies, f)
                await message.answer("✅ Куки Discord успешно сохранены!")
            except Exception as e:
                await message.answer(f"❌ Ошибка при ожидании авторизации в Discord: {e}")
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        await message.answer(f"❌ Ошибка запуска Playwright: {e}\nВозможно, проблема с прокси. Попробуй другой.")
    user_states[message.from_user.id]["step"] = "discord_settings"
    await open_discord_settings(message)

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "discord_settings" and m.text == "✏️ Сменить прокси Discord")
async def edit_proxy_discord(message: types.Message):
    user_states[message.from_user.id]["step"] = "change_proxy_discord"
    await message.answer("Введи новый прокси для Discord:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "change_proxy_discord")
async def save_new_proxy_discord(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    set_account_field(acc, "proxy", message.text.strip(), acc_type="discord")
    await message.answer("Прокси для Discord обновлён.")
    user_states[message.from_user.id]["step"] = "discord_settings"
    await open_discord_settings(message)

@dp.message(F.text == "⬅️ Назад к Discord аккаунтам")
async def back_to_discord_accounts(message: types.Message):
    await menu_discord_accounts(message)

# --- Twitter аккаунты ---
@dp.message(F.text == "🐦 Аккаунты Twitter")
async def menu_twitter_accounts(message: types.Message):
    user_states[message.from_user.id] = {"step": "twitter_accounts_menu"}
    accs = list_accounts(acc_type="twitter")
    if not accs:
        await message.answer("Аккаунтов Twitter нет.", reply_markup=get_twitter_accounts_keyboard())
    else:
        await message.answer("Список Twitter аккаунтов:", reply_markup=get_twitter_accounts_keyboard())

@dp.message(F.text == "➕ Добавить Twitter аккаунт")
async def add_twitter_acc_start(message: types.Message):
    user_states[message.from_user.id] = {"step": "twitter_proxy"}
    await message.answer("Введите прокси (ip:port:login:password):")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_proxy")
async def add_twitter_acc_proxy(message: types.Message):
    user_states[message.from_user.id]["proxy"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "twitter_login"
    await message.answer("Введите логин Twitter:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_login")
async def add_twitter_acc_login(message: types.Message):
    user_states[message.from_user.id]["login"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "twitter_password"
    await message.answer("Введите пароль Twitter:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_password")
async def add_twitter_acc_password(message: types.Message):
    state = user_states[message.from_user.id]
    login, password, proxy = state["login"], message.text.strip(), state["proxy"]
    acc_id = login.replace("@", "_").replace(".", "_")
    acc_dir = os.path.join("accounts", "twitter", acc_id)
    os.makedirs(acc_dir, exist_ok=True)
    with open(os.path.join(acc_dir, "proxy.txt"), "w", encoding="utf-8") as f: f.write(proxy)
    with open(os.path.join(acc_dir, "login.txt"), "w", encoding="utf-8") as f: f.write(login)
    with open(os.path.join(acc_dir, "password.txt"), "w", encoding="utf-8") as f: f.write(password)
    await message.answer("Twitter аккаунт добавлен.")
    user_states.pop(message.from_user.id, None)
    await menu_twitter_accounts(message)

@dp.message(lambda m: m.text is not None and m.text.startswith("Twitter: "))
async def open_twitter_account_settings(message: types.Message):
    acc_name = message.text.replace("Twitter: ", "")
    user_states[message.from_user.id] = {"step": "twitter_account_main_menu", "acc": acc_name}
    acc = get_account(acc_name, acc_type="twitter")
    if not acc:
        await message.answer("❌ Не удалось найти аккаунт.")
        return
    text = (
        f"<b>Twitter аккаунт:</b> {acc['name']}\n"
        f"<b>Логин:</b> {acc.get('login', '')}\n"
        f"<b>Прокси:</b> {acc.get('proxy', '')}"
    )
    await message.answer(text, reply_markup=get_account_main_keyboard("twitter"), parse_mode="HTML")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_account_main_menu" and m.text == "⚙️ Настройки Twitter")
async def open_twitter_settings(message: types.Message):
    user_states[message.from_user.id]["step"] = "twitter_settings"
    await message.answer("Настройки Twitter:", reply_markup=get_twitter_settings_keyboard())

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_account_main_menu" and m.text == "🔑 Ручной вход Twitter (cookie)")
async def manual_twitter_cookie(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    acc_dir = os.path.join("accounts", "twitter", acc)
    cookies_file = os.path.join(acc_dir, "cookies_twitter.json")
    user_states[message.from_user.id]["step"] = "manual_twitter_proxy"
    await message.answer("Введи прокси (ip:port:login:password) для ручного входа в Twitter:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "manual_twitter_proxy")
async def manual_twitter_proxy(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    acc_dir = os.path.join("accounts", "twitter", acc)
    cookies_file = os.path.join(acc_dir, "cookies_twitter.json")
    proxy_str = message.text.strip()
    parts = proxy_str.split(":")
    if len(parts) != 4:
        await message.answer("Некорректный формат прокси. Введи в формате ip:port:login:password")
        return
    ip, port, user, pwd = parts
    proxy = {
        "server": f"http://{ip}:{port}",
        "username": user,
        "password": pwd
    }
    await message.answer(
        "⚠️ Сейчас откроется браузер для ручного входа в Twitter.\n"
        "1. Залогинься в Twitter в открывшемся окне.\n"
        "2. Дождись полной загрузки главной страницы.\n"
        "3. Просто закрой браузер — куки сохранятся автоматически.\n"
        "⏳ Ожидание авторизации..."
    )
    await manual_twitter_login(proxy, cookies_file, message, user_states, open_twitter_settings)

async def manual_twitter_login(proxy, cookies_file, message, user_states, open_twitter_settings):
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(proxy=proxy, headless=False)
            context = await browser.new_context()
            page = await context.new_page()
            try:
                await page.goto("https://twitter.com/login", timeout=60000)
            except Exception as e:
                await message.answer(f"❌ Twitter не открылся через этот прокси!\nОшибка: {e}\nПопробуй другой прокси.")
                await context.close()
                await browser.close()
                return

            try:
                await message.answer("👀 Введи данные Twitter и дождись загрузки. Когда войдёшь — закрой браузер.")
                await page.wait_for_selector('a[aria-label^="Profile"]', timeout=10 * 60 * 1000)
                cookies = await context.cookies()
                with open(cookies_file, "w", encoding="utf-8") as f:
                    json.dump(cookies, f)
                await message.answer("✅ Куки Twitter успешно сохранены!")
            except Exception as e:
                await message.answer(f"❌ Ошибка при ожидании авторизации в Twitter: {e}")
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        await message.answer(f"❌ Ошибка запуска Playwright: {e}\nВозможно, проблема с прокси. Попробуй другой.")
    user_states[message.from_user.id]["step"] = "twitter_settings"
    await open_twitter_settings(message)

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "twitter_settings" and m.text == "✏️ Сменить прокси Twitter")
async def edit_proxy_twitter(message: types.Message):
    user_states[message.from_user.id]["step"] = "change_proxy_twitter"
    await message.answer("Введи новый прокси для Twitter:")

@dp.message(lambda m: user_states.get(m.from_user.id, {}).get("step") == "change_proxy_twitter")
async def save_new_proxy_twitter(message: types.Message):
    acc = user_states[message.from_user.id]["acc"]
    set_account_field(acc, "proxy", message.text.strip(), acc_type="twitter")
    await message.answer("Прокси для Twitter обновлён.")
    user_states[message.from_user.id]["step"] = "twitter_settings"
    await open_twitter_settings(message)

@dp.message(F.text == "⬅️ Назад к Twitter аккаунтам")
async def back_to_twitter_accounts(message: types.Message):
    await menu_twitter_accounts(message)

# --- Discord responder на все аккаунты ---
@dp.message(F.text == "▶️ Discord responder")
async def start_all_discord_responders(message: types.Message):
    global playwright
    all_discord_accounts = [acc['name'] for acc in list_accounts("discord")]
    if not all_discord_accounts:
        await message.answer("Нет Discord аккаунтов.")
        return
    from discord_responder import run_discord_responder
    gpt_chat_title = "Вопросы о мемкойнах и ординалах"
    log_lines = []
    error_lines = []
    started = 0

    # Список для задач запуска
    launch_tasks = []
    launch_results = {}

    async def launch_account(acc):
        acc_dir = os.path.join("accounts", "discord", acc)
        username = get_discord_username(acc_dir)
        user_id = get_account_field(acc, "user_id", "discord")
        try:
            responder_task = asyncio.create_task(
                run_discord_responder(acc, tglogger, message.from_user.id, playwright, gpt_chat_title)
            )
            discord_responders[acc] = responder_task
            # Ждем чуть-чуть чтобы поймать ошибку старта (например, нет токена)
            await asyncio.sleep(3)
            if responder_task.done() and responder_task.exception():
                raise responder_task.exception()
            launch_results[acc] = (username, user_id, None)
            return (acc, username, user_id, None)
        except Exception as e:
            launch_results[acc] = (username, user_id, str(e))
            return (acc, username, user_id, str(e))

    # Параллельно запускаем все аккаунты
    results = await asyncio.gather(*(launch_account(acc) for acc in all_discord_accounts))

    for acc, username, user_id, err in results:
        if not err:
            log_lines.append(
                f"🤖 <b>{html.escape(username)}</b> — <code>{html.escape(user_id or 'unknown')}</code>"
            )
            started += 1
        else:
            error_lines.append(
                f"❌ <b>{html.escape(username)}</b> — <i>{html.escape(str(err))}</i>"
            )

    if started:
        await message.answer(
            f"▶️ Discord responder started for <b>{started}</b> accounts:\n" +
            "\n".join(log_lines),
            parse_mode="HTML"
        )
    if error_lines:
        await message.answer(
            f"❗️Failed to start for some accounts:\n" + "\n".join(error_lines),
            parse_mode="HTML"
        )
    if not started and not error_lines:
        await message.answer("No Discord accounts found.")

@dp.message(F.text == "⏹ Остановить Discord responder")
async def stop_all_discord_responders(message: types.Message):
    stopped = 0
    for acc, task in discord_responders.items():
        if task and not task.done():
            task.cancel()
            stopped += 1
    await message.answer(f"Остановлено {stopped} Discord responder(ов).")

# --- Остальные команды (рассылка, main, run) ---
@dp.message(F.text == "▶️ Запустить рассылку")
async def start_spam_cmd(message: types.Message):
    global spammer_task, spammer_should_stop
    tglogger.last_user_id = message.from_user.id
    if spammer_task and not spammer_task.done():
        await message.answer("⚡️ Рассылка уже запущена!", reply_markup=get_main_keyboard())
        return
    spammer_should_stop.clear()
    spammer_task = asyncio.create_task(main_spam_job(message.from_user.id))
    await message.answer("🚀 Рассылка запущена!", reply_markup=get_main_keyboard())

@dp.message(F.text == "⏹ Остановить рассылку")
async def stop_spam_cmd(message: types.Message):
    global spammer_task, spammer_should_stop
    if not spammer_task or spammer_task.done():
        await message.answer("Рассылка сейчас не запущена.", reply_markup=get_main_keyboard())
        return
    spammer_should_stop.set()
    await message.answer("⏹ Остановка рассылки... (дождитесь завершения текущего пользователя)", reply_markup=get_main_keyboard())
    await spammer_task
    await message.answer("✅ Рассылка остановлена.", reply_markup=get_main_keyboard())

# --- Управление твиттер-спамером ---
from main import main_spam_job
@dp.message(F.text == "▶️ Twitter spam")
async def start_twitter_spam(message: types.Message):
    global spammer_task, spammer_should_stop
    if spammer_task and not spammer_task.done():
        await message.answer("Twitter спамер уже запущен!")
        return
    spammer_should_stop.clear()
    await message.answer("Запуск твиттер-рассылки...")
    spammer_task = asyncio.create_task(
        main_spam_job(message.from_user.id, tglogger=tglogger, spammer_should_stop=spammer_should_stop)
    )

@dp.message(F.text == "⏹ Остановить Twitter spam")
async def stop_twitter_spam(message: types.Message):
    global spammer_task, spammer_should_stop
    if not spammer_task or spammer_task.done():
        await message.answer("Twitter спамер сейчас не запущен.")
        return
    spammer_should_stop.set()
    await message.answer("Twitter спамер будет остановлен после текущего пользователя.")

async def main_spam_job(user_id, tglogger=None, spammer_should_stop=None):
    all_users = load_users_and_twitters()
    accounts = sorted([acc['name'] for acc in list_accounts()])
    batch_size = 5
    user_index = 0
    first_acc = True
    while user_index < len(all_users):
        if spammer_should_stop and spammer_should_stop.is_set():
            break
        for acc in accounts:
            if spammer_should_stop and spammer_should_stop.is_set():
                break
            acc_path = os.path.join("accounts", "twitter", acc)
            batch = all_users[user_index:user_index + batch_size]
            if not batch:
                break
            await run_for_account(
                acc_path, batch, acc, tglogger, user_id,
                all_users, accounts, first_acc
            )
            first_acc = False
            user_index += batch_size
            not_sent = all_users[user_index:]
            save_remaining_users([line for line, _ in not_sent])
            if user_index < len(all_users):
                import random
                wait_seconds = random.randint(60 * 60, 2 * 60 * 60)
                if tglogger:
                    await tglogger.send(user_id, f"⏳ Ожидание: {wait_seconds // 60} мин")
                for _ in range(wait_seconds):
                    if spammer_should_stop and spammer_should_stop.is_set():
                        break
                    await asyncio.sleep(1)
                if spammer_should_stop and spammer_should_stop.is_set():
                    break

async def main():
    global playwright
    logging.basicConfig(level=logging.INFO)
    run_background_services()      # <<< ОБЯЗАТЕЛЬНО!
    playwright = await async_playwright().start()
    try:
        await dp.start_polling(bot)
    finally:
        await playwright.stop()

def run_bot():
    asyncio.run(main())

if __name__ == "__main__":
    run_bot()