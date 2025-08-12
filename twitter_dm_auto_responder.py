import asyncio
from playwright.async_api import async_playwright
from ollama_post import process_post_with_ollama

# --- Настройки ---
CHECK_INTERVAL = 60  # секунд между проверками новых сообщений
MAX_MESSAGES_CONTEXT = 3  # сколько последних сообщений брать в контекст

# --- Вспомогательные функции ---

async def get_unread_chats(page):
    await page.goto("https://twitter.com/messages", timeout=60000)
    await page.wait_for_selector('div[aria-label="Timeline: Messages"]', timeout=15000)
    # Чаты с индикатором непрочитанного (обычно badge)
    unread_chats = await page.query_selector_all('div[aria-label="Conversation list"] div[data-testid="conversation"]:has(div[data-testid="unreadBadge"])')
    return unread_chats

async def get_latest_incoming_messages(page, my_name):
    # Получить последние входящие сообщения (не свои)
    messages = await page.query_selector_all('div[data-testid="messageEntry"]')
    incoming = []
    for msg in reversed(messages):
        # Проверяем автора: если не мы, то собираем
        author_span = await msg.query_selector('div[dir="auto"] span')
        author = await author_span.inner_text() if author_span else ""
        if my_name not in author:
            text_div = await msg.query_selector('div[dir="auto"]:not(:has(span))')
            text = await text_div.inner_text() if text_div else ""
            if text:
                incoming.append(text)
        if len(incoming) >= MAX_MESSAGES_CONTEXT:
            break
    return list(reversed(incoming))

async def send_dm_reply(page, reply):
    input_box = await page.query_selector('div[role="textbox"][contenteditable="true"]')
    if not input_box:
        raise Exception("Не найдено поле для ввода ответа!")
    await input_box.click()
    await input_box.type(reply)
    await page.keyboard.press("Enter")

async def get_my_name(page):
    # Находит имя/ник текущего пользователя (для фильтрации своих сообщений)
    await page.goto("https://twitter.com/home", timeout=60000)
    await page.wait_for_selector('a[aria-label^="Profile"]', timeout=15000)
    profile_btn = await page.query_selector('a[aria-label^="Profile"]')
    if not profile_btn:
        return ""
    href = await profile_btn.get_attribute("href")
    my_name = href.rsplit("/", 1)[-1] if href else ""
    return my_name

# --- Главная функция ---

async def twitter_dm_auto_responder():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        # Здесь можно загрузить куки для автовхода
        page = await context.new_page()
        my_name = await get_my_name(page)
        print(f"Ваш твиттер-юзернейм: {my_name}")
        while True:
            unread_chats = await get_unread_chats(page)
            if not unread_chats:
                print("Нет непрочитанных чатов.")
            for chat in unread_chats:
                await chat.click()
                await page.wait_for_timeout(2000)
                last_incoming = await get_latest_incoming_messages(page, my_name)
                if not last_incoming:
                    continue
                prompt = "\n".join(last_incoming)
                reply = await process_post_with_ollama(prompt)
                print(f"[Ответ]: {reply}")
                await send_dm_reply(page, reply)
                await asyncio.sleep(2)
            await asyncio.sleep(CHECK_INTERVAL)

if __name__ == "__main__":
    asyncio.run(twitter_dm_auto_responder())