"""Appointment booking, lifecycle (reschedule/cancel/complete), and patient preferences routes."""

from __future__ import annotations

import secrets
from datetime import date, datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request

from .scheduler import cancel_pending_reminders, schedule_reminders_for_appointment
from .security import (
    is_valid_e164,
    is_valid_email,
    is_valid_hhmm,
    normalize_e164,
    require_auth,
    require_roles,
    write_audit_log,
)
from .timezone_utils import appointment_local_to_utc, get_zoneinfo

appointments_bp = Blueprint("appointments", __name__, url_prefix="/api")


def _hydrate_appointment(conn, row) -> dict:
    item = dict(row)
    jobs = conn.execute(
        """
        SELECT id, channel, schedule_version, scheduled_at_utc, scheduled_local_display,
               status, attempts, max_attempts, next_retry_at_utc, provider,
               provider_message_id, last_error, last_error_code, last_attempted_at_utc,
               completed_at_utc, updated_at_utc
        FROM reminder_jobs
        WHERE appointment_id = ? AND schedule_version = ?
        ORDER BY CASE channel WHEN 'email' THEN 1 WHEN 'whatsapp' THEN 2 ELSE 3 END
        """,
        (item["id"], item["reminder_schedule_version"]),
    ).fetchall()
    item["reminders"] = [dict(j) for j in jobs]
    return item


@appointments_bp.get("/appointments")
@require_auth
def list_appointments():
    conn = current_app.extensions["get_db"]()
    user = g.current_user
    if user["role"] == "admin":
        rows = conn.execute(
            "SELECT * FROM appointments ORDER BY appointment_datetime_utc ASC"
        ).fetchall()
    elif user["role"] == "doctor":
        rows = conn.execute(
            """
            SELECT id, booking_ref, hospital_id, patient_id, doctor_id, patient_name,
                   doctor_name, department, hospital_name, hospital_address,
                   appointment_date, appointment_time, appointment_datetime_utc,
                   timezone, status, reminder_schedule_version, notes, created_at_utc, updated_at_utc
            FROM appointments
            WHERE doctor_id = ?
            ORDER BY appointment_datetime_utc ASC
            """,
            (user["id"],),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM appointments WHERE patient_id = ? ORDER BY appointment_datetime_utc DESC",
            (user["id"],),
        ).fetchall()

    return jsonify({"appointments": [_hydrate_appointment(conn, r) for r in rows]})


@appointments_bp.post("/appointments")
@require_roles("patient", "admin")
def create_appointment():
    conn = current_app.extensions["get_db"]()
    settings = current_app.config["SMARTMEET_SETTINGS"]
    user = g.current_user
    data = request.get_json(silent=True) or {}

    idempotency_key = (data.get("idempotency_key") or "").strip()
    if not idempotency_key or len(idempotency_key) < 6:
        idempotency_key = f"auto_{secrets.token_hex(12)}"

    # Prevent duplicate appointment on page refresh or double submit
    existing = conn.execute(
        "SELECT * FROM appointments WHERE idempotency_key = ?", (idempotency_key,)
    ).fetchone()
    if existing:
        if user["role"] == "patient" and existing["patient_id"] != user["id"]:
            return jsonify({"error": "Idempotency key conflict."}), 409
        return jsonify({"appointment": _hydrate_appointment(conn, existing), "deduplicated": True}), 200

    doctor_id = (data.get("doctor_id") or "").strip()
    appt_date = (data.get("appointment_date") or "").strip()
    appt_time = (data.get("appointment_time") or "").strip()
    hospital_id = (data.get("hospital_id") or "hosp_meridian").strip()
    notes = (data.get("notes") or "").strip()[:300]

    # Validate date & time
    try:
        date.fromisoformat(appt_date)
    except ValueError:
        return jsonify({"error": "Invalid appointment_date (expected YYYY-MM-DD)."}), 400
    if not is_valid_hhmm(appt_time):
        return jsonify({"error": "Invalid appointment_time (expected HH:MM 24-hour format)."}), 400

    hosp = conn.execute("SELECT * FROM hospitals WHERE id = ?", (hospital_id,)).fetchone()
    if hosp is None:
        return jsonify({"error": "Hospital not found."}), 404

    tz_name = (data.get("timezone") or hosp["timezone"]).strip()
    try:
        get_zoneinfo(tz_name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    appt_utc = appointment_local_to_utc(appt_date, appt_time, tz_name)
    if appt_utc <= datetime.now(timezone.utc):
        return jsonify({"error": "Appointment date and time must be in the future."}), 400

    doctor = conn.execute(
        "SELECT * FROM users WHERE id = ? AND role = 'doctor' AND is_active = 1", (doctor_id,)
    ).fetchone()
    if doctor is None:
        return jsonify({"error": "Selected doctor not found."}), 404

    if user["role"] == "admin" and data.get("patient_id"):
        patient = conn.execute(
            "SELECT * FROM users WHERE id = ? AND role = 'patient'", (data["patient_id"],)
        ).fetchone()
        if patient is None:
            return jsonify({"error": "Patient not found."}), 404
    else:
        patient = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()

    verified_email = (data.get("email") or patient["email"]).strip().lower()
    verified_phone = normalize_e164(data.get("phone") or patient["phone"])
    wa_raw = (data.get("whatsapp_number") or patient["whatsapp_number"] or verified_phone).strip()
    whatsapp_number = normalize_e164(wa_raw)

    if not is_valid_email(verified_email):
        return jsonify({"error": "A valid verified email address is required."}), 400
    if not is_valid_e164(verified_phone):
        return jsonify({"error": "Phone number must be valid E.164 format (with country code)."}), 400
    if not is_valid_e164(whatsapp_number):
        return jsonify({"error": "WhatsApp number must be valid E.164 format."}), 400

    # Prevent accidental double-booking for same patient + doctor + exact datetime
    dup_slot = conn.execute(
        """
        SELECT id FROM appointments
        WHERE patient_id = ? AND doctor_id = ? AND appointment_datetime_utc = ? AND status = 'confirmed'
        """,
        (patient["id"], doctor["id"], appt_utc.isoformat()),
    ).fetchone()
    if dup_slot:
        return jsonify({"error": "You already have a confirmed appointment with this doctor at that exact time."}), 409

    aid = f"apt_{secrets.token_hex(6)}"
    booking_ref = f"SM-{datetime.now(timezone.utc).year}-{secrets.randbelow(899999) + 100000}"
    now_iso = datetime.now(timezone.utc).isoformat()

    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        """
        INSERT INTO appointments (
            id, booking_ref, idempotency_key, hospital_id, patient_id, doctor_id,
            patient_name, verified_phone, verified_email, whatsapp_number,
            doctor_name, department, hospital_name, hospital_address,
            appointment_date, appointment_time, appointment_datetime_utc, timezone,
            status, reminder_schedule_version, notes, created_at_utc, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 1, ?, ?, ?)
        """,
        (
            aid, booking_ref, idempotency_key, hosp["id"], patient["id"], doctor["id"],
            patient["name"], verified_phone, verified_email, whatsapp_number,
            doctor["name"], doctor["department"] or "Outpatient", hosp["name"], hosp["address"],
            appt_date, appt_time, appt_utc.isoformat(), tz_name,
            notes, now_iso, now_iso,
        ),
    )

    # Optionally update explicit consent preferences if supplied at booking time
    if any(k in data for k in ("email_consent", "whatsapp_consent", "phone_call_consent")):
        _apply_consent_updates(conn, patient["id"], data, whatsapp_number, source="booking_form")

    schedule_reminders_for_appointment(conn, appointment_id=aid, settings=settings)
    write_audit_log(
        conn,
        action="appointment_created",
        entity_type="appointment",
        entity_id=aid,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={"booking_ref": booking_ref, "doctor_id": doctor["id"], "date": appt_date, "time": appt_time, "tz": tz_name},
        ip_address=request.remote_addr,
    )
    conn.commit()

    created = conn.execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
    return jsonify({"appointment": _hydrate_appointment(conn, created), "deduplicated": False}), 201


@appointments_bp.post("/appointments/<appointment_id>/reschedule")
@require_roles("patient", "admin")
def reschedule_appointment(appointment_id: str):
    conn = current_app.extensions["get_db"]()
    settings = current_app.config["SMARTMEET_SETTINGS"]
    user = g.current_user
    data = request.get_json(silent=True) or {}

    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    if appt is None:
        return jsonify({"error": "Appointment not found."}), 404
    if user["role"] == "patient" and appt["patient_id"] != user["id"]:
        return jsonify({"error": "Forbidden."}), 403
    if appt["status"] in {"cancelled", "completed"}:
        return jsonify({"error": f"Cannot reschedule a {appt['status']} appointment."}), 400

    new_date = (data.get("appointment_date") or "").strip()
    new_time = (data.get("appointment_time") or "").strip()
    new_tz = (data.get("timezone") or appt["timezone"]).strip()

    try:
        date.fromisoformat(new_date)
        get_zoneinfo(new_tz)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not is_valid_hhmm(new_time):
        return jsonify({"error": "Invalid appointment_time (expected HH:MM)."}), 400

    new_utc = appointment_local_to_utc(new_date, new_time, new_tz)
    if new_utc <= datetime.now(timezone.utc):
        return jsonify({"error": "Rescheduled time must be in the future."}), 400

    new_version = appt["reminder_schedule_version"] + 1
    now_iso = datetime.now(timezone.utc).isoformat()

    conn.execute("BEGIN IMMEDIATE")
    cancelled_count = cancel_pending_reminders(
        conn,
        appointment_id=appointment_id,
        reason="rescheduled_to_new_time",
    )
    conn.execute(
        """
        UPDATE appointments
        SET appointment_date = ?, appointment_time = ?, appointment_datetime_utc = ?,
            timezone = ?, status = 'confirmed', reminder_schedule_version = ?, updated_at_utc = ?
        WHERE id = ?
        """,
        (new_date, new_time, new_utc.isoformat(), new_tz, new_version, now_iso, appointment_id),
    )
    schedule_reminders_for_appointment(conn, appointment_id=appointment_id, settings=settings)
    write_audit_log(
        conn,
        action="appointment_rescheduled",
        entity_type="appointment",
        entity_id=appointment_id,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={
            "old_date": appt["appointment_date"],
            "old_time": appt["appointment_time"],
            "new_date": new_date,
            "new_time": new_time,
            "cancelled_stale_jobs": cancelled_count,
            "new_schedule_version": new_version,
        },
        ip_address=request.remote_addr,
    )
    conn.commit()

    updated = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    return jsonify({"appointment": _hydrate_appointment(conn, updated), "cancelled_stale_jobs": cancelled_count})


@appointments_bp.post("/appointments/<appointment_id>/cancel")
@require_roles("patient", "admin")
def cancel_appointment(appointment_id: str):
    conn = current_app.extensions["get_db"]()
    user = g.current_user
    data = request.get_json(silent=True) or {}
    reason = (data.get("reason") or "cancelled_by_user").strip()[:160]

    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    if appt is None:
        return jsonify({"error": "Appointment not found."}), 404
    if user["role"] == "patient" and appt["patient_id"] != user["id"]:
        return jsonify({"error": "Forbidden."}), 403
    if appt["status"] == "completed":
        return jsonify({"error": "Cannot cancel a completed appointment."}), 400

    conn.execute("BEGIN IMMEDIATE")
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "UPDATE appointments SET status = 'cancelled', updated_at_utc = ? WHERE id = ?",
        (now_iso, appointment_id),
    )
    cancelled_count = cancel_pending_reminders(conn, appointment_id=appointment_id, reason=reason)
    write_audit_log(
        conn,
        action="appointment_cancelled",
        entity_type="appointment",
        entity_id=appointment_id,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={"reason": reason, "cancelled_jobs": cancelled_count},
        ip_address=request.remote_addr,
    )
    conn.commit()

    updated = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    return jsonify({"appointment": _hydrate_appointment(conn, updated), "cancelled_jobs": cancelled_count})


@appointments_bp.post("/appointments/<appointment_id>/complete")
@require_roles("doctor", "admin")
def complete_appointment(appointment_id: str):
    conn = current_app.extensions["get_db"]()
    user = g.current_user

    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    if appt is None:
        return jsonify({"error": "Appointment not found."}), 404
    if user["role"] == "doctor" and appt["doctor_id"] != user["id"]:
        return jsonify({"error": "Forbidden."}), 403

    conn.execute("BEGIN IMMEDIATE")
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "UPDATE appointments SET status = 'completed', updated_at_utc = ? WHERE id = ?",
        (now_iso, appointment_id),
    )
    cancelled_count = cancel_pending_reminders(conn, appointment_id=appointment_id, reason="appointment_completed")
    write_audit_log(
        conn,
        action="appointment_completed",
        entity_type="appointment",
        entity_id=appointment_id,
        actor_user_id=user["id"],
        actor_role=user["role"],
        details={"cancelled_jobs": cancelled_count},
        ip_address=request.remote_addr,
    )
    conn.commit()

    updated = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    return jsonify({"appointment": _hydrate_appointment(conn, updated), "cancelled_jobs": cancelled_count})


def _apply_consent_updates(conn, patient_id: str, data: dict, whatsapp_number: str | None, source: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    curr = conn.execute("SELECT * FROM patient_preferences WHERE patient_id = ?", (patient_id,)).fetchone()

    em_en = int(bool(data["email_consent"])) if "email_consent" in data else (
        int(bool(data["email_enabled"])) if "email_enabled" in data else (curr["email_enabled"] if curr else 0)
    )
    wa_en = int(bool(data["whatsapp_consent"])) if "whatsapp_consent" in data else (
        int(bool(data["whatsapp_enabled"])) if "whatsapp_enabled" in data else (curr["whatsapp_enabled"] if curr else 0)
    )
    call_en = int(bool(data["phone_call_consent"])) if "phone_call_consent" in data else (
        int(bool(data["phone_call_enabled"])) if "phone_call_enabled" in data else (curr["phone_call_enabled"] if curr else 0)
    )

    em_ts = (curr["email_consent_at_utc"] if curr and curr["email_consent_at_utc"] else now_iso) if em_en else None
    wa_ts = (curr["whatsapp_consent_at_utc"] if curr and curr["whatsapp_consent_at_utc"] else now_iso) if wa_en else None
    call_ts = (curr["phone_call_consent_at_utc"] if curr and curr["phone_call_consent_at_utc"] else now_iso) if call_en else None
    final_wa = whatsapp_number if whatsapp_number else (curr["whatsapp_number"] if curr else None)

    conn.execute(
        """
        INSERT INTO patient_preferences (
            patient_id, email_enabled, whatsapp_enabled, phone_call_enabled,
            email_consent_at_utc, whatsapp_consent_at_utc, phone_call_consent_at_utc,
            whatsapp_number, opt_out_source, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(patient_id) DO UPDATE SET
            email_enabled = excluded.email_enabled,
            whatsapp_enabled = excluded.whatsapp_enabled,
            phone_call_enabled = excluded.phone_call_enabled,
            email_consent_at_utc = excluded.email_consent_at_utc,
            whatsapp_consent_at_utc = excluded.whatsapp_consent_at_utc,
            phone_call_consent_at_utc = excluded.phone_call_consent_at_utc,
            whatsapp_number = excluded.whatsapp_number,
            opt_out_source = excluded.opt_out_source,
            updated_at_utc = excluded.updated_at_utc
        """,
        (patient_id, em_en, wa_en, call_en, em_ts, wa_ts, call_ts, final_wa, source, now_iso),
    )


@appointments_bp.get("/patient/preferences")
@require_roles("patient")
def get_preferences():
    conn = current_app.extensions["get_db"]()
    user = g.current_user
    row = conn.execute("SELECT * FROM patient_preferences WHERE patient_id = ?", (user["id"],)).fetchone()
    if row is None:
        return jsonify(
            {
                "preferences": {
                    "patient_id": user["id"],
                    "email_enabled": False,
                    "whatsapp_enabled": False,
                    "phone_call_enabled": False,
                    "email_consent_at_utc": None,
                    "whatsapp_consent_at_utc": None,
                    "phone_call_consent_at_utc": None,
                    "whatsapp_number": user["whatsapp_number"] or user["phone"],
                }
            }
        )
    data = dict(row)
    data["email_enabled"] = bool(data["email_enabled"])
    data["whatsapp_enabled"] = bool(data["whatsapp_enabled"])
    data["phone_call_enabled"] = bool(data["phone_call_enabled"])
    return jsonify({"preferences": data})


@appointments_bp.put("/patient/preferences")
@require_roles("patient")
def update_preferences():
    conn = current_app.extensions["get_db"]()
    user = g.current_user
    data = request.get_json(silent=True) or {}

    wa_number = None
    if "whatsapp_number" in data and data["whatsapp_number"]:
        wa_number = normalize_e164(data["whatsapp_number"])
        if not is_valid_e164(wa_number):
            return jsonify({"error": "WhatsApp number must be in E.164 international format."}), 400

    conn.execute("BEGIN IMMEDIATE")
    _apply_consent_updates(conn, user["id"], data, wa_number, source="patient_settings")
    if wa_number:
        conn.execute("UPDATE users SET whatsapp_number = ? WHERE id = ?", (wa_number, user["id"]))
    write_audit_log(
        conn,
        action="preferences_updated",
        entity_type="patient_preferences",
        entity_id=user["id"],
        actor_user_id=user["id"],
        actor_role="patient",
        details={
            "email_enabled": data.get("email_enabled"),
            "whatsapp_enabled": data.get("whatsapp_enabled"),
            "phone_call_enabled": data.get("phone_call_enabled"),
        },
        ip_address=request.remote_addr,
    )
    conn.commit()

    row = conn.execute("SELECT * FROM patient_preferences WHERE patient_id = ?", (user["id"],)).fetchone()
    out = dict(row)
    out["email_enabled"] = bool(out["email_enabled"])
    out["whatsapp_enabled"] = bool(out["whatsapp_enabled"])
    out["phone_call_enabled"] = bool(out["phone_call_enabled"])
    return jsonify({"preferences": out})
