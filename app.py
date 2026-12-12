import csv
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------- config
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "system.db")
DATASET = os.path.join(BASE_DIR, "dataset.csv")
PH_TZ = timezone(timedelta(hours=8))

# There is only ONE admin. Change these with environment variables.
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

# Location -> (default price per kWh in PHP, typical temperature in °C)
# These numbers are APPROXIMATE. Users can edit the rate in the form, and you can
# change the values here to match the real bills in your area.
LOCATIONS = {
    "Metro Manila (Meralco)":       (12.50, 31.0),
    "Occidental Mindoro (OMECO)":   (14.00, 30.0),
    "Oriental Mindoro (ORMECO)":    (13.50, 30.0),
    "Palawan (PALECO)":             (16.00, 30.0),
    "Cebu (VECO)":                  (11.80, 30.0),
    "Iloilo (MORE Power)":          (11.50, 30.0),
    "Davao (Davao Light)":          (10.50, 29.0),
    "Baguio (BENECO)":              (11.00, 24.0),
    "Custom / Other location":      (11.50, 30.0),
}
DEFAULT_LOCATION = "Custom / Other location"

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ecps-dev-secret-change-me")


# ---------------------------------------------------------------- database
@contextmanager
def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def now_str():
    return datetime.now(PH_TZ).strftime("%Y-%m-%d %H:%M:%S")


def add_column(conn, table, column, definition):
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fullname TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            email TEXT NOT NULL,
            password TEXT NOT NULL,
            role TEXT DEFAULT 'User',
            status TEXT DEFAULT 'Active',
            created_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            temp REAL, occupants INTEGER, appliances INTEGER,
            kwh REAL, bill REAL,
            created_at TEXT
        )""")
        # keeps an older system.db working
        add_column(conn, "users", "created_at", "TEXT")
        add_column(conn, "predictions", "location", "TEXT")
        add_column(conn, "predictions", "rate", "REAL")

        # seed the single admin account
        if not conn.execute("SELECT 1 FROM users WHERE role = 'Admin'").fetchone():
            conn.execute(
                "INSERT OR IGNORE INTO users (fullname, username, email, password, role, created_at) "
                "VALUES (?, ?, ?, ?, 'Admin', ?)",
                ("System Administrator", ADMIN_USERNAME, "admin@ecps.local",
                 generate_password_hash(ADMIN_PASSWORD), now_str()))
            conn.execute("UPDATE users SET role = 'Admin' WHERE username = ?", (ADMIN_USERNAME,))


# ---------------------------------------------------------------- model
def feat(temp, occ, app_count):
    return [1.0, float(temp), float(occ), float(app_count)]


def solve(A, b):
    """Gaussian elimination with partial pivoting."""
    n = len(A)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(M[r][i]))
        M[i], M[pivot] = M[pivot], M[i]
        if abs(M[i][i]) < 1e-12:
            M[i][i] = 1e-12
        for r in range(i + 1, n):
            factor = M[r][i] / M[i][i]
            for c in range(i, n + 1):
                M[r][c] -= factor * M[i][c]
    x = [0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (M[i][n] - sum(M[i][j] * x[j] for j in range(i + 1, n))) / M[i][i]
    return x


def fit(rows):
    X = [feat(r["temp"], r["occupants"], r["appliances"]) for r in rows]
    y = [r["kwh"] for r in rows]
    n = len(X[0])
    XtX = [[sum(row[i] * row[j] for row in X) for j in range(n)] for i in range(n)]
    Xty = [sum(row[i] * val for row, val in zip(X, y)) for i in range(n)]
    return solve(XtX, Xty)


def predict_with(coef, temp, occ, app_count):
    return max(0, sum(c * v for c, v in zip(coef, feat(temp, occ, app_count))))


def r_squared(coef, rows):
    y = [r["kwh"] for r in rows]
    preds = [predict_with(coef, r["temp"], r["occupants"], r["appliances"]) for r in rows]
    mean_y = sum(y) / len(y)
    ss_res = sum((a - p) ** 2 for a, p in zip(y, preds))
    ss_tot = sum((a - mean_y) ** 2 for a in y)
    mae = sum(abs(a - p) for a, p in zip(y, preds)) / len(y)
    return 1 - ss_res / ss_tot, mae


class ElectricityModel:
    def __init__(self, csv_file):
        with open(csv_file, newline="") as f:
            self.dataset = [{k: float(r[k]) for k in ("temp", "occupants", "appliances", "kwh")}
                            for r in csv.DictReader(f)]
        # Accuracy is measured on the 20% of data NOT used for training.
        split = int(len(self.dataset) * 0.8)
        test_coef = fit(self.dataset[:split])
        r2, mae = r_squared(test_coef, self.dataset[split:])
        self.accuracy = round(r2 * 100, 1)
        self.mae = round(mae, 1)
        # Final model uses all rows.
        self.coef = fit(self.dataset)

    def predict(self, temp, occupants, appliances):
        return predict_with(self.coef, temp, occupants, appliances)


def build_chart_data(m):
    """Data for the interactive (Chart.js) charts. Computed once at startup."""
    groups = {}
    for r in m.dataset:
        groups.setdefault(int(r["occupants"]), []).append(r["kwh"])
    occs = sorted(groups)

    def std(key):
        vals = [r[key] for r in m.dataset]
        mean = sum(vals) / len(vals)
        return (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5

    # impact = |coefficient| x standard deviation, so °C, people and appliances are comparable
    impact = [abs(m.coef[1]) * std("temp"),
              abs(m.coef[2]) * std("occupants"),
              abs(m.coef[3]) * std("appliances")]
    total = sum(impact)
    return {
        "occupants": occs,
        "avg_kwh": [round(sum(groups[o]) / len(groups[o]), 1) for o in occs],
        "factor_labels": ["Temperature", "Occupants", "Appliances"],
        "factor_pct": [round(v / total * 100, 1) for v in impact],
        "accuracy": m.accuracy,
        "coef": m.coef,
        "points": [{"x": r["temp"], "y": r["kwh"]} for r in m.dataset[:400]],
    }


# ---------------------------------------------------------------- startup
init_db()
model = ElectricityModel(DATASET)
CHART_DATA = build_chart_data(model)


# ---------------------------------------------------------------- auth helpers
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        username = session.get("user")
        me = None
        if username:
            with get_db() as conn:
                me = conn.execute("SELECT id, fullname, username, role, status FROM users "
                                  "WHERE username = ?", (username,)).fetchone()
        if not me or me["status"] != "Active":
            session.clear()
            return redirect(url_for("login"))
        g.me = me
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if g.me["role"] != "Admin":
            flash("Only the admin can open that page.", "danger")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)
    return wrapped


@app.context_processor
def inject_user():
    me = g.get("me")
    return {"me": me, "is_admin": bool(me and me["role"] == "Admin")}


# ---------------------------------------------------------------- auth routes
@app.route("/", methods=["GET", "POST"])
def login():
    if session.get("user"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with get_db() as conn:
            user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if user and check_password_hash(user["password"], password):
            if user["status"] != "Active":
                flash("This account is disabled. Please contact the admin.", "danger")
            else:
                session["user"] = user["username"]
                return redirect(url_for("dashboard"))
        else:
            flash("Incorrect username or password.", "danger")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        fullname = request.form.get("fullname", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        if not (fullname and username and email):
            flash("Please fill in all fields.", "danger")
        elif len(username) < 3 or " " in username:
            flash("Username must be at least 3 characters with no spaces.", "danger")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
        else:
            try:
                with get_db() as conn:
                    conn.execute(
                        "INSERT INTO users (fullname, username, email, password, role, created_at) "
                        "VALUES (?, ?, ?, ?, 'User', ?)",
                        (fullname, username, email, generate_password_hash(password), now_str()))
                flash("Registration successful! You can now log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That username is already taken.", "danger")
    return render_template("register.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- pages
@app.route("/dashboard")
@login_required
def dashboard():
    admin = g.me["role"] == "Admin"
    where, args = ("", ()) if admin else ("WHERE username = ?", (g.me["username"],))
    with get_db() as conn:
        totals = conn.execute(f"SELECT COUNT(*) AS n, COALESCE(SUM(kwh),0) AS kwh, "
                              f"COALESCE(SUM(bill),0) AS bill FROM predictions {where}", args).fetchone()
        recent = conn.execute(f"SELECT username, kwh, bill, created_at FROM predictions {where} "
                              f"ORDER BY id DESC LIMIT 5", args).fetchall()
        total_users = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'User'").fetchone()[0]
    return render_template("dashboard.html", active="dashboard",
                           total_kwh=round(totals["kwh"], 1), total_bill=round(totals["bill"], 2),
                           pred_count=totals["n"], total_users=total_users,
                           accuracy=model.accuracy, recent=recent, total_rows=len(model.dataset),
                           chart=CHART_DATA)


@app.route("/analytics")
@login_required
def analytics():
    kwhs = [r["kwh"] for r in model.dataset]
    temps = [r["temp"] for r in model.dataset]
    stats = {"avg": round(sum(kwhs) / len(kwhs), 2), "max": round(max(kwhs), 2),
             "min": round(min(kwhs), 2), "avg_temp": round(sum(temps) / len(temps), 1),
             "rows": len(kwhs), "coef": [round(c, 3) for c in model.coef],
             "accuracy": model.accuracy, "mae": model.mae}
    return render_template("analytics.html", active="analytics", stats=stats, chart=CHART_DATA)


@app.route("/prediction", methods=["GET", "POST"])
@login_required
def prediction():
    admin = g.me["role"] == "Admin"
    latest = None
    form = {"location": DEFAULT_LOCATION, "rate": LOCATIONS[DEFAULT_LOCATION][0],
            "temp": 30.0, "occupants": 4, "appliances": 10}

    if request.method == "POST":
        try:
            temp = float(request.form["temp"])
            occ = int(request.form["occupants"])
            appl = int(request.form["appliances"])
            rate = float(request.form["rate"])
            location = request.form.get("location", DEFAULT_LOCATION)
            if location not in LOCATIONS:
                location = DEFAULT_LOCATION
            form = {"location": location, "rate": rate, "temp": temp,
                    "occupants": occ, "appliances": appl}
            if not (10 <= temp <= 50 and 1 <= occ <= 30 and 1 <= appl <= 60 and 0 < rate <= 100):
                raise ValueError
        except (KeyError, ValueError):
            flash("Invalid input. Temperature 10–50 °C, occupants 1–30, appliances 1–60, rate ₱0–100 per kWh.", "danger")
        else:
            kwh = round(model.predict(temp, occ, appl), 2)
            bill = round(kwh * rate, 2)
            with get_db() as conn:
                conn.execute("INSERT INTO predictions (username, temp, occupants, appliances, kwh, bill, "
                             "location, rate, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                             (g.me["username"], temp, occ, appl, kwh, bill, location, rate, now_str()))
            latest = {"temp": temp, "kwh": kwh, "bill": bill, "rate": rate, "location": location}

    where, args = ("", ()) if admin else ("WHERE username = ?", (g.me["username"],))
    with get_db() as conn:
        history = conn.execute(f"SELECT * FROM predictions {where} ORDER BY id DESC LIMIT ?",
                               args + (50 if admin else 15,)).fetchall()
    return render_template("prediction.html", active="prediction", latest=latest, history=history,
                           form=form, locations=LOCATIONS, chart=CHART_DATA)


@app.route("/users", methods=["GET", "POST"])
@admin_required
def users():
    if request.method == "POST":
        action = request.form.get("action")
        uid = request.form.get("user_id", type=int)
        with get_db() as conn:
            target = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
            if action == "add":
                try:
                    pw = request.form.get("password", "")
                    if len(pw) < 6:
                        raise ValueError
                    conn.execute("INSERT INTO users (fullname, username, email, password, role, created_at) "
                                 "VALUES (?, ?, ?, ?, 'User', ?)",
                                 (request.form.get("fullname", "").strip(), request.form.get("username", "").strip(),
                                  request.form.get("email", "").strip(), generate_password_hash(pw), now_str()))
                    flash("New user added.", "success")
                except sqlite3.IntegrityError:
                    flash("That username is already taken.", "danger")
                except ValueError:
                    flash("Password must be at least 6 characters.", "danger")
            elif target and target["id"] == g.me["id"]:
                flash("You cannot change your own admin account.", "danger")
            elif target and action == "delete":
                conn.execute("DELETE FROM predictions WHERE username = ?", (target["username"],))
                conn.execute("DELETE FROM users WHERE id = ?", (target["id"],))
                flash(f"@{target['username']} was removed.", "success")
            elif target and action == "toggle":
                new = "Disabled" if target["status"] == "Active" else "Active"
                conn.execute("UPDATE users SET status = ? WHERE id = ?", (new, target["id"]))
                flash(f"@{target['username']} is now {new}.", "success")
        return redirect(url_for("users"))

    with get_db() as conn:
        all_users = conn.execute(
            "SELECT u.*, (SELECT COUNT(*) FROM predictions p WHERE p.username = u.username) AS pred_count "
            "FROM users u ORDER BY u.id").fetchall()
    return render_template("users.html", active="users", users=all_users)


if __name__ == "__main__":
    app.run(debug=True)
