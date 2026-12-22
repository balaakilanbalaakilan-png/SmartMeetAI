"""Comprehensive automated test suite covering all 15 required reminder scenarios.

NOTE: External HTTP calls (Resend, Meta WhatsApp Cloud API, Twilio Voice/WhatsApp)
are intercepted with unittest.mock routed by provider URL so these tests verify
logic, security, scheduling, retries, idempotency, and webhooks WITHOUT sending
live messages or billing accounts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.main import create_app
from app.scheduler import process_due_reminders
from app.timezone_utils import appointment_local_to_utc, compute_appointment_day_schedule


def _make_response(status_code: int, json_body: dict | None = None, headers: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = json.dumps(json_body or {}).encode("utf-8")
    resp.json.return_value = json_body or {}
    resp.headers = headers or {}
    return resp


def _route_mock_post(email_resp=None, wa_resp=None, voice_resp=None):
    calls: dict[str, list[dict]] = {"email": [], "whatsapp": [], "voice": []}

    def _side_effect(url: str, *args, **kwargs):
        record = {"url": url, "kwargs": kwargs}
        if "resend.com" in url or "sendgrid.com" in url:
            calls["email"].append(record)
            return email_resp or _make_response(200, {"id": "re_default"})
        if "graph.facebook.com" in url or "Messages.json" in url:
            calls["whatsapp"].append(record)
            return wa_resp or _make_response(200, {"messages": [{"id": "wamid.default"}]})
        if "Calls.json" in url:
            calls["voice"].append(record)
            return voice_resp or _make_response(201, {"sid": "CA_default"})
        raise AssertionError(f"Unexpected outbound HTTP URL: {url}")

    return _side_effect, calls


@pytest.fixture
def configured_app(tmp_path):
    db_file = tmp_path / "test_smartmeet.db"
    app = create_app(
        {
            "database_path": str(db_file),
            "scheduler_enabled": False,
            "seed_demo_data": True,
            "verify_webhook_signatures": True,
            "resend_api_key": "re_test_key_123",
            "resend_webhook_secret": "whsec_" + base64.b64encode(b"test_resend_secret_bytes").decode(),
            "email_from": "reminders@smartmeet-test.org",
            "email_provider": "resend",
            "whatsapp_provider": "meta",
            "whatsapp_meta_access_token": "meta_test_token",
            "whatsapp_meta_phone_number_id": "1234567890",
            "whatsapp_meta_app_secret": "meta_app_secret",
            "whatsapp_meta_verify_token": "verify_tok_123",
            "whatsapp_template_name": "appointment_reminder_day_of",
            "twilio_account_sid": "ACtest0000000000000000000000000000",
            "twilio_auth_token": "twilio_test_auth_token",
            "twilio_from_number": "+15550001111",
            "public_api_url": "https://api.smartmeet-test.org",
            "retry_base_seconds": 60,
            "retry_max_seconds": 600,
        }
    )
    return app


def _login(client, email: str, password: str, role: str) -> str:
    res = client.post("/api/auth/login", json={"email": email, "password": password, "role": role})
    assert res.status_code == 200, res.get_json()
    return res.get_json()["token"]


def _book_appointment(client, token: str, *, date_str: str, time_str: str = "14:00", tz: str = "Asia/Kolkata", idem_key: str = "idem-test-1"):
    res = client.post(
        "/api/appointments",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "idempotency_key": idem_key,
            "doctor_id": "usr_doc_cardio",
            "appointment_date": date_str,
            "appointment_time": time_str,
            "timezone": tz,
        },
    )
    assert res.status_code in (200, 201), res.get_json()
    return res.get_json()


def _clear_seed_appointments(app):
    from app.db import open_connection
    conn = open_connection(app.config["SMARTMEET_SETTINGS"].database_path)
    conn.execute("DELETE FROM appointments")
    conn.commit()
    conn.close()


def _future_date_str(days: int = 5) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


# ---------------------------------------------------------------------------
# 1. Confirmed appointment schedules all enabled reminder channels (+ idempotent booking)
# ---------------------------------------------------------------------------
def test_01_confirmed_appointment_schedules_all_enabled_channels(configured_app):
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    body = _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-book-01")
    appt = body["appointment"]
    assert appt["status"] == "confirmed"
    by_ch = {r["channel"]: r for r in appt["reminders"]}
    assert set(by_ch.keys()) == {"email", "whatsapp", "phone_call"}
    assert all(r["status"] == "scheduled" for r in by_ch.values())
    assert "08:00" in by_ch["email"]["scheduled_local_display"]
    assert "08:05" in by_ch["whatsapp"]["scheduled_local_display"]
    assert "08:10" in by_ch["phone_call"]["scheduled_local_display"]

    dup = _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-book-01")
    assert dup["deduplicated"] is True
    assert dup["appointment"]["id"] == appt["id"]


# ---------------------------------------------------------------------------
# 2, 3, 4. Email, WhatsApp, and Voice reminders invoke configured real providers
# ---------------------------------------------------------------------------
def test_02_03_04_email_whatsapp_and_voice_dispatch_to_providers(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-send-234")
    due_now = appointment_local_to_utc(d, "08:15", "Asia/Kolkata")

    side_effect, calls = _route_mock_post(
        email_resp=_make_response(200, {"id": "re_msg_001"}),
        wa_resp=_make_response(200, {"messages": [{"id": "wamid.001"}]}),
        voice_resp=_make_response(201, {"sid": "CA000111222"}),
    )
    with patch("requests.post", side_effect=side_effect):
        results = process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )

    assert len(results) == 3
    assert all(r["status"] == "accepted" for r in results)

    email_json = calls["email"][0]["kwargs"]["json"]
    assert email_json["to"] == ["aarav.sharma@example.org"]
    assert "Reminder: Your Hospital Appointment Today" in email_json["subject"]

    wa_json = calls["whatsapp"][0]["kwargs"]["json"]
    assert wa_json["type"] == "template"
    assert wa_json["template"]["name"] == "appointment_reminder_day_of"
    assert wa_json["to"] == "919800001101"

    voice_data = dict(calls["voice"][0]["kwargs"]["data"])
    assert voice_data["To"] == "+919800001101"
    assert voice_data["From"] == "+15550001111"
    assert "Meridian Medical Center" in voice_data["Twiml"]
    assert "Dr. Ananya Rao" in voice_data["Twiml"]
    assert voice_data["StatusCallback"] == "https://api.smartmeet-test.org/api/webhooks/twilio/voice"


# ---------------------------------------------------------------------------
# 5. Cancelled appointment does not receive reminders
# ---------------------------------------------------------------------------
def test_05_cancelled_appointment_sends_no_reminders(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    appt = _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-cancel-05")["appointment"]

    c_res = client.post(
        f"/api/appointments/{appt['id']}/cancel",
        headers={"Authorization": f"Bearer {token}"},
        json={"reason": "travel"},
    )
    assert c_res.status_code == 200
    assert c_res.get_json()["cancelled_jobs"] == 3

    due_now = appointment_local_to_utc(d, "08:30", "Asia/Kolkata")
    side_effect, calls = _route_mock_post()
    with patch("requests.post", side_effect=side_effect):
        results = process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )
    assert sum(len(v) for v in calls.values()) == 0
    assert len(results) == 0


# ---------------------------------------------------------------------------
# 6. Rescheduled appointment uses only the new schedule
# ---------------------------------------------------------------------------
def test_06_rescheduled_appointment_cancels_old_and_uses_new_schedule(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    old_d = _future_date_str(5)
    new_d = _future_date_str(9)
    appt = _book_appointment(client, token, date_str=old_d, time_str="14:00", idem_key="idem-resch-06")["appointment"]

    r_res = client.post(
        f"/api/appointments/{appt['id']}/reschedule",
        headers={"Authorization": f"Bearer {token}"},
        json={"appointment_date": new_d, "appointment_time": "16:00"},
    )
    assert r_res.status_code == 200
    assert r_res.get_json()["cancelled_stale_jobs"] == 3
    updated = r_res.get_json()["appointment"]
    assert updated["reminder_schedule_version"] == 2
    assert all(new_d in r["scheduled_local_display"] for r in updated["reminders"])

    old_due = appointment_local_to_utc(old_d, "08:30", "Asia/Kolkata")
    side_effect, calls = _route_mock_post()
    with patch("requests.post", side_effect=side_effect):
        process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=old_due,
        )
    assert sum(len(v) for v in calls.values()) == 0


# ---------------------------------------------------------------------------
# 7. Disabled notification channels are skipped
# ---------------------------------------------------------------------------
def test_07_disabled_notification_channels_are_skipped(configured_app):
    client = configured_app.test_client()
    token = _login(client, "kavya.reddy@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(6)
    appt = _book_appointment(client, token, date_str=d, time_str="15:00", idem_key="idem-skip-07")["appointment"]
    by_ch = {r["channel"]: r for r in appt["reminders"]}
    assert by_ch["email"]["status"] == "scheduled"
    assert by_ch["whatsapp"]["status"] == "scheduled"
    assert by_ch["phone_call"]["status"] == "skipped"


# ---------------------------------------------------------------------------
# 8. Duplicate scheduler execution does not duplicate notifications
# ---------------------------------------------------------------------------
def test_08_duplicate_scheduler_execution_is_idempotent(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-dup-08")
    due_now = appointment_local_to_utc(d, "08:15", "Asia/Kolkata")

    side_effect, calls = _route_mock_post()
    with patch("requests.post", side_effect=side_effect):
        first = process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )
        second = process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )
    assert len(first) == 3
    assert len(second) == 0
    assert len(calls["email"]) == 1
    assert len(calls["whatsapp"]) == 1
    assert len(calls["voice"]) == 1


# ---------------------------------------------------------------------------
# 9. Transient provider failures retry with bounded exponential backoff
# ---------------------------------------------------------------------------
def test_09_provider_failures_retry_within_limits(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    appt = _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-retry-09")["appointment"]
    due_now = appointment_local_to_utc(d, "08:15", "Asia/Kolkata")

    side_effect, _ = _route_mock_post(
        email_resp=_make_response(503, {"message": "upstream down"}),
        wa_resp=_make_response(400, {"error": {"message": "bad template"}}),
        voice_resp=_make_response(201, {"sid": "CA_OK"}),
    )
    with patch("requests.post", side_effect=side_effect):
        res = process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )

    by_id = {r["id"]: r for r in res}
    jobs = {j["channel"]: j for j in appt["reminders"]}
    assert by_id[jobs["email"]["id"]]["status"] == "failed"
    assert by_id[jobs["email"]["id"]]["transient"] is True
    assert by_id[jobs["email"]["id"]]["next_retry_at_utc"] is not None
    # Permanent HTTP 400 MUST NOT schedule a retry
    assert by_id[jobs["whatsapp"]["id"]]["status"] == "failed"
    assert by_id[jobs["whatsapp"]["id"]]["transient"] is False
    assert by_id[jobs["whatsapp"]["id"]]["next_retry_at_utc"] is None
    # Voice succeeded
    assert by_id[jobs["phone_call"]["id"]]["status"] == "accepted"


# ---------------------------------------------------------------------------
# 10. Invalid / missing provider credentials report configuration_required
# ---------------------------------------------------------------------------
def test_10_unconfigured_providers_report_setup_required(tmp_path):
    app = create_app(
        {
            "database_path": str(tmp_path / "unconfigured.db"),
            "scheduler_enabled": False,
            "seed_demo_data": True,
            "resend_api_key": "",
            "email_from": "",
            "whatsapp_meta_access_token": "",
            "whatsapp_meta_phone_number_id": "",
            "twilio_account_sid": "",
            "twilio_auth_token": "",
            "twilio_from_number": "",
        }
    )
    _clear_seed_appointments(app)
    client = app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-unconf-10")
    due_now = appointment_local_to_utc(d, "08:15", "Asia/Kolkata")

    res = process_due_reminders(app.config["SMARTMEET_SETTINGS"].database_path, app.config["SMARTMEET_SETTINGS"], now_utc=due_now)
    assert len(res) == 3
    assert all(r["status"] == "configuration_required" for r in res)


# ---------------------------------------------------------------------------
# 11. Timezone & DST transition handling
# ---------------------------------------------------------------------------
def test_11_timezone_and_dst_transitions():
    plan_edt = compute_appointment_day_schedule(
        appt_date="2026-03-09",
        appt_time="14:00",
        tz_name="America/New_York",
        email_time="08:00",
        whatsapp_time="08:05",
        call_time="08:10",
        enabled_channels={"email": True, "whatsapp": True, "phone_call": True},
        now_utc=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc),
    )
    assert plan_edt[0].scheduled_at_utc.hour == 12
    assert "EDT" in plan_edt[0].scheduled_local_display

    plan_est = compute_appointment_day_schedule(
        appt_date="2026-01-15",
        appt_time="14:00",
        tz_name="America/New_York",
        email_time="08:00",
        whatsapp_time="08:05",
        call_time="08:10",
        enabled_channels={"email": True, "whatsapp": True, "phone_call": True},
        now_utc=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
    )
    assert plan_est[0].scheduled_at_utc.hour == 13
    assert "EST" in plan_est[0].scheduled_local_display


# ---------------------------------------------------------------------------
# 12. Late bookings never produce reminders after appointment start
# ---------------------------------------------------------------------------
def test_12_late_bookings_never_send_after_start():
    appt_start = datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc)
    past_plan = compute_appointment_day_schedule(
        appt_date="2026-05-10",
        appt_time="10:00",
        tz_name="UTC",
        email_time="08:00",
        whatsapp_time="08:05",
        call_time="08:10",
        enabled_channels={"email": True, "whatsapp": True, "phone_call": True},
        now_utc=appt_start + timedelta(minutes=1),
    )
    assert all(p.status == "skipped" for p in past_plan)

    late_plan = compute_appointment_day_schedule(
        appt_date="2026-05-10",
        appt_time="10:00",
        tz_name="UTC",
        email_time="08:00",
        whatsapp_time="08:05",
        call_time="08:10",
        enabled_channels={"email": True, "whatsapp": True, "phone_call": True},
        now_utc=datetime(2026, 5, 10, 9, 30, tzinfo=timezone.utc),
    )
    for p in late_plan:
        assert p.status == "scheduled"
        assert p.scheduled_at_utc < appt_start


# ---------------------------------------------------------------------------
# 13. Unauthorized users cannot access admin reminders or trigger notifications
# ---------------------------------------------------------------------------
def test_13_unauthorized_users_blocked_from_admin_endpoints(configured_app):
    client = configured_app.test_client()
    assert client.get("/api/admin/reminders").status_code == 401
    pat_token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    assert client.get("/api/admin/reminders", headers={"Authorization": f"Bearer {pat_token}"}).status_code == 403
    assert client.post("/api/admin/scheduler/tick", headers={"Authorization": f"Bearer {pat_token}"}).status_code == 403
    doc_token = _login(client, "cardiology@meridianhealth.org", "ChangeMeDoctor!2026", "doctor")
    assert client.get("/api/admin/reminders", headers={"Authorization": f"Bearer {doc_token}"}).status_code == 403


# ---------------------------------------------------------------------------
# 14 & 15. Webhook signatures verified & delivery status updates processed
# ---------------------------------------------------------------------------
def test_14_15_webhook_signature_verification_and_status_updates(configured_app):
    _clear_seed_appointments(configured_app)
    client = configured_app.test_client()
    token = _login(client, "aarav.sharma@example.org", "ChangeMePatient!2026", "patient")
    d = _future_date_str(5)
    _book_appointment(client, token, date_str=d, time_str="14:00", idem_key="idem-wh-1415")
    due_now = appointment_local_to_utc(d, "08:15", "Asia/Kolkata")

    side_effect, _ = _route_mock_post(
        email_resp=_make_response(200, {"id": "re_wh_1"}),
        wa_resp=_make_response(200, {"messages": [{"id": "wamid.wh_1"}]}),
        voice_resp=_make_response(201, {"sid": "CA_WH_1"}),
    )
    with patch("requests.post", side_effect=side_effect):
        process_due_reminders(
            configured_app.config["SMARTMEET_SETTINGS"].database_path,
            configured_app.config["SMARTMEET_SETTINGS"],
            now_utc=due_now,
        )

    assert client.post("/api/webhooks/twilio/voice", data={"CallSid": "CA_WH_1", "CallStatus": "completed"}).status_code == 403
    assert client.post("/api/webhooks/whatsapp/meta", json={"entry": []}, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 403
    assert client.post("/api/webhooks/email/resend", json={"type": "email.delivered"}, headers={"svix-id": "1", "svix-timestamp": str(int(time.time())), "svix-signature": "v1,bad"}).status_code == 403

    meta_body = json.dumps({
        "entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.wh_1", "status": "delivered"}]}}]}]
    }).encode("utf-8")
    meta_sig = "sha256=" + hmac.new(b"meta_app_secret", meta_body, hashlib.sha256).hexdigest()
    m_res = client.post(
        "/api/webhooks/whatsapp/meta",
        data=meta_body,
        content_type="application/json",
        headers={"X-Hub-Signature-256": meta_sig},
    )
    assert m_res.status_code == 200
    assert m_res.get_json()["updates"][0]["status"] == "delivered"

    tw_params = {"CallSid": "CA_WH_1", "CallStatus": "completed"}
    tw_url = "http://localhost/api/webhooks/twilio/voice"
    tw_payload = tw_url + "CallSidCA_WH_1CallStatuscompleted"
    tw_sig = base64.b64encode(hmac.new(b"twilio_test_auth_token", tw_payload.encode(), hashlib.sha1).digest()).decode()
    t_res = client.post("/api/webhooks/twilio/voice", data=tw_params, headers={"X-Twilio-Signature": tw_sig})
    assert t_res.status_code == 200
    assert t_res.get_json()["updated"]["status"] == "completed"

    resend_body = json.dumps({"type": "email.delivered", "data": {"email_id": "re_wh_1"}}).encode("utf-8")
    svix_id = "msg_test_123"
    svix_ts = str(int(time.time()))
    secret_bytes = b"test_resend_secret_bytes"
    signed = f"{svix_id}.{svix_ts}.{resend_body.decode('utf-8')}".encode("utf-8")
    svix_sig = "v1," + base64.b64encode(hmac.new(secret_bytes, signed, hashlib.sha256).digest()).decode()
    r_res = client.post(
        "/api/webhooks/email/resend",
        data=resend_body,
        content_type="application/json",
        headers={"svix-id": svix_id, "svix-timestamp": svix_ts, "svix-signature": svix_sig},
    )
    assert r_res.status_code == 200
    assert r_res.get_json()["updated"]["status"] == "delivered"

    admin_tok = _login(client, "admin@meridianhealth.org", "ChangeMeAdmin!2026", "admin")
    adm_res = client.get("/api/admin/reminders?filter=delivered", headers={"Authorization": f"Bearer {admin_tok}"})
    assert adm_res.status_code == 200
    matched = [a for a in adm_res.get_json()["appointments"] if a["appointment_date"] == d]
    assert len(matched) == 1
    assert matched[0]["channels"]["email"]["status"] == "delivered"
    assert matched[0]["channels"]["whatsapp"]["status"] == "delivered"
    assert matched[0]["channels"]["phone_call"]["status"] == "completed"


# ---------------------------------------------------------------------------
# 16. Admin retry, manual remind, settings validation, register & complete lifecycle
# ---------------------------------------------------------------------------
def test_16_admin_retry_manual_remind_settings_register_and_complete(configured_app):
    client = configured_app.test_client()

    # Patient registration + duplicate email guard (409)
    reg_payload = {
        "name": "Meera Test",
        "email": "meera.test@example.org",
        "phone": "+919876543219",
        "password": "StrongPassword!123",
        "email_consent": True,
        "whatsapp_consent": True,
        "phone_call_consent": False,
    }
    r1 = client.post("/api/auth/register", json=reg_payload)
    assert r1.status_code == 201, r1.get_json()
    pat_tok = r1.get_json()["token"]
    r2 = client.post("/api/auth/register", json=reg_payload)
    assert r2.status_code == 409

    # Book appointment
    d = _future_date_str(4)
    appt = _book_appointment(client, pat_tok, date_str=d, time_str="15:00", idem_key="idem-reg-16")["appointment"]
    email_job = next(r for r in appt["reminders"] if r["channel"] == "email")

    # Admin retry & manual remind (regression test for SQLite nested-transaction 500 bug!)
    admin_tok = _login(client, "admin@meridianhealth.org", "ChangeMeAdmin!2026", "admin")
    side_effect, calls = _route_mock_post(email_resp=_make_response(200, {"id": "re_manual_16"}))
    with patch("requests.post", side_effect=side_effect):
        retry_res = client.post(
            f"/api/admin/reminders/{email_job['id']}/retry",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert retry_res.status_code == 200, retry_res.get_json()
        assert retry_res.get_json()["result"]["status"] == "accepted"

        # Manual remind on a channel with no prior job or existing job must return 200, never 500
        remind_res = client.post(
            f"/api/admin/appointments/{appt['id']}/remind",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"channel": "phone_call"},
        )
        assert remind_res.status_code == 200, remind_res.get_json()
        # Patient did NOT consent to phone calls -> must skip!
        assert remind_res.get_json()["result"]["status"] == "skipped"

    assert len(calls["email"]) == 1
    assert len(calls["voice"]) == 0

    # Admin reminders response includes counts.all
    rem_list = client.get("/api/admin/reminders?filter=pending", headers={"Authorization": f"Bearer {admin_tok}"})
    assert rem_list.status_code == 200
    assert rem_list.get_json()["counts"]["all"] >= 1

    # Invalid integer setting returns HTTP 400 instead of 500
    bad_set = client.put(
        "/api/admin/settings",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "timezone": "Asia/Kolkata",
            "email_reminder_time": "08:00",
            "whatsapp_reminder_time": "08:05",
            "call_reminder_time": "08:10",
            "min_lead_minutes": "not-a-number",
        },
    )
    assert bad_set.status_code == 400

    # Doctor marks visit completed -> remaining pending jobs cancelled
    doc_tok = _login(client, "cardiology@meridianhealth.org", "ChangeMeDoctor!2026", "doctor")
    comp = client.post(
        f"/api/appointments/{appt['id']}/complete",
        headers={"Authorization": f"Bearer {doc_tok}"},
    )
    assert comp.status_code == 200
    assert comp.get_json()["appointment"]["status"] == "completed"
