from datetime import datetime, date, time, timedelta
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from config import Config
from db import fetch_all, execute_query
from notifications_service import notify_admins, notify_caretaker, create_notification

logger = logging.getLogger("care_med.scheduler")
scheduler = BackgroundScheduler(daemon=True)


def _to_time(val) -> time:
    """Convert MySQL TIME (timedelta or time or str) to datetime.time."""
    if isinstance(val, time):
        return val
    if isinstance(val, timedelta):
        total_seconds = int(val.total_seconds()) % 86400
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60
        return time(hours, minutes, seconds)
    if isinstance(val, str):
        parts = [int(p) for p in val.split(":")]
        return time(parts[0], parts[1], parts[2] if len(parts) > 2 else 0)
    return time(0, 0, 0)


def compute_inventory_analytics(item: dict, avg_daily_consumption: float, today: date = None) -> dict:
    """Compute stock status, expiry status, and 7-day stockout prediction for an inventory item."""
    today = today or date.today()
    qty = float(item["quantity"] or 0)
    min_level = float(item["minimum_stock_level"] or 0)
    expiry_date = item["expiry_date"]
    if isinstance(expiry_date, datetime):
        expiry_date = expiry_date.date()

    days_to_expiry = (expiry_date - today).days
    is_expired = days_to_expiry < 0
    is_expiring_soon = 0 <= days_to_expiry <= Config.EXPIRY_WARNING_DAYS
    is_low_stock = qty <= min_level

    days_until_stockout = None
    predicted_stockout_date = None
    is_stockout_warning = False

    if avg_daily_consumption > 0 and qty > 0:
        days_until_stockout = round(qty / avg_daily_consumption, 1)
        predicted_stockout_date = today + timedelta(days=int(round(days_until_stockout)))
        if days_until_stockout <= Config.STOCKOUT_WARNING_DAYS:
            is_stockout_warning = True
    elif qty <= 0:
        days_until_stockout = 0.0
        predicted_stockout_date = today
        is_stockout_warning = True

    return {
        "days_to_expiry": days_to_expiry,
        "is_expired": is_expired,
        "is_expiring_soon": is_expiring_soon,
        "is_low_stock": is_low_stock,
        "avg_daily_consumption": round(avg_daily_consumption, 2),
        "days_until_stockout": days_until_stockout,
        "predicted_stockout_date": predicted_stockout_date,
        "is_stockout_warning": is_stockout_warning,
    }


def get_avg_daily_consumption_map():
    """Return mapping of inventory_id -> average daily consumption rate."""
    rows = fetch_all(
        """
        SELECT inventory_id,
               SUM(ABS(quantity_change)) AS total_consumed,
               GREATEST(DATEDIFF(CURDATE(), MIN(DATE(created_at))) + 1, 1) AS active_days
        FROM inventory_transactions
        WHERE transaction_type = 'CONSUME'
          AND created_at >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
        GROUP BY inventory_id
        """
    )
    consumption_map = {}
    for row in rows:
        consumption_map[row["inventory_id"]] = float(row["total_consumed"] or 0) / float(row["active_days"] or 1)
    return consumption_map


def get_scheduled_daily_demand_by_medicine():
    """Fallback daily demand estimate based on active medication schedules."""
    rows = fetch_all(
        """
        SELECT medicine_id, SUM(dosage_units) AS daily_units
        FROM medication_schedules
        WHERE is_active = 1
          AND CURDATE() BETWEEN start_date AND COALESCE(end_date, '9999-12-31')
        GROUP BY medicine_id
        """
    )
    return {r["medicine_id"]: float(r["daily_units"] or 0) for r in rows}


def ensure_todays_administration_records(target_date: date = None):
    """Ensure today's active medication schedules have Pending rows in medication_administration."""
    target_date = target_date or date.today()
    schedules = fetch_all(
        """
        SELECT ms.schedule_id, ms.resident_id, ms.medicine_id, ms.scheduled_time,
               COALESCE(
                   ms.caretaker_id,
                   (SELECT cr.caretaker_id
                    FROM caretaker_residents cr
                    JOIN caretakers c ON c.caretaker_id = cr.caretaker_id
                    WHERE cr.resident_id = ms.resident_id AND cr.is_active = 1 AND c.is_active = 1
                    ORDER BY cr.assigned_at ASC
                    LIMIT 1)
               ) AS resolved_caretaker_id
        FROM medication_schedules ms
        JOIN residents r ON r.resident_id = ms.resident_id
        WHERE ms.is_active = 1
          AND r.is_active = 1
          AND %s BETWEEN ms.start_date AND COALESCE(ms.end_date, '9999-12-31')
        """,
        (target_date,),
    )
    for sched in schedules:
        execute_query(
            """
            INSERT IGNORE INTO medication_administration
                (schedule_id, resident_id, medicine_id, caretaker_id, scheduled_date, scheduled_time, status)
            VALUES (%s, %s, %s, %s, %s, %s, 'Pending')
            """,
            (
                sched["schedule_id"],
                sched["resident_id"],
                sched["medicine_id"],
                sched["resolved_caretaker_id"],
                target_date,
                _to_time(sched["scheduled_time"]),
            ),
        )


def check_medication_reminders(now: datetime = None):
    """Evaluate today's pending medications for advance reminders, due alerts, and missed alerts."""
    now = now or datetime.now()
    today = now.date()
    today_str = today.isoformat()

    ensure_todays_administration_records(today)

    pending_items = fetch_all(
        """
        SELECT ma.admin_id, ma.schedule_id, ma.resident_id, ma.medicine_id,
               ma.caretaker_id, ma.scheduled_time, ma.status,
               r.full_name AS resident_name, r.room_number,
               m.medicine_name, ms.dosage, ms.special_instructions,
               u.user_id AS caretaker_user_id,
               COALESCE(u.advance_reminder_minutes, %s) AS advance_minutes
        FROM medication_administration ma
        JOIN medication_schedules ms ON ms.schedule_id = ma.schedule_id
        JOIN residents r ON r.resident_id = ma.resident_id
        JOIN medicines m ON m.medicine_id = ma.medicine_id
        LEFT JOIN caretakers c ON c.caretaker_id = ma.caretaker_id
        LEFT JOIN users u ON u.user_id = c.user_id
        WHERE ma.scheduled_date = %s
          AND ma.status = 'Pending'
          AND ms.is_active = 1
          AND r.is_active = 1
        """,
        (Config.ADVANCE_REMINDER_DEFAULT_MINUTES, today),
    )

    grace_delta = timedelta(minutes=Config.MEDICATION_GRACE_MINUTES)

    for item in pending_items:
        sched_time = _to_time(item["scheduled_time"])
        sched_dt = datetime.combine(today, sched_time)
        adv_minutes = int(item["advance_minutes"] or Config.ADVANCE_REMINDER_DEFAULT_MINUTES)
        adv_dt = sched_dt - timedelta(minutes=adv_minutes)
        missed_dt = sched_dt + grace_delta
        time_label = sched_time.strftime("%I:%M %p")

        # 1. Advance Reminder (10-15 minutes before scheduled time)
        if adv_dt <= now < sched_dt and item["caretaker_user_id"]:
            create_notification(
                user_id=item["caretaker_user_id"],
                notification_type="upcoming_reminder",
                title=f"Upcoming Medicine in {adv_minutes} min: {item['resident_name']}",
                message=(
                    f"Room {item['room_number']} — {item['resident_name']}: "
                    f"{item['medicine_name']} ({item['dosage']}) scheduled at {time_label}."
                ),
                related_entity_type="medication_administration",
                related_entity_id=item["admin_id"],
                dedup_key=f"upcoming:{item['schedule_id']}:{today_str}:u{item['caretaker_user_id']}",
            )

        # 2. Due Medication Alert
        elif sched_dt <= now <= missed_dt:
            if item["caretaker_user_id"]:
                create_notification(
                    user_id=item["caretaker_user_id"],
                    notification_type="medication_due",
                    title=f"Medication Due Now: {item['resident_name']} (Room {item['room_number']})",
                    message=(
                        f"Administer {item['medicine_name']} ({item['dosage']}) to "
                        f"{item['resident_name']} in Room {item['room_number']} (Scheduled: {time_label})."
                    ),
                    related_entity_type="medication_administration",
                    related_entity_id=item["admin_id"],
                    dedup_key=f"due:{item['schedule_id']}:{today_str}:u{item['caretaker_user_id']}",
                )

        # 3. Missed Medication Alert (after grace window without manual confirmation)
        elif now > missed_dt:
            execute_query(
                "UPDATE medication_administration SET status = 'Missed' WHERE admin_id = %s AND status = 'Pending'",
                (item["admin_id"],),
            )
            msg = (
                f"Missed dose for {item['resident_name']} (Room {item['room_number']}): "
                f"{item['medicine_name']} ({item['dosage']}) was scheduled for {time_label}."
            )
            if item["caretaker_id"]:
                notify_caretaker(
                    item["caretaker_id"],
                    "missed_medication",
                    f"Missed Medication: {item['resident_name']}",
                    msg,
                    related_entity_type="medication_administration",
                    related_entity_id=item["admin_id"],
                    dedup_prefix=f"missed:{item['schedule_id']}:{today_str}",
                )
            notify_admins(
                "missed_medication",
                f"Missed Medication Alert: {item['resident_name']}",
                msg,
                related_entity_type="medication_administration",
                related_entity_id=item["admin_id"],
                dedup_prefix=f"missed:{item['schedule_id']}:{today_str}",
            )


def _get_relevant_caretakers_for_medicine(medicine_id, medicine_name):
    rows = fetch_all(
        """
        SELECT DISTINCT COALESCE(ms.caretaker_id, cr.caretaker_id) AS caretaker_id
        FROM medication_schedules ms
        JOIN medicines m ON m.medicine_id = ms.medicine_id
        JOIN residents r ON r.resident_id = ms.resident_id
        LEFT JOIN caretaker_residents cr ON cr.resident_id = r.resident_id AND cr.is_active = 1
        WHERE ms.is_active = 1 AND r.is_active = 1
          AND (ms.medicine_id = %s OR LOWER(m.medicine_name) = LOWER(%s))
        """,
        (medicine_id or 0, medicine_name),
    )
    return [r["caretaker_id"] for r in rows if r["caretaker_id"]]


def check_inventory_and_expiry(today: date = None):
    """Check low stock, 7-day predicted stockout, 7-day expiry warning, and expired medicines."""
    today = today or date.today()
    today_str = today.isoformat()
    items = fetch_all("SELECT * FROM medicine_inventory")
    consumption_map = get_avg_daily_consumption_map()
    scheduled_demand = get_scheduled_daily_demand_by_medicine()

    for item in items:
        inv_id = item["inventory_id"]
        avg_rate = consumption_map.get(inv_id, 0.0)
        if avg_rate <= 0 and item["medicine_id"]:
            avg_rate = scheduled_demand.get(item["medicine_id"], 0.0)

        analytics = compute_inventory_analytics(item, avg_rate, today=today)
        caretaker_ids = _get_relevant_caretakers_for_medicine(item["medicine_id"], item["medicine_name"])

        def _dispatch(notif_type, title, message, prefix):
            notify_admins(notif_type, title, message, "medicine_inventory", inv_id, dedup_prefix=prefix)
            for ct_id in caretaker_ids:
                notify_caretaker(ct_id, notif_type, title, message, "medicine_inventory", inv_id, dedup_prefix=prefix)

        if analytics["is_expired"]:
            _dispatch(
                "expired_medicine",
                f"Expired Medicine: {item['medicine_name']}",
                f"Batch {item['batch_number']} ({item['inventory_code']}) expired on {item['expiry_date']}. Remove from active dispensing.",
                f"expired:{inv_id}:{today_str}",
            )
        elif analytics["is_expiring_soon"]:
            _dispatch(
                "expiry_warning",
                f"Expiring Soon: {item['medicine_name']}",
                f"Batch {item['batch_number']} ({item['inventory_code']}) expires in {analytics['days_to_expiry']} day(s) on {item['expiry_date']}.",
                f"exp_warn:{inv_id}:{today_str}",
            )

        if analytics["is_low_stock"]:
            _dispatch(
                "low_stock",
                f"Low Stock Alert: {item['medicine_name']}",
                f"Stock for {item['medicine_name']} (Batch {item['batch_number']}) is {item['quantity']} {item['unit']} (Minimum: {item['minimum_stock_level']}).",
                f"low_stock:{inv_id}:{today_str}",
            )

        if analytics["is_stockout_warning"] and not analytics["is_expired"]:
            days_left = analytics["days_until_stockout"]
            _dispatch(
                "stockout_prediction",
                f"Predicted Stockout: {item['medicine_name']}",
                f"Based on consumption ({analytics['avg_daily_consumption']} {item['unit']}/day), {item['medicine_name']} may run out in ~{days_left} day(s) ({analytics['predicted_stockout_date']}).",
                f"stockout:{inv_id}:{today_str}",
            )


def run_all_checks():
    try:
        check_medication_reminders()
        check_inventory_and_expiry()
    except Exception as exc:
        logger.exception("Scheduler check failed: %s", exc)


def init_scheduler(app):
    """Initialize APScheduler jobs once."""
    if app.config.get("TESTING"):
        return
    if not scheduler.running:
        scheduler.add_job(
            func=check_medication_reminders,
            trigger="interval",
            seconds=60,
            id="medication_reminder_job",
            replace_existing=True,
            max_instances=1,
        )
        scheduler.add_job(
            func=check_inventory_and_expiry,
            trigger="interval",
            minutes=15,
            id="inventory_expiry_job",
            replace_existing=True,
            max_instances=1,
        )
        scheduler.start()
