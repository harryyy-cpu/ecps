import base64
import csv
import io
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------- config
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "system.db")
DATASET = os.path.join(BASE_DIR, "dataset.csv")
STATIC_DIR = os.path.join(BASE_DIR, "static")
PH_TZ = timezone(timedelta(hours=8))

# Iisa lang ang admin. Palitan sa environment variables kung gusto mo.
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

# Lugar -> (default na presyo bawat kWh sa ₱, karaniwang temperatura °C)
# APPROXIMATE lang ito. Pwedeng i-edit ng user ang rate sa form, at pwede mo ring
# palitan ang mga numbers dito para tumugma sa actual na bill ng lugar ninyo.
LOCATIONS = {
    "Metro Manila (Meralco)":       (12.50, 31.0),
    "Occidental Mindoro (OMECO)":   (14.00, 30.0),
    "Oriental Mindoro (ORMECO)":    (13.50, 30.0),
    "Palawan (PALECO)":             (16.00, 30.0),
    "Cebu (VECO)":                  (11.80, 30.0),
    "Iloilo (MORE Power)":          (11.50, 30.0),
    "Davao (Davao Light)":          (10.50, 29.0),
    "Baguio (BENECO)":              (11.00, 24.0),
    "Custom / Iba pang lugar":      (11.50, 30.0),
}
DEFAULT_LOCATION = "Custom / Iba pang lugar"

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ecps-dev-secret-change-me")
os.makedirs(STATIC_DIR, exist_ok=True)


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
        # para gumana pa rin sa lumang system.db
        add_column(conn, "users", "created_at", "TEXT")
        add_column(conn, "predictions", "location", "TEXT")
        add_column(conn, "predictions", "rate", "REAL")

        # seed ng nag-iisang admin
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
        # Accuracy = sa 20% na HINDI ginamit sa training (mas totoo kaysa sa buong dataset)
        split = int(len(self.dataset) * 0.8)
        test_coef = fit(self.dataset[:split])
        r2, self.mae = r_squared(test_coef, self.dataset[split:])
        self.accuracy = round(r2 * 100, 1)
        self.mae = round(self.mae, 1)
        # Final model: gamit ang lahat ng data
        self.coef = fit(self.dataset)

    def predict(self, temp, occupants, appliances):
        return predict_with(self.coef, temp, occupants, appliances)


# ---------------------------------------------------------------- charts
def style_axes(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def generate_analytics_plots(model):
    """Static ang mga ito (galing sa dataset), kaya isang beses lang gagawin pag start."""
    groups = {}
    for r in model.dataset:
        groups.setdefault(int(r["occupants"]), []).append(r["kwh"])
    occs = sorted(groups)
    avg_kwh = [sum(groups[o]) / len(groups[o]) for o in occs]

    fig, ax = plt.subplots(figsize=(6.8, 3.2), dpi=110)
    ax.bar(occs, avg_kwh, color="#f5a623", alpha=0.85, width=0.55, label="Avg kWh")
    ax.plot(occs, avg_kwh, color="#141414", marker="o", linewidth=2, label="Trend")
    ax.set_xticks(occs)
    ax.set_xlabel("Household Occupants", fontsize=9)
    ax.set_ylabel("Consumption (kWh)", fontsize=9)
    style_axes(ax)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    ax.legend(frameon=False, fontsize=8.5)
    plt.tight_layout()
    plt.savefig(os.path.join(STATIC_DIR, "analytics_trend.png"), transparent=True)
    plt.close()

    # Impact = |coefficient| x standard deviation ng feature, para patas ang
    # paghahambing ng °C, tao, at appliances (magkakaiba kasi ang unit nila).
    def std(key):
        vals = [r[key] for r in model.dataset]
        m = sum(vals) / len(vals)
        return (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5

    weights = [abs(model.coef[1]) * std("temp"),
               abs(model.coef[2]) * std("occupants"),
               abs(model.coef[3]) * std("appliances")]
    fig, ax = plt.subplots(figsize=(4.4, 3.2), dpi=110)
    ax.pie(weights, labels=["Temperature", "Occupants", "Appliances"], autopct="%1.0f%%",
           startangle=140, colors=["#f5a623", "#141414", "#fbbf24"], pctdistance=0.76,
           textprops={"fontsize": 9},
           wedgeprops=dict(width=0.38, edgecolor="white", linewidth=2))
    ax.text(0, 0, f"{model.accuracy}%\nR² (test)", ha="center", va="center",
            fontsize=10, fontweight="bold")
    plt.tight_layout()
    plt.savefig(os.path.join(STATIC_DIR, "factor_donut.png"), transparent=True)
    plt.close()


def prediction_plot_b64(model, latest, occ, app_count):
    """In-memory ang chart (base64) para hindi mag-overwrite ang chart ng ibang user."""
    sample = model.dataset[:300]
    x_line = [24 + i * 0.5 for i in range(29)]
    y_line = [model.predict(t, occ, app_count) for t in x_line]
    fig, ax = plt.subplots(figsize=(7.6, 3.6), dpi=110)
    ax.scatter([r["temp"] for r in sample], [r["kwh"] for r in sample],
               color="#f5a623", alpha=0.45, s=30, label="Dataset Pattern")
    ax.plot(x_line, y_line, color="#141414", linewidth=2.2, linestyle="--",
            label=f"Regression Fit ({occ} occupants, {app_count} appliances)")
    if latest:
        ax.scatter([latest["temp"]], [latest["kwh"]], color="#dc2626", s=160, zorder=5,
                   edgecolors="#ffffff", linewidth=2, label=f"Your Input ({latest['kwh']} kWh)")
    ax.set_title("Consumption Pattern & Linear Regression Fit", fontsize=11, fontweight="bold")
    ax.set_xlabel("Average Temperature (°C)", fontsize=9)
    ax.set_ylabel("Consumption (kWh)", fontsize=9)
    style_axes(ax)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(fontsize=8.5)
    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format="png", transparent=True)
    plt.close()
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- startup
init_db()
model = ElectricityModel(DATASET)
generate_analytics_plots(model)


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
            flash("Admin lang ang may access sa page na iyon.", "danger")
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
                flash("Naka-disable ang account na ito. Kontakin ang admin.", "danger")
            else:
                session["user"] = user["username"]
                return redirect(url_for("dashboard"))
        else:
            flash("Maling username o password.", "danger")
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
            flash("Punan lahat ng fields.", "danger")
        elif len(username) < 3 or " " in username:
            flash("Username: at least 3 characters at walang space.", "danger")
        elif len(password) < 6:
            flash("Password: at least 6 characters.", "danger")
        else:
            try:
                with get_db() as conn:
                    conn.execute(
                        "INSERT INTO users (fullname, username, email, password, role, created_at) "
                        "VALUES (?, ?, ?, ?, 'User', ?)",
                        (fullname, username, email, generate_password_hash(password), now_str()))
                flash("Registered na! Pwede ka nang mag-login.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("Gamit na ang username na iyon.", "danger")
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
                           accuracy=model.accuracy, recent=recent, total_rows=len(model.dataset))


@app.route("/analytics")
@login_required
def analytics():
    kwhs = [r["kwh"] for r in model.dataset]
    temps = [r["temp"] for r in model.dataset]
    stats = {"avg": round(sum(kwhs) / len(kwhs), 2), "max": round(max(kwhs), 2),
             "min": round(min(kwhs), 2), "avg_temp": round(sum(temps) / len(temps), 1),
             "rows": len(kwhs), "coef": [round(c, 3) for c in model.coef],
             "accuracy": model.accuracy, "mae": model.mae}
    return render_template("analytics.html", active="analytics", stats=stats)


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
            flash("Mali ang input. Temp 10–50°C, occupants 1–30, appliances 1–60, rate ₱0–100/kWh.", "danger")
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
    plot = prediction_plot_b64(model, latest, form["occupants"], form["appliances"])
    return render_template("prediction.html", active="prediction", latest=latest, history=history,
                           plot=plot, form=form, locations=LOCATIONS)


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
                    flash("Naidagdag na ang bagong user.", "success")
                except sqlite3.IntegrityError:
                    flash("Gamit na ang username na iyon.", "danger")
                except ValueError:
                    flash("Password: at least 6 characters.", "danger")
            elif target and target["id"] == g.me["id"]:
                flash("Hindi mo pwedeng galawin ang sarili mong admin account.", "danger")
            elif target and action == "delete":
                conn.execute("DELETE FROM predictions WHERE username = ?", (target["username"],))
                conn.execute("DELETE FROM users WHERE id = ?", (target["id"],))
                flash(f"Natanggal na si @{target['username']}.", "success")
            elif target and action == "toggle":
                new = "Disabled" if target["status"] == "Active" else "Active"
                conn.execute("UPDATE users SET status = ? WHERE id = ?", (new, target["id"]))
                flash(f"@{target['username']} ay {new} na.", "success")
        return redirect(url_for("users"))

    with get_db() as conn:
        all_users = conn.execute(
            "SELECT u.*, (SELECT COUNT(*) FROM predictions p WHERE p.username = u.username) AS pred_count "
            "FROM users u ORDER BY u.id").fetchall()
    return render_template("users.html", active="users", users=all_users)


if __name__ == "__main__":
    app.run(debug=True)
