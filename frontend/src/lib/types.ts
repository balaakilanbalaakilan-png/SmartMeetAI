export type UserRole = 'admin' | 'doctor' | 'patient';

export interface User {
  id: string;
  role: UserRole;
  name: string;
  email: string;
  phone: string;
  whatsapp_number?: string | null;
  department?: string | null;
  hospital_id: string;
}

export interface Doctor {
  id: string;
  name: string;
  department: string;
  hospital_id: string;
}

export interface HospitalSettings {
  id: string;
  name: string;
  address: string;
  phone: string;
  timezone: string;
  email_reminder_time: string;
  whatsapp_reminder_time: string;
  call_reminder_time: string;
  min_lead_minutes: number;
  immediate_window_minutes: number;
  max_retry_attempts?: number;
  max_call_retry_attempts?: number;
  retention_days?: number;
  updated_at_utc?: string;
}

export type ReminderChannel = 'email' | 'whatsapp' | 'phone_call';

export interface ReminderJob {
  id: string;
  channel: ReminderChannel;
  schedule_version?: number;
  scheduled_at_utc: string | null;
  scheduled_local_display: string;
  status: string;
  attempts: number;
  max_attempts: number;
  next_retry_at_utc: string | null;
  provider: string | null;
  provider_message_id: string | null;
  last_error: string | null;
  last_error_code: string | null;
  last_attempted_at_utc: string | null;
  completed_at_utc: string | null;
  updated_at_utc: string;
}

export interface Appointment {
  id: string;
  booking_ref: string;
  patient_id: string;
  doctor_id: string;
  patient_name: string;
  verified_phone?: string;
  verified_email?: string;
  whatsapp_number?: string;
  doctor_name: string;
  department: string;
  hospital_name: string;
  hospital_address: string;
  appointment_date: string;
  appointment_time: string;
  appointment_datetime_utc: string;
  timezone: string;
  status: 'confirmed' | 'rescheduled' | 'cancelled' | 'completed';
  reminder_schedule_version: number;
  notes?: string;
  reminders: ReminderJob[];
}

export interface PatientPreferences {
  patient_id: string;
  email_enabled: boolean;
  whatsapp_enabled: boolean;
  phone_call_enabled: boolean;
  email_consent_at_utc: string | null;
  whatsapp_consent_at_utc: string | null;
  phone_call_consent_at_utc: string | null;
  whatsapp_number: string;
  opt_out_source?: string;
  updated_at_utc?: string;
}

export interface AdminReminderRow {
  id: string;
  booking_ref: string;
  patient_name: string;
  doctor_name: string;
  department: string;
  appointment_date: string;
  appointment_time: string;
  appointment_datetime_utc: string;
  timezone: string;
  appointment_status: string;
  reminder_schedule_version: number;
  channels: Partial<Record<ReminderChannel, ReminderJob>>;
  last_attempted_at_utc: string | null;
  next_retry_at_utc: string | null;
  error_summary: string | null;
}

export interface ProviderReadiness {
  provider: string;
  configured: boolean;
  missing_env: string[];
  sender_hint?: string;
  template_name?: string;
  voice_name?: string;
  webhook_verification_configured: boolean;
}

export interface DeliveryEvent {
  id: string;
  reminder_id: string;
  appointment_id: string;
  channel: string;
  event_type: string;
  provider_status: string | null;
  provider_message_id: string | null;
  metadata_json: string | null;
  occurred_at_utc: string;
}

export interface AuditLog {
  id: string;
  actor_user_id: string | null;
  actor_role: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  details_json: string | null;
  created_at_utc: string;
}
