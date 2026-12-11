from db import fetch_all, fetch_one, execute_query


def create_notification(
    user_id,
    notification_type,
    title,
    message,
    related_entity_type=None,
    related_entity_id=None,
    dedup_key=None,
):
    """Create a notification for a user, preventing duplicates when dedup_key is set."""
    if not user_id:
        return None
    if dedup_key:
        query = """
            INSERT IGNORE INTO notifications
                (user_id, notification_type, title, message, related_entity_type, related_entity_id, dedup_key)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
    else:
        query = """
            INSERT INTO notifications
                (user_id, notification_type, title, message, related_entity_type, related_entity_id, dedup_key)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
    return execute_query(
        query,
        (user_id, notification_type, title, message, related_entity_type, related_entity_id, dedup_key),
        return_last_id=True,
    )


def notify_admins(
    notification_type,
    title,
    message,
    related_entity_type=None,
    related_entity_id=None,
    dedup_prefix=None,
):
    admins = fetch_all("SELECT user_id FROM users WHERE role = 'admin' AND is_active = 1")
    for admin in admins:
        dkey = f"{dedup_prefix}:u{admin['user_id']}" if dedup_prefix else None
        create_notification(
            admin["user_id"],
            notification_type,
            title,
            message,
            related_entity_type,
            related_entity_id,
            dedup_key=dkey,
        )


def notify_caretaker(
    caretaker_id,
    notification_type,
    title,
    message,
    related_entity_type=None,
    related_entity_id=None,
    dedup_prefix=None,
):
    if not caretaker_id:
        return
    row = fetch_one(
        """
        SELECT u.user_id
        FROM caretakers c
        JOIN users u ON u.user_id = c.user_id
        WHERE c.caretaker_id = %s AND c.is_active = 1 AND u.is_active = 1
        """,
        (caretaker_id,),
    )
    if row:
        dkey = f"{dedup_prefix}:u{row['user_id']}" if dedup_prefix else None
        create_notification(
            row["user_id"],
            notification_type,
            title,
            message,
            related_entity_type,
            related_entity_id,
            dedup_key=dkey,
        )


def get_unread_count(user_id):
    row = fetch_one(
        "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = %s AND is_read = 0",
        (user_id,),
    )
    return row["cnt"] if row else 0


def get_user_notifications(user_id, limit=50, unread_only=False):
    sql = """
        SELECT notification_id, notification_type, title, message,
               related_entity_type, related_entity_id, is_read, is_popup_shown, created_at
        FROM notifications
        WHERE user_id = %s
    """
    if unread_only:
        sql += " AND is_read = 0"
    sql += " ORDER BY created_at DESC, notification_id DESC LIMIT %s"
    return fetch_all(sql, (user_id, limit))


def get_and_mark_unshown_popups(user_id):
    popups = fetch_all(
        """
        SELECT notification_id, notification_type, title, message, created_at
        FROM notifications
        WHERE user_id = %s
          AND is_popup_shown = 0
          AND is_read = 0
          AND DATE(created_at) = CURDATE()
        ORDER BY created_at ASC
        LIMIT 10
        """,
        (user_id,),
    )
    if popups:
        ids = [str(p["notification_id"]) for p in popups]
        placeholders = ",".join(["%s"] * len(ids))
        execute_query(
            f"UPDATE notifications SET is_popup_shown = 1 WHERE notification_id IN ({placeholders})",
            tuple(p["notification_id"] for p in popups),
        )
    return popups


def mark_notification_read(notification_id, user_id):
    return execute_query(
        "UPDATE notifications SET is_read = 1 WHERE notification_id = %s AND user_id = %s",
        (notification_id, user_id),
    )


def mark_all_notifications_read(user_id):
    return execute_query(
        "UPDATE notifications SET is_read = 1 WHERE user_id = %s AND is_read = 0",
        (user_id,),
    )
