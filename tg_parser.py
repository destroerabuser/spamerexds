import os
import sys
import re
import asyncio
import logging
import json
from datetime import datetime
from langchain_ollama import OllamaLLM

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("tg2disc.log", encoding="utf-8")
    ]
)

TG_CHANNELS_FILE = "tg_channels.txt"
OUTBOX_FILE = "tg2discord_outbox.jsonl"
ACCOUNTS_DIR = "accounts"

llm = OllamaLLM(model="llama3")

OLLAMA_TG_PROMPT = """
You are a crypto degen chatting on Discord. If the incoming Telegram message is in Russian, first translate it to English and then write your reply ONLY in English. Use crypto slang, keep it brief and informal, just like chatting with other degens.
Never repeat numbers or output token data directly. Your reply should look like a Discord degen summary, not a repost.
"""

def load_channels_from_file(path=TG_CHANNELS_FILE):
    channels = []
    if not os.path.exists(path):
        logging.error(f"tg_channels.txt not found! Please create the file with channel usernames or ids.")
        return channels
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            channel = line.strip()
            if not channel or channel.startswith('#'):
                continue
            if channel.startswith('https://t.me/'):
                channel = channel.replace('https://t.me/', '').replace('/', '')
            channels.append(channel)
    return channels

def extract_links(text):
    return re.findall(r'(https?://\S+)', text)

async def process_tg_msg_with_ollama(msg):
    prompt = f"{OLLAMA_TG_PROMPT}\n\nInput:\n{msg}\n\nOutput:"
    loop = asyncio.get_event_loop()
    try:
        response = await loop.run_in_executor(None, lambda: llm.invoke(prompt))
    except Exception as e:
        response = ""
        logging.error(f"Ollama error: {e}")
    return response.strip()

def write_to_outbox(tg_msg, ollama_msg, ch_title):
    entry = {
        "timestamp": datetime.utcnow().isoformat(),
        "channel": ch_title,
        "tg_text": tg_msg,
        "discord_msg": ollama_msg,
        "acc": "default",
        "server_id": "default_server",
        "channel_id": "default_channel"
    }
    with open(OUTBOX_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    logging.info(f"Written to outbox: {entry}")

async def main_tg_parser():
    try:
        from telethon import TelegramClient, events
    except ImportError:
        logging.error("Please install telethon: pip install telethon")
        sys.exit(1)

    api_id = int(os.environ.get('TG_API_ID') or 25598982)
    api_hash = os.environ.get('TG_API_HASH') or 'b2576552af3353f17c23eabd65e17b54'
    session_name = 'tg_parser_session'
    channels = load_channels_from_file(TG_CHANNELS_FILE)
    if not channels:
        logging.error("No channels loaded! Fill tg_channels.txt")
        return

    client = TelegramClient(session_name, api_id, api_hash)

    @client.on(events.NewMessage(chats=channels))
    async def handler(event):
        msg = event.message.message
        if not msg or not msg.strip():
            return

        ch_title = getattr(event.chat, 'title', str(event.chat_id))
        logging.info(f"[TG] Got new message from: {ch_title}")
        logging.info(f"[TG] Message text: {msg}")

        links = extract_links(msg)
        if links:
            logging.info(f"[TG] Found links: {links}")
            # Здесь в будущем можно вставить анализ ссылок или резюме по ним

        ollama_result = await process_tg_msg_with_ollama(msg)
        if ollama_result:
            logging.info(f"[Ollama] Discord message: {ollama_result}")
            write_to_outbox(msg, ollama_result, ch_title)
        else:
            logging.warning("[Ollama] Empty response for Telegram message")

    logging.info(f"Listening Telegram channels: {channels}")
    await client.start()
    logging.info("Telegram parser started. Waiting for messages...")
    await client.run_until_disconnected()

def start_tg_parser():
    import threading
    def runner():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(main_tg_parser())
    threading.Thread(target=runner, daemon=True).start()

if __name__ == "__main__":
    asyncio.run(main_tg_parser())
