import random
import asyncio
from datetime import datetime
import requests
from concurrent.futures import ThreadPoolExecutor

def get_replied_ids_file(account_id):
    return f"replied_ids_{account_id}.txt"

def message_already_replied(msg_id, account_id):
    fname = get_replied_ids_file(account_id)
    try:
        with open(fname, 'r') as f:
            ids = set(line.strip() for line in f)
    except FileNotFoundError:
        ids = set()
    return str(msg_id) in ids

def register_reply(msg_id, account_id):
    fname = get_replied_ids_file(account_id)
    with open(fname, 'a') as f:
        f.write(f"{msg_id}\n")

DUMB_REPLIES = [
    "lol wut is that",
    "I just woke up wtf is going on",
    "bruh fr?",
    "wait what?",
    "no idea tbh",
    "i'm lost lol",
    "bro my brain isn’t working rn",
    "man idk",
    "hard to say, ngl",
    "bro ask again later"
]

def distort_text(text):
    replacements = [
        ("you", "u"), ("are", "r"), ("for", "4"),
        ("your", "ur"), ("and", "&"), ("to", "2"),
        ("with", "w/"), ("okay", "ok"), ("thanks", "thx"),
    ]
    for old, new in replacements:
        text = text.replace(old, new)
    if random.random() < 0.2:
        text = text.lower()
    if random.random() < 0.15:
        text += random.choice([" lol", " fr", " tbh", " ngl"])
    if random.random() < 0.15 and len(text) > 7:
        pos = random.randint(1, len(text)-2)
        text = text[:pos] + text[pos+1] + text[pos] + text[pos+2:]
    return text

PERSONAS = [
    "You're a degenerate meme trader, always joking.",
    "You're a sleepy, half-distracted lurker.",
    "You're a hype-man, but rarely use emojis.",
    "You're a sarcastic, edgy trader.",
]

DISCORD_PROMPT = (
    "You're chatting in a Discord server about crypto. You're not an AI. "
    "You're a real user — sometimes make typos, sometimes reply late or skip messages. "
    "Use slang or jokes if the vibe fits, but rarely use emojis. Be natural and short, under 1-2 sentences. "
    "Imagine you're just vibing, half-distracted."
)

TIME_WINDOW_SECONDS = 15
OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "llama3"

async def extract_msg_time(msg):
    ts_elem = await msg.query_selector('time')
    if not ts_elem:
        parent = await msg.evaluate_handle("node => node.parentElement")
        for _ in range(4):
            if not parent:
                break
            ts_elem = await parent.query_selector('time')
            if ts_elem:
                break
            parent = await parent.evaluate_handle("node => node.parentElement")
    if not ts_elem:
        print("DEBUG: <time> element not found")
        return None
    ts_str = await ts_elem.get_attribute('datetime')
    print("DEBUG: datetime attribute =", ts_str)
    if not ts_str:
        print("DEBUG: No datetime attribute in <time>")
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(ts_str, fmt)
        except Exception as e:
            print("DEBUG: datetime parse error:", e)
            continue
    return None

def ollama_generate_sync(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False
    }
    try:
        resp = requests.post(OLLAMA_URL, json=payload, timeout=90)
        resp.raise_for_status()
        data = resp.json()
        if "response" in data:
            return data["response"].strip()
        elif "text" in data:
            return data["text"].strip()
        else:
            return ""
    except Exception as e:
        print(f"OLLAMA ERROR: {e}")
        return ""

async def ollama_generate(prompt):
    loop = asyncio.get_event_loop()
    with ThreadPoolExecutor() as pool:
        return await loop.run_in_executor(pool, ollama_generate_sync, prompt)

async def human_ollama_reply(prompt: str, msg=None, msg_id=None, account_id=None) -> str | None:
    if msg_id is not None and account_id is not None and message_already_replied(msg_id, account_id):
        print(f"DEBUG: Уже отвечали на это сообщение (msg_id={msg_id}, account_id={account_id}), пропускаем")
        return None
    if msg is not None:
        now = datetime.utcnow()
        msg_time = await extract_msg_time(msg)
        if (not msg_time) or ((now - msg_time).total_seconds() > TIME_WINDOW_SECONDS):
            print(f"DEBUG: Слишком старое сообщение (msg_time={msg_time}), пропускаем")
            return None
    await asyncio.sleep(random.uniform(1.5, 3.0))
    if random.random() > 0.65:
        if random.random() < 0.33:
            return None
        reply = random.choice(DUMB_REPLIES)
        if msg_id is not None and account_id is not None:
            register_reply(msg_id, account_id)
        return reply
    persona_prompt = (
        DISCORD_PROMPT
        + f"\n[account_id:{account_id or 'none'} salt:{random.randint(1000, 9999)}]"
        + "\n" + random.choice(PERSONAS) + "\n" + prompt
    )
    answer = await ollama_generate(persona_prompt)
    answer = distort_text(answer)
    answer = ". ".join(answer.split(".")[:2]).strip()
    if not answer:
        return None
    if msg_id is not None and account_id is not None:
        register_reply(msg_id, account_id)
    return answer