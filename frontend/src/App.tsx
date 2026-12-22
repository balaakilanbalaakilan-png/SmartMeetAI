import React, { useEffect, useState } from 'react';
import { CalendarHeart, LogOut } from 'lucide-react';
import { apiFetch, getStoredToken, setStoredToken } from './lib/api';
import type { HospitalSettings, User, UserRole } from './lib/types';
import { LandingPage } from './pages/LandingPage';
import { AuthPage } from './pages/AuthPage';
import { PatientPortal } from './pages/PatientPortal';
import { DoctorPortal } from './pages/DoctorPortal';
import { AdminPortal } from './pages/AdminPortal';

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [hospital, setHospital] = useState<HospitalSettings | null>(null);
  const [view, setView] = useState<'landing' | 'auth' | 'portal'>('landing');
  const [authRole, setAuthRole] = useState<UserRole>('patient');

  useEffect(() => {
    apiFetch<{ hospitals: HospitalSettings[] }>('/api/hospitals/public')
      .then((res) => {
        if (res.hospitals.length > 0) setHospital(res.hospitals[0]);
      })
      .catch(() => {});

    if (getStoredToken()) {
      apiFetch<{ user: User }>('/api/auth/me')
        .then((res) => {
          setUser(res.user);
          setView('portal');
        })
        .catch(() => setStoredToken(null));
    }
  }, []);

  const openPortal = (role: UserRole) => {
    if (user && user.role === role) {
      setView('portal');
      return;
    }
    setAuthRole(role);
    setView('auth');
  };

  const handleAuthenticated = (authenticatedUser: User) => {
    setUser(authenticatedUser);
    setView('portal');
  };

  const handleLogout = async () => {
    try {
      await apiFetch('/api/auth/logout', { method: 'POST' });
    } catch {
      // ignore logout network errors
    }
    setStoredToken(null);
    setUser(null);
    setView('landing');
  };

  return (
    <div>
      {view !== 'auth' && (
        <header className="navbar">
          <div className="container navbar-inner">
            <button className="brand" onClick={() => setView('landing')}>
              <span className="brand-mark">
                <CalendarHeart size={19} />
              </span>
              SmartMeet AI
            </button>

            {view === 'landing' && (
              <nav className="nav-links" aria-label="Main navigation">
                <a href="#features">Features</a>
                <a href="#how-it-works">How It Works</a>
                <a href="#integration">Architecture</a>
              </nav>
            )}

            <div className="nav-actions">
              {user ? (
                <>
                  <button className="btn btn-outline btn-sm" onClick={() => setView('portal')}>
                    {user.role[0].toUpperCase() + user.role.slice(1)} Portal
                  </button>
                  <button className="btn btn-ghost btn-sm" onClick={handleLogout}>
                    <LogOut size={15} /> Sign Out
                  </button>
                </>
              ) : (
                <>
                  <button className="btn btn-outline btn-sm" onClick={() => openPortal('patient')}>
                    Patient Login
                  </button>
                  <button className="btn btn-navy btn-sm" onClick={() => openPortal('admin')}>
                    Admin Login
                  </button>
                </>
              )}
            </div>
          </div>
        </header>
      )}

      {view === 'landing' && (
        <LandingPage
          onOpenPortal={openPortal}
          defaultTimezone={hospital?.timezone || 'Asia/Kolkata'}
          emailTime={hospital?.email_reminder_time || '08:00'}
          waTime={hospital?.whatsapp_reminder_time || '08:05'}
          callTime={hospital?.call_reminder_time || '08:10'}
        />
      )}

      {view === 'auth' && (
        <AuthPage
          initialRole={authRole}
          onAuthenticated={handleAuthenticated}
          onBack={() => setView('landing')}
        />
      )}

      {view === 'portal' && user?.role === 'patient' && (
        <PatientPortal user={user} hospital={hospital} />
      )}
      {view === 'portal' && user?.role === 'doctor' && <DoctorPortal user={user} />}
      {view === 'portal' && user?.role === 'admin' && <AdminPortal />}
    </div>
  );
}
