import httpx
from pxrs.config import get_settings

s = get_settings()
key = s.llm_api_key
print("key prefix:", key[:6], "| length:", len(key))
print("expected for an API key: 'AIzaSy' and length 39\n")

r = httpx.post(
    f"https://generativelanguage.googleapis.com/v1beta/models/{s.llm_model}:generateContent",
    params={"key": key},
    json={"contents": [{"parts": [{"text": "say ok"}]}]},
    timeout=30,
)
print("status:", r.status_code)
print("body:", r.text[:1500])