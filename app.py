"""Auto Spares Shop Management System - Flask + SQLite backend."""
import os
import secrets
import sqlite3
from datetime import datetime
from functools import wraps

from flask import Flask, g, jsonify, request, session, render_template
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SHOP_DB", os.path.join(BASE, "shop.db"))
SHOP_NAME = os.environ.get("SHOP_NAME", "Auto Spares Shop")
SHOP_GSTIN = os.environ.get("SHOP_GSTIN", "29ABCDE1234F1Z5")

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, phone TEXT,
  password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'customer',
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS suppliers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, contact TEXT, phone TEXT, email TEXT, address TEXT);
CREATE TABLE IF NOT EXISTS parts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL, category TEXT, brand TEXT,
  price REAL NOT NULL CHECK(price >= 0), cost REAL NOT NULL DEFAULT 0,
  gst_rate REAL NOT NULL DEFAULT 18,
  stock INTEGER NOT NULL DEFAULT 0 CHECK(stock >= 0),
  reserved INTEGER NOT NULL DEFAULT 0,
  min_stock INTEGER NOT NULL DEFAULT 5,
  supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS compat(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  make TEXT NOT NULL, model TEXT NOT NULL, year_from INTEGER, year_to INTEGER);
CREATE TABLE IF NOT EXISTS cart_items(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  qty INTEGER NOT NULL CHECK(qty > 0), PRIMARY KEY(user_id, part_id));
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | paid | cancelled
  subtotal REAL NOT NULL, tax REAL NOT NULL, total REAL NOT NULL,
  created_at TEXT NOT NULL, paid_at TEXT, payment_method TEXT, payment_ref TEXT);
CREATE TABLE IF NOT EXISTS order_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  part_id INTEGER NOT NULL REFERENCES parts(id),
  sku TEXT, name TEXT, qty INTEGER NOT NULL, unit_price REAL NOT NULL,
  cost REAL NOT NULL DEFAULT 0, gst_rate REAL NOT NULL);
"""


# ---------------------------------------------------------------- database
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        pw = os.environ.get("ADMIN_PASSWORD", "admin123")
        conn.execute(
            "INSERT INTO users(name,email,phone,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
            ("Shop Owner", os.environ.get("ADMIN_EMAIL", "admin@shop.local"), "",
             generate_password_hash(pw), "admin", now()))
        print("Created admin account. Change the default password (set ADMIN_PASSWORD).")
    if not conn.execute("SELECT 1 FROM parts").fetchone():
        seed(conn)
    conn.commit()
    conn.close()


def seed(conn):
    conn.execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)",
                 ("Bharat Auto Distributors", "R. Kumar", "9876543210", "sales@bharatauto.example", "Chennai"))
    conn.execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)",
                 ("Sri Motors Wholesale", "S. Iyer", "9123456780", "orders@srimotors.example", "Coimbatore"))
    parts = [
        ("BRK-001", "Front Brake Pads", "Brakes", "Bosch", 1450, 1000, 28, 25, 5, 1,
         [("Maruti", "Swift", 2012, 2022), ("Maruti", "Baleno", 2015, 2022)]),
        ("OIL-001", "Engine Oil Filter", "Filters", "Mann", 320, 210, 18, 60, 15, 1,
         [("Maruti", "Swift", 2010, 2022), ("Hyundai", "i20", 2012, 2020)]),
        ("AIR-001", "Air Filter", "Filters", "Purolator", 450, 300, 18, 40, 10, 2,
         [("Hyundai", "i20", 2012, 2020), ("Hyundai", "Creta", 2015, 2022)]),
        ("SPK-001", "Spark Plug (set of 4)", "Ignition", "NGK", 780, 520, 18, 3, 5, 2,
         [("Honda", "City", 2010, 2020), ("Maruti", "Swift", 2008, 2018)]),
        ("BAT-001", "12V 35Ah Battery", "Electrical", "Exide", 4200, 3300, 28, 12, 4, 2,
         [("Maruti", "Alto", 2010, 2023), ("Maruti", "Swift", 2010, 2022)]),
        ("CLU-001", "Clutch Plate", "Transmission", "Valeo", 2650, 1900, 28, 8, 3, 1,
         [("Honda", "City", 2012, 2020)]),
        ("WIP-001", "Wiper Blade 20in", "Body", "Bosch", 380, 240, 18, 30, 8, 1,
         [("Hyundai", "Creta", 2015, 2022), ("Honda", "City", 2014, 2022)]),
    ]
    for sku, name, cat, brand, price, cost, gst, stock, mn, sup, comp in parts:
        cur = conn.execute(
            "INSERT INTO parts(sku,name,category,brand,price,cost,gst_rate,stock,min_stock,supplier_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)", (sku, name, cat, brand, price, cost, gst, stock, mn, sup))
        for mk, md, y1, y2 in comp:
            conn.execute("INSERT INTO compat(part_id,make,model,year_from,year_to) VALUES(?,?,?,?,?)",
                         (cur.lastrowid, mk, md, y1, y2))


# -------------------------------------------------------------------- auth
def err(msg, code=400):
    return jsonify(error=msg), code


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    return db().execute("SELECT id,name,email,phone,role FROM users WHERE id=?", (uid,)).fetchone()


def login_required(admin=False):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                return err("Please log in.", 401)
            if admin and u["role"] != "admin":
                return err("Admin access required.", 403)
            g.user = u
            return fn(*a, **kw)
        return wrapper
    return deco


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "DELETE") and request.path.startswith("/api/"):
        token = session.get("csrf")
        if not token or not secrets.compare_digest(token, request.headers.get("X-CSRF-Token", "")):
            return err("Invalid or missing CSRF token. Reload the page.", 403)


_attempts = {}  # (ip,email) -> [count, first_ts]  (simple login rate limit)


def rate_limited(key):
    import time
    c = _attempts.get(key)
    if c and time.time() - c[1] > 300:
        _attempts.pop(key)
        c = None
    return bool(c and c[0] >= 5)


def note_failure(key):
    import time
    c = _attempts.setdefault(key, [0, time.time()])
    c[0] += 1


def body():
    return request.get_json(silent=True) or {}


@app.route("/")
def index():
    return render_template("index.html", shop=SHOP_NAME)


@app.get("/api/me")
def me():
    session.setdefault("csrf", secrets.token_hex(16))
    u = current_user()
    return jsonify(user=dict(u) if u else None, csrf=session["csrf"], shop=SHOP_NAME)


@app.post("/api/register")
def register():
    d = body()
    name, email, pw = (d.get("name") or "").strip(), (d.get("email") or "").strip().lower(), d.get("password") or ""
    if not name or "@" not in email or len(pw) < 6:
        return err("Name, a valid email and a password of 6+ characters are required.")
    try:
        cur = db().execute(
            "INSERT INTO users(name,email,phone,password_hash,role,created_at) VALUES(?,?,?,?,'customer',?)",
            (name, email, (d.get("phone") or "").strip(), generate_password_hash(pw), now()))
        db().commit()
    except sqlite3.IntegrityError:
        return err("That email is already registered.", 409)
    session["uid"] = cur.lastrowid
    return jsonify(ok=True)


@app.post("/api/login")
def login():
    d = body()
    email = (d.get("email") or "").strip().lower()
    key = (request.remote_addr, email)
    if rate_limited(key):
        return err("Too many failed attempts. Try again in 5 minutes.", 429)
    u = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not u or not check_password_hash(u["password_hash"], d.get("password") or ""):
        note_failure(key)
        return err("Invalid email or password.", 401)
    csrf = session.get("csrf")
    session.clear()
    session["csrf"] = csrf or secrets.token_hex(16)
    session["uid"] = u["id"]
    return jsonify(ok=True, role=u["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


# ------------------------------------------------------------------- parts
def part_dict(r, conn):
    d = dict(r)
    d["available"] = max(d["stock"] - d["reserved"], 0)
    d["compat"] = [dict(c) for c in conn.execute(
        "SELECT make,model,year_from,year_to FROM compat WHERE part_id=?", (r["id"],))]
    return d


@app.get("/api/parts")
def list_parts():
    q = (request.args.get("q") or "").strip()
    cat = request.args.get("category")
    make, model, year = request.args.get("make"), request.args.get("model"), request.args.get("year", type=int)
    sql, args = "SELECT * FROM parts p WHERE active=1", []
    if q:
        sql += " AND (name LIKE ? OR sku LIKE ? OR brand LIKE ? OR category LIKE ?)"
        args += [f"%{q}%"] * 4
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
    sql += " ORDER BY name"
    conn = db()
    rows = conn.execute(sql, args).fetchall()
    out = [part_dict(r, conn) for r in rows]
    if not (current_user() or {"role": ""})["role"] == "admin":
        for p in out:
            p.pop("cost", None)
    return jsonify(out)


@app.get("/api/vehicles")
def vehicles():
    rows = db().execute("SELECT DISTINCT make,model FROM compat ORDER BY make,model").fetchall()
    cats = [r[0] for r in db().execute(
        "SELECT DISTINCT category FROM parts WHERE active=1 AND category IS NOT NULL ORDER BY 1")]
    return jsonify(vehicles=[dict(r) for r in rows], categories=cats)


def read_part_form(d):
    try:
        p = dict(sku=(d.get("sku") or "").strip(), name=(d.get("name") or "").strip(),
                 category=(d.get("category") or "").strip(), brand=(d.get("brand") or "").strip(),
                 price=float(d.get("price")), cost=float(d.get("cost") or 0),
                 gst_rate=float(d.get("gst_rate", 18)), stock=int(d.get("stock") or 0),
                 min_stock=int(d.get("min_stock") or 5),
                 supplier_id=int(d["supplier_id"]) if d.get("supplier_id") else None)
    except (TypeError, ValueError):
        return None, "Invalid numeric value."
    if not p["sku"] or not p["name"]:
        return None, "SKU and name are required."
    if min(p["price"], p["cost"], p["stock"], p["min_stock"]) < 0 or not 0 <= p["gst_rate"] <= 100:
        return None, "Values cannot be negative; GST must be 0-100."
    return p, None


def save_compat(conn, pid, items):
    conn.execute("DELETE FROM compat WHERE part_id=?", (pid,))
    for c in items or []:
        if c.get("make") and c.get("model"):
            conn.execute("INSERT INTO compat(part_id,make,model,year_from,year_to) VALUES(?,?,?,?,?)",
                         (pid, c["make"].strip(), c["model"].strip(),
                          int(c["year_from"]) if c.get("year_from") else None,
                          int(c["year_to"]) if c.get("year_to") else None))


@app.post("/api/admin/parts")
@login_required(admin=True)
def create_part():
    d = body()
    p, e = read_part_form(d)
    if e:
        return err(e)
    conn = db()
    try:
        cur = conn.execute(
            "INSERT INTO parts(sku,name,category,brand,price,cost,gst_rate,stock,min_stock,supplier_id) "
            "VALUES(:sku,:name,:category,:brand,:price,:cost,:gst_rate,:stock,:min_stock,:supplier_id)", p)
        save_compat(conn, cur.lastrowid, d.get("compat"))
        conn.commit()
    except (sqlite3.IntegrityError, ValueError):
        conn.rollback()
        return err("SKU already exists or compatibility data is invalid.", 409)
    return jsonify(id=cur.lastrowid)


@app.put("/api/admin/parts/<int:pid>")
@login_required(admin=True)
def update_part(pid):
    d = body()
    p, e = read_part_form(d)
    if e:
        return err(e)
    conn = db()
    old = conn.execute("SELECT reserved FROM parts WHERE id=?", (pid,)).fetchone()
    if not old:
        return err("Part not found.", 404)
    if p["stock"] < old["reserved"]:
        return err(f"Stock cannot be below {old['reserved']} (reserved by pending orders).")
    p["id"] = pid
    try:
        conn.execute("UPDATE parts SET sku=:sku,name=:name,category=:category,brand=:brand,price=:price,"
                     "cost=:cost,gst_rate=:gst_rate,stock=:stock,min_stock=:min_stock,supplier_id=:supplier_id "
                     "WHERE id=:id", p)
        save_compat(conn, pid, d.get("compat"))
        conn.commit()
    except (sqlite3.IntegrityError, ValueError):
        conn.rollback()
        return err("SKU already exists or compatibility data is invalid.", 409)
    return jsonify(ok=True)


@app.delete("/api/admin/parts/<int:pid>")
@login_required(admin=True)
def delete_part(pid):
    conn = db()  # soft delete keeps order history intact
    conn.execute("UPDATE parts SET active=0 WHERE id=?", (pid,))
    conn.execute("DELETE FROM cart_items WHERE part_id=?", (pid,))
    conn.commit()
    return jsonify(ok=True)


@app.post("/api/admin/parts/<int:pid>/restock")
@login_required(admin=True)
def restock(pid):
    qty = body().get("qty")
    if not isinstance(qty, int) or qty <= 0:
        return err("Quantity must be a positive whole number.")
    conn = db()
    if not conn.execute("UPDATE parts SET stock=stock+? WHERE id=?", (qty, pid)).rowcount:
        return err("Part not found.", 404)
    conn.commit()
    return jsonify(ok=True)


# --------------------------------------------------------------- suppliers
@app.get("/api/admin/suppliers")
@login_required(admin=True)
def list_suppliers():
    return jsonify([dict(r) for r in db().execute("SELECT * FROM suppliers ORDER BY name")])


@app.post("/api/admin/suppliers")
@login_required(admin=True)
def create_supplier():
    d = body()
    if not (d.get("name") or "").strip():
        return err("Supplier name is required.")
    cur = db().execute("INSERT INTO suppliers(name,contact,phone,email,address) VALUES(?,?,?,?,?)",
                       (d["name"].strip(), d.get("contact"), d.get("phone"), d.get("email"), d.get("address")))
    db().commit()
    return jsonify(id=cur.lastrowid)


@app.put("/api/admin/suppliers/<int:sid>")
@login_required(admin=True)
def update_supplier(sid):
    d = body()
    if not (d.get("name") or "").strip():
        return err("Supplier name is required.")
    db().execute("UPDATE suppliers SET name=?,contact=?,phone=?,email=?,address=? WHERE id=?",
                 (d["name"].strip(), d.get("contact"), d.get("phone"), d.get("email"), d.get("address"), sid))
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/admin/suppliers/<int:sid>")
@login_required(admin=True)
def delete_supplier(sid):
    db().execute("DELETE FROM suppliers WHERE id=?", (sid,))
    db().commit()
    return jsonify(ok=True)


@app.get("/api/admin/reorder")
@login_required(admin=True)
def reorder_list():
    rows = db().execute(
        "SELECT p.*, s.name AS supplier_name, s.phone AS supplier_phone FROM parts p "
        "LEFT JOIN suppliers s ON s.id=p.supplier_id "
        "WHERE p.active=1 AND (p.stock - p.reserved) <= p.min_stock ORDER BY s.name, p.name").fetchall()
    groups = {}
    for r in rows:
        key = r["supplier_name"] or "No supplier assigned"
        groups.setdefault(key, []).append({
            "sku": r["sku"], "name": r["name"], "available": r["stock"] - r["reserved"],
            "min_stock": r["min_stock"], "suggested_qty": max(r["min_stock"] * 2 - (r["stock"] - r["reserved"]), 1)})
    return jsonify(groups)


# -------------------------------------------------------------------- cart
def cart_rows(uid):
    return db().execute(
        "SELECT c.qty, p.id, p.sku, p.name, p.price, p.gst_rate, p.stock, p.reserved FROM cart_items c "
        "JOIN parts p ON p.id=c.part_id WHERE c.user_id=? AND p.active=1 ORDER BY p.name", (uid,)).fetchall()


@app.get("/api/cart")
@login_required()
def get_cart():
    items, sub, tax = [], 0.0, 0.0
    for r in cart_rows(g.user["id"]):
        line = round(r["price"] * r["qty"], 2)
        t = round(line * r["gst_rate"] / 100, 2)
        sub, tax = sub + line, tax + t
        items.append(dict(part_id=r["id"], sku=r["sku"], name=r["name"], price=r["price"], qty=r["qty"],
                          gst_rate=r["gst_rate"], line=line, available=max(r["stock"] - r["reserved"], 0)))
    return jsonify(items=items, subtotal=round(sub, 2), tax=round(tax, 2), total=round(sub + tax, 2))


@app.post("/api/cart")
@login_required()
def set_cart():
    """Set the quantity of a part in the cart (0 removes it)."""
    d = body()
    pid, qty = d.get("part_id"), d.get("qty")
    if not isinstance(pid, int) or not isinstance(qty, int) or qty < 0:
        return err("Invalid part or quantity.")
    conn = db()
    p = conn.execute("SELECT * FROM parts WHERE id=? AND active=1", (pid,)).fetchone()
    if not p:
        return err("Part not found.", 404)
    if qty == 0:
        conn.execute("DELETE FROM cart_items WHERE user_id=? AND part_id=?", (g.user["id"], pid))
    else:
        avail = p["stock"] - p["reserved"]
        if qty > avail:
            return err(f"Only {max(avail, 0)} in stock for {p['name']}.", 409)
        conn.execute("INSERT INTO cart_items(user_id,part_id,qty) VALUES(?,?,?) "
                     "ON CONFLICT(user_id,part_id) DO UPDATE SET qty=excluded.qty", (g.user["id"], pid, qty))
    conn.commit()
    return jsonify(ok=True)


# ------------------------------------------------------------------ orders
@app.post("/api/orders")
@login_required()
def place_order():
    """Place order from cart and reserve stock atomically."""
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = cart_rows(g.user["id"])
        if not rows:
            conn.rollback()
            return err("Your cart is empty.")
        for r in rows:
            if r["qty"] > r["stock"] - r["reserved"]:
                conn.rollback()
                return err(f"Only {max(r['stock'] - r['reserved'], 0)} available for {r['name']}.", 409)
        sub = sum(round(r["price"] * r["qty"], 2) for r in rows)
        tax = sum(round(r["price"] * r["qty"] * r["gst_rate"] / 100, 2) for r in rows)
        cur = conn.execute("INSERT INTO orders(user_id,subtotal,tax,total,created_at) VALUES(?,?,?,?,?)",
                           (g.user["id"], round(sub, 2), round(tax, 2), round(sub + tax, 2), now()))
        oid = cur.lastrowid
        for r in rows:
            cost = conn.execute("SELECT cost FROM parts WHERE id=?", (r["id"],)).fetchone()[0]
            conn.execute("INSERT INTO order_items(order_id,part_id,sku,name,qty,unit_price,cost,gst_rate) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         (oid, r["id"], r["sku"], r["name"], r["qty"], r["price"], cost, r["gst_rate"]))
            conn.execute("UPDATE parts SET reserved=reserved+? WHERE id=?", (r["qty"], r["id"]))
        conn.execute("DELETE FROM cart_items WHERE user_id=?", (g.user["id"],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return jsonify(id=oid)


def order_dict(o, conn):
    d = dict(o)
    d["items"] = [dict(i) for i in conn.execute("SELECT * FROM order_items WHERE order_id=?", (o["id"],))]
    return d


@app.get("/api/orders")
@login_required()
def my_orders():
    conn = db()
    if g.user["role"] == "admin":
        rows = conn.execute("SELECT o.*, u.name AS customer FROM orders o JOIN users u ON u.id=o.user_id "
                            "ORDER BY o.id DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC", (g.user["id"],)).fetchall()
    return jsonify([order_dict(o, conn) for o in rows])


def get_order(oid):
    conn = db()
    o = conn.execute("SELECT o.*, u.name AS customer, u.email, u.phone FROM orders o "
                     "JOIN users u ON u.id=o.user_id WHERE o.id=?", (oid,)).fetchone()
    if not o or (g.user["role"] != "admin" and o["user_id"] != g.user["id"]):
        return None
    return o


def release_stock(conn, oid):
    for i in conn.execute("SELECT part_id, qty FROM order_items WHERE order_id=?", (oid,)).fetchall():
        conn.execute("UPDATE parts SET reserved=MAX(reserved-?,0) WHERE id=?", (i["qty"], i["part_id"]))


@app.post("/api/orders/<int:oid>/pay")
@login_required()
def pay(oid):
    """Simulated payment. Consumes the reserved stock."""
    method = body().get("method", "")
    if method not in ("card", "upi", "cash"):
        return err("Choose a payment method: card, upi or cash.")
    if method == "cash" and g.user["role"] != "admin":
        return err("Cash is accepted at the counter only.", 403)
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    o = get_order(oid)
    if not o:
        conn.rollback()
        return err("Order not found.", 404)
    if o["status"] != "pending":
        conn.rollback()
        return err(f"Order is already {o['status']}.", 409)
    for i in conn.execute("SELECT part_id, qty FROM order_items WHERE order_id=?", (oid,)).fetchall():
        conn.execute("UPDATE parts SET stock=stock-?, reserved=MAX(reserved-?,0) WHERE id=?",
                     (i["qty"], i["qty"], i["part_id"]))
    conn.execute("UPDATE orders SET status='paid', paid_at=?, payment_method=?, payment_ref=? WHERE id=?",
                 (now(), method, "SIM-" + secrets.token_hex(4).upper(), oid))
    conn.commit()
    return jsonify(ok=True)


@app.post("/api/orders/<int:oid>/cancel")
@login_required()
def cancel(oid):
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    o = get_order(oid)
    if not o:
        conn.rollback()
        return err("Order not found.", 404)
    if o["status"] != "pending":
        conn.rollback()
        return err("Only pending orders can be cancelled.", 409)
    release_stock(conn, oid)
    conn.execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
    conn.commit()
    return jsonify(ok=True)


@app.get("/api/orders/<int:oid>/bill")
@login_required()
def bill(oid):
    o = get_order(oid)
    if not o:
        return err("Order not found.", 404)
    if o["status"] != "paid":
        return err("Bill is available after payment.", 409)
    d = order_dict(o, db())
    for i in d["items"]:
        i["line"] = round(i["unit_price"] * i["qty"], 2)
        i["tax"] = round(i["line"] * i["gst_rate"] / 100, 2)
        i.pop("cost", None)
    d.update(shop=SHOP_NAME, gstin=SHOP_GSTIN, invoice_no=f"INV-{oid:06d}")
    return jsonify(d)


# ----------------------------------------------------------------- reports
@app.get("/api/admin/reports")
@login_required(admin=True)
def reports():
    start, end = request.args.get("from") or "0000-01-01", request.args.get("to") or "9999-12-31"
    conn = db()
    rng = (start + " 00:00:00", end + " 23:59:59")
    tot = conn.execute("SELECT COUNT(*), COALESCE(SUM(subtotal),0), COALESCE(SUM(tax),0), COALESCE(SUM(total),0) "
                       "FROM orders WHERE status='paid' AND paid_at BETWEEN ? AND ?", rng).fetchone()
    profit = conn.execute(
        "SELECT COALESCE(SUM((i.unit_price-i.cost)*i.qty),0) FROM order_items i JOIN orders o ON o.id=i.order_id "
        "WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ?", rng).fetchone()[0]
    top = conn.execute(
        "SELECT i.sku, i.name, SUM(i.qty) AS qty, SUM(i.qty*i.unit_price) AS revenue FROM order_items i "
        "JOIN orders o ON o.id=i.order_id WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ? "
        "GROUP BY i.part_id ORDER BY qty DESC LIMIT 10", rng).fetchall()
    daily = conn.execute(
        "SELECT substr(paid_at,1,10) AS day, COUNT(*) AS orders, SUM(total) AS total FROM orders "
        "WHERE status='paid' AND paid_at BETWEEN ? AND ? GROUP BY day ORDER BY day", rng).fetchall()
    low = conn.execute("SELECT sku,name,stock,reserved,min_stock FROM parts WHERE active=1 "
                       "AND (stock-reserved)<=min_stock ORDER BY stock-reserved").fetchall()
    inv = conn.execute("SELECT COALESCE(SUM(stock*cost),0), COALESCE(SUM(stock*price),0) FROM parts WHERE active=1").fetchone()
    return jsonify(orders=tot[0], subtotal=round(tot[1], 2), tax=round(tot[2], 2), revenue=round(tot[3], 2),
                   profit=round(profit, 2), top=[dict(r) for r in top], daily=[dict(r) for r in daily],
                   low_stock=[dict(r) for r in low], inventory_cost=round(inv[0], 2), inventory_value=round(inv[1], 2))


@app.get("/api/admin/reports.csv")
@login_required(admin=True)
def reports_csv():
    import csv
    import io
    start, end = request.args.get("from") or "0000-01-01", request.args.get("to") or "9999-12-31"
    rows = db().execute(
        "SELECT o.id, o.paid_at, u.name, o.payment_method, o.subtotal, o.tax, o.total FROM orders o "
        "JOIN users u ON u.id=o.user_id WHERE o.status='paid' AND o.paid_at BETWEEN ? AND ? ORDER BY o.id",
        (start + " 00:00:00", end + " 23:59:59")).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["order_id", "paid_at", "customer", "method", "subtotal", "tax", "total"])
    for r in rows:
        # prevent spreadsheet formula injection from customer-controlled names
        w.writerow([("'" + str(c)) if isinstance(c, str) and c[:1] in "=+-@" else c for c in tuple(r)])
    return app.response_class(buf.getvalue(), mimetype="text/csv",
                              headers={"Content-Disposition": "attachment; filename=sales.csv"})


init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=int(os.environ.get("PORT", 5000)))
