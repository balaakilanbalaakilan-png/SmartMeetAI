"""DST-safe timezone conversion and appointment-day reminder schedule calculator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def get_zoneinfo(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Invalid IANA timezone: {tz_name!r}") from exc


def _resolve_local_datetime(d: date, t: time, tz: ZoneInfo) -> datetime:
    """Construct a timezone-aware local datetime safely handling DST gaps/folds.

    For spring-forward nonexistent wall times (e.g., 02:30 on DST jump day),
    advances by 1 hour to the next valid local instant so the reminder still fires
    on the correct local day rather than shifting unpredictably.
    For fall-back ambiguous times, picks the first occurrence (fold=0).
    """
    naive = datetime.combine(d, t)
    aware = naive.replace(tzinfo=tz, fold=0)
    # Round-trip through UTC to detect spring-forward gap
    roundtrip = aware.astimezone(timezone.utc).astimezone(tz)
    if roundtrip.replace(tzinfo=None) != naive:
        # Advance to the first valid instant after the gap
        probe = aware + timedelta(minutes=60)
        return probe.astimezone(timezone.utc).astimezone(tz)
    return aware


def parse_hhmm(hhmm: str) -> time:
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time format (expected HH:MM): {hhmm!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time out of range: {hhmm!r}")
    return time(hour=hour, minute=minute)


def appointment_local_to_utc(appt_date: str, appt_time: str, tz_name: str) -> datetime:
    """Convert local hospital appointment date (YYYY-MM-DD) & time (HH:MM) to UTC datetime."""
    tz = get_zoneinfo(tz_name)
    d = date.fromisoformat(appt_date)
    t = parse_hhmm(appt_time)
    local_dt = _resolve_local_datetime(d, t, tz)
    return local_dt.astimezone(timezone.utc)


def format_local_display(utc_iso: str, tz_name: str) -> str:
    """Format a UTC ISO timestamp in the configured hospital local timezone."""
    tz = get_zoneinfo(tz_name)
    dt = datetime.fromisoformat(utc_iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(tz)
    return local_dt.strftime("%Y-%m-%d %H:%M %Z")


def format_local_date_long(appt_date: str, tz_name: str) -> str:
    tz = get_zoneinfo(tz_name)
    d = date.fromisoformat(appt_date)
    local_dt = _resolve_local_datetime(d, time(12, 0), tz)
    return local_dt.strftime("%A, %B %d, %Y")


def format_local_time_12h(appt_time: str) -> str:
    t = parse_hhmm(appt_time)
    dummy = datetime(2026, 1, 1, t.hour, t.minute)
    return dummy.strftime("%I:%M %p").lstrip("0")


@dataclass(frozen=True)
class PlannedReminder:
    channel: str
    scheduled_at_utc: datetime | None
    scheduled_local_display: str
    status: str  # 'scheduled' | 'skipped'
    skip_reason: str | None = None


def compute_appointment_day_schedule(
    *,
    appt_date: str,
    appt_time: str,
    tz_name: str,
    email_time: str,
    whatsapp_time: str,
    call_time: str,
    enabled_channels: dict[str, bool],
    now_utc: datetime | None = None,
    min_lead_minutes: int = 15,
    immediate_window_minutes: int = 60,
) -> list[PlannedReminder]:
    """Compute DST-safe reminder trigger times for email, WhatsApp, and phone call.

    Rules:
    1. Default appointment-day times: email (08:00), whatsapp (08:05), phone_call (08:10)
       in the hospital's configured timezone.
    2. Disabled / unconsented channels are recorded as `skipped` (`channel_disabled`).
    3. Never schedule a reminder at or after the appointment start time.
    4. If the default reminder time has already passed (late booking) or falls too close
       to the appointment start:
       - If now >= appointment start: skip (`appointment_already_started`).
       - If appointment start - now > min_lead_minutes: schedule staggered fallback slots
         before start (target: start - min(60, remaining/2) minutes, respecting min_lead).
       - If 0 < (appointment start - now) <= immediate_window_minutes and past fallback:
         schedule immediately (`now_utc`) when still strictly before start time.
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tz = get_zoneinfo(tz_name)
    d = date.fromisoformat(appt_date)
    appt_utc = appointment_local_to_utc(appt_date, appt_time, tz_name)

    channel_specs = [
        ("email", email_time, 0),
        ("whatsapp", whatsapp_time, 2),
        ("phone_call", call_time, 4),
    ]

    results: list[PlannedReminder] = []
    latest_allowed = appt_utc - timedelta(minutes=max(1, min_lead_minutes))
    seconds_until_appt = (appt_utc - now).total_seconds()

    for channel, hhmm, fallback_offset_min in channel_specs:
        if not enabled_channels.get(channel, False):
            results.append(
                PlannedReminder(
                    channel=channel,
                    scheduled_at_utc=None,
                    scheduled_local_display="Skipped (disabled/no consent)",
                    status="skipped",
                    skip_reason="channel_disabled_or_no_consent",
                )
            )
            continue

        if seconds_until_appt <= 0:
            results.append(
                PlannedReminder(
                    channel=channel,
                    scheduled_at_utc=None,
                    scheduled_local_display="Skipped (appointment started/past)",
                    status="skipped",
                    skip_reason="appointment_already_started",
                )
            )
            continue

        default_local = _resolve_local_datetime(d, parse_hhmm(hhmm), tz)
        default_utc = default_local.astimezone(timezone.utc)

        # Case A: Standard schedule fits strictly before appointment (with lead buffer) and in the future
        if now <= default_utc <= latest_allowed:
            target_utc = default_utc
        # Case B: Default slot already passed, OR appointment is early morning before 08:00
        elif default_utc > latest_allowed and now <= latest_allowed:
            # Early morning appointment (e.g., 07:30 AM): remind the evening before or lead-time before
            pre_appt = latest_allowed - timedelta(minutes=max(0, 10 - fallback_offset_min))
            if pre_appt >= now:
                target_utc = pre_appt
            else:
                target_utc = latest_allowed
        elif now <= latest_allowed:
            # Late booking on appointment day after default slot, with > min_lead_minutes left
            remaining = appt_utc - now
            lead = timedelta(minutes=max(1, min_lead_minutes))
            if remaining <= timedelta(minutes=immediate_window_minutes):
                # Inside immediate window: send right away (or +small offset to preserve channel order)
                target_utc = min(now + timedelta(minutes=fallback_offset_min // 2), latest_allowed)
            else:
                # Schedule partway before appointment with small stagger
                half_before = appt_utc - timedelta(seconds=remaining.total_seconds() * 0.5)
                target_utc = min(
                    max(now + timedelta(minutes=1), half_before + timedelta(minutes=fallback_offset_min)),
                    latest_allowed,
                )
            if target_utc < now:
                target_utc = now
        elif seconds_until_appt <= immediate_window_minutes * 60:
            # Less than min_lead_minutes left, still before appointment start:
            # send immediately ONLY if at least 2 minutes remain to avoid post-start race
            if seconds_until_appt >= 120:
                target_utc = now
            else:
                results.append(
                    PlannedReminder(
                        channel=channel,
                        scheduled_at_utc=None,
                        scheduled_local_display="Skipped (too close to start time)",
                        status="skipped",
                        skip_reason="too_close_to_appointment_start",
                    )
                )
                continue
        else:
            results.append(
                PlannedReminder(
                    channel=channel,
                    scheduled_at_utc=None,
                    scheduled_local_display="Skipped (insufficient lead time)",
                    status="skipped",
                    skip_reason="insufficient_lead_time",
                )
            )
            continue

        # Final hard safety invariant: NEVER schedule at or after appointment start
        if target_utc >= appt_utc:
            results.append(
                PlannedReminder(
                    channel=channel,
                    scheduled_at_utc=None,
                    scheduled_local_display="Skipped (after start safety guard)",
                    status="skipped",
                    skip_reason="safety_guard_after_start",
                )
            )
            continue

        local_display = target_utc.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")
        results.append(
            PlannedReminder(
                channel=channel,
                scheduled_at_utc=target_utc,
                scheduled_local_display=local_display,
                status="scheduled",
            )
        )

    return results
