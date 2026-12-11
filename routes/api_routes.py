import os
from flask import Blueprint, jsonify, request
from auth import login_required, get_current_user
from config import Config
from db import fetch_all, execute_query
from notifications_service import (
    get_unread_count,
    get_user_notifications,
    get_and_mark_unshown_popups,
    mark_notification_read,
    mark_all_notifications_read,
)
from scheduler import run_all_checks

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.route("/cron/run-checks", methods=["GET", "POST"])
def cron_run_checks():
    if Config.CRON_SECRET:
        auth_header = request.headers.get("Authorization", "")
        if auth_header != f"Bearer {Config.CRON_SECRET}":
            return jsonify({"error": "Unauthorized"}), 401
    run_all_checks()
    return jsonify({"ok": True})


@api_bp.route("/notifications/poll")
@login_required
def poll_notifications():
    if os.environ.get("VERCEL") == "1":
        run_all_checks()
    user = get_current_user()
    popups_enabled = bool(user.get("popups_enabled", 1))
    unread_count = get_unread_count(user["user_id"])
    recent = get_user_notifications(user["user_id"], limit=8)
    popups = get_and_mark_unshown_popups(user["user_id"]) if popups_enabled else []

    def _serialize(row):
        return {
            "notification_id": row["notification_id"],
            "notification_type": row["notification_type"],
            "title": row["title"],
            "message": row["message"],
            "is_read": bool(row.get("is_read", 0)),
            "created_at": row["created_at"].strftime("%b %d, %I:%M %p") if row.get("created_at") else "",
        }

    return jsonify(
        {
            "unread_count": unread_count,
            "recent": [_serialize(r) for r in recent],
            "popups": [_serialize(p) for p in popups],
            "sound_enabled": bool(user.get("sound_enabled", 1)),
            "popups_enabled": popups_enabled,
            "advance_reminder_minutes": int(user.get("advance_reminder_minutes", 15)),
        }
    )


@api_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def api_mark_read(notification_id):
    user = get_current_user()
    mark_notification_read(notification_id, user["user_id"])
    return jsonify({"ok": True, "unread_count": get_unread_count(user["user_id"])})


@api_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def api_mark_all_read():
    user = get_current_user()
    mark_all_notifications_read(user["user_id"])
    return jsonify({"ok": True, "unread_count": 0})


@api_bp.route("/preferences", methods=["POST"])
@login_required
def update_preferences():
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    adv = data.get("advance_reminder_minutes", user["advance_reminder_minutes"])
    sound = data.get("sound_enabled", user["sound_enabled"])
    popups = data.get("popups_enabled", user.get("popups_enabled", 1))

    try:
        adv = int(adv)
        if adv not in (10, 15):
            adv = 15
    except (TypeError, ValueError):
        adv = 15

    sound_val = 1 if bool(sound) else 0
    popups_val = 1 if bool(popups) else 0
    execute_query(
        "UPDATE users SET advance_reminder_minutes = %s, sound_enabled = %s, popups_enabled = %s WHERE user_id = %s",
        (adv, sound_val, popups_val, user["user_id"]),
    )
    return jsonify(
        {
            "ok": True,
            "advance_reminder_minutes": adv,
            "sound_enabled": bool(sound_val),
            "popups_enabled": bool(popups_val),
        }
    )


@api_bp.route("/residents/search")
@login_required
def search_residents():
    user = get_current_user()
    q = f"%{request.args.get('q', '').strip()}%"
    if user["role"] == "admin":
        rows = fetch_all(
            """
            SELECT resident_id, resident_code, full_name, age, gender, room_number, is_active
            FROM residents
            WHERE full_name LIKE %s OR room_number LIKE %s OR resident_code LIKE %s
            ORDER BY room_number ASC, full_name ASC
            LIMIT 30
            """,
            (q, q, q),
        )
    else:
        rows = fetch_all(
            """
            SELECT r.resident_id, r.resident_code, r.full_name, r.age, r.gender, r.room_number, r.is_active
            FROM residents r
            JOIN caretaker_residents cr ON cr.resident_id = r.resident_id
            WHERE cr.caretaker_id = %s AND cr.is_active = 1 AND r.is_active = 1
              AND (r.full_name LIKE %s OR r.room_number LIKE %s OR r.resident_code LIKE %s)
            ORDER BY r.room_number ASC, r.full_name ASC
            LIMIT 30
            """,
            (user["caretaker_id"], q, q, q),
        )
    return jsonify({"residents": rows})
