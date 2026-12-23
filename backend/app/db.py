"""SQLite schema, connection management, WAL config, and idempotent development seeding."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Settings
from .security import hash_password
from .timezone_utils import (
    appointment_local_to_utc,
    compute_appointment_day_schedule,
    get_zoneinfo,
)

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS hospitals (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    phone TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    email_reminder_time TEXT NOT NULL DEFAULT '08:00',
    whatsapp_reminder_time TEXT NOT NULL DEFAULT '08:05',
    call_reminder_time TEXT NOT NULL DEFAULT '08:10',
    min_lead_minutes INTEGER NOT NULL DEFAULT 15,
    immediate_window_minutes INTEGER NOT NULL DEFAULT 60,
    max_retry_attempts INTEGER NOT NULL DEFAULT 3,
    max_call_retry_attempts INTEGER NOT NULL DEFAULT 2,
    retention_days INTEGER NOT NULL DEFAULT 90,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    hospital_id TEXT NOT NULL REFERENCES hospitals(id),
    role TEXT NOT NULL CHECK (role IN ('admin', 'doctor', 'patient')),
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    phone TEXT NOT NULL,
    whatsapp_number TEXT,
    department TEXT,
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at_utc TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patient_preferences (
    patient_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email_enabled INTEGER NOT NULL DEFAULT 1,
    whatsapp_enabled INTEGER NOT NULL DEFAULT 0,
    phone_call_enabled INTEGER NOT NULL DEFAULT 0,
    email_consent_at_utc TEXT,
    whatsapp_consent_at_utc TEXT,
    phone_call_consent_at_utc TEXT,
    whatsapp_number TEXT,
    opt_out_source TEXT,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id TEXT PRIMARY KEY,
    booking_ref TEXT UNIQUE NOT NULL,
    idempotency_key TEXT UNIQUE NOT NULL,
    hospital_id TEXT NOT NULL REFERENCES hospitals(id),
    patient_id TEXT NOT NULL REFERENCES users(id),
    doctor_id TEXT NOT NULL REFERENCES users(id),
    patient_name TEXT NOT NULL,
    verified_phone TEXT NOT NULL,
    verified_email TEXT NOT NULL,
    whatsapp_number TEXT,
    doctor_name TEXT NOT NULL,
    department TEXT NOT NULL,
    hospital_name TEXT NOT NULL,
    hospital_address TEXT NOT NULL,
    appointment_date TEXT NOT NULL,
    appointment_time TEXT NOT NULL,
    appointment_datetime_utc TEXT NOT NULL,
    timezone TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'rescheduled', 'cancelled', 'completed')),
    reminder_schedule_version INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments(appointment_date);
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id);
CREATE INDEX IF NOT EXISTS idx_appointments_doctor ON appointments(doctor_id);
CREATE INDEX IF NOT EXISTS idx_appointments_status ON appointments(status);

CREATE TABLE IF NOT EXISTS reminder_jobs (
    id TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
    schedule_version INTEGER NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('email', 'whatsapp', 'phone_call')),
    scheduled_at_utc TEXT,
    scheduled_local_display TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'scheduled', 'processing', 'accepted', 'sent', 'delivered', 'read',
        'completed', 'busy', 'no_answer', 'failed', 'skipped', 'cancelled',
        'configuration_required'
    )),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_retry_at_utc TEXT,
    idempotency_key TEXT UNIQUE NOT NULL,
    provider TEXT,
    provider_message_id TEXT,
    last_error TEXT,
    last_error_code TEXT,
    last_attempted_at_utc TEXT,
    locked_at_utc TEXT,
    completed_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reminder_jobs_due ON reminder_jobs(status, scheduled_at_utc, next_retry_at_utc);
CREATE INDEX IF NOT EXISTS idx_reminder_jobs_appt ON reminder_jobs(appointment_id);
CREATE INDEX IF NOT EXISTS idx_reminder_jobs_provider_msg ON reminder_jobs(provider_message_id);

CREATE TABLE IF NOT EXISTS delivery_events (
    id TEXT PRIMARY KEY,
    reminder_id TEXT NOT NULL REFERENCES reminder_jobs(id) ON DELETE CASCADE,
    appointment_id TEXT NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
    channel TEXT NOT NULL,
    event_type TEXT NOT NULL,
    provider_status TEXT,
    provider_message_id TEXT,
    metadata_json TEXT,
    occurred_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_delivery_events_reminder ON delivery_events(reminder_id);
CREATE INDEX IF NOT EXISTS idx_delivery_events_appt ON delivery_events(appointment_id);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    actor_user_id TEXT,
    actor_role TEXT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    details_json TEXT,
    ip_address TEXT,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rate_limits (
    key TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (key, window_start)
);

CREATE TABLE IF NOT EXISTS scheduler_heartbeats (
    worker_id TEXT PRIMARY KEY,
    last_tick_utc TEXT NOT NULL,
    processed_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL
);
"""


def make_job_idempotency_key(appointment_id: str, schedule_version: int, channel: str) -> str:
    raw = f"{appointment_id}:v{schedule_version}:{channel}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def open_connection(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(db_path: str, settings: Settings) -> None:
    conn = open_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        _ensure_default_hospital(conn, settings)
        if settings.seed_demo_data:
            _seed_demo_records(conn, settings)
        conn.commit()
    finally:
        conn.close()


def _ensure_default_hospital(conn: sqlite3.Connection, settings: Settings) -> None:
    now = datetime.now(timezone.utc).isoformat()
    exists = conn.execute("SELECT id FROM hospitals WHERE id = ?", ("hosp_meridian",)).fetchone()
    if exists:
        return
    conn.execute(
        """
        INSERT INTO hospitals (
            id, name, address, phone, timezone,
            email_reminder_time, whatsapp_reminder_time, call_reminder_time,
            min_lead_minutes, immediate_window_minutes, max_retry_attempts,
            max_call_retry_attempts, retention_days, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "hosp_meridian",
            settings.default_hospital_name,
            settings.default_hospital_address,
            "+918040001200",
            settings.default_timezone,
            settings.default_email_reminder_time,
            settings.default_whatsapp_reminder_time,
            settings.default_call_reminder_time,
            settings.min_lead_minutes,
            settings.immediate_window_minutes,
            settings.max_retry_attempts,
            settings.max_call_retry_attempts,
            settings.retention_days,
            now,
        ),
    )


def _seed_demo_records(conn: sqlite3.Connection, settings: Settings) -> None:
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()

    # Admin (idempotent: does not overwrite existing accounts)
    conn.execute(
        """
        INSERT OR IGNORE INTO users (id, hospital_id, role, name, email, phone, password_hash, created_at_utc)
        VALUES (?, 'hosp_meridian', 'admin', ?, ?, ?, ?, ?)
        """,
        (
            "usr_admin_1",
            "Hospital Operations Admin",
            settings.demo_admin_email,
            "+918040001201",
            hash_password(settings.demo_admin_password),
            now_iso,
        ),
    )

    # 6 Doctors matching SmartMeet AI departments
    doctors = [
        ("usr_doc_cardio", "Dr. Ananya Rao", "cardiology@meridianhealth.org", "+918040001301", "Cardiology"),
        ("usr_doc_neuro", "Dr. Vikram Deshmukh", "neurology@meridianhealth.org", "+918040001302", "Neurology"),
        ("usr_doc_peds", "Dr. Meera Nair", "pediatrics@meridianhealth.org", "+918040001303", "Pediatrics"),
        ("usr_doc_ortho", "Dr. Rohan Kulkarni", "orthopedics@meridianhealth.org", "+918040001304", "Orthopedics"),
        ("usr_doc_radio", "Dr. Priya Menon", "imaging@meridianhealth.org", "+918040001305", "Imaging & Radiology"),
        ("usr_doc_gen", "Dr. Arvind Iyer", "medicine@meridianhealth.org", "+918040001306", "General Medicine"),
    ]
    doc_hash = hash_password(settings.demo_doctor_password)
    for did, dname, demail, dphone, dept in doctors:
        conn.execute(
            """
            INSERT OR IGNORE INTO users (id, hospital_id, role, name, email, phone, department, password_hash, created_at_utc)
            VALUES (?, 'hosp_meridian', 'doctor', ?, ?, ?, ?, ?, ?)
            """,
            (did, dname, demail, dphone, dept, doc_hash, now_iso),
        )

    # Demo Patients with explicit consent preferences
    patients = [
        ("usr_pat_1", "Aarav Sharma", "aarav.sharma@example.org", "+919800001101", "+919800001101", 1, 1, 1),
        ("usr_pat_2", "Kavya Reddy", "kavya.reddy@example.org", "+919800001102", "+919800001102", 1, 1, 0),
        ("usr_pat_3", "Siddharth Patel", "siddharth.patel@example.org", "+919800001103", "+919800001103", 1, 0, 1),
    ]
    pat_hash = hash_password(settings.demo_patient_password)
    for pid, pname, pemail, pphone, pwa, em_en, wa_en, call_en in patients:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO users (id, hospital_id, role, name, email, phone, whatsapp_number, password_hash, created_at_utc)
            VALUES (?, 'hosp_meridian', 'patient', ?, ?, ?, ?, ?, ?)
            """,
            (pid, pname, pemail, pphone, pwa, pat_hash, now_iso),
        )
        if cur.rowcount == 1:
            conn.execute(
                """
                INSERT OR IGNORE INTO patient_preferences (
                    patient_id, email_enabled, whatsapp_enabled, phone_call_enabled,
                    email_consent_at_utc, whatsapp_consent_at_utc, phone_call_consent_at_utc,
                    whatsapp_number, opt_out_source, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'registration', ?)
                """,
                (
                    pid,
                    em_en,
                    wa_en,
                    call_en,
                    now_iso if em_en else None,
                    now_iso if wa_en else None,
                    now_iso if call_en else None,
                    pwa,
                    now_iso,
                ),
            )

    # Seed realistic upcoming appointments only if demo appointments don't already exist
    if conn.execute("SELECT COUNT(*) AS c FROM appointments WHERE id LIKE 'apt_demo_%'").fetchone()["c"] > 0:
        return

    tz = get_zoneinfo(settings.default_timezone)
    local_today = now_utc.astimezone(tz).date()
    sample_appts = [
        ("apt_demo_001", "SM-2026-1001", patients[0], doctors[0], local_today + timedelta(days=1), "10:30", "confirmed", "Follow-up ECG review"),
        ("apt_demo_002", "SM-2026-1002", patients[1], doctors[1], local_today + timedelta(days=1), "14:00", "confirmed", "Routine outpatient consultation"),
        ("apt_demo_003", "SM-2026-1003", patients[2], doctors[3], local_today + timedelta(days=2), "11:15", "confirmed", "Post-visit mobility check"),
        ("apt_demo_004", "SM-2026-1004", patients[0], doctors[4], local_today + timedelta(days=3), "16:00", "cancelled", "Cancelled by patient"),
    ]

    for aid, ref, pat, doc, d_obj, appt_time, status, notes in sample_appts:
        appt_date = d_obj.isoformat()
        appt_utc = appointment_local_to_utc(appt_date, appt_time, settings.default_timezone)
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO appointments (
                id, booking_ref, idempotency_key, hospital_id, patient_id, doctor_id,
                patient_name, verified_phone, verified_email, whatsapp_number,
                doctor_name, department, hospital_name, hospital_address,
                appointment_date, appointment_time, appointment_datetime_utc, timezone,
                status, reminder_schedule_version, notes, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, 'hosp_meridian', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                aid, ref, f"seed-{aid}", pat[0], doc[0], pat[1], pat[3], pat[2], pat[4],
                doc[1], doc[4], settings.default_hospital_name, settings.default_hospital_address,
                appt_date, appt_time, appt_utc.isoformat(), settings.default_timezone,
                status, notes, now_iso, now_iso,
            ),
        )
        if cur.rowcount != 1:
            continue

        planned = compute_appointment_day_schedule(
            appt_date=appt_date,
            appt_time=appt_time,
            tz_name=settings.default_timezone,
            email_time=settings.default_email_reminder_time,
            whatsapp_time=settings.default_whatsapp_reminder_time,
            call_time=settings.default_call_reminder_time,
            enabled_channels={
                "email": bool(pat[5]),
                "whatsapp": bool(pat[6]),
                "phone_call": bool(pat[7]),
            },
            now_utc=now_utc,
            min_lead_minutes=settings.min_lead_minutes,
            immediate_window_minutes=settings.immediate_window_minutes,
        )
        for p in planned:
            job_status = "cancelled" if status == "cancelled" and p.status == "scheduled" else p.status
            max_att = settings.max_call_retry_attempts if p.channel == "phone_call" else settings.max_retry_attempts
            jid = f"rem_{aid}_{p.channel}_v1"
            conn.execute(
                """
                INSERT OR IGNORE INTO reminder_jobs (
                    id, appointment_id, schedule_version, channel,
                    scheduled_at_utc, scheduled_local_display, status,
                    attempts, max_attempts, idempotency_key,
                    last_error, created_at_utc, updated_at_utc
                ) VALUES (?, ?, 1, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    jid, aid, p.channel,
                    p.scheduled_at_utc.isoformat() if p.scheduled_at_utc else None,
                    "Cancelled" if status == "cancelled" else p.scheduled_local_display,
                    job_status,
                    max_att,
                    make_job_idempotency_key(aid, 1, p.channel),
                    p.skip_reason if job_status == "skipped" else None,
                    now_iso, now_iso,
                ),
            )
