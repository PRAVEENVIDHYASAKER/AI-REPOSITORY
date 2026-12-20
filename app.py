"""Auto Spares Shop Management System - Flask + SQLite backend.

Configuration comes from the environment (see README.md). The app refuses to
start without SECRET_KEY and SHOP_GSTIN, and `python app.py init-db` must be
run once (it needs ADMIN_PASSWORD the first time) before serving requests.
"""
import csv
import hmac
import io
import math
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import wraps

from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SHOP_DB", os.path.join(BASE, "shop.db"))
DEBUG = os.environ.get("FLASK_DEBUG") == "1"

GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
WEAK_PASSWORDS = {"admin123", "password", "password1", "12345678", "admin1234", "changeme"}


def require_env(name):
    value = (os.environ.get(name) or "").strip()
    if not value:
        raise RuntimeError(f"{name} must be set in the environment (see README.md).")
    return value


# Fail fast on missing configuration instead of falling back to unsafe defaults.
SECRET_KEY = require_env("SECRET_KEY")
if len(SECRET_KEY) < 16:
    raise RuntimeError("SECRET_KEY must be at least 16 characters.")
SHOP_GSTIN = require_env("SHOP_GSTIN").upper()
if not GSTIN_RE.match(SHOP_GSTIN):
    raise RuntimeError("SHOP_GSTIN is not a valid 15-character GSTIN.")
SHOP_NAME = os.environ.get("SHOP_NAME", "Auto Spares Shop")
PAYMENT_MODE = os.environ.get("PAYMENT_MODE", "disabled")  # 'simulated' for dev/demo only
RESERVATION_MINUTES = int(os.environ.get("RESERVATION_MINUTES", "30"))
MAX_PENDING_ORDERS = int(os.environ.get("MAX_PENDING_ORDERS", "3"))

app = Flask(__name__)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0" if DEBUG else "1") != "0",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=int(os.environ.get("SESSION_HOURS", "8"))),
    MAX_CONTENT_LENGTH=1024 * 1024,
)
if os.environ.get("TRUST_PROXY") == "1":  # only behind exactly one reverse proxy
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# ------------------------------------------------------------------ schema
SCHEMA_VERSION = 2


def parts_ddl(name="parts"):
    return f"""CREATE TABLE {name}(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL, category TEXT, brand TEXT, hsn TEXT,
  price_paise INTEGER NOT NULL CHECK(price_paise >= 0),
  cost_paise INTEGER NOT NULL DEFAULT 0 CHECK(cost_paise >= 0),
  gst_rate REAL NOT NULL DEFAULT 18,
  stock INTEGER NOT NULL DEFAULT 0 CHECK(stock >= 0),
  reserved INTEGER NOT NULL DEFAULT 0,
  min_stock INTEGER NOT NULL DEFAULT 5,
  supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
  active INTEGER NOT NULL DEFAULT 1,
  image TEXT)"""


def orders_ddl(name="orders"):
    return f"""CREATE TABLE {name}(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | paid | cancelled | expired
  subtotal_paise INTEGER NOT NULL, tax_paise INTEGER NOT NULL, total_paise INTEGER NOT NULL,
  customer_gstin TEXT,
  created_at TEXT NOT NULL, expires_at TEXT, paid_at TEXT, payment_method TEXT, payment_ref TEXT)"""


def order_items_ddl(name="order_items"):
    return f"""CREATE TABLE {name}(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  part_id INTEGER NOT NULL REFERENCES parts(id),
  sku TEXT, name TEXT, hsn TEXT, qty INTEGER NOT NULL,
  unit_price_paise INTEGER NOT NULL, cost_paise INTEGER NOT NULL DEFAULT 0,
  gst_rate REAL NOT NULL)"""


FRESH_SCHEMA = [
    """CREATE TABLE users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, phone TEXT, gstin TEXT,
  password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'customer',
  created_at TEXT NOT NULL)""",
    """CREATE TABLE suppliers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, contact TEXT, phone TEXT, email TEXT, address TEXT)""",
    parts_ddl(),
    """CREATE TABLE compat(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  make TEXT NOT NULL, model TEXT NOT NULL, year_from INTEGER, year_to INTEGER)""",
    """CREATE TABLE cart_items(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  qty INTEGER NOT NULL CHECK(qty > 0), PRIMARY KEY(user_id, part_id))""",
    orders_ddl(),
    order_items_ddl(),
]
INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_orders_pending ON orders(status, expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_items_order ON order_items(order_id)",
    "CREATE INDEX IF NOT EXISTS idx_compat_part ON compat(part_id)",
    "CREATE INDEX IF NOT EXISTS idx_compat_vehicle ON compat(make, model)",
    "CREATE INDEX IF NOT EXISTS idx_parts_active ON parts(active, name)",
]


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, timeout=10, isolation_level=None)  # explicit transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def user_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def table_exists(conn, name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def migrate_v0_to_v1(conn):
    """Prototype DB (float rupees, no expiry) -> integer paise, expiry, HSN, customer GSTIN."""
    exp = (datetime.now() + timedelta(minutes=RESERVATION_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE users ADD COLUMN gstin TEXT")
        conn.execute(parts_ddl("parts_new"))
        conn.execute(
            "INSERT INTO parts_new(id,sku,name,category,brand,hsn,price_paise,cost_paise,gst_rate,stock,reserved,"
            "min_stock,supplier_id,active) SELECT id,sku,name,category,brand,NULL,CAST(ROUND(price*100) AS INTEGER),"
            "CAST(ROUND(cost*100) AS INTEGER),gst_rate,stock,reserved,min_stock,supplier_id,active FROM parts")
        conn.execute("DROP TABLE parts")
        conn.execute("ALTER TABLE parts_new RENAME TO parts")
        conn.execute(orders_ddl("orders_new"))
        conn.execute(
            "INSERT INTO orders_new(id,user_id,status,subtotal_paise,tax_paise,total_paise,customer_gstin,created_at,"
            "expires_at,paid_at,payment_method,payment_ref) SELECT id,user_id,status,CAST(ROUND(subtotal*100) AS INTEGER),"
            "CAST(ROUND(tax*100) AS INTEGER),CAST(ROUND(total*100) AS INTEGER),NULL,created_at,"
            "CASE WHEN status='pending' THEN ? END,paid_at,payment_method,payment_ref FROM orders", (exp,))
        conn.execute("DROP TABLE orders")
        conn.execute("ALTER TABLE orders_new RENAME TO orders")
        conn.execute(order_items_ddl("order_items_new"))
        conn.execute(
            "INSERT INTO order_items_new(id,order_id,part_id,sku,name,hsn,qty,unit_price_paise,cost_paise,gst_rate) "
            "SELECT id,order_id,part_id,sku,name,NULL,qty,CAST(ROUND(unit_price*100) AS INTEGER),"
            "CAST(ROUND(cost*100) AS INTEGER),gst_rate FROM order_items")
        conn.execute("DROP TABLE order_items")
        conn.execute("ALTER TABLE order_items_new RENAME TO order_items")
        for stmt in INDEXES:
            conn.execute(stmt)
        conn.execute("PRAGMA user_version=1")
        bad = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"Migration left {len(bad)} foreign key violations.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def migrate_v1_to_v2(conn):
    """Optional product image (URL or /static/img path) on parts."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not any(r[1] == "image" for r in conn.execute("PRAGMA table_info(parts)")):
            conn.execute("ALTER TABLE parts ADD COLUMN image TEXT")
        conn.execute("PRAGMA user_version=2")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


# Ordered list of (target_version, function). Add new migrations at the end.
MIGRATIONS = [(1, migrate_v0_to_v1), (2, migrate_v1_to_v2)]


def migrate(conn):
    ver = user_version(conn)
    if ver == 0 and not table_exists(conn, "users"):
        conn.execute("BEGIN IMMEDIATE")
        for stmt in FRESH_SCHEMA + INDEXES:
            conn.execute(stmt)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.execute("COMMIT")
        return
    for target, fn in MIGRATIONS:
        if ver < target:
            fn(conn)
            ver = target
    if ver > SCHEMA_VERSION:
        raise RuntimeError("Database is newer than this application version.")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db(seed_demo=False):
    """Create/upgrade the schema and make sure an admin exists. Run explicitly, never at import."""
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        migrate(conn)
        if not conn.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
            pw = os.environ.get("ADMIN_PASSWORD") or ""
            if len(pw) < 8 or pw.lower() in WEAK_PASSWORDS:
                raise RuntimeError("Set ADMIN_PASSWORD (8+ characters, not a common password) to create the admin.")
            conn.execute(
                "INSERT INTO users(name,email,phone,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                ("Shop Owner", os.environ.get("ADMIN_EMAIL", "admin@shop.local").lower(), "",
                 generate_password_hash(pw), "admin", now()))
        if seed_demo and not conn.execute("SELECT 1 FROM parts").fetchone():
            seed(conn)
    finally:
        conn.close()


def seed(conn):
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)",
                 ("Bharat Auto Distributors", "R. Kumar", "9876543210", "sales@bharatauto.example", "Chennai"))
    conn.execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)",
                 ("Sri Motors Wholesale", "S. Iyer", "9123456780", "orders@srimotors.example", "Coimbatore"))
    parts = [
        ("BRK-001", "Front Brake Pads", "Brakes", "Bosch", "87083000", 1450, 1000, 28, 25, 5, 1,
         [("Maruti", "Swift", 2012, 2022), ("Maruti", "Baleno", 2015, 2022)]),
        ("OIL-001", "Engine Oil Filter", "Filters", "Mann", "84212300", 320, 210, 18, 60, 15, 1,
         [("Maruti", "Swift", 2010, 2022), ("Hyundai", "i20", 2012, 2020)]),
        ("AIR-001", "Air Filter", "Filters", "Purolator", "84213100", 450, 300, 18, 40, 10, 2,
         [("Hyundai", "i20", 2012, 2020), ("Hyundai", "Creta", 2015, 2022)]),
        ("SPK-001", "Spark Plug (set of 4)", "Ignition", "NGK", "85111000", 780, 520, 18, 3, 5, 2,
         [("Honda", "City", 2010, 2020), ("Maruti", "Swift", 2008, 2018)]),
        ("BAT-001", "12V 35Ah Battery", "Electrical", "Exide", "85071000", 4200, 3300, 28, 12, 4, 2,
         [("Maruti", "Alto", 2010, 2023), ("Maruti", "Swift", 2010, 2022)]),
        ("CLU-001", "Clutch Plate", "Transmission", "Valeo", "87089300", 2650, 1900, 28, 8, 3, 1,
         [("Honda", "City", 2012, 2020)]),
        ("WIP-001", "Wiper Blade 20in", "Body", "Bosch", "85129000", 380, 240, 18, 30, 8, 1,
         [("Hyundai", "Creta", 2015, 2022), ("Honda", "City", 2014, 2022)]),
    ]
    for sku, name, cat, brand, hsn, price, cost, gst, stock, mn, sup, comp in parts:
        cur = conn.execute(
            "INSERT INTO parts(sku,name,category,brand,hsn,price_paise,cost_paise,gst_rate,stock,min_stock,supplier_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (sku, name, cat, brand, hsn, price * 100, cost * 100, gst, stock, mn, sup))
        for mk, md, y1, y2 in comp:
            conn.execute("INSERT INTO compat(part_id,make,model,year_from,year_to) VALUES(?,?,?,?,?)",
                         (cur.lastrowid, mk, md, y1, y2))
    conn.execute("COMMIT")


# ------------------------------------------------------------------ helpers
class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


@app.errorhandler(ApiError)
def handle_api_error(e):
    return jsonify(error=e.msg), e.code


@app.errorhandler(413)
def too_big(_):
    return jsonify(error="Request too large."), 413


@app.errorhandler(404)
def not_found(_):
    return jsonify(error="Not found."), 404


@app.errorhandler(405)
def bad_method(_):
    return jsonify(error="Method not allowed."), 405


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


@contextmanager
def tx():
    """Write transaction. Raise ApiError inside to roll back and report."""
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def body():
    d = request.get_json(silent=True)
    if d is None:
        return {}
    if not isinstance(d, dict):
        raise ApiError("JSON object expected.")
    return d


def jstr(d, key, maxlen=200, required=False):
    v = d.get(key)
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ApiError(f"'{key}' must be text.")
    v = v.strip()
    if len(v) > maxlen:
        raise ApiError(f"'{key}' is too long (max {maxlen}).")
    if required and not v:
        raise ApiError(f"'{key}' is required.")
    return v


def jint(v, name, lo=0, hi=10**9):
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        raise ApiError(f"'{name}' must be a whole number.")
    try:
        n = int(v)
    except ValueError:
        raise ApiError(f"'{name}' must be a whole number.")
    if not lo <= n <= hi:
        raise ApiError(f"'{name}' must be between {lo} and {hi}.")
    return n


def jnum(v, name, lo=0.0, hi=10**9):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ApiError(f"'{name}' must be a number.")
    try:
        n = float(v)
    except ValueError:
        raise ApiError(f"'{name}' must be a number.")
    if not math.isfinite(n) or not lo <= n <= hi:
        raise ApiError(f"'{name}' must be a finite number between {lo} and {hi}.")
    return n


def to_paise(v, name):
    n = jnum(v, name)
    try:
        return int((Decimal(str(n)) * 100).quantize(Decimal(1), ROUND_HALF_UP))
    except InvalidOperation:
        raise ApiError(f"'{name}' must be a number.")


def rupees(paise):
    return round((paise or 0) / 100, 2)


def tax_of(line_paise, rate):
    return int((Decimal(line_paise) * Decimal(str(rate)) / 100).quantize(Decimal(1), ROUND_HALF_UP))


def like_pattern(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def parse_date(s, name):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ApiError(f"'{name}' must be a date like 2026-01-31.")


# --------------------------------------------------------------------- auth
def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    return db().execute("SELECT id,name,email,phone,gstin,role FROM users WHERE id=?", (uid,)).fetchone()


def login_required(admin=False):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                raise ApiError("Please log in.", 401)
            if admin and u["role"] != "admin":
                raise ApiError("Admin access required.", 403)
            g.user = u
            return fn(*a, **kw)
        return wrapper
    return deco


_schema_ok = False


@app.before_request
def guard():
    global _schema_ok
    if not request.path.startswith("/api/"):
        return None
    if not _schema_ok:
        try:
            conn = db()
            _schema_ok = user_version(conn) == SCHEMA_VERSION and table_exists(conn, "users")
        except sqlite3.Error:
            _schema_ok = False
        if not _schema_ok:
            raise ApiError("Database not initialised. Run: python app.py init-db", 503)
    if request.method in ("POST", "PUT", "DELETE"):
        token = session.get("csrf") or ""
        sent = request.headers.get("X-CSRF-Token", "")
        if not token or not hmac.compare_digest(token.encode("utf-8"), sent.encode("utf-8", "replace")):
            raise ApiError("Invalid or missing CSRF token. Reload the page.", 403)
    expire_pending()
    return None


# Simple in-memory throttle: bounded size, cleared on success. Use a shared store for multi-worker setups.
_attempts = {}
WINDOW, MAX_KEYS = 300, 10000


def throttled(key, limit):
    t = time.time()
    if len(_attempts) > MAX_KEYS:
        for k in [k for k, v in _attempts.items() if t - v[1] > WINDOW]:
            _attempts.pop(k, None)
        if len(_attempts) > MAX_KEYS:
            _attempts.clear()
    c = _attempts.get(key)
    if c and t - c[1] > WINDOW:
        _attempts.pop(key, None)
        c = None
    return bool(c and c[0] >= limit)


def note_attempt(key):
    t = time.time()
    c = _attempts.get(key)
    if not c or t - c[1] > WINDOW:
        _attempts[key] = [1, t]
    else:
        c[0] += 1


@app.route("/")
def index():
    return render_template("index.html", shop=SHOP_NAME)


@app.get("/api/me")
def me():
    session.permanent = True
    session.setdefault("csrf", secrets.token_hex(16))
    u = current_user()
    return jsonify(user=dict(u) if u else None, csrf=session["csrf"], shop=SHOP_NAME)


def start_session(uid):
    csrf = session.get("csrf") or secrets.token_hex(16)
    session.clear()
    session.permanent = True
    session["csrf"] = csrf
    session["uid"] = uid


@app.post("/api/register")
def register():
    ip_key = ("register", request.remote_addr)
    if throttled(ip_key, 10):
        raise ApiError("Too many sign-up attempts. Try again later.", 429)
    note_attempt(ip_key)
    d = body()
    name, email = jstr(d, "name", 100, True), jstr(d, "email", 254, True).lower()
    phone, gstin = jstr(d, "phone", 20), jstr(d, "gstin", 15).upper()
    pw = d.get("password")
    if not isinstance(pw, str) or not (8 <= len(pw) <= 128):
        raise ApiError("Password must be 8-128 characters.")
    if not EMAIL_RE.match(email):
        raise ApiError("Enter a valid email address.")
    if gstin and not GSTIN_RE.match(gstin):
        raise ApiError("Enter a valid 15-character GSTIN, or leave it blank.")
    try:
        with tx() as conn:
            cur = conn.execute(
                "INSERT INTO users(name,email,phone,gstin,password_hash,role,created_at) VALUES(?,?,?,?,?,'customer',?)",
                (name, email, phone, gstin or None, generate_password_hash(pw), now()))
    except sqlite3.IntegrityError:
        raise ApiError("That email is already registered.", 409)
    start_session(cur.lastrowid)
    return jsonify(ok=True)


@app.post("/api/login")
def login():
    d = body()
    email, pw = jstr(d, "email", 254).lower(), d.get("password")
    key = ("login", request.remote_addr, email)
    if throttled(key, 5):
        raise ApiError("Too many failed attempts. Try again in 5 minutes.", 429)
    u = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not isinstance(pw, str) or not u or not check_password_hash(u["password_hash"], pw):
        note_attempt(key)
        raise ApiError("Invalid email or password.", 401)
    _attempts.pop(key, None)
    start_session(u["id"])
    return jsonify(ok=True, role=u["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


# ---------------------------------------------------------------- reservations
def release_stock(conn, oid):
    for i in conn.execute("SELECT part_id, qty FROM order_items WHERE order_id=?", (oid,)).fetchall():
        conn.execute("UPDATE parts SET reserved=MAX(reserved-?,0) WHERE id=?", (i["qty"], i["part_id"]))


def expire_pending():
    """Release stock held by pending orders past their expiry. Runs on every API request."""
    conn = db()
    due = conn.execute("SELECT 1 FROM orders WHERE status='pending' AND expires_at IS NOT NULL AND expires_at < ? LIMIT 1",
                       (now(),)).fetchone()
    if not due:
        return
    with tx() as c:
        for o in c.execute("SELECT id FROM orders WHERE status='pending' AND expires_at IS NOT NULL AND expires_at < ?",
                           (now(),)).fetchall():
            release_stock(c, o["id"])
            c.execute("UPDATE orders SET status='expired' WHERE id=?", (o["id"],))


# --------------------------------------------------------------------- parts
def is_admin():
    u = current_user()
    return bool(u and u["role"] == "admin")


def compat_map(conn, ids):
    out = {i: [] for i in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        for c in conn.execute(f"SELECT part_id,make,model,year_from,year_to FROM compat WHERE part_id IN ({marks})", ids):
            out[c["part_id"]].append({k: c[k] for k in ("make", "model", "year_from", "year_to")})
    return out


IMAGE_RULES = (("battery", "battery"), ("wiper", "wiper"), ("clutch", "clutch"), ("spark", "sparkplug"),
               ("air filter", "airfilter"), ("filter", "oilfilter"), ("brake", "brake"))


def default_image(name, category):
    text = f"{name} {category or ''}".lower()
    for word, img in IMAGE_RULES:
        if word in text:
            return f"/static/img/{img}.svg"
    return "/static/img/part.svg"


def read_image(v):
    """Empty, an https URL, or one of our own /static/img/ files. Nothing else is stored."""
    v = (v or "").strip() if isinstance(v, str) or v is None else None
    if v is None:
        raise ApiError("Image must be text.")
    if not v:
        return None
    if len(v) > 500 or any(ch.isspace() or ord(ch) < 32 for ch in v):
        raise ApiError("Image URL is too long or has spaces.")
    if not (v.startswith("https://") or re.fullmatch(r"/static/img/[\w.-]+\.(svg|png|jpg|jpeg|webp)", v)):
        raise ApiError("Image must be an https:// link or a /static/img/ file.")
    return v


def part_out(r, comp, admin):
    d = {"id": r["id"], "image": r["image"] or default_image(r["name"], r["category"]), "custom_image": r["image"] or "", "sku": r["sku"], "name": r["name"], "category": r["category"], "brand": r["brand"],
         "hsn": r["hsn"], "price": rupees(r["price_paise"]), "gst_rate": r["gst_rate"],
         "available": max(r["stock"] - r["reserved"], 0), "compat": comp}
    if admin:
        d.update(cost=rupees(r["cost_paise"]), stock=r["stock"], reserved=r["reserved"],
                 min_stock=r["min_stock"], supplier_id=r["supplier_id"])
    return d


@app.get("/api/parts")
def list_parts():
    q = (request.args.get("q") or "").strip()[:100]
    cat = request.args.get("category")
    make, model = request.args.get("make"), request.args.get("model")
    year = request.args.get("year", type=int)
    limit = min(max(request.args.get("limit", 200, type=int), 1), 500)
    offset = max(request.args.get("offset", 0, type=int), 0)
    sql, args = "SELECT * FROM parts p WHERE active=1", []
    if q:
        sql += " AND (name LIKE ? ESCAPE '\\' OR sku LIKE ? ESCAPE '\\' OR brand LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
        args += [like_pattern(q)] * 4
    if cat:
        sql += " AND category=?"
        args.append(cat)
    if make:
        sql += " AND EXISTS(SELECT 1 FROM compat c WHERE c.part_id=p.id AND c.make=?"
        args.append(make)
        if model:
            sql += " AND c.model=?"
            args.append(model)
        if year:
            sql += " AND (c.year_from IS NULL OR c.year_from<=?) AND (c.year_to IS NULL OR c.year_to>=?)"
            args += [year, year]
        sql += ")"
    sql += " ORDER BY name LIMIT ? OFFSET ?"
    conn = db()
    rows = conn.execute(sql, args + [limit, offset]).fetchall()
    comp = compat_map(conn, [r["id"] for r in rows])
    admin = is_admin()
    return jsonify([part_out(r, comp[r["id"]], admin) for r in rows])


@app.get("/api/vehicles")
def vehicles():
    rows = db().execute("SELECT DISTINCT make,model FROM compat ORDER BY make,model").fetchall()
    cats = [r[0] for r in db().execute(
        "SELECT DISTINCT category FROM parts WHERE active=1 AND category IS NOT NULL AND category<>'' ORDER BY 1")]
    return jsonify(vehicles=[dict(r) for r in rows], categories=cats)


def read_part_form(d):
    sup = d.get("supplier_id")
    p = dict(sku=jstr(d, "sku", 50, True), name=jstr(d, "name", 200, True), category=jstr(d, "category", 100),
             brand=jstr(d, "brand", 100), hsn=jstr(d, "hsn", 8),
             price_paise=to_paise(d.get("price"), "price"), cost_paise=to_paise(d.get("cost") or 0, "cost"),
             gst_rate=jnum(d.get("gst_rate", 18), "gst_rate", 0, 100),
             stock=jint(d.get("stock") or 0, "stock"), min_stock=jint(d.get("min_stock") or 5, "min_stock"),
             supplier_id=jint(sup, "supplier_id", 1) if sup not in (None, "") else None,
             image=read_image(d.get("image")))
    if p["hsn"] and not re.fullmatch(r"\d{4,8}", p["hsn"]):
        raise ApiError("HSN must be 4-8 digits.")
    return p


def read_compat(items):
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > 100:
        raise ApiError("Compatibility must be a list of up to 100 vehicles.")
    out = []
    for c in items:
        if not isinstance(c, dict):
            raise ApiError("Each compatibility entry must be an object.")
        make, model = jstr(c, "make", 50), jstr(c, "model", 50)
        if not make or not model:
            continue
        y1 = jint(c["year_from"], "year_from", 1900, 2200) if c.get("year_from") not in (None, "") else None
        y2 = jint(c["year_to"], "year_to", 1900, 2200) if c.get("year_to") not in (None, "") else None
        if y1 and y2 and y1 > y2:
            raise ApiError("year_from cannot be after year_to.")
        out.append((make, model, y1, y2))
    return out


def save_compat(conn, pid, items):
    conn.execute("DELETE FROM compat WHERE part_id=?", (pid,))
    for make, model, y1, y2 in items:
        conn.execute("INSERT INTO compat(part_id,make,model,year_from,year_to) VALUES(?,?,?,?,?)",
                     (pid, make, model, y1, y2))


PART_COLS = ("sku", "name", "category", "brand", "hsn", "price_paise", "cost_paise", "gst_rate", "stock",
             "min_stock", "supplier_id", "image")


@app.post("/api/admin/parts")
@login_required(admin=True)
def create_part():
    d = body()
    p, comp = read_part_form(d), read_compat(d.get("compat"))
    try:
        with tx() as conn:
            cur = conn.execute(f"INSERT INTO parts({','.join(PART_COLS)}) VALUES({','.join(':' + c for c in PART_COLS)})", p)
            save_compat(conn, cur.lastrowid, comp)
    except sqlite3.IntegrityError as e:
        raise ApiError("SKU already exists." if "sku" in str(e).lower() else "Invalid supplier or value.", 409)
    return jsonify(id=cur.lastrowid)


@app.put("/api/admin/parts/<int:pid>")
@login_required(admin=True)
def update_part(pid):
    d = body()
    p, comp = read_part_form(d), read_compat(d.get("compat"))
    try:
        with tx() as conn:
            old = conn.execute("SELECT reserved FROM parts WHERE id=? AND active=1", (pid,)).fetchone()
            if not old:
                raise ApiError("Part not found.", 404)
            if p["stock"] < old["reserved"]:
                raise ApiError(f"Stock cannot be below {old['reserved']} (reserved by pending orders).")
            conn.execute("UPDATE parts SET " + ",".join(f"{c}=:{c}" for c in PART_COLS) + " WHERE id=:id", {**p, "id": pid})
            save_compat(conn, pid, comp)
    except sqlite3.IntegrityError as e:
        raise ApiError("SKU already exists." if "sku" in str(e).lower() else "Invalid supplier or value.", 409)
    return jsonify(ok=True)


@app.delete("/api/admin/parts/<int:pid>")
@login_required(admin=True)
def delete_part(pid):
    with tx() as conn:  # soft delete keeps order history intact
        if not conn.execute("UPDATE parts SET active=0 WHERE id=? AND active=1", (pid,)).rowcount:
            raise ApiError("Part not found.", 404)
        conn.execute("DELETE FROM cart_items WHERE part_id=?", (pid,))
    return jsonify(ok=True)


@app.post("/api/admin/parts/<int:pid>/restock")
@login_required(admin=True)
def restock(pid):
    qty = jint(body().get("qty"), "qty", 1, 10**6)
    with tx() as conn:
        if not conn.execute("UPDATE parts SET stock=stock+? WHERE id=? AND active=1", (qty, pid)).rowcount:
            raise ApiError("Part not found.", 404)
    return jsonify(ok=True)


# ----------------------------------------------------------------- suppliers
def read_supplier(d):
    email = jstr(d, "email", 254)
    if email and not EMAIL_RE.match(email):
        raise ApiError("Enter a valid supplier email.")
    return (jstr(d, "name", 200, True), jstr(d, "contact", 100), jstr(d, "phone", 20), email, jstr(d, "address", 300))


@app.get("/api/admin/suppliers")
@login_required(admin=True)
def list_suppliers():
    return jsonify([dict(r) for r in db().execute("SELECT * FROM suppliers ORDER BY name")])


@app.post("/api/admin/suppliers")
@login_required(admin=True)
def create_supplier():
    vals = read_supplier(body())
    with tx() as conn:
        cur = conn.execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)", vals)
    return jsonify(id=cur.lastrowid)


@app.put("/api/admin/suppliers/<int:sid>")
@login_required(admin=True)
def update_supplier(sid):
    vals = read_supplier(body())
    with tx() as conn:
        if not conn.execute("UPDATE suppliers SET name=?,contact=?,phone=?,email=?,address=? WHERE id=?",
                            vals + (sid,)).rowcount:
            raise ApiError("Supplier not found.", 404)
    return jsonify(ok=True)


@app.delete("/api/admin/suppliers/<int:sid>")
@login_required(admin=True)
def delete_supplier(sid):
    with tx() as conn:
        if not conn.execute("DELETE FROM suppliers WHERE id=?", (sid,)).rowcount:
            raise ApiError("Supplier not found.", 404)
    return jsonify(ok=True)


@app.get("/api/admin/reorder")
@login_required(admin=True)
def reorder_list():
    rows = db().execute(
        "SELECT p.*, s.name AS supplier_name FROM parts p LEFT JOIN suppliers s ON s.id=p.supplier_id "
        "WHERE p.active=1 AND (p.stock - p.reserved) <= p.min_stock ORDER BY s.name, p.name").fetchall()
    groups = {}
    for r in rows:
        avail = r["stock"] - r["reserved"]
        groups.setdefault(r["supplier_name"] or "No supplier assigned", []).append({
            "sku": r["sku"], "name": r["name"], "available": avail, "min_stock": r["min_stock"],
            "suggested_qty": max(r["min_stock"] * 2 - avail, 1)})
    return jsonify(groups)


# ---------------------------------------------------------------------- cart
def cart_rows(conn, uid):
    return conn.execute(
        "SELECT c.qty, p.id, p.sku, p.name, p.hsn, p.price_paise, p.cost_paise, p.gst_rate, p.stock, p.reserved, p.image, p.category "
        "FROM cart_items c JOIN parts p ON p.id=c.part_id WHERE c.user_id=? AND p.active=1 ORDER BY p.name",
        (uid,)).fetchall()


@app.get("/api/cart")
@login_required()
def get_cart():
    items, sub, tax = [], 0, 0
    for r in cart_rows(db(), g.user["id"]):
        line = r["price_paise"] * r["qty"]
        sub, tax = sub + line, tax + tax_of(line, r["gst_rate"])
        items.append(dict(part_id=r["id"], sku=r["sku"], name=r["name"], image=r["image"] or default_image(r["name"], r["category"]), price=rupees(r["price_paise"]), qty=r["qty"],
                          gst_rate=r["gst_rate"], line=rupees(line), available=max(r["stock"] - r["reserved"], 0)))
    return jsonify(items=items, subtotal=rupees(sub), tax=rupees(tax), total=rupees(sub + tax))


@app.post("/api/cart")
@login_required()
def set_cart():
    """Set the quantity of a part in the cart (0 removes it)."""
    d = body()
    pid, qty = jint(d.get("part_id"), "part_id", 1), jint(d.get("qty"), "qty", 0, 10000)
    with tx() as conn:
        p = conn.execute("SELECT * FROM parts WHERE id=? AND active=1", (pid,)).fetchone()
        if not p:
            raise ApiError("Part not found.", 404)
        if qty == 0:
            conn.execute("DELETE FROM cart_items WHERE user_id=? AND part_id=?", (g.user["id"], pid))
        else:
            avail = p["stock"] - p["reserved"]
            if qty > avail:
                raise ApiError(f"Only {max(avail, 0)} in stock for {p['name']}.", 409)
            conn.execute("INSERT INTO cart_items(user_id,part_id,qty) VALUES(?,?,?) "
                         "ON CONFLICT(user_id,part_id) DO UPDATE SET qty=excluded.qty", (g.user["id"], pid, qty))
    return jsonify(ok=True)


# -------------------------------------------------------------------- orders
@app.post("/api/orders")
@login_required()
def place_order():
    """Place an order from the cart; reserves stock until it is paid, cancelled or expires."""
    expires = (datetime.now() + timedelta(minutes=RESERVATION_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    with tx() as conn:
        open_orders = conn.execute("SELECT COUNT(*) FROM orders WHERE user_id=? AND status='pending'",
                                   (g.user["id"],)).fetchone()[0]
        if open_orders >= MAX_PENDING_ORDERS:
            raise ApiError(f"You already have {open_orders} unpaid orders. Pay or cancel one first.", 409)
        rows = cart_rows(conn, g.user["id"])
        if not rows:
            raise ApiError("Your cart is empty.")
        for r in rows:
            if r["qty"] > r["stock"] - r["reserved"]:
                raise ApiError(f"Only {max(r['stock'] - r['reserved'], 0)} available for {r['name']}.", 409)
        sub = sum(r["price_paise"] * r["qty"] for r in rows)
        tax = sum(tax_of(r["price_paise"] * r["qty"], r["gst_rate"]) for r in rows)
        gstin = conn.execute("SELECT gstin FROM users WHERE id=?", (g.user["id"],)).fetchone()[0]
        oid = conn.execute(
            "INSERT INTO orders(user_id,subtotal_paise,tax_paise,total_paise,customer_gstin,created_at,expires_at) "
            "VALUES(?,?,?,?,?,?,?)", (g.user["id"], sub, tax, sub + tax, gstin, now(), expires)).lastrowid
        for r in rows:
            conn.execute(
                "INSERT INTO order_items(order_id,part_id,sku,name,hsn,qty,unit_price_paise,cost_paise,gst_rate) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (oid, r["id"], r["sku"], r["name"], r["hsn"], r["qty"], r["price_paise"], r["cost_paise"], r["gst_rate"]))
            conn.execute("UPDATE parts SET reserved=reserved+? WHERE id=?", (r["qty"], r["id"]))
        conn.execute("DELETE FROM cart_items WHERE user_id=?", (g.user["id"],))
    return jsonify(id=oid, expires_at=expires)


def items_map(conn, oids):
    out = {i: [] for i in oids}
    if oids:
        marks = ",".join("?" * len(oids))
        for i in conn.execute(f"SELECT * FROM order_items WHERE order_id IN ({marks}) ORDER BY id", oids):
            out[i["order_id"]].append(i)
    return out


def order_out(o, items, admin=False):
    d = {"id": o["id"], "status": o["status"], "subtotal": rupees(o["subtotal_paise"]), "tax": rupees(o["tax_paise"]),
         "total": rupees(o["total_paise"]), "created_at": o["created_at"], "expires_at": o["expires_at"],
         "paid_at": o["paid_at"], "payment_method": o["payment_method"], "payment_ref": o["payment_ref"],
         "items": [{"sku": i["sku"], "name": i["name"], "qty": i["qty"], "unit_price": rupees(i["unit_price_paise"]),
                    "gst_rate": i["gst_rate"], "hsn": i["hsn"]} for i in items]}
    if "customer" in o.keys():
        d["customer"] = o["customer"]
    return d


@app.get("/api/orders")
@login_required()
def my_orders():
    conn = db()
    if g.user["role"] == "admin":
        rows = conn.execute("SELECT o.*, u.name AS customer FROM orders o JOIN users u ON u.id=o.user_id "
                            "ORDER BY o.id DESC LIMIT 500").fetchall()
    else:
        rows = conn.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 200", (g.user["id"],)).fetchall()
    im = items_map(conn, [r["id"] for r in rows])
    return jsonify([order_out(o, im[o["id"]]) for o in rows])


def get_order(conn, oid):
    o = conn.execute("SELECT o.*, u.name AS customer, u.email FROM orders o "
                     "JOIN users u ON u.id=o.user_id WHERE o.id=?", (oid,)).fetchone()
    if not o or (g.user["role"] != "admin" and o["user_id"] != g.user["id"]):
        raise ApiError("Order not found.", 404)
    return o


@app.post("/api/orders/<int:oid>/pay")
@login_required()
def pay(oid):
    """Payment. Online methods need a real gateway; until one is wired in they are only
    available when PAYMENT_MODE=simulated (dev/demo). Admin can record cash at the counter."""
    method = jstr(body(), "method", 10)
    if method not in ("card", "upi", "cash"):
        raise ApiError("Choose a payment method: card, upi or cash.")
    if method == "cash":
        if g.user["role"] != "admin":
            raise ApiError("Cash is accepted at the counter only.", 403)
    elif PAYMENT_MODE != "simulated":
        raise ApiError("Online payments are not enabled on this server.", 503)
    with tx() as conn:
        o = get_order(conn, oid)
        if o["status"] != "pending":
            raise ApiError(f"Order is already {o['status']}.", 409)
        for i in conn.execute("SELECT part_id, qty FROM order_items WHERE order_id=?", (oid,)).fetchall():
            conn.execute("UPDATE parts SET stock=stock-?, reserved=MAX(reserved-?,0) WHERE id=?",
                         (i["qty"], i["qty"], i["part_id"]))
        ref = ("SIM-" if method != "cash" else "CASH-") + secrets.token_hex(4).upper()
        conn.execute("UPDATE orders SET status='paid', paid_at=?, payment_method=?, payment_ref=? WHERE id=?",
                     (now(), method, ref, oid))
    return jsonify(ok=True)


@app.post("/api/orders/<int:oid>/cancel")
@login_required()
def cancel(oid):
    with tx() as conn:
        o = get_order(conn, oid)
        if o["status"] != "pending":
            raise ApiError("Only pending orders can be cancelled.", 409)
        release_stock(conn, oid)
        conn.execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
    return jsonify(ok=True)


@app.get("/api/orders/<int:oid>/bill")
@login_required()
def bill(oid):
    conn = db()
    o = get_order(conn, oid)
    if o["status"] != "paid":
        raise ApiError("Bill is available after payment.", 409)
    cust = (o["customer_gstin"] or "").upper()
    inter_state = bool(cust) and cust[:2] != SHOP_GSTIN[:2]
    items, tot = [], {"cgst": 0, "sgst": 0, "igst": 0}
    for i in items_map(conn, [oid])[oid]:
        line = i["unit_price_paise"] * i["qty"]
        t = tax_of(line, i["gst_rate"])
        cgst, sgst, igst = (0, 0, t) if inter_state else (t // 2, t - t // 2, 0)
        tot["cgst"] += cgst
        tot["sgst"] += sgst
        tot["igst"] += igst
        items.append({"sku": i["sku"], "name": i["name"], "hsn": i["hsn"], "qty": i["qty"],
                      "unit_price": rupees(i["unit_price_paise"]), "gst_rate": i["gst_rate"], "line": rupees(line),
                      "tax": rupees(t), "cgst": rupees(cgst), "sgst": rupees(sgst), "igst": rupees(igst)})
    d = order_out(o, [])
    d.update(items=items, shop=SHOP_NAME, gstin=SHOP_GSTIN, customer=o["customer"], customer_gstin=cust or None,
             invoice_no=f"INV-{oid:06d}", supply="Inter-state (IGST)" if inter_state else "Intra-state (CGST + SGST)",
             cgst=rupees(tot["cgst"]), sgst=rupees(tot["sgst"]), igst=rupees(tot["igst"]))
    return jsonify(d)


# ------------------------------------------------------------------- reports
def date_range():
    start, end = parse_date(request.args.get("from"), "from"), parse_date(request.args.get("to"), "to")
    if start and end and start > end:
        raise ApiError("'from' cannot be after 'to'.")
    return (start or "0000-01-01") + " 00:00:00", (end or "9999-12-31") + " 23:59:59"


@app.get("/api/admin/reports")
@login_required(admin=True)
def reports():
    rng = date_range()
    conn = db()
    tot = conn.execute("SELECT COUNT(*), COALESCE(SUM(subtotal_paise),0), COALESCE(SUM(tax_paise),0), "
                       "COALESCE(SUM(total_paise),0) FROM orders WHERE status='paid' AND paid_at BETWEEN ? AND ?", rng).fetchone()
    profit = conn.execute(
        "SELECT COALESCE(SUM((i.unit_price_paise-i.cost_paise)*i.qty),0) FROM order_items i "
        "JOIN orders o ON o.id=i.order_id WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ?", rng).fetchone()[0]
    top = conn.execute(
        "SELECT i.sku, i.name, SUM(i.qty) AS qty, SUM(i.qty*i.unit_price_paise) AS revenue FROM order_items i "
        "JOIN orders o ON o.id=i.order_id WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ? "
        "GROUP BY i.part_id ORDER BY qty DESC LIMIT 10", rng).fetchall()
    daily = conn.execute(
        "SELECT substr(paid_at,1,10) AS day, COUNT(*) AS orders, SUM(total_paise) AS total FROM orders "
        "WHERE status='paid' AND paid_at BETWEEN ? AND ? GROUP BY day ORDER BY day", rng).fetchall()
    low = conn.execute("SELECT sku,name,stock,reserved,min_stock FROM parts WHERE active=1 "
                       "AND (stock-reserved)<=min_stock ORDER BY stock-reserved").fetchall()
    inv = conn.execute("SELECT COALESCE(SUM(stock*cost_paise),0), COALESCE(SUM(stock*price_paise),0) "
                       "FROM parts WHERE active=1").fetchone()
    return jsonify(orders=tot[0], subtotal=rupees(tot[1]), tax=rupees(tot[2]), revenue=rupees(tot[3]),
                   profit=rupees(profit),
                   top=[{"sku": r["sku"], "name": r["name"], "qty": r["qty"], "revenue": rupees(r["revenue"])} for r in top],
                   daily=[{"day": r["day"], "orders": r["orders"], "total": rupees(r["total"])} for r in daily],
                   low_stock=[dict(r) for r in low], inventory_cost=rupees(inv[0]), inventory_value=rupees(inv[1]))


def csv_safe(v):
    # Neutralise spreadsheet formulas in customer-controlled text (incl. leading tab/CR).
    if isinstance(v, str) and v and v[0] in "=+-@\t\r":
        return "'" + v
    return v


@app.get("/api/admin/reports.csv")
@login_required(admin=True)
def reports_csv():
    rows = db().execute(
        "SELECT o.id, o.paid_at, u.name, o.payment_method, o.subtotal_paise, o.tax_paise, o.total_paise FROM orders o "
        "JOIN users u ON u.id=o.user_id WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ? ORDER BY o.id",
        date_range()).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["order_id", "paid_at", "customer", "method", "subtotal", "tax", "total"])
    for r in rows:
        w.writerow([r[0], r[1], csv_safe(r[2]), r[3], rupees(r[4]), rupees(r[5]), rupees(r[6])])
    return app.response_class(buf.getvalue(), mimetype="text/csv",
                              headers={"Content-Disposition": "attachment; filename=sales.csv"})


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "init-db":
        init_db(seed_demo="--seed" in sys.argv)
        print("Database ready.")
    else:
        app.run(debug=DEBUG, port=int(os.environ.get("PORT", 5000)))
