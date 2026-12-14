from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from typing import Any
import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.core.errors import ApiError
from backend.app.core.security import (
    _get_client_ip,
    bump_household_token_version,
    clear_session_cookie,
    create_session_token,
    extract_all_tokens,
    get_optional_session,
    rate_limiter,
    require_session,
    revoke_session_token,
    set_session_cookie,
)
from backend.app.models import PasswordChangeRequest
from backend.app.repositories import repo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])

_ACCOUNT_MAX_FAILS = 5
_ACCOUNT_LOCK_SECONDS = 300.0
_OTP_TTL_SECONDS = 300
_OTP_MAX_ATTEMPTS = 5
_OTP_PHONE_LIMIT = 3
_OTP_IP_LIMIT = 6
_OTP_WINDOW_SECONDS = 600.0
_REGISTER_LOCKS: dict[str, asyncio.Lock] = {}
_OTP_LOCKS: dict[str, asyncio.Lock] = {}


def _get_otp_lock(otp_key: str) -> asyncio.Lock:
    if len(_OTP_LOCKS) > 5000:
        idle = [k for k, lk in _OTP_LOCKS.items() if not lk.locked()]
        for k in idle[:2500]:
            _OTP_LOCKS.pop(k, None)
    lock = _OTP_LOCKS.get(otp_key)
    if lock is None:
        lock = asyncio.Lock()
        _OTP_LOCKS[otp_key] = lock
    return lock


def _public_household(hh: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(hh or {})
    out.pop("token_version", None)
    return out


def _otp_provider_configured() -> bool:
    return bool(
        (settings.zalo_zns_access_token and settings.zalo_zns_template_id)
        or settings.otp_webhook_url
    )


def _hash_otp(purpose: str, norm_phone: str, code: str) -> str:
    msg = f"{purpose}:{norm_phone}:{code.strip()}".encode("utf-8")
    return hmac.new(settings.session_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _generate_otp_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _enforce_otp_rate_limit(request: Request, norm_phone: str, purpose: str) -> None:
    if not settings.enable_rate_limit:
        return
    client_ip = _get_client_ip(request)
    ok_phone, _, retry_phone = rate_limiter.check(
        f"otp_phone:{purpose}:{norm_phone}",
        limit=_OTP_PHONE_LIMIT,
        window_seconds=_OTP_WINDOW_SECONDS,
    )
    if not ok_phone:
        raise ApiError(
            status_code=429,
            code="OTP_RATE_LIMITED",
            message=f"Bạn vừa yêu cầu quá nhiều mã OTP cho số này. Vui lòng thử lại sau {retry_phone} giây.",
        )
    ok_ip, _, retry_ip = rate_limiter.check(
        f"otp_ip:{purpose}:{client_ip}",
        limit=_OTP_IP_LIMIT,
        window_seconds=_OTP_WINDOW_SECONDS,
    )
    if not ok_ip:
        raise ApiError(
            status_code=429,
            code="OTP_RATE_LIMITED",
            message=f"Thiết bị của bạn yêu cầu mã OTP quá nhanh. Vui lòng thử lại sau {retry_ip} giây.",
        )


async def _deliver_otp(norm_phone: str, otp_code: str, purpose: str) -> tuple[bool, str]:
    """Deliver a 6-digit OTP via Zalo ZNS, configured SMS webhook, or local dev server log."""
    if settings.zalo_zns_access_token and settings.zalo_zns_template_id:
        zalo_phone = f"84{norm_phone[1:]}" if norm_phone.startswith("0") else norm_phone
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
                resp = await client.post(
                    "https://business.openapi.zalo.me/message/template",
                    headers={
                        "access_token": settings.zalo_zns_access_token,
                        "Content-Type": "application/json",
                    },
                    json={
                        "phone": zalo_phone,
                        "template_id": settings.zalo_zns_template_id,
                        "template_data": {"otp": otp_code},
                        "tracking_id": f"keiki_{purpose}_{secrets.token_hex(6)}",
                    },
                )
                body = resp.json() if resp.status_code == 200 else {}
                if resp.status_code == 200 and int(body.get("error", -1)) == 0:
                    return True, "zalo_zns"
                logger.warning("Zalo ZNS OTP delivery failed (status=%s): %s", resp.status_code, body)
        except Exception as exc:
            logger.warning("Zalo ZNS OTP delivery exception: %s", exc)

    if settings.otp_webhook_url:
        headers = {"Content-Type": "application/json"}
        if settings.otp_webhook_token:
            headers["Authorization"] = f"Bearer {settings.otp_webhook_token}"
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
                resp = await client.post(
                    settings.otp_webhook_url,
                    headers=headers,
                    json={
                        "phone": norm_phone,
                        "otp": otp_code,
                        "purpose": purpose,
                        "app": "Keiki",
                    },
                )
                if 200 <= resp.status_code < 300:
                    return True, "webhook"
                logger.warning("OTP webhook delivery failed (status=%s)", resp.status_code)
        except Exception as exc:
            logger.warning("OTP webhook delivery exception: %s", exc)

    if not settings.is_cloud_run:
        logger.info("[DEV OTP] purpose=%s phone=%s code=%s (expires in %ds)", purpose, norm_phone, otp_code, _OTP_TTL_SECONDS)
        return True, "dev_log"

    return False, "unconfigured"


async def _verify_and_consume_otp(purpose: str, norm_phone: str, otp_code: str) -> None:
    clean_code = (otp_code or "").strip()
    if len(clean_code) != 6 or not clean_code.isdigit():
        raise ApiError(
            status_code=400,
            code="INVALID_OR_EXPIRED_OTP",
            message="Mã OTP không hợp lệ (cần đúng 6 chữ số) hoặc đã hết hạn.",
        )
    otp_key = f"{purpose}:{norm_phone}"
    async with _get_otp_lock(otp_key):
        rec = repo.get_otp(otp_key)
        now = int(time.time())
        if not rec or int(rec.get("expires_at", 0)) < now:
            if rec:
                repo.delete_otp(otp_key)
            raise ApiError(
                status_code=400,
                code="INVALID_OR_EXPIRED_OTP",
                message="Mã OTP không đúng hoặc đã hết hạn. Vui lòng yêu cầu mã mới.",
            )

        attempts = int(rec.get("attempts", 0))
        if attempts >= _OTP_MAX_ATTEMPTS:
            repo.delete_otp(otp_key)
            raise ApiError(
                status_code=429,
                code="OTP_MAX_ATTEMPTS_EXCEEDED",
                message="Bạn đã nhập sai mã OTP quá nhiều lần. Vui lòng yêu cầu mã OTP mới.",
            )

        expected_hash = str(rec.get("code_hash", ""))
        provided_hash = _hash_otp(purpose, norm_phone, clean_code)
        if not hmac.compare_digest(provided_hash, expected_hash):
            next_attempts = attempts + 1
            if next_attempts >= _OTP_MAX_ATTEMPTS:
                repo.delete_otp(otp_key)
                raise ApiError(
                    status_code=429,
                    code="OTP_MAX_ATTEMPTS_EXCEEDED",
                    message="Bạn đã nhập sai mã OTP quá 5 lần. Mã cũ đã bị hủy, vui lòng gửi mã mới.",
                )
            repo.save_otp(otp_key, {**rec, "attempts": next_attempts})
            raise ApiError(
                status_code=400,
                code="INVALID_OR_EXPIRED_OTP",
                message=f"Mã OTP không chính xác (còn {_OTP_MAX_ATTEMPTS - next_attempts} lần thử).",
            )

        repo.delete_otp(otp_key)


def _get_register_lock(norm_phone: str) -> asyncio.Lock:
    if len(_REGISTER_LOCKS) > 5000:
        idle = [k for k, lk in _REGISTER_LOCKS.items() if not lk.locked()]
        for k in idle[:2500]:
            _REGISTER_LOCKS.pop(k, None)
    lock = _REGISTER_LOCKS.get(norm_phone)
    if lock is None:
        lock = asyncio.Lock()
        _REGISTER_LOCKS[norm_phone] = lock
    return lock


def _normalize_phone(phone: str) -> str:
    return re.sub(r"[^0-9]", "", phone or "")


def _is_truthy_verified(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() == "true"
    return False


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    actual_salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=actual_salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return actual_salt.hex(), digest.hex()


def _verify_password(password: str, salt_hex: str, expected_hash_hex: str) -> bool:
    if not password or len(password) > 256:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
        _, computed_hex = _hash_password(password, salt)
        return hmac.compare_digest(computed_hex, expected_hash_hex)
    except Exception:
        return False


# Dummy hash precomputed at module import to keep timing consistent on unknown phones
_DUMMY_SALT_HEX, _DUMMY_HASH_HEX = _hash_password("dummy-timing-guard-placeholder")


class RegisterRequest(BaseModel):
    phone: str = Field(max_length=30)
    password: str = Field(max_length=256)
    owner: str = Field(max_length=120)
    name: str = Field(max_length=120)
    tax_code: str = Field(default="", max_length=30)
    address: str = Field(default="TP. Hồ Chí Minh", max_length=240)
    otp_code: str = Field(default="", max_length=12)


class OtpSendRequest(BaseModel):
    phone: str = Field(max_length=30)
    purpose: str = Field(default="register", max_length=20)


class ForgotPasswordRequest(BaseModel):
    phone: str = Field(max_length=30)


class ForgotPasswordConfirmRequest(BaseModel):
    phone: str = Field(max_length=30)
    otp_code: str = Field(max_length=12)
    new_password: str = Field(max_length=256)


class LoginRequest(BaseModel):
    owner: str = Field(default="", max_length=120)
    name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=30)
    password: str | None = Field(default=None, max_length=256)
    tax_code: str = Field(default="", max_length=30)
    address: str = Field(default="TP. Hồ Chí Minh", max_length=240)
    email: str | None = Field(default=None, max_length=160)
    picture: str | None = Field(default=None, max_length=512)
    auth_method: str = Field(default="phone", max_length=20)


class GoogleOAuthLoginRequest(BaseModel):
    access_token: str | None = Field(default=None, max_length=4096)
    credential: str | None = Field(default=None, max_length=8192)
    email: str | None = Field(default=None, max_length=160)
    name: str | None = Field(default=None, max_length=120)
    picture: str | None = Field(default=None, max_length=512)
    shop_name: str = Field(default="Hộ kinh doanh (Google)", max_length=120)
    tax_code: str = Field(default="", max_length=30)
    address: str = Field(default="TP. Hồ Chí Minh", max_length=240)


@router.post("/register")
async def register_household(
    payload: RegisterRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    norm_phone = _normalize_phone(payload.phone)
    if len(norm_phone) < 8 or len(norm_phone) > 15:
        raise ApiError(
            status_code=400,
            code="INVALID_PHONE",
            message="Số điện thoại không hợp lệ (cần 8-15 chữ số).",
        )

    password = payload.password or ""
    if len(password) < 8 or len(password) > 256:
        raise ApiError(
            status_code=400,
            code="WEAK_PASSWORD",
            message="Mật khẩu phải có từ 8 đến 256 ký tự.",
        )

    owner = payload.owner.strip() or "Chủ hộ kinh doanh"
    shop_name = payload.name.strip() or "Hộ kinh doanh cá thể"
    tax_code = payload.tax_code.strip()
    address = payload.address.strip() or "TP. Hồ Chí Minh"

    async with _get_register_lock(norm_phone):
        if repo.get_user_by_phone(norm_phone) is not None:
            raise ApiError(
                status_code=409,
                code="PHONE_ALREADY_REGISTERED",
                message="Số điện thoại này đã được đăng ký. Vui lòng chuyển sang tab Đăng nhập.",
            )

        if settings.require_register_otp:
            await _verify_and_consume_otp("register", norm_phone, payload.otp_code)

        hid = f"hh_{secrets.token_hex(8)}"
        salt_hex, hash_hex = await asyncio.to_thread(_hash_password, password)

        repo.save_user(
            norm_phone,
            {
                "phone": norm_phone,
                "display_phone": payload.phone.strip(),
                "household_id": hid,
                "salt": salt_hex,
                "password_hash": hash_hex,
                "owner": owner,
            },
        )

        hh_info = {
            "id": hid,
            "name": shop_name,
            "owner": owner,
            "phone": payload.phone.strip(),
            "tax_code": tax_code,
            "address": address,
            "email": "",
            "picture": "",
            "auth_method": "password",
        }
        repo.save_household(hid, hh_info)
    token = create_session_token(
        household_id=hid,
        owner=owner,
        email="",
        auth_method="password",
    )
    set_session_cookie(response, request, token)
    return {
        "status": "ok",
        "household": hh_info,
        "message": f"Đã đăng ký thành công tài khoản {owner} ({shop_name})!",
    }


@router.post("/login")
async def login_household(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    if payload.auth_method == "preset":
        raise ApiError(
            status_code=403,
            code="DEMO_DISABLED",
            message="Tài khoản mẫu đã bị tắt. Vui lòng đăng ký hoặc đăng nhập bằng tài khoản riêng / Google.",
        )

    norm_phone = _normalize_phone(payload.phone)
    provided_pw = payload.password or ""
    user = repo.get_user_by_phone(norm_phone) if norm_phone else None
    active_sess = get_optional_session(request)
    is_trusted_owner_session = bool(
        active_sess and user and active_sess.get("hid") == user.get("household_id")
    )

    fail_key = f"acct_fail:{norm_phone}" if norm_phone else ""
    if fail_key and not is_trusted_owner_session:
        acct_blocked, retry_after = rate_limiter.is_blocked(
            fail_key,
            limit=_ACCOUNT_MAX_FAILS,
            window_seconds=_ACCOUNT_LOCK_SECONDS,
        )
        if acct_blocked:
            raise ApiError(
                status_code=429,
                code="ACCOUNT_TEMPORARILY_LOCKED",
                message=(
                    f"Tài khoản tạm thời bị khóa do nhập sai mật khẩu quá {_ACCOUNT_MAX_FAILS} lần. "
                    f"Vui lòng thử lại sau {retry_after} giây."
                ),
            )

    if payload.auth_method not in {"phone", "password"}:
        raise ApiError(
            status_code=401,
            code="INVALID_AUTH_METHOD",
            message="Phương thức đăng nhập không hợp lệ.",
        )

    if not user:
        await asyncio.to_thread(_verify_password, provided_pw or "invalid", _DUMMY_SALT_HEX, _DUMMY_HASH_HEX)
        if fail_key:
            rate_limiter.record_hit(fail_key, _ACCOUNT_LOCK_SECONDS)
        raise ApiError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Số điện thoại hoặc mật khẩu không chính xác.",
        )
    if not await asyncio.to_thread(_verify_password, provided_pw, user["salt"], user["password_hash"]):
        if fail_key:
            rate_limiter.record_hit(fail_key, _ACCOUNT_LOCK_SECONDS)
        raise ApiError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Số điện thoại hoặc mật khẩu không chính xác.",
        )

    if fail_key:
        rate_limiter.clear_key(fail_key)

    hid = user["household_id"]
    hh_info = repo.get_household(hid) or {
        "id": hid,
        "name": payload.name.strip() or "Hộ kinh doanh cá thể",
        "owner": user.get("owner") or payload.owner.strip() or "Chủ hộ kinh doanh",
        "phone": user.get("display_phone") or payload.phone.strip(),
        "tax_code": payload.tax_code.strip(),
        "address": payload.address.strip() or "TP. Hồ Chí Minh",
        "email": "",
        "picture": "",
        "auth_method": "password",
    }
    repo.save_household(hid, hh_info)

    token = create_session_token(
        household_id=hid,
        owner=str(hh_info["owner"]),
        email=str(hh_info.get("email", "")),
        auth_method="password",
    )
    set_session_cookie(response, request, token)
    return {
        "status": "ok",
        "household": _public_household(hh_info),
        "message": f"Xin chào {hh_info['owner']} ({hh_info['name']})!",
    }


@router.post("/google")
async def login_with_google(
    payload: GoogleOAuthLoginRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    """Verify Google OAuth2 access_token or ID token JWT (checking aud & email_verified) and derive isolated household ID from sub/email."""
    user_sub = ""
    user_email = ""
    user_name = ""
    user_picture = ""
    expected_cid = (settings.google_client_id or os.environ.get("GOOGLE_CLIENT_ID", "")).strip()
    if not expected_cid:
        raise ApiError(
            status_code=401,
            code="GOOGLE_CLIENT_ID_NOT_CONFIGURED",
            message="Hệ thống chưa cấu hình GOOGLE_CLIENT_ID để đối chiếu chữ ký aud.",
        )

    if payload.access_token:
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
                resp = await client.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers={"Authorization": f"Bearer {payload.access_token}"},
                )
                if resp.status_code != 200:
                    raise ApiError(
                        status_code=401,
                        code="INVALID_GOOGLE_TOKEN",
                        message="Không thể xác thực access_token Google OAuth2. Vui lòng thử lại.",
                    )
                info = resp.json()
                aud_val = info.get("aud") or info.get("azp") or info.get("issued_to")
                if expected_cid and not aud_val:
                    ti_resp = await client.get(
                        "https://oauth2.googleapis.com/tokeninfo",
                        headers={"Authorization": f"Bearer {payload.access_token}"},
                    )
                    if ti_resp.status_code == 200:
                        ti_info = ti_resp.json()
                        aud_val = ti_info.get("aud") or ti_info.get("azp") or ti_info.get("issued_to")
        except ApiError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("Google OAuth userinfo network error: %s", type(exc).__name__)
            raise ApiError(
                status_code=503,
                code="GOOGLE_AUTH_UNAVAILABLE",
                message="Không thể kết nối máy chủ Google để xác thực lúc này. Vui lòng thử lại sau.",
            ) from exc
        if expected_cid and aud_val != expected_cid:
            raise ApiError(
                status_code=401,
                code="GOOGLE_AUDIENCE_MISMATCH",
                message="Token Google không khớp với Google Client ID của hệ thống.",
            )
        if not _is_truthy_verified(info.get("email_verified")):
            raise ApiError(
                status_code=401,
                code="UNVERIFIED_GOOGLE_EMAIL",
                message="Email Google chưa được xác minh (email_verified).",
            )
        user_sub = str(info.get("sub", "")).strip()
        user_email = str(info.get("email", "")).strip().lower()
        user_name = str(info.get("name", "")).strip()
        user_picture = str(info.get("picture", "")).strip()
        if not user_email and not user_sub:
            raise ApiError(
                status_code=401,
                code="MISSING_GOOGLE_IDENTITY",
                message="Token Google thiếu thông tin định danh email/sub.",
            )

    elif payload.credential:
        if not expected_cid:
            raise ApiError(
                status_code=401,
                code="GOOGLE_CLIENT_ID_NOT_CONFIGURED",
                message="Hệ thống chưa cấu hình GOOGLE_CLIENT_ID để đối chiếu chữ ký aud.",
            )
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
                resp = await client.get(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"id_token": payload.credential},
                )
        except httpx.HTTPError as exc:
            logger.warning("Google OAuth tokeninfo network error: %s", type(exc).__name__)
            raise ApiError(
                status_code=503,
                code="GOOGLE_AUTH_UNAVAILABLE",
                message="Không thể kết nối máy chủ Google để xác thực lúc này. Vui lòng thử lại sau.",
            ) from exc
        if resp.status_code != 200:
            raise ApiError(
                status_code=401,
                code="INVALID_GOOGLE_JWT",
                message="ID Token Google không hợp lệ hoặc đã hết hạn.",
            )
        info = resp.json()
        iss_val = str(info.get("iss") or "").strip()
        if iss_val and iss_val not in {"https://accounts.google.com", "accounts.google.com"}:
            raise ApiError(
                status_code=401,
                code="INVALID_GOOGLE_ISSUER",
                message="Nguồn phát hành ID Token Google không hợp lệ.",
            )
        if expected_cid and info.get("aud") != expected_cid:
            raise ApiError(
                status_code=401,
                code="GOOGLE_AUDIENCE_MISMATCH",
                message="Token Google không khớp với Google Client ID của hệ thống.",
            )
        if not _is_truthy_verified(info.get("email_verified")):
            raise ApiError(
                status_code=401,
                code="UNVERIFIED_GOOGLE_EMAIL",
                message="Email Google chưa được xác minh (email_verified).",
            )
        user_sub = str(info.get("sub", "")).strip()
        user_email = str(info.get("email", "")).strip().lower()
        user_name = str(info.get("name", "")).strip()
        user_picture = str(info.get("picture", "")).strip()
        if not user_email and not user_sub:
            raise ApiError(
                status_code=401,
                code="MISSING_GOOGLE_IDENTITY",
                message="ID Token Google thiếu thông tin định danh email/sub.",
            )

    else:
        raise ApiError(
            status_code=401,
            code="GOOGLE_TOKEN_REQUIRED",
            message="Yêu cầu xác thực Google OAuth token hợp lệ.",
        )

    if not user_email and not user_name and not user_sub:
        raise ApiError(
            status_code=400,
            code="MISSING_GOOGLE_PROFILE",
            message="Thiếu thông tin tài khoản Google.",
        )

    owner_display = user_name or (user_email.split("@")[0] if user_email else "Google User")
    identity_key = user_sub or user_email or owner_display.lower()
    hid = f"gg_{hashlib.sha256(identity_key.encode('utf-8')).hexdigest()[:24]}"

    existing_hh = repo.get_household(hid) or {}
    default_shop = "Hộ kinh doanh (Google)"
    custom_shop = (
        payload.shop_name.strip()
        if payload.shop_name and payload.shop_name.strip() != default_shop
        else ""
    )
    hh_info = {
        **existing_hh,
        "id": hid,
        "name": custom_shop or existing_hh.get("name") or default_shop,
        "owner": existing_hh.get("owner") or owner_display,
        "phone": existing_hh.get("phone") or "",
        "tax_code": payload.tax_code.strip() or existing_hh.get("tax_code", ""),
        "address": existing_hh.get("address") or payload.address,
        "email": user_email,
        "picture": user_picture or existing_hh.get("picture", ""),
        "auth_method": "google",
    }
    repo.save_household(hid, hh_info)
    token = create_session_token(
        household_id=hid,
        owner=str(hh_info["owner"]),
        email=user_email,
        auth_method="google",
    )
    set_session_cookie(response, request, token)
    return {
        "status": "ok",
        "household": _public_household(hh_info),
        "message": f"Đã đăng nhập bằng Google: {hh_info['owner']} ({user_email})!",
    }


@router.post("/logout")
async def logout_household(request: Request, response: Response) -> dict[str, str]:
    for tok in extract_all_tokens(request):
        revoke_session_token(tok)
    clear_session_cookie(response, request)
    return {"status": "ok", "message": "Đã đăng xuất và thu hồi phiên an toàn."}


@router.post("/otp/send")
async def send_phone_otp(
    payload: OtpSendRequest,
    request: Request,
) -> dict[str, object]:
    purpose = (payload.purpose or "register").strip().lower()
    if purpose not in {"register", "reset"}:
        raise ApiError(
            status_code=400,
            code="INVALID_OTP_PURPOSE",
            message="Mục đích gửi mã OTP không hợp lệ.",
        )
    norm_phone = _normalize_phone(payload.phone)
    if len(norm_phone) < 8 or len(norm_phone) > 15:
        raise ApiError(
            status_code=400,
            code="INVALID_PHONE",
            message="Số điện thoại không hợp lệ (cần 8-15 chữ số).",
        )
    _enforce_otp_rate_limit(request, norm_phone, purpose)
    if settings.is_cloud_run and not _otp_provider_configured():
        raise ApiError(
            status_code=503,
            code="OTP_PROVIDER_NOT_CONFIGURED",
            message="Hệ thống chưa kết nối cổng gửi mã OTP (Zalo ZNS / SMS). Vui lòng liên hệ quản trị viên hoặc đăng nhập bằng Google.",
        )

    # Prevent SMS/ZNS pumping on unregistered phones for password-reset OTPs
    if purpose == "reset" and repo.get_user_by_phone(norm_phone) is None:
        _hash_otp("reset", norm_phone, "000000")
        channel = "zalo_zns" if (settings.zalo_zns_access_token and settings.zalo_zns_template_id) else (
            "webhook" if settings.otp_webhook_url else "dev_log"
        )
        return {
            "status": "ok",
            "channel": channel,
            "expires_in_seconds": _OTP_TTL_SECONDS,
            "message": "Nếu số điện thoại đã đăng ký trên Keiki, mã xác thực OTP 6 chữ số đã được gửi (hiệu lực 5 phút).",
        }

    otp_code = _generate_otp_code()
    delivered, channel = await _deliver_otp(norm_phone, otp_code, purpose)
    if not delivered:
        raise ApiError(
            status_code=503,
            code="OTP_DELIVERY_FAILED",
            message="Không thể gửi mã OTP lúc này. Vui lòng thử lại sau ít phút.",
        )
    repo.save_otp(
        f"{purpose}:{norm_phone}",
        {
            "phone": norm_phone,
            "purpose": purpose,
            "code_hash": _hash_otp(purpose, norm_phone, otp_code),
            "expires_at": int(time.time()) + _OTP_TTL_SECONDS,
            "attempts": 0,
        },
    )
    return {
        "status": "ok",
        "channel": channel,
        "expires_in_seconds": _OTP_TTL_SECONDS,
        "message": "Mã xác thực OTP 6 chữ số đã được gửi (hiệu lực 5 phút).",
    }


@router.post("/forgot-password/request")
async def request_forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
) -> dict[str, object]:
    norm_phone = _normalize_phone(payload.phone)
    if len(norm_phone) < 8 or len(norm_phone) > 15:
        raise ApiError(
            status_code=400,
            code="INVALID_PHONE",
            message="Số điện thoại không hợp lệ (cần 8-15 chữ số).",
        )
    _enforce_otp_rate_limit(request, norm_phone, "reset")
    if settings.is_cloud_run and not _otp_provider_configured():
        raise ApiError(
            status_code=503,
            code="OTP_PROVIDER_NOT_CONFIGURED",
            message="Cổng gửi mã OTP đặt lại mật khẩu (Zalo ZNS / SMS) chưa được cấu hình trên máy chủ. Vui lòng liên hệ hỗ trợ hoặc dùng tài khoản Google.",
        )

    user = repo.get_user_by_phone(norm_phone)
    channel = "zalo_zns" if (settings.zalo_zns_access_token and settings.zalo_zns_template_id) else (
        "webhook" if settings.otp_webhook_url else "dev_log"
    )
    if user is not None:
        otp_code = _generate_otp_code()
        delivered, channel = await _deliver_otp(norm_phone, otp_code, "reset")
        if not delivered:
            raise ApiError(
                status_code=503,
                code="OTP_DELIVERY_FAILED",
                message="Không thể gửi mã OTP lúc này. Vui lòng thử lại sau ít phút.",
            )
        repo.save_otp(
            f"reset:{norm_phone}",
            {
                "phone": norm_phone,
                "purpose": "reset",
                "code_hash": _hash_otp("reset", norm_phone, otp_code),
                "expires_at": int(time.time()) + _OTP_TTL_SECONDS,
                "attempts": 0,
            },
        )
    else:
        # Constant-time dummy work to prevent account enumeration by response timing
        _hash_otp("reset", norm_phone, "000000")

    return {
        "status": "ok",
        "channel": channel,
        "expires_in_seconds": _OTP_TTL_SECONDS,
        "message": "Nếu số điện thoại đã đăng ký trên Keiki, mã xác thực OTP 6 chữ số đã được gửi (hiệu lực 5 phút).",
    }


@router.post("/forgot-password/confirm")
async def confirm_forgot_password(
    payload: ForgotPasswordConfirmRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    norm_phone = _normalize_phone(payload.phone)
    if len(norm_phone) < 8 or len(norm_phone) > 15:
        raise ApiError(
            status_code=400,
            code="INVALID_PHONE",
            message="Số điện thoại không hợp lệ.",
        )
    if len(payload.new_password or "") < 8 or len(payload.new_password or "") > 256:
        raise ApiError(
            status_code=400,
            code="WEAK_PASSWORD",
            message="Mật khẩu mới phải có từ 8 đến 256 ký tự.",
        )

    await _verify_and_consume_otp("reset", norm_phone, payload.otp_code)

    user = repo.get_user_by_phone(norm_phone)
    if not user:
        raise ApiError(
            status_code=400,
            code="INVALID_OR_EXPIRED_OTP",
            message="Mã OTP không đúng hoặc đã hết hạn.",
        )

    new_salt, new_hash = await asyncio.to_thread(_hash_password, payload.new_password)
    hid = str(user["household_id"])
    persisted_ver = max(
        int(user.get("token_version") or 1),
        repo.get_household_persisted_token_version(hid),
    )
    new_ver = bump_household_token_version(hid, min_version=persisted_ver + 1)
    rate_limiter.clear_key(f"acct_fail:{norm_phone}")

    updated_user = {
        **user,
        "salt": new_salt,
        "password_hash": new_hash,
        "token_version": str(new_ver),
    }
    repo.save_user(norm_phone, updated_user)

    hh_info = dict(repo.get_household(hid) or {}) or {
        "id": hid,
        "name": "Hộ kinh doanh cá thể",
        "owner": user.get("owner") or "Chủ hộ kinh doanh",
        "phone": user.get("display_phone") or payload.phone.strip(),
        "tax_code": "",
        "address": "TP. Hồ Chí Minh",
        "email": "",
        "picture": "",
        "auth_method": "password",
    }
    hh_info["token_version"] = str(new_ver)
    repo.save_household(hid, hh_info)

    fresh_token = create_session_token(
        household_id=hid,
        owner=str(hh_info.get("owner") or user.get("owner") or "Chủ hộ"),
        email=str(hh_info.get("email") or ""),
        auth_method="password",
        token_version=new_ver,
    )
    set_session_cookie(response, request, fresh_token)
    return {
        "status": "ok",
        "household": _public_household(hh_info),
        "message": "Đã đặt lại mật khẩu thành công! Các phiên cũ đã bị đăng xuất an toàn.",
    }


@router.post("/change-password")
async def change_account_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, str]:
    hid = str(session.get("hid", ""))
    pw_fail_key = f"acct_fail:pwchg:{hid}"
    if settings.enable_rate_limit:
        pw_blocked, retry_after = rate_limiter.is_blocked(
            pw_fail_key,
            limit=_ACCOUNT_MAX_FAILS,
            window_seconds=_ACCOUNT_LOCK_SECONDS,
        )
        if pw_blocked:
            raise ApiError(
                status_code=429,
                code="ACCOUNT_TEMPORARILY_LOCKED",
                message=(
                    f"Bạn đã nhập sai mật khẩu hiện tại quá {_ACCOUNT_MAX_FAILS} lần. "
                    f"Vui lòng thử lại sau {retry_after} giây."
                ),
            )

    user = repo.get_user_by_household(hid)
    user_key = str(user.get("phone") or "") if user else ""
    if not user_key:
        hh = repo.get_household(hid)
        hh_phone = _normalize_phone(str((hh or {}).get("phone") or ""))
        if hh_phone:
            candidate = repo.get_user_by_phone(hh_phone)
            if candidate and candidate.get("household_id") == hid:
                user = candidate
                user_key = hh_phone
    if not user_key or not user:
        raise ApiError(
            status_code=400,
            code="PASSWORD_NOT_APPLICABLE",
            message="Tài khoản đăng nhập qua Google không sử dụng mật khẩu SĐT.",
        )
    pw_ok = await asyncio.to_thread(
        _verify_password,
        payload.current_password,
        user.get("salt", ""),
        user.get("password_hash", ""),
    )
    if not pw_ok:
        rate_limiter.record_hit(pw_fail_key, _ACCOUNT_LOCK_SECONDS)
        raise ApiError(
            status_code=401,
            code="INVALID_CURRENT_PASSWORD",
            message="Mật khẩu hiện tại không đúng.",
        )

    rate_limiter.clear_key(pw_fail_key)
    if len(payload.new_password or "") < 8 or len(payload.new_password or "") > 256:
        raise ApiError(
            status_code=400,
            code="WEAK_PASSWORD",
            message="Mật khẩu mới phải có từ 8 đến 256 ký tự.",
        )

    new_salt, new_hash = await asyncio.to_thread(_hash_password, payload.new_password)
    # Revoke active session tokens BEFORE bumping version, and read persisted version first to avoid multi-instance downgrade
    for tok in extract_all_tokens(request):
        revoke_session_token(tok)
    persisted_ver = max(
        int(user.get("token_version") or 1),
        repo.get_household_persisted_token_version(hid),
    )
    new_ver = bump_household_token_version(hid, min_version=persisted_ver + 1)

    updated_user = {
        **user,
        "salt": new_salt,
        "password_hash": new_hash,
        "token_version": str(new_ver),
    }
    repo.save_user(user_key, updated_user)

    hh_info = dict(repo.get_household(hid) or {}) or {
        "id": hid,
        "name": "Hộ kinh doanh cá thể",
        "owner": str(session.get("owner") or user.get("owner") or "Chủ hộ"),
        "phone": str(user.get("display_phone") or user_key),
        "auth_method": "password",
    }
    hh_info["token_version"] = str(new_ver)
    repo.save_household(hid, hh_info)

    fresh_token = create_session_token(
        household_id=hid,
        owner=str(session.get("owner") or user.get("owner") or "Chủ hộ"),
        email=str(session.get("email") or ""),
        auth_method="password",
        token_version=new_ver,
    )
    set_session_cookie(response, request, fresh_token)
    return {"status": "ok", "message": "Đã đổi mật khẩu thành công và thu hồi các phiên cũ!"}
