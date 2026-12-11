import re
from functools import wraps
from flask import session, redirect, url_for, flash, render_template, jsonify, request
from flask_bcrypt import Bcrypt
from db import fetch_one

bcrypt = Bcrypt()

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_REGEX = re.compile(r"^\+?[0-9\-\s]{7,20}$")


def hash_password(plain_password: str) -> str:
    return bcrypt.generate_password_hash(plain_password).decode("utf-8")


def verify_password(password_hash: str, plain_password: str) -> bool:
    if not password_hash or not plain_password:
        return False
    return bcrypt.check_password_hash(password_hash, plain_password)


def validate_email(email: str) -> bool:
    return bool(email and EMAIL_REGEX.match(email.strip()))


def validate_phone(phone: str) -> bool:
    return bool(phone and PHONE_REGEX.match(phone.strip()))


def normalize_phone(phone: str) -> str:
    return re.sub(r"[\s\-]", "", phone.strip())


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = fetch_one(
        """
        SELECT u.user_id, u.full_name, u.email, u.phone, u.role, u.is_active,
               u.advance_reminder_minutes, u.sound_enabled, u.popups_enabled,
               c.caretaker_id, c.caretaker_code
        FROM users u
        LEFT JOIN caretakers c ON c.user_id = u.user_id
        WHERE u.user_id = %s
        """,
        (user_id,),
    )
    if not user or not user["is_active"]:
        session.clear()
        return None
    return user


def _unauthorized_response(message="Please log in to continue."):
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 401
    flash(message, "warning")
    return redirect(url_for("main.login"))


def _forbidden_response(message="You do not have permission to access this page."):
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 403
    return render_template("errors/403.html", message=message), 403


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return _unauthorized_response()
        return f(*args, **kwargs)

    return decorated


def role_required(required_role: str):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            user = get_current_user()
            if not user:
                return _unauthorized_response()
            if user["role"] != required_role:
                return _forbidden_response(
                    f"Access denied. This section requires {required_role} privileges."
                )
            return f(*args, **kwargs)

        return decorated

    return decorator
