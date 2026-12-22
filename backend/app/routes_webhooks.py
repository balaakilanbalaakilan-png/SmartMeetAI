"""Signed webhooks for Twilio Voice, Twilio WhatsApp, Meta WhatsApp Cloud API, and Resend email."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request

from .scheduler import compute_next_retry_utc, record_delivery_event
from .security import (
    verify_meta_signature,
    verify_resend_svix_signature,
    verify_twilio_signature,
)

webhooks_bp = Blueprint("webhooks", __name__, url_prefix="/api/webhooks")


def _update_job_from_status(
    conn,
    settings,
    *,
    provider_message_id: str,
    channel: str,
    provider_status: str,
    mapped_status: str,
    error_detail: str | None = None,
    allow_retry: bool = False,
) -> dict | None:
    job = conn.execute(
        "SELECT * FROM reminder_jobs WHERE provider_message_id = ? AND channel = ?",
        (provider_message_id, channel),
    ).fetchone()
    if job is None:
        return None

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    next_retry_iso = None
    completed_at = now_iso if mapped_status in {"delivered", "read", "completed"} else job["completed_at_utc"]

    if allow_retry and job["attempts"] < job["max_attempts"]:
        appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (job["appointment_id"],)).fetchone()
        if appt and appt["status"] == "confirmed":
            appt_start = datetime.fromisoformat(appt["appointment_datetime_utc"])
            if appt_start.tzinfo is None:
                appt_start = appt_start.replace(tzinfo=timezone.utc)
            nxt = compute_next_retry_utc(
                job["attempts"],
                base_seconds=settings.retry_base_seconds,
                max_seconds=settings.retry_max_seconds,
                now_utc=now,
                appt_start_utc=appt_start,
            )
            next_retry_iso = nxt.isoformat() if nxt else None

    conn.execute(
        """
        UPDATE reminder_jobs
        SET status = ?, next_retry_at_utc = ?, completed_at_utc = ?,
            last_error = COALESCE(?, last_error), updated_at_utc = ?
        WHERE id = ?
        """,
        (mapped_status, next_retry_iso, completed_at, error_detail, now_iso, job["id"]),
    )
    record_delivery_event(
        conn,
        reminder_id=job["id"],
        appointment_id=job["appointment_id"],
        channel=channel,
        event_type="webhook_status_update",
        provider_status=provider_status,
        provider_message_id=provider_message_id,
        metadata={"mapped_status": mapped_status, "next_retry_at_utc": next_retry_iso},
    )
    return {"reminder_id": job["id"], "status": mapped_status}


@webhooks_bp.post("/twilio/voice")
def twilio_voice_webhook():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    params = request.form.to_dict(flat=True)
    if settings.verify_webhook_signatures:
        sig = request.headers.get("X-Twilio-Signature")
        if not verify_twilio_signature(settings.twilio_auth_token, request.url, params, sig):
            return jsonify({"error": "Invalid Twilio webhook signature."}), 403

    call_sid = params.get("CallSid", "")
    call_status = (params.get("CallStatus") or "").strip().lower()
    mapping = {
        "queued": ("accepted", False),
        "initiated": ("accepted", False),
        "ringing": ("accepted", False),
        "in-progress": ("accepted", False),
        "answered": ("accepted", False),
        "completed": ("completed", False),
        "busy": ("busy", True),
        "no-answer": ("no_answer", True),
        "failed": ("failed", False),
        "canceled": ("cancelled", False),
    }
    mapped, allow_retry = mapping.get(call_status, ("accepted", False))

    conn = current_app.extensions["get_db"]()
    updated = _update_job_from_status(
        conn,
        settings,
        provider_message_id=call_sid,
        channel="phone_call",
        provider_status=call_status,
        mapped_status=mapped,
        error_detail=f"Twilio call status: {call_status}" if mapped in {"busy", "no_answer", "failed"} else None,
        allow_retry=allow_retry,
    )
    conn.commit()
    return jsonify({"ok": True, "updated": updated})


@webhooks_bp.post("/twilio/whatsapp")
def twilio_whatsapp_webhook():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    params = request.form.to_dict(flat=True)
    if settings.verify_webhook_signatures:
        sig = request.headers.get("X-Twilio-Signature")
        if not verify_twilio_signature(settings.twilio_auth_token, request.url, params, sig):
            return jsonify({"error": "Invalid Twilio webhook signature."}), 403

    msg_sid = params.get("MessageSid", "")
    msg_status = (params.get("MessageStatus") or "").strip().lower()
    mapping = {
        "accepted": "accepted",
        "queued": "accepted",
        "sending": "accepted",
        "sent": "sent",
        "delivered": "delivered",
        "read": "read",
        "undelivered": "failed",
        "failed": "failed",
    }
    mapped = mapping.get(msg_status, "accepted")

    conn = current_app.extensions["get_db"]()
    updated = _update_job_from_status(
        conn,
        settings,
        provider_message_id=msg_sid,
        channel="whatsapp",
        provider_status=msg_status,
        mapped_status=mapped,
        error_detail=params.get("ErrorMessage") if mapped == "failed" else None,
    )
    conn.commit()
    return jsonify({"ok": True, "updated": updated})


@webhooks_bp.get("/whatsapp/meta")
def meta_whatsapp_verify():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge", "")
    if mode == "subscribe" and settings.whatsapp_meta_verify_token and token == settings.whatsapp_meta_verify_token:
        return challenge, 200
    return jsonify({"error": "Verification failed."}), 403


@webhooks_bp.post("/whatsapp/meta")
def meta_whatsapp_webhook():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    raw_body = request.get_data(cache=True)
    if settings.verify_webhook_signatures:
        sig = request.headers.get("X-Hub-Signature-256")
        if not verify_meta_signature(settings.whatsapp_meta_app_secret, raw_body, sig):
            return jsonify({"error": "Invalid Meta webhook signature."}), 403

    payload = request.get_json(silent=True) or {}
    conn = current_app.extensions["get_db"]()
    updates = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            val = change.get("value") or {}
            for st in val.get("statuses") or []:
                msg_id = st.get("id", "")
                status_raw = (st.get("status") or "").strip().lower()
                mapped = {
                    "sent": "sent",
                    "delivered": "delivered",
                    "read": "read",
                    "failed": "failed",
                }.get(status_raw, "accepted")
                errors = st.get("errors") or []
                err_text = errors[0].get("title") if errors else None
                res = _update_job_from_status(
                    conn,
                    settings,
                    provider_message_id=msg_id,
                    channel="whatsapp",
                    provider_status=status_raw,
                    mapped_status=mapped,
                    error_detail=err_text if mapped == "failed" else None,
                )
                if res:
                    updates.append(res)
    conn.commit()
    return jsonify({"ok": True, "updates": updates})


@webhooks_bp.post("/email/resend")
def resend_email_webhook():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    raw_body = request.get_data(cache=True)
    if settings.verify_webhook_signatures:
        ok = verify_resend_svix_signature(
            settings.resend_webhook_secret,
            raw_body,
            request.headers.get("svix-id"),
            request.headers.get("svix-timestamp"),
            request.headers.get("svix-signature"),
        )
        if not ok:
            return jsonify({"error": "Invalid Resend webhook signature."}), 403

    payload = request.get_json(silent=True) or {}
    event_type = (payload.get("type") or "").strip().lower()
    data = payload.get("data") or {}
    msg_id = data.get("email_id") or data.get("id") or ""
    mapping = {
        "email.sent": "sent",
        "email.delivered": "delivered",
        "email.delivery_delayed": "accepted",
        "email.bounced": "failed",
        "email.failed": "failed",
        "email.complained": "failed",
    }
    mapped = mapping.get(event_type, "accepted")

    conn = current_app.extensions["get_db"]()
    updated = _update_job_from_status(
        conn,
        settings,
        provider_message_id=msg_id,
        channel="email",
        provider_status=event_type,
        mapped_status=mapped,
        error_detail=event_type if mapped == "failed" else None,
    )
    conn.commit()
    return jsonify({"ok": True, "updated": updated})
