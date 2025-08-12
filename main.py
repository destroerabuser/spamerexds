import asyncio
import json
import os
import random
import re
import shutil
from datetime import datetime
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
from playwright.async_api import async_playwright

import aiohttp
from langchain_community.tools import DuckDuckGoSearchRun
from langchain_ollama import OllamaLLM

COOKIES_PATH = "cookies_chatgpt.json"

def get_main_keyboard():
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="▶️ Discord responder"), KeyboardButton(text="⏹ Остановить Discord responder")],
            [KeyboardButton(text="👤 Аккаунты Discord"), KeyboardButton(text="🐦 Аккаунты Twitter")],
            [KeyboardButton(text="📄 Строки")],
        ],
        resize_keyboard=True
    )
    return kb

def set_account_field(acc_name, field, value, acc_type="discord"):
    acc_dir = os.path.join("accounts", acc_type, acc_name)
    os.makedirs(acc_dir, exist_ok=True)
    with open(os.path.join(acc_dir, f"{field}.txt"), "w", encoding="utf-8") as f:
        f.write(value)

def get_user_lines():
    if not os.path.exists("users.txt"):
        return []
    with open("users.txt", "r", encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip()]

def get_user_lines_count():
    return len(get_user_lines())

def import_user_lines_from_file(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        lines = [l.strip() for l in f if l.strip()]
    with open("users.txt", "w", encoding="utf-8") as f2:
        for l in lines:
            f2.write(l + "\n")

def delete_account(acc_name, acc_type="discord"):
    acc_path = os.path.join("accounts", acc_type, acc_name)
    if os.path.exists(acc_path):
        shutil.rmtree(acc_path)

def nice_time():
    return datetime.now().strftime('%H:%M:%S')

def strip_non_bmp(s):
    return ''.join(c for c in s if ord(c) <= 0xFFFF)

def get_account_field(acc_name, field, acc_type="twitter"):
    acc_dir = os.path.join("accounts", acc_type, acc_name)
    fpath = os.path.join(acc_dir, f"{field}.txt")
    if os.path.exists(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""

def load_proxy(proxy_path: str) -> dict:
    with open(proxy_path, "r") as f:
        proxy = f.read().strip()
        parts = proxy.split(":")
        if len(parts) != 4:
            raise ValueError(f"Некорректный формат прокси в {proxy_path}: '{proxy}'. Ожидается ip:port:login:password")
        ip, port, user, pwd = parts
        out = {
            "server": f"http://{ip}:{port}",
            "username": user,
            "password": pwd
        }
    return out

def list_accounts(acc_type=None):
    accounts = []
    if acc_type in ("discord", "twitter"):
        base = os.path.join("accounts", acc_type)
        if not os.path.isdir(base):
            return []
        for acc in os.listdir(base):
            acc_path = os.path.join(base, acc)
            if os.path.isdir(acc_path):
                acc_data = {"name": acc}
                for field in ("login.txt", "password.txt", "proxy.txt"):
                    fpath = os.path.join(acc_path, field)
                    if os.path.exists(fpath):
                        with open(fpath, "r", encoding="utf-8") as f:
                            acc_data[field.replace(".txt", "")] = f.read().strip()
                    else:
                        acc_data[field.replace(".txt", "")] = ""
                accounts.append(acc_data)
    else:
        for atype in ("discord", "twitter"):
            base = os.path.join("accounts", atype)
            if os.path.isdir(base):
                for acc in os.listdir(base):
                    acc_path = os.path.join(base, acc)
                    if os.path.isdir(acc_path):
                        acc_data = {"name": acc, "type": atype}
                        for field in ("login.txt", "password.txt", "proxy.txt"):
                            fpath = os.path.join(acc_path, field)
                            if os.path.exists(fpath):
                                with open(fpath, "r", encoding="utf-8") as f:
                                    acc_data[field.replace(".txt", "")] = f.read().strip()
                            else:
                                acc_data[field.replace(".txt", "")] = ""
                        accounts.append(acc_data)
    return accounts

def load_users_and_twitters():
    users = []
    with open("users.txt", "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("@"):
                twitter_username = line[1:]
                users.append((f"https://twitter.com/{twitter_username}", twitter_username))
                continue
            m = re.search(r"(https?://(?:x|twitter)\.com/([A-Za-z0-9_]+))", line)
            if m:
                twitter_username = m.group(2)
                users.append((line, twitter_username))
    return users

def save_remaining_users(users_lines):
    with open("users.txt", "w", encoding="utf-8") as f:
        f.writelines([line + "\n" for line in users_lines])

class TelegramLogger:
    def __init__(self, bot):
        self.bot = bot

    async def send(self, user_id, msg):
        try:
            await self.bot.send_message(user_id, msg, parse_mode="HTML", disable_web_page_preview=True)
        except Exception as e:
            print(f"[ERROR] Telegram error: {e}")

async def universal_click(page, element_handle):
    try:
        await element_handle.scroll_into_view_if_needed()
        await element_handle.click(force=True)
        return True
    except Exception:
        try:
            box = await element_handle.bounding_box()
            if box:
                await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                await page.mouse.down()
                await page.wait_for_timeout(100)
                await page.mouse.up()
                return True
        except Exception:
            pass
        try:
            await page.evaluate('''
                (btn) => {
                    const rect = btn.getBoundingClientRect();
                    btn.dispatchEvent(new MouseEvent('mouseover', { bubbles: true, clientX: rect.left + 1, clientY: rect.top + 1 }));
                    btn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: rect.left + 1, clientY: rect.top + 1 }));
                    btn.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, clientX: rect.left + 1, clientY: rect.top + 1 }));
                    btn.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: rect.left + 1, clientY: rect.top + 1 }));
                }
            ''', element_handle)
            return True
        except Exception:
            return False

async def get_grok_summary(page, username: str, max_chars: int = 2000):
    grok_btn = await page.query_selector('button[role="button"]:has(svg[viewBox="0 0 33 32"])')
    if not grok_btn:
        return None
    await grok_btn.click()
    try:
        grok_input = await page.wait_for_selector('textarea[placeholder="Ask anything"]', timeout=10000)
    except Exception:
        return None
    await grok_input.click()
    await grok_input.fill("")
    await grok_input.type(f"@{username}", delay=50)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(9000)
    summary_blocks = await page.query_selector_all('div.css-175oi2r.r-3pj75a')
    all_text = []
    for block in summary_blocks:
        lines = await block.query_selector_all('div[dir="ltr"], span[dir="ltr"], p[dir="ltr"]')
        text_lines = []
        for line in lines:
            try:
                t = await line.inner_text()
                text_lines.append(t.strip())
            except Exception:
                continue
        block_text = "\n".join(text_lines).strip()
        if block_text and block_text not in all_text:
            all_text.append(block_text)
    summary_text = "\n\n".join(all_text).strip()
    if not summary_text:
        return None
    if len(summary_text) > max_chars:
        summary_text = summary_text[:max_chars] + "\n... [truncated]"
    return summary_text

# ---- Llama 3 + DIRECT LLM (NO AGENT) ----
llm = OllamaLLM(model="llama3")
search_tool = DuckDuckGoSearchRun()

async def get_llama_greeting(user_summary: str) -> str:
    system_prompt = (
        "You are a seasoned crypto degen, deeply involved in Ordinals, meme coins, experiments on Bitcoin and Solana. "
        "You are friendly, witty, and communicate in the style of Telegram/Discord chats — informal, meme-y, with crypto slang and irony. "
        "Your goal is to spark a lively, authentic, and SHORT dialogue with another crypto enthusiast.\n"
        "- Use relevant crypto slang (stacking, vibe shift, meta, cookin, degen, normie, fr, ngl, GM/GN, alpha, etc).\n"
        "- Keep it short, casual, and friendly. NO MORE THAN 2 sentences.\n"
        "- Add memes, emojis, and a playful tone if possible.\n"
        "- Feel free to make a joke, typo, or pause to sound more human.\n"
        "- If the user mentions a cool project, react like it’s a real signal.\n"
        f"\nUser info:\n{user_summary}\n"
        f"\nWrite a very short, catchy DM greeting in English, in this style. "
        "Do NOT mention their @username or tag them in any way. Start with a random crypto-style greeting like: "
        "Hey!, Hello!, Wassup!, Gm!, GmGm!, Heyo!, Hi!, Yoo!, Ayoo! (or their variants). "
        "Ask one short, relevant question about their crypto experience, project, or vibe."
    )
    prompt = "Write DM greeting."
    full_prompt = f"{system_prompt}\n\n{prompt}"
    loop = asyncio.get_event_loop()
    answer = await loop.run_in_executor(None, lambda: llm.invoke(full_prompt))
    return answer.strip()

async def run_for_account(account_dir: str, users_batch, acc_name, tglogger, user_id, all_users, all_accounts, is_first_acc):
    proxy_file = os.path.join(account_dir, "proxy.txt")
    cookies_file = os.path.join(account_dir, "cookies_twitter.json")
    proxy = load_proxy(proxy_file) if os.path.exists(proxy_file) else None
    cookies_loaded = os.path.exists(cookies_file)
    if is_first_acc:
        await send_start_log(tglogger, user_id, len(all_users), all_accounts, acc_name, proxy, cookies_loaded)
    else:
        msg = f"\n👤 [{nice_time()}] {acc_name}: запуск с прокси {'✅' if proxy else '❌'}\n"
        msg += f"{'🌐 Twitter открыт | Загружены куки ✅' if cookies_loaded else '🌐 Twitter открыт | Куки не найдены'}"
        await tglogger.send(user_id, msg)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(proxy=proxy, headless=False)
        context = await browser.new_context()
        if cookies_loaded:
            with open(cookies_file, "r") as f:
                cookies = json.load(f)
                await context.add_cookies(cookies)
        page = await context.new_page()

        total = len(users_batch)
        for i, (user_line, username) in enumerate(users_batch, 1):
            await page.goto(f"https://twitter.com/{username}")
            await page.wait_for_selector('div[data-testid="primaryColumn"]', timeout=15000)

            follow_btn = (
                await page.query_selector(f'button[aria-label^="Follow @{username}"]')
                or await page.query_selector('button[data-testid$="-follow"]')
                or await page.query_selector('button:has-text("Follow")')
                or await page.query_selector('div[role="button"]:has-text("Follow")')
            )
            message_btn = (
                await page.query_selector('div[aria-label="Send Direct Message"]')
                or await page.query_selector('button[data-testid="sendDMFromProfile"]')
            )
            if not message_btn:
                svg_btn = await page.query_selector('div[role="button"] svg[aria-hidden="true"][viewBox="0 0 24 24"]')
                if svg_btn:
                    message_btn = await svg_btn.evaluate_handle('node => node.closest("div[role=button]")')

            print("DEBUG: follow_btn", bool(follow_btn), "message_btn", bool(message_btn))

            follow_status = ""
            message_sent = False

            if follow_btn and message_btn:
                user_summary = await get_grok_summary(page, username) or ""
                gpt_answer = await get_llama_greeting(user_summary)
                await universal_click(page, follow_btn)
                await page.wait_for_timeout(1500)
                await universal_click(page, message_btn)
                await page.wait_for_selector('div[role="textbox"][contenteditable="true"]', timeout=12000)
                input_box = await page.query_selector('div[role="textbox"][contenteditable="true"]')
                await input_box.click()
                await input_box.fill("")
                await input_box.type(gpt_answer)
                await page.keyboard.press("Enter")
                follow_status = "подписка"
                message_sent = True
            elif follow_btn and not message_btn:
                await universal_click(page, follow_btn)
                await page.wait_for_timeout(1500)
                follow_status = "подписка"
                message_sent = False
            elif message_btn and not follow_btn:
                user_summary = await get_grok_summary(page, username) or ""
                gpt_answer = await get_llama_greeting(user_summary)
                await universal_click(page, message_btn)
                await page.wait_for_selector('div[role="textbox"][contenteditable="true"]', timeout=12000)
                input_box = await page.query_selector('div[role="textbox"][contenteditable="true"]')
                await input_box.click()
                await input_box.fill("")
                await input_box.type(gpt_answer)
                await page.keyboard.press("Enter")
                follow_status = "уже подписан"
                message_sent = True
            else:
                follow_status = "ошибка"
                message_sent = False

            await asyncio.sleep(5)

            wait_minutes = 0
            if i < total:
                if i == 1:
                    wait_seconds = random.randint(60, 240)
                elif i == 2:
                    wait_seconds = random.randint(120, 300)
                else:
                    wait_seconds = random.randint(90, 200)
                wait_minutes = wait_seconds // 60
            await send_user_log(
                tglogger, user_id, i, total, username, gpt_answer if message_sent else "", follow_status, message_sent, acc_name, wait_minutes
            )
            if wait_minutes:
                await asyncio.sleep(wait_seconds)
        await context.close()
        await browser.close()

async def send_start_log(tglogger, user_id, total_users, accounts, acc_name, proxy, cookies_loaded):
    acc_names = ", ".join(accounts)
    msg = (
            "🚀 спам запущен!\n"
            f"🚀 [{nice_time()}] Скрипт запущен | Найдено {total_users} строки\n\n"
            f"👤 [{nice_time()}] {acc_name}: запуск с прокси {'✅' if proxy else '❌'}\n"
            f"{'🌐 Twitter открыт | Загружены куки ✅' if cookies_loaded else '🌐 Twitter открыт | Куки не найдены'}"
    )
    await tglogger.send(user_id, msg)

async def send_user_log(tglogger, user_id, i, total, username, gpt_answer, follow_status, message_sent, acc_name, wait_minutes):
    log = []
    log.append(f"📨 Пользователь {i}/{total}: @{username}")
    if gpt_answer:
        log.append(f"🧠 Ответ: {gpt_answer}")
    follow_line = f"👣 FOLLOW: {follow_status}"
    if message_sent:
        follow_line += " | ✉️ MESSAGE отправлено"
    log.append(follow_line)
    result_line = f"✅ [{acc_name}] @{username}: "
    if follow_status in ("подписка", "уже подписан") and message_sent:
        result_line += "FOLLOW + MESSAGE"
    elif follow_status in ("подписка", "уже подписан"):
        result_line += "FOLLOW"
    elif message_sent:
        result_line += "MESSAGE"
    log.append(result_line)
    if wait_minutes:
        log.append(f"⏳ Ожидание: {wait_minutes} мин")
    await tglogger.send(user_id, "\n".join(log))

async def main_spam_job(user_id, tglogger=None, spammer_should_stop=None):
    all_users = load_users_and_twitters()
    accounts = [acc['name'] for acc in list_accounts()]
    batch_size = 5
    queue = asyncio.Queue()
    for user in all_users:
        await queue.put(user)

    async def spam_worker(acc):
        first_acc = True
        while not queue.empty() and not (spammer_should_stop and spammer_should_stop.is_set()):
            batch = []
            for _ in range(batch_size):
                if queue.empty():
                    break
                batch.append(await queue.get())
            if not batch:
                break
            await run_for_account(
                os.path.join("accounts", "twitter", acc), batch, acc, tglogger, user_id,
                all_users, accounts, first_acc
            )
            first_acc = False
            temp_queue = list(queue._queue)
            save_remaining_users([line for line, _ in temp_queue])
            wait_seconds = random.randint(60 * 60, 2 * 60 * 60)
            if tglogger:
                await tglogger.send(user_id, f"⏳ {acc} ждет {wait_seconds // 60} мин")
            for _ in range(wait_seconds):
                if spammer_should_stop and spammer_should_stop.is_set():
                    break
                await asyncio.sleep(1)
            if spammer_should_stop and spammer_should_stop.is_set():
                break

    workers = [asyncio.create_task(spam_worker(acc)) for acc in accounts]
    await asyncio.gather(*workers)

print("main.py loaded! main_spam_job signature:", main_spam_job.__code__.co_varnames)