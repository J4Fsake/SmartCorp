"""
Quick check: is GEMINI_API_KEY valid?

Usage (local):
    cd server && python -m app.tests.test_gemini_key

Usage (docker):
    docker compose exec worker-heavy python -m app.tests.test_gemini_key
"""

import requests

from app.core.config import get_settings
from app.services.gemini_client import (
    GEMINI_GENERATE_URL,
    build_text_embed_request,
    gemini_auth_headers,
    gemini_batch_embed_url,
    gemini_embed_content_url,
    get_gemini_api_key,
    is_gemini_api_key_configured,
)


def check_gemini_key() -> bool:
    if not is_gemini_api_key_configured():
        print("❌ GEMINI_API_KEY chưa được cấu hình (vẫn là placeholder hoặc thiếu trong server/.env).")
        return False

    settings = get_settings()
    key = get_gemini_api_key()
    print(f"🔑 Key bắt đầu bằng: {key[:10]}...")
    print(f"📐 Embedding model: {settings.GEMINI_EMBEDDING_MODEL} (dim={settings.GEMINI_EMBEDDING_OUTPUT_DIMENSIONALITY})")
    headers = gemini_auth_headers(key)

    # Test 1: embedContent (single)
    payload = build_text_embed_request("hello")
    resp = requests.post(gemini_embed_content_url(), json=payload, headers=headers, timeout=15)
    if resp.status_code == 200:
        dim = len(resp.json().get("embedding", {}).get("values", []))
        expected = settings.GEMINI_EMBEDDING_OUTPUT_DIMENSIONALITY
        if dim != expected:
            print(f"⚠️ Embedding dim={dim}, expected {expected}")
        else:
            print(f"✅ embedContent hoạt động tốt! (vector dim={dim})")
    else:
        print(f"❌ embedContent lỗi: {resp.status_code} - {resp.text[:200]}")
        return False

    # Test 2: batchEmbedContents (same path as ingestion)
    batch_payload = {"requests": [build_text_embed_request("hello")]}
    resp_batch = requests.post(
        gemini_batch_embed_url(),
        json=batch_payload,
        headers=headers,
        timeout=15,
    )
    if resp_batch.status_code != 200:
        print(f"❌ batchEmbedContents lỗi: {resp_batch.status_code} - {resp_batch.text[:200]}")
        return False
    print("✅ batchEmbedContents API hoạt động tốt!")

    # Test 3: GenerateContent API
    url2 = GEMINI_GENERATE_URL.format(model=settings.GEMINI_GENERATE_MODEL)
    payload2 = {"contents": [{"parts": [{"text": "Say hi in 3 words"}]}]}
    resp2 = requests.post(url2, json=payload2, headers=headers, timeout=15)
    if resp2.status_code == 200:
        text = resp2.json()["candidates"][0]["content"]["parts"][0]["text"]
        print(f"✅ GenerateContent API hoạt động tốt! Response: {text.strip()[:50]}")
    else:
        print(f"❌ GenerateContent API lỗi: {resp2.status_code} - {resp2.text[:200]}")
        return False

    print("\n🎉 Gemini API Key hoạt động bình thường!")
    return True


if __name__ == "__main__":
    check_gemini_key()
