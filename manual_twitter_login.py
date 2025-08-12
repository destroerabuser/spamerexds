import asyncio
import os
import json
from playwright.async_api import async_playwright

async def manual_twitter_login(acc_dir):
    cookies_file = os.path.join(acc_dir, "cookies.json")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto("https://twitter.com/login")
        print("Войдите в Twitter в открывшемся окне...")
        input("После успешной авторизации и появления ленты нажмите Enter здесь...")
        cookies = await context.cookies()
        with open(cookies_file, "w") as f:
            json.dump(cookies, f)
        print(f"Куки сохранены в {cookies_file}")
        await context.close()
        await browser.close()

if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        print("Использование: python manual_twitter_login.py accounts/ВАШ_АККАУНТ")
    else:
        asyncio.run(manual_twitter_login(sys.argv[1]))