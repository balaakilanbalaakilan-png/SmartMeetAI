"""Authentication, registration, doctor directory, and hospital public info routes."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, make_response, request

from .security import (
    check_rate_limit,
    create_session,
    hash_password,
    hash_token,
    is_valid_email,
    is_valid_e164,
    normalize_e164,
    require_auth,
    verify_password,
    write_audit_log,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/api")


def _serialize_user(row) -> dict:
    return {
        "id": row["id"],
        "role": row["role"],
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "whatsapp_number": row["whatsapp_number"],
        "department": row["department"],
        "hospital_id": row["hospital_id"],
    }


@auth_bp.post("/auth/login")
def login():
    conn = current_app.extensions["get_db"]()
    ip = request.remote_addr or "unknown"
    allowed, retry_after = check_rate_limit(conn, f"login:{ip}", max_requests=30, window_seconds=900)
    conn.commit()
    if not allowed:
        return jsonify({"error": "Too many login attempts. Please try again later.", "retry_after": retry_after}), 429

    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    expected_role = (data.get("role") or "").strip().lower() or None

    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    row = conn.execute(
        "SELECT * FROM users WHERE lower(email) = ? AND is_active = 1",
        (email,),
    ).fetchone()
    if row is None or not verify_password(row["password_hash"], password):
        return jsonify({"error": "Invalid email or password."}), 401
    if expected_role and row["role"] != expected_role:
        return jsonify({"error": f"This account is not authorized for the {expected_role} portal."}), 403

    token, expires_at = create_session(conn, row["id"])
    write_audit_log(
        conn,
        action="user_login",
        entity_type="user",
        entity_id=row["id"],
        actor_user_id=row["id"],
        actor_role=row["role"],
        ip_address=ip,
    )
    conn.commit()

    resp = make_response(
        jsonify(
            {
                "token": token,
                "expires_at_utc": expires_at,
                "user": _serialize_user(row),
            }
        )
    )
    is_prod = current_app.config["SMARTMEET_SETTINGS"].flask_env == "production"
    resp.set_cookie(
        "smartmeet_session",
        token,
        httponly=True,
        samesite=("None" if is_prod else "Lax"),
        secure=is_prod,
        max_age=86400,
    )
    return resp


@auth_bp.post("/auth/register")
def register_patient():
    conn = current_app.extensions["get_db"]()
    data = request.get_json(silent=True) or {}

    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = normalize_e164(data.get("phone") or "")
    whatsapp_raw = (data.get("whatsapp_number") or "").strip()
    whatsapp_number = normalize_e164(whatsapp_raw) if whatsapp_raw else phone
    password = data.get("password") or ""

    # Explicit opt-in flags; never assume contact details equal consent for all channels
    email_consent = bool(data.get("email_consent", False))
    whatsapp_consent = bool(data.get("whatsapp_consent", False))
    phone_call_consent = bool(data.get("phone_call_consent", False))

    if len(name) < 2:
        return jsonify({"error": "Full name is required."}), 400
    if not is_valid_email(email):
        return jsonify({"error": "A valid email address is required."}), 400
    if not is_valid_e164(phone):
        return jsonify({"error": "Phone number must include country code in E.164 format (e.g. +919876543210)."}), 400
    if not is_valid_e164(whatsapp_number):
        return jsonify({"error": "WhatsApp number must be valid E.164 format."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters long."}), 400

    existing = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (email,)).fetchone()
    if existing:
        return jsonify({"error": "An account with this email already exists."}), 409

    now_iso = datetime.now(timezone.utc).isoformat()
    uid = f"usr_pat_{secrets.token_hex(6)}"
    try:
        conn.execute(
            """
            INSERT INTO users (id, hospital_id, role, name, email, phone, whatsapp_number, password_hash, created_at_utc)
            VALUES (?, 'hosp_meridian', 'patient', ?, ?, ?, ?, ?, ?)
            """,
            (uid, name, email, phone, whatsapp_number, hash_password(password), now_iso),
        )
    except Exception as exc:
        if "UNIQUE constraint" in str(exc):
            conn.rollback()
            return jsonify({"error": "An account with this email already exists."}), 409
        raise
    conn.execute(
        """
        INSERT INTO patient_preferences (
            patient_id, email_enabled, whatsapp_enabled, phone_call_enabled,
            email_consent_at_utc, whatsapp_consent_at_utc, phone_call_consent_at_utc,
            whatsapp_number, opt_out_source, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'registration', ?)
        """,
        (
            uid,
            1 if email_consent else 0,
            1 if whatsapp_consent else 0,
            1 if phone_call_consent else 0,
            now_iso if email_consent else None,
            now_iso if whatsapp_consent else None,
            now_iso if phone_call_consent else None,
            whatsapp_number,
            now_iso,
        ),
    )

    token, expires_at = create_session(conn, uid)
    write_audit_log(
        conn,
        action="patient_registered",
        entity_type="user",
        entity_id=uid,
        actor_user_id=uid,
        actor_role="patient",
        details={
            "email_consent": email_consent,
            "whatsapp_consent": whatsapp_consent,
            "phone_call_consent": phone_call_consent,
        },
        ip_address=request.remote_addr,
    )
    conn.commit()

    user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    resp = make_response(
        jsonify({"token": token, "expires_at_utc": expires_at, "user": _serialize_user(user_row)}),
        201,
    )
    is_prod = current_app.config["SMARTMEET_SETTINGS"].flask_env == "production"
    resp.set_cookie(
        "smartmeet_session",
        token,
        httponly=True,
        samesite=("None" if is_prod else "Lax"),
        secure=is_prod,
        max_age=86400,
    )
    return resp


@auth_bp.post("/auth/logout")
def logout():
    conn = current_app.extensions["get_db"]()
    auth_header = request.headers.get("Authorization", "")
    raw = auth_header[7:].strip() if auth_header.startswith("Bearer ") else request.cookies.get("smartmeet_session")
    if raw:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw),))
        conn.commit()
    is_prod = current_app.config["SMARTMEET_SETTINGS"].flask_env == "production"
    resp = make_response(jsonify({"ok": True}))
    resp.delete_cookie("smartmeet_session", samesite=("None" if is_prod else "Lax"), secure=is_prod)
    return resp


@auth_bp.get("/auth/me")
@require_auth
def me():
    return jsonify({"user": g.current_user})


@auth_bp.get("/doctors")
def list_doctors():
    conn = current_app.extensions["get_db"]()
    rows = conn.execute(
        """
        SELECT id, name, department, hospital_id
        FROM users
        WHERE role = 'doctor' AND is_active = 1
        ORDER BY department ASC, name ASC
        """
    ).fetchall()
    return jsonify({"doctors": [dict(r) for r in rows]})


@auth_bp.get("/hospitals/public")
def public_hospitals():
    conn = current_app.extensions["get_db"]()
    rows = conn.execute(
        """
        SELECT id, name, address, phone, timezone,
               email_reminder_time, whatsapp_reminder_time, call_reminder_time,
               min_lead_minutes, immediate_window_minutes
        FROM hospitals
        ORDER BY name ASC
        """
    ).fetchall()
    return jsonify({"hospitals": [dict(r) for r in rows]})
