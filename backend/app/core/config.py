from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import secrets
from pathlib import Path
from pydantic import BaseModel

VN_TZ = timezone(timedelta(hours=7))


def vn_now() -> datetime:
    """Return current datetime in Vietnam timezone (UTC+7)."""
    return datetime.now(VN_TZ)


def vn_today_iso() -> str:
    """Return today's ISO date string in Vietnam timezone (UTC+7)."""
    return vn_now().strftime("%Y-%m-%d")


def vn_month_iso() -> str:
    """Return current accounting month YYYY-MM in Vietnam timezone (UTC+7)."""
    return vn_now().strftime("%Y-%m")


def _load_local_dotenv() -> None:
    """Load local .env file (if present) without overriding existing OS / Cloud Run env vars."""
    backend_dir = Path(__file__).resolve().parents[2]
    repo_root_dir = Path(__file__).resolve().parents[3]
    candidates = [
        backend_dir / ".env",
        repo_root_dir / ".env",
    ]
    for env_path in candidates:
        if not env_path.is_file():
            continue
        try:
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if key:
                    os.environ.setdefault(key, val)
        except Exception:
            pass


_load_local_dotenv()

# Generated once per process using CSPRNG if SESSION_SECRET is unset (never derived from predictable host/path)
_EPHEMERAL_RUNTIME_SECRET: str = secrets.token_hex(32)


def _get_session_secret() -> str:
    env_sec = os.environ.get("SESSION_SECRET", "").strip()
    if env_sec:
        return env_sec
    return _EPHEMERAL_RUNTIME_SECRET


class AppConfig(BaseModel):
    port: int = int(os.environ.get("PORT", "8080"))
    gcp_project: str = os.environ.get("GCP_PROJECT", "").strip()
    gcs_bucket: str = os.environ.get("GCS_BUCKET", "").strip()
    gemini_api_key: str = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    google_client_id: str = os.environ.get(
        "GOOGLE_CLIENT_ID",
        "407438910099-fbr88s4baevcju84kqumkt9mkks9v60h.apps.googleusercontent.com",
    ).strip()
    is_cloud_run: bool = bool(
        os.environ.get("K_SERVICE", "").strip()
        or os.environ.get("CLOUD_RUN_JOB", "").strip()
        or os.environ.get("KUBERNETES_SERVICE_HOST", "").strip()
        or os.environ.get("APP_ENV", "").strip().lower() == "production"
    )
    admin_token: str = os.environ.get("ADMIN_TOKEN", "").strip()
    session_secret: str = _get_session_secret()
    session_ttl_seconds: int = int(os.environ.get("SESSION_TTL_SECONDS", "86400"))
    trust_proxy_headers: bool = (
        os.environ.get(
            "TRUST_PROXY_HEADERS",
            "true" if bool(
                os.environ.get("K_SERVICE", "").strip()
                or os.environ.get("CLOUD_RUN_JOB", "").strip()
                or os.environ.get("KUBERNETES_SERVICE_HOST", "").strip()
            ) else "false",
        ).lower()
        == "true"
    )
    trusted_proxy_hops: int = max(1, int(os.environ.get("TRUSTED_PROXY_HOPS", "1")))
    max_upload_mb: int = int(os.environ.get("MAX_UPLOAD_MB", "8"))
    enable_rate_limit: bool = os.environ.get("ENABLE_RATE_LIMIT", "true").lower() == "true"
    rate_limit_ai_per_min: int = int(os.environ.get("RATE_LIMIT_AI_PER_MIN", "25"))
    rate_limit_auth_per_min: int = int(os.environ.get("RATE_LIMIT_AUTH_PER_MIN", "30"))
    rate_limit_general_per_min: int = int(os.environ.get("RATE_LIMIT_GENERAL_PER_MIN", "180"))
    enforce_ai_quota: bool = os.environ.get("ENFORCE_AI_QUOTA", "true").lower() == "true"
    free_monthly_ai_scans: int = int(os.environ.get("FREE_MONTHLY_AI_SCANS", "50"))
    free_monthly_ai_chats: int = int(os.environ.get("FREE_MONTHLY_AI_CHATS", "100"))
    pro_monthly_ai_scans: int = int(os.environ.get("PRO_MONTHLY_AI_SCANS", "2000"))
    pro_monthly_ai_chats: int = int(os.environ.get("PRO_MONTHLY_AI_CHATS", "5000"))
    google_tts_api_key: str = os.environ.get("GOOGLE_TTS_API_KEY", "").strip()
    google_tts_voice: str = os.environ.get("GOOGLE_TTS_VOICE", "vi-VN-Neural2-A").strip()
    use_cloud_tts: bool = os.environ.get(
        "USE_CLOUD_TTS",
        "true" if (
            os.environ.get("GOOGLE_TTS_API_KEY", "").strip()
            or os.environ.get("K_SERVICE", "").strip()
        ) else "false",
    ).lower() == "true"
    zalo_zns_access_token: str = os.environ.get("ZALO_ZNS_ACCESS_TOKEN", "").strip()
    zalo_zns_template_id: str = os.environ.get("ZALO_ZNS_TEMPLATE_ID", "").strip()
    otp_webhook_url: str = os.environ.get("OTP_WEBHOOK_URL", "").strip()
    otp_webhook_token: str = os.environ.get("OTP_WEBHOOK_TOKEN", "").strip()
    require_register_otp: bool = os.environ.get("REQUIRE_REGISTER_OTP", "false").lower() == "true"
    telegram_bot_token: str = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_bot_username: str = os.environ.get("TELEGRAM_BOT_USERNAME", "keiki_assistant_bot").strip().lstrip("@")
    telegram_webhook_secret: str = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    telegram_daily_summary_hour: int = int(os.environ.get("TELEGRAM_DAILY_SUMMARY_HOUR", "21"))
    telegram_enable_polling: bool = os.environ.get(
        "TELEGRAM_ENABLE_POLLING",
        "false" if (
            os.environ.get("K_SERVICE", "").strip()
            or os.environ.get("PYTEST_CURRENT_TEST", "").strip()
        ) else "true",
    ).lower() == "true"
    allowed_origins: list[str] = [
        o.strip()
        for o in os.environ.get(
            "ALLOWED_ORIGINS",
            "https://keiki-app-303049082320.asia-southeast1.run.app"
            if bool(
                os.environ.get("K_SERVICE", "").strip()
                or os.environ.get("CLOUD_RUN_JOB", "").strip()
                or os.environ.get("KUBERNETES_SERVICE_HOST", "").strip()
                or os.environ.get("APP_ENV", "").strip().lower() == "production"
            )
            else "https://keiki-app-303049082320.asia-southeast1.run.app,http://localhost:8080,http://127.0.0.1:8080,http://localhost:5173",
        ).split(",")
        if o.strip()
    ]
    storage_dir: Path = Path(__file__).resolve().parent.parent.parent / "data" / "uploads"
    db_file: Path = Path(__file__).resolve().parent.parent.parent / "data" / "keiki.db"


settings = AppConfig()
settings.storage_dir.mkdir(parents=True, exist_ok=True)


def validate_production_config() -> None:
    """Fail fast on Cloud Run / production startup if critical secrets are missing."""
    if not settings.is_cloud_run:
        return
    env_sec = os.environ.get("SESSION_SECRET", "").strip()
    if not env_sec or len(env_sec) < 32:
        raise RuntimeError(
            "SESSION_SECRET environment variable must be set (at least 32 characters) "
            "when running in production / Cloud Run to prevent cross-instance 401 session errors."
        )
    if any(orig == "*" for orig in settings.allowed_origins):
        raise RuntimeError(
            "ALLOWED_ORIGINS must not contain wildcard '*' when allow_credentials=True in production."
        )
