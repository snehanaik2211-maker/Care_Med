import argparse
import os
import sys
import getpass
from datetime import date, datetime, time, timedelta
import mysql.connector
from flask_bcrypt import Bcrypt

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from config import Config  # noqa: E402


def seed_demo_data(cursor, conn):
    """Populate all 13 CARE_MED tables with realistic showcase demo data (idempotent)."""
    cursor.execute("SELECT COUNT(*) FROM residents")
    if cursor.fetchone()[0] > 0:
        print("[INFO] Showcase demo data already present (residents table not empty). Skipping seed.")
        return

    bcrypt = Bcrypt()
    caretaker_pw_hash = bcrypt.generate_password_hash("Care@123").decode("utf-8")
    today = date.today()
    now = datetime.now()

    # Ensure we have an admin user_id for recorded_by / performed_by references
    cursor.execute("SELECT user_id FROM users WHERE role = 'admin' ORDER BY user_id ASC LIMIT 1")
    admin_row = cursor.fetchone()
    admin_user_id = admin_row[0] if admin_row else None

    # 1 & 2. Demo Caretaker Users + Caretakers
    demo_caretakers = [
        ("CT-0001", "Maya Nair", "maya.caretaker@gmail.com", "9876500001", "B.Sc. Nursing (Geriatrics)", "9876500091"),
        ("CT-0002", "Rohan Deshmukh", "rohan.caretaker@gmail.com", "9876500002", "Senior Care Specialist", "9876500092"),
        ("CT-0003", "Priya Sharma", "priya.caretaker@gmail.com", "9876500003", "Certified Medication Aide", "9876500093"),
    ]
    caretaker_ids = {}
    caretaker_user_ids = {}
    for code, name, email, phone, qual, emerg in demo_caretakers:
        cursor.execute(
            "SELECT user_id FROM users WHERE LOWER(email) = LOWER(%s) OR phone = %s LIMIT 1",
            (email, phone),
        )
        existing_u = cursor.fetchone()
        if existing_u:
            uid = existing_u[0]
        else:
            cursor.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role, is_active, advance_reminder_minutes, sound_enabled)
                VALUES (%s, %s, %s, %s, 'caretaker', 1, 15, 1)
                """,
                (name, email, phone, caretaker_pw_hash),
            )
            uid = cursor.lastrowid

        cursor.execute("SELECT caretaker_id FROM caretakers WHERE user_id = %s", (uid,))
        existing_ct = cursor.fetchone()
        if existing_ct:
            ct_id = existing_ct[0]
        else:
            # Ensure caretaker_code does not collide with manually created caretakers
            actual_code = code
            suffix_num = int(code.split("-")[1])
            while True:
                cursor.execute("SELECT 1 FROM caretakers WHERE caretaker_code = %s", (actual_code,))
                if not cursor.fetchone():
                    break
                suffix_num += 1
                actual_code = f"CT-{suffix_num:04d}"
            cursor.execute(
                """
                INSERT INTO caretakers (caretaker_code, user_id, qualification, emergency_contact, is_active)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (actual_code, uid, qual, emerg),
            )
            ct_id = cursor.lastrowid
        caretaker_ids[code] = ct_id
        caretaker_user_ids[code] = uid

    # 3. Residents
    demo_residents = [
        ("RES-0001", "Eleanor Vance", 79, "Female", "101", "Penicillin", "Hypertension, Mild Osteoarthritis", today - timedelta(days=420), "Monitor morning blood pressure before medication."),
        ("RES-0002", "Arthur Pendelton", 83, "Male", "102", "Sulfa Drugs", "Type 2 Diabetes, Mild Cognitive Impairment", today - timedelta(days=310), "Requires assistance with evening glucose check."),
        ("RES-0003", "Kamala Devi", 76, "Female", "103", "None", "Hyperlipidemia, Acid Reflux (GERD)", today - timedelta(days=240), "Prefers warm water with morning capsules."),
        ("RES-0004", "George Miller", 85, "Male", "201", "Aspirin", "Chronic Constipation, Hypertension", today - timedelta(days=190), "Encourage hydration throughout afternoon."),
        ("RES-0005", "Lakshmi Narayan", 74, "Female", "202", "Peanuts", "Type 2 Diabetes, High Cholesterol", today - timedelta(days=120), "Low-sugar diet plan."),
        ("RES-0006", "Edward Thompson", 81, "Male", "203", "Latex", "Early-Stage Dementia, GERD", today - timedelta(days=65), "Gentle verbal reminders during dose administration."),
    ]
    resident_ids = {}
    for code, name, age, gender, room, allergies, conds, adm_date, notes in demo_residents:
        cursor.execute(
            """
            INSERT INTO residents
                (resident_code, full_name, age, gender, room_number, allergies, medical_conditions, admission_date, medical_notes, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
            """,
            (code, name, age, gender, room, allergies, conds, adm_date, notes),
        )
        resident_ids[code] = cursor.lastrowid

    # 4. Caretaker-Resident Assignments (2 residents per caretaker)
    assignments = [
        ("CT-0001", "RES-0001"),
        ("CT-0001", "RES-0002"),
        ("CT-0002", "RES-0003"),
        ("CT-0002", "RES-0004"),
        ("CT-0003", "RES-0005"),
        ("CT-0003", "RES-0006"),
    ]
    for ct_code, res_code in assignments:
        cursor.execute(
            "INSERT INTO caretaker_residents (caretaker_id, resident_id, is_active) VALUES (%s, %s, 1)",
            (caretaker_ids[ct_code], resident_ids[res_code]),
        )

    # 5. Medicines Catalog
    demo_medicines = [
        ("MED-0001", "Amlodipine 5mg", "Amlodipine Besylate", "Antihypertensive", "tablets", "Calcium channel blocker for blood pressure control."),
        ("MED-0002", "Metformin 500mg", "Metformin HCl", "Antidiabetic", "tablets", "Oral blood glucose management."),
        ("MED-0003", "Atorvastatin 10mg", "Atorvastatin Calcium", "Statin", "tablets", "Lipid-lowering cholesterol medication."),
        ("MED-0004", "Donepezil 5mg", "Donepezil HCl", "Neurological", "tablets", "Supports memory and cognitive function."),
        ("MED-0005", "Pantoprazole 40mg", "Pantoprazole Sodium", "Gastrointestinal", "capsules", "Proton pump inhibitor for acid reflux."),
        ("MED-0006", "Lactulose Syrup", "Lactulose Solution", "Laxative", "ml", "Osmotic laxative oral solution."),
    ]
    medicine_ids = {}
    for code, name, generic, cat, unit, desc in demo_medicines:
        cursor.execute(
            """
            INSERT INTO medicines (medicine_code, medicine_name, generic_name, category, unit, description)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (code, name, generic, cat, unit, desc),
        )
        medicine_ids[code] = cursor.lastrowid

    # 6. Medication Schedules
    demo_schedules = [
        ("RES-0001", "MED-0001", "CT-0001", "1 tablet", 1.0, "Once Daily", time(8, 0), today - timedelta(days=30), None, "Take after breakfast; check BP."),
        ("RES-0002", "MED-0002", "CT-0001", "1 tablet", 1.0, "Twice Daily (Morning)", time(8, 30), today - timedelta(days=30), None, "Give with morning meal."),
        ("RES-0002", "MED-0004", "CT-0001", "1 tablet", 1.0, "Once Daily (Night)", time(21, 0), today - timedelta(days=20), None, "Administer before bedtime."),
        ("RES-0003", "MED-0005", "CT-0002", "1 capsule", 1.0, "Once Daily", time(7, 30), today - timedelta(days=25), None, "30 minutes before breakfast."),
        ("RES-0003", "MED-0003", "CT-0002", "1 tablet", 1.0, "Once Daily (Evening)", time(20, 30), today - timedelta(days=25), None, "Take after dinner."),
        ("RES-0004", "MED-0001", "CT-0002", "1 tablet", 1.0, "Once Daily", time(9, 0), today - timedelta(days=15), None, "With full glass of water."),
        ("RES-0005", "MED-0002", "CT-0003", "1 tablet", 1.0, "Once Daily", time(13, 0), today - timedelta(days=20), None, "Take with lunch."),
        ("RES-0006", "MED-0005", "CT-0003", "1 capsule", 1.0, "Once Daily", time(22, 45), today - timedelta(days=10), None, "Swallow whole; do not crush."),
    ]
    schedule_records = []
    for res_code, med_code, ct_code, dosage, units, freq, stime, sdate, edate, inst in demo_schedules:
        cursor.execute(
            """
            INSERT INTO medication_schedules
                (resident_id, medicine_id, caretaker_id, dosage, dosage_units, frequency,
                 scheduled_time, start_date, end_date, special_instructions, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
            """,
            (resident_ids[res_code], medicine_ids[med_code], caretaker_ids[ct_code], dosage, units, freq, stime, sdate, edate, inst),
        )
        schedule_records.append((cursor.lastrowid, res_code, med_code, ct_code, stime))

    # 7. Medication Administration (Yesterday completed + Today mix of Administered, Missed, Pending)
    yesterday = today - timedelta(days=1)
    first_admin_id = None
    for idx, (sched_id, res_code, med_code, ct_code, stime) in enumerate(schedule_records):
        ct_uid = caretaker_user_ids[ct_code]
        # Yesterday's completed log
        cursor.execute(
            """
            INSERT INTO medication_administration
                (schedule_id, resident_id, medicine_id, caretaker_id, administered_by_user_id,
                 scheduled_date, scheduled_time, status, administered_at, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'Administered', %s, %s)
            """,
            (
                sched_id,
                resident_ids[res_code],
                medicine_ids[med_code],
                caretaker_ids[ct_code],
                ct_uid,
                yesterday,
                stime,
                datetime.combine(yesterday, stime) + timedelta(minutes=4),
                "Taken smoothly",
            ),
        )
        if first_admin_id is None:
            first_admin_id = cursor.lastrowid

        # Today's status mix for showcase
        if idx in (0, 1, 3):
            status = "Administered"
            adm_at = datetime.combine(today, stime) + timedelta(minutes=5)
            adm_uid = ct_uid
            note = "Confirmed on round"
        elif idx == 5:
            status = "Missed"
            adm_at = None
            adm_uid = None
            note = "Resident asleep during scheduled window"
        else:
            status = "Pending"
            adm_at = None
            adm_uid = None
            note = None

        cursor.execute(
            """
            INSERT INTO medication_administration
                (schedule_id, resident_id, medicine_id, caretaker_id, administered_by_user_id,
                 scheduled_date, scheduled_time, status, administered_at, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                sched_id,
                resident_ids[res_code],
                medicine_ids[med_code],
                caretaker_ids[ct_code],
                adm_uid,
                today,
                stime,
                status,
                adm_at,
                note,
            ),
        )

    # 8. Medical History (Longitudinal records)
    demo_history = [
        ("RES-0001", "Essential Hypertension (2016)", "Left Knee Replacement (2019)", "Osteoarthritis", "Lisinopril 10mg (switched to Amlodipine)", "Penicillin", "St. Jude Hospital (2019) - Orthopedic recovery", "BP stable around 128/82 mmHg.", today - timedelta(days=45), admin_user_id),
        ("RES-0002", "Type 2 Diabetes (2014)", "Cataract Surgery (2021)", "Mild Cognitive Impairment", "Glimepiride 1mg", "Sulfa Drugs", "City General (2021) - Outpatient eye surgery", "Fasting blood sugar 118 mg/dL.", today - timedelta(days=30), caretaker_user_ids["CT-0001"]),
        ("RES-0003", "GERD, Hyperlipidemia (2018)", "None", "Seasonal allergies", "Omeprazole 20mg", "None", "None", "No heartburn reported this month.", today - timedelta(days=20), caretaker_user_ids["CT-0002"]),
        ("RES-0004", "Hypertension (2012)", "Appendectomy (1998)", "Chronic Constipation", "Losartan 50mg", "Aspirin", "Metro Hospital (2023) - Dehydration observation", "Hydration improved with scheduled water intake.", today - timedelta(days=15), caretaker_user_ids["CT-0002"]),
        ("RES-0005", "Type 2 Diabetes (2019)", "None", "Dyslipidemia", "Metformin 500mg", "Peanuts", "None", "Good adherence to low-glycemic meals.", today - timedelta(days=12), caretaker_user_ids["CT-0003"]),
        ("RES-0006", "Early-Stage Dementia (2022)", "Cholecystectomy (2015)", "GERD", "Rivastigmine patch", "Latex", "Carewell Clinic (2022) - Cognitive evaluation", "Responds well to calm evening routine.", today - timedelta(days=7), caretaker_user_ids["CT-0003"]),
    ]
    for res_code, diseases, surg, conds, prev_meds, allergies, hosp, obs, rec_date, rec_uid in demo_history:
        cursor.execute(
            """
            INSERT INTO medical_history
                (resident_id, previous_diseases, past_surgeries, previous_conditions,
                 previous_medications, allergies, hospital_admissions, medical_observations,
                 record_date, recorded_by_user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (resident_ids[res_code], diseases, surg, conds, prev_meds, allergies, hosp, obs, rec_date, rec_uid),
        )

    # 9. Medicine Inventory (Showcasing Healthy, Low Stock + 7-day Stockout, Expiring Soon, Expired)
    demo_inventory = [
        ("INV-0001", "MED-0001", "Amlodipine 5mg", 90.0, "tablets", "AML-2026-01", today + timedelta(days=180), today - timedelta(days=30), 20.0, "Apollo Pharmacy Supply"),
        ("INV-0002", "MED-0002", "Metformin 500mg", 8.0, "tablets", "MET-2026-04", today + timedelta(days=95), today - timedelta(days=25), 15.0, "MedPlus Distributors"),
        ("INV-0003", "MED-0003", "Atorvastatin 10mg", 60.0, "tablets", "ATV-2026-02", today + timedelta(days=210), today - timedelta(days=20), 15.0, "Apollo Pharmacy Supply"),
        ("INV-0004", "MED-0004", "Donepezil 5mg", 42.0, "tablets", "DON-2026-07", today + timedelta(days=150), today - timedelta(days=18), 10.0, "NeuroCare Pharma"),
        ("INV-0005", "MED-0005", "Pantoprazole 40mg", 24.0, "capsules", "PAN-2025-11", today + timedelta(days=4), today - timedelta(days=90), 10.0, "MedPlus Distributors"),
        ("INV-0006", "MED-0006", "Lactulose Syrup", 120.0, "ml", "LAC-2025-05", today - timedelta(days=3), today - timedelta(days=180), 50.0, "CareWell Supplies"),
    ]
    inventory_ids = {}
    for inv_code, med_code, med_name, qty, unit, batch, exp_date, pur_date, min_lvl, supplier in demo_inventory:
        cursor.execute(
            """
            INSERT INTO medicine_inventory
                (inventory_code, medicine_id, medicine_name, quantity, unit, batch_number,
                 expiry_date, purchase_date, minimum_stock_level, supplier_info)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (inv_code, medicine_ids[med_code], med_name, qty, unit, batch, exp_date, pur_date, min_lvl, supplier),
        )
        inventory_ids[inv_code] = cursor.lastrowid

    # 10. Inventory Transactions (Restock + Consumption history for stockout prediction)
    demo_tx = [
        ("INV-0001", "RESTOCK", 100.0, 100.0, None, "Initial stock received", admin_user_id, now - timedelta(days=10)),
        ("INV-0001", "CONSUME", -10.0, 90.0, first_admin_id, "Daily hypertension rounds", caretaker_user_ids["CT-0001"], now - timedelta(days=1)),
        ("INV-0002", "RESTOCK", 28.0, 28.0, None, "Monthly diabetes refill", admin_user_id, now - timedelta(days=10)),
        ("INV-0002", "CONSUME", -20.0, 8.0, None, "Daily Metformin consumption (2 tablets/day)", caretaker_user_ids["CT-0001"], now - timedelta(days=1)),
        ("INV-0005", "RESTOCK", 40.0, 40.0, None, "GERD medication batch", admin_user_id, now - timedelta(days=16)),
        ("INV-0005", "CONSUME", -16.0, 24.0, None, "Daily Pantoprazole administration", caretaker_user_ids["CT-0002"], now - timedelta(days=1)),
    ]
    for inv_code, tx_type, qchange, balance, ref_id, notes, uid, created_ts in demo_tx:
        cursor.execute(
            """
            INSERT INTO inventory_transactions
                (inventory_id, transaction_type, quantity_change, balance_after,
                 reference_admin_id, notes, performed_by_user_id, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (inventory_ids[inv_code], tx_type, qchange, balance, ref_id, notes, uid, created_ts),
        )

    # 11. Shifts (Morning, Afternoon, Evening, Night)
    demo_shifts = [
        ("Morning Duty", "Morning", time(6, 0), time(14, 0), "Morning vitals, breakfast rounds, and morning medications."),
        ("Afternoon Duty", "Afternoon", time(14, 0), time(20, 0), "Lunch medications, afternoon hydration, and physiotherapy support."),
        ("Evening Duty", "Evening", time(16, 0), time(22, 0), "Evening rounds, dinner medications, and resident check-ins."),
        ("Night Watch", "Night", time(22, 0), time(6, 0), "Bedtime medications and overnight monitoring."),
    ]
    shift_ids = {}
    for sname, stype, stime, etime, sdesc in demo_shifts:
        cursor.execute(
            """
            INSERT INTO shifts (shift_name, shift_type, start_time, end_time, description, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (sname, stype, stime, etime, sdesc),
        )
        shift_ids[stype] = cursor.lastrowid

    # 12. Shift Assignments (Today + full 7-day week)
    for offset in range(7):
        sdate = today + timedelta(days=offset)
        week_plan = [
            ("Morning", "CT-0001", "Wing A morning medication round"),
            ("Afternoon", "CT-0002", "Wing A & B afternoon care"),
            ("Evening", "CT-0003", "Evening dinner & bedtime meds"),
        ]
        for stype, ct_code, note in week_plan:
            cursor.execute(
                """
                INSERT IGNORE INTO shift_assignments (shift_id, caretaker_id, shift_date, notes)
                VALUES (%s, %s, %s, %s)
                """,
                (shift_ids[stype], caretaker_ids[ct_code], sdate, note),
            )

    # 13. Notifications (Unread & Read alerts for Admin and Caretakers)
    demo_notifs = [
        (admin_user_id, "low_stock", "Low Stock Alert: Metformin 500mg", "Stock for Metformin 500mg (Batch MET-2026-04) is 8.0 tablets (Minimum: 15.0).", "medicine_inventory", inventory_ids["INV-0002"], "demo_low_stock_admin", 0),
        (admin_user_id, "stockout_prediction", "Predicted Stockout: Metformin 500mg", "Based on consumption (2.0 tablets/day), Metformin 500mg may run out in ~4.0 day(s).", "medicine_inventory", inventory_ids["INV-0002"], "demo_stockout_admin", 0),
        (admin_user_id, "expiry_warning", "Expiring Soon: Pantoprazole 40mg", "Batch PAN-2025-11 (INV-0005) expires in 4 day(s).", "medicine_inventory", inventory_ids["INV-0005"], "demo_exp_warn_admin", 0),
        (admin_user_id, "expired_medicine", "Expired Medicine: Lactulose Syrup", "Batch LAC-2025-05 (INV-0006) expired 3 day(s) ago. Remove from dispensing.", "medicine_inventory", inventory_ids["INV-0006"], "demo_expired_admin", 0),
        (admin_user_id, "missed_medication", "Missed Medication Alert: George Miller", "Missed dose for George Miller (Room 201): Amlodipine 5mg (1 tablet) scheduled at 09:00 AM.", "medication_administration", None, "demo_missed_admin", 1),
        (caretaker_user_ids["CT-0001"], "low_stock", "Low Stock Alert: Metformin 500mg", "Metformin 500mg stock is low (8.0 tablets left) for your resident Arthur Pendelton (Rm 102).", "medicine_inventory", inventory_ids["INV-0002"], "demo_low_stock_ct1", 0),
        (caretaker_user_ids["CT-0001"], "upcoming_reminder", "Upcoming Night Dose: Arthur Pendelton", "Room 102 — Arthur Pendelton: Donepezil 5mg (1 tablet) scheduled at 09:00 PM.", "medication_schedules", None, "demo_upcoming_ct1", 0),
        (caretaker_user_ids["CT-0001"], "shift_assigned", "Weekly Schedule Confirmed", "Morning Duty (06:00 AM - 02:00 PM) assigned for this week.", "shifts", shift_ids["Morning"], "demo_shift_ct1", 1),
        (caretaker_user_ids["CT-0002"], "expiry_warning", "Expiring Soon: Pantoprazole 40mg", "Batch PAN-2025-11 expires in 4 day(s). Used by Kamala Devi (Rm 103).", "medicine_inventory", inventory_ids["INV-0005"], "demo_exp_ct2", 0),
        (caretaker_user_ids["CT-0002"], "missed_medication", "Missed Medication: George Miller", "George Miller (Room 201) missed 09:00 AM Amlodipine 5mg dose.", "medication_administration", None, "demo_missed_ct2", 0),
        (caretaker_user_ids["CT-0003"], "resident_assigned", "Assigned Residents Ready", "Lakshmi Narayan (Rm 202) and Edward Thompson (Rm 203) are assigned to your care.", "caretakers", caretaker_ids["CT-0003"], "demo_res_ct3", 0),
    ]
    for uid, ntype, title, msg, ent_type, ent_id, dkey, is_read in demo_notifs:
        if not uid:
            continue
        cursor.execute(
            """
            INSERT IGNORE INTO notifications
                (user_id, notification_type, title, message, related_entity_type,
                 related_entity_id, dedup_key, is_read, is_popup_shown)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1)
            """,
            (uid, ntype, title, msg, ent_type, ent_id, dkey, is_read),
        )

    conn.commit()
    print("[OK] Showcase demo data populated across all 13 tables.")


def initialize_database(
    admin_name=None,
    admin_email=None,
    admin_phone=None,
    admin_password=None,
    seed_demo=True,
):
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        schema_sql = f.read()

    conn = mysql.connector.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        use_pure=True,
    )
    cursor = conn.cursor()
    for statement in [s.strip() for s in schema_sql.split(";") if s.strip()]:
        cursor.execute(statement)
    conn.commit()
    print(f"[OK] Database '{Config.MYSQL_DATABASE}' and all 13 tables initialized.")

    cursor.execute(f"USE `{Config.MYSQL_DATABASE}`")
    cursor.execute(
        """
        SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'users' AND COLUMN_NAME = 'popups_enabled'
        """,
        (Config.MYSQL_DATABASE,),
    )
    if cursor.fetchone()[0] == 0:
        cursor.execute("ALTER TABLE users ADD COLUMN popups_enabled TINYINT(1) NOT NULL DEFAULT 1 AFTER sound_enabled")
        conn.commit()
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'")
    admin_count = cursor.fetchone()[0]

    if admin_count == 0:
        print("\nNo administrator account found. Creating Administrator account:")
        admin_name = admin_name or os.environ.get("ADMIN_NAME") or "CARE_MED Admin"
        admin_email = admin_email or os.environ.get("ADMIN_EMAIL") or "admin@gmail.com"
        admin_phone = admin_phone or os.environ.get("ADMIN_PHONE") or "9876543210"
        if not admin_password:
            admin_password = os.environ.get("ADMIN_PASSWORD") or (
                "Admin@123" if seed_demo else getpass.getpass("Admin Password: ")
            )

        if not all([admin_name, admin_email, admin_phone, admin_password]):
            raise ValueError("All administrator fields are required.")

        bcrypt = Bcrypt()
        pw_hash = bcrypt.generate_password_hash(admin_password).decode("utf-8")
        cursor.execute(
            """
            INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, 'admin', 1)
            """,
            (admin_name, admin_email.lower(), admin_phone, pw_hash),
        )
        conn.commit()
        print(f"[OK] Administrator account created for {admin_email}.")
    else:
        print(f"[INFO] {admin_count} administrator account(s) already exist. Skipping creation.")

    if seed_demo:
        seed_demo_data(cursor, conn)

    cursor.close()
    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Initialize CARE_MED MySQL database, admin user, and showcase demo data.")
    parser.add_argument("--admin-name", help="Initial admin full name")
    parser.add_argument("--admin-email", help="Initial admin email")
    parser.add_argument("--admin-phone", help="Initial admin phone number")
    parser.add_argument("--admin-password", help="Initial admin password")
    parser.add_argument("--no-demo", action="store_true", help="Initialize empty schema + admin only without demo data")
    args = parser.parse_args()
    initialize_database(
        admin_name=args.admin_name,
        admin_email=args.admin_email,
        admin_phone=args.admin_phone,
        admin_password=args.admin_password,
        seed_demo=not args.no_demo,
    )
