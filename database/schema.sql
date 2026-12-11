-- CARE_MED: Medication Management System for an Old Age Home
-- Complete MySQL Database Schema (13 Core Tables)

CREATE DATABASE IF NOT EXISTS care_med
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE care_med;

-- 1. Users (Administrators & Caretakers authentication and preferences)
CREATE TABLE IF NOT EXISTS users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    phone VARCHAR(25) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('admin', 'caretaker') NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    reset_token VARCHAR(128) NULL,
    reset_token_expires DATETIME NULL,
    advance_reminder_minutes INT NOT NULL DEFAULT 15,
    sound_enabled TINYINT(1) NOT NULL DEFAULT 1,
    popups_enabled TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_users_role_active (role, is_active)
) ENGINE=InnoDB;

-- 2. Caretakers (Profile details linked to users)
CREATE TABLE IF NOT EXISTS caretakers (
    caretaker_id INT AUTO_INCREMENT PRIMARY KEY,
    caretaker_code VARCHAR(20) NOT NULL UNIQUE,
    user_id INT NOT NULL UNIQUE,
    qualification VARCHAR(120) NULL,
    emergency_contact VARCHAR(30) NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_caretakers_user
        FOREIGN KEY (user_id) REFERENCES users(user_id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 3. Residents
CREATE TABLE IF NOT EXISTS residents (
    resident_id INT AUTO_INCREMENT PRIMARY KEY,
    resident_code VARCHAR(20) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    age INT NOT NULL,
    gender ENUM('Male', 'Female', 'Other') NOT NULL,
    room_number VARCHAR(20) NOT NULL,
    allergies TEXT NULL,
    medical_conditions TEXT NULL,
    admission_date DATE NOT NULL,
    medical_notes TEXT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_residents_name (full_name),
    INDEX idx_residents_room (room_number),
    INDEX idx_residents_active (is_active)
) ENGINE=InnoDB;

-- 4. Caretaker-Resident Assignments
CREATE TABLE IF NOT EXISTS caretaker_residents (
    assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    caretaker_id INT NOT NULL,
    resident_id INT NOT NULL,
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    UNIQUE KEY uq_caretaker_resident (caretaker_id, resident_id),
    CONSTRAINT fk_cr_caretaker
        FOREIGN KEY (caretaker_id) REFERENCES caretakers(caretaker_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_cr_resident
        FOREIGN KEY (resident_id) REFERENCES residents(resident_id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 5. Medicines (Catalog)
CREATE TABLE IF NOT EXISTS medicines (
    medicine_id INT AUTO_INCREMENT PRIMARY KEY,
    medicine_code VARCHAR(20) NOT NULL UNIQUE,
    medicine_name VARCHAR(150) NOT NULL,
    generic_name VARCHAR(150) NULL,
    category VARCHAR(80) NULL,
    unit VARCHAR(40) NOT NULL DEFAULT 'tablets',
    description TEXT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_medicines_name (medicine_name)
) ENGINE=InnoDB;

-- 6. Medication Schedules (Medicines assigned to specific residents with dosage & timing)
CREATE TABLE IF NOT EXISTS medication_schedules (
    schedule_id INT AUTO_INCREMENT PRIMARY KEY,
    resident_id INT NOT NULL,
    medicine_id INT NOT NULL,
    caretaker_id INT NULL,
    dosage VARCHAR(80) NOT NULL,
    dosage_units DECIMAL(10, 2) NOT NULL DEFAULT 1.00,
    frequency VARCHAR(80) NOT NULL,
    scheduled_time TIME NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NULL,
    special_instructions TEXT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_sched_active_dates (is_active, start_date, end_date),
    INDEX idx_sched_time (scheduled_time),
    CONSTRAINT fk_sched_resident
        FOREIGN KEY (resident_id) REFERENCES residents(resident_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_sched_medicine
        FOREIGN KEY (medicine_id) REFERENCES medicines(medicine_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_sched_caretaker
        FOREIGN KEY (caretaker_id) REFERENCES caretakers(caretaker_id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 7. Medication Administration (Daily execution & confirmation log)
CREATE TABLE IF NOT EXISTS medication_administration (
    admin_id INT AUTO_INCREMENT PRIMARY KEY,
    schedule_id INT NOT NULL,
    resident_id INT NOT NULL,
    medicine_id INT NOT NULL,
    caretaker_id INT NULL,
    administered_by_user_id INT NULL,
    scheduled_date DATE NOT NULL,
    scheduled_time TIME NOT NULL,
    status ENUM('Pending', 'Administered', 'Missed') NOT NULL DEFAULT 'Pending',
    administered_at DATETIME NULL,
    notes TEXT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uq_sched_date (schedule_id, scheduled_date),
    INDEX idx_med_admin_date_status (scheduled_date, status),
    CONSTRAINT fk_ma_schedule
        FOREIGN KEY (schedule_id) REFERENCES medication_schedules(schedule_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_ma_resident
        FOREIGN KEY (resident_id) REFERENCES residents(resident_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_ma_medicine
        FOREIGN KEY (medicine_id) REFERENCES medicines(medicine_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_ma_caretaker
        FOREIGN KEY (caretaker_id) REFERENCES caretakers(caretaker_id)
        ON DELETE SET NULL ON UPDATE CASCADE,
    CONSTRAINT fk_ma_user
        FOREIGN KEY (administered_by_user_id) REFERENCES users(user_id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 8. Medical History (Append-preserving longitudinal resident records)
CREATE TABLE IF NOT EXISTS medical_history (
    history_id INT AUTO_INCREMENT PRIMARY KEY,
    resident_id INT NOT NULL,
    previous_diseases TEXT NULL,
    past_surgeries TEXT NULL,
    previous_conditions TEXT NULL,
    previous_medications TEXT NULL,
    allergies TEXT NULL,
    hospital_admissions TEXT NULL,
    medical_observations TEXT NULL,
    record_date DATE NOT NULL,
    recorded_by_user_id INT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_mh_resident_date (resident_id, record_date),
    CONSTRAINT fk_mh_resident
        FOREIGN KEY (resident_id) REFERENCES residents(resident_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_mh_user
        FOREIGN KEY (recorded_by_user_id) REFERENCES users(user_id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 9. Medicine Inventory (Stock, batches, expiry, minimum thresholds)
CREATE TABLE IF NOT EXISTS medicine_inventory (
    inventory_id INT AUTO_INCREMENT PRIMARY KEY,
    inventory_code VARCHAR(20) NOT NULL UNIQUE,
    medicine_id INT NULL,
    medicine_name VARCHAR(150) NOT NULL,
    quantity DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
    unit VARCHAR(40) NOT NULL DEFAULT 'tablets',
    batch_number VARCHAR(80) NOT NULL,
    expiry_date DATE NOT NULL,
    purchase_date DATE NOT NULL,
    minimum_stock_level DECIMAL(10, 2) NOT NULL DEFAULT 10.00,
    supplier_info VARCHAR(200) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_inv_expiry (expiry_date),
    INDEX idx_inv_medicine (medicine_id),
    CONSTRAINT fk_inv_medicine
        FOREIGN KEY (medicine_id) REFERENCES medicines(medicine_id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 10. Inventory Transactions (Restock, consumption, adjustments for stockout prediction)
CREATE TABLE IF NOT EXISTS inventory_transactions (
    transaction_id INT AUTO_INCREMENT PRIMARY KEY,
    inventory_id INT NOT NULL,
    transaction_type ENUM('RESTOCK', 'CONSUME', 'ADJUST', 'EXPIRED_DISPOSAL') NOT NULL,
    quantity_change DECIMAL(10, 2) NOT NULL,
    balance_after DECIMAL(10, 2) NOT NULL,
    reference_admin_id INT NULL,
    notes VARCHAR(255) NULL,
    performed_by_user_id INT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_it_inv_type_created (inventory_id, transaction_type, created_at),
    CONSTRAINT fk_it_inventory
        FOREIGN KEY (inventory_id) REFERENCES medicine_inventory(inventory_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_it_admin
        FOREIGN KEY (reference_admin_id) REFERENCES medication_administration(admin_id)
        ON DELETE SET NULL ON UPDATE CASCADE,
    CONSTRAINT fk_it_user
        FOREIGN KEY (performed_by_user_id) REFERENCES users(user_id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 11. Shifts (Morning, Afternoon, Evening, Night templates)
CREATE TABLE IF NOT EXISTS shifts (
    shift_id INT AUTO_INCREMENT PRIMARY KEY,
    shift_name VARCHAR(80) NOT NULL,
    shift_type ENUM('Morning', 'Afternoon', 'Evening', 'Night') NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    description VARCHAR(255) NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 12. Shift Assignments (Daily / weekly caretaker shift scheduling)
CREATE TABLE IF NOT EXISTS shift_assignments (
    shift_assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    shift_id INT NOT NULL,
    caretaker_id INT NOT NULL,
    shift_date DATE NOT NULL,
    notes VARCHAR(255) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uq_shift_ct_date (shift_id, caretaker_id, shift_date),
    INDEX idx_sa_date (shift_date),
    CONSTRAINT fk_sa_shift
        FOREIGN KEY (shift_id) REFERENCES shifts(shift_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_sa_caretaker
        FOREIGN KEY (caretaker_id) REFERENCES caretakers(caretaker_id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;

-- 13. Notifications (Centralized alert hub with deduplication)
CREATE TABLE IF NOT EXISTS notifications (
    notification_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    notification_type ENUM(
        'upcoming_reminder',
        'medication_due',
        'missed_medication',
        'low_stock',
        'stockout_prediction',
        'expiry_warning',
        'expired_medicine',
        'resident_assigned',
        'shift_assigned',
        'shift_modified'
    ) NOT NULL,
    title VARCHAR(180) NOT NULL,
    message TEXT NOT NULL,
    related_entity_type VARCHAR(50) NULL,
    related_entity_id INT NULL,
    dedup_key VARCHAR(140) NULL,
    is_read TINYINT(1) NOT NULL DEFAULT 0,
    is_popup_shown TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_user_dedup (user_id, dedup_key),
    INDEX idx_notif_user_read (user_id, is_read, created_at),
    CONSTRAINT fk_notif_user
        FOREIGN KEY (user_id) REFERENCES users(user_id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;
