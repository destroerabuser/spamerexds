import requests
import asyncio
import json

async def process_post_with_ollama(prompt: str, model="llama3"):
    url = "http://localhost:11434/api/chat"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}]
    }
    loop = asyncio.get_event_loop()
    def request_sync():
        resp = requests.post(url, json=payload, timeout=60)
        return resp.text
    text = await loop.run_in_executor(None, request_sync)
    result = ""
    for line in text.strip().splitlines():
        try:
            data = json.loads(line)
            if "message" in data and "content" in data["message"]:
                result += data["message"]["content"]
        except Exception:
            continue
    return result.strip()