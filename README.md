# SmartMeet AI — Automated Patient Appointment Reminder System

Production-ready hospital appointment booking and automated day-of patient reminder platform aligned with the **SmartMeet AI** React/TypeScript/Vite + Python Flask/SQLite architecture.

> **Important transparency note:** External messaging credentials are **not** bundled. Until real API keys are configured in `backend/.env`, the scheduler transparently marks due jobs as `configuration_required` (**Setup Required**) rather than simulating delivery.

---

## Architecture

```
smartmeet-ai/
├── backend/
│   ├── app/
│   │   ├── config.py                # Env-only secrets & non-sensitive provider readiness summary
│   │   ├── db.py                    # SQLite (WAL + FK + indexes) schema & idempotent dev seeding
│   │   ├── security.py              # scrypt auth, hashed sessions, E.164/email validation, PII masking, rate limits, webhook HMAC verifiers
│   │   ├── timezone_utils.py        # DST-safe ZoneInfo appointment-day & late-booking scheduler math
│   │   ├── scheduler.py             # Atomic job claiming, stale-lock recovery, pre-send guards, bounded exponential backoff, retention cleanup
│   │   ├── providers/
│   │   │   ├── email_provider.py    # Real Resend REST API (or SendGrid)
│   │   │   ├── whatsapp_provider.py # Real Meta WhatsApp Business Cloud API templates (or Twilio WhatsApp)
│   │   │   └── voice_provider.py    # Real Twilio Programmable Voice (TwiML TTS + StatusCallback)
│   │   ├── routes_auth.py           # /api/auth/*, /api/doctors, /api/hospitals/public
│   │   ├── routes_appointments.py   # Idempotent booking, reschedule, cancel, complete, /api/patient/preferences
│   │   ├── routes_admin.py          # RBAC admin console, filters, retry/manual send, settings, audit logs
│   │   ├── routes_webhooks.py       # Signed callbacks for Twilio Voice/WhatsApp, Meta WhatsApp, Resend
│   │   ├── worker.py                # Standalone CLI scheduler worker (--once / --cleanup / loop)
│   │   └── main.py                  # Flask app factory & background scheduler thread
│   ├── tests/test_reminders.py      # 12 pytest functions covering all 15 required test scenarios
│   ├── .env.example
│   ├── requirements.txt
│   └── wsgi.py
└── frontend/
    ├── public/favicon.svg
    └── src/
        ├── assets/                  # Generated hospital photography
        ├── components/StatusBadge.tsx
        ├── lib/                     # Typed API client & contracts
        └── pages/
            ├── LandingPage.tsx
            ├── AuthPage.tsx         # Patient / Doctor / Admin portals + explicit consent checkboxes
            ├── PatientPortal.tsx    # Idempotent booking, reschedule/cancel, consent preferences
            ├── DoctorPortal.tsx     # Role-isolated schedule + Mark Completed
            └── AdminPortal.tsx      # Provider readiness, reminder filters, retries, settings, webhooks, audit logs
```

---

## Default Reminder Schedule (Hospital Local Time)

| Channel | Default Local Time | Provider Adapter |
| --- | --- | --- |
| Email | `08:00` | Resend (`EMAIL_PROVIDER=resend`) or SendGrid (`EMAIL_PROVIDER=sendgrid`) |
| WhatsApp | `08:05` | Meta WhatsApp Business Cloud API (`WHATSAPP_PROVIDER=meta`) or Twilio (`WHATSAPP_PROVIDER=twilio`) |
| Automated Phone Call | `08:10` | Twilio Programmable Voice |

All times are configurable per hospital from the Admin Console (`Schedule & Timezone Settings`) using any IANA timezone (default `Asia/Kolkata`). Internally, jobs are stored and queried in **UTC**. Late bookings on the appointment day are automatically adjusted before the appointment start time, and reminders **never** fire after an appointment starts, is cancelled, or is completed.

---

## Local Setup & Run

### 1. Backend (Python 3.12+)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your real provider credentials (or leave blank to verify Setup Required state)
python -m app.main
```

Backend API runs on `http://127.0.0.1:5000`. Health check: `GET /api/health`.

### 2. Frontend (Node 20+)

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

Frontend runs on `http://localhost:5173` and proxies `/api` to `http://127.0.0.1:5000`.

### 3. Automated Tests

```bash
cd backend
.venv/bin/pytest -v
```

> **Test distinction:** The automated pytest suite intercepts outbound HTTP calls with `unittest.mock` routed by provider URL so it verifies scheduling, lifecycle, idempotency, retries, authorization, and webhook signatures **without** sending live messages or incurring carrier charges. Real delivery verification requires valid credentials in `backend/.env` and a live staging test.

### 4. Development Seed Accounts (when `SEED_DEMO_DATA=true`)

| Role | Email | Default Dev Password |
| --- | --- | --- |
| Admin | `admin@meridianhealth.org` | `ChangeMeAdmin!2026` |
| Doctor (Cardiology) | `cardiology@meridianhealth.org` | `ChangeMeDoctor!2026` |
| Patient | `aarav.sharma@example.org` | `ChangeMePatient!2026` |

Change all passwords or set `SEED_DEMO_DATA=false` before exposing any server publicly.

---

## External Provider Setup

### Email (Resend — default)
1. Verify your sending domain DNS records (`SPF`, `DKIM`, `DMARC`) in Resend.
2. Create an API key and set `RESEND_API_KEY` and `EMAIL_FROM` (e.g., `SmartMeet AI <reminders@your-domain.com>`).
3. Add a webhook pointing to `https://<your-api-domain>/api/webhooks/email/resend` subscribing to `email.sent`, `email.delivered`, `email.delivery_delayed`, `email.bounced`, `email.failed`, and copy the signing secret into `RESEND_WEBHOOK_SECRET`.

### WhatsApp Business (Meta Cloud API — default)
1. Create a Meta Business App, add **WhatsApp**, and verify your business phone number.
2. Create and get approval for a Utility message template named `appointment_reminder_day_of` (language `en`) with 6 body variables:
   - `{{1}}` Patient Name
   - `{{2}}` Hospital Name
   - `{{3}}` Doctor Name
   - `{{4}}` Appointment Time + Timezone
   - `{{5}}` Hospital Address
   - `{{6}}` Manage Appointment URL
3. Set `WHATSAPP_META_ACCESS_TOKEN`, `WHATSAPP_META_PHONE_NUMBER_ID`, `WHATSAPP_META_APP_SECRET`, `WHATSAPP_META_VERIFY_TOKEN`, and `WHATSAPP_TEMPLATE_NAME`.
4. Configure webhook URL `https://<your-api-domain>/api/webhooks/whatsapp/meta` and subscribe to `messages`.

*(Alternative: set `WHATSAPP_PROVIDER=twilio` and provide `TWILIO_WHATSAPP_FROM` along with Twilio SID/Auth Token.)*

### Automated Phone Calls (Twilio Programmable Voice)
1. Purchase/verify a voice-capable caller ID number in Twilio (respecting local telecom/DND regulations such as TRAI rules in India or TCPA in the US).
2. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `TWILIO_VOICE_NAME` (default `Polly.Aditi`), and `TWILIO_VOICE_LANGUAGE` (default `en-IN`).
3. Ensure `PUBLIC_API_URL` uses **HTTPS** so Twilio posts `StatusCallback` events to `https://<your-api-domain>/api/webhooks/twilio/voice`.

---

## Production Deployment

1. **Web API:**
   ```bash
   cd backend
   FLASK_ENV=production VERIFY_WEBHOOK_SIGNATURES=true SCHEDULER_ENABLED=false \
     gunicorn -w 2 -b 0.0.0.0:5000 wsgi:app
   ```
2. **Durable Scheduler Worker** (run as a dedicated worker process or every 1 minute via cron / Cloud Scheduler):
   ```bash
   # Continuous worker
   python -m app.worker

   # Or single tick + daily retention cleanup
   python -m app.worker --once --cleanup
   ```
3. **Frontend deployment (Vercel):**
   - Root [vercel.json](vercel.json) builds `frontend/` via `npm --prefix frontend ci && npm --prefix frontend run build`, outputs `frontend/dist`, and configures SPA rewrites (excluding `/api/`).
   - If you prefer setting Vercel **Root Directory** to `frontend`, [frontend/vercel.json](frontend/vercel.json) handles Vite + SPA rewrites automatically.
   - Set **`VITE_API_BASE_URL`** in Vercel Environment Variables to your deployed HTTPS backend origin (e.g., `https://smartmeet-ai-api.onrender.com`) and redeploy.
4. **Backend hosting options:**
   - **Render (1-click Blueprint):** use [render.yaml](render.yaml) (includes persistent SQLite disk at `/data/smartmeet.db` and `ALLOWED_ORIGINS=https://smartmeetai-eight.vercel.app`).
   - **Docker / Cloud Run / Railway:** build [backend/Dockerfile](backend/Dockerfile) or use [backend/Procfile](backend/Procfile) (`gunicorn -w 1 --threads 4 -b 0.0.0.0:$PORT wsgi:app`).
   - `ProxyFix` is enabled in `app/main.py` so Twilio webhook signatures verify against the public HTTPS URL behind reverse proxies.
5. Set `ALLOWED_ORIGINS`, `PUBLIC_APP_URL`, `PUBLIC_API_URL`, and a strong 64-character random `SECRET_KEY`.
6. For multi-instance horizontal scaling beyond single-node SQLite, swap `open_connection()` to PostgreSQL / Cloud SQL or trigger `worker.py --once` via Cloud Scheduler + Cloud Tasks.
