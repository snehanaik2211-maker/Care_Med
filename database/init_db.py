import argparse
import os
import sys
import getpass
import mysql.connector
from flask_bcrypt import Bcrypt

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from config import Config  # noqa: E402


def initialize_database(admin_name=None, admin_email=None, admin_phone=None, admin_password=None):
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
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'")
    admin_count = cursor.fetchone()[0]

    if admin_count == 0:
        print("\nNo administrator account found. Create the initial Administrator account:")
        admin_name = admin_name or os.environ.get("ADMIN_NAME") or input("Admin Full Name: ").strip()
        admin_email = admin_email or os.environ.get("ADMIN_EMAIL") or input("Admin Gmail/Email: ").strip()
        admin_phone = admin_phone or os.environ.get("ADMIN_PHONE") or input("Admin Phone Number: ").strip()
        if not admin_password:
            admin_password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin Password: ")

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

    cursor.close()
    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Initialize CARE_MED MySQL database and admin user.")
    parser.add_argument("--admin-name", help="Initial admin full name")
    parser.add_argument("--admin-email", help="Initial admin email")
    parser.add_argument("--admin-phone", help="Initial admin phone number")
    parser.add_argument("--admin-password", help="Initial admin password")
    args = parser.parse_args()
    initialize_database(
        admin_name=args.admin_name,
        admin_email=args.admin_email,
        admin_phone=args.admin_phone,
        admin_password=args.admin_password,
    )
