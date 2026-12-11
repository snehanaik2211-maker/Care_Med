import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


class Config:
    """Application configuration loaded from environment variables."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "care-med-dev-secret-change-in-prod")
    FLASK_ENV = os.environ.get("FLASK_ENV", "development")

    # MySQL configuration (supports both MYSQL_* and Railway's MYSQL* env vars)
    MYSQL_HOST = os.environ.get("MYSQL_HOST") or os.environ.get("MYSQLHOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("MYSQL_PORT") or os.environ.get("MYSQLPORT", "3306"))
    MYSQL_USER = os.environ.get("MYSQL_USER") or os.environ.get("MYSQLUSER", "root")
    MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD") or os.environ.get("MYSQLPASSWORD", "")
    MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE") or os.environ.get("MYSQLDATABASE", "care_med")
    MYSQL_SSL_CA = os.environ.get("MYSQL_SSL_CA", "")
    CRON_SECRET = os.environ.get("CRON_SECRET", "")

    # Session security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # Scheduler & Notification rules
    MEDICATION_GRACE_MINUTES = int(os.environ.get("MEDICATION_GRACE_MINUTES", "30"))
    ADVANCE_REMINDER_DEFAULT_MINUTES = int(os.environ.get("ADVANCE_REMINDER_DEFAULT_MINUTES", "15"))
    EXPIRY_WARNING_DAYS = int(os.environ.get("EXPIRY_WARNING_DAYS", "7"))
    STOCKOUT_WARNING_DAYS = int(os.environ.get("STOCKOUT_WARNING_DAYS", "7"))

    # Optional SMTP configuration
    MAIL_ENABLED = os.environ.get("MAIL_ENABLED", "false").lower() == "true"
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
