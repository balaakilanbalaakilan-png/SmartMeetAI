"""Security, validation, PII masking, rate limiting, and webhook signature verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Callable

from flask import current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

SESSION_TTL_HOURS = 24
SENSITIVE_AUDIT_KEYS = {
    "password",
    "password_hash",
    "token",
    "secret",
    "api_key",
    "auth_token",
    "access_token",
    "otp",
    "otp_hash",
}


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(password_hash: str, password: str) -> bool:
    return check_password_hash(password_hash, password)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def normalize_e164(phone: str) -> str:
    cleaned = re.sub(r"[\s\-()]", "", (phone or "").strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if not cleaned.startswith("+") and cleaned.isdigit() and len(cleaned) == 10:
        cleaned = "+91" + cleaned
    return cleaned


def is_valid_e164(phone: str) -> bool:
    return bool(E164_RE.match(phone or ""))


def is_valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match((email or "").strip().lower()))


def is_valid_hhmm(value: str) -> bool:
    return bool(HHMM_RE.match((value or "").strip()))


def mask_phone(phone: str) -> str:
    if not phone:
        return ""
    cleaned = re.sub(r"\s+", "", phone)
    if len(cleaned) <= 6:
        return "***"
    return f"{cleaned[:3]}{'*' * (len(cleaned) - 6)}{cleaned[-3:]}"


def mask_email(email: str) -> str:
    if not email or "@" not in email:
        return ""
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "*"
    else:
        masked_local = local[0] + "***" + local[-1]
    return f"{masked_local}@{domain}"


def sanitize_dict(data: dict) -> dict:
    """Redact credentials, tokens, OTPs, and full contact details from logs/audits."""
    sanitized: dict = {}
    for k, v in (data or {}).items():
        lk = k.lower()
        if any(s in lk for s in SENSITIVE_AUDIT_KEYS):
            sanitized[k] = "[REDACTED]"
        elif isinstance(v, str) and ("phone" in lk or "mobile" in lk or "whatsapp" in lk):
            sanitized[k] = mask_phone(v)
        elif isinstance(v, str) and "email" in lk:
            sanitized[k] = mask_email(v)
        elif isinstance(v, dict):
            sanitized[k] = sanitize_dict(v)
        else:
            sanitized[k] = v
    return sanitized


def write_audit_log(
    conn,
    action: str,
    entity_type: str,
    entity_id: str,
    actor_user_id: str | None = None,
    actor_role: str | None = None,
    details: dict | None = None,
    ip_address: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (
            id, actor_user_id, actor_role, action, entity_type, entity_id,
            details_json, ip_address, created_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"aud_{secrets.token_hex(8)}",
            actor_user_id,
            actor_role,
            action,
            entity_type,
            entity_id,
            json.dumps(sanitize_dict(details or {})),
            ip_address,
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def check_rate_limit(conn, key: str, max_requests: int, window_seconds: int = 3600) -> tuple[bool, int]:
    """Fixed-window SQLite rate limiter. Returns (allowed, retry_after_seconds)."""
    now = int(time.time())
    window_start = now - (now % window_seconds)
    row = conn.execute(
        "SELECT count FROM rate_limits WHERE key = ? AND window_start = ?",
        (key, window_start),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO rate_limits (key, window_start, count) VALUES (?, ?, 1)",
            (key, window_start),
        )
        # Clean stale buckets opportunistically
        conn.execute("DELETE FROM rate_limits WHERE window_start < ?", (now - window_seconds * 2,))
        return True, 0
    if row["count"] >= max_requests:
        retry_after = (window_start + window_seconds) - now
        return False, max(retry_after, 1)
    conn.execute(
        "UPDATE rate_limits SET count = count + 1 WHERE key = ? AND window_start = ?",
        (key, window_start),
    )
    return True, 0


# ---------------------------------------------------------------------------
# Provider Webhook Signature Verifiers
# ---------------------------------------------------------------------------

def verify_twilio_signature(
    auth_token: str,
    url: str,
    params: dict[str, str],
    provided_signature: str | None,
) -> bool:
    """Verify Twilio X-Twilio-Signature (HMAC-SHA1 base64 of URL + sorted POST params)."""
    if not auth_token or not provided_signature:
        return False
    payload = url
    for key in sorted(params.keys()):
        payload += key + str(params[key])
    digest = hmac.new(
        auth_token.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, provided_signature.strip())


def verify_meta_signature(
    app_secret: str,
    raw_body: bytes,
    provided_signature: str | None,
) -> bool:
    """Verify Meta WhatsApp X-Hub-Signature-256 ('sha256=<hex>')."""
    if not app_secret or not provided_signature or not provided_signature.startswith("sha256="):
        return False
    expected_hex = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected_hex, provided_signature[7:].strip().lower())


def verify_resend_svix_signature(
    webhook_secret: str,
    raw_body: bytes,
    svix_id: str | None,
    svix_timestamp: str | None,
    svix_signature: str | None,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify Resend (Svix) webhook signature using HMAC-SHA256."""
    if not webhook_secret or not svix_id or not svix_timestamp or not svix_signature:
        return False
    try:
        ts = int(svix_timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - ts) > tolerance_seconds:
        return False

    secret_part = webhook_secret[6:] if webhook_secret.startswith("whsec_") else webhook_secret
    try:
        secret_bytes = base64.b64decode(secret_part)
    except Exception:
        secret_bytes = secret_part.encode("utf-8")

    signed_content = f"{svix_id}.{svix_timestamp}.{raw_body.decode('utf-8')}".encode("utf-8")
    expected_b64 = base64.b64encode(
        hmac.new(secret_bytes, signed_content, hashlib.sha256).digest()
    ).decode("utf-8")

    for entry in svix_signature.split(" "):
        if entry.startswith("v1,"):
            candidate = entry[3:].strip()
            if hmac.compare_digest(expected_b64, candidate):
                return True
    return False


# ---------------------------------------------------------------------------
# Session & Authorization Helpers
# ---------------------------------------------------------------------------

def create_session(conn, user_id: str) -> tuple[str, str]:
    raw_token = generate_session_token()
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at_utc, created_at_utc) VALUES (?, ?, ?, ?)",
        (hash_token(raw_token), user_id, expires_at, datetime.now(timezone.utc).isoformat()),
    )
    return raw_token, expires_at


def _extract_token() -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return request.cookies.get("smartmeet_session")


def load_authenticated_user(conn) -> dict | None:
    raw = _extract_token()
    if not raw:
        return None
    row = conn.execute(
        """
        SELECT u.id, u.role, u.name, u.email, u.phone, u.whatsapp_number, u.department, u.hospital_id,
               s.expires_at_utc
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ? AND u.is_active = 1
        """,
        (hash_token(raw),),
    ).fetchone()
    if row is None:
        return None
    expires_at = datetime.fromisoformat(row["expires_at_utc"])
    if expires_at <= datetime.now(timezone.utc):
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw),))
        conn.commit()
        return None
    user = dict(row)
    user.pop("expires_at_utc", None)
    return user


def require_auth(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args, **kwargs):
        conn = current_app.extensions["get_db"]()
        user = load_authenticated_user(conn)
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        g.current_user = user
        return fn(*args, **kwargs)

    return wrapper


def require_roles(*allowed_roles: str) -> Callable:
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            conn = current_app.extensions["get_db"]()
            user = load_authenticated_user(conn)
            if user is None:
                return jsonify({"error": "Authentication required."}), 401
            if user["role"] not in allowed_roles:
                return jsonify({"error": "Forbidden: insufficient permissions."}), 403
            g.current_user = user
            return fn(*args, **kwargs)

        return wrapper

    return decorator
