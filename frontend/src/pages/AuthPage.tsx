import React, { useState } from 'react';
import { ArrowLeft, Eye, EyeOff, Lock, ShieldCheck, Stethoscope, UserPlus } from 'lucide-react';
import { apiFetch, setStoredToken } from '../lib/api';
import type { User, UserRole } from '../lib/types';

interface AuthPageProps {
  initialRole: UserRole;
  onAuthenticated: (user: User) => void;
  onBack: () => void;
}

const ROLE_COPY: Record<UserRole, { title: string; subtitle: string; icon: React.ReactNode }> = {
  patient: {
    title: 'Patient Portal',
    subtitle:
      'Book outpatient appointments, reschedule or cancel anytime, and control explicit consent for Email, WhatsApp, and automated phone call reminders.',
    icon: <UserPlus size={20} />,
  },
  doctor: {
    title: 'Doctor Schedule Portal',
    subtitle:
      'Role-isolated view of your assigned outpatient schedule. Mark consultations complete to automatically suppress remaining pending reminders.',
    icon: <Stethoscope size={20} />,
  },
  admin: {
    title: 'Hospital Admin Console',
    subtitle:
      'Monitor automated day-of reminder delivery across Email, WhatsApp Business, and Twilio Voice. Inspect real provider readiness, webhooks, and audit logs.',
    icon: <ShieldCheck size={20} />,
  },
};

export function AuthPage({ initialRole, onAuthenticated, onBack }: AuthPageProps) {
  const [role, setRole] = useState<UserRole>(initialRole);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Login fields
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  // Patient registration fields
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('+91');
  const [whatsappNumber, setWhatsappNumber] = useState('');
  const [emailConsent, setEmailConsent] = useState(true);
  const [waConsent, setWaConsent] = useState(false);
  const [callConsent, setCallConsent] = useState(false);

  const switchRole = (next: UserRole) => {
    setRole(next);
    setMode('login');
    setError(null);
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch<{ token: string; user: User }>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password, role }),
      });
      setStoredToken(res.token);
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to sign in.');
    } finally {
      setLoading(false);
    }
  };

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch<{ token: string; user: User }>('/api/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          name,
          email,
          phone,
          whatsapp_number: whatsappNumber || phone,
          password,
          email_consent: emailConsent,
          whatsapp_consent: waConsent,
          phone_call_consent: callConsent,
        }),
      });
      setStoredToken(res.token);
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Registration failed.');
    } finally {
      setLoading(false);
    }
  };

  const fillDevSeed = () => {
    setMode('login');
    setError(null);
    if (role === 'admin') {
      setEmail('admin@meridianhealth.org');
      setPassword('ChangeMeAdmin!2026');
    } else if (role === 'doctor') {
      setEmail('cardiology@meridianhealth.org');
      setPassword('ChangeMeDoctor!2026');
    } else {
      setEmail('aarav.sharma@example.org');
      setPassword('ChangeMePatient!2026');
    }
  };

  const copy = ROLE_COPY[role];

  return (
    <div className="auth-wrapper">
      <div className="auth-side">
        <div>
          <button
            className="btn btn-ghost btn-sm"
            style={{ color: '#cbd5e1', marginBottom: 32, paddingLeft: 0 }}
            onClick={onBack}
          >
            <ArrowLeft size={16} /> Back to Website
          </button>
          <div className="eyebrow" style={{ color: '#5eead4' }}>
            SmartMeet AI · Secure Access
          </div>
          <h2>{copy.title}</h2>
          <p>{copy.subtitle}</p>
        </div>

        <div style={{ marginTop: 40, padding: 18, borderRadius: 12, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.12)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#5eead4', fontSize: '0.84rem', fontWeight: 700, marginBottom: 6 }}>
            <Lock size={14} /> Security & Consent Controls
          </div>
          <p style={{ fontSize: '0.82rem', color: '#cbd5e1' }}>
            Passwords are hashed with scrypt. Sessions use SHA-256 hashed server-side tokens.
            Provider API keys never leave the backend. WhatsApp and voice reminders require explicit
            opt-in consent timestamps.
          </p>
        </div>
      </div>

      <div className="auth-form-pane">
        <div className="auth-card">
          <div className="tabs" style={{ width: '100%', justifyContent: 'space-between' }}>
            {(['patient', 'doctor', 'admin'] as UserRole[]).map((r) => (
              <button
                key={r}
                type="button"
                className={`tab-btn ${role === r ? 'active' : ''}`}
                style={{ flex: 1, justifyContent: 'center', textTransform: 'capitalize' }}
                onClick={() => switchRole(r)}
              >
                {r}
              </button>
            ))}
          </div>

          {role === 'patient' && (
            <div style={{ display: 'flex', gap: 8, marginBottom: 16 }}>
              <button
                type="button"
                className={`btn btn-sm ${mode === 'login' ? 'btn-navy' : 'btn-outline'}`}
                onClick={() => {
                  setMode('login');
                  setError(null);
                }}
              >
                Sign In
              </button>
              <button
                type="button"
                className={`btn btn-sm ${mode === 'register' ? 'btn-navy' : 'btn-outline'}`}
                onClick={() => {
                  setMode('register');
                  setError(null);
                }}
              >
                Register Account
              </button>
            </div>
          )}

          {error && (
            <div className="alert alert-error" style={{ marginBottom: 14 }}>
              {error}
            </div>
          )}

          {mode === 'login' ? (
            <form className="form-grid" onSubmit={handleLogin}>
              <div className="field">
                <label htmlFor="auth-email">Email Address</label>
                <input
                  id="auth-email"
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@hospital.org"
                />
              </div>
              <div className="field">
                <label htmlFor="auth-password">Password</label>
                <div style={{ position: 'relative' }}>
                  <input
                    id="auth-password"
                    type={showPassword ? 'text' : 'password'}
                    required
                    style={{ width: '100%', paddingRight: 42 }}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter password"
                  />
                  <button
                    type="button"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    onClick={() => setShowPassword((v) => !v)}
                    style={{
                      position: 'absolute',
                      right: 10,
                      top: '50%',
                      transform: 'translateY(-50%)',
                      background: 'none',
                      border: 'none',
                      color: '#64748b',
                      cursor: 'pointer',
                    }}
                  >
                    {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                  </button>
                </div>
              </div>
              <button type="submit" className="btn btn-primary" disabled={loading}>
                {loading ? 'Signing in...' : `Sign In to ${role[0].toUpperCase() + role.slice(1)} Portal`}
              </button>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={fillDevSeed}
              >
                Use Development Seed Account ({role})
              </button>
            </form>
          ) : (
            <form className="form-grid" onSubmit={handleRegister}>
              <div className="field">
                <label htmlFor="reg-name">Full Name</label>
                <input
                  id="reg-name"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Meera Krishnan"
                />
              </div>
              <div className="field">
                <label htmlFor="reg-email">Verified Email Address</label>
                <input
                  id="reg-email"
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                />
              </div>
              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="reg-phone">Mobile (E.164)</label>
                  <input
                    id="reg-phone"
                    required
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    placeholder="+919876543210"
                  />
                </div>
                <div className="field">
                  <label htmlFor="reg-wa">WhatsApp (optional)</label>
                  <input
                    id="reg-wa"
                    value={whatsappNumber}
                    onChange={(e) => setWhatsappNumber(e.target.value)}
                    placeholder="Same as mobile"
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="reg-pass">Password (min 8 chars)</label>
                <input
                  id="reg-pass"
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              <div className="field">
                <label>Appointment Reminder Consent (choose channels explicitly)</label>
                <label className="consent-box">
                  <input
                    type="checkbox"
                    checked={emailConsent}
                    onChange={(e) => setEmailConsent(e.target.checked)}
                  />
                  <div>
                    <strong>Email Reminders</strong>
                    <span>Receive appointment-day reminders at your registered email address.</span>
                  </div>
                </label>
                <label className="consent-box">
                  <input
                    type="checkbox"
                    checked={waConsent}
                    onChange={(e) => setWaConsent(e.target.checked)}
                  />
                  <div>
                    <strong>WhatsApp Reminders</strong>
                    <span>Opt in to approved appointment reminder templates on WhatsApp.</span>
                  </div>
                </label>
                <label className="consent-box">
                  <input
                    type="checkbox"
                    checked={callConsent}
                    onChange={(e) => setCallConsent(e.target.checked)}
                  />
                  <div>
                    <strong>Automated Phone Call Reminders</strong>
                    <span>Opt in to receive a short automated reminder call before your visit.</span>
                  </div>
                </label>
              </div>

              <button type="submit" className="btn btn-primary" disabled={loading}>
                {loading ? 'Creating account...' : 'Create Patient Account'}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
