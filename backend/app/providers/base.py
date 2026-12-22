"""Shared types for real external notification providers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReminderContext:
    appointment_id: str
    booking_ref: str
    reminder_id: str
    patient_name: str
    patient_email: str
    patient_phone: str
    whatsapp_number: str
    doctor_name: str
    department: str
    hospital_name: str
    hospital_address: str
    appointment_date: str
    appointment_date_long: str
    appointment_time_12h: str
    timezone_name: str
    manage_url: str
    status_callback_url: str | None = None


@dataclass(frozen=True)
class ProviderResult:
    ok: bool
    status: str  # accepted | sent | configuration_required | failed
    provider: str
    provider_message_id: str | None = None
    transient: bool = False
    error: str | None = None
    error_code: str | None = None
