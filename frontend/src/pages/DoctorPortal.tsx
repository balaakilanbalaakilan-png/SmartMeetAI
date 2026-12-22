import React, { useEffect, useState } from 'react';
import { CheckCircle2, RefreshCw } from 'lucide-react';
import { apiFetch } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { Appointment, User } from '../lib/types';

export function DoctorPortal({ user }: { user: User }) {
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiFetch<{ appointments: Appointment[] }>('/api/appointments');
      setAppointments(res.appointments);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const markComplete = async (appt: Appointment) => {
    await apiFetch(`/api/appointments/${appt.id}/complete`, { method: 'POST' });
    setMessage(`Marked ${appt.booking_ref} completed. Any remaining pending reminders were stopped.`);
    await load();
  };

  return (
    <div className="container portal-shell">
      <div className="portal-header">
        <div>
          <div className="eyebrow">Doctor Portal · Role-Isolated Schedule</div>
          <h1>{user.name}</h1>
          <p>{user.department || 'Outpatient Clinic'} — contact details and bulk notifications restricted to authorized admins.</p>
        </div>
        <button className="btn btn-outline btn-sm" onClick={load}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {message && (
        <div className="alert alert-ok" style={{ marginBottom: 18 }}>
          {message}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Booking Ref</th>
              <th>Patient</th>
              <th>Date & Time</th>
              <th>Status</th>
              <th>Reminder Channels</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr><td colSpan={6}>Loading assigned schedule...</td></tr>
            ) : appointments.length === 0 ? (
              <tr><td colSpan={6}>No appointments currently assigned.</td></tr>
            ) : (
              appointments.map((a) => (
                <tr key={a.id}>
                  <td><span className="code-inline">{a.booking_ref}</span></td>
                  <td><strong>{a.patient_name}</strong></td>
                  <td>
                    {a.appointment_date} · {a.appointment_time}
                    <div className="cell-sub">{a.timezone}</div>
                  </td>
                  <td><StatusBadge status={a.status} /></td>
                  <td>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {a.reminders.map((r) => (
                        <span key={r.id} className="cell-sub">
                          {r.channel.replace('_', ' ')}: <StatusBadge status={r.status} />
                        </span>
                      ))}
                    </div>
                  </td>
                  <td>
                    {a.status === 'confirmed' ? (
                      <button className="btn btn-primary btn-sm" onClick={() => markComplete(a)}>
                        <CheckCircle2 size={14} /> Complete
                      </button>
                    ) : (
                      <span className="cell-sub">—</span>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
