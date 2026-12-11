from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
import os
from flask import Flask, render_template
from flask.json.provider import DefaultJSONProvider
from config import Config
from auth import bcrypt, get_current_user
from notifications_service import get_unread_count
from routes import main_bp, admin_bp, caretaker_bp, api_bp
from scheduler import init_scheduler


class CareMedJSONProvider(DefaultJSONProvider):
    """Serialize MySQL date, time, timedelta, and Decimal cleanly as ISO/numeric JSON."""

    @staticmethod
    def _default(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, time):
            return obj.strftime("%H:%M:%S")
        if isinstance(obj, timedelta):
            total_seconds = int(obj.total_seconds()) % 86400
            h = total_seconds // 3600
            m = (total_seconds % 3600) // 60
            s = total_seconds % 60
            return f"{h:02d}:{m:02d}:{s:02d}"
        if isinstance(obj, Decimal):
            return float(obj)
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    def dumps(self, obj, **kwargs):
        kwargs.setdefault("default", self._default)
        return json.dumps(obj, **kwargs)

    def loads(self, s, **kwargs):
        return json.loads(s, **kwargs)


def format_time_12h(value):
    if value is None:
        return "-"
    if isinstance(value, timedelta):
        total_seconds = int(value.total_seconds()) % 86400
        h = total_seconds // 3600
        m = (total_seconds % 3600) // 60
        value = time(h, m)
    if isinstance(value, time):
        return value.strftime("%I:%M %p")
    return str(value)


def create_app(test_config=None):
    app = Flask(__name__)
    app.json_provider_class = CareMedJSONProvider
    app.json = CareMedJSONProvider(app)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    bcrypt.init_app(app)

    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(caretaker_bp)
    app.register_blueprint(api_bp)

    app.jinja_env.filters["time12"] = format_time_12h

    @app.context_processor
    def inject_globals():
        user = None
        unread = 0
        try:
            user = get_current_user()
            if user:
                unread = get_unread_count(user["user_id"])
        except Exception:
            pass
        return {
            "current_user": user,
            "unread_notifications_count": unread,
        }

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("errors/403.html", message="You do not have permission to access this resource."), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(e):
        return render_template("errors/500.html"), 500

    # Avoid double-starting APScheduler in Flask debug reloader or Vercel serverless
    if os.environ.get("VERCEL") != "1" and (
        not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    ):
        init_scheduler(app)

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    is_dev = os.environ.get("FLASK_ENV", "development") == "development"
    host = os.environ.get("HOST", "127.0.0.1" if is_dev else "0.0.0.0")
    app.run(host=host, port=port, debug=is_dev)
