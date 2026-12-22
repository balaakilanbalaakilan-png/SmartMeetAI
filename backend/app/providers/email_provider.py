"""Real transactional email delivery via Resend or SendGrid."""

from __future__ import annotations

import html
import requests

from ..config import Settings
from ..security import is_valid_email
from .base import ProviderResult, ReminderContext

TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


def build_reminder_email_content(ctx: ReminderContext) -> tuple[str, str, str]:
    subject = "Reminder: Your Hospital Appointment Today"
    text_body = (
        f"Hello {ctx.patient_name},\n\n"
        f"This is a reminder that you have a scheduled appointment today.\n\n"
        f"Booking Ref: {ctx.booking_ref}\n"
        f"Doctor: {ctx.doctor_name}\n"
        f"Department: {ctx.department}\n"
        f"Hospital: {ctx.hospital_name}\n"
        f"Date: {ctx.appointment_date_long}\n"
        f"Time: {ctx.appointment_time_12h} ({ctx.timezone_name})\n"
        f"Location: {ctx.hospital_address}\n\n"
        f"Please arrive 10-15 minutes before your scheduled appointment.\n\n"
        f"If you cannot attend, please manage your appointment at: {ctx.manage_url}\n"
        f"or contact the hospital front desk.\n\n"
        f"Thank you,\n{ctx.hospital_name}\n"
    )
    e = html.escape
    html_body = f"""<!doctype html>
<html lang="en">
<body style="margin:0;padding:24px;background:#f4f7fb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0b1e36;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:12px;border:1px solid #e2e8f0;overflow:hidden;">
    <tr>
      <td style="background:#0b1e36;padding:20px 28px;color:#ffffff;">
        <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;color:#5eead4;font-weight:600;">Appointment Reminder</div>
        <div style="font-size:20px;font-weight:700;margin-top:4px;">{e(ctx.hospital_name)}</div>
      </td>
    </tr>
    <tr>
      <td style="padding:28px;">
        <p style="margin:0 0 14px;font-size:15px;">Hello <strong>{e(ctx.patient_name)}</strong>,</p>
        <p style="margin:0 0 20px;font-size:14px;line-height:1.6;color:#334155;">This is a reminder that you have a scheduled appointment today. No sensitive medical details are included in this message.</p>
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:14px 18px;font-size:14px;">
          <tr><td style="padding:5px 0;color:#64748b;width:120px;">Booking Ref</td><td style="padding:5px 0;font-weight:600;">{e(ctx.booking_ref)}</td></tr>
          <tr><td style="padding:5px 0;color:#64748b;">Doctor</td><td style="padding:5px 0;font-weight:600;">{e(ctx.doctor_name)}</td></tr>
          <tr><td style="padding:5px 0;color:#64748b;">Department</td><td style="padding:5px 0;">{e(ctx.department)}</td></tr>
          <tr><td style="padding:5px 0;color:#64748b;">Date</td><td style="padding:5px 0;">{e(ctx.appointment_date_long)}</td></tr>
          <tr><td style="padding:5px 0;color:#64748b;">Time</td><td style="padding:5px 0;font-weight:600;">{e(ctx.appointment_time_12h)} ({e(ctx.timezone_name)})</td></tr>
          <tr><td style="padding:5px 0;color:#64748b;">Location</td><td style="padding:5px 0;">{e(ctx.hospital_address)}</td></tr>
        </table>
        <p style="margin:20px 0 18px;font-size:14px;line-height:1.6;color:#334155;">Please arrive <strong>10–15 minutes early</strong>. If you cannot attend, you can reschedule or cancel online below.</p>
        <a href="{e(ctx.manage_url)}" style="display:inline-block;background:#0d9488;color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;padding:11px 22px;border-radius:8px;">Manage Appointment</a>
        <p style="margin:24px 0 0;font-size:12px;color:#64748b;">Thank you,<br>{e(ctx.hospital_name)}</p>
      </td>
    </tr>
  </table>
</body>
</html>"""
    return subject, text_body, html_body


def send_email_reminder(settings: Settings, ctx: ReminderContext) -> ProviderResult:
    provider = settings.email_provider
    if not is_valid_email(ctx.patient_email):
        return ProviderResult(
            ok=False,
            status="failed",
            provider=provider,
            transient=False,
            error="Invalid patient email address.",
            error_code="invalid_email",
        )

    subject, text_body, html_body = build_reminder_email_content(ctx)

    if provider == "sendgrid":
        if not settings.sendgrid_api_key or not settings.email_from:
            missing = [
                k for k, v in [("SENDGRID_API_KEY", settings.sendgrid_api_key), ("EMAIL_FROM", settings.email_from)] if not v
            ]
            return ProviderResult(
                ok=False,
                status="configuration_required",
                provider="sendgrid",
                transient=False,
                error=f"SendGrid not configured. Missing: {', '.join(missing)}.",
                error_code="configuration_required",
            )
        try:
            resp = requests.post(
                "https://api.sendgrid.com/v3/mail/send",
                headers={
                    "Authorization": f"Bearer {settings.sendgrid_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "personalizations": [
                        {
                            "to": [{"email": ctx.patient_email, "name": ctx.patient_name}],
                            "custom_args": {
                                "reminder_id": ctx.reminder_id,
                                "appointment_id": ctx.appointment_id,
                            },
                        }
                    ],
                    "from": {"email": settings.email_from},
                    "subject": subject,
                    "content": [
                        {"type": "text/plain", "value": text_body},
                        {"type": "text/html", "value": html_body},
                    ],
                },
                timeout=15,
            )
        except requests.RequestException as exc:
            return ProviderResult(
                ok=False,
                status="failed",
                provider="sendgrid",
                transient=True,
                error=f"Network error contacting SendGrid: {type(exc).__name__}",
                error_code="network_error",
            )

        if 200 <= resp.status_code < 300:
            msg_id = resp.headers.get("X-Message-Id") or None
            return ProviderResult(
                ok=True,
                status="accepted",
                provider="sendgrid",
                provider_message_id=msg_id,
            )
        return ProviderResult(
            ok=False,
            status="failed",
            provider="sendgrid",
            transient=resp.status_code in TRANSIENT_HTTP,
            error=f"SendGrid rejected request (HTTP {resp.status_code}).",
            error_code=f"http_{resp.status_code}",
        )

    # Default: Resend
    if not settings.resend_api_key or not settings.email_from:
        missing = [
            k for k, v in [("RESEND_API_KEY", settings.resend_api_key), ("EMAIL_FROM", settings.email_from)] if not v
        ]
        return ProviderResult(
            ok=False,
            status="configuration_required",
            provider="resend",
            transient=False,
            error=f"Resend email provider not configured. Missing: {', '.join(missing)}.",
            error_code="configuration_required",
        )

    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
                "Idempotency-Key": ctx.reminder_id,
            },
            json={
                "from": settings.email_from,
                "to": [ctx.patient_email],
                "subject": subject,
                "text": text_body,
                "html": html_body,
                "tags": [
                    {"name": "reminder_id", "value": ctx.reminder_id},
                    {"name": "appointment_id", "value": ctx.appointment_id},
                ],
            },
            timeout=15,
        )
    except requests.RequestException as exc:
        return ProviderResult(
            ok=False,
            status="failed",
            provider="resend",
            transient=True,
            error=f"Network error contacting Resend: {type(exc).__name__}",
            error_code="network_error",
        )

    if 200 <= resp.status_code < 300:
        data = resp.json() if resp.content else {}
        return ProviderResult(
            ok=True,
            status="accepted",
            provider="resend",
            provider_message_id=data.get("id"),
        )

    err_msg = f"Resend rejected request (HTTP {resp.status_code})."
    try:
        body = resp.json()
        if isinstance(body, dict) and body.get("message"):
            err_msg = f"Resend error (HTTP {resp.status_code}): {str(body['message'])[:180]}"
    except Exception:
        pass
    return ProviderResult(
        ok=False,
        status="failed",
        provider="resend",
        transient=resp.status_code in TRANSIENT_HTTP,
        error=err_msg,
        error_code=f"http_{resp.status_code}",
    )
