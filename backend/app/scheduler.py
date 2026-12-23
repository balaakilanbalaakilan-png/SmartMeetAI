"""Durable, idempotent SQLite-backed reminder job scheduler and worker."""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from .config import Settings
from .db import make_job_idempotency_key, open_connection
from .providers.base import ProviderResult, ReminderContext
from .providers.email_provider import send_email_reminder
from .providers.voice_provider import initiate_voice_call_reminder
from .providers.whatsapp_provider import send_whatsapp_reminder
from .security import mask_email, mask_phone
from .timezone_utils import (
    compute_appointment_day_schedule,
    format_local_date_long,
    format_local_time_12h,
)

logger = logging.getLogger("smartmeet.scheduler")

FINAL_JOB_STATUSES = {"delivered", "read", "completed", "cancelled", "skipped"}


def record_delivery_event(
    conn: sqlite3.Connection,
    *,
    reminder_id: str,
    appointment_id: str,
    channel: str,
    event_type: str,
    provider_status: str | None = None,
    provider_message_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO delivery_events (
            id, reminder_id, appointment_id, channel, event_type,
            provider_status, provider_message_id, metadata_json, occurred_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"evt_{secrets.token_hex(8)}",
            reminder_id,
            appointment_id,
            channel,
            event_type,
            provider_status,
            provider_message_id,
            json.dumps(metadata or {}),
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def schedule_reminders_for_appointment(
    conn: sqlite3.Connection,
    *,
    appointment_id: str,
    settings: Settings,
    now_utc: datetime | None = None,
) -> list[dict]:
    """Create idempotent reminder_jobs for an appointment's current schedule_version."""
    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    if appt is None or appt["status"] != "confirmed":
        return []

    hosp = conn.execute("SELECT * FROM hospitals WHERE id = ?", (appt["hospital_id"],)).fetchone()
    prefs = conn.execute(
        "SELECT * FROM patient_preferences WHERE patient_id = ?", (appt["patient_id"],)
    ).fetchone()

    # Never assume providing contact details implies WhatsApp or voice consent!
    enabled_channels = {
        "email": bool(prefs and prefs["email_enabled"] and prefs["email_consent_at_utc"]),
        "whatsapp": bool(prefs and prefs["whatsapp_enabled"] and prefs["whatsapp_consent_at_utc"]),
        "phone_call": bool(prefs and prefs["phone_call_enabled"] and prefs["phone_call_consent_at_utc"]),
    }

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    planned = compute_appointment_day_schedule(
        appt_date=appt["appointment_date"],
        appt_time=appt["appointment_time"],
        tz_name=appt["timezone"],
        email_time=hosp["email_reminder_time"],
        whatsapp_time=hosp["whatsapp_reminder_time"],
        call_time=hosp["call_reminder_time"],
        enabled_channels=enabled_channels,
        now_utc=now,
        min_lead_minutes=hosp["min_lead_minutes"],
        immediate_window_minutes=hosp["immediate_window_minutes"],
    )

    version = appt["reminder_schedule_version"]
    created: list[dict] = []
    now_iso = now.isoformat()

    for p in planned:
        idem_key = make_job_idempotency_key(appointment_id, version, p.channel)
        existing = conn.execute(
            "SELECT * FROM reminder_jobs WHERE idempotency_key = ?", (idem_key,)
        ).fetchone()
        if existing:
            created.append(dict(existing))
            continue

        jid = f"rem_{secrets.token_hex(8)}"
        max_attempts = (
            hosp["max_call_retry_attempts"]
            if p.channel == "phone_call"
            else hosp["max_retry_attempts"]
        )
        conn.execute(
            """
            INSERT INTO reminder_jobs (
                id, appointment_id, schedule_version, channel,
                scheduled_at_utc, scheduled_local_display, status,
                attempts, max_attempts, idempotency_key,
                last_error, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
            """,
            (
                jid,
                appointment_id,
                version,
                p.channel,
                p.scheduled_at_utc.isoformat() if p.scheduled_at_utc else None,
                p.scheduled_local_display,
                p.status,
                max_attempts,
                idem_key,
                p.skip_reason if p.status == "skipped" else None,
                now_iso,
                now_iso,
            ),
        )
        record_delivery_event(
            conn,
            reminder_id=jid,
            appointment_id=appointment_id,
            channel=p.channel,
            event_type="job_scheduled" if p.status == "scheduled" else "job_skipped",
            provider_status=p.status,
            metadata={"reason": p.skip_reason} if p.skip_reason else {"scheduled_local": p.scheduled_local_display},
        )
        row = conn.execute("SELECT * FROM reminder_jobs WHERE id = ?", (jid,)).fetchone()
        created.append(dict(row))

    return created


def cancel_pending_reminders(
    conn: sqlite3.Connection,
    *,
    appointment_id: str,
    reason: str,
    below_version: int | None = None,
) -> int:
    """Cancel all pending/scheduled/retryable reminders for an appointment."""
    now_iso = datetime.now(timezone.utc).isoformat()
    if below_version is not None:
        rows = conn.execute(
            """
            SELECT id, channel FROM reminder_jobs
            WHERE appointment_id = ? AND schedule_version < ?
              AND status IN ('scheduled', 'failed', 'configuration_required', 'busy', 'no_answer')
            """,
            (appointment_id, below_version),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, channel FROM reminder_jobs
            WHERE appointment_id = ?
              AND status IN ('scheduled', 'failed', 'configuration_required', 'busy', 'no_answer')
            """,
            (appointment_id,),
        ).fetchall()

    for r in rows:
        conn.execute(
            """
            UPDATE reminder_jobs
            SET status = 'cancelled', next_retry_at_utc = NULL, locked_at_utc = NULL,
                last_error = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (reason, now_iso, r["id"]),
        )
        record_delivery_event(
            conn,
            reminder_id=r["id"],
            appointment_id=appointment_id,
            channel=r["channel"],
            event_type="job_cancelled",
            provider_status="cancelled",
            metadata={"reason": reason},
        )
    return len(rows)


def compute_next_retry_utc(
    attempts: int,
    *,
    base_seconds: int,
    max_seconds: int,
    now_utc: datetime,
    appt_start_utc: datetime,
) -> datetime | None:
    """Bounded exponential backoff that never retries after appointment start."""
    delay = min(base_seconds * (2 ** max(0, attempts - 1)), max_seconds)
    candidate = now_utc + timedelta(seconds=delay)
    if candidate >= appt_start_utc - timedelta(minutes=2):
        return None
    return candidate


def _recover_stale_locks(conn: sqlite3.Connection, settings: Settings, now_utc: datetime) -> int:
    cutoff = (now_utc - timedelta(seconds=settings.lock_timeout_seconds)).isoformat()
    now_iso = now_utc.isoformat()
    cur = conn.execute(
        """
        UPDATE reminder_jobs
        SET status = 'failed', next_retry_at_utc = ?, locked_at_utc = NULL,
            last_error = 'Recovered stale worker lock after interruption', updated_at_utc = ?
        WHERE status = 'processing' AND locked_at_utc < ?
        """,
        (now_iso, now_iso, cutoff),
    )
    return cur.rowcount


def claim_due_jobs(
    conn: sqlite3.Connection,
    settings: Settings,
    now_utc: datetime,
    limit: int = 25,
) -> list[str]:
    """Atomically claim due scheduled or retry-eligible jobs to guarantee idempotency."""
    now_iso = now_utc.isoformat()
    _recover_stale_locks(conn, settings, now_utc)
    rows = conn.execute(
        """
        SELECT id FROM reminder_jobs
        WHERE (
            (status = 'scheduled' AND scheduled_at_utc IS NOT NULL AND scheduled_at_utc <= ?)
            OR (status IN ('failed', 'busy', 'no_answer') AND next_retry_at_utc IS NOT NULL AND next_retry_at_utc <= ? AND attempts < max_attempts)
        )
        ORDER BY COALESCE(next_retry_at_utc, scheduled_at_utc) ASC
        LIMIT ?
        """,
        (now_iso, now_iso, limit),
    ).fetchall()

    claimed: list[str] = []
    for r in rows:
        cur = conn.execute(
            """
            UPDATE reminder_jobs
            SET status = 'processing', locked_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
              AND status IN ('scheduled', 'failed', 'busy', 'no_answer')
            """,
            (now_iso, now_iso, r["id"]),
        )
        if cur.rowcount == 1:
            claimed.append(r["id"])
    return claimed


def _dispatch_provider(settings: Settings, channel: str, ctx: ReminderContext) -> ProviderResult:
    if channel == "email":
        return send_email_reminder(settings, ctx)
    if channel == "whatsapp":
        return send_whatsapp_reminder(settings, ctx)
    if channel == "phone_call":
        return initiate_voice_call_reminder(settings, ctx)
    return ProviderResult(
        ok=False,
        status="failed",
        provider="unknown",
        transient=False,
        error=f"Unsupported reminder channel: {channel}",
        error_code="unsupported_channel",
    )


def execute_reminder_job(
    conn: sqlite3.Connection,
    settings: Settings,
    job_id: str,
    *,
    now_utc: datetime | None = None,
    force_manual: bool = False,
) -> dict:
    """Re-verify appointment & consent immediately before sending via real provider."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_iso = now.isoformat()

    job = conn.execute("SELECT * FROM reminder_jobs WHERE id = ?", (job_id,)).fetchone()
    if job is None:
        return {"id": job_id, "status": "not_found"}

    appt = conn.execute("SELECT * FROM appointments WHERE id = ?", (job["appointment_id"],)).fetchone()
    if appt is None:
        conn.execute(
            "UPDATE reminder_jobs SET status='cancelled', locked_at_utc=NULL, last_error='appointment_deleted', updated_at_utc=? WHERE id=?",
            (now_iso, job_id),
        )
        return {"id": job_id, "status": "cancelled", "reason": "appointment_deleted"}

    # Guard 1: Appointment must still be confirmed
    if appt["status"] != "confirmed":
        reason = f"appointment_{appt['status']}"
        conn.execute(
            "UPDATE reminder_jobs SET status='cancelled', next_retry_at_utc=NULL, locked_at_utc=NULL, last_error=?, updated_at_utc=? WHERE id=?",
            (reason, now_iso, job_id),
        )
        record_delivery_event(
            conn,
            reminder_id=job_id,
            appointment_id=appt["id"],
            channel=job["channel"],
            event_type="send_aborted",
            provider_status="cancelled",
            metadata={"reason": reason},
        )
        return {"id": job_id, "status": "cancelled", "reason": reason}

    # Guard 2: Stale schedule version (appointment rescheduled concurrently)
    if job["schedule_version"] != appt["reminder_schedule_version"]:
        conn.execute(
            "UPDATE reminder_jobs SET status='cancelled', next_retry_at_utc=NULL, locked_at_utc=NULL, last_error='stale_schedule_version', updated_at_utc=? WHERE id=?",
            (now_iso, job_id),
        )
        return {"id": job_id, "status": "cancelled", "reason": "stale_schedule_version"}

    # Guard 3: Never send after appointment start
    appt_start_utc = datetime.fromisoformat(appt["appointment_datetime_utc"])
    if appt_start_utc.tzinfo is None:
        appt_start_utc = appt_start_utc.replace(tzinfo=timezone.utc)
    if now >= appt_start_utc:
        conn.execute(
            "UPDATE reminder_jobs SET status='skipped', next_retry_at_utc=NULL, locked_at_utc=NULL, last_error='appointment_already_started', updated_at_utc=? WHERE id=?",
            (now_iso, job_id),
        )
        record_delivery_event(
            conn,
            reminder_id=job_id,
            appointment_id=appt["id"],
            channel=job["channel"],
            event_type="send_skipped",
            provider_status="skipped",
            metadata={"reason": "appointment_already_started"},
        )
        return {"id": job_id, "status": "skipped", "reason": "appointment_already_started"}

    # Guard 4: Re-verify patient consent / preference immediately before sending
    prefs = conn.execute(
        "SELECT * FROM patient_preferences WHERE patient_id = ?", (appt["patient_id"],)
    ).fetchone()
    channel = job["channel"]
    col_enabled = f"{channel}_enabled"
    col_consent = f"{channel}_consent_at_utc"
    has_consent = bool(prefs and prefs[col_enabled] and prefs[col_consent])
    if not has_consent and not force_manual:
        conn.execute(
            "UPDATE reminder_jobs SET status='skipped', next_retry_at_utc=NULL, locked_at_utc=NULL, last_error='channel_disabled_or_no_consent', updated_at_utc=? WHERE id=?",
            (now_iso, job_id),
        )
        record_delivery_event(
            conn,
            reminder_id=job_id,
            appointment_id=appt["id"],
            channel=channel,
            event_type="send_skipped",
            provider_status="skipped",
            metadata={"reason": "channel_disabled_or_no_consent"},
        )
        return {"id": job_id, "status": "skipped", "reason": "channel_disabled_or_no_consent"}

    if not has_consent and force_manual:
        conn.execute(
            "UPDATE reminder_jobs SET status='skipped', locked_at_utc=NULL, last_error='patient_opted_out', updated_at_utc=? WHERE id=?",
            (now_iso, job_id),
        )
        return {"id": job_id, "status": "skipped", "reason": "patient_opted_out"}

    # Callback URL for Twilio status events
    cb_url = None
    if channel == "phone_call" and settings.public_api_url.startswith("https://"):
        cb_url = f"{settings.public_api_url}/api/webhooks/twilio/voice"
    elif channel == "whatsapp" and settings.whatsapp_provider == "twilio" and settings.public_api_url.startswith("https://"):
        cb_url = f"{settings.public_api_url}/api/webhooks/twilio/whatsapp"

    wa_number = (
        (prefs["whatsapp_number"] if prefs and prefs["whatsapp_number"] else None)
        or appt["whatsapp_number"]
        or appt["verified_phone"]
    )
    ctx = ReminderContext(
        appointment_id=appt["id"],
        booking_ref=appt["booking_ref"],
        reminder_id=job_id,
        patient_name=appt["patient_name"],
        patient_email=appt["verified_email"],
        patient_phone=appt["verified_phone"],
        whatsapp_number=wa_number,
        doctor_name=appt["doctor_name"],
        department=appt["department"],
        hospital_name=appt["hospital_name"],
        hospital_address=appt["hospital_address"],
        appointment_date=appt["appointment_date"],
        appointment_date_long=format_local_date_long(appt["appointment_date"], appt["timezone"]),
        appointment_time_12h=format_local_time_12h(appt["appointment_time"]),
        timezone_name=appt["timezone"],
        manage_url=f"{settings.public_app_url}/?portal=patient&booking={appt['booking_ref']}",
        status_callback_url=cb_url,
    )

    attempts = job["attempts"] + 1
    result = _dispatch_provider(settings, channel, ctx)

    # PII-masked target for logs
    target_masked = mask_email(ctx.patient_email) if channel == "email" else mask_phone(
        ctx.whatsapp_number if channel == "whatsapp" else ctx.patient_phone
    )
    logger.info(
        "reminder_dispatch job=%s channel=%s provider=%s target=%s ok=%s status=%s",
        job_id, channel, result.provider, target_masked, result.ok, result.status,
    )

    if result.ok:
        conn.execute(
            """
            UPDATE reminder_jobs
            SET status = ?, provider = ?, provider_message_id = ?, attempts = ?,
                last_attempted_at_utc = ?, next_retry_at_utc = NULL, locked_at_utc = NULL,
                last_error = NULL, last_error_code = NULL, updated_at_utc = ?
            WHERE id = ?
            """,
            (result.status, result.provider, result.provider_message_id, attempts, now_iso, now_iso, job_id),
        )
        record_delivery_event(
            conn,
            reminder_id=job_id,
            appointment_id=appt["id"],
            channel=channel,
            event_type="provider_accepted",
            provider_status=result.status,
            provider_message_id=result.provider_message_id,
            metadata={"provider": result.provider, "target": target_masked},
        )
        return {"id": job_id, "status": result.status, "provider_message_id": result.provider_message_id}

    # Unconfigured provider -> clear setup-required state, do not retry loop!
    if result.status == "configuration_required":
        conn.execute(
            """
            UPDATE reminder_jobs
            SET status = 'configuration_required', provider = ?, attempts = ?,
                last_attempted_at_utc = ?, next_retry_at_utc = NULL, locked_at_utc = NULL,
                last_error = ?, last_error_code = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (result.provider, attempts, now_iso, result.error, result.error_code, now_iso, job_id),
        )
        record_delivery_event(
            conn,
            reminder_id=job_id,
            appointment_id=appt["id"],
            channel=channel,
            event_type="configuration_required",
            provider_status="configuration_required",
            metadata={"provider": result.provider, "error": result.error},
        )
        return {"id": job_id, "status": "configuration_required", "error": result.error}

    # Transient failure -> bounded exponential backoff; permanent failure -> stop immediately
    next_retry_iso = None
    if result.transient and attempts < job["max_attempts"]:
        nxt = compute_next_retry_utc(
            attempts,
            base_seconds=settings.retry_base_seconds,
            max_seconds=settings.retry_max_seconds,
            now_utc=now,
            appt_start_utc=appt_start_utc,
        )
        next_retry_iso = nxt.isoformat() if nxt else None

    conn.execute(
        """
        UPDATE reminder_jobs
        SET status = 'failed', provider = ?, attempts = ?,
            last_attempted_at_utc = ?, next_retry_at_utc = ?, locked_at_utc = NULL,
            last_error = ?, last_error_code = ?, updated_at_utc = ?
        WHERE id = ?
        """,
        (result.provider, attempts, now_iso, next_retry_iso, result.error, result.error_code, now_iso, job_id),
    )
    record_delivery_event(
        conn,
        reminder_id=job_id,
        appointment_id=appt["id"],
        channel=channel,
        event_type="provider_failed",
        provider_status="failed",
        metadata={
            "provider": result.provider,
            "transient": result.transient,
            "error_code": result.error_code,
            "next_retry_at_utc": next_retry_iso,
        },
    )
    return {
        "id": job_id,
        "status": "failed",
        "transient": result.transient,
        "next_retry_at_utc": next_retry_iso,
        "error": result.error,
    }


def process_due_reminders(
    db_path: str,
    settings: Settings,
    *,
    now_utc: datetime | None = None,
    worker_id: str = "primary-scheduler",
    limit: int = 25,
) -> list[dict]:
    """Run one scheduler tick safely inside SQLite transactions."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    conn = open_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        claimed_ids = claim_due_jobs(conn, settings, now, limit=limit)
        conn.commit()

        results: list[dict] = []
        for jid in claimed_ids:
            conn.execute("BEGIN IMMEDIATE")
            res = execute_reminder_job(conn, settings, jid, now_utc=now)
            conn.commit()
            results.append(res)

        conn.execute(
            """
            INSERT INTO scheduler_heartbeats (worker_id, last_tick_utc, processed_count, status)
            VALUES (?, ?, ?, 'healthy')
            ON CONFLICT(worker_id) DO UPDATE SET
                last_tick_utc = excluded.last_tick_utc,
                processed_count = scheduler_heartbeats.processed_count + excluded.processed_count,
                status = 'healthy'
            """,
            (worker_id, now.isoformat(), len(results)),
        )
        conn.commit()
        return results
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def cleanup_old_records(db_path: str, retention_days: int) -> dict[str, int]:
    """Apply retention policy to expired sessions, old delivery events, and completed jobs."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    conn = open_connection(db_path)
    try:
        c_sess = conn.execute("DELETE FROM sessions WHERE expires_at_utc < ?", (datetime.now(timezone.utc).isoformat(),)).rowcount
        c_ev = conn.execute("DELETE FROM delivery_events WHERE occurred_at_utc < ?", (cutoff,)).rowcount
        c_jobs = conn.execute(
            """
            DELETE FROM reminder_jobs
            WHERE status IN ('delivered', 'read', 'completed', 'cancelled', 'skipped')
              AND updated_at_utc < ?
            """,
            (cutoff,),
        ).rowcount
        conn.commit()
        return {"sessions_deleted": c_sess, "events_deleted": c_ev, "jobs_deleted": c_jobs}
    finally:
        conn.close()


class BackgroundScheduler:
    """Thread-based periodic runner for the durable SQLite reminder queue.

    Fork-safe design:
    - Uses `os.register_at_fork(after_in_child=...)` so child processes forked by
      Gunicorn (including `--preload`) never inherit a dead thread, stale lock handle,
      or locked C-level mutexes inside `sqlite3`.
    - Uses a non-blocking POSIX file lock beside the SQLite database so only one
      worker process executes the embedded scheduler loop.
    """

    def __init__(self, db_path: str, settings: Settings):
        self.db_path = db_path
        self.settings = settings
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._lock_file = None
        self._creator_pid = os.getpid()
        self._checked_leader = False
        if hasattr(os, "register_at_fork"):
            try:
                os.register_at_fork(after_in_child=self._reset_after_fork)
            except Exception:
                pass

    def _reset_after_fork(self) -> None:
        self._stop = threading.Event()
        self._thread = None
        self._start_lock = threading.Lock()
        if self._lock_file is not None:
            try:
                self._lock_file.close()
            except OSError:
                pass
            self._lock_file = None
        self._creator_pid = os.getpid()
        self._checked_leader = False

    def _try_acquire_leader_lock(self) -> bool:
        if self.db_path == ":memory:":
            return True
        try:
            import fcntl
        except ImportError:
            return True
        lock_path = f"{self.db_path}.scheduler.lock"
        try:
            fh = open(lock_path, "a+")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_file = fh
            return True
        except BlockingIOError:
            logger.info("scheduler_leader_lock_held_by_another_worker pid=%d path=%s", os.getpid(), lock_path)
            return False
        except OSError as exc:
            logger.warning("scheduler_lock_unavailable err=%s", type(exc).__name__)
            return True

    def ensure_started(self) -> None:
        """Idempotently start the scheduler thread inside the live worker process."""
        if self._thread and self._thread.is_alive():
            return
        if self._checked_leader and self._creator_pid == os.getpid():
            return
        with self._start_lock:
            if self._thread and self._thread.is_alive():
                return
            if self._checked_leader and self._creator_pid == os.getpid():
                return
            self._creator_pid = os.getpid()
            self._checked_leader = True
            if not self._try_acquire_leader_lock():
                return
            self._thread = threading.Thread(target=self._loop, name="smartmeet-scheduler", daemon=True)
            self._thread.start()
            logger.info("scheduler_started pid=%d interval=%ds", os.getpid(), max(5, self.settings.scheduler_interval_seconds))

    def start(self) -> None:
        self.ensure_started()

    def stop(self) -> None:
        self._stop.set()
        if self._lock_file is not None:
            try:
                self._lock_file.close()
            except OSError:
                pass
            self._lock_file = None
        self._checked_leader = False

    def _loop(self) -> None:
        interval = max(5, self.settings.scheduler_interval_seconds)
        ticks = 0
        while not self._stop.is_set():
            try:
                process_due_reminders(self.db_path, self.settings)
                ticks += 1
                # Run retention cleanup roughly once per hour
                if ticks % max(1, 3600 // interval) == 0:
                    cleanup_old_records(self.db_path, self.settings.retention_days)
            except Exception as exc:
                logger.exception("scheduler_tick_error err=%s", type(exc).__name__)
            self._stop.wait(interval)
