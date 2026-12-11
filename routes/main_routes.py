import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from auth import (
    verify_password,
    hash_password,
    get_current_user,
    login_required,
    normalize_phone,
)
from config import Config
from db import fetch_one, execute_query
from notifications_service import (
    get_user_notifications,
    mark_notification_read,
    mark_all_notifications_read,
)

main_bp = Blueprint("main", __name__)


def _send_reset_email(to_email: str, full_name: str, token: str):
    msg = EmailMessage()
    msg["Subject"] = "CARE_MED Password Reset Verification Code"
    msg["From"] = Config.MAIL_USERNAME
    msg["To"] = to_email
    msg.set_content(
        f"Hello {full_name},\n\n"
        f"Your CARE_MED password reset verification code is: {token}\n"
        f"This code expires in 15 minutes.\n\n"
        f"If you did not request this, please ignore this message."
    )
    with smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT, timeout=10) as server:
        server.starttls()
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        server.send_message(msg)


@main_bp.route("/")
def landing():
    user = get_current_user()
    return render_template("landing.html", current_user=user)


@main_bp.route("/login", methods=["GET", "POST"])
def login():
    existing = get_current_user()
    if existing and request.method == "GET":
        return redirect(
            url_for("admin.dashboard") if existing["role"] == "admin" else url_for("caretaker.dashboard")
        )

    selected_role = request.args.get("role", "admin")
    if selected_role not in ("admin", "caretaker"):
        selected_role = "admin"

    if request.method == "POST":
        login_role = request.form.get("login_role", "admin").strip().lower()
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")
        selected_role = login_role if login_role in ("admin", "caretaker") else "admin"

        if not identifier or not password:
            flash("Please enter your Gmail/email or phone number and password.", "danger")
            return render_template("login.html", selected_role=selected_role)

        norm_phone = normalize_phone(identifier)
        user = fetch_one(
            """
            SELECT user_id, full_name, email, phone, password_hash, role, is_active
            FROM users
            WHERE LOWER(email) = LOWER(%s) OR REPLACE(REPLACE(phone, ' ', ''), '-', '') = %s
            LIMIT 1
            """,
            (identifier, norm_phone),
        )

        if not user or not verify_password(user["password_hash"], password):
            flash("Invalid Gmail/phone number or password.", "danger")
            return render_template("login.html", selected_role=selected_role, identifier=identifier)

        if not user["is_active"]:
            flash("Your account has been deactivated. Contact the administrator.", "danger")
            return render_template("login.html", selected_role=selected_role, identifier=identifier)

        if user["role"] != selected_role:
            role_label = "Administrator" if user["role"] == "admin" else "Caretaker"
            flash(
                f"Role mismatch: this account is registered as a {role_label}. Please use the {role_label} Login option.",
                "warning",
            )
            return render_template("login.html", selected_role=user["role"], identifier=identifier)

        session.clear()
        session.permanent = True
        session["user_id"] = user["user_id"]
        session["role"] = user["role"]
        flash(f"Welcome back, {user['full_name']}!", "success")

        if user["role"] == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("caretaker.dashboard"))

    return render_template("login.html", selected_role=selected_role)


@main_bp.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("main.login"))


@main_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    step = "request"
    identifier = ""
    dev_token_notice = None

    if request.method == "POST":
        action = request.form.get("action", "request_reset")
        identifier = request.form.get("identifier", "").strip()

        if action == "request_reset":
            if not identifier:
                flash("Please enter your registered Gmail/email or phone number.", "danger")
                return render_template("forgot_password.html", step="request")

            norm_phone = normalize_phone(identifier)
            user = fetch_one(
                """
                SELECT user_id, full_name, email, phone, is_active
                FROM users
                WHERE LOWER(email) = LOWER(%s) OR REPLACE(REPLACE(phone, ' ', ''), '-', '') = %s
                LIMIT 1
                """,
                (identifier, norm_phone),
            )
            if not user or not user["is_active"]:
                flash("No active account found with that Gmail/email or phone number.", "danger")
                return render_template("forgot_password.html", step="request", identifier=identifier)

            token = f"{secrets.randbelow(900000) + 100000}"
            expires = datetime.now() + timedelta(minutes=15)
            execute_query(
                "UPDATE users SET reset_token = %s, reset_token_expires = %s WHERE user_id = %s",
                (token, expires, user["user_id"]),
            )

            if Config.MAIL_ENABLED and Config.MAIL_USERNAME and Config.MAIL_PASSWORD:
                try:
                    _send_reset_email(user["email"], user["full_name"], token)
                    flash(f"A 6-digit verification code has been sent to {user['email']}.", "success")
                except Exception as exc:
                    flash(f"Unable to send email ({exc}). Please contact administrator.", "danger")
                    return render_template("forgot_password.html", step="request", identifier=identifier)
            else:
                dev_token_notice = token
                flash(
                    "Verification code generated (SMTP is disabled in .env; using local verification code).",
                    "info",
                )
            step = "verify"

        elif action == "reset_password":
            step = "verify"
            token = request.form.get("reset_token", "").strip()
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")

            if not all([identifier, token, new_password, confirm_password]):
                flash("All fields are required to reset your password.", "danger")
                return render_template("forgot_password.html", step="verify", identifier=identifier)

            if len(new_password) < 6:
                flash("New password must be at least 6 characters long.", "danger")
                return render_template("forgot_password.html", step="verify", identifier=identifier)

            if new_password != confirm_password:
                flash("Passwords do not match.", "danger")
                return render_template("forgot_password.html", step="verify", identifier=identifier)

            norm_phone = normalize_phone(identifier)
            user = fetch_one(
                """
                SELECT user_id, reset_token, reset_token_expires
                FROM users
                WHERE LOWER(email) = LOWER(%s) OR REPLACE(REPLACE(phone, ' ', ''), '-', '') = %s
                LIMIT 1
                """,
                (identifier, norm_phone),
            )
            if (
                not user
                or not user["reset_token"]
                or user["reset_token"] != token
                or not user["reset_token_expires"]
                or user["reset_token_expires"] < datetime.now()
            ):
                flash("Invalid or expired verification code.", "danger")
                return render_template("forgot_password.html", step="verify", identifier=identifier)

            execute_query(
                """
                UPDATE users
                SET password_hash = %s, reset_token = NULL, reset_token_expires = NULL
                WHERE user_id = %s
                """,
                (hash_password(new_password), user["user_id"]),
            )
            flash("Your password has been reset. You may now log in.", "success")
            return redirect(url_for("main.login"))

    return render_template(
        "forgot_password.html",
        step=step,
        identifier=identifier,
        dev_token_notice=dev_token_notice,
    )


@main_bp.route("/notifications")
@login_required
def notifications_page():
    user = get_current_user()
    filter_mode = request.args.get("filter", "all")
    unread_only = filter_mode == "unread"
    items = get_user_notifications(user["user_id"], limit=100, unread_only=unread_only)
    return render_template(
        "notifications.html",
        notifications=items,
        filter_mode=filter_mode,
    )


@main_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_single_notification_read(notification_id):
    user = get_current_user()
    mark_notification_read(notification_id, user["user_id"])
    return redirect(request.referrer or url_for("main.notifications_page"))


@main_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_read():
    user = get_current_user()
    mark_all_notifications_read(user["user_id"])
    flash("All notifications marked as read.", "success")
    return redirect(request.referrer or url_for("main.notifications_page"))
