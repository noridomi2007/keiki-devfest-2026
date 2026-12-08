from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import hashlib
import logging
import os
import re
from typing import Any
import urllib.parse
import httpx
from fastapi import APIRouter, Depends, Query, Response

from backend.app.core.config import settings
from backend.app.core.security import require_session

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/tts",
    tags=["tts"],
    dependencies=[Depends(require_session)],
)

_GOOGLE_CLOUD_TTS_URL = "https://texttospeech.googleapis.com/v1/text:synthesize"
_MAX_TTS_CACHE_ITEMS = 200
_TTS_CACHE: OrderedDict[str, tuple[bytes, str]] = OrderedDict()


def _cache_get(key: str) -> tuple[bytes, str] | None:
    item = _TTS_CACHE.get(key)
    if item is not None:
        _TTS_CACHE.move_to_end(key)
    return item


def _cache_put(key: str, audio: bytes, provider: str) -> None:
    if not audio:
        return
    _TTS_CACHE[key] = (audio, provider)
    _TTS_CACHE.move_to_end(key)
    while len(_TTS_CACHE) > _MAX_TTS_CACHE_ITEMS:
        _TTS_CACHE.popitem(last=False)


def clear_tts_cache() -> None:
    """Clear in-memory TTS cache (used by tests)."""
    _TTS_CACHE.clear()


def _get_adc_bearer_token() -> str | None:
    """Obtain a Google Cloud OAuth2 access token via Application Default Credentials (Cloud Run IAM)."""
    try:
        import google.auth
        from google.auth.transport.requests import Request as GoogleAuthRequest

        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not creds.valid:
            creds.refresh(GoogleAuthRequest())
        return getattr(creds, "token", None) or None
    except Exception as exc:
        logger.debug("Google Cloud ADC unavailable for TTS: %s", exc)
        return None


async def _synthesize_google_cloud_tts(text: str) -> bytes | None:
    """Call official Google Cloud Text-to-Speech REST API (vi-VN-Neural2-A) returning a single MP3 stream."""
    api_key = (settings.google_tts_api_key or os.environ.get("GOOGLE_TTS_API_KEY", "")).strip()
    headers: dict[str, str] = {"Content-Type": "application/json; charset=utf-8"}

    if api_key:
        headers["X-Goog-Api-Key"] = api_key
    elif settings.use_cloud_tts or settings.is_cloud_run:
        bearer = await asyncio.to_thread(_get_adc_bearer_token)
        if not bearer:
            return None
        headers["Authorization"] = f"Bearer {bearer}"
    else:
        return None

    voice_name = (settings.google_tts_voice or "vi-VN-Neural2-A").strip()
    lang_code = "-".join(voice_name.split("-")[:2]) if "-" in voice_name else "vi-VN"
    payload = {
        "input": {"text": text},
        "voice": {
            "languageCode": lang_code,
            "name": voice_name,
        },
        "audioConfig": {
            "audioEncoding": "MP3",
            "speakingRate": 0.96,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.post(_GOOGLE_CLOUD_TTS_URL, headers=headers, json=payload)
            if resp.status_code != 200:
                logger.warning("Google Cloud TTS returned status=%s", resp.status_code)
                return None
            data = resp.json()
            audio_b64 = data.get("audioContent")
            if not audio_b64:
                return None
            return base64.b64decode(audio_b64)
    except Exception as exc:
        logger.warning("Google Cloud TTS request error: %s", exc)
        return None


def _split_vietnamese_chunks(text: str, max_chars: int = 175) -> list[str]:
    """Split Vietnamese text by sentence/clause boundaries for local dev fallback."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    parts = re.split(r"(?<=[\.\!\?\;\,\:])\s+", cleaned)
    chunks: list[str] = []
    current = ""
    for part in parts:
        if not part:
            continue
        if len(current) + len(part) + 1 <= max_chars:
            current = f"{current} {part}".strip() if current else part
        else:
            if current:
                chunks.append(current)
            if len(part) <= max_chars:
                current = part
            else:
                words = part.split(" ")
                sub = ""
                for w in words:
                    if len(sub) + len(w) + 1 <= max_chars:
                        sub = f"{sub} {w}".strip() if sub else w
                    else:
                        if sub:
                            chunks.append(sub)
                        sub = w
                current = sub
    if current:
        chunks.append(current)
    return chunks


async def _synthesize_local_dev_fallback(text: str) -> bytes:
    """Local development fallback when Google Cloud TTS key/ADC is not configured."""
    chunks = _split_vietnamese_chunks(text)[:4]
    if not chunks:
        return b""

    audio_buffers: list[bytes] = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer": "https://translate.google.com/",
    }

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=False, headers=headers) as client:
        for chunk in chunks:
            encoded_q = urllib.parse.quote(chunk)
            urls = [
                f"https://translate.google.com/translate_tts?ie=UTF-8&tl=vi&client=tw-ob&q={encoded_q}",
                f"https://translate.googleapis.com/translate_tts?ie=UTF-8&tl=vi&client=gtx&q={encoded_q}",
            ]
            for url in urls:
                try:
                    resp = await client.get(url)
                    ctype = resp.headers.get("content-type", "").lower()
                    if (
                        resp.status_code == 200
                        and len(resp.content) > 256
                        and ("audio" in ctype or "mpeg" in ctype)
                    ):
                        audio_buffers.append(resp.content)
                        break
                except Exception:
                    continue
    return b"".join(audio_buffers)


async def synthesize_vietnamese_tts_bytes(text: str) -> tuple[bytes, str, bool]:
    """Synthesize Vietnamese MP3 audio bytes with LRU cache (reused by HTTP endpoint and Telegram Bot)."""
    cleaned = re.sub(r"\s+", " ", text).strip()[:500]
    if not cleaned:
        return b"", "empty", False

    voice_name = (settings.google_tts_voice or "vi-VN-Neural2-A").strip()
    cache_key = hashlib.sha256(f"{voice_name}:{cleaned}".encode("utf-8")).hexdigest()
    cached = _cache_get(cache_key)
    if cached is not None:
        audio_bytes, provider = cached
        return audio_bytes, provider, True

    audio_bytes = await _synthesize_google_cloud_tts(cleaned)
    provider = "google-cloud-tts"

    if not audio_bytes and not settings.is_cloud_run:
        audio_bytes = await _synthesize_local_dev_fallback(cleaned)
        provider = "dev-fallback" if audio_bytes else "unavailable"
    elif not audio_bytes:
        audio_bytes = b""
        provider = "unavailable"

    if audio_bytes:
        _cache_put(cache_key, audio_bytes, provider)
    return audio_bytes, provider, False


@router.get("")
async def google_vietnamese_tts(
    text: str = Query(..., min_length=1, max_length=1000),
    _session: dict[str, Any] = Depends(require_session),
) -> Response:
    """
    Authenticated Vietnamese TTS endpoint:
    - Uses official Google Cloud Text-to-Speech API (vi-VN-Neural2-A) via API key or Cloud Run ADC
    - Caches synthesized MP3 audio in bounded LRU cache (200 items)
    - Falls back cleanly in local development when Cloud TTS credentials are absent
    """
    audio_bytes, provider, cache_hit = await synthesize_vietnamese_tts_bytes(text)
    if not audio_bytes:
        status_code = 204 if provider == "empty" else 503
        return Response(
            status_code=status_code,
            headers={"X-TTS-Provider": provider, "Cache-Control": "no-store"},
        )

    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-TTS-Provider": provider,
            "X-TTS-Cache": "HIT" if cache_hit else "MISS",
        },
    )
