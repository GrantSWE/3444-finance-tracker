import os
import secrets
import smtplib
import sqlite3
import hashlib
from datetime import date as date_value, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.mime.text import MIMEText
from functools import wraps

from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from token_service import generate_recovery_token, hash_token, verify_recovery_token
from strategies import get_tracking_strategy


app = Flask(__name__)

app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    DATABASE=os.environ.get(
        "DATABASE_PATH",
        os.path.join(app.root_path, "finance_tracker.db"),
    ),
    SCHEMA_PATH=os.path.join(app.root_path, "schema.sql"),
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAIL_SERVER=os.environ.get("MAIL_SERVER", "smtp.gmail.com"),
    MAIL_PORT=int(os.environ.get("MAIL_PORT", 587)),
    MAIL_USERNAME=os.environ.get("MAIL_USERNAME", "your-email"),
    MAIL_PASSWORD=os.environ.get("MAIL_PASSWORD", "your-password"),
    MAIL_DEFAULT_SENDER=os.environ.get(
        "MAIL_DEFAULT_SENDER",
        "FINANCETRACKEREMAIL@GMAIL.COM",
    ),
    APP_BASE_URL=os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000"),
    PASSWORD_RESET_TOKEN_TTL=int(os.environ.get("PASSWORD_RESET_TOKEN_TTL", 900)),
    MAIL_SUPPRESS_SEND=False,
)


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.context_processor
def inject_security_helpers():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_state_changes():
    if request.method in {"GET", "HEAD", "OPTIONS"} or app.config.get("TESTING"):
        return None
    supplied = request.headers.get("X-CSRF-Token")
    if not supplied and request.form:
        supplied = request.form.get("csrf_token")
    expected = session.get("csrf_token")
    if not expected or not supplied or not secrets.compare_digest(expected, supplied):
        if request.path.startswith("/api/"):
            return jsonify({"error": "CSRF validation failed."}), 403
        return "CSRF validation failed.", 403
    return None


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(error):
    database = g.pop("db", None)
    if database is not None:
        database.close()


def init_db():
    database = get_db()
    try:
        # Bring forward columns needed by schema indexes before replaying the
        # authoritative schema. Older releases did not have account_id on
        # transactions, and SQLite cannot conditionally create an index on it.
        transaction_columns = {
            row[1]
            for row in database.execute("PRAGMA table_info(transactions)").fetchall()
        }
        if transaction_columns and "account_id" not in transaction_columns:
            database.execute("ALTER TABLE transactions ADD COLUMN account_id INTEGER")
        with open(app.config["SCHEMA_PATH"], encoding="utf-8") as schema_file:
            database.executescript(schema_file.read())

        version = database.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            columns = {
                row[1]
                for row in database.execute("PRAGMA table_info(users)").fetchall()
            }
            if "role" not in columns:
                database.execute(
                    """
                    ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'standard'
                    CHECK (role IN ('admin', 'parent', 'standard', 'child'))
                    """
                )
            # The column default supplies the role for legacy rows. This update is
            # intentionally limited to NULLs so assigned roles are never changed.
            database.execute(
                "UPDATE users SET role = 'standard' WHERE role IS NULL"
            )
            database.execute("PRAGMA user_version = 1")
            version = 1
        if version < 2:
            database.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_family_permissions_child ON family_permissions(child_user_id)"
            )
            database.execute("PRAGMA user_version = 2")
        database.commit()
    except (OSError, sqlite3.DatabaseError) as error:
        database.rollback()
        raise RuntimeError(f"Database initialization/migration failed: {error}") from error


def login_required(view):
    @wraps(view)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("login"))

        g.current_user_id = session["user_id"]
        return view(*args, **kwargs)

    return decorated_function


def current_user_record(database=None):
    database = database or get_db()
    return database.execute(
        "SELECT id, full_name, username, role FROM users WHERE id = ?",
        (session["user_id"],),
    ).fetchone()


def requested_target_user_id():
    raw = request.args.get("user_id")
    if raw is None and request.is_json:
        raw = (request.get_json(silent=True) or {}).get("user_id")
    if raw in (None, ""):
        return session["user_id"]
    try:
        target_id = int(raw)
    except (TypeError, ValueError):
        return None
    return target_id if target_id > 0 else None


def can_access_target(database, actor, target_id, write=False):
    if not target_id:
        return False
    if target_id == actor["id"]:
        return not (write and actor["role"] == "child")
    if actor["role"] != "parent":
        return False
    relationship = database.execute(
        "SELECT 1 FROM family_permissions WHERE parent_user_id = ? AND child_user_id = ?",
        (actor["id"], target_id),
    ).fetchone()
    return relationship is not None


def financial_access(write=False):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            database = get_db()
            actor = current_user_record(database)
            if not actor:
                session.clear()
                return jsonify({"error": "Authentication required."}), 401
            target_id = requested_target_user_id()
            if target_id is None:
                return jsonify({"error": "Invalid target user."}), 400
            target = database.execute("SELECT id FROM users WHERE id = ?", (target_id,)).fetchone()
            if not target or not can_access_target(database, actor, target_id, write=write):
                return jsonify({"error": "Forbidden."}), 403
            g.current_user_role = actor["role"]
            g.effective_user_id = target_id
            return view(*args, **kwargs)
        return wrapped
    return decorator

def require_role(*allowed_roles, permission_flag=None):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped_view(*args, **kwargs):
            database = get_db()
            actor = current_user_record(database)
            if not actor or actor["role"] not in allowed_roles:
                return jsonify({"error": "Forbidden."}), 403
            target_id = requested_target_user_id()
            if target_id is None or not can_access_target(database, actor, target_id, write=request.method != "GET"):
                return jsonify({"error": "Forbidden."}), 403
            g.current_user_role = actor["role"]
            g.effective_user_id = target_id
            return view(*args, **kwargs)
        return wrapped_view
    return decorator

def parse_date_filters(args):
    """
    Parses 'start_date', 'end_date'(YYYY-MM-DD), or 'range' ('7d', '30d', 'month', 'year')
    from request.args. Returns (start_iso, end_iso, error_message).
    """
    today = date_value.today()
    range_preset = args.get("range", "").strip().lower()
    raw_start = args.get("start_date", "").strip()
    raw_end = args.get("end_date", "").strip()
    start_dt = None
    end_dt = None
    if range_preset:
        if range_preset == "7d":
            start_dt = today - timedelta(days=7)
            end_dt = today
        elif range_preset == "30d":
            start_dt = today - timedelta(days=30)
            end_dt = today
        elif range_preset == "month":
            start_dt = today.replace(day = 1)
            end_dt = today
        elif range_preset == "year":
            start_dt = today.replace(month = 1, day = 1)
            end_dt = today
        else:
            return None, None, "Invalid range preset. use 7d, 30d, month, or year."
        
    if raw_start:
        try:
            start_dt = date_value.fromisoformat(raw_start)
        except ValueError:
            return None, None, "end_date must use YYYY-MM-DD format."

    if raw_end:
        try:
           end_dt = date_value.fromisoformat(raw_end)
        except ValueError:
            return None, None, "end_date must use YYYY-MM-DD format."

    if start_dt and end_dt and start_dt > end_dt:
        return None, None, "start_date cannot be after end_date."

    return (
        start_dt.isoformat() if start_dt else None,
        end_dt.isoformat() if end_dt else None,
        None,
    )

def calculate_goal_milestones(goal_row):
    target = Decimal(str(goal_row["target_amount"]))
    current = Decimal(str(goal_row["current_amount"]))
    remaining = max(Decimal("0.00"), target - current)

    progress_pct = float((current/target)*100) if target > 0 else 0.0
    progress_pct = round(min(progress_pct, 100.0), 2)
    milestones = [25, 50, 75, 100]
    reached_milestones = [m for m in milestones if progress_pct >= m]
    next_milestone = next((m for m in milestones if progress_pct < m), None)

    days_remaining = None
    required_daily = None
    required_monthly = None
    status = "completed" if remaining == 0 else "in_progress"

    if goal_row["target_date"] and remaining > 0:
        try:
            target_dt = date_value.fromisoformat(goal_row["target_date"])
            days_remaining = (target_dt - date_value.today()).days
            if days_remaining > 0:
                required_daily = round(float(remaining / Decimal(days_remaining)), 2)
                months = max(Decimal("1"), Decimal(days_remaining) / Decimal("30.44"))
                required_monthly = round(float(remaining / months), 2)
            else:
                status = "overdue"
        except ValueError:
            pass
    return {
        "id": goal_row["id"],
        "goal_name": goal_row["goal_name"],
        "target_amount": float(target),
        "current_amount": float(current),
        "remaining_amount": round(float(remaining), 2),
        "progress_percentage": progress_pct,
        "reached_milestone": reached_milestones,
        "next_milestone": next_milestone,
        "target_date": goal_row["target_date"],
        "days_remaining": days_remaining,
        "required_daily_savings": required_daily,
        "required_monthly_savings": required_monthly,
        "status": status,
    }

def validate_goal_payload(payload, partial=False):
    if not isinstance(payload, dict):
        return None, "Request body must contain a JSON object."
    allowed = {"goal_name", "target_amount", "current_amount", "target_date"}
    if partial and not allowed.intersection(payload):
        return None, "Provide at least one savings goal field to update."
    required = {"goal_name", "target_amount", "target_date"}
    if not partial:
        missing = sorted(field for field in required if field not in payload or payload[field] in (None, ""))
        if missing:
            return None, f"Missing required fields: {', '.join(missing)}."
    values = {}
    if "goal_name" in payload:
        name = payload["goal_name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            return None, "goal_name must be a non-empty string of 100 characters or fewer."
        values["goal_name"] = name.strip()
    for field in ("target_amount", "current_amount"):
        if field not in payload:
            continue
        try:
            amount = Decimal(str(payload[field]))
        except (InvalidOperation, ValueError):
            return None, f"{field} must be a valid non-negative number."
        if isinstance(payload[field], bool) or not amount.is_finite() or amount < 0:
            return None, f"{field} must be a valid non-negative number."
        if field == "target_amount" and amount == 0:
            return None, "target_amount must be greater than zero."
        values[field] = float(amount)
    if "target_date" in payload:
        target_date = payload["target_date"]
        if not isinstance(target_date, str):
            return None, "target_date must use YYYY-MM-DD format."
        try:
            values["target_date"] = date_value.fromisoformat(target_date).isoformat()
        except ValueError:
            return None, "target_date must use YYYY-MM-DD format."
    return values, None


def goal_query(database, user_id, goal_id=None):
    query = """
        SELECT id, goal_name, target_amount, current_amount, target_date, created_at
        FROM savings_goals WHERE user_id = ?
    """
    params = [user_id]
    if goal_id is not None:
        query += " AND id = ?"
        params.append(goal_id)
    return database.execute(query, params)


def get_budget_window(start_date_str, period):
    """Calculates the current active [window_start, window_end] for a recurring budget."""
    today = date_value.today()
    try:
        anchor = date_value.fromisoformat(start_date_str)
    except ValueError:
        anchor = today.replace(day=1)

    if anchor > today:
        return anchor, anchor

    if period == "weekly":
        days_since = (today - anchor).days
        window_start = anchor + timedelta(days=(days_since // 7) * 7)
        window_end = window_start + timedelta(days=6)
    elif period == "biweekly":
        days_since = (today - anchor).days
        window_start = anchor + timedelta(days=(days_since // 14) * 14)
        window_end = window_start + timedelta(days=13)
    elif period == "quarterly":
        quarter_month = ((today.month - 1) // 3) * 3 + 1
        window_start = today.replace(month=quarter_month, day=1)
        next_q_month = quarter_month + 3
        if next_q_month > 12:
            window_end = date_value(today.year + 1, 1, 1) - timedelta(days=1)
        else:
            window_end = date_value(today.year, next_q_month, 1) - timedelta(days=1)
    elif period == "yearly":
        window_start = today.replace(month=1, day=1)
        window_end = today.replace(month=12, day=31)
    else:  # default: monthly
        window_start = today.replace(day=1)
        if today.month == 12:
            window_end = date_value(today.year + 1, 1, 1) - timedelta(days=1)
        else:
            window_end = date_value(today.year, today.month + 1, 1) - timedelta(days=1)

    # Calendar periods are anchored to the current calendar boundary, while the
    # configured start date always remains the earliest eligible transaction.
    window_start = max(window_start, anchor)
    return window_start, window_end


BUDGET_PERIODS = {"weekly", "biweekly", "monthly", "quarterly", "yearly"}


def validate_budget_payload(payload, partial=False):
    if not isinstance(payload, dict):
        return None, "Request body must contain a JSON object."
    allowed = {"budget_name", "category", "amount", "period", "start_date"}
    if partial and not allowed.intersection(payload):
        return None, "Provide at least one budget field to update."
    required = {"budget_name", "category", "amount", "period", "start_date"}
    if not partial:
        missing = sorted(field for field in required if field not in payload or payload[field] in (None, ""))
        if missing:
            return None, f"Missing required fields: {', '.join(missing)}."

    values = {}
    if "budget_name" in payload:
        name = payload["budget_name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            return None, "budget_name must be a non-empty string of 100 characters or fewer."
        values["budget_name"] = name.strip()
    if "category" in payload:
        category = payload["category"]
        if not isinstance(category, str) or not category.strip() or len(category.strip()) > 60:
            return None, "category must be a valid expense category."
        values["category"] = category.strip()
    if "amount" in payload:
        try:
            amount = Decimal(str(payload["amount"]))
        except (InvalidOperation, ValueError):
            return None, "amount must be a positive number."
        if isinstance(payload["amount"], bool) or not amount.is_finite() or amount <= 0:
            return None, "amount must be a positive number."
        values["amount"] = float(amount)
    if "period" in payload:
        period = payload["period"]
        if not isinstance(period, str) or period.strip().lower() not in BUDGET_PERIODS:
            return None, "period must be weekly, biweekly, monthly, quarterly, or yearly."
        values["period"] = period.strip().lower()
    if "start_date" in payload:
        start_date = payload["start_date"]
        if not isinstance(start_date, str):
            return None, "start_date must use YYYY-MM-DD format."
        try:
            values["start_date"] = date_value.fromisoformat(start_date).isoformat()
        except ValueError:
            return None, "start_date must use YYYY-MM-DD format."
    return values, None


def budget_to_dict(row):
    return {
        "id": row["id"],
        "budget_name": row["budget_name"],
        "category": row["category_name"],
        "amount": float(row["amount"]),
        "period": row["period"],
        "start_date": row["start_date"],
        "created_at": row["created_at"],
    }


def validate_password(password):
    if len(password) < 9:
        return "Password must be at least 9 characters long."
    if len(password) > 128:
        return "Password must be no more than 128 characters long."
    if not any(character.isdigit() for character in password):
        return "Password must include at least one number."
    if not any(
        not character.isalnum() and not character.isspace()
        for character in password
    ):
        return "Password must include at least one special character."
    return None


def build_recovery_link(token):
    base_url = app.config["APP_BASE_URL"].rstrip("/")
    return f"{base_url}{url_for('reset_password', token=token)}"


def invitation_digest(code):
    return hashlib.sha256(code.strip().upper().encode("utf-8")).hexdigest()


def family_state(database, user_id):
    user = database.execute("SELECT id, full_name, username, role FROM users WHERE id = ?", (user_id,)).fetchone()
    state = {"user": dict(user), "children": [], "parent": None, "invitations": []}
    if user["role"] == "parent":
        state["children"] = [dict(row) for row in database.execute(
            """SELECT u.id, u.full_name, u.username FROM users u
               JOIN family_permissions fp ON fp.child_user_id = u.id
               WHERE fp.parent_user_id = ? ORDER BY u.username""", (user_id,)
        ).fetchall()]
        state["invitations"] = [dict(row) for row in database.execute(
            """SELECT id, created_at, expires_at FROM family_invitations
               WHERE parent_user_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL
               ORDER BY id DESC""", (user_id,)
        ).fetchall()]
    elif user["role"] == "child":
        parent = database.execute(
            """SELECT u.id, u.full_name, u.username FROM users u
               JOIN family_permissions fp ON fp.parent_user_id = u.id
               WHERE fp.child_user_id = ?""", (user_id,)
        ).fetchone()
        state["parent"] = dict(parent) if parent else None
    return state


def get_active_password_reset(database, token):
    payload = verify_recovery_token(token, app.config["SECRET_KEY"])
    if payload is None:
        return None

    reset_record = database.execute(
        """
        SELECT id, user_id, expires_at, used
        FROM password_resets
        WHERE token_hash = ? AND used = 0
        """,
        (hash_token(token),),
    ).fetchone()
    if reset_record is None or reset_record["user_id"] != payload["user_id"]:
        return None

    try:
        expires_at = datetime.fromisoformat(reset_record["expires_at"])
    except (TypeError, ValueError):
        return None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) >= expires_at:
        return None
    return reset_record


def transaction_to_dict(transaction):
    return dict(transaction)


def validate_transaction_payload(payload, partial=False):
    if not isinstance(payload, dict):
        return None, "Request body must contain a JSON object."

    editable_fields = {
        "account_id",
        "title",
        "description",
        "amount",
        "type",
        "category",
        "date",
    }
    supplied_fields = editable_fields.intersection(payload)

    if partial and not supplied_fields:
        return None, "Provide at least one transaction field to update."

    if not partial:
        required_fields = {"title", "amount", "type", "category", "date"}
        missing_fields = sorted(
            field
            for field in required_fields
            if field not in payload or payload[field] in (None, "")
        )
        if missing_fields:
            return None, f"Missing required fields: {', '.join(missing_fields)}."

    values = {}

    for field in ("title", "category"):
        if field in payload:
            value = payload[field]
            if not isinstance(value, str) or not value.strip():
                return None, f"{field} must be a non-empty string."
            values[field] = value.strip()

    if "description" in payload:
        description = payload["description"]
        if description is not None and not isinstance(description, str):
            return None, "description must be a string or null."
        values["description"] = description.strip() if description else None

    if "amount" in payload:
        if isinstance(payload["amount"], bool):
            return None, "amount must be a positive number."
        try:
            amount = Decimal(str(payload["amount"]))
        except (InvalidOperation, ValueError):
            return None, "amount must be a positive number."
        if not amount.is_finite() or amount <= 0:
            return None, "amount must be a positive number."
        values["amount"] = float(amount)

    if "type" in payload:
        transaction_type = payload["type"]
        if not isinstance(transaction_type, str):
            return None, "type must be either income or expense."
        transaction_type = transaction_type.strip().lower()
        if transaction_type not in {"income", "expense"}:
            return None, "type must be either income or expense."
        values["type"] = transaction_type

    if "date" in payload:
        transaction_date = payload["date"]
        if not isinstance(transaction_date, str):
            return None, "date must use YYYY-MM-DD format."
        try:
            values["date"] = date_value.fromisoformat(transaction_date).isoformat()
        except ValueError:
            return None, "date must use YYYY-MM-DD format."

    if "account_id" in payload:
        account_id = payload["account_id"]
        if account_id is None:
            values["account_id"] = None
        else:
            if isinstance(account_id, bool) or (
                isinstance(account_id, float) and not account_id.is_integer()
            ):
                return None, "account_id must be a positive integer or null."
            try:
                account_id = int(account_id)
            except (TypeError, ValueError):
                return None, "account_id must be a positive integer or null."
            if account_id <= 0:
                return None, "account_id must be a positive integer or null."
            values["account_id"] = account_id

    return values, None


def account_belongs_to_user(database, account_id, user_id):
    if account_id is None:
        return True

    account = database.execute(
        "SELECT id FROM accounts WHERE id = ? AND user_id = ?",
        (account_id, user_id),
    ).fetchone()
    return account is not None


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/transactions"):
        return jsonify({"error": "Resource not found."}), 404
    return error


def send_recovery_email(target_email, recovery_link):
    if app.config["MAIL_SUPPRESS_SEND"]:
        return

    message = MIMEText(
        "Hello,\n\n"
        "You requested a password reset. Use this link to verify your identity:\n"
        f"{recovery_link}\n\n"
        "This link will expire in 15 minutes."
    )
    message["Subject"] = "Password Recovery Link"
    message["From"] = app.config["MAIL_DEFAULT_SENDER"]
    message["To"] = target_email

    with smtplib.SMTP(
        app.config["MAIL_SERVER"],
        app.config["MAIL_PORT"],
        timeout=10,
    ) as server:
        server.starttls()
        server.login(app.config["MAIL_USERNAME"], app.config["MAIL_PASSWORD"])
        server.send_message(message)


@app.route("/")
def home():
    return render_template("public/home.html", user_id=session.get("user_id"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    error = None

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            error = "Username and password are required."
        else:
            user = get_db().execute(
                "SELECT id, username, password_hash FROM users WHERE username = ?",
                (username,),
            ).fetchone()

            if user and check_password_hash(user["password_hash"], password):
                session.clear()
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                return redirect(url_for("dashboard"))

            error = "Invalid username or password."

    success = None
    if request.args.get("reset") == "success":
        success = "Your password has been reset. You can now log in."
    return render_template("auth/login.html", error=error, success=success)


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    error = None

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        invitation_code = request.form.get("invitation_code", "").strip()
        password_error = validate_password(password)

        if not full_name or not email or not username or not password:
            error = "All fields are required."
        elif password_error:
            error = password_error
        else:
            database = get_db()
            existing_user = database.execute(
                """
                SELECT email, username
                FROM users
                WHERE email = ? OR username = ?
                """,
                (email, username),
            ).fetchone()

            if existing_user:
                if existing_user["email"] == email:
                    error = "This email has already been registered."
                else:
                    error = "That username is already taken."
            else:
                password_hash = generate_password_hash(
                    password,
                    method="pbkdf2:sha256",
                    salt_length=16,
                )

                try:
                    with database:
                        cursor = database.execute(
                            """
                            INSERT INTO users (full_name, email, username, password_hash)
                            VALUES (?, ?, ?, ?)
                            """,
                            (full_name, email, username, password_hash),
                        )
                        if invitation_code:
                            _, invitation_error = redeem_invitation(database, cursor.lastrowid, invitation_code)
                            if invitation_error:
                                raise ValueError(invitation_error)
                except (sqlite3.IntegrityError, ValueError) as registration_error:
                    database.rollback()
                    error = str(registration_error) if isinstance(registration_error, ValueError) else "That email or username is already registered."
                else:
                    session.clear()
                    session["user_id"] = cursor.lastrowid
                    session["username"] = username
                    return redirect(url_for("dashboard"))

    return render_template("auth/register.html", error=error)


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    message = None
    error = None

    if request.method == "POST":
        identity = request.form.get("identity", "").strip()
        if not identity:
            error = "Enter your email address or username."
        else:
            database = get_db()
            user = database.execute(
                """
                SELECT id, email
                FROM users
                WHERE email = ? OR username = ?
                """,
                (identity.lower(), identity),
            ).fetchone()

            if user is not None:
                token_ttl = app.config["PASSWORD_RESET_TOKEN_TTL"]
                token = generate_recovery_token(
                    user["id"],
                    app.config["SECRET_KEY"],
                    expires_in=token_ttl,
                )
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=token_ttl)

                database.execute(
                    """
                    UPDATE password_resets
                    SET used = 1
                    WHERE user_id = ? AND used = 0
                    """,
                    (user["id"],),
                )
                database.execute(
                    """
                    INSERT INTO password_resets (user_id, token_hash, expires_at)
                    VALUES (?, ?, ?)
                    """,
                    (user["id"], hash_token(token), expires_at.isoformat()),
                )
                database.commit()

                try:
                    send_recovery_email(user["email"], build_recovery_link(token))
                except (OSError, smtplib.SMTPException):
                    app.logger.exception("Unable to send password recovery email.")
                    database.execute(
                        """
                        UPDATE password_resets
                        SET used = 1
                        WHERE token_hash = ?
                        """,
                        (hash_token(token),),
                    )
                    database.commit()

            message = (
                "If an account matches that information, a password recovery "
                "link has been sent."
            )

    return render_template(
        "auth/forgot_password.html",
        error=error,
        message=message,
    )


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    database = get_db()
    reset_record = get_active_password_reset(database, token)
    if reset_record is None:
        return render_template("auth/reset_password.html", invalid=True), 400

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        error = validate_password(password)
        if error is None and password != confirm_password:
            error = "Passwords do not match."

        if error is None:
            try:
                database.execute("BEGIN IMMEDIATE")
                reset_record = get_active_password_reset(database, token)
                if reset_record is None:
                    database.rollback()
                    return render_template("auth/reset_password.html", invalid=True), 400

                cursor = database.execute(
                    """
                    UPDATE password_resets
                    SET used = 1
                    WHERE id = ? AND used = 0
                    """,
                    (reset_record["id"],),
                )
                if cursor.rowcount != 1:
                    database.rollback()
                    return render_template("auth/reset_password.html", invalid=True), 400

                password_hash = generate_password_hash(
                    password,
                    method="pbkdf2:sha256",
                    salt_length=16,
                )
                database.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (password_hash, reset_record["user_id"]),
                )
                database.execute(
                    """
                    UPDATE password_resets
                    SET used = 1
                    WHERE user_id = ? AND used = 0
                    """,
                    (reset_record["user_id"],),
                )
                database.commit()
            except sqlite3.DatabaseError:
                database.rollback()
                raise

            session.clear()
            return redirect(url_for("login", reset="success"))

    return render_template(
        "auth/reset_password.html",
        error=error,
        invalid=False,
    )


@app.route("/dashboard")
@login_required
def dashboard():
    user = current_user_record()
    return render_template("dashboard/dashboard.html", current_role=user["role"])


@app.route("/family")
@login_required
def family():
    return render_template("family/family.html", current_role=current_user_record()["role"])


@app.route("/api/family", methods=["GET"])
@login_required
def get_family():
    return jsonify(family_state(get_db(), session["user_id"])), 200


@app.route("/api/family/enable", methods=["POST"])
@login_required
def enable_family_management():
    database = get_db()
    user = current_user_record(database)
    if user["role"] != "standard":
        return jsonify({"error": "Only standard users can enable family management."}), 400
    database.execute("UPDATE users SET role = 'parent' WHERE id = ? AND role = 'standard'", (user["id"],))
    database.commit()
    return jsonify({"message": "Family management enabled."}), 200


def eligible_invitation_parent(database, parent_id):
    row = database.execute("SELECT role FROM users WHERE id = ?", (parent_id,)).fetchone()
    return row and row["role"] == "parent"


@app.route("/api/family/invitations", methods=["POST"])
@login_required
def create_family_invitation():
    database = get_db()
    if not eligible_invitation_parent(database, session["user_id"]):
        return jsonify({"error": "Only parent accounts can create invitations."}), 403
    code = secrets.token_urlsafe(9).replace("-", "").replace("_", "").upper()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=24)
    database.execute(
        "INSERT INTO family_invitations (parent_user_id, code_hash, expires_at) VALUES (?, ?, ?)",
        (session["user_id"], invitation_digest(code), expires.isoformat()),
    )
    database.commit()
    return jsonify({"code": code, "expires_at": expires.isoformat()}), 201


@app.route("/api/family/invitations/<int:invitation_id>", methods=["DELETE"])
@login_required
def revoke_family_invitation(invitation_id):
    database = get_db()
    cursor = database.execute(
        "UPDATE family_invitations SET revoked_at = ? WHERE id = ? AND parent_user_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL",
        (datetime.now(timezone.utc).isoformat(), invitation_id, session["user_id"]),
    )
    database.commit()
    if cursor.rowcount == 0:
        return jsonify({"error": "Invitation not found."}), 404
    return jsonify({"message": "Invitation revoked."}), 200


def redeem_invitation(database, user_id, code):
    invitation = database.execute(
        """SELECT * FROM family_invitations WHERE code_hash = ?
           AND redeemed_at IS NULL AND revoked_at IS NULL""",
        (invitation_digest(code),),
    ).fetchone()
    if not invitation:
        return None, "Invalid, redeemed, or revoked invitation code."
    try:
        expires_at = datetime.fromisoformat(invitation["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return None, "Invalid invitation expiration."
    if datetime.now(timezone.utc) >= expires_at:
        return None, "This invitation has expired."
    if invitation["parent_user_id"] == user_id:
        return None, "You cannot join your own family."
    parent = database.execute("SELECT role FROM users WHERE id = ?", (invitation["parent_user_id"],)).fetchone()
    user = database.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not parent or parent["role"] != "parent":
        return None, "This invitation is no longer valid."
    if not user or user["role"] != "standard":
        return None, "Only standard accounts can join a family."
    try:
        database.execute("UPDATE users SET role = 'child' WHERE id = ? AND role = 'standard'", (user_id,))
        database.execute(
            "INSERT INTO family_permissions (parent_user_id, child_user_id) VALUES (?, ?)",
            (invitation["parent_user_id"], user_id),
        )
        database.execute(
            "UPDATE family_invitations SET redeemed_at = ?, redeemed_by_user_id = ? WHERE id = ? AND redeemed_at IS NULL",
            (datetime.now(timezone.utc).isoformat(), user_id, invitation["id"]),
        )
    except sqlite3.IntegrityError:
        raise ValueError("This account is already linked to a family.")
    return invitation, None


@app.route("/api/family/join", methods=["POST"])
@login_required
def join_family():
    payload = request.get_json(silent=True) or {}
    code = payload.get("code")
    if not isinstance(code, str) or not code.strip():
        return jsonify({"error": "Invitation code is required."}), 400
    now = datetime.now(timezone.utc).timestamp()
    attempts = [stamp for stamp in session.get("family_join_attempts", []) if now - stamp < 3600]
    if len(attempts) >= 10:
        return jsonify({"error": "Too many invitation attempts. Try again later."}), 429
    attempts.append(now)
    session["family_join_attempts"] = attempts
    database = get_db()
    try:
        with database:
            _, error = redeem_invitation(database, session["user_id"], code)
            if error:
                return jsonify({"error": error}), 400
    except ValueError as error:
        database.rollback()
        return jsonify({"error": str(error)}), 400
    return jsonify({"message": "You joined the family."}), 200


@app.route("/api/family/unlink/<int:account_id>", methods=["POST"])
@login_required
def unlink_family(account_id):
    database = get_db()
    actor = current_user_record(database)
    relationship = database.execute(
        """SELECT parent_user_id, child_user_id FROM family_permissions
           WHERE (parent_user_id = ? AND child_user_id = ?) OR (parent_user_id = ? AND child_user_id = ?)""",
        (actor["id"], account_id, account_id, actor["id"]),
    ).fetchone()
    if not relationship:
        return jsonify({"error": "Family relationship not found."}), 404
    child_id = relationship["child_user_id"]
    with database:
        database.execute("DELETE FROM family_permissions WHERE parent_user_id = ? AND child_user_id = ?", (relationship["parent_user_id"], child_id))
        database.execute("UPDATE users SET role = 'standard' WHERE id = ? AND role = 'child'", (child_id,))
    return jsonify({"message": "Family relationship ended."}), 200

@app.route("/api/transactions", methods=["POST"])
@financial_access(write=True)
def create_transaction():
    data = request.get_json(silent=True)
    values, validation_error = validate_transaction_payload(data)
    if validation_error:
        return jsonify({"error": validation_error}), 400

    user_id = g.effective_user_id
    database = get_db()
    if not account_belongs_to_user(database, values.get("account_id"), user_id):
        return jsonify({"error": "Account not found."}), 404

    cursor = database.execute(
        """
        INSERT INTO transactions (
            user_id,
            account_id,
            title,
            description,
            amount,
            type,
            category,
            date
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            values.get("account_id"),
            values["title"],
            values.get("description"),
            values["amount"],
            values["type"],
            values["category"],
            values["date"],
        ),
    )
    database.commit()

    transaction = database.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
        (cursor.lastrowid, user_id),
    ).fetchone()
    return jsonify({"transaction": transaction_to_dict(transaction)}), 201


@app.route("/api/transactions", methods=["GET"])
@require_role("admin", "parent", "standard", "child", permission_flag = "can_view")
def get_transactions():
    start_date, end_date, date_error = parse_date_filters(request.args)
    if date_error:
        return jsonify({"error": date_error}), 400
    query = "SELECT * FROM transactions WHERE user_id = ?"
    params = [g.effective_user_id]

    if start_date:
        query += " AND date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND date <= ?"
        params.append(end_date)

    category = request.args.get("category", "").strip()
    if category:
        query += " AND category = ?"
        params.append(category)

    tx_type = request.args.get("type", "").strip().lower()
    if tx_type in {"income", "expense"}:
        query += " AND type = ?"
        params.append(tx_type)

    query += " ORDER BY date DESC, id DESC"

    rows = get_db().execute(query, params).fetchall()
    return jsonify({
        "filters": {"start_date": start_date, "end_date": end_date},
        "count": len(rows),
        "transactions": [transaction_to_dict(row) for row in rows],
    }), 200

@app.route("/api/transactions/<int:transaction_id>", methods=["PUT"])
@financial_access(write=True)
def update_transaction(transaction_id):
    if transaction_id <= 0:
        return jsonify({"error": "Invalid transaction ID."}), 400

    database = get_db()
    transaction = database.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
        (transaction_id, g.effective_user_id),
    ).fetchone()
    if not transaction:
        return jsonify({"error": "Transaction not found."}), 404

    data = request.get_json(silent=True)
    values, validation_error = validate_transaction_payload(data, partial=True)
    if validation_error:
        return jsonify({"error": validation_error}), 400

    account_id = values.get("account_id", transaction["account_id"])
    if not account_belongs_to_user(database, account_id, g.effective_user_id):
        return jsonify({"error": "Account not found."}), 404

    database.execute(
        """
        UPDATE transactions
        SET account_id = ?,
            title = ?,
            description = ?,
            amount = ?,
            type = ?,
            category = ?,
            date = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            account_id,
            values.get("title", transaction["title"]),
            values.get("description", transaction["description"]),
            values.get("amount", transaction["amount"]),
            values.get("type", transaction["type"]),
            values.get("category", transaction["category"]),
            values.get("date", transaction["date"]),
            transaction_id,
            g.effective_user_id,
        ),
    )
    database.commit()

    updated_transaction = database.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
        (transaction_id, g.effective_user_id),
    ).fetchone()
    return jsonify({"transaction": transaction_to_dict(updated_transaction)}), 200


@app.route("/api/transactions/<int:transaction_id>", methods=["DELETE"])
@financial_access(write=True)
def delete_transaction(transaction_id):
    if transaction_id <= 0:
        return jsonify({"error": "Invalid transaction ID."}), 400

    database = get_db()
    cursor = database.execute(
        "DELETE FROM transactions WHERE id = ? AND user_id = ?",
        (transaction_id, g.effective_user_id),
    )
    database.commit()

    if cursor.rowcount == 0:
        return jsonify({"error": "Transaction not found."}), 404

    return jsonify({"message": "Transaction deleted successfully."}), 200

@app.route("/api/savings-goals", methods=["GET"])
@financial_access()
def get_savings_goals():
    goals = [calculate_goal_milestones(row) for row in goal_query(get_db(), g.effective_user_id).fetchall()]
    return jsonify({"goals": goals}), 200


@app.route("/api/spending/summary", methods=["GET"])
@financial_access()
def get_spending_summary():
    period = request.args.get("period", "monthly").strip().lower()
    strategy = get_tracking_strategy(period)
    if strategy is None:
        return jsonify({"error": "period must be weekly, biweekly, monthly, quarterly, or yearly."}), 400

    start, end = strategy.date_range(date_value.today())
    buckets = strategy.chart_buckets(start, end)
    rows = get_db().execute(
        """SELECT date, amount FROM transactions
           WHERE user_id = ? AND type = 'expense' AND date >= ? AND date <= ?
           ORDER BY date ASC, id ASC""",
        (g.effective_user_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    amounts = [Decimal("0.00") for _ in buckets]
    for row in rows:
        transaction_date = date_value.fromisoformat(row["date"])
        bucket_index = next(
            (index for index, bucket in enumerate(buckets) if bucket.start <= transaction_date <= bucket.end),
            None,
        )
        if bucket_index is not None:
            amounts[bucket_index] += Decimal(str(row["amount"]))

    spending = [round(float(amount), 2) for amount in amounts]
    return jsonify({
        "period": period,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "labels": [bucket.label for bucket in buckets],
        "spending": spending,
        "total_spending": round(float(sum(amounts, Decimal("0.00"))), 2),
    }), 200


@app.route("/api/savings-goals", methods=["POST"])
@financial_access(write=True)
def create_savings_goal():
    values, error = validate_goal_payload(request.get_json(silent=True))
    if error:
        return jsonify({"error": error}), 400
    database = get_db()
    cursor = database.execute(
        """INSERT INTO savings_goals (user_id, goal_name, target_amount, current_amount, target_date)
           VALUES (?, ?, ?, ?, ?)""",
        (g.effective_user_id, values["goal_name"], values["target_amount"], values.get("current_amount", 0), values["target_date"]),
    )
    database.commit()
    row = goal_query(database, g.effective_user_id, cursor.lastrowid).fetchone()
    return jsonify({"goal": calculate_goal_milestones(row)}), 201


@app.route("/api/savings-goals/<int:goal_id>", methods=["PUT"])
@financial_access(write=True)
def update_savings_goal(goal_id):
    database = get_db()
    existing = goal_query(database, g.effective_user_id, goal_id).fetchone()
    if not existing:
        return jsonify({"error": "Savings goal not found."}), 404
    values, error = validate_goal_payload(request.get_json(silent=True), partial=True)
    if error:
        return jsonify({"error": error}), 400
    database.execute(
        """UPDATE savings_goals SET goal_name = ?, target_amount = ?, current_amount = ?, target_date = ?
           WHERE id = ? AND user_id = ?""",
        (values.get("goal_name", existing["goal_name"]), values.get("target_amount", existing["target_amount"]),
         values.get("current_amount", existing["current_amount"]), values.get("target_date", existing["target_date"]),
         goal_id, g.effective_user_id),
    )
    database.commit()
    row = goal_query(database, g.effective_user_id, goal_id).fetchone()
    return jsonify({"goal": calculate_goal_milestones(row)}), 200


@app.route("/api/savings-goals/<int:goal_id>", methods=["DELETE"])
@financial_access(write=True)
def delete_savings_goal(goal_id):
    database = get_db()
    cursor = database.execute("DELETE FROM savings_goals WHERE id = ? AND user_id = ?", (goal_id, g.effective_user_id))
    database.commit()
    if cursor.rowcount == 0:
        return jsonify({"error": "Savings goal not found."}), 404
    return jsonify({"message": "Savings goal deleted successfully."}), 200


@app.route("/api/savings-goals/<int:goal_id>/contributions", methods=["POST"])
@financial_access(write=True)
def contribute_to_savings_goal(goal_id):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "amount" not in payload:
        return jsonify({"error": "amount is required."}), 400
    try:
        amount = Decimal(str(payload["amount"]))
    except (InvalidOperation, ValueError):
        return jsonify({"error": "amount must be a positive number."}), 400
    if isinstance(payload["amount"], bool) or not amount.is_finite() or amount <= 0:
        return jsonify({"error": "amount must be a positive number."}), 400
    database = get_db()
    goal = goal_query(database, g.effective_user_id, goal_id).fetchone()
    if not goal:
        return jsonify({"error": "Savings goal not found."}), 404
    database.execute(
        "UPDATE savings_goals SET current_amount = current_amount + ? WHERE id = ? AND user_id = ?",
        (float(amount), goal_id, g.effective_user_id),
    )
    database.commit()
    updated = goal_query(database, g.effective_user_id, goal_id).fetchone()
    return jsonify({"goal": calculate_goal_milestones(updated)}), 200


@app.route("/api/savings-goals/milestones", methods=["GET"])
@require_role("admin", "parent", "standard", "child", permission_flag = "can_view")
def get_savings_milestones():
    rows = get_db().execute(
        """
        SELECT id, goal_name, target_amount, current_amount, target_date, created_at
        FROM savings_goals
        WHERE user_id = ?
        ORDER BY target_date ASC, id DESC
        """,
        (g.effective_user_id,),
    ).fetchall()

    goals_data = [calculate_goal_milestones(row) for row in rows]
    active_goals = [g_item for g_item in goals_data if g_item["status"] != "completed"]

    total_target = sum(g_item["target_amount"] for g_item in active_goals)
    total_saved = sum(g_item["current_amount"] for g_item in active_goals)
    overall_pct = round((total_saved/total_target)*100, 2) if total_target > 0 else 0.0

    return jsonify({
        "summary": {
            "active_goals_count": len(active_goals),
            "completed_goals_count": len(goals_data) - len(active_goals),
            "total_active_target": round(total_target, 2),
            "total_active_saved": round(total_saved, 2),
            "overall_progress_percentage": overall_pct,
        },
        "milestones": goals_data,
    }), 200

def budget_query(database, user_id, budget_id=None):
    query = """
        SELECT b.id, b.budget_name, b.amount, b.period, b.start_date, b.created_at,
               c.category_name
        FROM budgets b
        LEFT JOIN categories c ON b.category_id = c.id
        WHERE b.user_id = ?
    """
    params = [user_id]
    if budget_id is not None:
        query += " AND b.id = ?"
        params.append(budget_id)
    return database.execute(query, params)


def resolve_budget_category(database, category_name):
    return database.execute(
        "SELECT id, category_name FROM categories WHERE category_name = ? AND category_type = 'expense'",
        (category_name,),
    ).fetchone()


@app.route("/api/budgets", methods=["GET"])
@financial_access()
def get_budgets():
    rows = budget_query(get_db(), g.effective_user_id).fetchall()
    return jsonify({"budgets": [budget_to_dict(row) for row in rows]}), 200


@app.route("/api/budgets", methods=["POST"])
@financial_access(write=True)
def create_budget():
    values, validation_error = validate_budget_payload(request.get_json(silent=True))
    if validation_error:
        return jsonify({"error": validation_error}), 400
    database = get_db()
    category = resolve_budget_category(database, values["category"])
    if not category:
        return jsonify({"error": "category must be an existing expense category."}), 400
    cursor = database.execute(
        """INSERT INTO budgets (user_id, category_id, budget_name, amount, period, start_date)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (g.effective_user_id, category["id"], values["budget_name"], values["amount"], values["period"], values["start_date"]),
    )
    database.commit()
    row = budget_query(database, g.effective_user_id, cursor.lastrowid).fetchone()
    return jsonify({"budget": budget_to_dict(row)}), 201


@app.route("/api/budgets/<int:budget_id>", methods=["PUT"])
@financial_access(write=True)
def update_budget(budget_id):
    database = get_db()
    existing = budget_query(database, g.effective_user_id, budget_id).fetchone()
    if not existing:
        return jsonify({"error": "Budget not found."}), 404
    values, validation_error = validate_budget_payload(request.get_json(silent=True), partial=True)
    if validation_error:
        return jsonify({"error": validation_error}), 400
    category_name = values.get("category", existing["category_name"])
    category = resolve_budget_category(database, category_name)
    if not category:
        return jsonify({"error": "category must be an existing expense category."}), 400
    database.execute(
        """UPDATE budgets SET category_id = ?, budget_name = ?, amount = ?, period = ?, start_date = ?
           WHERE id = ? AND user_id = ?""",
        (category["id"], values.get("budget_name", existing["budget_name"]),
         values.get("amount", existing["amount"]), values.get("period", existing["period"]),
         values.get("start_date", existing["start_date"]), budget_id, g.effective_user_id),
    )
    database.commit()
    row = budget_query(database, g.effective_user_id, budget_id).fetchone()
    return jsonify({"budget": budget_to_dict(row)}), 200


@app.route("/api/budgets/<int:budget_id>", methods=["DELETE"])
@financial_access(write=True)
def delete_budget(budget_id):
    database = get_db()
    cursor = database.execute(
        "DELETE FROM budgets WHERE id = ? AND user_id = ?",
        (budget_id, g.effective_user_id),
    )
    database.commit()
    if cursor.rowcount == 0:
        return jsonify({"error": "Budget not found."}), 404
    return jsonify({"message": "Budget deleted successfully."}), 200


@app.route("/api/budgets/summary", methods=["GET"])
@require_role("admin", "parent", "standard", "child", permission_flag="can_view")
def get_budget_calculations():
    database = get_db()
    budgets = database.execute(
        """
        SELECT b.id, b.budget_name, b.amount, b.period, b.start_date,
               c.category_name
        FROM budgets b
        LEFT JOIN categories c ON b.category_id = c.id
        WHERE b.user_id = ?
        ORDER BY b.id DESC
        """,
        (g.effective_user_id,),
    ).fetchall()

    results = []
    total_budgeted = Decimal("0.00")
    total_spent = Decimal("0.00")

    for budget in budgets:
        limit_amount = Decimal(str(budget["amount"]))
        window_start, window_end = get_budget_window(budget["start_date"], budget["period"])

        if budget["category_name"]:
            spent_row = database.execute(
                """
                SELECT COALESCE(SUM(amount), 0) AS spent
                FROM transactions
                WHERE user_id = ?
                  AND type = 'expense'
                  AND category = ?
                  AND date >= ?
                  AND date <= ?
                """,
                (
                    g.effective_user_id,
                    budget["category_name"],
                    window_start.isoformat(),
                    window_end.isoformat(),
                ),
            ).fetchone()
        else:
            # Uncategorized / overall budget
            spent_row = database.execute(
                """
                SELECT COALESCE(SUM(amount), 0) AS spent
                FROM transactions
                WHERE user_id = ?
                  AND type = 'expense'
                  AND date >= ?
                  AND date <= ?
                """,
                (
                    g.effective_user_id,
                    window_start.isoformat(),
                    window_end.isoformat(),
                ),
            ).fetchone()

        spent_amount = Decimal(str(spent_row["spent"]))
        remaining_amount = limit_amount - spent_amount
        utilization_pct = (
            round(float((spent_amount / limit_amount) * 100), 2)
            if limit_amount > 0
            else 0.0
        )

        total_budgeted += limit_amount
        total_spent += spent_amount

        results.append({
            "id": budget["id"],
            "budget_name": budget["budget_name"],
            "category": budget["category_name"] or "All Categories",
            "period": budget["period"],
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "limit_amount": float(limit_amount),
            "spent_amount": round(float(spent_amount), 2),
            "remaining_amount": round(float(remaining_amount), 2),
            "utilization_percentage": utilization_pct,
            "is_over_budget": spent_amount > limit_amount,
        })

    return jsonify({
        "totals": {
            "total_budgeted": round(float(total_budgeted), 2),
            "total_spent": round(float(total_spent), 2),
            "total_remaining": round(float(total_budgeted - total_spent), 2),
        },
        "budgets": results,
    }), 200


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(debug=True)
