"""Real WhatsApp Business Cloud API (Meta) and Twilio WhatsApp reminder adapter."""

from __future__ import annotations

import requests

from ..config import Settings
from ..security import is_valid_e164
from .base import ProviderResult, ReminderContext

TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


def send_whatsapp_reminder(settings: Settings, ctx: ReminderContext) -> ProviderResult:
    provider = settings.whatsapp_provider
    if not is_valid_e164(ctx.whatsapp_number):
        return ProviderResult(
            ok=False,
            status="failed",
            provider=provider,
            transient=False,
            error="Invalid WhatsApp number (must be E.164 international format).",
            error_code="invalid_whatsapp_number",
        )

    if provider == "twilio":
        missing = [
            k
            for k, v in [
                ("TWILIO_ACCOUNT_SID", settings.twilio_account_sid),
                ("TWILIO_AUTH_TOKEN", settings.twilio_auth_token),
                ("TWILIO_WHATSAPP_FROM", settings.twilio_whatsapp_from),
            ]
            if not v
        ]
        if missing:
            return ProviderResult(
                ok=False,
                status="configuration_required",
                provider="twilio_whatsapp",
                transient=False,
                error=f"Twilio WhatsApp not configured. Missing: {', '.join(missing)}.",
                error_code="configuration_required",
            )
        from_val = (
            settings.twilio_whatsapp_from
            if settings.twilio_whatsapp_from.startswith("whatsapp:")
            else f"whatsapp:{settings.twilio_whatsapp_from}"
        )
        body_text = (
            f"Hello {ctx.patient_name}, this is a reminder from {ctx.hospital_name}. "
            f"Your appointment with {ctx.doctor_name} is scheduled for today at "
            f"{ctx.appointment_time_12h} ({ctx.timezone_name}). "
            f"Location: {ctx.hospital_address}. "
            f"Please arrive 10-15 minutes early. Manage: {ctx.manage_url}"
        )
        payload = {
            "From": from_val,
            "To": f"whatsapp:{ctx.whatsapp_number}",
            "Body": body_text,
        }
        if ctx.status_callback_url:
            payload["StatusCallback"] = ctx.status_callback_url

        url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Messages.json"
        try:
            resp = requests.post(
                url,
                data=payload,
                auth=(settings.twilio_account_sid, settings.twilio_auth_token),
                timeout=15,
            )
        except requests.RequestException as exc:
            return ProviderResult(
                ok=False,
                status="failed",
                provider="twilio_whatsapp",
                transient=True,
                error=f"Network error contacting Twilio WhatsApp: {type(exc).__name__}",
                error_code="network_error",
            )

        if 200 <= resp.status_code < 300:
            data = resp.json() if resp.content else {}
            return ProviderResult(
                ok=True,
                status="accepted",
                provider="twilio_whatsapp",
                provider_message_id=data.get("sid"),
            )
        return ProviderResult(
            ok=False,
            status="failed",
            provider="twilio_whatsapp",
            transient=resp.status_code in TRANSIENT_HTTP,
            error=f"Twilio WhatsApp rejected request (HTTP {resp.status_code}).",
            error_code=f"http_{resp.status_code}",
        )

    # Default: Meta WhatsApp Business Cloud API with approved message template
    missing = [
        k
        for k, v in [
            ("WHATSAPP_META_ACCESS_TOKEN", settings.whatsapp_meta_access_token),
            ("WHATSAPP_META_PHONE_NUMBER_ID", settings.whatsapp_meta_phone_number_id),
            ("WHATSAPP_TEMPLATE_NAME", settings.whatsapp_template_name),
        ]
        if not v
    ]
    if missing:
        return ProviderResult(
            ok=False,
            status="configuration_required",
            provider="meta_whatsapp",
            transient=False,
            error=f"Meta WhatsApp Business API not configured. Missing: {', '.join(missing)}.",
            error_code="configuration_required",
        )

    to_digits = ctx.whatsapp_number.lstrip("+")
    url = (
        f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
        f"{settings.whatsapp_meta_phone_number_id}/messages"
    )
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_digits,
        "type": "template",
        "template": {
            "name": settings.whatsapp_template_name,
            "language": {"code": settings.whatsapp_template_lang},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": ctx.patient_name},
                        {"type": "text", "text": ctx.hospital_name},
                        {"type": "text", "text": ctx.doctor_name},
                        {"type": "text", "text": f"{ctx.appointment_time_12h} ({ctx.timezone_name})"},
                        {"type": "text", "text": ctx.hospital_address},
                        {"type": "text", "text": ctx.manage_url},
                    ],
                }
            ],
        },
    }
    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.whatsapp_meta_access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
    except requests.RequestException as exc:
        return ProviderResult(
            ok=False,
            status="failed",
            provider="meta_whatsapp",
            transient=True,
            error=f"Network error contacting Meta WhatsApp API: {type(exc).__name__}",
            error_code="network_error",
        )

    if 200 <= resp.status_code < 300:
        data = resp.json() if resp.content else {}
        msgs = data.get("messages") or []
        msg_id = msgs[0].get("id") if msgs else None
        # Note: API acceptance != delivery; delivery/read arrive via signed Meta webhook.
        return ProviderResult(
            ok=True,
            status="accepted",
            provider="meta_whatsapp",
            provider_message_id=msg_id,
        )

    err_msg = f"Meta WhatsApp rejected request (HTTP {resp.status_code})."
    err_code = f"http_{resp.status_code}"
    try:
        err_obj = (resp.json() or {}).get("error") or {}
        if err_obj.get("message"):
            err_msg = f"Meta WhatsApp error: {str(err_obj['message'])[:180]}"
        if err_obj.get("code") is not None:
            err_code = str(err_obj["code"])
    except Exception:
        pass
    return ProviderResult(
        ok=False,
        status="failed",
        provider="meta_whatsapp",
        transient=resp.status_code in TRANSIENT_HTTP,
        error=err_msg,
        error_code=err_code,
    )
