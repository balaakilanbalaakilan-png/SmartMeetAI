import React, { useEffect, useState } from 'react';
import {
  Activity,
  History,
  Mail,
  MessageCircle,
  PhoneCall,
  Play,
  RefreshCw,
  RotateCcw,
  Settings,
  ShieldCheck,
  X,
} from 'lucide-react';
import { apiFetch, formatUtcShort } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type {
  AdminReminderRow,
  AuditLog,
  DeliveryEvent,
  HospitalSettings,
  ProviderReadiness,
  ReminderJob,
} from '../lib/types';

interface RemindersPayload {
  appointments: AdminReminderRow[];
  counts: Record<string, number>;
  local_today: string;
  timezone: string;
  scheduler_heartbeat: {
    worker_id: string;
    last_tick_utc: string;
    processed_count: number;
    status: string;
  } | null;
}

interface ProviderPayload {
  providers: Record<string, ProviderReadiness>;
  webhook_urls: Record<string, string>;
  verify_webhook_signatures: boolean;
}

export function AdminPortal() {
  const [tab, setTab] = useState<'reminders' | 'settings' | 'webhooks' | 'audit'>('reminders');
  const [filter, setFilter] = useState<string>('all');
  const [data, setData] = useState<RemindersPayload | null>(null);
  const [providers, setProviders] = useState<ProviderPayload | null>(null);
  const [hospital, setHospital] = useState<HospitalSettings | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'error' | 'warn'; text: string } | null>(null);

  // Events modal
  const [eventModal, setEventModal] = useState<{ job: ReminderJob; events: DeliveryEvent[] } | null>(null);

  const loadReminders = async (activeFilter = filter) => {
    const res = await apiFetch<RemindersPayload>(`/api/admin/reminders?filter=${encodeURIComponent(activeFilter)}`);
    setData(res);
  };

  const loadAll = async () => {
    try {
      const [rem, prov, sett, logs] = await Promise.all([
        apiFetch<RemindersPayload>(`/api/admin/reminders?filter=${encodeURIComponent(filter)}`),
        apiFetch<ProviderPayload>('/api/admin/providers/status'),
        apiFetch<{ hospital: HospitalSettings }>('/api/admin/settings'),
        apiFetch<{ logs: AuditLog[] }>('/api/admin/audit-logs'),
      ]);
      setData(rem);
      setProviders(prov);
      setHospital(sett.hospital);
      setAuditLogs(logs.logs);
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Failed to load admin console.' });
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    loadReminders(filter).catch((err) => {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Failed to load reminders.' });
    });
  }, [filter]);

  const runSchedulerTick = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch<{ processed: number }>('/api/admin/scheduler/tick', { method: 'POST' });
      setFeedback({ type: 'ok', text: `Scheduler tick finished. Processed ${res.processed} due job(s).` });
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Scheduler tick failed.' });
    } finally {
      setBusy(false);
    }
  };

  const retryJob = async (job: ReminderJob) => {
    setFeedback(null);
    try {
      const res = await apiFetch<{ result: { status: string; error?: string } }>(
        `/api/admin/reminders/${job.id}/retry`,
        { method: 'POST' }
      );
      const st = res.result.status;
      if (st === 'configuration_required') {
        setFeedback({ type: 'warn', text: res.result.error || 'Provider setup required in /backend/.env.' });
      } else if (st === 'failed' || st === 'skipped') {
        setFeedback({ type: 'error', text: `Result: ${st}. ${res.result.error || ''}` });
      } else {
        setFeedback({ type: 'ok', text: `Reminder job triggered — provider status: ${st}.` });
      }
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Retry failed.' });
    }
  };

  const openEvents = async (job: ReminderJob) => {
    const res = await apiFetch<{ events: DeliveryEvent[] }>(`/api/admin/reminders/${job.id}/events`);
    setEventModal({ job, events: res.events });
  };

  const saveHospital = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!hospital) return;
    setFeedback(null);
    try {
      const res = await apiFetch<{ hospital: HospitalSettings }>('/api/admin/settings', {
        method: 'PUT',
        body: JSON.stringify(hospital),
      });
      setHospital(res.hospital);
      setFeedback({ type: 'ok', text: 'Hospital timezone and reminder schedule settings updated.' });
      await loadAll();
    } catch (err) {
      setFeedback({ type: 'error', text: err instanceof Error ? err.message : 'Failed to save settings.' });
    }
  };

  const renderChannelCell = (job?: ReminderJob) => {
    if (!job) return <span className="cell-sub">—</span>;
    return (
      <div style={{ minWidth: 142 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <StatusBadge status={job.status} />
          <button
            className="btn btn-ghost btn-sm"
            style={{ padding: '2px 5px' }}
            title="View delivery events"
            onClick={() => openEvents(job)}
          >
            <History size={13} />
          </button>
          {['failed', 'configuration_required', 'busy', 'no_answer', 'scheduled'].includes(job.status) && (
            <button
              className="btn btn-ghost btn-sm"
              style={{ padding: '2px 5px', color: '#0d9488' }}
              title="Send / Retry now"
              onClick={() => retryJob(job)}
            >
              <RotateCcw size={13} />
            </button>
          )}
        </div>
        <div className="cell-sub">{job.scheduled_local_display}</div>
        {job.attempts > 0 && (
          <div className="cell-sub">
            Attempts: {job.attempts}/{job.max_attempts}
          </div>
        )}
      </div>
    );
  };

  const providerMeta: Array<{ key: string; label: string; icon: React.ReactNode }> = [
    { key: 'email', label: 'Email Provider', icon: <Mail size={16} color="#0d9488" /> },
    { key: 'whatsapp', label: 'WhatsApp Business', icon: <MessageCircle size={16} color="#0d9488" /> },
    { key: 'phone_call', label: 'Programmable Voice', icon: <PhoneCall size={16} color="#0d9488" /> },
  ];

  return (
    <div className="container portal-shell">
      <div className="portal-header">
        <div>
          <div className="eyebrow">Hospital Admin Console</div>
          <h1>Automated Reminder Operations</h1>
          <p>
            Local date: <strong>{data?.local_today || '—'}</strong> ({data?.timezone || 'Asia/Kolkata'})
            {data?.scheduler_heartbeat && (
              <>
                {' '}· Worker last tick:{' '}
                <strong>{formatUtcShort(data.scheduler_heartbeat.last_tick_utc, data.timezone)}</strong>
              </>
            )}
          </p>
        </div>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button className="btn btn-primary btn-sm" disabled={busy} onClick={runSchedulerTick}>
            <Play size={14} /> {busy ? 'Running...' : 'Run Due Check Now'}
          </button>
          <button className="btn btn-outline btn-sm" onClick={loadAll}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {feedback && (
        <div
          className={`alert ${
            feedback.type === 'ok' ? 'alert-ok' : feedback.type === 'warn' ? 'alert-warn' : 'alert-error'
          }`}
          style={{ marginBottom: 18 }}
        >
          {feedback.text}
        </div>
      )}

      {providers && (
        <div className="provider-grid">
          {providerMeta.map((pm) => {
            const st = providers.providers[pm.key];
            return (
              <div className="provider-card" key={pm.key}>
                <div className="provider-card-head">
                  <strong>
                    {pm.icon} {pm.label}
                  </strong>
                  <StatusBadge status={st.configured ? 'confirmed' : 'configuration_required'} />
                </div>
                <div className="cell-sub">
                  Adapter: <span className="code-inline">{st.provider}</span>
                  {st.sender_hint ? ` · Sender: ${st.sender_hint}` : ''}
                </div>
                {!st.configured && st.missing_env.length > 0 && (
                  <div className="missing-env">
                    Missing in /backend/.env: {st.missing_env.join(', ')}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="tabs">
        <button className={`tab-btn ${tab === 'reminders' ? 'active' : ''}`} onClick={() => setTab('reminders')}>
          <Activity size={15} /> Reminder Queue
        </button>
        <button className={`tab-btn ${tab === 'settings' ? 'active' : ''}`} onClick={() => setTab('settings')}>
          <Settings size={15} /> Schedule & Timezone Settings
        </button>
        <button className={`tab-btn ${tab === 'webhooks' ? 'active' : ''}`} onClick={() => setTab('webhooks')}>
          <ShieldCheck size={15} /> Webhooks & Setup
        </button>
        <button className={`tab-btn ${tab === 'audit' ? 'active' : ''}`} onClick={() => setTab('audit')}>
          <History size={15} /> Audit Logs ({auditLogs.length})
        </button>
      </div>

      {tab === 'reminders' && (
        <>
          <div className="stats-grid">
            {[
              { id: 'all', label: 'All Appointments', value: data?.counts.all ?? 0 },
              { id: 'today', label: "Today's", value: data?.counts.today ?? 0 },
              { id: 'upcoming', label: 'Upcoming', value: data?.counts.upcoming ?? 0 },
              { id: 'delivered', label: 'Delivered / Sent', value: data?.counts.delivered ?? 0 },
              { id: 'pending', label: 'Pending', value: data?.counts.pending ?? 0 },
              { id: 'failed', label: 'Failed / Retry', value: data?.counts.failed ?? 0 },
            ].map((s) => (
              <button
                key={s.id}
                type="button"
                className={`stat-card ${filter === s.id ? 'active' : ''}`}
                onClick={() => setFilter(s.id)}
              >
                <div className="label">{s.label}</div>
                <div className="value">{s.value ?? '—'}</div>
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
            {(['all', 'today', 'upcoming', 'delivered', 'pending', 'failed', 'configuration_required', 'cancelled'] as const).map(
              (f) => (
                <button
                  key={f}
                  type="button"
                  className={`btn btn-sm ${filter === f ? 'btn-navy' : 'btn-outline'}`}
                  onClick={() => setFilter(f)}
                  style={{ textTransform: 'capitalize' }}
                >
                  {f.replace('_', ' ')}
                  {f !== 'all' && data?.counts[f] !== undefined ? ` (${data.counts[f]})` : ''}
                </button>
              )
            )}
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Appointment</th>
                  <th>Patient & Doctor</th>
                  <th>Date / Time</th>
                  <th>Email</th>
                  <th>WhatsApp</th>
                  <th>Voice Call</th>
                  <th>Last Attempt / Retry</th>
                  <th>Error Details</th>
                </tr>
              </thead>
              <tbody>
                {!data || data.appointments.length === 0 ? (
                  <tr>
                    <td colSpan={8} style={{ textAlign: 'center', color: '#64748b', padding: 28 }}>
                      No appointments match this filter.
                    </td>
                  </tr>
                ) : (
                  data.appointments.map((row) => (
                    <tr key={row.id}>
                      <td>
                        <span className="code-inline">{row.booking_ref}</span>
                        <div style={{ marginTop: 6 }}>
                          <StatusBadge status={row.appointment_status} />
                        </div>
                      </td>
                      <td>
                        <strong>{row.patient_name}</strong>
                        <div className="cell-sub">{row.doctor_name}</div>
                        <div className="cell-sub">{row.department}</div>
                      </td>
                      <td>
                        <strong>{row.appointment_date}</strong>
                        <div className="cell-sub">
                          {row.appointment_time} ({row.timezone})
                        </div>
                      </td>
                      <td>{renderChannelCell(row.channels.email)}</td>
                      <td>{renderChannelCell(row.channels.whatsapp)}</td>
                      <td>{renderChannelCell(row.channels.phone_call)}</td>
                      <td>
                        <div className="cell-sub">
                          Last: {formatUtcShort(row.last_attempted_at_utc, row.timezone)}
                        </div>
                        <div className="cell-sub">
                          Next retry: {formatUtcShort(row.next_retry_at_utc, row.timezone)}
                        </div>
                      </td>
                      <td style={{ maxWidth: 220 }}>
                        {row.error_summary ? (
                          <span className="cell-sub" style={{ color: '#b45309' }}>
                            {row.error_summary}
                          </span>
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
        </>
      )}

      {tab === 'settings' && hospital && (
        <div className="card" style={{ maxWidth: 720 }}>
          <h2 style={{ fontSize: '1.3rem', marginBottom: 6 }}>Hospital Timezone & Default Reminder Times</h2>
          <p className="field-hint" style={{ marginBottom: 18 }}>
            All reminders are computed using the hospital&apos;s IANA timezone and stored in UTC internally.
            Changes apply to newly booked or rescheduled appointments.
          </p>
          <form className="form-grid" onSubmit={saveHospital}>
            <div className="form-row-2">
              <div className="field">
                <label htmlFor="h-name">Hospital Name</label>
                <input
                  id="h-name"
                  value={hospital.name}
                  onChange={(e) => setHospital({ ...hospital, name: e.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="h-tz">Hospital Timezone (IANA)</label>
                <select
                  id="h-tz"
                  value={hospital.timezone}
                  onChange={(e) => setHospital({ ...hospital, timezone: e.target.value })}
                >
                  <option value="Asia/Kolkata">Asia/Kolkata (IST)</option>
                  <option value="America/New_York">America/New_York (ET)</option>
                  <option value="America/Los_Angeles">America/Los_Angeles (PT)</option>
                  <option value="Europe/London">Europe/London (UK)</option>
                  <option value="Asia/Dubai">Asia/Dubai (GST)</option>
                  <option value="Asia/Singapore">Asia/Singapore (SGT)</option>
                  <option value="UTC">UTC</option>
                </select>
              </div>
            </div>
            <div className="field">
              <label htmlFor="h-addr">Hospital Address</label>
              <input
                id="h-addr"
                value={hospital.address}
                onChange={(e) => setHospital({ ...hospital, address: e.target.value })}
              />
            </div>
            <div className="form-row-3">
              <div className="field">
                <label htmlFor="t-email">Email Time (local)</label>
                <input
                  id="t-email"
                  type="time"
                  value={hospital.email_reminder_time}
                  onChange={(e) => setHospital({ ...hospital, email_reminder_time: e.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="t-wa">WhatsApp Time (local)</label>
                <input
                  id="t-wa"
                  type="time"
                  value={hospital.whatsapp_reminder_time}
                  onChange={(e) => setHospital({ ...hospital, whatsapp_reminder_time: e.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="t-call">Voice Call Time (local)</label>
                <input
                  id="t-call"
                  type="time"
                  value={hospital.call_reminder_time}
                  onChange={(e) => setHospital({ ...hospital, call_reminder_time: e.target.value })}
                />
              </div>
            </div>
            <div className="form-row-3">
              <div className="field">
                <label htmlFor="s-lead">Min Lead (min)</label>
                <input
                  id="s-lead"
                  type="number"
                  min={5}
                  max={180}
                  value={hospital.min_lead_minutes}
                  onChange={(e) => setHospital({ ...hospital, min_lead_minutes: Number(e.target.value) })}
                />
              </div>
              <div className="field">
                <label htmlFor="s-imm">Immediate Window (min)</label>
                <input
                  id="s-imm"
                  type="number"
                  min={10}
                  max={240}
                  value={hospital.immediate_window_minutes}
                  onChange={(e) =>
                    setHospital({ ...hospital, immediate_window_minutes: Number(e.target.value) })
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="s-ret">Retention (days)</label>
                <input
                  id="s-ret"
                  type="number"
                  min={7}
                  max={3650}
                  value={hospital.retention_days ?? 90}
                  onChange={(e) => setHospital({ ...hospital, retention_days: Number(e.target.value) })}
                />
              </div>
            </div>
            <div className="form-row-2">
              <div className="field">
                <label htmlFor="s-retry">Max Email/WhatsApp Retries</label>
                <input
                  id="s-retry"
                  type="number"
                  min={1}
                  max={5}
                  value={hospital.max_retry_attempts ?? 3}
                  onChange={(e) =>
                    setHospital({ ...hospital, max_retry_attempts: Number(e.target.value) })
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="s-call-retry">Max Voice Call Retries</label>
                <input
                  id="s-call-retry"
                  type="number"
                  min={1}
                  max={3}
                  value={hospital.max_call_retry_attempts ?? 2}
                  onChange={(e) =>
                    setHospital({ ...hospital, max_call_retry_attempts: Number(e.target.value) })
                  }
                />
              </div>
            </div>
            <button type="submit" className="btn btn-primary">
              Save Hospital Settings
            </button>
          </form>
        </div>
      )}

      {tab === 'webhooks' && providers && (
        <div className="card">
          <h2 style={{ fontSize: '1.3rem', marginBottom: 8 }}>Provider Webhooks & Verification</h2>
          <p className="field-hint" style={{ marginBottom: 18 }}>
            Configure these HTTPS URLs in Resend, Meta WhatsApp Business, and Twilio consoles.
            Signature verification is currently{' '}
            <strong>{providers.verify_webhook_signatures ? 'ENABLED' : 'DISABLED'}</strong>.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>HTTPS Callback URL</th>
                  <th>Signature Check</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(providers.webhook_urls).map(([k, url]) => (
                  <tr key={k}>
                    <td style={{ fontWeight: 600, textTransform: 'capitalize' }}>{k.replace('_', ' ')}</td>
                    <td><span className="code-inline">{url}</span></td>
                    <td>
                      <StatusBadge
                        status={
                          k.includes('twilio')
                            ? providers.providers.phone_call.webhook_verification_configured
                              ? 'confirmed'
                              : 'configuration_required'
                            : k.includes('meta')
                              ? providers.providers.whatsapp.webhook_verification_configured
                                ? 'confirmed'
                                : 'configuration_required'
                              : providers.providers.email.webhook_verification_configured
                                ? 'confirmed'
                                : 'configuration_required'
                        }
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'audit' && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time (UTC)</th>
                <th>Actor Role</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Details (sanitized)</th>
              </tr>
            </thead>
            <tbody>
              {auditLogs.map((l) => (
                <tr key={l.id}>
                  <td style={{ whiteSpace: 'nowrap' }}>{l.created_at_utc.slice(0, 19).replace('T', ' ')}</td>
                  <td><StatusBadge status={l.actor_role || 'system'} /></td>
                  <td><span className="code-inline">{l.action}</span></td>
                  <td>{l.entity_type} · <span className="cell-sub">{l.entity_id}</span></td>
                  <td className="cell-sub">{l.details_json}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {eventModal && (
        <div className="modal-backdrop">
          <div className="modal-panel">
            <div className="modal-head">
              <div>
                <h3 style={{ textTransform: 'capitalize' }}>
                  {eventModal.job.channel.replace('_', ' ')} Delivery Timeline
                </h3>
                <p className="field-hint">
                  Job ID: <span className="code-inline">{eventModal.job.id}</span>
                  {eventModal.job.provider_message_id && (
                    <> · Provider ID: <span className="code-inline">{eventModal.job.provider_message_id}</span></>
                  )}
                </p>
              </div>
              <button className="btn btn-ghost btn-sm" onClick={() => setEventModal(null)}>
                <X size={18} />
              </button>
            </div>
            <div className="timeline">
              {eventModal.events.length === 0 ? (
                <p className="field-hint">No delivery events logged yet.</p>
              ) : (
                eventModal.events.map((ev) => (
                  <div className="timeline-item" key={ev.id}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                      <strong>{ev.event_type.replace(/_/g, ' ')}</strong>
                      <StatusBadge status={ev.provider_status} />
                    </div>
                    <div className="cell-sub">{ev.occurred_at_utc.slice(0, 19).replace('T', ' ')} UTC</div>
                    {ev.metadata_json && ev.metadata_json !== '{}' && (
                      <div className="missing-env">{ev.metadata_json}</div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
