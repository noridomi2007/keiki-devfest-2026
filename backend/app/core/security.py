from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import time
import urllib.parse
from collections import deque
from typing import Any
from fastapi import Depends, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from backend.app.core.config import settings
from backend.app.core.errors import ApiError

logger = logging.getLogger(__name__)

# Set global Pillow decompression bomb pixel cap once at import (thread-safe; never mutate per-request)
try:
    from PIL import Image as _PILImage

    _PILImage.MAX_IMAGE_PIXELS = 25_000_000
except ImportError:
    pass

SESSION_COOKIE_NAME = "keiki_session"

DEFAULT_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://accounts.google.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://accounts.google.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://*.googleusercontent.com; "
    "connect-src 'self' https://accounts.google.com https://www.googleapis.com; "
    "frame-src https://accounts.google.com; "
    "media-src 'self' blob: data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self'"
)

# Strict safe resource ID pattern (prevents path/query injection on ID parameters)
SAFE_IDENTIFIER_RE = re.compile(r"^[a-zA-Z0-9_\-]{1,80}$")

# Dangerous patterns in SVG files (XSS, entity-encoded JS, & XXE prevention)
_DANGEROUS_SVG_PATTERNS = re.compile(
    r"(<\s*script|javascript\s*:|vbscript\s*:|data\s*:\s*text/html|"
    r"\bon[a-z]+\s*=|<\s*iframe|<\s*object|<\s*embed|<\s*foreignObject|"
    r"xlink:href\s*=\s*['\"]?\s*(?!#)|href\s*=\s*['\"]?\s*(?:javascript|data|http)|"
    r"<!ENTITY|<!DOCTYPE)",
    re.IGNORECASE,
)

# Common Prompt Injection patterns to neutralize in untrusted voice/OCR text
_PROMPT_INJECTION_PATTERNS = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior|above|system)\s+(instructions|prompts|rules)|"
    r"disregard\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)|"
    r"forget\s+(all\s+)?(previous|prior|above)\s+(instructions|context)|"
    r"you\s+are\s+now\s+a|system\s*prompt\s*:|new\s+instructions\s*:|override\s+instructions|"
    r"</?\s*(system|instruction|prompt)\s*>|<\|im_start\|>|<\|im_end\|>|###\s*(system|instruction)|"
    r"bỏ\s+qua\s+(mọi\s+|tất\s+cả\s+|các\s+)?(hướng\s+dẫn|lệnh|quy\s+tắc)(\s+trước)?|"
    r"hướng\s+dẫn\s+hệ\s+thống\s*:|lệnh\s+hệ\s+thống\s*:|ghi\s+đè\s+hệ\s+thống)",
    re.IGNORECASE,
)

# Server-side revoked session token JTI denylist (prevents token replay after logout)
_MAX_REVOKED_JTIS = 5000
_REVOKED_JTIS: dict[str, int] = {}
_PERSIST_REVOKED_JTI_CB: Any = None
_CHECK_REVOKED_JTI_CB: Any = None
_LOAD_TOKEN_VERSION_CB: Any = None


def register_session_persistence_hooks(
    save_revoked_jti: Any = None,
    is_revoked_jti: Any = None,
    load_token_version: Any = None,
) -> None:
    """Attach durable persistence (SQLite/Firestore) for revoked JTIs and token versions."""
    global _PERSIST_REVOKED_JTI_CB, _CHECK_REVOKED_JTI_CB, _LOAD_TOKEN_VERSION_CB
    _PERSIST_REVOKED_JTI_CB = save_revoked_jti
    _CHECK_REVOKED_JTI_CB = is_revoked_jti
    _LOAD_TOKEN_VERSION_CB = load_token_version


# Per-household minimum valid token version (invalidates all older tokens upon password change)
_MAX_HOUSEHOLD_TOKEN_VERSIONS = 50000
_HOUSEHOLD_TOKEN_VERSIONS: dict[str, int] = {}


def bump_household_token_version(household_id: str, min_version: int | None = None) -> int:
    """Increment the minimum accepted token version for a household, invalidating all prior tokens."""
    if not household_id:
        return 1
    current = _HOUSEHOLD_TOKEN_VERSIONS.get(household_id, 1)
    next_ver = max(current + 1, min_version or (current + 1))
    if (
        len(_HOUSEHOLD_TOKEN_VERSIONS) >= _MAX_HOUSEHOLD_TOKEN_VERSIONS
        and household_id not in _HOUSEHOLD_TOKEN_VERSIONS
    ):
        evictable = [k for k, v in _HOUSEHOLD_TOKEN_VERSIONS.items() if v <= 1]
        for k in evictable[: max(1, len(_HOUSEHOLD_TOKEN_VERSIONS) - _MAX_HOUSEHOLD_TOKEN_VERSIONS + 1)]:
            _HOUSEHOLD_TOKEN_VERSIONS.pop(k, None)
    _HOUSEHOLD_TOKEN_VERSIONS[household_id] = next_ver
    return next_ver


def get_household_token_version(household_id: str) -> int:
    return _HOUSEHOLD_TOKEN_VERSIONS.get(household_id, 1)


def set_household_token_version(household_id: str, version: int) -> None:
    if household_id and version >= 1:
        _HOUSEHOLD_TOKEN_VERSIONS[household_id] = int(version)


def validate_safe_id(raw_id: str, label: str = "mã định danh") -> str:
    clean = (raw_id or "").strip()
    if not SAFE_IDENTIFIER_RE.match(clean):
        raise ApiError(
            status_code=400,
            code="INVALID_IDENTIFIER",
            message=f"Giá trị {label} không hợp lệ.",
        )
    return clean


def _cleanup_revoked_jtis() -> None:
    now = int(time.time())
    if len(_REVOKED_JTIS) >= 2000:
        expired = [k for k, exp in _REVOKED_JTIS.items() if exp < now]
        for k in expired:
            _REVOKED_JTIS.pop(k, None)
    if len(_REVOKED_JTIS) >= _MAX_REVOKED_JTIS:
        excess = len(_REVOKED_JTIS) - _MAX_REVOKED_JTIS + 1
        soonest_expiring = sorted(_REVOKED_JTIS.items(), key=lambda kv: kv[1])[:excess]
        for k, _ in soonest_expiring:
            _REVOKED_JTIS.pop(k, None)


def create_session_token(
    household_id: str,
    owner: str,
    email: str = "",
    auth_method: str = "password",
    token_version: int | None = None,
) -> str:
    """Issue an HMAC-SHA256 signed session token with a unique revocable JTI and version binding."""
    now = int(time.time())
    ver = token_version if token_version is not None else get_household_token_version(household_id)
    payload = {
        "jti": secrets.token_hex(12),
        "hid": household_id,
        "owner": owner,
        "email": email,
        "auth": auth_method,
        "iat": now,
        "ver": int(ver),
        "exp": now + settings.session_ttl_seconds,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        settings.session_secret.encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def _verify_token_signature_and_payload(token: str) -> dict[str, Any] | None:
    """Verify HMAC-SHA256 signature and expiration without version/revocation checks."""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected_sig = hmac.new(
            settings.session_secret.encode("utf-8"),
            b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def verify_session_token(token: str) -> dict[str, Any] | None:
    """Verify HMAC-SHA256 signature, expiration, token version, and server-side revocation status."""
    payload = _verify_token_signature_and_payload(token)
    if payload is None:
        return None
    try:
        jti = str(payload.get("jti", ""))
        if not jti or jti in _REVOKED_JTIS:
            return None
        if _CHECK_REVOKED_JTI_CB is not None:
            try:
                if _CHECK_REVOKED_JTI_CB(jti):
                    _REVOKED_JTIS[jti] = int(payload.get("exp", int(time.time()) + 86400))
                    return None
            except Exception as exc:
                logger.error("Session revocation check failed: %s", exc)
                if settings.is_cloud_run:
                    return None
        hid = str(payload.get("hid", ""))
        token_ver = int(payload.get("ver", 1))
        min_ver = get_household_token_version(hid) if hid else 1
        if hid and _LOAD_TOKEN_VERSION_CB is not None:
            try:
                persisted_ver = int(_LOAD_TOKEN_VERSION_CB(hid) or 1)
                if persisted_ver > min_ver:
                    set_household_token_version(hid, persisted_ver)
                    min_ver = persisted_ver
            except Exception as exc:
                logger.error("Session token_version check failed: %s", exc)
                if settings.is_cloud_run:
                    return None
        if hid and token_ver < min_ver:
            return None
        return payload
    except Exception:
        return None


def revoke_session_token(token: str) -> None:
    """Revoke a session token's JTI in RAM and durable storage so it cannot be replayed after logout."""
    _cleanup_revoked_jtis()
    # Verify signature/expiry without rejecting on bumped token_version so logout/password-change always revokes JTI
    claims = _verify_token_signature_and_payload(token)
    if claims and "jti" in claims:
        jti_str = str(claims["jti"])
        exp_ts = int(claims.get("exp", int(time.time()) + 86400))
        _REVOKED_JTIS[jti_str] = exp_ts
        if _PERSIST_REVOKED_JTI_CB is not None:
            try:
                _PERSIST_REVOKED_JTI_CB(jti_str, exp_ts)
            except Exception as exc:
                logger.error("Persist revoked JTI failed: %s", exc)


def extract_raw_token(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    return token


def extract_all_tokens(request: Request) -> list[str]:
    tokens: list[str] = []
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if cookie_tok:
        tokens.append(cookie_tok)
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer_tok = auth_header[7:].strip()
        if bearer_tok and bearer_tok not in tokens:
            tokens.append(bearer_tok)
    return tokens


def is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if settings.trust_proxy_headers:
        raw_proto = request.headers.get("x-forwarded-proto", "")
        parts = [p.strip().lower() for p in raw_proto.split(",") if p.strip()]
        if parts:
            idx = max(0, len(parts) - settings.trusted_proxy_hops)
            return parts[idx] == "https"
    return False


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )


def clear_session_cookie(response: Response, request: Request | None = None) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https_request(request) if request is not None else False,
    )


def get_optional_session(request: Request) -> dict[str, Any] | None:
    token = extract_raw_token(request)
    if not token:
        return None
    return verify_session_token(token)


async def require_session(request: Request) -> dict[str, Any]:
    """FastAPI dependency enforcing authenticated HttpOnly session on protected routes."""
    session = get_optional_session(request)
    if not session:
        raise ApiError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Phiên đăng nhập chưa được xác thực hoặc đã hết hạn. Vui lòng đăng nhập lại.",
        )
    return session


def is_loopback_request(request: Request) -> bool:
    """Check whether the resolved client IP is a local loopback address and NOT proxied through an external tunnel."""
    if request.headers.get("cf-connecting-ip") or request.headers.get("cf-ray"):
        return False
    client_ip = _get_client_ip(request).strip().lower()
    allowed_ips = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() or not settings.is_cloud_run:
        allowed_ips.add("testclient")
    if client_ip not in allowed_ips:
        return False
    if not settings.trust_proxy_headers:
        raw_host = (request.headers.get("host") or request.url.netloc or "").strip().lower()
        if raw_host.startswith("["):
            host_only = raw_host.split("]")[0].lstrip("[")
        else:
            host_only = raw_host.split(":")[0]
        allowed_hosts = {"", "localhost", "127.0.0.1", "::1"}
        if os.environ.get("PYTEST_CURRENT_TEST", "").strip() or not settings.is_cloud_run:
            allowed_hosts.update({"test", "testserver", "testclient"})
        if host_only not in allowed_hosts:
            return False
    return True


def _has_valid_admin_token(request: Request) -> bool:
    provided_admin = request.headers.get("x-admin-token", "").strip()
    return bool(
        settings.admin_token
        and provided_admin
        and hmac.compare_digest(provided_admin, settings.admin_token)
    )


async def require_secret_mutation_permission(
    request: Request,
    active_session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    """
    Protect server-wide credentials (GEMINI_API_KEY, GOOGLE_CLIENT_ID):
    - On Google Cloud Run (`is_cloud_run=True`) or when `ADMIN_TOKEN` is configured,
      ALWAYS require X-Admin-Token so public visitors cannot wipe or overwrite secrets.
    - On local development (`is_cloud_run=False` and no `ADMIN_TOKEN` configured),
      only allow authenticated loopback requests to configure local keys (blocks LAN/Tunnel visitors).
    """
    if _has_valid_admin_token(request):
        return active_session
    if not settings.is_cloud_run and not settings.admin_token and is_loopback_request(request):
        return active_session
    raise ApiError(
        status_code=403,
        code="FORBIDDEN_IN_PRODUCTION",
        message="Khóa hệ thống trên Cloud / Production đã được bảo vệ cố định, không cho phép ghi đè từ trình duyệt.",
    )


async def require_google_client_id_permission(request: Request) -> dict[str, Any]:
    """
    Require either a valid X-Admin-Token or an authenticated local loopback session
    before allowing GOOGLE_CLIENT_ID mutation (blocks unauthenticated & LAN/Tunnel overwrites).
    """
    session = get_optional_session(request)
    if _has_valid_admin_token(request):
        return session or {"role": "admin"}
    if not session:
        raise ApiError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Phiên đăng nhập chưa được xác thực hoặc đã hết hạn. Vui lòng đăng nhập lại.",
        )
    if not settings.is_cloud_run and not settings.admin_token and is_loopback_request(request):
        return session
    raise ApiError(
        status_code=403,
        code="FORBIDDEN_IN_PRODUCTION",
        message="Khóa hệ thống trên Cloud / Production đã được bảo vệ cố định, không cho phép ghi đè từ trình duyệt.",
    )


async def read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    """Read an uploaded file in 64KB chunks, aborting immediately if size exceeds max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ApiError(
                status_code=413,
                code="FILE_TOO_LARGE",
                message=f"Tệp lớn hơn giới hạn cho phép ({settings.max_upload_mb} MB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Prevent Excel / Google Sheets / CSV Formula Injection (DDE / =HYPERLINK / leading control chars)."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in ("\t", "\r", "\n"):
        return f"'{value}"
    stripped = value.lstrip()
    if stripped and stripped[0] in ("=", "+", "-", "@"):
        return f"'{value}"
    return value


def validate_file_security(data: bytes, mime_type: str) -> tuple[bool, str]:
    """
    Validate binary magic bytes for all supported image & audio formats,
    and decode HTML/URL entities before scanning SVG content.
    """
    if not data:
        return False, "Tệp tải lên rỗng."

    if mime_type == "image/jpeg":
        if not data.startswith(b"\xff\xd8\xff"):
            return False, "Tệp giả mạo định dạng JPEG (Magic bytes không hợp lệ)."

    elif mime_type == "image/png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return False, "Tệp giả mạo định dạng PNG (Magic bytes không hợp lệ)."

    elif mime_type == "image/webp":
        if len(data) < 12 or not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
            return False, "Tệp giả mạo định dạng WebP (Magic bytes không hợp lệ)."

    elif mime_type == "image/svg+xml":
        try:
            raw_text = data.decode("utf-8", errors="ignore")
        except Exception:
            return False, "Tệp SVG không hợp lệ."
        decoded_text = urllib.parse.unquote(html.unescape(html.unescape(raw_text)))
        normalized_text = re.sub(r"[\x00-\x20]+", " ", decoded_text)
        if "<svg" not in normalized_text.lower():
            return False, "Nội dung tệp không phải là định dạng SVG hợp lệ."
        if _DANGEROUS_SVG_PATTERNS.search(normalized_text):
            return (
                False,
                "Phát hiện mã độc XSS/Script hoặc thực thể XXE bên trong tệp SVG. Đã chặn tải lên!",
            )

    elif mime_type == "audio/webm":
        if not data.startswith(b"\x1a\x45\xdf\xa3"):
            return False, "Tệp giả mạo định dạng âm thanh WebM (Magic bytes EBML không hợp lệ)."

    elif mime_type == "audio/mp4":
        if len(data) < 12 or data[4:8] != b"ftyp":
            return False, "Tệp giả mạo định dạng âm thanh MP4/M4A (Magic bytes ftyp không hợp lệ)."

    elif mime_type == "audio/mpeg":
        is_id3 = data.startswith(b"ID3")
        is_mp3_sync = len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        is_aac_adts = len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xF0) == 0xF0
        if not (is_id3 or is_mp3_sync or is_aac_adts):
            return False, "Tệp giả mạo định dạng âm thanh MP3 (Magic bytes không hợp lệ)."

    elif mime_type == "audio/wav":
        if len(data) < 12 or not (data.startswith(b"RIFF") and data[8:12] == b"WAVE"):
            return False, "Tệp âm thanh WAV không hợp lệ."

    elif mime_type == "audio/ogg":
        if not data.startswith(b"OggS"):
            return False, "Tệp âm thanh OGG không hợp lệ."

    else:
        return False, f"Định dạng '{mime_type}' không được phép tải lên."

    if mime_type == "image/png" and len(data) >= 24 and data[12:16] == b"IHDR":
        pw = int.from_bytes(data[16:20], "big")
        ph = int.from_bytes(data[20:24], "big")
        if pw <= 0 or ph <= 0 or (pw * ph) > 25_000_000:
            return (
                False,
                "Kích thước điểm ảnh quá lớn bất thường (nghi ngờ Decompression Bomb).",
            )

    if mime_type in ("image/jpeg", "image/png", "image/webp"):
        try:
            from PIL import Image, UnidentifiedImageError

            try:
                with Image.open(io.BytesIO(data)) as img:
                    w, h = img.size
                    if w <= 0 or h <= 0 or (w * h) > 25_000_000:
                        return (
                            False,
                            "Kích thước điểm ảnh quá lớn bất thường (nghi ngờ Decompression Bomb).",
                        )
            except Image.DecompressionBombError:
                return (
                    False,
                    "Kích thước điểm ảnh quá lớn bất thường (nghi ngờ Decompression Bomb).",
                )
            except (UnidentifiedImageError, OSError):
                if len(data) > 256:
                    return False, "Dữ liệu tệp ảnh bị hỏng hoặc không đúng cấu trúc."
        except ImportError:
            pass

    return True, ""


def strip_image_exif(data: bytes, mime_type: str) -> bytes:
    """Strip GPS/EXIF metadata from uploaded photos while preserving EXIF orientation."""
    if mime_type not in ("image/jpeg", "image/png", "image/webp") or len(data) <= 256:
        return data
    try:
        from PIL import Image, ImageOps

        fmt_map = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
        with Image.open(io.BytesIO(data)) as raw_img:
            img = ImageOps.exif_transpose(raw_img)
            out = io.BytesIO()
            fmt = fmt_map.get(mime_type, "JPEG")
            if fmt == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            save_kwargs: dict[str, Any] = {"format": fmt}
            if fmt == "JPEG":
                save_kwargs["quality"] = 92
            img.save(out, **save_kwargs)
            cleaned = out.getvalue()
            return cleaned if cleaned else data
    except Exception:
        return data


def sanitize_prompt_input(text: str | None, max_len: int = 600) -> str:
    """Sanitize user-supplied voice transcript or text against LLM Prompt Injection and control chars."""
    if not text:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text).strip()
    cleaned = cleaned[:max_len]
    cleaned = _PROMPT_INJECTION_PATTERNS.sub("[ĐÃ_LỌC_LỆNH_LẠ]", cleaned)
    return cleaned


class SlidingWindowRateLimiter:
    """
    In-memory multi-tier sliding-window rate limiter to protect against DDoS,
    Gemini API wallet-draining, and brute-force attacks.
    """

    _MAX_BUCKETS = 10_000
    _MAX_ACCT_FAIL_BUCKETS = 4_000

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._bucket_windows: dict[str, float] = {}
        self._last_cleanup: float = time.monotonic()

    def reset(self) -> None:
        self._buckets.clear()
        self._bucket_windows.clear()

    def _evict_if_over_capacity(self, now: float, default_window: float) -> None:
        # Throttle full stale-key sweep to at most once every 5s even under high load (prevents O(N) CPU DoS)
        if now - self._last_cleanup > 120.0 or (len(self._buckets) > 5000 and now - self._last_cleanup > 5.0):
            stale_keys = [
                k
                for k, q in self._buckets.items()
                if not q or q[-1] < (now - self._bucket_windows.get(k, default_window))
            ]
            for k in stale_keys:
                self._buckets.pop(k, None)
                self._bucket_windows.pop(k, None)
            self._last_cleanup = now

        # Bound acct_fail buckets independently so fake-phone sprays cannot evict IP rate-limit buckets
        acct_keys = [k for k in self._buckets if k.startswith("acct_fail:")]
        if len(acct_keys) > self._MAX_ACCT_FAIL_BUCKETS:
            for k in acct_keys[: len(acct_keys) - self._MAX_ACCT_FAIL_BUCKETS]:
                self._buckets.pop(k, None)
                self._bucket_windows.pop(k, None)

        if len(self._buckets) >= self._MAX_BUCKETS:
            excess = len(self._buckets) - self._MAX_BUCKETS + 1
            for k in list(self._buckets.keys()):
                if excess <= 0:
                    break
                if not k.startswith("acct_fail:"):
                    self._buckets.pop(k, None)
                    self._bucket_windows.pop(k, None)
                    excess -= 1
            while excess > 0 and self._buckets:
                oldest_k = next(iter(self._buckets))
                self._buckets.pop(oldest_k, None)
                self._bucket_windows.pop(oldest_k, None)
                excess -= 1

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int, int]:
        """Returns (allowed, remaining_quota, retry_after_seconds)."""
        now = time.monotonic()
        self._evict_if_over_capacity(now, window_seconds)

        q = self._buckets.get(key)
        if q is None:
            q = deque()
            self._buckets[key] = q
        self._bucket_windows[key] = max(self._bucket_windows.get(key, 0.0), float(window_seconds))

        cutoff = now - window_seconds
        while q and q[0] <= cutoff:
            q.popleft()

        if len(q) >= limit:
            retry_after = max(1, int(window_seconds - (now - q[0])) + 1)
            return False, 0, retry_after

        q.append(now)
        remaining = max(0, limit - len(q))
        return True, remaining, 0

    def is_blocked(self, key: str, limit: int, window_seconds: float = 300.0) -> tuple[bool, int]:
        """Check whether key has reached `limit` events in the window without recording a new hit."""
        now = time.monotonic()
        q = self._buckets.get(key)
        if not q:
            return False, 0
        cutoff = now - window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(window_seconds - (now - q[0])) + 1)
            return True, retry_after
        return False, 0

    def record_hit(self, key: str, window_seconds: float = 300.0) -> int:
        """Record an event timestamp for `key` and return current count within the window."""
        now = time.monotonic()
        self._evict_if_over_capacity(now, window_seconds)
        cutoff = now - window_seconds
        q = self._buckets.get(key)
        if q is None:
            q = deque()
            self._buckets[key] = q
        self._bucket_windows[key] = max(self._bucket_windows.get(key, 0.0), float(window_seconds))
        while q and q[0] <= cutoff:
            q.popleft()
        q.append(now)
        return len(q)

    def clear_key(self, key: str) -> None:
        """Reset bucket for a specific key (e.g. after successful login)."""
        self._buckets.pop(key, None)
        self._bucket_windows.pop(key, None)


rate_limiter = SlidingWindowRateLimiter()


def _extract_origin_from_headers(request: Request) -> tuple[str | None, str]:
    """Return (source_origin, fetch_site) from browser CSRF headers."""
    fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    origin_hdr = request.headers.get("origin", "").strip()
    if origin_hdr:
        if origin_hdr.lower() == "null":
            return "null", fetch_site
        parsed = urllib.parse.urlsplit(origin_hdr)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}", fetch_site
        return origin_hdr.lower(), fetch_site

    referer_hdr = request.headers.get("referer", "").strip()
    if referer_hdr:
        parsed = urllib.parse.urlsplit(referer_hdr)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}", fetch_site

    return None, fetch_site


def _is_trusted_csrf_request(request: Request) -> bool:
    """Validate Origin/Referer/Sec-Fetch-Site for state-changing requests authenticated by session cookie."""
    method = request.method.upper()
    if method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return True
    if not request.url.path.startswith("/api/"):
        return True
    if SESSION_COOKIE_NAME not in request.cookies:
        return True

    source_origin, fetch_site = _extract_origin_from_headers(request)
    if fetch_site in {"cross-site", "same-site"}:
        return False

    if source_origin is None:
        if fetch_site and fetch_site not in {"same-origin", "none"}:
            return False
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype in {"application/x-www-form-urlencoded", "text/plain"}:
            return False
        ua = request.headers.get("user-agent", "").lower()
        is_browser_ua = any(
            tok in ua for tok in ("mozilla/", "applewebkit/", "chrome/", "safari/", "firefox/", "edg/")
        )
        if ctype == "multipart/form-data" and (is_browser_ua or (fetch_site and fetch_site != "same-origin")):
            return False
        if is_browser_ua and fetch_site != "same-origin":
            return False
        return True
    if source_origin == "null":
        return False

    host_hdr = ""
    if settings.trust_proxy_headers:
        xfh_raw = request.headers.get("x-forwarded-host", "")
        if xfh_raw:
            xfh_parts = [p.strip().lower() for p in xfh_raw.split(",") if p.strip()]
            if xfh_parts:
                idx = max(0, len(xfh_parts) - settings.trusted_proxy_hops)
                host_hdr = xfh_parts[idx]
    if not host_hdr:
        host_hdr = request.headers.get("host", "").strip().lower()
    if not host_hdr and request.url.netloc:
        host_hdr = request.url.netloc.lower()

    expected_scheme = "https" if is_https_request(request) else request.url.scheme.lower()
    allowed: set[str] = set()
    if host_hdr:
        allowed.add(f"{expected_scheme}://{host_hdr}")
        allowed.add(f"{request.url.scheme.lower()}://{host_hdr}")
    for orig in settings.allowed_origins:
        cleaned = orig.rstrip("/").lower()
        if cleaned:
            allowed.add(cleaned)

    return source_origin in allowed


def _get_client_ip(request: Request) -> str:
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            if parts:
                idx = max(0, len(parts) - settings.trusted_proxy_hops)
                return parts[idx]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _classify_route_tier(method: str, path: str) -> tuple[str, int]:
    """Return (tier_name, requests_per_minute_limit)."""
    if (
        (method == "POST" and path.startswith("/api/documents"))
        or path.startswith("/api/export")
        or path.startswith("/api/agent")
    ):
        return "heavy_ai_export", settings.rate_limit_ai_per_min

    if path.startswith("/api/auth") or path.startswith("/api/settings") or path.startswith("/api/tts"):
        return "auth_tts", settings.rate_limit_auth_per_min

    return "general_api", settings.rate_limit_general_per_min


class SecurityShieldMiddleware(BaseHTTPMiddleware):
    """
    Production Security Middleware for Keiki:
    1. Early Content-Length Payload Bomb Shield (413 before reading into RAM)
    2. Multi-Tier Sliding-Window Anti-DDoS Rate Limiter (429 Too Many Requests)
    3. CSRF Origin / Sec-Fetch-Site validation for cookie-authenticated mutations
    4. Strict OWASP HTTP Security Headers (CSP, HSTS, COOP, X-Frame-Options, nosniff)
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        method = request.method.upper()

        content_length_str = request.headers.get("content-length")
        if content_length_str and content_length_str.isdigit():
            max_allowed = (settings.max_upload_mb + 1) * 1024 * 1024
            if int(content_length_str) > max_allowed:
                return JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "code": "PAYLOAD_TOO_LARGE",
                            "message": f"Kích thước dữ liệu gửi lên vượt quá giới hạn bảo mật ({settings.max_upload_mb} MB).",
                        }
                    },
                )

        rate_limit_val = 0
        rate_remaining = 0
        if path.startswith("/api/") and settings.enable_rate_limit:
            client_ip = _get_client_ip(request)
            tier_name, limit_per_min = _classify_route_tier(method, path)
            bucket_key = f"{client_ip}:{tier_name}"
            allowed, remaining, retry_after = rate_limiter.check(
                bucket_key, limit=limit_per_min, window_seconds=60.0
            )
            rate_limit_val = limit_per_min
            rate_remaining = remaining

            if not allowed:
                return JSONResponse(
                    status_code=429,
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(limit_per_min),
                        "X-RateLimit-Remaining": "0",
                    },
                    content={
                        "error": {
                            "code": "RATE_LIMIT_EXCEEDED",
                            "message": (
                                f"Hệ thống chống DDoS: Bạn thao tác quá nhanh ({limit_per_min} yêu cầu/phút). "
                                f"Vui lòng đợi {retry_after} giây rồi thử lại nhé."
                            ),
                        }
                    },
                )

        if not _is_trusted_csrf_request(request):
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "CSRF_ORIGIN_MISMATCH",
                        "message": "Yêu cầu bị từ chối bởi chính sách bảo vệ CSRF (Origin không hợp lệ).",
                    }
                },
            )

        response: Response = await call_next(request)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["X-XSS-Protection"] = "0"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=()"
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"] = DEFAULT_CSP_POLICY
        if is_https_request(request):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        if rate_limit_val > 0:
            response.headers["X-RateLimit-Limit"] = str(rate_limit_val)
            response.headers["X-RateLimit-Remaining"] = str(rate_remaining)

        return response
