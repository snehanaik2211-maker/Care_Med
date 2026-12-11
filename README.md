# CARE_MED — Medication Management System for an Old Age Home

A full-stack healthcare web application built with **HTML5, CSS3, JavaScript, Python Flask, APScheduler, and MySQL** for managing elderly care home residents, medication schedules, automated reminders, caretaker shifts, medical history, and medicine inventory.

## Features

- **Role-Based Authentication**: Separate **Administrator Login** and **Caretaker Login** using registered Gmail/email or phone number + bcrypt-hashed password, secure sessions, and Forgot Password verification.
- **Administrator Module**:
  - Dynamic MySQL-backed Admin Dashboard (residents, caretakers, medicines, low stock, expiring soon, today's schedules, pending/missed tasks, current shifts).
  - Resident Management (auto-generated `RES-XXXX` IDs, room & caretaker assignment, search by name/room, deactivate/reactivate/remove).
  - Caretaker Management (admin-only account creation with `CT-XXXX` IDs, resident & shift assignment, deactivation).
  - Medicine & Schedule Management (dosage, frequency, time, date range, instructions, administration status history).
  - Shift Management (Morning/Afternoon/Evening/Night shifts, daily & weekly schedules, reassignment alerts).
  - Longitudinal Medical History (append-only records preserving prior history).
  - Medical Inventory & Expiry Tracking (`INV-XXXX`, batch numbers, consumption logs, low-stock alerts, 7-day stockout prediction, 7-day expiry warnings, expired highlighting).
- **Caretaker Module**:
  - Scoped Caretaker Dashboard showing only assigned residents, rooms, shifts, and tasks.
  - Medication Administration confirmation (`Administered`, `Pending`, `Missed`) with automatic timestamp, administering user log, and FEFO inventory deduction.
  - Automated Medication Reminders via **APScheduler** (10–15 min advance reminder, due alert, missed alert, duplicate prevention, browser pop-up notifications, optional chime).
  - Read-only Shifts view & Assigned Residents' Medical History (view + append).

## Project Structure

```text
care_med/
├── app.py                     # Flask app factory & APScheduler startup
├── config.py                  # Environment configuration
├── db.py                      # MySQL connection pool & query helpers
├── auth.py                    # Password hashing, validation & RBAC decorators
├── notifications_service.py   # Centralized notification & deduplication service
├── scheduler.py               # APScheduler medication & inventory alert jobs
├── routes/
│   ├── main_routes.py         # Landing, Login, Logout, Forgot Password, Notifications
│   ├── admin_routes.py        # Administrator module routes
│   ├── caretaker_routes.py    # Caretaker module routes
│   └── api_routes.py          # JSON polling & preference endpoints
├── database/
│   ├── schema.sql             # Complete MySQL schema (13 tables)
│   └── init_db.py             # Database & initial admin setup script
├── templates/                 # Jinja2 HTML templates
├── static/                    # CSS3 design system & client JS
├── tests/                     # Automated pytest suite
├── .env.example
└── requirements.txt
```

## Installation & Setup

1. **Create and activate virtual environment** (PowerShell):
   ```powershell
   cd C:\Projects\care_med
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables**:
   Copy `.env.example` to `.env` and update `SECRET_KEY` and your MySQL credentials (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`).

3. **Initialize MySQL database & create the first Administrator**:
   Make sure MySQL Server is running on port `3306`, then run:
   ```powershell
   python database/init_db.py
   ```
   Or supply initial admin details via CLI flags:
   ```powershell
   python database/init_db.py --admin-name "Home Admin" --admin-email "admin@gmail.com" --admin-phone "9876543210" --admin-password "StrongPassword123"
   ```
   (You can also import `database/schema.sql` directly using MySQL Workbench or `mysql -u root -p < database/schema.sql`.)

4. **Run the application**:
   ```powershell
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

5. **Run tests**:
   ```powershell
   pytest -v
   ```

## Deploying to Vercel

CARE_MED includes [vercel.json](vercel.json) and [api/index.py](api/index.py) for Vercel's `@vercel/python` runtime:

1. Push the repository to GitHub (`.env` and `venv/` are excluded by `.gitignore`).
2. Import the GitHub repository in **Vercel** (`Framework Preset: Other`).
3. Provision a **cloud MySQL database** (for example, TiDB Cloud, Aiven for MySQL, or Railway MySQL), because Vercel is serverless and does not include a built-in MySQL server.
4. Set these **Environment Variables** in Vercel Project Settings:
   - `SECRET_KEY`
   - `FLASK_ENV=production`
   - `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`
   - Optional: `MYSQL_SSL_CA` (if your cloud MySQL requires a CA cert), `CRON_SECRET`
5. Initialize the schema once against your cloud MySQL instance (`python database/init_db.py`) using the cloud DB credentials.
6. Note: On Vercel (`VERCEL=1`), background `APScheduler` threads are skipped; `/api/notifications/poll` and `/api/cron/run-checks` run the reminder and inventory checks on demand / via scheduled HTTP cron.
