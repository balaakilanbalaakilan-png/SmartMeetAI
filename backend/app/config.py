"""Application configuration loaded exclusively from environment variables."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(key: str, default: bool = False) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    return int(val.strip())


def _mask_hint(value: str, prefix: int = 3, suffix: int = 3) -> str:
    if not value:
        return ""
    if len(value) <= prefix + suffix:
        return "*" * len(value)
    return f"{value[:prefix]}***{value[-suffix:]}"


@dataclass(frozen=True)
class Settings:
    flask_env: str
    secret_key: str
    database_path: str
    allowed_origins: tuple[str, ...]
    public_app_url: str
    public_api_url: str

    # Hospital defaults
    default_hospital_name: str
    default_hospital_address: str
    default_timezone: str
    default_email_reminder_time: str
    default_whatsapp_reminder_time: str
    default_call_reminder_time: str
    min_lead_minutes: int
    immediate_window_minutes: int
    max_retry_attempts: int
    max_call_retry_attempts: int
    retry_base_seconds: int
    retry_max_seconds: int
    scheduler_enabled: bool
    scheduler_interval_seconds: int
    lock_timeout_seconds: int
    retention_days: int

    # Security
    verify_webhook_signatures: bool
    manual_reminder_rate_limit_per_hour: int

    # Email
    email_provider: str
    email_from: str
    resend_api_key: str
    resend_webhook_secret: str
    sendgrid_api_key: str
    sendgrid_webhook_public_key: str

    # WhatsApp
    whatsapp_provider: str
    whatsapp_meta_access_token: str
    whatsapp_meta_phone_number_id: str
    whatsapp_meta_app_secret: str
    whatsapp_meta_verify_token: str
    whatsapp_api_version: str
    whatsapp_template_name: str
    whatsapp_template_lang: str
    twilio_whatsapp_from: str

    # Twilio Voice
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_from_number: str
    twilio_voice_name: str
    twilio_voice_language: str

    # Demo seeding
    seed_demo_data: bool
    demo_admin_email: str
    demo_admin_password: str
    demo_doctor_password: str
    demo_patient_password: str

    def provider_status_summary(self) -> dict[str, dict]:
        """Return non-sensitive readiness info for admin dashboards."""
        email_missing: list[str] = []
        if self.email_provider == "sendgrid":
            if not self.sendgrid_api_key:
                email_missing.append("SENDGRID_API_KEY")
            if not self.email_from:
                email_missing.append("EMAIL_FROM")
        else:
            if not self.resend_api_key:
                email_missing.append("RESEND_API_KEY")
            if not self.email_from:
                email_missing.append("EMAIL_FROM")

        wa_missing: list[str] = []
        if self.whatsapp_provider == "twilio":
            if not self.twilio_account_sid:
                wa_missing.append("TWILIO_ACCOUNT_SID")
            if not self.twilio_auth_token:
                wa_missing.append("TWILIO_AUTH_TOKEN")
            if not self.twilio_whatsapp_from:
                wa_missing.append("TWILIO_WHATSAPP_FROM")
        else:
            if not self.whatsapp_meta_access_token:
                wa_missing.append("WHATSAPP_META_ACCESS_TOKEN")
            if not self.whatsapp_meta_phone_number_id:
                wa_missing.append("WHATSAPP_META_PHONE_NUMBER_ID")
            if not self.whatsapp_template_name:
                wa_missing.append("WHATSAPP_TEMPLATE_NAME")

        voice_missing: list[str] = []
        if not self.twilio_account_sid:
            voice_missing.append("TWILIO_ACCOUNT_SID")
        if not self.twilio_auth_token:
            voice_missing.append("TWILIO_AUTH_TOKEN")
        if not self.twilio_from_number:
            voice_missing.append("TWILIO_FROM_NUMBER")

        return {
            "email": {
                "provider": self.email_provider,
                "configured": len(email_missing) == 0,
                "missing_env": email_missing,
                "sender_hint": _mask_hint(self.email_from, 4, 8) if self.email_from else "",
                "webhook_verification_configured": bool(
                    self.resend_webhook_secret
                    if self.email_provider == "resend"
                    else self.sendgrid_webhook_public_key
                ),
            },
            "whatsapp": {
                "provider": self.whatsapp_provider,
                "configured": len(wa_missing) == 0,
                "missing_env": wa_missing,
                "template_name": self.whatsapp_template_name if self.whatsapp_provider == "meta" else "",
                "sender_hint": _mask_hint(
                    self.whatsapp_meta_phone_number_id
                    if self.whatsapp_provider == "meta"
                    else self.twilio_whatsapp_from,
                    3,
                    4,
                ),
                "webhook_verification_configured": bool(
                    self.whatsapp_meta_app_secret
                    if self.whatsapp_provider == "meta"
                    else self.twilio_auth_token
                ),
            },
            "phone_call": {
                "provider": "twilio_voice",
                "configured": len(voice_missing) == 0,
                "missing_env": voice_missing,
                "sender_hint": _mask_hint(self.twilio_from_number, 3, 4),
                "voice_name": self.twilio_voice_name,
                "webhook_verification_configured": bool(self.twilio_auth_token),
            },
        }


def load_settings(overrides: dict | None = None) -> Settings:
    raw_origins = os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    origins = tuple(o.strip().rstrip("/") for o in raw_origins.split(",") if o.strip())
    data = dict(
        flask_env=os.getenv("FLASK_ENV", "development").strip(),
        secret_key=os.getenv("SECRET_KEY") or secrets.token_hex(32),
        database_path=os.getenv("DATABASE_PATH", str(BASE_DIR / "smartmeet.db")),
        allowed_origins=origins,
        public_app_url=os.getenv("PUBLIC_APP_URL", "http://localhost:5173").rstrip("/"),
        public_api_url=os.getenv("PUBLIC_API_URL", "http://127.0.0.1:5000").rstrip("/"),
        default_hospital_name=os.getenv("DEFAULT_HOSPITAL_NAME", "Meridian Medical Center"),
        default_hospital_address=os.getenv(
            "DEFAULT_HOSPITAL_ADDRESS", "450 Healthview Avenue, Bengaluru, KA 560001"
        ),
        default_timezone=os.getenv("DEFAULT_TIMEZONE", "Asia/Kolkata"),
        default_email_reminder_time=os.getenv("DEFAULT_EMAIL_REMINDER_TIME", "08:00"),
        default_whatsapp_reminder_time=os.getenv("DEFAULT_WHATSAPP_REMINDER_TIME", "08:05"),
        default_call_reminder_time=os.getenv("DEFAULT_CALL_REMINDER_TIME", "08:10"),
        min_lead_minutes=_env_int("MIN_LEAD_MINUTES", 15),
        immediate_window_minutes=_env_int("IMMEDIATE_WINDOW_MINUTES", 60),
        max_retry_attempts=_env_int("MAX_RETRY_ATTEMPTS", 3),
        max_call_retry_attempts=_env_int("MAX_CALL_RETRY_ATTEMPTS", 2),
        retry_base_seconds=_env_int("RETRY_BASE_SECONDS", 60),
        retry_max_seconds=_env_int("RETRY_MAX_SECONDS", 1800),
        scheduler_enabled=_env_bool("SCHEDULER_ENABLED", True),
        scheduler_interval_seconds=_env_int("SCHEDULER_INTERVAL_SECONDS", 30),
        lock_timeout_seconds=_env_int("LOCK_TIMEOUT_SECONDS", 120),
        retention_days=_env_int("RETENTION_DAYS", 90),
        verify_webhook_signatures=_env_bool("VERIFY_WEBHOOK_SIGNATURES", True),
        manual_reminder_rate_limit_per_hour=_env_int("MANUAL_REMINDER_RATE_LIMIT_PER_HOUR", 10),
        email_provider=os.getenv("EMAIL_PROVIDER", "resend").strip().lower(),
        email_from=os.getenv("EMAIL_FROM", "").strip(),
        resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
        resend_webhook_secret=os.getenv("RESEND_WEBHOOK_SECRET", "").strip(),
        sendgrid_api_key=os.getenv("SENDGRID_API_KEY", "").strip(),
        sendgrid_webhook_public_key=os.getenv("SENDGRID_WEBHOOK_PUBLIC_KEY", "").strip(),
        whatsapp_provider=os.getenv("WHATSAPP_PROVIDER", "meta").strip().lower(),
        whatsapp_meta_access_token=os.getenv("WHATSAPP_META_ACCESS_TOKEN", "").strip(),
        whatsapp_meta_phone_number_id=os.getenv("WHATSAPP_META_PHONE_NUMBER_ID", "").strip(),
        whatsapp_meta_app_secret=os.getenv("WHATSAPP_META_APP_SECRET", "").strip(),
        whatsapp_meta_verify_token=os.getenv("WHATSAPP_META_VERIFY_TOKEN", "").strip(),
        whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0").strip(),
        whatsapp_template_name=os.getenv(
            "WHATSAPP_TEMPLATE_NAME", "appointment_reminder_day_of"
        ).strip(),
        whatsapp_template_lang=os.getenv("WHATSAPP_TEMPLATE_LANG", "en").strip(),
        twilio_whatsapp_from=os.getenv("TWILIO_WHATSAPP_FROM", "").strip(),
        twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
        twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
        twilio_from_number=os.getenv("TWILIO_FROM_NUMBER", "").strip(),
        twilio_voice_name=os.getenv("TWILIO_VOICE_NAME", "Polly.Aditi").strip(),
        twilio_voice_language=os.getenv("TWILIO_VOICE_LANGUAGE", "en-IN").strip(),
        seed_demo_data=_env_bool("SEED_DEMO_DATA", True),
        demo_admin_email=os.getenv("DEMO_ADMIN_EMAIL", "admin@meridianhealth.org").strip().lower(),
        demo_admin_password=os.getenv("DEMO_ADMIN_PASSWORD", "ChangeMeAdmin!2026"),
        demo_doctor_password=os.getenv("DEMO_DOCTOR_PASSWORD", "ChangeMeDoctor!2026"),
        demo_patient_password=os.getenv("DEMO_PATIENT_PASSWORD", "ChangeMePatient!2026"),
    )
    if overrides:
        data.update(overrides)
    return Settings(**data)
