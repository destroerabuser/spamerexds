import os
import asyncio
import random
import html
import re
import json
import time
import logging
import difflib
import signal
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

from langchain_ollama import OllamaLLM
from langchain_community.tools.tavily_search import TavilySearchResults
from langchain_community.tools.brave_search.tool import BraveSearch
from langchain_community.tools.bing_search.tool import BingSearchAPIWrapper
from langchain.chains import RetrievalQA
from langchain.prompts import PromptTemplate

# --- ENV ---
os.environ["TAVILY_API_KEY"] = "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"
os.environ["SERPER_API_KEY"] = "76077cebc3505f74ac15adb563370542a6ca6d21"
os.environ["BRAVE_SEARCH_API_KEY"] = "your-brave-key"
os.environ["BING_SUBSCRIPTION_KEY"] = "your-bing-key"

BAD_ANSWERS = {"hey!", "hello!", "hi!", "gm!", "hey"}
COOKIES_PATH = "cookies_chatgpt.json"
MESSAGE_SELECTOR = 'li[id^="chat-messages-"]'
INPUT_SELECTOR = 'div[role="textbox"][contenteditable="true"]'
LOGS_DIR = "logs"
ACCOUNTS_DIR = "accounts"
PENDING_FILE = "accounts/disc_pending_msgs.txt"
REPLIED_FILE = "accounts/disc_replied_msgs.txt"
HISTORY_SIZE = 24
SUMMARY_EACH = 16
MAX_NOTES = 12
EMOJI_CHANCE = 0.12
OFFTOP_CHANCE = 0.07
SKIP_CHANCE = 0.08
META_CHANCE = 0.08

pending_lock = threading.RLock()

SYSTEM_PROMPT_BASE = """
You are a crypto degen chatting on Discord or Telegram. You are part of a group discussion about crypto tokens and trends. 
You speak briefly and informally, like a real degen. Use crypto slang when it fits (e.g., degen, pump, rug, moon, solid volume, low cap, risky entry, might moon).

NEVER repeat numbers or output raw token data. ONLY share your take, like a real chat participant. Avoid generic reactions.

Your role is to contribute to a short, logical dialogue: 
- If it's the beginning, ask something or give a first impression.
- If others have spoken, react or build on it.
- When the topic is done, end the conversation naturally (e.g. “yeah let’s watch it”, “looks done”, or “I’m out on this one”).
Don’t loop endlessly on the same idea.

Base replies on the last few messages. Always sound like a human reacting to real people. Keep it casual — no essays, no numbered points, no emoji, no lists.

SOMETIMES use typos, slang, or short abbreviations — but not always. Keep grammar mostly clean with natural punctuation.

Examples:
- “low cap mooner fr”
- “decent entry if you ape now”
- “liquidity kinda weak tbh”
- “I’m done here, let’s see the next one”
"""

ACCOUNT_PROMPT_FILE = "prompt.txt"

def get_account_prompt(acc):
    acc_dir = os.path.join(ACCOUNTS_DIR, "discord", acc)
    prompt_path = os.path.join(acc_dir, ACCOUNT_PROMPT_FILE)
    if os.path.exists(prompt_path):
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""

def save_account_prompt(acc, prompt):
    acc_dir = os.path.join(ACCOUNTS_DIR, "discord", acc)
    os.makedirs(acc_dir, exist_ok=True)
    prompt_path = os.path.join(acc_dir, ACCOUNT_PROMPT_FILE)
    with open(prompt_path, "w", encoding="utf-8") as f:
        f.write(prompt.strip())

ACCOUNT_CHARACTER_POOL = {
    "degengreg": {
        "roles": [
            {"name": "optimist", "system": "You're always bullish, hopeful, and meme-positive."},
            {"name": "memer", "system": "You talk like a meme-lord, always use jokes, abbreviations, and 'wen' memes."},
            {"name": "ape", "system": "You FOMO hard and are always ready to ape in with the crowd."},
        ],
        "templates": [
            "wen moon? lmao", "TO THE MOON 🚀", "LFGGGG", "idc, I'm in", "bruh…😅 wild chart",
            "gm fam", "lfg", "who's holding this one?", "let's ape in", "ape together strong"
        ],
        "meme_jokes": [
            "Remember that rug last month? Still hurts 😂", "Rugged again? LOL",
            "gm gm, let's print", "This is the way", "NGMI vibes", "Sers, we up or we down?"
        ]
    },
    "skeptiksam": {
        "roles": [
            {"name": "skeptic", "system": "You're always skeptical, dry, and love to call out risks."},
            {"name": "lazy", "system": "You often sound unconvinced, bored, and use typos."},
            {"name": "pro", "system": "You act like a cold pro trader, dry and numbers-oriented."},
        ],
        "templates": [
            "ngl, looks sus as hell", "idk man, deja vu", "smells like exit scam bro",
            "not touching this one", "let me check later", "ugh, too many tokens today"
        ],
        "meme_jokes": [
            "Remember that 'next 100x' that dumped in 2 min? 😂", "My alpha is down bad today",
            "This convo wild lol", "Y'all bullish? I'm just watching"
        ]
    },
}

DEFAULT_CHARACTER_POOL = {
    "roles": [
        {"name": "neutral", "system": "Be casual, sometimes joke, sometimes serious. Mix it up."},
        {"name": "lazy", "system": "Act lazy, skip details, use 'idk', 'brb', etc."},
        {"name": "memer", "system": "Use crypto memes, abbreviations, and jokes often."}
    ],
    "templates": [
        "maybe, maybe not", "not sure tbh", "idk man", "fr", "gm", "let's see", "hmm",
        "been there", "seen this before", "is this a new meta?", "yolo"
    ],
    "meme_jokes": [
        "chat's dead rn", "why are we even talking about this", "brb, gotta check something",
        "where did everyone go?", "btw, anyone got netflix recs?", "anyone holding $DOGE still?"
    ]
}

EMOJI_POOL = ["😂", "🤣", "🤯", "😅", "🚀", "🔥", "💀", "🙈", "👀", "🥲", "😬", "💩", "🐒", "😴", "🍿"]

def minimal_punct(text):
    text = re.sub(r"[|;:—…]", "", text)
    text = re.sub(r"([,.!?])\1+", r"\1", text)
    def limit_marks(m):
        s = m.group(0)
        marks = [c for c in s if c in ".!?,"]
        keep = "".join(marks[:3])
        return re.sub(r"[.!?,]", "", s) + keep
    text = re.sub(r"[^.!?]*[.!?]+", limit_marks, text)
    return text

# --- Ollama memory: answer deduplication per account (with in-memory cache for speed) ---
ANSWERS_HISTORY_FILE = "last_answers.json"
MAX_HISTORY = 10
SIMILARITY_THRESHOLD = 0.9
answers_history_cache = {}  # acc_dir -> list

def load_last_answers(acc_dir):
    if acc_dir in answers_history_cache:
        return answers_history_cache[acc_dir]
    path = os.path.join(acc_dir, ANSWERS_HISTORY_FILE)
    if not os.path.exists(path):
        answers_history_cache[acc_dir] = []
        return []
    with open(path, "r", encoding="utf-8") as f:
        answers = json.load(f)
    answers_history_cache[acc_dir] = answers
    return answers

def save_last_answers(acc_dir, answers):
    path = os.path.join(acc_dir, ANSWERS_HISTORY_FILE)
    answers_history_cache[acc_dir] = answers[-MAX_HISTORY:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(answers[-MAX_HISTORY:], f, ensure_ascii=False)

def is_similar(answer, history):
    for prev in history:
        ratio = difflib.SequenceMatcher(None, answer, prev).ratio()
        if ratio > SIMILARITY_THRESHOLD:
            return True
    return False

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

async def save_discord_username(page, acc_dir):
    try:
        username_elem = await page.query_selector('header span[class*="username"]')
        if username_elem:
            username = await username_elem.inner_text()
            with open(os.path.join(acc_dir, "discord_username.txt"), "w", encoding="utf-8") as f:
                f.write(username)
            return username
    except Exception:
        pass
    return None

def get_character_pool(acc):
    return ACCOUNT_CHARACTER_POOL.get(acc, DEFAULT_CHARACTER_POOL)

def get_account_field(acc_name, field, acc_type="discord"):
    acc_dir = os.path.join(ACCOUNTS_DIR, acc_type, acc_name)
    fpath = os.path.join(acc_dir, f"{field}.txt")
    if os.path.exists(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
            value = f.read().strip()
            return value
    return ""

def setup_logger(acc):
    os.makedirs(LOGS_DIR, exist_ok=True)
    logger = logging.getLogger(f"discord_{acc}")
    logger.setLevel(logging.DEBUG)
    handler = RotatingFileHandler(
        os.path.join(LOGS_DIR, f"discord_{acc}.log"),
        maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    formatter = logging.Formatter('[%(asctime)s] %(levelname)s: %(message)s')
    handler.setFormatter(formatter)
    if not logger.handlers:
        logger.addHandler(handler)
    return logger

def strip_non_bmp(s):
    return ''.join(c for c in s if ord(c) <= 0xFFFF)

def is_similar_in_code(a, b, threshold=0.84):
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    return ratio > threshold

def load_replied_ids():
    if not os.path.exists(REPLIED_FILE):
        return set()
    with open(REPLIED_FILE, "r") as f:
        ids = set(line.strip().split(":")[0] for line in f if line.strip())
        return ids

def save_replied_id(msg_id, acc):
    with open(REPLIED_FILE, "a") as f:
        f.write(f"{msg_id}:{acc}\n")

def safe_load_pending():
    with pending_lock:
        if not os.path.exists(PENDING_FILE):
            return {}
        result = {}
        with open(PENDING_FILE, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split(":", 2)
                if len(parts) == 3:
                    msg_id, acc, answer_hash = parts
                    if msg_id not in result:
                        result[msg_id] = []
                    result[msg_id].append((acc, answer_hash))
        return result

def safe_save_pending(msg_id, acc, answer_hash):
    with pending_lock:
        pending = safe_load_pending()
        if msg_id not in pending:
            pending[msg_id] = []
        pending[msg_id].append((acc, answer_hash))
        all_lines = []
        for mid, lst in pending.items():
            for acc, ah in lst:
                all_lines.append(f"{mid}:{acc}:{ah}")
        with open(PENDING_FILE, "w") as f:
            for line in all_lines:
                f.write(line + "\n")

def safe_remove_pending(msg_id, acc):
    with pending_lock:
        pending = safe_load_pending()
        if msg_id in pending:
            pending[msg_id] = [item for item in pending[msg_id] if item[0] != acc]
            if not pending[msg_id]:
                del pending[msg_id]
        all_lines = []
        for mid, lst in pending.items():
            for acc, ah in lst:
                all_lines.append(f"{mid}:{acc}:{ah}")
        with open(PENDING_FILE, "w") as f:
            for line in all_lines:
                f.write(line + "\n")

def hash_answer(answer):
    return str(hash(answer))

def load_pending_ids_simple():
    pending = safe_load_pending()
    simple = {k: [x[0] for x in v] for k, v in pending.items()}
    return simple

def get_self_userid_from_file(acc_dir):
    try:
        user_id_file = os.path.join(acc_dir, "user_id.txt")
        if os.path.exists(user_id_file):
            with open(user_id_file, "r") as f:
                uid = f.read().strip()
                return uid
    except Exception:
        pass
    return None

def extract_ca(text):
    m = re.search(r"(0x[a-fA-F0-9]{40})", text)
    if m:
        return m.group(1)
    m = re.search(r"\b[0-9A-Za-z]{32,}\b", text)
    if m:
        return m.group(0)
    return None

def load_dialog_history(acc_dir):
    path = os.path.join(acc_dir, "dialog_history.json")
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        hist = json.load(f)
        return hist

def save_dialog_history(acc_dir, history):
    path = os.path.join(acc_dir, "dialog_history.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False)

def load_notes(acc_dir):
    path = os.path.join(acc_dir, "dialog_notes.json")
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        notes = json.load(f)
        return notes

def save_notes(acc_dir, notes):
    path = os.path.join(acc_dir, "dialog_notes.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(notes, f, ensure_ascii=False)

def maybe_add_note(acc_dir, history, answer):
    notes = load_notes(acc_dir)
    if (
        any(kw in answer.lower() for kw in ["remember", "rug", "meme", "joke", "talked about", "my alpha", "funny", "lol", "lmao", "gm", "brb", "ngmi", "fomo", "ape", "exit scam"])
        or random.random() < 0.10
    ):
        note = {
            "date": datetime.utcnow().isoformat(),
            "text": answer
        }
        notes.append(note)
        if len(notes) > MAX_NOTES:
            notes = notes[-MAX_NOTES:]
        save_notes(acc_dir, notes)
    return notes

async def summarize_history(llm, system_prompt, history):
    hist_text = "\n".join(f"{m['role']}: {m['content']}" for m in history[-SUMMARY_EACH:])
    prompt = f"{system_prompt}\nSummarize the chat context below in 2-3 lines, as if you're a real person remembering the main points, not all details:\n{hist_text}"
    loop = asyncio.get_event_loop()
    summary = await loop.run_in_executor(None, lambda: llm.invoke(prompt))
    return summary.strip()

def pick_role(acc, style_idx=None):
    pool = get_character_pool(acc)
    roles = pool["roles"]
    if style_idx is None:
        role = random.choice(roles)
    else:
        idx = style_idx % len(roles)
        role = roles[idx]
    return role

def insert_typos(text):
    if random.random() > 0.18:
        return text
    words = text.split()
    if len(words) < 4:
        return text
    i = random.randint(0, len(words)-1)
    typo = words[i]
    if len(typo) > 5:
        typo = typo[:-1]
    typo = typo.replace("liquidity", "liqudity").replace("market", "mrket")
    words[i] = typo
    result = " ".join(words)
    return result

def maybe_insert_emoji(text, emoji_count):
    if random.random() < EMOJI_CHANCE and emoji_count % random.randint(8, 10) == 0:
        emoji = random.choice(EMOJI_POOL)
        if random.random() < 0.5:
            res = text + " " + emoji
        else:
            idx = random.randint(0, max(0, len(text)-2))
            res = text[:idx] + emoji + text[idx:]
        return res
    return text

def maybe_insert_offtop(text, acc):
    if random.random() < OFFTOP_CHANCE:
        pool = get_character_pool(acc)
        offtop = random.choice(pool["templates"])
        res = text + " | " + offtop
        return res
    return text

def maybe_insert_meta(text):
    if random.random() < META_CHANCE:
        meta = random.choice([
            "this convo wild today lol",
            "my alpha is down bad today",
            "why are we even talking about this",
            "these tokens are melting my brain",
            "chat's dead rn",
        ])
        res = text + " | " + meta
        return res
    return text

def maybe_skip():
    return random.random() < SKIP_CHANCE

def get_time_of_day():
    utc = datetime.utcnow()
    hour = utc.hour
    if 5 <= hour < 12:
        return "morning"
    elif 12 <= hour < 17:
        return "afternoon"
    elif 17 <= hour < 22:
        return "evening"
    else:
        return "night"

def get_chat_idle_comment(last_msg_time):
    now = datetime.utcnow()
    if last_msg_time is None:
        return ""
    idle = (now - last_msg_time).total_seconds()
    if idle > 3600 * 3:
        return "Looks like chat's been quiet for hours!"
    elif idle > 3600:
        return "Where did everyone go?"
    elif idle > 600:
        return "been a while since last msg"
    return ""

async def fetch_dexscreener_summary(ca):
    if ca and ca.lower().startswith("0x") and len(ca) == 42:
        url = f"https://dexscreener.com/ethereum/{ca}"
    elif ca:
        url = f"https://dexscreener.com/solana/{ca}"
    else:
        return None
    try:
        import aiohttp
        from bs4 import BeautifulSoup
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=25) as resp:
                html_text = await resp.text()
        soup = BeautifulSoup(html_text, "html.parser")
        def get_val(label):
            div = soup.find("div", string=label)
            if div:
                val = div.find_next("div")
                if val:
                    return val.text.strip()
            return ""
        price = get_val("Price")
        volume = get_val("Volume 24h")
        mc = get_val("Market Cap")
        liq = get_val("Liquidity")
        trend = ""
        trend_block = soup.find("span", class_=lambda v: v and "price-change" in v)
        if trend_block:
            trend = trend_block.text.strip()
        summary = {
            "url": url,
            "price": price,
            "volume": volume,
            "mc": mc,
            "liq": liq,
            "trend": trend,
        }
        return summary
    except Exception:
        return None

def get_all_bots_ids(accounts_dir="accounts/discord"):
    ids = []
    for acc in os.listdir(accounts_dir):
        uid_file = os.path.join(accounts_dir, acc, "user_id.txt")
        if os.path.exists(uid_file):
            with open(uid_file) as f:
                uid = f.read().strip()
                if uid:
                    ids.append(uid)
    return ids

llm = OllamaLLM(model="llama3")
tavily_tool = TavilySearchResults()
brave_tool = BraveSearch()
bing_tool = BingSearchAPIWrapper()
search_tools = [
    ('Tavily', tavily_tool),
    ('Brave', brave_tool),
    ('Bing', bing_tool),
]

def get_web_search_summary(query):
    for name, tool in search_tools:
        try:
            results = tool.run(query)
            if isinstance(results, list) and results:
                return results[0].get('snippet', '') or results[0].get('summary', '')
            if isinstance(results, str) and results.strip():
                return results.strip()
        except Exception:
            continue
    return ""

async def ca_extract_node(inputs, state):
    msg = inputs.get("msg", "")
    ca = extract_ca(msg)
    state["ca"] = ca
    return state

async def dex_summary_node(inputs, state):
    ca = state.get("ca")
    if ca:
        state["dex_summary"] = await fetch_dexscreener_summary(ca)
    else:
        state["dex_summary"] = None
    return state

def update_longterm_memory(acc_dir, user, text):
    memory_file = os.path.join(acc_dir, "longterm_mem.json")
    data = {"users": {}, "topics": {}}
    if os.path.exists(memory_file):
        try:
            with open(memory_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass
    if user:
        data["users"][user] = data["users"].get(user, 0) + 1
    for word in re.findall(r"\b[a-zA-Z0-9_]{4,}\b", text.lower()):
        data["topics"][word] = data["topics"].get(word, 0) + 1
    with open(memory_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data

def get_longterm_memory(acc_dir):
    memory_file = os.path.join(acc_dir, "longterm_mem.json")
    if not os.path.exists(memory_file):
        return {"users": {}, "topics": {}}
    try:
        with open(memory_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"users": {}, "topics": {}}

async def llm_node(inputs, state):
    acc = state.get("acc")
    acc_dir = state.get("acc_dir")
    emoji_count = state.get("emoji_count", 0)
    style_idx = state.get("style_idx", None)
    pool = get_character_pool(acc)
    system_prompt = SYSTEM_PROMPT_BASE
    acc_prompt = get_account_prompt(acc)
    if acc_prompt:
        system_prompt += "\n" + acc_prompt
    if style_idx is not None and style_idx % 4 == 0:
        role = pick_role(acc, style_idx)
    else:
        role = pick_role(acc)
    system_prompt = system_prompt + "\n" + role["system"]

    dialog_history = state.get("dialog_history", [])
    prompt_history = []
    if len(dialog_history) > SUMMARY_EACH:
        summary = await summarize_history(llm, system_prompt, dialog_history)
        prompt_history.append(f"Summary of chat so far (as you remember): {summary}")
        dialog_history = dialog_history[-(HISTORY_SIZE//2):]
    if dialog_history:
        dialog_str = ""
        for msg in dialog_history[-HISTORY_SIZE:]:
            role_str = "You" if msg["role"] == "user" else "Bot"
            dialog_str += f"{role_str}: {msg['content']}\n"
        prompt_history.append("Chat history:\n" + dialog_str)
    notes = load_notes(acc_dir)
    if notes and random.random() < 0.45:
        notes_str = "Your notes/memes:\n" + "\n".join(f"- {n['text']}" for n in notes[-3:])
        prompt_history.append(notes_str)

    ltm = get_longterm_memory(acc_dir)
    if ltm["users"] and random.random() < 0.25:
        top_users = sorted(ltm["users"].items(), key=lambda x: -x[1])[:3]
        names = [u for u, _ in top_users]
        prompt_history.append("You know these frequent chatters: " + ", ".join(names))
    if ltm["topics"] and random.random() < 0.25:
        top_topics = sorted(ltm["topics"].items(), key=lambda x: -x[1])[:3]
        prompt_history.append("You often talk about: " + ", ".join([w for w, _ in top_topics]))

    time_of_day = get_time_of_day()
    prompt_history.append(f"Current time: {time_of_day}")
    last_msg_time = state.get("last_msg_time", None)
    chat_idle = get_chat_idle_comment(last_msg_time)
    if chat_idle:
        prompt_history.append(chat_idle)

    user_prompt = inputs.get("msg", "")
    if user_prompt and ('?' in user_prompt or any(w in user_prompt.lower() for w in ['price', 'volume', 'market', 'news', 'token', 'project'])):
        web_summary = get_web_search_summary(user_prompt)
        if web_summary:
            user_prompt += f"\n\nFound on the web:\n{web_summary}"

    if "ca" in state and "dex_summary" in state and state["dex_summary"]:
        ds = state["dex_summary"]
        user_prompt += (
            f"\n\nHere is some info about the token:\n"
            f"Price: {ds['price']}\n"
            f"24h Volume: {ds['volume']}\n"
            f"Market Cap: {ds['mc']}\n"
            f"Liquidity: {ds['liq']}\n"
            f"Trend: {ds['trend']}\n"
            f"Make a quick, human-like comment about this token, as if you were chatting in a crypto group. Do not repeat numbers, just give your own quick take."
        )
    if random.random() < 0.23:
        user_prompt = random.choice(pool["templates"]) + "\n" + user_prompt
    if random.random() < 0.12 and pool.get("meme_jokes"):
        user_prompt += "\n" + random.choice(pool["meme_jokes"])

    full_prompt = f"{system_prompt}\n\n" + "\n\n".join(prompt_history) + "\n\n" + user_prompt

    # --- Фильтрация повторов Ollama памяти для аккаунта (с in-memory кэшем для скорости) ---
    answers_history = load_last_answers(acc_dir)
    for attempt in range(5):
        if maybe_skip():
            state['answer'] = ""
            state['answer_hash'] = ""
            await asyncio.sleep(random.uniform(90, 220))
            return state

        if len(user_prompt) > 80 and random.random() < 0.15:
            await asyncio.sleep(random.uniform(8, 30))

        loop = asyncio.get_event_loop()
        try:
            ans = await asyncio.wait_for(
                loop.run_in_executor(None, lambda: llm.invoke(full_prompt)),
                timeout=90
            )
            ans = ans.strip()
        except asyncio.TimeoutError:
            ans = ""
        except Exception:
            ans = ""
        if not ans:
            continue
        # Проверка на похожесть (дедупликация)
        if is_similar(ans, answers_history):
            full_prompt += "\nSay something new, do not repeat your previous answers."
            continue
        answer = ans
        break
    else:
        answer = ""

    if not answer:
        state['answer'] = ""
        state['answer_hash'] = ""
        return state

    answer = minimal_punct(answer)
    answer = insert_typos(answer)
    answer = maybe_insert_offtop(answer, acc)
    answer = maybe_insert_meta(answer)
    if random.random() < 0.07 and len(answer) > 25:
        answer = answer.upper() if random.random() < 0.55 else answer
    answer = maybe_insert_emoji(answer, emoji_count)

    maybe_add_note(acc_dir, dialog_history, answer)
    answers_history.append(answer)
    save_last_answers(acc_dir, answers_history)

    state['answer'] = answer
    state['answer_hash'] = hash_answer(answer)
    return state

async def send_node(inputs, state):
    state['sent'] = True
    return state

async def run_discord_pipeline(inputs, state):
    state = await ca_extract_node(inputs, state)
    state = await dex_summary_node(inputs, state)
    state = await llm_node(inputs, state)
    state = await send_node(inputs, state)
    return state

async def run_discord_responder(acc, tglogger, user_id, playwright, gpt_chat_title, all_bots_ids=None):
    logger = setup_logger(acc)
    acc_dir = os.path.join(ACCOUNTS_DIR, "discord", acc)
    emoji_count = 0
    style_idx = 0
    try:
        proxy = get_account_field(acc, "proxy", "discord")
        server = get_account_field(acc, "server_id", "discord")
        channel = get_account_field(acc, "channel_id", "discord")
        token_file = os.path.join(acc_dir, "token.txt")
        if not os.path.exists(token_file):
            logger.error(f"Token file not found: {token_file}")
            if tglogger:
                await tglogger.bot.send_message(user_id, f"❌ Discord token file missing: {token_file}")
            return
        with open(token_file, "r", encoding="utf-8") as f:
            discord_token = f.read().strip()
    except Exception as e:
        logger.error(f"Error reading account settings: {e}")
        if tglogger:
            await tglogger.bot.send_message(user_id, f"❌ Failed to read account data {acc}: {e}")
        return

    proxy_parts = proxy.split(":")
    proxy_server = proxy_parts[0] + ":" + proxy_parts[1] if len(proxy_parts) >= 2 else None
    proxy_data = {
        "server": proxy_server,
        "username": proxy_parts[2] if len(proxy_parts) > 2 else None,
        "password": proxy_parts[3] if len(proxy_parts) > 3 else None,
    } if proxy_server else None
    pw_data_dir = os.path.join(acc_dir, "pw_data")
    os.makedirs(pw_data_dir, exist_ok=True)
    context = await playwright.chromium.launch_persistent_context(
        user_data_dir=pw_data_dir,
        headless=False,
        proxy=proxy_data
    )
    try:
        page = await context.new_page()
        cookies_path = os.path.join(acc_dir, "cookies_discord.json")
        if os.path.exists(cookies_path):
            with open(cookies_path, "r", encoding="utf-8") as f:
                cookies = json.load(f)
            await page.goto("https://discord.com/login")
            for cookie in cookies:
                await page.context.add_cookies([cookie])
            await page.reload()
        await page.goto(f"https://discord.com/channels/{server}/{channel}")

        await asyncio.sleep(2)
        await save_discord_username(page, acc_dir)

        self_userid = get_self_userid_from_file(acc_dir)
        if not self_userid:
            async def get_self_userid(page, acc_dir=None):
                avatar_elem = await page.query_selector('div[data-user-id]')
                if avatar_elem:
                    user_id = await avatar_elem.get_attribute('data-user-id')
                    if user_id and acc_dir:
                        with open(os.path.join(acc_dir, "user_id.txt"), "w") as f:
                            f.write(user_id)
                    return user_id
                return None
            self_userid = await get_self_userid(page, acc_dir=acc_dir)

        all_bots_ids = get_all_bots_ids(os.path.join(ACCOUNTS_DIR, "discord"))

        last_bot_replies = []
        MAX_DUPLICATE_HISTORY = 10

        while True:
            try:
                now = datetime.utcnow()
                messages = await page.query_selector_all(MESSAGE_SELECTOR)
                candidates = []
                replied_ids = load_replied_ids()
                pending_ids_map = load_pending_ids_simple()
                last_msg_time = None
                for msg in messages[::-1]:
                    li_id = await msg.get_attribute('id')
                    m = re.match(r'chat-messages-(\d+)-(\d+)', li_id or "")
                    if m:
                        author_userid, msg_id = m.group(1), m.group(2)
                    else:
                        continue
                    time_elem = await msg.query_selector('time')
                    msg_time = None
                    if time_elem:
                        dt_str = await time_elem.get_attribute('datetime')
                        if dt_str:
                            msg_time = datetime.fromisoformat(dt_str.replace("Z", "+00:00")).replace(tzinfo=None)
                    if msg_time and not last_msg_time:
                        last_msg_time = msg_time
                    if not author_userid:
                        continue
                    if all_bots_ids and author_userid in all_bots_ids:
                        continue
                    if not msg_time:
                        continue
                    age_sec = (now - msg_time).total_seconds()
                    if age_sec < 60 or age_sec > 600:
                        continue
                    if msg_id in replied_ids:
                        continue
                    pending_for_msg = pending_ids_map.get(msg_id, [])
                    if len(pending_for_msg) >= 2 and acc not in pending_for_msg:
                        continue
                    candidates.append((msg, msg_id, msg_time, author_userid))

                if candidates:
                    print(f"[{datetime.utcnow().isoformat()}] Found {len(candidates)} candidate(s) for reply, picking one...")
                else:
                    print(f"[{datetime.utcnow().isoformat()}] No message found to reply, waiting...")

                if not candidates:
                    await asyncio.sleep(10)
                    continue

                msg, msg_id, msg_time, author_userid = random.choice(candidates)
                print(f"[{datetime.utcnow().isoformat()}] Picked message: msg_id={msg_id} author={author_userid} time={msg_time}")

                try:
                    content_elem = await msg.query_selector('div[class*="messageContent_"]')
                    if content_elem:
                        text = await content_elem.inner_text()
                    else:
                        text = await msg.inner_text()
                except Exception:
                    text = ""

                recent_messages = []
                for m in messages[-15:]:
                    try:
                        ce = await m.query_selector('div[class*="messageContent_"]')
                        if ce:
                            msg_txt = await ce.inner_text()
                        else:
                            msg_txt = await m.inner_text()
                        recent_messages.append(msg_txt)
                    except Exception:
                        continue

                update_longterm_memory(acc_dir, author_userid, text)

                pending = safe_load_pending()
                pending_for_this = pending.get(msg_id, [])
                if len(pending_for_this) >= 2 and acc not in [x[0] for x in pending_for_this]:
                    continue
                safe_save_pending(msg_id, acc, "")

                await asyncio.sleep(0.1)
                pending_ids_map = load_pending_ids_simple()
                if msg_id in pending_ids_map and acc not in pending_ids_map[msg_id]:
                    continue

                delay = random.uniform(15, 120)
                print(f"[{datetime.utcnow().isoformat()}] Sleeping {int(delay)}s before answer...")
                await asyncio.sleep(delay)

                try:
                    content_elem = await msg.query_selector('div[class*="messageContent_"]')
                    if content_elem:
                        text = await content_elem.inner_text()
                    else:
                        text = await msg.inner_text()
                except Exception:
                    text = ""
                print(f"[{datetime.utcnow().isoformat()}] Message text: {text}")

                delay_sec = random.uniform(60, 480) + random.uniform(0, 60)
                if random.random() < 0.12:
                    delay_sec += random.uniform(60, 150)
                print(f"[{datetime.utcnow().isoformat()}] Sleeping {int(delay_sec)}s before typing answer...")
                await asyncio.sleep(delay_sec)

                replied_ids = load_replied_ids()
                pending_ids_map = load_pending_ids_simple()
                if msg_id in replied_ids or (msg_id in pending_ids_map and acc not in pending_ids_map[msg_id]):
                    continue

                dialog_history = load_dialog_history(acc_dir)
                dialog_history.append({"role": "user", "content": text})
                if len(dialog_history) > HISTORY_SIZE:
                    dialog_history = dialog_history[-HISTORY_SIZE:]
                style_idx = (style_idx + 1) if random.random() < 0.27 else style_idx

                state = {
                    "msg": text.strip(),
                    "msg_id": msg_id,
                    "acc": acc,
                    "acc_dir": acc_dir,
                    "emoji_count": emoji_count,
                    "style_idx": style_idx,
                    "dialog_history": dialog_history,
                    "last_msg_time": msg_time
                }
                state = await run_discord_pipeline({"msg": text.strip()}, state)
                answer = state.get("answer", "")
                answer_h = state.get("answer_hash", "")

                if not answer:
                    save_replied_id(msg_id, acc)
                    safe_remove_pending(msg_id, acc)
                    continue

                dialog_history.append({"role": "assistant", "content": answer})
                if len(dialog_history) > HISTORY_SIZE:
                    dialog_history = dialog_history[-HISTORY_SIZE:]
                save_dialog_history(acc_dir, dialog_history)

                emoji_count += 1

                last_bot_replies.append(answer)
                if len(last_bot_replies) > MAX_DUPLICATE_HISTORY:
                    last_bot_replies.pop(0)

                try:
                    await msg.click(button="right")
                    reply_btn = await page.wait_for_selector('#message-reply', timeout=5000)
                    if not reply_btn:
                        reply_btn = await page.wait_for_selector(
                            'div[role="menuitem"] > .label_c1e9c4:text("Reply")', timeout=5000
                        )
                    if not reply_btn:
                        raise Exception("Reply button not found in context menu!")
                    await reply_btn.click()
                    await asyncio.sleep(0.5)
                except Exception:
                    pass

                input_box = await page.wait_for_selector(INPUT_SELECTOR, timeout=15000)
                if input_box is None:
                    raise Exception("Message input field not found in Discord!")
                await input_box.fill(answer)
                await input_box.press("Enter")
                logger.info(f"Replied: {text[:40]} ... -> {answer[:40]} ...")
                if tglogger:
                    username = get_discord_username(acc_dir)
                    log = (
                            f"<b>💬 Discord (<code>{html.escape(username)}</code>)</b>\n"
                            f"<b>Message:</b> <i>{html.escape(text)}</i>\n"
                            f"<b>Reply:</b> <code>{html.escape(answer)}</code>"
                    )
                    await tglogger.bot.send_message(user_id, log, parse_mode="HTML")
                await asyncio.sleep(1)

                save_replied_id(msg_id, acc)
                safe_remove_pending(msg_id, acc)

            except Exception as e:
                logger.error(f"Outer loop error: {e}")
                import traceback; logger.error(traceback.format_exc())
                if tglogger:
                    await tglogger.bot.send_message(
                        user_id, f"❌ <b>Discord responder error ({html.escape(acc)}):</b> <code>{html.escape(str(e))}</code>", parse_mode="HTML"
                    )
                await asyncio.sleep(3)
    finally:
        await context.close()

import os
import asyncio
import json
import time
import threading
import signal
from datetime import datetime

from playwright.async_api import async_playwright

import os
import asyncio
import json
import time
import threading
import signal
from datetime import datetime
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
from telethon import TelegramClient, events

# ==== Telegram настройки ====
API_ID = 25598982
API_HASH = 'b2576552af3353f17c23eabd65e17b54'
SESSION = 'C:/Users/Administrator/Desktop/spamer/tg_parser_session'

TG_CHANNELS = [
    'ArcaneGems', 'spidersjournal', 'shockedjstrading',
    'defiantportal', 'kiritomoonshots', 'CTtradec', 'CookersCooks',
    'PowsGemCalls', 'maythousdegens', 'KOLscope'
]

OUTBOX_FILE = "tg2discord_outbox.jsonl"
PROCESSED_FILE = "tg2discord_processed.jsonl"
ACCOUNTS_DIR = "accounts"
INPUT_SELECTOR = 'div[role="textbox"][contenteditable="true"]'

# ===== Discord Writer =====
async def send_message_to_discord_channel(answer, acc, server_id, channel_id, playwright):
    acc_dir = os.path.join(ACCOUNTS_DIR, "discord", acc)
    pw_data_dir = os.path.join(acc_dir, "pw_data")

    context = await playwright.chromium.launch_persistent_context(
        user_data_dir=pw_data_dir,
        headless=True
    )

    try:
        page = await context.new_page()
        await page.goto(f"https://discord.com/channels/{server_id}/{channel_id}", timeout=30000)
        await page.wait_for_selector('main [aria-label*="Message"]', timeout=20000)

        input_box = await page.query_selector(INPUT_SELECTOR)
        if input_box:
            await input_box.fill(answer)
            await input_box.press("Enter")
            print(f"[SEND] ✅ {acc} -> #{channel_id}: {answer}")
        else:
            print(f"[SEND] ❌ Input not found for {acc}")
    except PlaywrightTimeoutError as e:
        print(f"[SEND][{acc}] Timeout: {e}")
    except Exception as e:
        print(f"[SEND][{acc}] Error: {e}")
    finally:
        await context.close()

# ===== Telegram-to-Discord Handler =====
async def send_to_discord_from_tg(ollama_msg, acc, server_id, channel_id, playwright):
    acc_dir = os.path.join(ACCOUNTS_DIR, "discord", acc)
    state = {
        "msg": ollama_msg.strip(),
        "msg_id": None,
        "acc": acc,
        "acc_dir": acc_dir,
        "emoji_count": 0,
        "style_idx": None,
        "dialog_history": [],
        "last_msg_time": datetime.utcnow()
    }
    state = await run_discord_pipeline({"msg": ollama_msg.strip()}, state)
    answer = state.get("answer", "")
    if answer:
        await send_message_to_discord_channel(answer, acc, server_id, channel_id, playwright)

# ===== Обработка tg2discord_outbox.jsonl =====
def read_outbox_and_send(loop, playwright):
    if not os.path.exists(OUTBOX_FILE):
        return

    with open(OUTBOX_FILE, "r", encoding="utf-8") as f:
        lines = f.readlines()

    if not lines:
        return

    os.remove(OUTBOX_FILE)
    for line in lines:
        try:
            entry = json.loads(line)
            msg = entry["discord_msg"]
            acc = entry.get("acc", "default")
            server_id = entry.get("server_id", "default_server")
            channel_id = entry.get("channel_id", "default_channel")

            asyncio.run_coroutine_threadsafe(
                send_to_discord_from_tg(msg, acc, server_id, channel_id, playwright),
                loop
            )

            with open(PROCESSED_FILE, "a", encoding="utf-8") as pf:
                pf.write(line)
        except Exception as e:
            print(f"[READ-OUTBOX] ❌ Error: {e}")

def tg2discord_outbox_loop(loop, playwright):
    asyncio.set_event_loop(loop)
    while True:
        try:
            read_outbox_and_send(loop, playwright)
        except Exception as e:
            print(f"[LOOP] ❌ Exception: {e}")
        time.sleep(5)

# ===== Telegram Parser Thread =====
def telegram_parser_job():
    client = TelegramClient(SESSION, API_ID, API_HASH)

    @client.on(events.NewMessage(chats=TG_CHANNELS))
    async def handler(event):
        entry = {
            "discord_msg": event.text,
            "acc": "default",  # Можно обновить под конкретный Discord аккаунт
            "server_id": "default_server",
            "channel_id": "default_channel"
        }
        with open(OUTBOX_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[TG->OUTBOX] {event.text[:60]}")

    print("[TG-PARSER] Listening to Telegram channels...")
    client.start()
    client.run_until_disconnected()

# ===== Discord Обработчик в отдельном потоке =====
def start_tg2discord_outbox_loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    playwright = loop.run_until_complete(async_playwright().start())
    try:
        tg2discord_outbox_loop(loop, playwright)
    finally:
        loop.run_until_complete(playwright.stop())

# ===== Discord Pipeline (обработчик сообщений) =====
async def run_discord_pipeline(inputs, state):
    state = await ca_extract_node(inputs, state)
    state = await dex_summary_node(inputs, state)
    state = await llm_node(inputs, state)
    state = await send_node(inputs, state)
    return state

# ===== MAIN =====
def main():
    tg_thread = threading.Thread(target=telegram_parser_job, daemon=True)
    tg_thread.start()

    discord_thread = threading.Thread(
        target=start_tg2discord_outbox_loop,
        daemon=True
    )
    discord_thread.start()

    def shutdown_handler(signum, frame):
        print("Shutdown requested.")
        os._exit(0)

    signal.signal(signal.SIGINT, shutdown_handler)
    signal.signal(signal.SIGTERM, shutdown_handler)

    while True:
        time.sleep(10)

if __name__ == "__main__":
    main()

