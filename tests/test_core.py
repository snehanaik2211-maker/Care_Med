from datetime import date, datetime, time, timedelta
import pytest

from app import create_app
from auth import hash_password, verify_password, validate_email, validate_phone, normalize_phone
from scheduler import compute_inventory_analytics, check_medication_reminders, check_inventory_and_expiry


@pytest.fixture
def client():
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as c:
        yield c


def test_password_hashing_and_validation():
    hashed = hash_password("CareMed@2026")
    assert hashed != "CareMed@2026"
    assert verify_password(hashed, "CareMed@2026") is True
    assert verify_password(hashed, "wrong-pass") is False

    assert validate_email("admin@gmail.com") is True
    assert validate_email("bad-email") is False
    assert validate_phone("+91 98765-43210") is True
    assert normalize_phone("+91 98765-43210") == "+919876543210"


def test_public_pages_render(client):
    res_home = client.get("/")
    assert res_home.status_code == 200
    assert b"CARE_MED" in res_home.data
    assert b"Administrator Portal" in res_home.data
    assert b"Caretaker Portal" in res_home.data

    res_login = client.get("/login")
    assert res_login.status_code == 200
    assert b"Administrator Login" in res_login.data
    assert b"Caretaker Login" in res_login.data

    res_forgot = client.get("/forgot-password")
    assert res_forgot.status_code == 200
    assert b"Reset Password" in res_forgot.data


def test_unauthenticated_access_blocked(client):
    for path in ["/admin/dashboard", "/admin/residents", "/caretaker/dashboard", "/notifications"]:
        res = client.get(path)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]

    api_res = client.get("/api/notifications/poll")
    assert api_res.status_code == 401


def test_rbac_prevents_caretaker_accessing_admin(client, monkeypatch):
    caretaker_user = {
        "user_id": 2,
        "full_name": "Nurse Maya",
        "email": "maya@gmail.com",
        "phone": "9999999999",
        "role": "caretaker",
        "is_active": 1,
        "advance_reminder_minutes": 15,
        "sound_enabled": 1,
        "popups_enabled": 1,
        "caretaker_id": 10,
        "caretaker_code": "CT-0001",
    }
    monkeypatch.setattr("auth.fetch_one", lambda *args, **kwargs: caretaker_user)

    with client.session_transaction() as sess:
        sess["user_id"] = 2
        sess["role"] = "caretaker"

    res = client.get("/admin/dashboard")
    assert res.status_code == 403
    assert b"Access denied" in res.data

    for admin_post in [
        "/admin/caretakers/add",
        "/admin/residents/add",
        "/admin/medicines/add",
        "/admin/shifts/create",
        "/admin/inventory/add",
    ]:
        blocked = client.post(admin_post, data={})
        assert blocked.status_code == 403


def test_login_role_mismatch_and_success(client, monkeypatch):
    admin_row = {
        "user_id": 1,
        "full_name": "Chief Admin",
        "email": "admin@gmail.com",
        "phone": "9876543210",
        "password_hash": hash_password("Secret123"),
        "role": "admin",
        "is_active": 1,
    }
    monkeypatch.setattr("routes.main_routes.fetch_one", lambda *args, **kwargs: admin_row)

    # Admin trying to sign in under Caretaker Login tab must be rejected
    mismatch = client.post(
        "/login",
        data={"login_role": "caretaker", "identifier": "admin@gmail.com", "password": "Secret123"},
    )
    assert mismatch.status_code == 200
    assert b"Role mismatch" in mismatch.data

    # Correct tab succeeds and redirects to admin dashboard
    ok = client.post(
        "/login",
        data={"login_role": "admin", "identifier": "9876543210", "password": "Secret123"},
    )
    assert ok.status_code == 302
    assert "/admin/dashboard" in ok.headers["Location"]


def test_inventory_analytics_predictions():
    today = date(2026, 12, 11)

    # 1. Low stock & 5-day stockout prediction
    item_low = {
        "inventory_id": 1,
        "quantity": 10,
        "minimum_stock_level": 12,
        "expiry_date": today + timedelta(days=60),
    }
    res1 = compute_inventory_analytics(item_low, avg_daily_consumption=2.0, today=today)
    assert res1["is_low_stock"] is True
    assert res1["days_until_stockout"] == 5.0
    assert res1["is_stockout_warning"] is True
    assert res1["is_expiring_soon"] is False
    assert res1["is_expired"] is False

    # 2. Approaching expiry within 7 days
    item_expiring = {
        "inventory_id": 2,
        "quantity": 50,
        "minimum_stock_level": 10,
        "expiry_date": today + timedelta(days=5),
    }
    res2 = compute_inventory_analytics(item_expiring, avg_daily_consumption=1.0, today=today)
    assert res2["is_expiring_soon"] is True
    assert res2["is_expired"] is False
    assert res2["is_stockout_warning"] is False

    # 3. Expired medicine
    item_expired = {
        "inventory_id": 3,
        "quantity": 20,
        "minimum_stock_level": 5,
        "expiry_date": today - timedelta(days=1),
    }
    res3 = compute_inventory_analytics(item_expired, avg_daily_consumption=0.0, today=today)
    assert res3["is_expired"] is True


def test_scheduler_reminder_windows(monkeypatch):
    created_notifs = []
    updated_missed = []

    monkeypatch.setattr("scheduler.ensure_todays_administration_records", lambda *a, **kw: None)
    monkeypatch.setattr(
        "scheduler.create_notification",
        lambda **kwargs: created_notifs.append(kwargs),
    )
    monkeypatch.setattr(
        "scheduler.notify_caretaker",
        lambda *args, **kwargs: created_notifs.append({"type": args[1], "dedup": kwargs.get("dedup_prefix")}),
    )
    monkeypatch.setattr(
        "scheduler.notify_admins",
        lambda *args, **kwargs: created_notifs.append({"type": args[0], "admin": True, "dedup": kwargs.get("dedup_prefix")}),
    )
    monkeypatch.setattr(
        "scheduler.execute_query",
        lambda sql, params=None: updated_missed.append(params),
    )

    now = datetime(2026, 12, 11, 9, 0, 0)
    pending_rows = [
        # Due in 10 minutes -> upcoming_reminder
        {
            "admin_id": 1,
            "schedule_id": 101,
            "resident_id": 1,
            "medicine_id": 1,
            "caretaker_id": 5,
            "scheduled_time": time(9, 10, 0),
            "status": "Pending",
            "resident_name": "Eleanor Vance",
            "room_number": "101",
            "medicine_name": "Amlodipine 5mg",
            "dosage": "1 tablet",
            "special_instructions": "",
            "caretaker_user_id": 20,
            "advance_minutes": 15,
        },
        # Due right now -> medication_due
        {
            "admin_id": 2,
            "schedule_id": 102,
            "resident_id": 2,
            "medicine_id": 2,
            "caretaker_id": 5,
            "scheduled_time": time(8, 55, 0),
            "status": "Pending",
            "resident_name": "Arthur Pendelton",
            "room_number": "102",
            "medicine_name": "Metformin 500mg",
            "dosage": "1 tablet",
            "special_instructions": "",
            "caretaker_user_id": 20,
            "advance_minutes": 15,
        },
        # Overdue by 45 min (> 30 min grace) -> missed_medication
        {
            "admin_id": 3,
            "schedule_id": 103,
            "resident_id": 3,
            "medicine_id": 3,
            "caretaker_id": 5,
            "scheduled_time": time(8, 15, 0),
            "status": "Pending",
            "resident_name": "Martha Steward",
            "room_number": "103",
            "medicine_name": "Atorvastatin 10mg",
            "dosage": "1 tablet",
            "special_instructions": "",
            "caretaker_user_id": 20,
            "advance_minutes": 15,
        },
    ]
    monkeypatch.setattr("scheduler.fetch_all", lambda *args, **kwargs: pending_rows)

    check_medication_reminders(now=now)

    assert any(n.get("notification_type") == "upcoming_reminder" for n in created_notifs)
    assert any(n.get("notification_type") == "medication_due" for n in created_notifs)
    assert any(n.get("type") == "missed_medication" for n in created_notifs)
    assert (3,) in updated_missed


def test_inventory_scheduler_dispatches_alerts(monkeypatch):
    dispatched = []
    today = date(2026, 12, 11)

    monkeypatch.setattr(
        "scheduler.fetch_all",
        lambda sql, params=None: [
            {
                "inventory_id": 11,
                "inventory_code": "INV-0011",
                "medicine_id": 4,
                "medicine_name": "Aspirin 75mg",
                "quantity": 5,
                "unit": "tablets",
                "batch_number": "B-99",
                "expiry_date": today + timedelta(days=4),
                "minimum_stock_level": 10,
            }
        ] if "FROM medicine_inventory" in sql else [],
    )
    monkeypatch.setattr("scheduler.get_avg_daily_consumption_map", lambda: {11: 1.0})
    monkeypatch.setattr("scheduler.get_scheduled_daily_demand_by_medicine", lambda: {})
    monkeypatch.setattr("scheduler._get_relevant_caretakers_for_medicine", lambda *a: [7])
    monkeypatch.setattr(
        "scheduler.notify_admins",
        lambda ntype, *a, **kw: dispatched.append(("admin", ntype)),
    )
    monkeypatch.setattr(
        "scheduler.notify_caretaker",
        lambda ct_id, ntype, *a, **kw: dispatched.append(("caretaker", ct_id, ntype)),
    )

    check_inventory_and_expiry(today=today)

    assert ("admin", "expiry_warning") in dispatched
    assert ("caretaker", 7, "expiry_warning") in dispatched
    assert ("admin", "low_stock") in dispatched
    assert ("admin", "stockout_prediction") in dispatched


def test_all_jinja_templates_compile():
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    templates = app.jinja_env.list_templates()
    assert len(templates) >= 18
    for tpl_name in templates:
        tpl = app.jinja_env.get_template(tpl_name)
        assert tpl is not None


def test_notification_poll_api_and_preferences(client, monkeypatch):
    user = {
        "user_id": 2,
        "full_name": "Nurse Maya",
        "email": "maya@gmail.com",
        "phone": "9999999999",
        "role": "caretaker",
        "is_active": 1,
        "advance_reminder_minutes": 15,
        "sound_enabled": 1,
        "popups_enabled": 1,
        "caretaker_id": 10,
        "caretaker_code": "CT-0001",
    }
    monkeypatch.setattr("auth.fetch_one", lambda *a, **kw: user)
    monkeypatch.setattr("notifications_service.get_unread_count", lambda uid: 2)
    monkeypatch.setattr("routes.api_routes.get_unread_count", lambda uid: 2)
    monkeypatch.setattr(
        "routes.api_routes.get_user_notifications",
        lambda uid, limit=8: [
            {
                "notification_id": 1,
                "notification_type": "medication_due",
                "title": "Medication Due Now",
                "message": "Room 101 — Amlodipine 5mg",
                "is_read": 0,
                "created_at": datetime(2026, 12, 11, 9, 0),
            }
        ],
    )
    monkeypatch.setattr("routes.api_routes.get_and_mark_unshown_popups", lambda uid: [])
    monkeypatch.setattr("routes.api_routes.execute_query", lambda *a, **kw: 1)

    with client.session_transaction() as sess:
        sess["user_id"] = 2
        sess["role"] = "caretaker"

    poll_res = client.get("/api/notifications/poll")
    assert poll_res.status_code == 200
    data = poll_res.get_json()
    assert data["unread_count"] == 2
    assert data["popups_enabled"] is True
    assert len(data["recent"]) == 1

    pref_res = client.post(
        "/api/preferences",
        json={"advance_reminder_minutes": 10, "sound_enabled": False, "popups_enabled": False},
    )
    assert pref_res.status_code == 200
    assert pref_res.get_json()["advance_reminder_minutes"] == 10
    assert pref_res.get_json()["sound_enabled"] is False
    assert pref_res.get_json()["popups_enabled"] is False

    # When popups_enabled is False, /api/notifications/poll must suppress popups
    user["popups_enabled"] = 0
    poll_off = client.get("/api/notifications/poll")
    assert poll_off.status_code == 200
    assert poll_off.get_json()["popups_enabled"] is False
    assert poll_off.get_json()["popups"] == []


def test_admin_and_caretaker_templates_render_with_mysql_types(client, monkeypatch):
    from decimal import Decimal
    from flask import render_template

    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    sample_date = date(2026, 12, 11)
    sample_dt = datetime(2026, 12, 11, 9, 15)
    sample_td = timedelta(hours=9, minutes=30)

    admin_user = {
        "user_id": 1,
        "full_name": "Chief Admin",
        "email": "admin@gmail.com",
        "phone": "9876543210",
        "role": "admin",
        "is_active": 1,
        "advance_reminder_minutes": 15,
        "sound_enabled": 1,
        "caretaker_id": None,
        "caretaker_code": None,
    }

    with app.test_request_context("/admin/residents"):
        html_res = render_template(
            "admin/residents.html",
            current_user=admin_user,
            unread_notifications_count=1,
            residents=[
                {
                    "resident_id": 1,
                    "resident_code": "RES-0001",
                    "full_name": "Eleanor Vance",
                    "age": 78,
                    "gender": "Female",
                    "room_number": "101",
                    "allergies": "Penicillin",
                    "medical_conditions": "Hypertension",
                    "admission_date": sample_date,
                    "medical_notes": "Check BP",
                    "is_active": 1,
                    "assigned_caretaker_id": 1,
                    "assigned_caretaker_name": "Nurse Maya",
                    "created_at": sample_dt,
                }
            ],
            caretakers=[{"caretaker_id": 1, "caretaker_code": "CT-0001", "full_name": "Nurse Maya"}],
            search="",
            status_filter="all",
            today="2026-12-11",
        )
        assert "2026-12-11" in html_res

    with app.test_request_context("/admin/inventory"):
        html_inv = render_template(
            "admin/inventory.html",
            current_user=admin_user,
            unread_notifications_count=0,
            items=[
                {
                    "inventory_id": 1,
                    "inventory_code": "INV-0001",
                    "medicine_id": 1,
                    "medicine_name": "Amlodipine 5mg",
                    "quantity": Decimal("12.00"),
                    "unit": "tablets",
                    "batch_number": "B-1",
                    "expiry_date": sample_date,
                    "purchase_date": sample_date,
                    "minimum_stock_level": Decimal("15.00"),
                    "supplier_info": "MedSupply",
                    "days_to_expiry": 0,
                    "is_expired": False,
                    "is_expiring_soon": True,
                    "is_low_stock": True,
                    "avg_daily_consumption": 1.5,
                    "days_until_stockout": 8.0,
                    "predicted_stockout_date": sample_date,
                    "is_stockout_warning": False,
                }
            ],
            counts={"all": 1, "low_stock": 1, "expiring": 1, "expired": 0, "stockout": 0},
            filter_type="all",
            transactions=[],
            catalog=[],
            today="2026-12-11",
        )
        assert "Amlodipine 5mg" in html_inv

    with app.test_request_context("/admin/medicines"):
        html_med = render_template(
            "admin/medicines.html",
            current_user=admin_user,
            unread_notifications_count=0,
            schedules=[
                {
                    "schedule_id": 1,
                    "resident_id": 1,
                    "medicine_id": 1,
                    "caretaker_id": 1,
                    "resident_code": "RES-0001",
                    "resident_name": "Eleanor Vance",
                    "room_number": "101",
                    "medicine_code": "MED-0001",
                    "medicine_name": "Amlodipine 5mg",
                    "unit": "tablets",
                    "dosage": "1 tablet",
                    "dosage_units": Decimal("1.00"),
                    "frequency": "Once Daily",
                    "scheduled_time": sample_td,
                    "start_date": sample_date,
                    "end_date": None,
                    "special_instructions": "After breakfast",
                    "is_active": 1,
                    "caretaker_name": "Nurse Maya",
                    "today_status": "Pending",
                    "today_administered_at": None,
                }
            ],
            admin_logs=[],
            residents=[],
            caretakers=[],
            catalog=[],
            today="2026-12-11",
        )
        assert "09:30:00" in html_med



