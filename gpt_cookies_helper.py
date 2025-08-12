import undetected_chromedriver as uc
import json
import time

COOKIES_PATH = "cookies_chatgpt.json"

options = uc.ChromeOptions()
options.add_argument("--no-sandbox")
options.add_argument("--disable-blink-features=AutomationControlled")

driver = uc.Chrome(options=options)
driver.get("https://chat.openai.com")

input("🔐 Войди вручную, пройди капчу, нажми Enter...")

cookies = driver.get_cookies()
with open(COOKIES_PATH, "w", encoding="utf-8") as f:
    json.dump(cookies, f, indent=2)

print("✅ Куки сохранены в", COOKIES_PATH)
driver.quit()
