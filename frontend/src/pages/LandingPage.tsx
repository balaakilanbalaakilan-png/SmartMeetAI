import React from 'react';
import {
  CalendarCheck2,
  Clock,
  Mail,
  MessageCircle,
  PhoneCall,
  ShieldCheck,
  Stethoscope,
  UserCheck,
} from 'lucide-react';
import heroHospitalOps from '../assets/hero_hospital_ops.jpg';
import hospitalWorkflowCare from '../assets/hospital_workflow_care.jpg';
import type { UserRole } from '../lib/types';

interface LandingPageProps {
  onOpenPortal: (role: UserRole) => void;
  defaultTimezone: string;
  emailTime: string;
  waTime: string;
  callTime: string;
}

export function LandingPage({
  onOpenPortal,
  defaultTimezone,
  emailTime,
  waTime,
  callTime,
}: LandingPageProps) {
  return (
    <div id="top">
      <section className="hero">
        <div className="container hero-grid">
          <div>
            <div className="eyebrow">Hospital Appointment Operations · Automated Reminders</div>
            <h1>Keep every hospital schedule full and every patient informed.</h1>
            <p className="hero-subtitle">
              SmartMeet AI automatically schedules and dispatches real day-of patient reminders
              across Email, WhatsApp Business, and Twilio Programmable Voice—backed by a durable
              timezone-aware job queue, signed provider webhooks, and explicit patient consent.
            </p>
            <div className="hero-ctas">
              <button
                id="hero-patient-btn"
                className="btn btn-primary"
                onClick={() => onOpenPortal('patient')}
              >
                <CalendarCheck2 size={17} />
                Patient Portal
              </button>
              <button
                id="hero-admin-btn"
                className="btn btn-navy"
                onClick={() => onOpenPortal('admin')}
              >
                <ShieldCheck size={17} />
                Open Admin Portal
              </button>
              <button
                id="hero-doctor-btn"
                className="btn btn-outline"
                onClick={() => onOpenPortal('doctor')}
              >
                <Stethoscope size={17} />
                Doctor Login
              </button>
            </div>
            <div className="hero-meta">
              <span>
                <Mail size={15} color="#0d9488" /> {emailTime} Email
              </span>
              <span>
                <MessageCircle size={15} color="#0d9488" /> {waTime} WhatsApp
              </span>
              <span>
                <PhoneCall size={15} color="#0d9488" /> {callTime} Voice Call
              </span>
              <span>
                <Clock size={15} color="#0d9488" /> {defaultTimezone}
              </span>
            </div>
          </div>

          <div className="hero-media">
            <img
              src={heroHospitalOps}
              alt="Hospital outpatient scheduling coordinators reviewing appointment reminders at reception"
            />
            <div className="hero-media-caption">
              <span>
                <strong>Meridian Medical Center</strong> · Multi-Channel Reminder Queue
              </span>
              <span>SQLite + Flask Backend</span>
            </div>
          </div>
        </div>
      </section>

      <section className="kpi-strip">
        <div className="container kpi-grid">
          <div className="kpi-item">
            <div className="kpi-value">3</div>
            <div className="kpi-label">Real notification channels (Email, WhatsApp, Voice)</div>
          </div>
          <div className="kpi-item">
            <div className="kpi-value">DST-Safe</div>
            <div className="kpi-label">IANA timezone scheduling with UTC persistence</div>
          </div>
          <div className="kpi-item">
            <div className="kpi-value">Idempotent</div>
            <div className="kpi-label">Zero duplicate bookings or double reminders</div>
          </div>
          <div className="kpi-item">
            <div className="kpi-value">Signed</div>
            <div className="kpi-label">Verified Twilio, Meta, and Resend webhooks</div>
          </div>
        </div>
      </section>

      <section id="features" className="section">
        <div className="container">
          <div className="section-header">
            <div className="eyebrow">Core Capabilities</div>
            <h2>Engineered for real hospital operations, not simulated demos</h2>
            <p>
              Every reminder runs from a persistent backend worker, honors patient opt-ins, and
              never reports delivery until the external provider confirms it.
            </p>
          </div>
          <div className="capability-grid">
            <div className="card capability-card">
              <div className="num">01 · AUTOMATED VOICE CALLS</div>
              <h3>Twilio Programmable Voice Reminders</h3>
              <p>
                Initiates concise, non-sensitive text-to-speech reminder calls using your verified
                caller ID. Verifies appointment status and consent immediately before dialing, and
                tracks busy, unanswered, failed, and completed states via signed callbacks.
              </p>
            </div>
            <div className="card capability-card">
              <div className="num">02 · TRANSACTIONAL EMAIL</div>
              <h3>Resend & SendGrid Delivery</h3>
              <p>
                Sends clean, mobile-friendly appointment day emails with booking reference, doctor,
                department, hospital address, and arrival guidance—complete with idempotency keys
                and Svix webhook tracking.
              </p>
            </div>
            <div className="card capability-card">
              <div className="num">03 · WHATSAPP BUSINESS</div>
              <h3>Official Meta Cloud API Templates</h3>
              <p>
                Dispatches approved business-initiated WhatsApp templates (with optional Twilio
                WhatsApp mode) to consented E.164 numbers and distinguishes API acceptance from
                delivered and read receipts.
              </p>
            </div>
            <div className="card capability-card">
              <div className="num">04 · LIFECYCLE & SAFETY</div>
              <h3>Reschedule, Cancel & Late-Booking Guards</h3>
              <p>
                Rescheduling atomically cancels stale jobs and computes a fresh schedule version.
                Late bookings shift cleanly before the appointment start—and reminders never fire
                after an appointment starts or is cancelled.
              </p>
            </div>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="section" style={{ background: '#ffffff', borderTop: '1px solid #e2e8f0', borderBottom: '1px solid #e2e8f0' }}>
        <div className="container workflow-grid">
          <div className="workflow-image">
            <img
              src={hospitalWorkflowCare}
              alt="Physician reviewing digital appointment schedule with patient in outpatient corridor"
            />
          </div>
          <div>
            <div className="eyebrow">How It Works</div>
            <h2 style={{ fontSize: '2rem', marginBottom: 22 }}>
              From booking confirmation to verified day-of outreach
            </h2>
            <div className="step-list">
              <div className="step-item">
                <div className="step-num">01</div>
                <div>
                  <h3>Patient Books & Confirms Consent</h3>
                  <p>
                    Server validates contact details, blocks duplicate submissions via idempotency
                    keys, and stores explicit opt-in timestamps per channel.
                  </p>
                </div>
              </div>
              <div className="step-item">
                <div className="step-num">02</div>
                <div>
                  <h3>Durable Appointment-Day Jobs Created</h3>
                  <p>
                    Schedules email ({emailTime}), WhatsApp ({waTime}), and automated call (
                    {callTime}) in the hospital timezone ({defaultTimezone}), persisted in SQLite.
                  </p>
                </div>
              </div>
              <div className="step-item">
                <div className="step-num">03</div>
                <div>
                  <h3>Pre-Send Checks & Real Provider Dispatch</h3>
                  <p>
                    Worker atomically claims due jobs, re-checks appointment status and consent, and
                    dispatches via Resend/SendGrid, Meta/Twilio WhatsApp, and Twilio Voice.
                  </p>
                </div>
              </div>
              <div className="step-item">
                <div className="step-num">04</div>
                <div>
                  <h3>Signed Webhooks & Admin Visibility</h3>
                  <p>
                    Delivery, read, busy, no-answer, and failure callbacks update the admin console
                    with bounded exponential backoff retries and full audit logging.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section id="integration" className="arch-band">
        <div className="container">
          <div className="eyebrow">Backend Architecture</div>
          <h2>Honest configuration state — zero fake deliveries</h2>
          <p style={{ maxWidth: 680 }}>
            Provider credentials live strictly in server environment variables inside{' '}
            <span className="code-inline" style={{ background: 'rgba(255,255,255,0.12)', color: '#5eead4' }}>
              /backend/.env
            </span>
            . When any provider is unconfigured, jobs transparently report{' '}
            <strong>Setup Required</strong> instead of claiming a notification was sent.
          </p>
          <div className="arch-grid">
            <div className="arch-box">
              <h3>
                <Mail size={16} color="#5eead4" /> Email Adapter
              </h3>
              <p>
                Resend REST API (or SendGrid). Webhook endpoint:{' '}
                <code style={{ color: '#5eead4', fontSize: '0.8rem' }}>/api/webhooks/email/resend</code>
              </p>
            </div>
            <div className="arch-box">
              <h3>
                <MessageCircle size={16} color="#5eead4" /> WhatsApp Adapter
              </h3>
              <p>
                Meta Cloud API approved templates (or Twilio). Webhook:{' '}
                <code style={{ color: '#5eead4', fontSize: '0.8rem' }}>/api/webhooks/whatsapp/meta</code>
              </p>
            </div>
            <div className="arch-box">
              <h3>
                <PhoneCall size={16} color="#5eead4" /> Voice Call Adapter
              </h3>
              <p>
                Twilio Programmable Voice + TwiML TTS. Callback:{' '}
                <code style={{ color: '#5eead4', fontSize: '0.8rem' }}>/api/webhooks/twilio/voice</code>
              </p>
            </div>
          </div>
          <div style={{ marginTop: 28, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            <button className="btn btn-primary" onClick={() => onOpenPortal('admin')}>
              Launch Admin Reminder Console
            </button>
            <button className="btn btn-outline" style={{ background: 'transparent', color: '#ffffff', borderColor: 'rgba(255,255,255,0.3)' }} onClick={() => onOpenPortal('patient')}>
              <UserCheck size={16} /> Book Patient Appointment
            </button>
          </div>
        </div>
      </section>

      <footer className="footer">
        <div className="container footer-inner">
          <div>
            <strong style={{ color: '#ffffff', fontSize: '0.96rem' }}>SmartMeet AI</strong>
            <div style={{ marginTop: 4 }}>
              Hospital appointment scheduling and automated day-of reminder system.
            </div>
          </div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            <button className="btn btn-ghost btn-sm" style={{ color: '#cbd5e1' }} onClick={() => onOpenPortal('patient')}>
              Patient Portal
            </button>
            <button className="btn btn-ghost btn-sm" style={{ color: '#cbd5e1' }} onClick={() => onOpenPortal('doctor')}>
              Doctor Portal
            </button>
            <button className="btn btn-ghost btn-sm" style={{ color: '#cbd5e1' }} onClick={() => onOpenPortal('admin')}>
              Admin Console
            </button>
          </div>
        </div>
      </footer>
    </div>
  );
}
