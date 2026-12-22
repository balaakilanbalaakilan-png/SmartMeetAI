"""Real Twilio Programmable Voice automated phone call reminder adapter."""

from __future__ import annotations

import html
import requests

from ..config import Settings
from ..security import is_valid_e164
from .base import ProviderResult, ReminderContext

TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


def build_voice_script(ctx: ReminderContext) -> str:
    """Short, clear, non-sensitive appointment reminder script for text-to-speech."""
    return (
        f"Hello. This is an appointment reminder from {ctx.hospital_name}. "
        f"You have an appointment with {ctx.doctor_name} on {ctx.appointment_date_long} "
        f"at {ctx.appointment_time_12h}. "
        f"Please arrive a little early. "
        f"If you need to reschedule or cancel, please contact the hospital. Thank you."
    )


def build_twiml(ctx: ReminderContext, voice_name: str, language: str) -> str:
    script = html.escape(build_voice_script(ctx))
    safe_voice = html.escape(voice_name)
    safe_lang = html.escape(language)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Say voice="{safe_voice}" language="{safe_lang}">{script}</Say>'
        "<Pause length=\"1\"/>"
        f'<Say voice="{safe_voice}" language="{safe_lang}">To repeat this message please call the hospital desk. Goodbye.</Say>'
        "</Response>"
    )


def initiate_voice_call_reminder(settings: Settings, ctx: ReminderContext) -> ProviderResult:
    missing = [
        k
        for k, v in [
            ("TWILIO_ACCOUNT_SID", settings.twilio_account_sid),
            ("TWILIO_AUTH_TOKEN", settings.twilio_auth_token),
            ("TWILIO_FROM_NUMBER", settings.twilio_from_number),
        ]
        if not v
    ]
    if missing:
        return ProviderResult(
            ok=False,
            status="configuration_required",
            provider="twilio_voice",
            transient=False,
            error=f"Twilio Programmable Voice not configured. Missing: {', '.join(missing)}.",
            error_code="configuration_required",
        )

    if not is_valid_e164(ctx.patient_phone):
        return ProviderResult(
            ok=False,
            status="failed",
            provider="twilio_voice",
            transient=False,
            error="Invalid patient phone number (must be E.164 international format).",
            error_code="invalid_phone",
        )

    if not is_valid_e164(settings.twilio_from_number):
        return ProviderResult(
            ok=False,
            status="configuration_required",
            provider="twilio_voice",
            transient=False,
            error="TWILIO_FROM_NUMBER must be a verified E.164 caller ID.",
            error_code="invalid_caller_id",
        )

    twiml = build_twiml(ctx, settings.twilio_voice_name, settings.twilio_voice_language)
    form_items = [
        ("To", ctx.patient_phone),
        ("From", settings.twilio_from_number),
        ("Twiml", twiml),
        ("Timeout", "25"),
    ]
    if ctx.status_callback_url:
        form_items.append(("StatusCallback", ctx.status_callback_url))
        form_items.append(("StatusCallbackMethod", "POST"))
        for ev in ("initiated", "ringing", "answered", "completed"):
            form_items.append(("StatusCallbackEvent", ev))

    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Calls.json"
    try:
        resp = requests.post(
            url,
            data=form_items,
            auth=(settings.twilio_account_sid, settings.twilio_auth_token),
            timeout=15,
        )
    except requests.RequestException as exc:
        return ProviderResult(
            ok=False,
            status="failed",
            provider="twilio_voice",
            transient=True,
            error=f"Network error contacting Twilio Voice: {type(exc).__name__}",
            error_code="network_error",
        )

    if 200 <= resp.status_code < 300:
        data = resp.json() if resp.content else {}
        return ProviderResult(
            ok=True,
            status="accepted",
            provider="twilio_voice",
            provider_message_id=data.get("sid"),
        )

    err_msg = f"Twilio Voice rejected request (HTTP {resp.status_code})."
    err_code = f"http_{resp.status_code}"
    try:
        body = resp.json()
        if isinstance(body, dict):
            if body.get("message"):
                err_msg = f"Twilio Voice error: {str(body['message'])[:180]}"
            if body.get("code") is not None:
                err_code = str(body["code"])
    except Exception:
        pass
    return ProviderResult(
        ok=False,
        status="failed",
        provider="twilio_voice",
        transient=resp.status_code in TRANSIENT_HTTP,
        error=err_msg,
        error_code=err_code,
    )
