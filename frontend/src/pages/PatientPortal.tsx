import React, { useEffect, useState } from 'react';
import {
  Bell,
  CalendarPlus,
  CalendarClock,
  CheckCircle2,
  Mail,
  MessageCircle,
  PhoneCall,
  RefreshCw,
  X,
} from 'lucide-react';
import { apiFetch } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { Appointment, Doctor, HospitalSettings, PatientPreferences, User } from '../lib/types';

interface PatientPortalProps {
  user: User;
  hospital: HospitalSettings | null;
}

function makeIdempotencyKey(): string {
  return `bk_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

function defaultTomorrowDate(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return d.toISOString().slice(0, 10);
}

export function PatientPortal({ user, hospital }: PatientPortalProps) {
  const [tab, setTab] = useState<'appointments' | 'book' | 'preferences'>('appointments');
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [prefs, setPrefs] = useState<PatientPreferences | null>(null);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'error'; text: string } | null>(null);

  // Booking form state (idempotency key prevents duplicate appointments on double click)
  const [idemKey, setIdemKey] = useState<string>(makeIdempotencyKey);
  const [doctorId, setDoctorId] = useState('');
  const [apptDate, setApptDate] = useState(defaultTomorrowDate);
  const [apptTime, setApptTime] = useState('10:30');
  const [timezone, setTimezone] = useState(hospital?.timezone || 'Asia/Kolkata');
  const [notes, setNotes] = useState('');
  const [bookingBusy, setBookingBusy] = useState(false);

  // Reschedule modal
  const [rescheduleTarget, setRescheduleTarget] = useState<Appointment | null>(null);
  const [newDate, setNewDate] = useState('');
  const [newTime, setNewTime] = useState('');

  const loadAll = async () => {
    setLoading(true);
    try {
      const [apptsRes, docsRes, prefsRes] = await Promise.all([
        apiFetch<{ appointments: Appointment[] }>('/api/appointments'),
        apiFetch<{ doctors: Doctor[] }>('/api/doctors'),
        apiFetch<{ preferences: PatientPreferences }>('/api/patient/preferences'),
      ]);
      setAppointments(apptsRes.appointments);
      setDoctors(docsRes.doctors);
      if (!doctorId && docsRes.doctors.length > 0) {
        setDoctorId(docsRes.doctors[0].id);
      }
      setPrefs(prefsRes.preferences);
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Failed to load portal data.' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleBook = async (e: React.FormEvent) => {
    e.preventDefault();
    setBookingBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch<{ appointment: Appointment; deduplicated: boolean }>('/api/appointments', {
        method: 'POST',
        body: JSON.stringify({
          idempotency_key: idemKey,
          doctor_id: doctorId,
          appointment_date: apptDate,
          appointment_time: apptTime,
          timezone,
          notes,
        }),
      });
      setIdemKey(makeIdempotencyKey());
      setNotes('');
      setFeedback({
        type: 'ok',
        text: `Appointment ${res.appointment.booking_ref} confirmed! Automated day-of reminders have been scheduled based on your consent preferences.`,
      });
      setTab('appointments');
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Booking failed.' });
    } finally {
      setBookingBusy(false);
    }
  };

  const handleCancel = async (appt: Appointment) => {
    if (!window.confirm(`Cancel appointment ${appt.booking_ref} with ${appt.doctor_name}? Pending reminders will be stopped immediately.`)) {
      return;
    }
    setFeedback(null);
    try {
      await apiFetch(`/api/appointments/${appt.id}/cancel`, {
        method: 'POST',
        body: JSON.stringify({ reason: 'cancelled_by_patient' }),
      });
      setFeedback({ type: 'ok', text: `Appointment ${appt.booking_ref} cancelled and pending reminders stopped.` });
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Unable to cancel.' });
    }
  };

  const submitReschedule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rescheduleTarget) return;
    setFeedback(null);
    try {
      await apiFetch(`/api/appointments/${rescheduleTarget.id}/reschedule`, {
        method: 'POST',
        body: JSON.stringify({
          appointment_date: newDate,
          appointment_time: newTime,
          timezone: rescheduleTarget.timezone,
        }),
      });
      setFeedback({
        type: 'ok',
        text: `Appointment ${rescheduleTarget.booking_ref} rescheduled. Stale reminders were cancelled and new day-of reminders scheduled.`,
      });
      setRescheduleTarget(null);
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Unable to reschedule.' });
    }
  };

  const savePreferences = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prefs) return;
    setFeedback(null);
    try {
      const res = await apiFetch<{ preferences: PatientPreferences }>('/api/patient/preferences', {
        method: 'PUT',
        body: JSON.stringify({
          email_enabled: prefs.email_enabled,
          whatsapp_enabled: prefs.whatsapp_enabled,
          phone_call_enabled: prefs.phone_call_enabled,
          whatsapp_number: prefs.whatsapp_number,
        }),
      });
      setPrefs(res.preferences);
      setFeedback({ type: 'ok', text: 'Notification preferences and consent timestamps saved.' });
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Failed to update preferences.' });
    }
  };

  return (
    <div className="container portal-shell">
      <div className="portal-header">
        <div>
          <div className="eyebrow">Patient Portal</div>
          <h1>Welcome, {user.name}</h1>
          <p>
            Verified email: <strong>{user.email}</strong> · Mobile: <strong>{user.phone}</strong>
          </p>
        </div>
        <button className="btn btn-outline btn-sm" onClick={loadAll}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {feedback && (
        <div className={`alert ${feedback.type === 'ok' ? 'alert-ok' : 'alert-error'}`} style={{ marginBottom: 18 }}>
          {feedback.text}
        </div>
      )}

      <div className="tabs">
        <button className={`tab-btn ${tab === 'appointments' ? 'active' : ''}`} onClick={() => setTab('appointments')}>
          <CalendarClock size={15} /> My Appointments ({appointments.length})
        </button>
        <button className={`tab-btn ${tab === 'book' ? 'active' : ''}`} onClick={() => setTab('book')}>
          <CalendarPlus size={15} /> Book Appointment
        </button>
        <button className={`tab-btn ${tab === 'preferences' ? 'active' : ''}`} onClick={() => setTab('preferences')}>
          <Bell size={15} /> Notification Preferences
        </button>
      </div>

      {tab === 'appointments' && (
        <div className="form-grid">
          {loading ? (
            <div className="card">Loading appointments...</div>
          ) : appointments.length === 0 ? (
            <div className="card">
              <h3>No appointments yet</h3>
              <p className="field-hint" style={{ marginTop: 6, marginBottom: 14 }}>
                Book an outpatient appointment to automatically schedule day-of reminders.
              </p>
              <button className="btn btn-primary btn-sm" onClick={() => setTab('book')}>
                Book First Appointment
              </button>
            </div>
          ) : (
            appointments.map((appt) => (
              <div className="card" key={appt.id}>
                <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12, marginBottom: 14 }}>
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                      <span className="code-inline">{appt.booking_ref}</span>
                      <StatusBadge status={appt.status} />
                      <span className="field-hint">Schedule v{appt.reminder_schedule_version}</span>
                    </div>
                    <h3 style={{ marginTop: 8 }}>{appt.doctor_name} — {appt.department}</h3>
                    <p style={{ color: '#334155', fontSize: '0.92rem', marginTop: 4 }}>
                      <strong>{appt.appointment_date}</strong> at <strong>{appt.appointment_time}</strong> ({appt.timezone}) · {appt.hospital_name}
                    </p>
                  </div>
                  {appt.status === 'confirmed' && (
                    <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={() => {
                          setRescheduleTarget(appt);
                          setNewDate(appt.appointment_date);
                          setNewTime(appt.appointment_time);
                        }}
                      >
                        Reschedule
                      </button>
                      <button className="btn btn-danger-outline btn-sm" onClick={() => handleCancel(appt)}>
                        Cancel
                      </button>
                    </div>
                  )}
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10, paddingTop: 12, borderTop: '1px solid #e2e8f0' }}>
                  {appt.reminders.map((rem) => (
                    <div key={rem.id} style={{ background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 8, padding: '10px 12px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.82rem', fontWeight: 700, textTransform: 'capitalize' }}>
                          {rem.channel === 'email' && <Mail size={14} color="#0d9488" />}
                          {rem.channel === 'whatsapp' && <MessageCircle size={14} color="#0d9488" />}
                          {rem.channel === 'phone_call' && <PhoneCall size={14} color="#0d9488" />}
                          {rem.channel.replace('_', ' ')}
                        </span>
                        <StatusBadge status={rem.status} />
                      </div>
                      <div className="cell-sub">{rem.scheduled_local_display}</div>
                      {rem.last_error && (
                        <div className="cell-sub" style={{ color: '#b45309' }}>
                          {rem.last_error}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {tab === 'book' && (
        <div className="card" style={{ maxWidth: 680 }}>
          <h2 style={{ fontSize: '1.35rem', marginBottom: 6 }}>Book Outpatient Appointment</h2>
          <p className="field-hint" style={{ marginBottom: 20 }}>
            Day-of reminders are automatically scheduled at{' '}
            <strong>{hospital?.email_reminder_time || '08:00'}</strong> (Email),{' '}
            <strong>{hospital?.whatsapp_reminder_time || '08:05'}</strong> (WhatsApp), and{' '}
            <strong>{hospital?.call_reminder_time || '08:10'}</strong> (Automated Call) in the
            hospital&apos;s local timezone for channels you have opted into.
          </p>
          <form className="form-grid" onSubmit={handleBook}>
            <div className="field">
              <label htmlFor="book-doctor">Doctor & Department</label>
              <select id="book-doctor" required value={doctorId} onChange={(e) => setDoctorId(e.target.value)}>
                {doctors.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} — {d.department}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-row-3">
              <div className="field">
                <label htmlFor="book-date">Appointment Date</label>
                <input id="book-date" type="date" required value={apptDate} onChange={(e) => setApptDate(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="book-time">Time (24h local)</label>
                <input id="book-time" type="time" required value={apptTime} onChange={(e) => setApptTime(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="book-tz">Timezone</label>
                <select id="book-tz" value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                  <option value="Asia/Kolkata">Asia/Kolkata (IST)</option>
                  <option value="America/New_York">America/New_York (ET)</option>
                  <option value="Europe/London">Europe/London (UK)</option>
                  <option value="Asia/Dubai">Asia/Dubai (GST)</option>
                  <option value="Asia/Singapore">Asia/Singapore (SGT)</option>
                  <option value="UTC">UTC</option>
                </select>
              </div>
            </div>
            <div className="field">
              <label htmlFor="book-notes">Visit Notes (non-sensitive, optional)</label>
              <textarea
                id="book-notes"
                rows={2}
                maxLength={300}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="e.g. Routine follow-up visit"
              />
            </div>
            <div className="alert alert-info">
              <CheckCircle2 size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <span>
                Duplicate protection active (<span className="code-inline">{idemKey.slice(0, 14)}</span>).
                Refreshing or double-clicking will never create duplicate appointments or reminders.
              </span>
            </div>
            <button type="submit" className="btn btn-primary" disabled={bookingBusy}>
              {bookingBusy ? 'Booking & Scheduling Reminders...' : 'Confirm Appointment'}
            </button>
          </form>
        </div>
      )}

      {tab === 'preferences' && prefs && (
        <div className="card" style={{ maxWidth: 680 }}>
          <h2 style={{ fontSize: '1.35rem', marginBottom: 6 }}>Notification & Consent Preferences</h2>
          <p className="field-hint" style={{ marginBottom: 20 }}>
            SmartMeet AI never assumes that supplying a phone number grants permission for automated
            calls or WhatsApp messages. Enable or revoke each channel independently below.
          </p>
          <form className="form-grid" onSubmit={savePreferences}>
            <label className="consent-box">
              <input
                type="checkbox"
                checked={prefs.email_enabled}
                onChange={(e) => setPrefs({ ...prefs, email_enabled: e.target.checked })}
              />
              <div>
                <strong>Email Reminders ({user.email})</strong>
                <span>
                  {prefs.email_consent_at_utc
                    ? `Opted in at ${prefs.email_consent_at_utc.slice(0, 19).replace('T', ' ')} UTC`
                    : 'Not consented — email reminders will be skipped.'}
                </span>
              </div>
            </label>

            <label className="consent-box">
              <input
                type="checkbox"
                checked={prefs.whatsapp_enabled}
                onChange={(e) => setPrefs({ ...prefs, whatsapp_enabled: e.target.checked })}
              />
              <div>
                <strong>WhatsApp Business Reminders</strong>
                <span>
                  {prefs.whatsapp_consent_at_utc
                    ? `Opted in at ${prefs.whatsapp_consent_at_utc.slice(0, 19).replace('T', ' ')} UTC`
                    : 'Not consented — WhatsApp templates will be skipped.'}
                </span>
              </div>
            </label>

            <div className="field">
              <label htmlFor="pref-wa-num">WhatsApp Number (E.164 international format)</label>
              <input
                id="pref-wa-num"
                value={prefs.whatsapp_number || ''}
                onChange={(e) => setPrefs({ ...prefs, whatsapp_number: e.target.value })}
                placeholder="+919876543210"
              />
            </div>

            <label className="consent-box">
              <input
                type="checkbox"
                checked={prefs.phone_call_enabled}
                onChange={(e) => setPrefs({ ...prefs, phone_call_enabled: e.target.checked })}
              />
              <div>
                <strong>Automated Phone Call Reminders ({user.phone})</strong>
                <span>
                  {prefs.phone_call_consent_at_utc
                    ? `Opted in at ${prefs.phone_call_consent_at_utc.slice(0, 19).replace('T', ' ')} UTC`
                    : 'Not consented — automated calls will never be placed.'}
                </span>
              </div>
            </label>

            <button type="submit" className="btn btn-primary">
              Save Preferences & Consent
            </button>
          </form>
        </div>
      )}

      {rescheduleTarget && (
        <div className="modal-backdrop">
          <div className="modal-panel">
            <div className="modal-head">
              <div>
                <h3>Reschedule {rescheduleTarget.booking_ref}</h3>
                <p className="field-hint">
                  Pending reminders for {rescheduleTarget.appointment_date} {rescheduleTarget.appointment_time}{' '}
                  will be cancelled and replaced automatically.
                </p>
              </div>
              <button className="btn btn-ghost btn-sm" onClick={() => setRescheduleTarget(null)}>
                <X size={18} />
              </button>
            </div>
            <form className="form-grid" onSubmit={submitReschedule}>
              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="res-date">New Date</label>
                  <input id="res-date" type="date" required value={newDate} onChange={(e) => setNewDate(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="res-time">New Time</label>
                  <input id="res-time" type="time" required value={newTime} onChange={(e) => setNewTime(e.target.value)} />
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-outline" onClick={() => setRescheduleTarget(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save New Time
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
