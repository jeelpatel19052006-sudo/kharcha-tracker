from datetime import date, datetime
from functools import wraps
import json
import os
import re
import sqlite3

from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "kharcha.db")

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "1234"

DEFAULT_CATEGORIES = [
    ("Food & Chai", "☕", "#F59E0B"),
    ("Groceries", "🛒", "#10B981"),
    ("Travel & Petrol", "⛽", "#3B82F6"),
    ("Bills & Recharge", "⚡", "#8B5CF6"),
    ("Shopping", "🛍️", "#EC4899"),
    ("Entertainment", "🎬", "#F97316"),
    ("Other", "📦", "#64748B"),
]

PAYMENT_MODES = ["Bank", "Cash", "UPI", "Card"]

BANK_CHOICES = [
    "SBI",
    "HDFC",
    "ICICI",
    "Axis",
    "Kotak",
    "PNB",
    "Bank of Baroda",
    "Paytm/PhonePe Wallet",
    "Other",
]

ACCOUNT_TYPES = ["Savings Account", "UPI Lite / Wallet", "Credit Card", "Cash"]

ACCOUNT_THEMES = [
    ("#0F172A", "Obsidian"),
    ("#1E3A8A", "Royal Blue"),
    ("#065F46", "Emerald"),
    ("#7C2D12", "Copper"),
    ("#581C87", "Violet"),
    ("#0E7490", "Teal"),
]

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.secret_key = os.environ.get("SECRET_KEY", "kharcha-tracker-secret-2026")


def get_db_connection():
    db_file = DB_PATH or os.path.join(BASE_DIR, "kharcha.db")
    conn = sqlite3.connect(db_file, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = get_db_connection()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = get_db_connection()
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            icon TEXT NOT NULL DEFAULT '📦',
            color TEXT NOT NULL DEFAULT '#64748B',
            is_default INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS bank_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            bank_name TEXT NOT NULL,
            account_type TEXT NOT NULL DEFAULT 'Savings Account',
            upi_id TEXT DEFAULT '',
            account_last4 TEXT DEFAULT '',
            current_balance REAL NOT NULL DEFAULT 0,
            color_theme TEXT NOT NULL DEFAULT '#0F172A',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            account_id INTEGER,
            amount REAL NOT NULL,
            tx_type TEXT NOT NULL CHECK(tx_type IN ('Expense', 'Income')),
            payment_mode TEXT NOT NULL CHECK(payment_mode IN ('Bank', 'Cash', 'UPI', 'Card')),
            category TEXT NOT NULL,
            tx_date TEXT NOT NULL,
            note TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (account_id) REFERENCES bank_accounts(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            month TEXT NOT NULL,
            overall_limit REAL NOT NULL DEFAULT 0,
            category_limits TEXT NOT NULL DEFAULT '{}',
            UNIQUE(user_id, month),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS app_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    # Migrate existing transactions table if it lacks account_id or uses old payment modes
    tx_cols = [
        r[1] for r in conn.execute("PRAGMA table_info(transactions)").fetchall()
    ]
    tx_schema_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='transactions'"
    ).fetchone()
    tx_sql = tx_schema_row[0] if tx_schema_row else ""
    if "account_id" not in tx_cols or "Bank Transfer" in tx_sql or "'Bank'" not in tx_sql:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(
            """
            ALTER TABLE transactions RENAME TO transactions_old;
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                account_id INTEGER,
                amount REAL NOT NULL,
                tx_type TEXT NOT NULL CHECK(tx_type IN ('Expense', 'Income')),
                payment_mode TEXT NOT NULL CHECK(payment_mode IN ('Bank', 'Cash', 'UPI', 'Card')),
                category TEXT NOT NULL,
                tx_date TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (account_id) REFERENCES bank_accounts(id) ON DELETE SET NULL
            );
            INSERT INTO transactions (id, user_id, account_id, amount, tx_type, payment_mode, category, tx_date, note, created_at)
            SELECT
                id,
                user_id,
                account_id,
                amount,
                tx_type,
                CASE
                    WHEN payment_mode = 'Bank Transfer' THEN 'Bank'
                    WHEN payment_mode IN ('Debit Card', 'Credit Card') THEN 'Card'
                    WHEN payment_mode IN ('Bank', 'Cash', 'UPI', 'Card') THEN payment_mode
                    ELSE 'UPI'
                END,
                category,
                tx_date,
                note,
                created_at
            FROM transactions_old;
            DROP TABLE transactions_old;
            """
        )
        conn.execute("PRAGMA foreign_keys = ON")

    # Seed default Cash Wallet for any existing users without bank accounts
    users_without_accounts = conn.execute(
        """
        SELECT u.id FROM users u
        LEFT JOIN bank_accounts b ON b.user_id = u.id
        WHERE b.id IS NULL
        """
    ).fetchall()
    for row in users_without_accounts:
        conn.execute(
            """
            INSERT INTO bank_accounts (user_id, bank_name, account_type, upi_id, account_last4, current_balance, color_theme)
            VALUES (?, 'Cash Wallet', 'Cash', '', '', 0, '#065F46')
            """,
            (row[0],),
        )

    seeded = conn.execute(
        "SELECT value FROM app_meta WHERE key = 'categories_seeded'"
    ).fetchone()
    if seeded is None:
        for name, icon, color in DEFAULT_CATEGORIES:
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (name, icon, color, is_default)
                VALUES (?, ?, ?, 1)
                """,
                (name, icon, color),
            )
        conn.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('categories_seeded', '1')"
        )
    conn.commit()
    conn.close()


@app.template_filter("inr")
def format_inr(value):
    """Format a number using Indian rupee comma grouping."""
    try:
        num = float(value or 0)
    except (TypeError, ValueError):
        num = 0.0

    sign = "-" if num < 0 else ""
    num = abs(num)
    whole = int(round(num)) if abs(num - round(num)) < 0.005 else int(num)
    frac = ""
    if abs(num - int(num)) >= 0.005:
        formatted = f"{num:.2f}"
        whole_str, frac_str = formatted.split(".")
        frac = "." + frac_str
    else:
        whole_str = str(whole)

    if len(whole_str) > 3:
        last3 = whole_str[-3:]
        rest = whole_str[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        grouped = ",".join(groups) + "," + last3
    else:
        grouped = whole_str

    return f"{sign}₹{grouped}{frac}"


@app.template_filter("short_date")
def format_short_date(value):
    try:
        dt = datetime.strptime(str(value)[:10], "%Y-%m-%d")
        return dt.strftime("%d %b %Y")
    except ValueError:
        return str(value)


@app.template_filter("mask_upi")
def mask_upi(value):
    """Mask personal handle characters/digits while keeping the bank suffix."""
    text = (value or "").strip()
    if not text:
        return ""
    if "@" in text:
        local, domain = text.split("@", 1)
        prefix = local[:2] if len(local) > 2 else local[:1]
        return f"{prefix}•••@{domain}"
    if len(text) <= 4:
        return "••••"
    return f"{text[:2]}•••{text[-2:]}"


def ensure_default_wallet(db, user_id):
    row = db.execute(
        "SELECT id FROM bank_accounts WHERE user_id = ? LIMIT 1", (user_id,)
    ).fetchone()
    if row is None:
        db.execute(
            """
            INSERT INTO bank_accounts (user_id, bank_name, account_type, upi_id, account_last4, current_balance, color_theme)
            VALUES (?, 'Cash Wallet', 'Cash', '', '', 0, '#065F46')
            """,
            (user_id,),
        )
        db.commit()


def _get_user_accounts(db, user_id):
    return db.execute(
        "SELECT * FROM bank_accounts WHERE user_id = ? ORDER BY id ASC",
        (user_id,),
    ).fetchall()


def _resolve_user_account(db, user_id, raw_account_id):
    if raw_account_id is None or str(raw_account_id).strip() in ("", "none", "None"):
        return None
    try:
        acc_id = int(raw_account_id)
    except (TypeError, ValueError):
        return None
    row = db.execute(
        "SELECT id FROM bank_accounts WHERE id = ? AND user_id = ?",
        (acc_id, user_id),
    ).fetchone()
    return row["id"] if row else None


def _balance_delta(tx_type, amount):
    val = float(amount or 0)
    return -val if tx_type == "Expense" else val


def _apply_account_balance(db, account_id, user_id, delta):
    if account_id is None or not delta:
        return
    db.execute(
        "UPDATE bank_accounts SET current_balance = current_balance + ? WHERE id = ? AND user_id = ?",
        (float(delta), account_id, user_id),
    )


def get_selected_month():
    req_month = request.args.get("month", "").strip()
    if re.match(r"^\d{4}-\d{2}$", req_month):
        session["selected_month"] = req_month
        return req_month

    saved = session.get("selected_month")
    if saved and re.match(r"^\d{4}-\d{2}$", saved):
        return saved

    current = date.today().strftime("%Y-%m")
    session["selected_month"] = current
    return current


def build_month_options(db, user_id, selected_month):
    today = date.today()
    months = set()
    for offset in range(-6, 3):
        year = today.year
        month = today.month + offset
        while month <= 0:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        months.add(f"{year:04d}-{month:02d}")

    months.add(selected_month)

    rows = db.execute(
        "SELECT DISTINCT substr(tx_date, 1, 7) AS m FROM transactions WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    for row in rows:
        if row["m"] and re.match(r"^\d{4}-\d{2}$", row["m"]):
            months.add(row["m"])

    b_rows = db.execute(
        "SELECT DISTINCT month AS m FROM budgets WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    for row in b_rows:
        if row["m"] and re.match(r"^\d{4}-\d{2}$", row["m"]):
            months.add(row["m"])

    options = []
    for m in sorted(months, reverse=True):
        label = datetime.strptime(m + "-01", "%Y-%m-%d").strftime("%b %Y")
        options.append({"value": m, "label": label})
    return options


def get_categories_map(db):
    rows = db.execute("SELECT id, name, icon, color, is_default FROM categories ORDER BY id ASC").fetchall()
    cat_list = [dict(r) for r in rows]
    cat_map = {r["name"]: dict(r) for r in rows}
    return cat_list, cat_map


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            return redirect(url_for("login"))
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            session.pop("user_id", None)
            session.pop("username", None)
            session.pop("user_full_name", None)
            flash("Session expired or account removed. Please sign in again.", "error")
            return redirect(url_for("login"))
        g.current_user = user
        return f(*args, **kwargs)

    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)

    return decorated


def get_user_budget(db, user_id, month):
    row = db.execute(
        "SELECT * FROM budgets WHERE user_id = ? AND month = ?",
        (user_id, month),
    ).fetchone()
    if not row:
        return 0.0, {}
    try:
        cat_limits = json.loads(row["category_limits"] or "{}")
    except json.JSONDecodeError:
        cat_limits = {}
    return float(row["overall_limit"] or 0.0), cat_limits


# ---------------------------------------------------------------------------
# User Authentication Routes (Mobile App Frame)
# ---------------------------------------------------------------------------


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("home"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if not full_name or not username or not email or not password:
            flash("All fields are required.", "error")
            return render_template("mobile/register.html", form=request.form)

        if username.lower() == ADMIN_USERNAME:
            flash("This username is reserved. Please choose another.", "error")
            return render_template("mobile/register.html", form=request.form)

        if len(password) < 4:
            flash("Password must be at least 4 characters long.", "error")
            return render_template("mobile/register.html", form=request.form)

        db = get_db()
        existing = db.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing:
            flash("Username is already taken. Try a different one.", "error")
            return render_template("mobile/register.html", form=request.form)

        pw_hash = generate_password_hash(password)
        cur = db.execute(
            """
            INSERT INTO users (full_name, username, email, password_hash)
            VALUES (?, ?, ?, ?)
            """,
            (full_name, username, email, pw_hash),
        )
        new_user_id = cur.lastrowid
        db.execute(
            """
            INSERT INTO bank_accounts (user_id, bank_name, account_type, upi_id, account_last4, current_balance, color_theme)
            VALUES (?, 'Cash Wallet', 'Cash', '', '', 0, '#065F46')
            """,
            (new_user_id,),
        )
        db.commit()
        flash("Account created successfully! Sign in to start tracking.", "success")
        return redirect(url_for("login"))

    return render_template("mobile/register.html", form={})


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("home"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter both username and password.", "error")
            return render_template("mobile/login.html", username=username)

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "error")
            return render_template("mobile/login.html", username=username)

        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["user_full_name"] = user["full_name"]
        return redirect(url_for("home"))

    return render_template("mobile/login.html", username="")


@app.route("/logout", methods=["POST", "GET"])
def logout():
    session.pop("user_id", None)
    session.pop("username", None)
    session.pop("user_full_name", None)
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# User Mobile App Routes
# ---------------------------------------------------------------------------


@app.route("/")
@login_required
def home():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)
    _, cat_map = get_categories_map(db)
    accounts = _get_user_accounts(db, user["id"])

    mode_filter = request.args.get("mode", "All").strip()
    if mode_filter not in ("All",) + tuple(PAYMENT_MODES):
        mode_filter = "All"

    raw_acc_filter = request.args.get("account_id", "all").strip()
    account_filter = "all"
    if raw_acc_filter != "all":
        resolved = _resolve_user_account(db, user["id"], raw_acc_filter)
        if resolved is not None:
            account_filter = str(resolved)

    overall_budget, _ = get_user_budget(db, user["id"], selected_month)

    totals_row = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN tx_type = 'Expense' THEN amount ELSE 0 END), 0) AS total_spent,
            COALESCE(SUM(CASE WHEN tx_type = 'Income' THEN amount ELSE 0 END), 0) AS total_income
        FROM transactions
        WHERE user_id = ? AND substr(tx_date, 1, 7) = ?
        """,
        (user["id"], selected_month),
    ).fetchone()

    total_spent = float(totals_row["total_spent"] or 0.0)
    total_income = float(totals_row["total_income"] or 0.0)
    remaining_balance = overall_budget - total_spent

    if overall_budget > 0:
        spent_pct = round((total_spent / overall_budget) * 100, 1)
    else:
        spent_pct = 0.0

    bar_pct = min(spent_pct, 100.0)
    if spent_pct >= 100:
        bar_state = "danger"
    elif spent_pct >= 80:
        bar_state = "warning"
    else:
        bar_state = "safe"

    query = """
        SELECT
            t.*,
            b.bank_name AS account_bank_name,
            b.upi_id AS account_upi_id,
            b.account_last4 AS account_last4
        FROM transactions t
        LEFT JOIN bank_accounts b ON b.id = t.account_id
        WHERE t.user_id = ? AND substr(t.tx_date, 1, 7) = ?
    """
    params = [user["id"], selected_month]
    if mode_filter != "All":
        query += " AND t.payment_mode = ?"
        params.append(mode_filter)
    if account_filter != "all":
        query += " AND t.account_id = ?"
        params.append(int(account_filter))
    query += " ORDER BY t.tx_date DESC, t.id DESC"

    transactions = db.execute(query, params).fetchall()

    return render_template(
        "mobile/home.html",
        user=user,
        active_tab="home",
        selected_month=selected_month,
        month_options=month_options,
        mode_filter=mode_filter,
        account_filter=account_filter,
        payment_modes=PAYMENT_MODES,
        accounts=accounts,
        overall_budget=overall_budget,
        total_spent=total_spent,
        total_income=total_income,
        remaining_balance=remaining_balance,
        spent_pct=spent_pct,
        bar_pct=bar_pct,
        bar_state=bar_state,
        transactions=transactions,
        cat_map=cat_map,
    )


def _parse_transaction_form(form, categories, fallback_date):
    """Parse and validate transaction form fields shared by mobile and admin handlers."""
    raw_amount = form.get("amount", "").strip()
    try:
        amount = float(raw_amount)
    except ValueError as exc:
        raise ValueError("Please enter a valid amount greater than ₹0.") from exc
    if amount <= 0:
        raise ValueError("Please enter a valid amount greater than ₹0.")

    tx_type = form.get("tx_type", "Expense").strip()
    if tx_type not in ("Expense", "Income"):
        tx_type = "Expense"

    payment_mode = form.get("payment_mode", "").strip()
    if payment_mode not in PAYMENT_MODES:
        raise ValueError("Please select a valid payment mode (Bank, Cash, UPI, or Card).")

    category = form.get("category", "").strip()
    if not category:
        category = categories[0]["name"] if categories else "Other"

    tx_date = form.get("tx_date", "").strip() or fallback_date
    note = form.get("note", "").strip()
    return amount, tx_type, payment_mode, category, tx_date, note


@app.route("/add", methods=["GET", "POST"])
@login_required
def add_transaction():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)
    categories, _ = get_categories_map(db)
    accounts = _get_user_accounts(db, user["id"])

    today_str = date.today().strftime("%Y-%m-%d")
    if not today_str.startswith(selected_month):
        today_str = f"{selected_month}-01"

    default_account_id = accounts[0]["id"] if accounts else None

    if request.method == "POST":
        account_id = _resolve_user_account(db, user["id"], request.form.get("account_id"))
        if account_id is None and accounts:
            account_id = accounts[0]["id"]

        try:
            amount, tx_type, payment_mode, category, tx_date, note = _parse_transaction_form(
                request.form, categories, today_str
            )
        except ValueError as err:
            flash(str(err), "error")
            return render_template(
                "mobile/add.html",
                user=user,
                active_tab="add",
                selected_month=selected_month,
                month_options=month_options,
                categories=categories,
                accounts=accounts,
                payment_modes=PAYMENT_MODES,
                default_account_id=account_id or default_account_id,
                today_str=request.form.get("tx_date", "").strip() or today_str,
                form=request.form,
            )

        db.execute(
            """
            INSERT INTO transactions (user_id, account_id, amount, tx_type, payment_mode, category, tx_date, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user["id"], account_id, amount, tx_type, payment_mode, category, tx_date, note),
        )
        _apply_account_balance(db, account_id, user["id"], _balance_delta(tx_type, amount))
        db.commit()
        session["selected_month"] = tx_date[:7]
        flash(f"{tx_type} of {format_inr(amount)} added!", "success")
        return redirect(url_for("home"))

    return render_template(
        "mobile/add.html",
        user=user,
        active_tab="add",
        selected_month=selected_month,
        month_options=month_options,
        categories=categories,
        accounts=accounts,
        payment_modes=PAYMENT_MODES,
        default_account_id=default_account_id,
        today_str=today_str,
        form={},
    )


@app.route("/edit/<int:tx_id>", methods=["GET", "POST"])
@login_required
def edit_transaction(tx_id):
    db = get_db()
    user = g.current_user
    tx = db.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
        (tx_id, user["id"]),
    ).fetchone()
    if tx is None:
        flash("Transaction not found or access denied.", "error")
        return redirect(url_for("home"))

    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)
    categories, _ = get_categories_map(db)
    accounts = _get_user_accounts(db, user["id"])

    if request.method == "POST":
        new_account_id = _resolve_user_account(db, user["id"], request.form.get("account_id"))
        try:
            amount, tx_type, payment_mode, category, tx_date, note = _parse_transaction_form(
                request.form, categories, tx["tx_date"]
            )
        except ValueError as err:
            flash(str(err), "error")
            return render_template(
                "mobile/edit.html",
                user=user,
                active_tab="home",
                selected_month=selected_month,
                month_options=month_options,
                categories=categories,
                accounts=accounts,
                payment_modes=PAYMENT_MODES,
                tx=tx,
                form=request.form,
            )

        # Reverse old transaction balance impact, then apply updated balance impact
        _apply_account_balance(
            db, tx["account_id"], user["id"], -_balance_delta(tx["tx_type"], tx["amount"])
        )
        db.execute(
            """
            UPDATE transactions
            SET account_id = ?, amount = ?, tx_type = ?, payment_mode = ?, category = ?, tx_date = ?, note = ?
            WHERE id = ? AND user_id = ?
            """,
            (new_account_id, amount, tx_type, payment_mode, category, tx_date, note, tx_id, user["id"]),
        )
        _apply_account_balance(
            db, new_account_id, user["id"], _balance_delta(tx_type, amount)
        )
        db.commit()
        session["selected_month"] = tx_date[:7]
        flash("Transaction updated!", "success")
        return redirect(url_for("home"))

    form_data = {
        "amount": f"{tx['amount']:g}",
        "tx_type": tx["tx_type"],
        "payment_mode": tx["payment_mode"],
        "category": tx["category"],
        "tx_date": tx["tx_date"],
        "note": tx["note"] or "",
        "account_id": str(tx["account_id"]) if tx["account_id"] is not None else "",
    }
    return render_template(
        "mobile/edit.html",
        user=user,
        active_tab="home",
        selected_month=selected_month,
        month_options=month_options,
        categories=categories,
        accounts=accounts,
        payment_modes=PAYMENT_MODES,
        tx=tx,
        form=form_data,
    )


@app.route("/delete/<int:tx_id>", methods=["POST"])
@app.route("/delete-transaction/<int:tx_id>", methods=["POST"])
@login_required
def delete_transaction(tx_id):
    db = get_db()
    user_id = g.current_user["id"]
    tx = db.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
        (tx_id, user_id),
    ).fetchone()
    if tx is None:
        flash("Transaction not found or access denied.", "error")
        return redirect(url_for("home"))

    _apply_account_balance(
        db, tx["account_id"], user_id, -_balance_delta(tx["tx_type"], tx["amount"])
    )
    db.execute("DELETE FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id))
    db.commit()
    flash("Transaction deleted.", "success")
    return redirect(url_for("home"))


def _parse_account_form(form):
    bank_name = form.get("bank_name", "").strip()
    custom_bank = form.get("custom_bank_name", "").strip()
    if bank_name == "Other" and custom_bank:
        bank_name = custom_bank
    if not bank_name:
        raise ValueError("Please choose or enter a bank / wallet name.")

    account_type = form.get("account_type", "Savings Account").strip()
    if account_type not in ACCOUNT_TYPES:
        account_type = "Savings Account"

    upi_id = form.get("upi_id", "").strip()
    last4 = re.sub(r"\D", "", form.get("account_last4", "").strip())[:4]

    raw_balance = form.get("current_balance", "0").strip() or "0"
    try:
        current_balance = float(raw_balance)
    except ValueError as exc:
        raise ValueError("Please enter a valid numeric balance.") from exc

    color_theme = form.get("color_theme", "#0F172A").strip() or "#0F172A"
    return bank_name, account_type, upi_id, last4, current_balance, color_theme


@app.route("/accounts", methods=["GET", "POST"])
@login_required
def accounts():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)

    if request.method == "POST":
        try:
            bank_name, account_type, upi_id, last4, current_balance, color_theme = _parse_account_form(
                request.form
            )
        except ValueError as err:
            flash(str(err), "error")
            account_rows = _get_user_accounts(db, user["id"])
            net_balance = sum(float(a["current_balance"] or 0) for a in account_rows)
            return render_template(
                "mobile/accounts.html",
                user=user,
                active_tab="accounts",
                selected_month=selected_month,
                month_options=month_options,
                accounts=account_rows,
                net_balance=net_balance,
                bank_choices=BANK_CHOICES,
                account_types=ACCOUNT_TYPES,
                account_themes=ACCOUNT_THEMES,
                form=request.form,
            )

        db.execute(
            """
            INSERT INTO bank_accounts (user_id, bank_name, account_type, upi_id, account_last4, current_balance, color_theme)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user["id"], bank_name, account_type, upi_id, last4, current_balance, color_theme),
        )
        db.commit()
        flash(f"{bank_name} added successfully!", "success")
        return redirect(url_for("accounts"))

    account_rows = _get_user_accounts(db, user["id"])
    net_balance = sum(float(a["current_balance"] or 0) for a in account_rows)
    return render_template(
        "mobile/accounts.html",
        user=user,
        active_tab="accounts",
        selected_month=selected_month,
        month_options=month_options,
        accounts=account_rows,
        net_balance=net_balance,
        bank_choices=BANK_CHOICES,
        account_types=ACCOUNT_TYPES,
        account_themes=ACCOUNT_THEMES,
        form={},
    )


@app.route("/accounts/edit/<int:account_id>", methods=["GET", "POST"])
@login_required
def edit_account(account_id):
    db = get_db()
    user = g.current_user
    acc = db.execute(
        "SELECT * FROM bank_accounts WHERE id = ? AND user_id = ?",
        (account_id, user["id"]),
    ).fetchone()
    if acc is None:
        flash("Account not found or access denied.", "error")
        return redirect(url_for("accounts"))

    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)

    if request.method == "POST":
        try:
            bank_name, account_type, upi_id, last4, current_balance, color_theme = _parse_account_form(
                request.form
            )
        except ValueError as err:
            flash(str(err), "error")
            return render_template(
                "mobile/edit_account.html",
                user=user,
                active_tab="accounts",
                selected_month=selected_month,
                month_options=month_options,
                acc=acc,
                bank_choices=BANK_CHOICES,
                account_types=ACCOUNT_TYPES,
                account_themes=ACCOUNT_THEMES,
                form=request.form,
            )

        db.execute(
            """
            UPDATE bank_accounts
            SET bank_name = ?, account_type = ?, upi_id = ?, account_last4 = ?, current_balance = ?, color_theme = ?
            WHERE id = ? AND user_id = ?
            """,
            (bank_name, account_type, upi_id, last4, current_balance, color_theme, account_id, user["id"]),
        )
        db.commit()
        flash("Account updated!", "success")
        return redirect(url_for("accounts"))

    in_choices = acc["bank_name"] in BANK_CHOICES
    form_data = {
        "bank_name": acc["bank_name"] if in_choices else "Other",
        "custom_bank_name": "" if in_choices else acc["bank_name"],
        "account_type": acc["account_type"],
        "upi_id": acc["upi_id"] or "",
        "account_last4": acc["account_last4"] or "",
        "current_balance": f"{acc['current_balance']:g}",
        "color_theme": acc["color_theme"] or "#0F172A",
    }
    return render_template(
        "mobile/edit_account.html",
        user=user,
        active_tab="accounts",
        selected_month=selected_month,
        month_options=month_options,
        acc=acc,
        bank_choices=BANK_CHOICES,
        account_types=ACCOUNT_TYPES,
        account_themes=ACCOUNT_THEMES,
        form=form_data,
    )


@app.route("/accounts/delete/<int:account_id>", methods=["POST"])
@login_required
def delete_account(account_id):
    db = get_db()
    cur = db.execute(
        "DELETE FROM bank_accounts WHERE id = ? AND user_id = ?",
        (account_id, g.current_user["id"]),
    )
    db.commit()
    if cur.rowcount:
        flash("Bank / UPI account deleted.", "success")
    else:
        flash("Account not found or access denied.", "error")
    return redirect(url_for("accounts"))


@app.route("/analytics")
@login_required
def analytics():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)
    _, cat_map = get_categories_map(db)

    cat_rows = db.execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE user_id = ? AND tx_type = 'Expense' AND substr(tx_date, 1, 7) = ?
        GROUP BY category
        ORDER BY total DESC
        """,
        (user["id"], selected_month),
    ).fetchall()

    total_expense = sum(float(r["total"]) for r in cat_rows)
    category_breakdown = []
    palette = ["#10B981", "#3B82F6", "#F59E0B", "#8B5CF6", "#EC4899", "#F97316", "#06B6D4", "#64748B"]
    for idx, row in enumerate(cat_rows):
        amt = float(row["total"])
        pct = round((amt / total_expense) * 100, 1) if total_expense > 0 else 0.0
        cat_info = cat_map.get(row["category"], {})
        category_breakdown.append(
            {
                "name": row["category"],
                "amount": amt,
                "pct": pct,
                "icon": cat_info.get("icon", "📦"),
                "color": cat_info.get("color", palette[idx % len(palette)]),
            }
        )

    mode_rows = db.execute(
        """
        SELECT payment_mode, COALESCE(SUM(amount), 0) AS total, COUNT(*) AS cnt
        FROM transactions
        WHERE user_id = ? AND tx_type = 'Expense' AND substr(tx_date, 1, 7) = ?
        GROUP BY payment_mode
        """,
        (user["id"], selected_month),
    ).fetchall()

    mode_totals = {m: {"amount": 0.0, "count": 0, "pct": 0.0} for m in PAYMENT_MODES}
    for row in mode_rows:
        m = row["payment_mode"]
        if m in mode_totals:
            amt = float(row["total"])
            mode_totals[m] = {
                "amount": amt,
                "count": int(row["cnt"]),
                "pct": round((amt / total_expense) * 100, 1) if total_expense > 0 else 0.0,
            }

    income_row = db.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS total_income
        FROM transactions
        WHERE user_id = ? AND tx_type = 'Income' AND substr(tx_date, 1, 7) = ?
        """,
        (user["id"], selected_month),
    ).fetchone()
    total_income = float(income_row["total_income"] or 0.0)

    return render_template(
        "mobile/analytics.html",
        user=user,
        active_tab="analytics",
        selected_month=selected_month,
        month_options=month_options,
        total_expense=total_expense,
        total_income=total_income,
        category_breakdown=category_breakdown,
        mode_totals=mode_totals,
        payment_modes=PAYMENT_MODES,
    )


@app.route("/budget", methods=["GET", "POST"])
@login_required
def budget():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)
    categories, _ = get_categories_map(db)

    if request.method == "POST":
        raw_overall = request.form.get("overall_limit", "0").strip()
        try:
            overall_limit = max(0.0, float(raw_overall or 0))
        except ValueError:
            flash("Please enter a valid overall monthly budget.", "error")
            return redirect(url_for("budget"))

        cat_limits = {}
        for cat in categories:
            field_name = f"cat_limit_{cat['id']}"
            raw_val = request.form.get(field_name, "0").strip()
            try:
                val = max(0.0, float(raw_val or 0))
            except ValueError:
                val = 0.0
            if val > 0:
                cat_limits[cat["name"]] = val

        db.execute(
            """
            INSERT INTO budgets (user_id, month, overall_limit, category_limits)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, month) DO UPDATE SET
                overall_limit = excluded.overall_limit,
                category_limits = excluded.category_limits
            """,
            (user["id"], selected_month, overall_limit, json.dumps(cat_limits)),
        )
        db.commit()
        flash("Monthly budget saved!", "success")
        return redirect(url_for("budget"))

    overall_limit, cat_limits = get_user_budget(db, user["id"], selected_month)

    spent_rows = db.execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS spent
        FROM transactions
        WHERE user_id = ? AND tx_type = 'Expense' AND substr(tx_date, 1, 7) = ?
        GROUP BY category
        """,
        (user["id"], selected_month),
    ).fetchall()
    spent_by_cat = {r["category"]: float(r["spent"]) for r in spent_rows}
    total_spent = sum(spent_by_cat.values())

    category_items = []
    for cat in categories:
        limit = float(cat_limits.get(cat["name"], 0.0))
        spent = spent_by_cat.get(cat["name"], 0.0)
        pct = round((spent / limit) * 100, 1) if limit > 0 else 0.0
        category_items.append(
            {
                "id": cat["id"],
                "name": cat["name"],
                "icon": cat["icon"],
                "color": cat["color"],
                "limit": limit,
                "spent": spent,
                "pct": pct,
                "bar_pct": min(pct, 100.0),
            }
        )

    return render_template(
        "mobile/budget.html",
        user=user,
        active_tab="budget",
        selected_month=selected_month,
        month_options=month_options,
        overall_limit=overall_limit,
        total_spent=total_spent,
        category_items=category_items,
    )


@app.route("/profile")
@login_required
def profile():
    db = get_db()
    user = g.current_user
    selected_month = get_selected_month()
    month_options = build_month_options(db, user["id"], selected_month)

    stats = db.execute(
        """
        SELECT
            COUNT(*) AS total_tx,
            COALESCE(SUM(CASE WHEN tx_type = 'Expense' THEN amount ELSE 0 END), 0) AS all_time_expense,
            COALESCE(SUM(CASE WHEN payment_mode = 'UPI' THEN 1 ELSE 0 END), 0) AS upi_count
        FROM transactions
        WHERE user_id = ?
        """,
        (user["id"],),
    ).fetchone()

    return render_template(
        "mobile/profile.html",
        user=user,
        active_tab="profile",
        selected_month=selected_month,
        month_options=month_options,
        stats=stats,
    )


# ---------------------------------------------------------------------------
# Full-Width Web Admin Panel (/admin) - Completely Isolated from User App
# ---------------------------------------------------------------------------


@app.route("/admin")
def admin_entry():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("admin_login"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["admin_logged_in"] = True
            return redirect(url_for("admin_dashboard"))

        flash("Invalid admin credentials.", "error")
        return render_template("admin/login.html", username=username)

    return render_template("admin/login.html", username="")


@app.route("/admin/logout", methods=["POST", "GET"])
def admin_logout():
    session.pop("admin_logged_in", None)
    flash("Admin session ended.", "success")
    return redirect(url_for("admin_login"))


def _admin_kpis(db):
    total_users = db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    total_expenses = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions WHERE tx_type = 'Expense'"
    ).fetchone()["s"]
    mode_rows = db.execute(
        "SELECT payment_mode, COUNT(*) AS c FROM transactions GROUP BY payment_mode"
    ).fetchall()
    mode_counts = {m: 0 for m in PAYMENT_MODES}
    for r in mode_rows:
        if r["payment_mode"] in mode_counts:
            mode_counts[r["payment_mode"]] = int(r["c"] or 0)
    avg_budget = db.execute(
        "SELECT COALESCE(AVG(overall_limit), 0) AS a FROM budgets WHERE overall_limit > 0"
    ).fetchone()["a"]
    return {
        "total_users": int(total_users or 0),
        "total_expenses": float(total_expenses or 0.0),
        "upi_count": mode_counts["UPI"],
        "mode_counts": mode_counts,
        "avg_budget": float(avg_budget or 0.0),
    }


def _query_admin_users(db, q=""):
    sql = """
        SELECT
            u.id,
            u.full_name,
            u.username,
            u.email,
            u.created_at,
            (SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.id) AS tx_count,
            (SELECT COALESCE(SUM(CASE WHEN t.tx_type = 'Expense' THEN t.amount ELSE 0 END), 0) FROM transactions t WHERE t.user_id = u.id) AS total_spent,
            (SELECT COUNT(*) FROM bank_accounts b WHERE b.user_id = u.id) AS account_count,
            (SELECT COALESCE(SUM(b.current_balance), 0) FROM bank_accounts b WHERE b.user_id = u.id) AS net_balance
        FROM users u
    """
    params = []
    if q:
        sql += " WHERE u.full_name LIKE ? OR u.username LIKE ? OR u.email LIKE ?"
        like = f"%{q}%"
        params.extend([like, like, like])
    sql += " ORDER BY u.id DESC"
    return db.execute(sql, params).fetchall()


def _query_admin_transactions(db, q="", mode="All", category="All", tx_type="All"):
    sql = """
        SELECT
            t.id,
            t.account_id,
            t.amount,
            t.tx_type,
            t.payment_mode,
            t.category,
            t.tx_date,
            t.note,
            u.username,
            u.full_name,
            b.bank_name AS account_bank_name,
            b.account_type AS account_type,
            b.upi_id AS account_upi_id,
            b.account_last4 AS account_last4
        FROM transactions t
        JOIN users u ON u.id = t.user_id
        LEFT JOIN bank_accounts b ON b.id = t.account_id
        WHERE 1=1
    """
    params = []
    if q:
        sql += " AND (u.username LIKE ? OR u.full_name LIKE ? OR t.note LIKE ? OR t.category LIKE ? OR b.bank_name LIKE ? OR b.upi_id LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like, like, like, like])
    if mode != "All":
        sql += " AND t.payment_mode = ?"
        params.append(mode)
    if category != "All":
        sql += " AND t.category = ?"
        params.append(category)
    if tx_type != "All":
        sql += " AND t.tx_type = ?"
        params.append(tx_type)
    sql += " ORDER BY t.tx_date DESC, t.id DESC"
    return db.execute(sql, params).fetchall()


def _query_admin_accounts(db, q=""):
    sql = """
        SELECT
            b.*,
            u.username,
            u.full_name,
            COUNT(t.id) AS tx_count
        FROM bank_accounts b
        JOIN users u ON u.id = b.user_id
        LEFT JOIN transactions t ON t.account_id = b.id
    """
    params = []
    if q:
        sql += " WHERE u.username LIKE ? OR u.full_name LIKE ? OR b.bank_name LIKE ? OR b.account_type LIKE ?"
        like = f"%{q}%"
        params.extend([like, like, like, like])
    sql += " GROUP BY b.id ORDER BY u.id ASC, b.id ASC"
    return db.execute(sql, params).fetchall()


def _query_admin_categories(db):
    return db.execute(
        """
        SELECT
            c.id,
            c.name,
            c.icon,
            c.color,
            c.is_default,
            COUNT(t.id) AS usage_count
        FROM categories c
        LEFT JOIN transactions t ON t.category = c.name
        GROUP BY c.id
        ORDER BY c.id ASC
        """
    ).fetchall()


@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    db = get_db()
    q = request.args.get("q", "").strip()
    mode = request.args.get("mode", "All").strip()
    category = request.args.get("category", "All").strip()

    kpis = _admin_kpis(db)
    users = _query_admin_users(db)
    transactions = _query_admin_transactions(db, q=q, mode=mode, category=category)
    categories = _query_admin_categories(db)
    accounts = _query_admin_accounts(db)

    return render_template(
        "admin/dashboard.html",
        admin_tab="dashboard",
        kpis=kpis,
        users=users,
        transactions=transactions,
        categories=categories,
        accounts=accounts,
        payment_modes=PAYMENT_MODES,
        q=q,
        mode=mode,
        category=category,
    )


@app.route("/admin/accounts")
@admin_required
def admin_accounts():
    db = get_db()
    q = request.args.get("q", "").strip()
    accounts = _query_admin_accounts(db, q=q)
    users_summary = _query_admin_users(db, q=q)
    return render_template(
        "admin/accounts.html",
        admin_tab="accounts",
        accounts=accounts,
        users_summary=users_summary,
        q=q,
    )


@app.route("/admin/users")
@admin_required
def admin_users():
    db = get_db()
    q = request.args.get("q", "").strip()
    users = _query_admin_users(db, q=q)
    return render_template(
        "admin/users.html",
        admin_tab="users",
        users=users,
        q=q,
    )


@app.route("/admin/users/delete/<int:user_id>", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    db = get_db()
    cur = db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()
    if cur.rowcount:
        flash("User and all associated records deleted.", "success")
    next_url = request.form.get("next") or url_for("admin_users")
    return redirect(next_url)


@app.route("/admin/transactions")
@admin_required
def admin_transactions():
    db = get_db()
    q = request.args.get("q", "").strip()
    mode = request.args.get("mode", "All").strip()
    category = request.args.get("category", "All").strip()
    tx_type = request.args.get("tx_type", "All").strip()

    transactions = _query_admin_transactions(
        db, q=q, mode=mode, category=category, tx_type=tx_type
    )
    categories = _query_admin_categories(db)
    return render_template(
        "admin/transactions.html",
        admin_tab="transactions",
        transactions=transactions,
        categories=categories,
        payment_modes=PAYMENT_MODES,
        q=q,
        mode=mode,
        category=category,
        tx_type=tx_type,
    )


def _safe_admin_next(candidate, fallback_endpoint="admin_transactions"):
    if candidate and candidate.startswith("/admin"):
        return candidate
    return url_for(fallback_endpoint)


@app.route("/admin/edit_tx/<int:tx_id>", methods=["GET", "POST"])
@admin_required
def admin_edit_transaction(tx_id):
    db = get_db()
    tx = db.execute(
        """
        SELECT t.*, u.username, u.full_name
        FROM transactions t
        JOIN users u ON u.id = t.user_id
        WHERE t.id = ?
        """,
        (tx_id,),
    ).fetchone()
    if tx is None:
        flash("Transaction not found.", "error")
        return redirect(url_for("admin_transactions"))

    categories, _ = get_categories_map(db)
    user_accounts = _get_user_accounts(db, tx["user_id"])
    next_url = _safe_admin_next(
        request.form.get("next") or request.args.get("next")
    )

    if request.method == "POST":
        new_account_id = _resolve_user_account(
            db, tx["user_id"], request.form.get("account_id")
        )
        try:
            amount, tx_type, payment_mode, category, tx_date, note = _parse_transaction_form(
                request.form, categories, tx["tx_date"]
            )
        except ValueError as err:
            flash(str(err), "error")
            return render_template(
                "admin/edit_tx.html",
                admin_tab="transactions",
                tx=tx,
                categories=categories,
                user_accounts=user_accounts,
                payment_modes=PAYMENT_MODES,
                form=request.form,
                next_url=next_url,
            )

        _apply_account_balance(
            db, tx["account_id"], tx["user_id"], -_balance_delta(tx["tx_type"], tx["amount"])
        )
        db.execute(
            """
            UPDATE transactions
            SET account_id = ?, amount = ?, tx_type = ?, payment_mode = ?, category = ?, tx_date = ?, note = ?
            WHERE id = ?
            """,
            (new_account_id, amount, tx_type, payment_mode, category, tx_date, note, tx_id),
        )
        _apply_account_balance(
            db, new_account_id, tx["user_id"], _balance_delta(tx_type, amount)
        )
        db.commit()
        flash(f"Transaction #{tx_id} updated.", "success")
        return redirect(next_url)

    form_data = {
        "amount": f"{tx['amount']:g}",
        "tx_type": tx["tx_type"],
        "payment_mode": tx["payment_mode"],
        "category": tx["category"],
        "tx_date": tx["tx_date"],
        "note": tx["note"] or "",
        "account_id": str(tx["account_id"]) if tx["account_id"] is not None else "",
    }
    return render_template(
        "admin/edit_tx.html",
        admin_tab="transactions",
        tx=tx,
        categories=categories,
        user_accounts=user_accounts,
        payment_modes=PAYMENT_MODES,
        form=form_data,
        next_url=next_url,
    )


@app.route("/admin/delete_tx/<int:tx_id>", methods=["POST"])
@app.route("/admin/transactions/delete/<int:tx_id>", methods=["POST"])
@admin_required
def admin_delete_transaction(tx_id):
    db = get_db()
    tx = db.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if tx is None:
        flash("Transaction not found.", "error")
    else:
        _apply_account_balance(
            db, tx["account_id"], tx["user_id"], -_balance_delta(tx["tx_type"], tx["amount"])
        )
        db.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        db.commit()
        flash("Transaction removed.", "success")
    next_url = _safe_admin_next(request.form.get("next"))
    return redirect(next_url)


@app.route("/admin/categories", methods=["GET"])
@admin_required
def admin_categories():
    db = get_db()
    categories = _query_admin_categories(db)
    return render_template(
        "admin/categories.html",
        admin_tab="categories",
        categories=categories,
    )


@app.route("/admin/categories/add", methods=["POST"])
@admin_required
def admin_add_category():
    name = request.form.get("name", "").strip()
    icon = request.form.get("icon", "📦").strip() or "📦"
    color = request.form.get("color", "#10B981").strip() or "#10B981"

    if not name:
        flash("Category name cannot be empty.", "error")
        next_url = request.form.get("next") or url_for("admin_categories")
        return redirect(next_url)

    db = get_db()
    existing = db.execute(
        "SELECT id FROM categories WHERE LOWER(name) = LOWER(?)", (name,)
    ).fetchone()
    if existing:
        flash(f"Category '{name}' already exists.", "error")
    else:
        db.execute(
            "INSERT INTO categories (name, icon, color, is_default) VALUES (?, ?, ?, 0)",
            (name, icon, color),
        )
        db.commit()
        flash(f"Category '{name}' added.", "success")

    next_url = request.form.get("next") or url_for("admin_categories")
    return redirect(next_url)


@app.route("/admin/categories/delete/<int:cat_id>", methods=["POST"])
@admin_required
def admin_delete_category(cat_id):
    db = get_db()
    total_cats = db.execute("SELECT COUNT(*) AS c FROM categories").fetchone()["c"]
    if total_cats <= 1:
        flash("At least one category must remain.", "error")
    else:
        cur = db.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
        db.commit()
        if cur.rowcount:
            flash("Category deleted.", "success")

    next_url = request.form.get("next") or url_for("admin_categories")
    return redirect(next_url)


@app.after_request
def add_pwa_headers(response):
    if request.path in ("/static/sw.js", "/sw.js"):
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/sw.js")
def root_service_worker():
    return send_from_directory(os.path.join(BASE_DIR, "static"), "sw.js", mimetype="application/javascript")


@app.route("/api/admin/latest")
def api_admin_latest():
    if not session.get("admin_logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    kpis = _admin_kpis(db)
    tx_rows = _query_admin_transactions(db)[:25]
    tx_list = []
    for tx in tx_rows:
        tx_list.append(
            {
                "id": tx["id"],
                "full_name": tx["full_name"],
                "username": tx["username"],
                "amount": float(tx["amount"]),
                "amount_formatted": format_inr(tx["amount"]),
                "tx_type": tx["tx_type"],
                "payment_mode": tx["payment_mode"],
                "category": tx["category"],
                "tx_date": tx["tx_date"],
                "tx_date_formatted": format_short_date(tx["tx_date"]),
                "note": tx["note"] or "",
                "account_bank_name": tx["account_bank_name"] or "",
                "account_upi_masked": mask_upi(tx["account_upi_id"]) if tx["account_upi_id"] else "",
                "account_last4": tx["account_last4"] or "",
            }
        )

    return jsonify(
        {
            "kpis": {
                **kpis,
                "total_expenses_formatted": format_inr(kpis["total_expenses"]),
                "avg_budget_formatted": format_inr(kpis["avg_budget"]),
            },
            "transactions": tx_list,
            "synced_at": datetime.now().strftime("%H:%M:%S"),
        }
    )


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
