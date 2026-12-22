"""Admin-only reminder management, provider readiness, hospital settings, and audit logs."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request

from .scheduler import execute_reminder_job, process_due_reminders
from .security import (
    check_rate_limit,
    is_valid_hhmm,
    require_roles,
    write_audit_log,
)
from .timezone_utils import get_zoneinfo

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.get("/reminders")
@require_roles("admin")
def list_reminders():
    conn = current_app.extensions["get_db"]()
    flt = (request.args.get("filter") or "all").strip().lower()
    hosp = conn.execute("SELECT timezone FROM hospitals WHERE id = 'hosp_meridian'").fetchone()
    tz_name = hosp["timezone"] if hosp else "Asia/Kolkata"
    local_today = datetime.now(timezone.utc).astimezone(get_zoneinfo(tz_name)).date().isoformat()

    rows = conn.execute(
        """
        SELECT a.id, a.booking_ref, a.patient_name, a.doctor_name, a.department,
               a.appointment_date, a.appointment_time, a.appointment_datetime_utc,
               a.timezone, a.status AS appointment_status, a.reminder_schedule_version
        FROM appointments a
        ORDER BY a.appointment_date ASC, a.appointment_time ASC
        """
    ).fetchall()

    items = []
    counts = {
        "all": len(rows),
        "today": 0,
        "upcoming": 0,
        "delivered": 0,
        "pending": 0,
        "failed": 0,
        "configuration_required": 0,
        "cancelled": 0,
    }

    for r in rows:
        jobs = conn.execute(
            """
            SELECT id, channel, status, scheduled_at_utc, scheduled_local_display,
                   attempts, max_attempts, next_retry_at_utc, provider,
                   provider_message_id, last_error, last_error_code, last_attempted_at_utc,
                   completed_at_utc, updated_at_utc
            FROM reminder_jobs
            WHERE appointment_id = ? AND schedule_version = ?
            """,
            (r["id"], r["reminder_schedule_version"]),
        ).fetchall()
        by_channel = {j["channel"]: dict(j) for j in jobs}
        statuses = {j["status"] for j in jobs}

        is_today = r["appointment_date"] == local_today
        is_upcoming = r["appointment_date"] >= local_today and r["appointment_status"] == "confirmed"
        has_delivered = bool(statuses & {"delivered", "read", "completed", "sent", "accepted"})
        has_pending = "scheduled" in statuses or "processing" in statuses
        has_failed = bool(statuses & {"failed", "busy", "no_answer"})
        has_config_req = "configuration_required" in statuses
        is_cancelled = r["appointment_status"] == "cancelled"

        if is_today:
            counts["today"] += 1
        if is_upcoming:
            counts["upcoming"] += 1
        if has_delivered:
            counts["delivered"] += 1
        if has_pending:
            counts["pending"] += 1
        if has_failed:
            counts["failed"] += 1
        if has_config_req:
            counts["configuration_required"] += 1
        if is_cancelled:
            counts["cancelled"] += 1

        include = (
            flt == "all"
            or (flt == "today" and is_today)
            or (flt == "upcoming" and is_upcoming)
            or (flt == "delivered" and has_delivered)
            or (flt == "pending" and has_pending)
            or (flt == "failed" and has_failed)
            or (flt == "configuration_required" and has_config_req)
            or (flt == "cancelled" and is_cancelled)
        )
        if not include:
            continue

        last_attempt = max(
            (j["last_attempted_at_utc"] for j in jobs if j["last_attempted_at_utc"]),
            default=None,
        )
        next_retry = min(
            (j["next_retry_at_utc"] for j in jobs if j["next_retry_at_utc"]),
            default=None,
        )
        errors = [
            f"{j['channel']}: {j['last_error']}"
            for j in jobs
            if j["last_error"] and j["status"] in {"failed", "configuration_required", "busy", "no_answer"}
        ]

        items.append(
            {
                **dict(r),
                "channels": by_channel,
                "last_attempted_at_utc": last_attempt,
                "next_retry_at_utc": next_retry,
                "error_summary": " | ".join(errors) if errors else None,
            }
        )

    hb = conn.execute(
        "SELECT worker_id, last_tick_utc, processed_count, status FROM scheduler_heartbeats ORDER BY last_tick_utc DESC LIMIT 1"
    ).fetchone()

    return jsonify(
        {
            "appointments": items,
            "counts": counts,
            "local_today": local_today,
            "timezone": tz_name,
            "scheduler_heartbeat": dict(hb) if hb else None,
        }
    )


@admin_bp.get("/reminders/<reminder_id>/events")
@require_roles("admin")
def get_reminder_events(reminder_id: str):
    conn = current_app.extensions["get_db"]()
    rows = conn.execute(
        """
        SELECT id, reminder_id, appointment_id, channel, event_type,
               provider_status, provider_message_id, metadata_json, occurred_at_utc
        FROM delivery_events
        WHERE reminder_id = ?
        ORDER BY occurred_at_utc DESC
        """,
        (reminder_id,),
    ).fetchall()
    return jsonify({"events": [dict(r) for r in rows]})


@admin_bp.post("/reminders/<reminder_id>/retry")
@require_roles("admin")
def retry_reminder(reminder_id: str):
    conn = current_app.extensions["get_db"]()
    settings = current_app.config["SMARTMEET_SETTINGS"]
    user = g.current_user

    allowed, retry_after = check_rate_limit(
        conn,
        f"manual_rem:{user['id']}",
        max_requests=settings.manual_reminder_rate_limit_per_hour,
        window_seconds=3600,
    )
    conn.commit()
    if not allowed:
        return jsonify({"error": "Manual reminder rate limit exceeded.", "retry_after": retry_after}), 429

    job = conn.execute("SELECT * FROM reminder_jobs WHERE id = ?", (reminder_id,)).fetchone()
    if job is None:
        return jsonify({"error": "Reminder job not found."}), 404
    if job["status"] in {"cancelled", "delivered", "read", "completed"}:
        return jsonify({"error": f"Cannot retry reminder in status '{job['status']}'."}), 400

    conn.execute("BEGIN IMMEDIATE")
    result = execute_reminder_job(conn, settings, reminder_id, force_manual=True)
    write_audit_log(
        conn,
        action="manual_reminder_retry",
        entity_type="reminder_job",
        entity_id=reminder_id,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={"channel": job["channel"], "result_status": result.get("status")},
        ip_address=request.remote_addr,
    )
    conn.commit()
    return jsonify({"result": result})


@admin_bp.post("/appointments/<appointment_id>/remind")
@require_roles("admin")
def send_manual_reminder(appointment_id: str):
    conn = current_app.extensions["get_db"]()
    settings = current_app.config["SMARTMEET_SETTINGS"]
    user = g.current_user
    data = request.get_json(silent=True) or {}
    channel = (data.get("channel") or "email").strip().lower()
    if channel not in {"email", "whatsapp", "phone_call"}:
        return jsonify({"error": "Channel must be email, whatsapp, or phone_call."}), 400

    allowed, retry_after = check_rate_limit(
        conn,
        f"manual_rem:{user['id']}",
        max_requests=settings.manual_reminder_rate_limit_per_hour,
        window_seconds=3600,
    )
    conn.commit()
    if not allowed:
        return jsonify({"error": "Manual reminder rate limit exceeded.", "retry_after": retry_after}), 429

    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    if appt is None:
        return jsonify({"error": "Appointment not found."}), 404
    if appt["status"] != "confirmed":
        return jsonify({"error": f"Cannot remind a {appt['status']} appointment."}), 400

    conn.execute("BEGIN IMMEDIATE")
    job = conn.execute(
        """
        SELECT id FROM reminder_jobs
        WHERE appointment_id = ? AND schedule_version = ? AND channel = ?
        """,
        (appointment_id, appt["reminder_schedule_version"], channel),
    ).fetchone()
    if job is None:
        jid = f"rem_{secrets.token_hex(8)}"
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO reminder_jobs (
                id, appointment_id, schedule_version, channel,
                scheduled_at_utc, scheduled_local_display, status,
                attempts, max_attempts, idempotency_key, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, 'Manual Trigger', 'scheduled', 0, 1, ?, ?, ?)
            """,
            (jid, appointment_id, appt["reminder_schedule_version"], channel, now_iso, f"manual_{jid}", now_iso, now_iso),
        )
        job_id = jid
    else:
        job_id = job["id"]

    result = execute_reminder_job(conn, settings, job_id, force_manual=True)
    write_audit_log(
        conn,
        action="manual_reminder_send",
        entity_type="appointment",
        entity_id=appointment_id,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={"channel": channel, "reminder_id": job_id, "result_status": result.get("status")},
        ip_address=request.remote_addr,
    )
    conn.commit()
    return jsonify({"result": result})


@admin_bp.get("/providers/status")
@require_roles("admin")
def provider_status():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    base_api = settings.public_api_url
    return jsonify(
        {
            "providers": settings.provider_status_summary(),
            "webhook_urls": {
                "twilio_voice": f"{base_api}/api/webhooks/twilio/voice",
                "twilio_whatsapp": f"{base_api}/api/webhooks/twilio/whatsapp",
                "meta_whatsapp": f"{base_api}/api/webhooks/whatsapp/meta",
                "resend_email": f"{base_api}/api/webhooks/email/resend",
            },
            "verify_webhook_signatures": settings.verify_webhook_signatures,
        }
    )


@admin_bp.get("/settings")
@require_roles("admin")
def get_hospital_settings():
    conn = current_app.extensions["get_db"]()
    row = conn.execute("SELECT * FROM hospitals WHERE id = 'hosp_meridian'").fetchone()
    return jsonify({"hospital": dict(row)})


@admin_bp.put("/settings")
@require_roles("admin")
def update_hospital_settings():
    conn = current_app.extensions["get_db"]()
    user = g.current_user
    data = request.get_json(silent=True) or {}

    tz_name = (data.get("timezone") or "").strip()
    email_t = (data.get("email_reminder_time") or "").strip()
    wa_t = (data.get("whatsapp_reminder_time") or "").strip()
    call_t = (data.get("call_reminder_time") or "").strip()

    try:
        get_zoneinfo(tz_name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    for label, val in [("email_reminder_time", email_t), ("whatsapp_reminder_time", wa_t), ("call_reminder_time", call_t)]:
        if not is_valid_hhmm(val):
            return jsonify({"error": f"Invalid {label} (expected HH:MM)."}), 400

    try:
        min_lead = max(5, min(int(data.get("min_lead_minutes", 15)), 180))
        imm_window = max(10, min(int(data.get("immediate_window_minutes", 60)), 240))
        max_retries = max(1, min(int(data.get("max_retry_attempts", 3)), 5))
        max_call_retries = max(1, min(int(data.get("max_call_retry_attempts", 2)), 3))
        retention_days = max(7, min(int(data.get("retention_days", 90)), 3650))
    except (TypeError, ValueError):
        return jsonify({"error": "Lead time, window, retry, and retention fields must be valid integers."}), 400

    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        UPDATE hospitals
        SET name = COALESCE(NULLIF(?, ''), name),
            address = COALESCE(NULLIF(?, ''), address),
            timezone = ?,
            email_reminder_time = ?,
            whatsapp_reminder_time = ?,
            call_reminder_time = ?,
            min_lead_minutes = ?,
            immediate_window_minutes = ?,
            max_retry_attempts = ?,
            max_call_retry_attempts = ?,
            retention_days = ?,
            updated_at_utc = ?
        WHERE id = 'hosp_meridian'
        """,
        (
            (data.get("name") or "").strip(),
            (data.get("address") or "").strip(),
            tz_name, email_t, wa_t, call_t,
            min_lead, imm_window, max_retries, max_call_retries, retention_days, now_iso,
        ),
    )
    write_audit_log(
        conn,
        action="hospital_settings_updated",
        entity_type="hospital",
        entity_id="hosp_meridian",
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={
            "timezone": tz_name,
            "email_reminder_time": email_t,
            "whatsapp_reminder_time": wa_t,
            "call_reminder_time": call_t,
            "max_retry_attempts": max_retries,
            "max_call_retry_attempts": max_call_retries,
        },
        ip_address=request.remote_addr,
    )
    conn.commit()
    row = conn.execute("SELECT * FROM hospitals WHERE id = 'hosp_meridian'").fetchone()
    return jsonify({"hospital": dict(row)})


@admin_bp.post("/scheduler/tick")
@require_roles("admin")
def trigger_scheduler_tick():
    settings = current_app.config["SMARTMEET_SETTINGS"]
    results = process_due_reminders(settings.database_path, settings, worker_id="admin-manual-tick")
    return jsonify({"processed": len(results), "results": results})


@admin_bp.get("/audit-logs")
@require_roles("admin")
def list_audit_logs():
    conn = current_app.extensions["get_db"]()
    rows = conn.execute(
        """
        SELECT id, actor_user_id, actor_role, action, entity_type, entity_id,
               details_json, created_at_utc
        FROM audit_logs
        ORDER BY created_at_utc DESC
        LIMIT 100
        """
    ).fetchall()
    return jsonify({"logs": [dict(r) for r in rows]})
