from datetime import date, datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash
from auth import role_required, get_current_user
from db import fetch_all, fetch_one, execute_query, get_db_cursor
from scheduler import (
    ensure_todays_administration_records,
    check_inventory_and_expiry,
    compute_inventory_analytics,
    get_avg_daily_consumption_map,
    get_scheduled_daily_demand_by_medicine,
)

caretaker_bp = Blueprint("caretaker", __name__, url_prefix="/caretaker")


def _is_resident_assigned(caretaker_id: int, resident_id: int) -> bool:
    row = fetch_one(
        """
        SELECT 1 FROM caretaker_residents
        WHERE caretaker_id = %s AND resident_id = %s AND is_active = 1
        """,
        (caretaker_id, resident_id),
    )
    return bool(row)


def _get_relevant_inventory_for_caretaker(caretaker_id: int):
    items = fetch_all(
        """
        SELECT DISTINCT mi.*
        FROM medicine_inventory mi
        JOIN medicines m ON m.medicine_id = mi.medicine_id OR LOWER(m.medicine_name) = LOWER(mi.medicine_name)
        JOIN medication_schedules ms ON ms.medicine_id = m.medicine_id
        JOIN residents r ON r.resident_id = ms.resident_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        WHERE ms.is_active = 1 AND r.is_active = 1
          AND (ms.caretaker_id = %s OR cr.caretaker_id = %s)
        ORDER BY mi.expiry_date ASC, mi.medicine_name ASC
        """,
        (caretaker_id, caretaker_id),
    )
    consumption_map = get_avg_daily_consumption_map()
    scheduled_demand = get_scheduled_daily_demand_by_medicine()
    today = date.today()
    enriched = []
    for item in items:
        rate = consumption_map.get(item["inventory_id"], 0.0)
        if rate <= 0 and item["medicine_id"]:
            rate = scheduled_demand.get(item["medicine_id"], 0.0)
        enriched.append({**item, **compute_inventory_analytics(item, rate, today=today)})
    return enriched


@caretaker_bp.route("/dashboard")
@role_required("caretaker")
def dashboard():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    today = date.today()
    ensure_todays_administration_records(today)

    assigned_residents = fetch_all(
        """
        SELECT r.resident_id, r.resident_code, r.full_name, r.age, r.gender, r.room_number, r.allergies, r.medical_conditions
        FROM residents r
        JOIN caretaker_residents cr ON cr.resident_id = r.resident_id
        WHERE cr.caretaker_id = %s AND cr.is_active = 1 AND r.is_active = 1
        ORDER BY r.room_number ASC, r.full_name ASC
        """,
        (ct_id,),
    )

    rooms = sorted({r["room_number"] for r in assigned_residents})

    current_shifts = fetch_all(
        """
        SELECT s.shift_name, s.shift_type, s.start_time, s.end_time, sa.shift_date, sa.notes
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        WHERE sa.caretaker_id = %s AND sa.shift_date = CURDATE()
        ORDER BY s.start_time ASC
        """,
        (ct_id,),
    )

    today_meds = fetch_all(
        """
        SELECT ma.*, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage, ms.frequency, ms.special_instructions
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        WHERE ma.scheduled_date = CURDATE()
          AND (ma.caretaker_id = %s OR cr.caretaker_id = %s)
        ORDER BY ma.scheduled_time ASC
        """,
        (ct_id, ct_id),
    )

    completed_count = sum(1 for m in today_meds if m["status"] == "Administered")
    pending_count = sum(1 for m in today_meds if m["status"] == "Pending")
    missed_count = sum(1 for m in today_meds if m["status"] == "Missed")

    upcoming_reminders = [m for m in today_meds if m["status"] == "Pending"][:6]

    relevant_inventory = _get_relevant_inventory_for_caretaker(ct_id)
    low_stock_alerts = [i for i in relevant_inventory if i["is_low_stock"] or i["is_stockout_warning"]]
    expiry_alerts = [i for i in relevant_inventory if i["is_expiring_soon"] or i["is_expired"]]

    return render_template(
        "caretaker/dashboard.html",
        assigned_residents=assigned_residents,
        rooms=rooms,
        current_shifts=current_shifts,
        today_meds=today_meds,
        upcoming_reminders=upcoming_reminders,
        completed_count=completed_count,
        pending_count=pending_count,
        missed_count=missed_count,
        low_stock_alerts=low_stock_alerts,
        expiry_alerts=expiry_alerts,
        today=today,
    )


@caretaker_bp.route("/residents")
@role_required("caretaker")
def residents():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    search = request.args.get("q", "").strip()

    query = """
        SELECT r.*
        FROM residents r
        JOIN caretaker_residents cr ON cr.resident_id = r.resident_id
        WHERE cr.caretaker_id = %s AND cr.is_active = 1 AND r.is_active = 1
    """
    params = [ct_id]
    if search:
        like = f"%{search}%"
        query += " AND (r.full_name LIKE %s OR r.room_number LIKE %s OR r.resident_code LIKE %s)"
        params.extend([like, like, like])
    query += " ORDER BY r.room_number ASC, r.full_name ASC"
    resident_list = fetch_all(query, tuple(params))

    schedules = fetch_all(
        """
        SELECT ms.resident_id, ms.dosage, ms.frequency, ms.scheduled_time, ms.special_instructions,
               m.medicine_name
        FROM medication_schedules ms
        JOIN medicines m ON m.medicine_id = ms.medicine_id
        JOIN caretaker_residents cr ON cr.resident_id = ms.resident_id AND cr.is_active = 1
        WHERE cr.caretaker_id = %s AND ms.is_active = 1
        ORDER BY ms.scheduled_time ASC
        """,
        (ct_id,),
    )
    meds_by_resident = {}
    for s in schedules:
        meds_by_resident.setdefault(s["resident_id"], []).append(s)

    return render_template(
        "caretaker/residents.html",
        residents=resident_list,
        meds_by_resident=meds_by_resident,
        search=search,
    )


@caretaker_bp.route("/schedules")
@role_required("caretaker")
def schedules():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    ensure_todays_administration_records()

    schedule_list = fetch_all(
        """
        SELECT DISTINCT ms.*, r.resident_code, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ma.status AS today_status, ma.admin_id AS today_admin_id
        FROM medication_schedules ms
        JOIN residents r ON r.resident_id = ms.resident_id
        JOIN medicines m ON m.medicine_id = ms.medicine_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        LEFT JOIN medication_administration ma
          ON ma.schedule_id = ms.schedule_id AND ma.scheduled_date = CURDATE()
        WHERE ms.is_active = 1 AND r.is_active = 1
          AND (ms.caretaker_id = %s OR cr.caretaker_id = %s)
        ORDER BY ms.scheduled_time ASC, r.room_number ASC
        """,
        (ct_id, ct_id),
    )
    return render_template("caretaker/schedules.html", schedules=schedule_list)


@caretaker_bp.route("/administration")
@role_required("caretaker")
def administration():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    date_filter = request.args.get("date", date.today().isoformat())
    status_filter = request.args.get("status", "all")

    if date_filter == date.today().isoformat():
        ensure_todays_administration_records()

    query = """
        SELECT DISTINCT ma.*, r.resident_code, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage, ms.frequency, ms.special_instructions,
               u_done.full_name AS administered_by_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        LEFT JOIN users u_done ON u_done.user_id = ma.administered_by_user_id
        WHERE ma.scheduled_date = %s
          AND (ma.caretaker_id = %s OR cr.caretaker_id = %s)
    """
    params = [date_filter, ct_id, ct_id]
    if status_filter in ("Pending", "Administered", "Missed"):
        query += " AND ma.status = %s"
        params.append(status_filter)
    query += " ORDER BY ma.scheduled_time ASC, r.room_number ASC"

    tasks = fetch_all(query, tuple(params))

    history = fetch_all(
        """
        SELECT DISTINCT ma.*, r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage, u_done.full_name AS administered_by_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        LEFT JOIN users u_done ON u_done.user_id = ma.administered_by_user_id
        WHERE (ma.caretaker_id = %s OR cr.caretaker_id = %s)
        ORDER BY ma.scheduled_date DESC, ma.scheduled_time DESC
        LIMIT 35
        """,
        (ct_id, ct_id),
    )

    return render_template(
        "caretaker/administration.html",
        tasks=tasks,
        history=history,
        date_filter=date_filter,
        status_filter=status_filter,
        today=date.today().isoformat(),
    )


@caretaker_bp.route("/administration/<int:admin_id>/update", methods=["POST"])
@role_required("caretaker")
def update_administration_status(admin_id):
    user = get_current_user()
    ct_id = user["caretaker_id"]
    new_status = request.form.get("status", "").strip()
    notes = request.form.get("notes", "").strip()

    if new_status not in ("Administered", "Pending", "Missed"):
        flash("Invalid medication status.", "danger")
        return redirect(url_for("caretaker.administration"))

    record = fetch_one(
        """
        SELECT ma.*, ms.dosage_units, m.medicine_name
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = ma.resident_id AND cr.is_active = 1
        WHERE ma.admin_id = %s
          AND (ma.caretaker_id = %s OR cr.caretaker_id = %s)
        LIMIT 1
        """,
        (admin_id, ct_id, ct_id),
    )
    if not record:
        flash("Medication task not found or not assigned to you.", "danger")
        return redirect(url_for("caretaker.administration"))

    was_administered = record["status"] == "Administered"
    now = datetime.now()

    with get_db_cursor(commit=True) as (cursor, _):
        if new_status == "Administered":
            cursor.execute(
                """
                UPDATE medication_administration
                SET status = 'Administered',
                    administered_at = %s,
                    administered_by_user_id = %s,
                    caretaker_id = COALESCE(caretaker_id, %s),
                    notes = %s
                WHERE admin_id = %s
                """,
                (now, user["user_id"], ct_id, notes, admin_id),
            )
            # Deduct from earliest non-expired inventory batch once when transitioning to Administered
            if not was_administered:
                units = float(record["dosage_units"] or 1.0)
                cursor.execute(
                    """
                    SELECT inventory_id, quantity
                    FROM medicine_inventory
                    WHERE (medicine_id = %s OR LOWER(medicine_name) = LOWER(%s))
                      AND quantity > 0
                      AND expiry_date >= CURDATE()
                    ORDER BY expiry_date ASC
                    LIMIT 1
                    """,
                    (record["medicine_id"], record["medicine_name"]),
                )
                inv = cursor.fetchone()
                if inv:
                    curr_qty = float(inv["quantity"] if isinstance(inv, dict) else inv[1])
                    inv_id = inv["inventory_id"] if isinstance(inv, dict) else inv[0]
                    deduct = min(units, curr_qty)
                    new_qty = max(0.0, curr_qty - deduct)
                    cursor.execute(
                        "UPDATE medicine_inventory SET quantity = %s WHERE inventory_id = %s",
                        (new_qty, inv_id),
                    )
                    cursor.execute(
                        """
                        INSERT INTO inventory_transactions
                            (inventory_id, transaction_type, quantity_change, balance_after,
                             reference_admin_id, notes, performed_by_user_id)
                        VALUES (%s, 'CONSUME', %s, %s, %s, %s, %s)
                        """,
                        (
                            inv_id,
                            -deduct,
                            new_qty,
                            admin_id,
                            f"Administered {record['medicine_name']}",
                            user["user_id"],
                        ),
                    )
        else:
            cursor.execute(
                """
                UPDATE medication_administration
                SET status = %s,
                    administered_at = NULL,
                    administered_by_user_id = NULL,
                    notes = %s
                WHERE admin_id = %s
                """,
                (new_status, notes, admin_id),
            )

    if new_status == "Administered" and not was_administered:
        check_inventory_and_expiry()

    flash(f"Medication status updated to {new_status}.", "success")
    return redirect(request.referrer or url_for("caretaker.administration"))


@caretaker_bp.route("/medical-history")
@role_required("caretaker")
def medical_history():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    resident_id = request.args.get("resident_id", "").strip()

    assigned_residents = fetch_all(
        """
        SELECT r.resident_id, r.resident_code, r.full_name, r.room_number, r.age, r.gender
        FROM residents r
        JOIN caretaker_residents cr ON cr.resident_id = r.resident_id
        WHERE cr.caretaker_id = %s AND cr.is_active = 1 AND r.is_active = 1
        ORDER BY r.room_number ASC, r.full_name ASC
        """,
        (ct_id,),
    )

    query = """
        SELECT mh.*, r.resident_code, r.full_name AS resident_name, r.room_number,
               u.full_name AS recorded_by_name
        FROM medical_history mh
        JOIN residents r ON r.resident_id = mh.resident_id
        JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        LEFT JOIN users u ON u.user_id = mh.recorded_by_user_id
        WHERE cr.caretaker_id = %s
    """
    params = [ct_id]
    if resident_id:
        query += " AND mh.resident_id = %s"
        params.append(int(resident_id))
    query += " ORDER BY mh.record_date DESC, mh.created_at DESC"
    records = fetch_all(query, tuple(params))

    return render_template(
        "caretaker/medical_history.html",
        records=records,
        residents=assigned_residents,
        selected_resident_id=resident_id,
        today=date.today().isoformat(),
    )


@caretaker_bp.route("/medical-history/add", methods=["POST"])
@role_required("caretaker")
def add_medical_history():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    resident_id = request.form.get("resident_id", "").strip()

    if not resident_id or not _is_resident_assigned(ct_id, int(resident_id)):
        flash("You can only add medical history for residents assigned to you.", "danger")
        return redirect(url_for("caretaker.medical_history"))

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
    flash("Medical history record added (previous records preserved).", "success")
    return redirect(url_for("caretaker.medical_history", resident_id=resident_id))


@caretaker_bp.route("/shifts")
@role_required("caretaker")
def shifts():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    selected_date_str = request.args.get("date", date.today().isoformat())
    try:
        selected_date = date.fromisoformat(selected_date_str)
    except ValueError:
        selected_date = date.today()
        selected_date_str = selected_date.isoformat()

    week_start = selected_date - timedelta(days=selected_date.weekday())
    week_end = week_start + timedelta(days=6)

    daily_shifts = fetch_all(
        """
        SELECT sa.*, s.shift_name, s.shift_type, s.start_time, s.end_time, s.description
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        WHERE sa.caretaker_id = %s AND sa.shift_date = %s
        ORDER BY s.start_time ASC
        """,
        (ct_id, selected_date_str),
    )

    weekly_shifts = fetch_all(
        """
        SELECT sa.*, s.shift_name, s.shift_type, s.start_time, s.end_time
        FROM shift_assignments sa
        JOIN shifts s ON s.shift_id = sa.shift_id
        WHERE sa.caretaker_id = %s AND sa.shift_date BETWEEN %s AND %s
        ORDER BY sa.shift_date ASC, s.start_time ASC
        """,
        (ct_id, week_start.isoformat(), week_end.isoformat()),
    )

    assigned_residents = fetch_all(
        """
        SELECT r.resident_code, r.full_name, r.room_number
        FROM residents r
        JOIN caretaker_residents cr ON cr.resident_id = r.resident_id
        WHERE cr.caretaker_id = %s AND cr.is_active = 1 AND r.is_active = 1
        ORDER BY r.room_number ASC
        """,
        (ct_id,),
    )

    return render_template(
        "caretaker/shifts.html",
        daily_shifts=daily_shifts,
        weekly_shifts=weekly_shifts,
        assigned_residents=assigned_residents,
        selected_date=selected_date_str,
        week_start=week_start.isoformat(),
        week_end=week_end.isoformat(),
    )


@caretaker_bp.route("/inventory")
@role_required("caretaker")
def inventory():
    user = get_current_user()
    ct_id = user["caretaker_id"]
    items = _get_relevant_inventory_for_caretaker(ct_id)
    return render_template("caretaker/inventory.html", items=items)
