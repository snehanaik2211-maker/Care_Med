from datetime import date, datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash
from auth import role_required, get_current_user, hash_password, validate_email, validate_phone, normalize_phone
from db import fetch_all, fetch_one, execute_query, get_db_cursor, generate_code
from notifications_service import notify_caretaker
from scheduler import (
    ensure_todays_administration_records,
    check_inventory_and_expiry,
    compute_inventory_analytics,
    get_avg_daily_consumption_map,
    get_scheduled_daily_demand_by_medicine,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    today = date.today()
    ensure_todays_administration_records(today)

    stats = {
        "total_residents": fetch_one("SELECT COUNT(*) AS cnt FROM residents WHERE is_active = 1")["cnt"],
        "total_caretakers": fetch_one("SELECT COUNT(*) AS cnt FROM caretakers WHERE is_active = 1")["cnt"],
        "total_medicines": fetch_one("SELECT COUNT(*) AS cnt FROM medicines")["cnt"],
        "active_schedules": fetch_one("SELECT COUNT(*) AS cnt FROM medication_schedules WHERE is_active = 1")["cnt"],
        "low_stock_count": fetch_one(
            "SELECT COUNT(*) AS cnt FROM medicine_inventory WHERE quantity <= minimum_stock_level"
        )["cnt"],
        "expiring_soon_count": fetch_one(
            """
            SELECT COUNT(*) AS cnt FROM medicine_inventory
            WHERE expiry_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)
            """
        )["cnt"],
        "expired_count": fetch_one(
            "SELECT COUNT(*) AS cnt FROM medicine_inventory WHERE expiry_date < CURDATE()"
        )["cnt"],
        "today_schedules_count": fetch_one(
            "SELECT COUNT(*) AS cnt FROM medication_administration WHERE scheduled_date = CURDATE()"
        )["cnt"],
        "pending_tasks_count": fetch_one(
            "SELECT COUNT(*) AS cnt FROM medication_administration WHERE scheduled_date = CURDATE() AND status = 'Pending'"
        )["cnt"],
        "missed_records_count": fetch_one(
            "SELECT COUNT(*) AS cnt FROM medication_administration WHERE scheduled_date = CURDATE() AND status = 'Missed'"
        )["cnt"],
    }

    today_schedules = fetch_all(
        """
        SELECT ma.admin_id, ma.scheduled_time, ma.status, ma.administered_at,
               r.resident_code, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage,
               u.full_name AS caretaker_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretakers c ON c.caretaker_id = ma.caretaker_id
        LEFT JOIN users u ON u.user_id = c.user_id
        WHERE ma.scheduled_date = CURDATE()
        ORDER BY ma.scheduled_time ASC
        LIMIT 12
        """
    )

    missed_records = fetch_all(
        """
        SELECT ma.admin_id, ma.scheduled_date, ma.scheduled_time,
               r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage,
               u.full_name AS caretaker_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretakers c ON c.caretaker_id = ma.caretaker_id
        LEFT JOIN users u ON u.user_id = c.user_id
        WHERE ma.status = 'Missed'
        ORDER BY ma.scheduled_date DESC, ma.scheduled_time DESC
        LIMIT 8
        """
    )

    current_shifts = fetch_all(
        """
        SELECT sa.shift_assignment_id, sa.shift_date,
               s.shift_name, s.shift_type, s.start_time, s.end_time,
               u.full_name AS caretaker_name, c.caretaker_code,
               (SELECT GROUP_CONCAT(CONCAT(r.full_name, ' (Rm ', r.room_number, ')') SEPARATOR ', ')
                FROM caretaker_residents cr
                JOIN residents r ON r.resident_id = cr.resident_id
                WHERE cr.caretaker_id = c.caretaker_id AND cr.is_active = 1 AND r.is_active = 1) AS assigned_residents
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        JOIN caretakers c ON c.caretaker_id = sa.caretaker_id
        JOIN users u ON u.user_id = c.user_id
        WHERE sa.shift_date = CURDATE()
        ORDER BY s.start_time ASC, u.full_name ASC
        """
    )

    inventory_alerts = fetch_all(
        """
        SELECT inventory_id, inventory_code, medicine_name, quantity, unit,
               minimum_stock_level, expiry_date, batch_number
        FROM medicine_inventory
        WHERE quantity <= minimum_stock_level
           OR expiry_date <= DATE_ADD(CURDATE(), INTERVAL 7 DAY)
        ORDER BY expiry_date ASC, quantity ASC
        LIMIT 10
        """
    )

    return render_template(
        "admin/dashboard.html",
        stats=stats,
        today_schedules=today_schedules,
        missed_records=missed_records,
        current_shifts=current_shifts,
        inventory_alerts=inventory_alerts,
        today=today,
    )


# -------------------- RESIDENT MANAGEMENT --------------------
@admin_bp.route("/residents")
@role_required("admin")
def residents():
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "all")

    query = """
        SELECT r.*,
               (SELECT cr.caretaker_id FROM caretaker_residents cr
                WHERE cr.resident_id = r.resident_id AND cr.is_active = 1
                ORDER BY cr.assigned_at DESC LIMIT 1) AS assigned_caretaker_id,
               (SELECT u.full_name FROM caretaker_residents cr
                JOIN caretakers c ON c.caretaker_id = cr.caretaker_id
                JOIN users u ON u.user_id = c.user_id
                WHERE cr.resident_id = r.resident_id AND cr.is_active = 1
                ORDER BY cr.assigned_at DESC LIMIT 1) AS assigned_caretaker_name
        FROM residents r
        WHERE 1=1
    """
    params = []
    if search:
        like = f"%{search}%"
        query += " AND (r.full_name LIKE %s OR r.room_number LIKE %s OR r.resident_code LIKE %s)"
        params.extend([like, like, like])
    if status_filter == "active":
        query += " AND r.is_active = 1"
    elif status_filter == "inactive":
        query += " AND r.is_active = 0"
    query += " ORDER BY r.is_active DESC, r.room_number ASC, r.full_name ASC"

    resident_list = fetch_all(query, tuple(params))
    caretakers_list = fetch_all(
        """
        SELECT c.caretaker_id, c.caretaker_code, u.full_name
        FROM caretakers c
        JOIN users u ON u.user_id = c.user_id
        WHERE c.is_active = 1 AND u.is_active = 1
        ORDER BY u.full_name ASC
        """
    )
    return render_template(
        "admin/residents.html",
        residents=resident_list,
        caretakers=caretakers_list,
        search=search,
        status_filter=status_filter,
        today=date.today().isoformat(),
    )


@admin_bp.route("/residents/add", methods=["POST"])
@role_required("admin")
def add_resident():
    full_name = request.form.get("full_name", "").strip()
    age_raw = request.form.get("age", "").strip()
    gender = request.form.get("gender", "").strip()
    room_number = request.form.get("room_number", "").strip()
    allergies = request.form.get("allergies", "").strip()
    medical_conditions = request.form.get("medical_conditions", "").strip()
    admission_date = request.form.get("admission_date", "").strip() or date.today().isoformat()
    medical_notes = request.form.get("medical_notes", "").strip()
    caretaker_id = request.form.get("caretaker_id", "").strip()

    if not all([full_name, age_raw, gender, room_number]):
        flash("Full name, age, gender, and room number are required.", "danger")
        return redirect(url_for("admin.residents"))

    try:
        age = int(age_raw)
        if age < 1 or age > 130:
            raise ValueError()
    except ValueError:
        flash("Please enter a valid age.", "danger")
        return redirect(url_for("admin.residents"))

    resident_code = generate_code("residents", "resident_id", "resident_code", "RES")
    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute(
            """
            INSERT INTO residents
                (resident_code, full_name, age, gender, room_number, allergies, medical_conditions, admission_date, medical_notes, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
            """,
            (resident_code, full_name, age, gender, room_number, allergies, medical_conditions, admission_date, medical_notes),
        )
        resident_id = cursor.lastrowid
        if caretaker_id:
            cursor.execute(
                """
                INSERT INTO caretaker_residents (caretaker_id, resident_id, is_active)
                VALUES (%s, %s, 1)
                """,
                (int(caretaker_id), resident_id),
            )

    if caretaker_id:
        notify_caretaker(
            int(caretaker_id),
            "resident_assigned",
            f"New Resident Assigned: {full_name}",
            f"{full_name} ({resident_code}, Room {room_number}) has been assigned to your care.",
            "resident",
            resident_id,
        )

    flash(f"Resident {full_name} ({resident_code}) added successfully.", "success")
    return redirect(url_for("admin.residents"))


@admin_bp.route("/residents/<int:resident_id>/edit", methods=["POST"])
@role_required("admin")
def edit_resident(resident_id):
    full_name = request.form.get("full_name", "").strip()
    age_raw = request.form.get("age", "").strip()
    gender = request.form.get("gender", "").strip()
    room_number = request.form.get("room_number", "").strip()
    allergies = request.form.get("allergies", "").strip()
    medical_conditions = request.form.get("medical_conditions", "").strip()
    admission_date = request.form.get("admission_date", "").strip()
    medical_notes = request.form.get("medical_notes", "").strip()
    new_caretaker_id = request.form.get("caretaker_id", "").strip()

    if not all([full_name, age_raw, gender, room_number, admission_date]):
        flash("Please complete all required resident fields.", "danger")
        return redirect(url_for("admin.residents"))

    try:
        age = int(age_raw)
    except ValueError:
        flash("Invalid age provided.", "danger")
        return redirect(url_for("admin.residents"))

    existing_assign = fetch_one(
        "SELECT caretaker_id FROM caretaker_residents WHERE resident_id = %s AND is_active = 1 LIMIT 1",
        (resident_id,),
    )
    old_caretaker_id = existing_assign["caretaker_id"] if existing_assign else None

    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute(
            """
            UPDATE residents
            SET full_name = %s, age = %s, gender = %s, room_number = %s,
                allergies = %s, medical_conditions = %s, admission_date = %s, medical_notes = %s
            WHERE resident_id = %s
            """,
            (full_name, age, gender, room_number, allergies, medical_conditions, admission_date, medical_notes, resident_id),
        )
        cursor.execute("UPDATE caretaker_residents SET is_active = 0 WHERE resident_id = %s", (resident_id,))
        if new_caretaker_id:
            ct_int = int(new_caretaker_id)
            cursor.execute(
                """
                INSERT INTO caretaker_residents (caretaker_id, resident_id, is_active)
                VALUES (%s, %s, 1)
                ON DUPLICATE KEY UPDATE is_active = 1, assigned_at = CURRENT_TIMESTAMP
                """,
                (ct_int, resident_id),
            )

    if new_caretaker_id and str(old_caretaker_id or "") != str(new_caretaker_id):
        notify_caretaker(
            int(new_caretaker_id),
            "resident_assigned",
            f"Resident Assigned: {full_name}",
            f"{full_name} (Room {room_number}) has been assigned to you.",
            "resident",
            resident_id,
        )

    flash("Resident details updated.", "success")
    return redirect(url_for("admin.residents"))


@admin_bp.route("/residents/<int:resident_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_resident(resident_id):
    res = fetch_one("SELECT full_name, is_active FROM residents WHERE resident_id = %s", (resident_id,))
    if not res:
        flash("Resident not found.", "danger")
        return redirect(url_for("admin.residents"))
    new_status = 0 if res["is_active"] else 1
    execute_query("UPDATE residents SET is_active = %s WHERE resident_id = %s", (new_status, resident_id))
    state_label = "activated" if new_status else "deactivated"
    flash(f"Resident {res['full_name']} {state_label}.", "info")
    return redirect(url_for("admin.residents"))


@admin_bp.route("/residents/<int:resident_id>/delete", methods=["POST"])
@role_required("admin")
def delete_resident(resident_id):
    res = fetch_one("SELECT full_name FROM residents WHERE resident_id = %s", (resident_id,))
    if not res:
        flash("Resident not found.", "danger")
        return redirect(url_for("admin.residents"))
    execute_query("DELETE FROM residents WHERE resident_id = %s", (resident_id,))
    flash(f"Resident {res['full_name']} removed permanently.", "info")
    return redirect(url_for("admin.residents"))


# -------------------- CARETAKER MANAGEMENT --------------------
@admin_bp.route("/caretakers")
@role_required("admin")
def caretakers():
    caretaker_list = fetch_all(
        """
        SELECT c.caretaker_id, c.caretaker_code, c.qualification, c.emergency_contact, c.is_active,
               u.user_id, u.full_name, u.email, u.phone,
               (SELECT GROUP_CONCAT(CONCAT(s.shift_name, ' (', DATE_FORMAT(sa.shift_date, '%b %d'), ')')
                        ORDER BY sa.shift_date ASC SEPARATOR ', ')
                FROM shift_assignments sa
                JOIN shifts s ON s.shift_id = sa.shift_id
                WHERE sa.caretaker_id = c.caretaker_id AND sa.shift_date >= CURDATE()
                LIMIT 3) AS upcoming_shifts,
               (SELECT GROUP_CONCAT(CONCAT(r.full_name, ' (Rm ', r.room_number, ')') SEPARATOR ', ')
                FROM caretaker_residents cr
                JOIN residents r ON r.resident_id = cr.resident_id
                WHERE cr.caretaker_id = c.caretaker_id AND cr.is_active = 1 AND r.is_active = 1) AS assigned_residents,
               (SELECT GROUP_CONCAT(cr.resident_id)
                FROM caretaker_residents cr
                WHERE cr.caretaker_id = c.caretaker_id AND cr.is_active = 1) AS assigned_resident_ids
        FROM caretakers c
        JOIN users u ON u.user_id = c.user_id
        ORDER BY c.is_active DESC, u.full_name ASC
        """
    )
    residents_list = fetch_all(
        "SELECT resident_id, resident_code, full_name, room_number FROM residents WHERE is_active = 1 ORDER BY room_number ASC"
    )
    shifts_list = fetch_all("SELECT shift_id, shift_name, shift_type, start_time, end_time FROM shifts WHERE is_active = 1")
    return render_template(
        "admin/caretakers.html",
        caretakers=caretaker_list,
        residents=residents_list,
        shifts=shifts_list,
        today=date.today().isoformat(),
    )


@admin_bp.route("/caretakers/add", methods=["POST"])
@role_required("admin")
def add_caretaker():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    phone = normalize_phone(request.form.get("phone", ""))
    password = request.form.get("password", "")
    qualification = request.form.get("qualification", "").strip()
    emergency_contact = request.form.get("emergency_contact", "").strip()
    resident_ids = request.form.getlist("resident_ids")
    shift_id = request.form.get("shift_id", "").strip()
    shift_date = request.form.get("shift_date", "").strip() or date.today().isoformat()

    if not all([full_name, email, phone, password]):
        flash("Full name, Gmail/email, phone number, and password are required.", "danger")
        return redirect(url_for("admin.caretakers"))
    if not validate_email(email):
        flash("Please provide a valid Gmail/email address.", "danger")
        return redirect(url_for("admin.caretakers"))
    if not validate_phone(phone):
        flash("Please provide a valid phone number.", "danger")
        return redirect(url_for("admin.caretakers"))
    if len(password) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for("admin.caretakers"))

    existing = fetch_one(
        "SELECT user_id FROM users WHERE LOWER(email) = LOWER(%s) OR REPLACE(REPLACE(phone, ' ', ''), '-', '') = %s",
        (email, phone),
    )
    if existing:
        flash("An account with this email or phone number already exists.", "danger")
        return redirect(url_for("admin.caretakers"))

    caretaker_code = generate_code("caretakers", "caretaker_id", "caretaker_code", "CT")
    pw_hash = hash_password(password)

    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute(
            """
            INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, 'caretaker', 1)
            """,
            (full_name, email, phone, pw_hash),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO caretakers (caretaker_code, user_id, qualification, emergency_contact, is_active)
            VALUES (%s, %s, %s, %s, 1)
            """,
            (caretaker_code, user_id, qualification, emergency_contact),
        )
        caretaker_id = cursor.lastrowid

        for rid in resident_ids:
            cursor.execute(
                """
                INSERT INTO caretaker_residents (caretaker_id, resident_id, is_active)
                VALUES (%s, %s, 1)
                ON DUPLICATE KEY UPDATE is_active = 1
                """,
                (caretaker_id, int(rid)),
            )

        if shift_id:
            cursor.execute(
                """
                INSERT IGNORE INTO shift_assignments (shift_id, caretaker_id, shift_date)
                VALUES (%s, %s, %s)
                """,
                (int(shift_id), caretaker_id, shift_date),
            )

    if resident_ids:
        notify_caretaker(
            caretaker_id,
            "resident_assigned",
            "Residents Assigned to Your Care",
            f"You have been assigned {len(resident_ids)} resident(s). Check Assigned Residents for details.",
            "caretaker",
            caretaker_id,
        )
    if shift_id:
        notify_caretaker(
            caretaker_id,
            "shift_assigned",
            "New Shift Assigned",
            f"You have been assigned a shift on {shift_date}. Check My Shifts for timings.",
            "shift_assignment",
            caretaker_id,
        )

    flash(f"Caretaker account {full_name} ({caretaker_code}) created.", "success")
    return redirect(url_for("admin.caretakers"))


@admin_bp.route("/caretakers/<int:caretaker_id>/edit", methods=["POST"])
@role_required("admin")
def edit_caretaker(caretaker_id):
    ct = fetch_one("SELECT user_id FROM caretakers WHERE caretaker_id = %s", (caretaker_id,))
    if not ct:
        flash("Caretaker not found.", "danger")
        return redirect(url_for("admin.caretakers"))

    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    phone = normalize_phone(request.form.get("phone", ""))
    qualification = request.form.get("qualification", "").strip()
    emergency_contact = request.form.get("emergency_contact", "").strip()
    new_password = request.form.get("password", "")
    resident_ids = request.form.getlist("resident_ids")

    if not all([full_name, email, phone]):
        flash("Name, email, and phone are required.", "danger")
        return redirect(url_for("admin.caretakers"))

    conflict = fetch_one(
        """
        SELECT user_id FROM users
        WHERE (LOWER(email) = LOWER(%s) OR REPLACE(REPLACE(phone, ' ', ''), '-', '') = %s)
          AND user_id != %s
        """,
        (email, phone, ct["user_id"]),
    )
    if conflict:
        flash("Another user already uses that email or phone number.", "danger")
        return redirect(url_for("admin.caretakers"))

    old_res = {
        str(r["resident_id"])
        for r in fetch_all(
            "SELECT resident_id FROM caretaker_residents WHERE caretaker_id = %s AND is_active = 1",
            (caretaker_id,),
        )
    }

    with get_db_cursor(commit=True) as (cursor, _):
        if new_password:
            cursor.execute(
                "UPDATE users SET full_name = %s, email = %s, phone = %s, password_hash = %s WHERE user_id = %s",
                (full_name, email, phone, hash_password(new_password), ct["user_id"]),
            )
        else:
            cursor.execute(
                "UPDATE users SET full_name = %s, email = %s, phone = %s WHERE user_id = %s",
                (full_name, email, phone, ct["user_id"]),
            )
        cursor.execute(
            "UPDATE caretakers SET qualification = %s, emergency_contact = %s WHERE caretaker_id = %s",
            (qualification, emergency_contact, caretaker_id),
        )
        cursor.execute("UPDATE caretaker_residents SET is_active = 0 WHERE caretaker_id = %s", (caretaker_id,))
        for rid in resident_ids:
            cursor.execute(
                """
                INSERT INTO caretaker_residents (caretaker_id, resident_id, is_active)
                VALUES (%s, %s, 1)
                ON DUPLICATE KEY UPDATE is_active = 1, assigned_at = CURRENT_TIMESTAMP
                """,
                (caretaker_id, int(rid)),
            )

    if set(resident_ids) - old_res:
        notify_caretaker(
            caretaker_id,
            "resident_assigned",
            "Resident Assignment Updated",
            "Your assigned residents list has been updated by the administrator.",
            "caretaker",
            caretaker_id,
        )

    flash(f"Caretaker {full_name} updated.", "success")
    return redirect(url_for("admin.caretakers"))


@admin_bp.route("/caretakers/<int:caretaker_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_caretaker(caretaker_id):
    ct = fetch_one(
        """
        SELECT c.caretaker_id, c.user_id, c.is_active, u.full_name
        FROM caretakers c JOIN users u ON u.user_id = c.user_id
        WHERE c.caretaker_id = %s
        """,
        (caretaker_id,),
    )
    if not ct:
        flash("Caretaker not found.", "danger")
        return redirect(url_for("admin.caretakers"))
    new_status = 0 if ct["is_active"] else 1
    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute("UPDATE caretakers SET is_active = %s WHERE caretaker_id = %s", (new_status, caretaker_id))
        cursor.execute("UPDATE users SET is_active = %s WHERE user_id = %s", (new_status, ct["user_id"]))
    flash(f"Caretaker {ct['full_name']} {'activated' if new_status else 'deactivated'}.", "info")
    return redirect(url_for("admin.caretakers"))


# -------------------- MEDICINE & SCHEDULE MANAGEMENT --------------------
@admin_bp.route("/medicines")
@role_required("admin")
def medicines():
    ensure_todays_administration_records()
    schedules = fetch_all(
        """
        SELECT ms.*, r.resident_code, r.full_name AS resident_name, r.room_number,
               m.medicine_code, m.medicine_name, m.unit,
               u.full_name AS caretaker_name,
               ma.status AS today_status, ma.administered_at AS today_administered_at
        FROM medication_schedules ms
        JOIN residents r ON r.resident_id = ms.resident_id
        JOIN medicines m ON m.medicine_id = ms.medicine_id
        LEFT JOIN caretakers c ON c.caretaker_id = ms.caretaker_id
        LEFT JOIN users u ON u.user_id = c.user_id
        LEFT JOIN medication_administration ma
          ON ma.schedule_id = ms.schedule_id AND ma.scheduled_date = CURDATE()
        ORDER BY ms.is_active DESC, ms.scheduled_time ASC
        """
    )
    admin_logs = fetch_all(
        """
        SELECT ma.*, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage,
               u_assign.full_name AS assigned_caretaker,
               u_done.full_name AS administered_by_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretakers c ON c.caretaker_id = ma.caretaker_id
        LEFT JOIN users u_assign ON u_assign.user_id = c.user_id
        LEFT JOIN users u_done ON u_done.user_id = ma.administered_by_user_id
        ORDER BY ma.scheduled_date DESC, ma.scheduled_time DESC
        LIMIT 40
        """
    )
    residents_list = fetch_all(
        "SELECT resident_id, resident_code, full_name, room_number FROM residents WHERE is_active = 1 ORDER BY room_number ASC"
    )
    caretakers_list = fetch_all(
        """
        SELECT c.caretaker_id, c.caretaker_code, u.full_name
        FROM caretakers c JOIN users u ON u.user_id = c.user_id
        WHERE c.is_active = 1 ORDER BY u.full_name ASC
        """
    )
    medicine_catalog = fetch_all("SELECT * FROM medicines ORDER BY medicine_name ASC")
    return render_template(
        "admin/medicines.html",
        schedules=schedules,
        admin_logs=admin_logs,
        residents=residents_list,
        caretakers=caretakers_list,
        catalog=medicine_catalog,
        today=date.today().isoformat(),
    )


def _resolve_or_create_medicine(medicine_id_raw, medicine_name_raw, unit_raw="tablets"):
    if medicine_id_raw:
        return int(medicine_id_raw)
    name = medicine_name_raw.strip()
    existing = fetch_one("SELECT medicine_id FROM medicines WHERE LOWER(medicine_name) = LOWER(%s)", (name,))
    if existing:
        return existing["medicine_id"]
    med_code = generate_code("medicines", "medicine_id", "medicine_code", "MED")
    return execute_query(
        "INSERT INTO medicines (medicine_code, medicine_name, unit) VALUES (%s, %s, %s)",
        (med_code, name, unit_raw or "tablets"),
        return_last_id=True,
    )


@admin_bp.route("/medicines/add", methods=["POST"])
@role_required("admin")
def add_medicine_schedule():
    resident_id = request.form.get("resident_id", "").strip()
    medicine_id_raw = request.form.get("medicine_id", "").strip()
    medicine_name_raw = request.form.get("medicine_name", "").strip()
    unit = request.form.get("unit", "tablets").strip()
    dosage = request.form.get("dosage", "").strip()
    dosage_units_raw = request.form.get("dosage_units", "1").strip()
    frequency = request.form.get("frequency", "").strip()
    scheduled_time = request.form.get("scheduled_time", "").strip()
    start_date = request.form.get("start_date", "").strip() or date.today().isoformat()
    end_date = request.form.get("end_date", "").strip() or None
    special_instructions = request.form.get("special_instructions", "").strip()
    caretaker_id = request.form.get("caretaker_id", "").strip() or None

    if not resident_id or (not medicine_id_raw and not medicine_name_raw) or not all([dosage, frequency, scheduled_time]):
        flash("Resident, medicine, dosage, frequency, and scheduled time are required.", "danger")
        return redirect(url_for("admin.medicines"))

    try:
        dosage_units = float(dosage_units_raw or 1)
    except ValueError:
        dosage_units = 1.0

    medicine_id = _resolve_or_create_medicine(medicine_id_raw, medicine_name_raw, unit)
    execute_query(
        """
        INSERT INTO medication_schedules
            (resident_id, medicine_id, caretaker_id, dosage, dosage_units, frequency,
             scheduled_time, start_date, end_date, special_instructions, is_active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
        """,
        (
            int(resident_id),
            medicine_id,
            int(caretaker_id) if caretaker_id else None,
            dosage,
            dosage_units,
            frequency,
            scheduled_time,
            start_date,
            end_date,
            special_instructions,
        ),
    )
    ensure_todays_administration_records()
    flash("Medication schedule added successfully.", "success")
    return redirect(url_for("admin.medicines"))


@admin_bp.route("/medicines/<int:schedule_id>/edit", methods=["POST"])
@role_required("admin")
def edit_medicine_schedule(schedule_id):
    resident_id = request.form.get("resident_id", "").strip()
    medicine_id = request.form.get("medicine_id", "").strip()
    dosage = request.form.get("dosage", "").strip()
    dosage_units_raw = request.form.get("dosage_units", "1").strip()
    frequency = request.form.get("frequency", "").strip()
    scheduled_time = request.form.get("scheduled_time", "").strip()
    start_date = request.form.get("start_date", "").strip()
    end_date = request.form.get("end_date", "").strip() or None
    special_instructions = request.form.get("special_instructions", "").strip()
    caretaker_id = request.form.get("caretaker_id", "").strip() or None
    is_active = 1 if request.form.get("is_active") == "1" else 0

    if not all([resident_id, medicine_id, dosage, frequency, scheduled_time, start_date]):
        flash("All required schedule fields must be filled.", "danger")
        return redirect(url_for("admin.medicines"))

    try:
        dosage_units = float(dosage_units_raw or 1)
    except ValueError:
        dosage_units = 1.0

    execute_query(
        """
        UPDATE medication_schedules
        SET resident_id = %s, medicine_id = %s, caretaker_id = %s, dosage = %s, dosage_units = %s,
            frequency = %s, scheduled_time = %s, start_date = %s, end_date = %s,
            special_instructions = %s, is_active = %s
        WHERE schedule_id = %s
        """,
        (
            int(resident_id),
            int(medicine_id),
            int(caretaker_id) if caretaker_id else None,
            dosage,
            dosage_units,
            frequency,
            scheduled_time,
            start_date,
            end_date,
            special_instructions,
            is_active,
            schedule_id,
        ),
    )
    ensure_todays_administration_records()
    flash("Medication schedule updated.", "success")
    return redirect(url_for("admin.medicines"))


@admin_bp.route("/medicines/<int:schedule_id>/delete", methods=["POST"])
@role_required("admin")
def delete_medicine_schedule(schedule_id):
    execute_query("DELETE FROM medication_schedules WHERE schedule_id = %s", (schedule_id,))
    flash("Medication schedule deleted.", "info")
    return redirect(url_for("admin.medicines"))


# -------------------- SHIFT MANAGEMENT --------------------
@admin_bp.route("/shifts")
@role_required("admin")
def shifts():
    selected_date_str = request.args.get("date", date.today().isoformat())
    try:
        selected_date = date.fromisoformat(selected_date_str)
    except ValueError:
        selected_date = date.today()
        selected_date_str = selected_date.isoformat()

    week_start = selected_date - timedelta(days=selected_date.weekday())
    week_end = week_start + timedelta(days=6)

    shift_templates = fetch_all("SELECT * FROM shifts ORDER BY start_time ASC")
    caretakers_list = fetch_all(
        """
        SELECT c.caretaker_id, c.caretaker_code, u.full_name
        FROM caretakers c JOIN users u ON u.user_id = c.user_id
        WHERE c.is_active = 1 ORDER BY u.full_name ASC
        """
    )

    daily_assignments = fetch_all(
        """
        SELECT sa.*, s.shift_name, s.shift_type, s.start_time, s.end_time,
               u.full_name AS caretaker_name, c.caretaker_code,
               (SELECT GROUP_CONCAT(CONCAT(r.full_name, ' (Rm ', r.room_number, ')') SEPARATOR ', ')
                FROM caretaker_residents cr
                JOIN residents r ON r.resident_id = cr.resident_id
                WHERE cr.caretaker_id = c.caretaker_id AND cr.is_active = 1 AND r.is_active = 1) AS assigned_residents
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        JOIN caretakers c ON c.caretaker_id = sa.caretaker_id
        JOIN users u ON u.user_id = c.user_id
        WHERE sa.shift_date = %s
        ORDER BY s.start_time ASC, u.full_name ASC
        """,
        (selected_date_str,),
    )

    weekly_assignments = fetch_all(
        """
        SELECT sa.*, s.shift_name, s.shift_type, s.start_time, s.end_time,
               u.full_name AS caretaker_name, c.caretaker_code
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        JOIN caretakers c ON c.caretaker_id = sa.caretaker_id
        JOIN users u ON u.user_id = c.user_id
        WHERE sa.shift_date BETWEEN %s AND %s
        ORDER BY sa.shift_date ASC, s.start_time ASC
        """,
        (week_start.isoformat(), week_end.isoformat()),
    )

    return render_template(
        "admin/shifts.html",
        shifts=shift_templates,
        caretakers=caretakers_list,
        daily_assignments=daily_assignments,
        weekly_assignments=weekly_assignments,
        selected_date=selected_date_str,
        week_start=week_start.isoformat(),
        week_end=week_end.isoformat(),
    )


@admin_bp.route("/shifts/create", methods=["POST"])
@role_required("admin")
def create_shift():
    shift_name = request.form.get("shift_name", "").strip()
    shift_type = request.form.get("shift_type", "").strip()
    start_time = request.form.get("start_time", "").strip()
    end_time = request.form.get("end_time", "").strip()
    description = request.form.get("description", "").strip()

    if not all([shift_name, shift_type, start_time, end_time]):
        flash("Shift name, type, start time, and end time are required.", "danger")
        return redirect(url_for("admin.shifts"))

    execute_query(
        """
        INSERT INTO shifts (shift_name, shift_type, start_time, end_time, description, is_active)
        VALUES (%s, %s, %s, %s, %s, 1)
        """,
        (shift_name, shift_type, start_time, end_time, description),
    )
    flash(f"Shift '{shift_name}' created.", "success")
    return redirect(url_for("admin.shifts"))


@admin_bp.route("/shifts/<int:shift_id>/edit", methods=["POST"])
@role_required("admin")
def edit_shift(shift_id):
    shift_name = request.form.get("shift_name", "").strip()
    shift_type = request.form.get("shift_type", "").strip()
    start_time = request.form.get("start_time", "").strip()
    end_time = request.form.get("end_time", "").strip()
    description = request.form.get("description", "").strip()

    if not all([shift_name, shift_type, start_time, end_time]):
        flash("All shift fields are required.", "danger")
        return redirect(url_for("admin.shifts"))

    execute_query(
        """
        UPDATE shifts SET shift_name = %s, shift_type = %s, start_time = %s, end_time = %s, description = %s
        WHERE shift_id = %s
        """,
        (shift_name, shift_type, start_time, end_time, description, shift_id),
    )

    affected = fetch_all(
        "SELECT DISTINCT caretaker_id FROM shift_assignments WHERE shift_id = %s AND shift_date >= CURDATE()",
        (shift_id,),
    )
    for row in affected:
        notify_caretaker(
            row["caretaker_id"],
            "shift_modified",
            f"Shift Timing Updated: {shift_name}",
            f"Shift '{shift_name}' ({shift_type}) timings have been updated to {start_time} - {end_time}.",
            "shift",
            shift_id,
        )

    flash("Shift updated and assigned caretakers notified.", "success")
    return redirect(url_for("admin.shifts"))


@admin_bp.route("/shifts/assign", methods=["POST"])
@role_required("admin")
def assign_shift():
    shift_id = request.form.get("shift_id", "").strip()
    caretaker_id = request.form.get("caretaker_id", "").strip()
    shift_date_str = request.form.get("shift_date", "").strip()
    end_date_str = request.form.get("end_date", "").strip() or shift_date_str
    notes = request.form.get("notes", "").strip()

    if not all([shift_id, caretaker_id, shift_date_str]):
        flash("Shift, caretaker, and date are required.", "danger")
        return redirect(url_for("admin.shifts"))

    start_d = date.fromisoformat(shift_date_str)
    end_d = date.fromisoformat(end_date_str)
    if end_d < start_d:
        end_d = start_d

    shift_row = fetch_one("SELECT shift_name, shift_type, start_time, end_time FROM shifts WHERE shift_id = %s", (int(shift_id),))
    curr = start_d
    created_count = 0
    while curr <= end_d and created_count < 31:
        res = execute_query(
            """
            INSERT IGNORE INTO shift_assignments (shift_id, caretaker_id, shift_date, notes)
            VALUES (%s, %s, %s, %s)
            """,
            (int(shift_id), int(caretaker_id), curr.isoformat(), notes),
        )
        if res:
            created_count += 1
        curr += timedelta(days=1)

    if shift_row:
        range_label = shift_date_str if start_d == end_d else f"{shift_date_str} to {end_d.isoformat()}"
        notify_caretaker(
            int(caretaker_id),
            "shift_assigned",
            f"Shift Assigned: {shift_row['shift_name']}",
            f"You have been assigned {shift_row['shift_name']} ({shift_row['shift_type']}) on {range_label}.",
            "shift",
            int(shift_id),
        )

    flash("Shift assignment(s) saved and caretaker notified.", "success")
    return redirect(url_for("admin.shifts", date=shift_date_str))


@admin_bp.route("/shifts/assignments/<int:assignment_id>/edit", methods=["POST"])
@role_required("admin")
def edit_shift_assignment(assignment_id):
    existing = fetch_one("SELECT * FROM shift_assignments WHERE shift_assignment_id = %s", (assignment_id,))
    if not existing:
        flash("Shift assignment not found.", "danger")
        return redirect(url_for("admin.shifts"))

    new_shift_id = int(request.form.get("shift_id", existing["shift_id"]))
    new_caretaker_id = int(request.form.get("caretaker_id", existing["caretaker_id"]))
    new_date = request.form.get("shift_date", str(existing["shift_date"]))
    notes = request.form.get("notes", "").strip()

    execute_query(
        """
        UPDATE shift_assignments
        SET shift_id = %s, caretaker_id = %s, shift_date = %s, notes = %s
        WHERE shift_assignment_id = %s
        """,
        (new_shift_id, new_caretaker_id, new_date, notes, assignment_id),
    )

    shift_row = fetch_one("SELECT shift_name FROM shifts WHERE shift_id = %s", (new_shift_id,))
    shift_name = shift_row["shift_name"] if shift_row else "Shift"
    if new_caretaker_id != existing["caretaker_id"]:
        notify_caretaker(
            existing["caretaker_id"],
            "shift_modified",
            "Shift Assignment Reassigned",
            f"Your shift on {existing['shift_date']} has been reassigned by the administrator.",
            "shift_assignment",
            assignment_id,
        )
        notify_caretaker(
            new_caretaker_id,
            "shift_assigned",
            f"New Shift Assigned: {shift_name}",
            f"You have been assigned {shift_name} on {new_date}.",
            "shift_assignment",
            assignment_id,
        )
    else:
        notify_caretaker(
            new_caretaker_id,
            "shift_modified",
            f"Shift Updated: {shift_name}",
            f"Your shift schedule for {new_date} was updated by the administrator.",
            "shift_assignment",
            assignment_id,
        )

    flash("Shift assignment updated and caretaker notified.", "success")
    return redirect(url_for("admin.shifts", date=new_date))


@admin_bp.route("/shifts/assignments/<int:assignment_id>/delete", methods=["POST"])
@role_required("admin")
def delete_shift_assignment(assignment_id):
    existing = fetch_one("SELECT caretaker_id, shift_date FROM shift_assignments WHERE shift_assignment_id = %s", (assignment_id,))
    execute_query("DELETE FROM shift_assignments WHERE shift_assignment_id = %s", (assignment_id,))
    if existing:
        notify_caretaker(
            existing["caretaker_id"],
            "shift_modified",
            "Shift Cancelled",
            f"Your scheduled shift on {existing['shift_date']} was removed by the administrator.",
            "shift_assignment",
            assignment_id,
        )
    flash("Shift assignment removed.", "info")
    return redirect(url_for("admin.shifts"))


# -------------------- MEDICAL HISTORY --------------------
@admin_bp.route("/medical-history")
@role_required("admin")
def medical_history():
    resident_id = request.args.get("resident_id", "").strip()
    residents_list = fetch_all(
        "SELECT resident_id, resident_code, full_name, room_number, age, gender FROM residents ORDER BY room_number ASC, full_name ASC"
    )
    query = """
        SELECT mh.*, r.resident_code, r.full_name AS resident_name, r.room_number,
               u.full_name AS recorded_by_name
        FROM medical_history mh
        JOIN residents r ON r.resident_id = mh.resident_id
        LEFT JOIN users u ON u.user_id = mh.recorded_by_user_id
    """
    params = []
    if resident_id:
        query += " WHERE mh.resident_id = %s"
        params.append(int(resident_id))
    query += " ORDER BY mh.record_date DESC, mh.created_at DESC"
    records = fetch_all(query, tuple(params))
    return render_template(
        "admin/medical_history.html",
        records=records,
        residents=residents_list,
        selected_resident_id=resident_id,
        today=date.today().isoformat(),
    )


@admin_bp.route("/medical-history/add", methods=["POST"])
@role_required("admin")
def add_medical_history():
    user = get_current_user()
    resident_id = request.form.get("resident_id", "").strip()
    if not resident_id:
        flash("Please select a resident.", "danger")
        return redirect(url_for("admin.medical_history"))

    record_date = request.form.get("record_date", "").strip() or date.today().isoformat()
    execute_query(
        """
        INSERT INTO medical_history
            (resident_id, previous_diseases, past_surgeries, previous_conditions,
             previous_medications, allergies, hospital_admissions, medical_observations,
             record_date, recorded_by_user_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            int(resident_id),
            request.form.get("previous_diseases", "").strip(),
            request.form.get("past_surgeries", "").strip(),
            request.form.get("previous_conditions", "").strip(),
            request.form.get("previous_medications", "").strip(),
            request.form.get("allergies", "").strip(),
            request.form.get("hospital_admissions", "").strip(),
            request.form.get("medical_observations", "").strip(),
            record_date,
            user["user_id"],
        ),
    )
    flash("New medical history record saved (previous records preserved).", "success")
    return redirect(url_for("admin.medical_history", resident_id=resident_id))


# -------------------- MEDICAL INVENTORY MANAGEMENT --------------------
@admin_bp.route("/inventory")
@role_required("admin")
def inventory():
    filter_type = request.args.get("filter", "all")
    items = fetch_all("SELECT * FROM medicine_inventory ORDER BY expiry_date ASC, medicine_name ASC")
    consumption_map = get_avg_daily_consumption_map()
    scheduled_demand = get_scheduled_daily_demand_by_medicine()
    today = date.today()

    enriched = []
    counts = {"all": 0, "low_stock": 0, "expiring": 0, "expired": 0, "stockout": 0}
    for item in items:
        rate = consumption_map.get(item["inventory_id"], 0.0)
        if rate <= 0 and item["medicine_id"]:
            rate = scheduled_demand.get(item["medicine_id"], 0.0)
        analytics = compute_inventory_analytics(item, rate, today=today)
        merged = {**item, **analytics}
        counts["all"] += 1
        if merged["is_low_stock"]:
            counts["low_stock"] += 1
        if merged["is_expiring_soon"]:
            counts["expiring"] += 1
        if merged["is_expired"]:
            counts["expired"] += 1
        if merged["is_stockout_warning"]:
            counts["stockout"] += 1

        if filter_type == "low_stock" and not merged["is_low_stock"]:
            continue
        if filter_type == "expiring" and not merged["is_expiring_soon"]:
            continue
        if filter_type == "expired" and not merged["is_expired"]:
            continue
        if filter_type == "stockout" and not merged["is_stockout_warning"]:
            continue
        enriched.append(merged)

    transactions = fetch_all(
        """
        SELECT it.*, mi.medicine_name, mi.batch_number, mi.unit, u.full_name AS performed_by
        FROM inventory_transactions it
        JOIN medicine_inventory mi ON mi.inventory_id = it.inventory_id
        LEFT JOIN users u ON u.user_id = it.performed_by_user_id
        ORDER BY it.created_at DESC
        LIMIT 25
        """
    )
    catalog = fetch_all("SELECT medicine_id, medicine_name, unit FROM medicines ORDER BY medicine_name ASC")
    return render_template(
        "admin/inventory.html",
        items=enriched,
        counts=counts,
        filter_type=filter_type,
        transactions=transactions,
        catalog=catalog,
        today=today.isoformat(),
    )


@admin_bp.route("/inventory/add", methods=["POST"])
@role_required("admin")
def add_inventory():
    user = get_current_user()
    medicine_id_raw = request.form.get("medicine_id", "").strip()
    medicine_name = request.form.get("medicine_name", "").strip()
    unit = request.form.get("unit", "tablets").strip()
    quantity = float(request.form.get("quantity", 0) or 0)
    batch_number = request.form.get("batch_number", "").strip()
    expiry_date = request.form.get("expiry_date", "").strip()
    purchase_date = request.form.get("purchase_date", "").strip() or date.today().isoformat()
    min_level = float(request.form.get("minimum_stock_level", 10) or 10)
    supplier_info = request.form.get("supplier_info", "").strip()

    if (not medicine_id_raw and not medicine_name) or not batch_number or not expiry_date:
        flash("Medicine name, batch number, and expiry date are required.", "danger")
        return redirect(url_for("admin.inventory"))

    if medicine_id_raw:
        med = fetch_one("SELECT medicine_id, medicine_name, unit FROM medicines WHERE medicine_id = %s", (int(medicine_id_raw),))
        med_id = med["medicine_id"] if med else None
        med_name = med["medicine_name"] if med else medicine_name
        unit = med["unit"] if med else unit
    else:
        med_id = _resolve_or_create_medicine(None, medicine_name, unit)
        med_name = medicine_name

    inv_code = generate_code("medicine_inventory", "inventory_id", "inventory_code", "INV")
    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute(
            """
            INSERT INTO medicine_inventory
                (inventory_code, medicine_id, medicine_name, quantity, unit, batch_number,
                 expiry_date, purchase_date, minimum_stock_level, supplier_info)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (inv_code, med_id, med_name, quantity, unit, batch_number, expiry_date, purchase_date, min_level, supplier_info),
        )
        inv_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO inventory_transactions
                (inventory_id, transaction_type, quantity_change, balance_after, notes, performed_by_user_id)
            VALUES (%s, 'RESTOCK', %s, %s, %s, %s)
            """,
            (inv_id, quantity, quantity, f"Initial batch {batch_number} stock", user["user_id"]),
        )

    check_inventory_and_expiry()
    flash(f"Inventory batch {inv_code} ({med_name}) added.", "success")
    return redirect(url_for("admin.inventory"))


@admin_bp.route("/inventory/<int:inventory_id>/update", methods=["POST"])
@role_required("admin")
def update_inventory(inventory_id):
    user = get_current_user()
    item = fetch_one("SELECT * FROM medicine_inventory WHERE inventory_id = %s", (inventory_id,))
    if not item:
        flash("Inventory record not found.", "danger")
        return redirect(url_for("admin.inventory"))

    tx_type = request.form.get("transaction_type", "ADJUST")
    delta_raw = float(request.form.get("quantity_change", 0) or 0)
    min_level = float(request.form.get("minimum_stock_level", item["minimum_stock_level"]) or item["minimum_stock_level"])
    expiry_date = request.form.get("expiry_date", str(item["expiry_date"]))
    supplier_info = request.form.get("supplier_info", item["supplier_info"] or "").strip()
    notes = request.form.get("notes", "").strip()

    current_qty = float(item["quantity"])
    if tx_type == "RESTOCK":
        new_qty = current_qty + abs(delta_raw)
        signed_change = abs(delta_raw)
    elif tx_type in ("CONSUME", "EXPIRED_DISPOSAL"):
        signed_change = -min(abs(delta_raw), current_qty)
        new_qty = max(0.0, current_qty + signed_change)
    else:
        new_qty = max(0.0, delta_raw if delta_raw >= 0 else current_qty)
        signed_change = new_qty - current_qty

    with get_db_cursor(commit=True) as (cursor, _):
        cursor.execute(
            """
            UPDATE medicine_inventory
            SET quantity = %s, minimum_stock_level = %s, expiry_date = %s, supplier_info = %s
            WHERE inventory_id = %s
            """,
            (new_qty, min_level, expiry_date, supplier_info, inventory_id),
        )
        if signed_change != 0 or notes:
            cursor.execute(
                """
                INSERT INTO inventory_transactions
                    (inventory_id, transaction_type, quantity_change, balance_after, notes, performed_by_user_id)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (inventory_id, tx_type, signed_change, new_qty, notes or f"{tx_type} update", user["user_id"]),
            )

    check_inventory_and_expiry()
    flash(f"Inventory updated for {item['medicine_name']}.", "success")
    return redirect(url_for("admin.inventory"))
