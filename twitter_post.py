import os
import asyncio
from playwright.async_api import async_playwright

async def post_to_twitter(page, text, media_path=None):
    # Открыть форму создания твита
    await page.goto("https://twitter.com/compose/tweet", timeout=60000)
    await page.wait_for_selector('div[aria-label="Tweet text"], div[data-testid="tweetTextarea_0"]', timeout=15000)
    textarea = await page.query_selector('div[aria-label="Tweet text"], div[data-testid="tweetTextarea_0"]')
    if not textarea:
        raise Exception("Не найдено поле для ввода текста твита!")
    await textarea.click()
    await textarea.fill(text)
    
    # Прикрепить медиафайл, если есть
    if media_path:
        input_file = await page.query_selector('input[type="file"]')
        if not input_file:
            raise Exception("Не найден input[type=file] для загрузки медиа!")
        await input_file.set_input_files(media_path)
        await page.wait_for_timeout(3000)  # ждем загрузки файла

    # Найти и нажать кнопку "Post" или "Tweet"
    post_btn = await page.query_selector('div[role="button"]:has-text("Post")')
    if not post_btn:
        post_btn = await page.query_selector('div[role="button"]:has-text("Tweet")')
    if not post_btn:
        raise Exception("Не найдена кнопка Post/Tweet!")
    await post_btn.click()
    await page.wait_for_timeout(2500)