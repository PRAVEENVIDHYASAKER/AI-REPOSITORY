"""End-to-end tests against temporary databases. Run: python smoke_test.py"""
import os
import sqlite3
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp()
ENV = {"SECRET_KEY": "test-secret-key-0123456789", "SHOP_GSTIN": "29ABCDE1234F1Z5",
       "ADMIN_PASSWORD": "test-admin-pw", "SHOP_DB": os.path.join(TMP, "test.db"),
       "PAYMENT_MODE": "simulated", "SESSION_COOKIE_SECURE": "0", "MAX_PENDING_ORDERS": "3"}
os.environ.update(ENV)
import app as shop  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def client():
    c = shop.app.test_client()
    c.csrf = c.get("/api/me").get_json()["csrf"]
    return c


def call(c, method, url, data=None, ok=True, code=None):
    r = getattr(c, method)(url, json=data, headers={"X-CSRF-Token": c.csrf})
    if code:
        assert r.status_code == code, (url, r.status_code, r.get_json())
    else:
        assert (r.status_code < 400) == ok, (url, r.status_code, r.get_json())
    return r


def sql(query, args=()):
    conn = sqlite3.connect(ENV["SHOP_DB"])
    try:
        cur = conn.execute(query, args)
        conn.commit()
        return cur.fetchall()
    finally:
        conn.close()


def run_py(code, env_overrides, drop=()):
    env = {k: v for k, v in os.environ.items() if k not in ENV and k not in drop}
    env.update(env_overrides)
    return subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, capture_output=True, text=True)


def test_config_fails_fast():
    base = {k: ENV[k] for k in ("SECRET_KEY", "SHOP_GSTIN", "SHOP_DB")}
    for missing in ("SECRET_KEY", "SHOP_GSTIN"):
        r = run_py("import app", {k: v for k, v in base.items() if k != missing})
        assert r.returncode != 0 and missing in r.stderr, (missing, r.stderr[-300:])
    r = run_py("import app", {**base, "SHOP_GSTIN": "NOTAGSTIN"})
    assert r.returncode != 0 and "GSTIN" in r.stderr
    r = run_py("import app", {**base, "SECRET_KEY": "short"})
    assert r.returncode != 0 and "SECRET_KEY" in r.stderr
    # admin creation needs a real password; no default account
    empty = os.path.join(TMP, "noadmin.db")
    for pw in ("", "admin123", "short"):
        r = run_py("import app; app.init_db()", {**base, "SHOP_DB": empty, "ADMIN_PASSWORD": pw})
        assert r.returncode != 0 and "ADMIN_PASSWORD" in r.stderr, (pw, r.stderr[-300:])
    assert not sqlite3.connect(empty).execute("SELECT COUNT(*) FROM sqlite_master WHERE name='users'").fetchone()[0] or \
        not sqlite3.connect(empty).execute("SELECT 1 FROM users").fetchall()


def test_uninitialised_db_is_refused():
    old = shop._schema_ok
    shop._schema_ok = False
    saved = shop.DB_PATH
    shop.DB_PATH = os.path.join(TMP, "never-initialised.db")
    try:
        r = shop.app.test_client().get("/api/me")
        assert r.status_code == 503 and "init-db" in r.get_json()["error"], r.get_json()
    finally:
        shop.DB_PATH, shop._schema_ok = saved, old


def test_migration_from_prototype_db():
    path = os.path.join(TMP, "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, phone TEXT,
      password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'customer', created_at TEXT NOT NULL);
    CREATE TABLE suppliers(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, contact TEXT, phone TEXT, email TEXT, address TEXT);
    CREATE TABLE parts(id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL, category TEXT, brand TEXT,
      price REAL NOT NULL, cost REAL NOT NULL DEFAULT 0, gst_rate REAL NOT NULL DEFAULT 18, stock INTEGER NOT NULL DEFAULT 0,
      reserved INTEGER NOT NULL DEFAULT 0, min_stock INTEGER NOT NULL DEFAULT 5,
      supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL, active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE compat(id INTEGER PRIMARY KEY AUTOINCREMENT, part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
      make TEXT NOT NULL, model TEXT NOT NULL, year_from INTEGER, year_to INTEGER);
    CREATE TABLE cart_items(user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE, qty INTEGER NOT NULL, PRIMARY KEY(user_id, part_id));
    CREATE TABLE orders(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
      status TEXT NOT NULL DEFAULT 'pending', subtotal REAL NOT NULL, tax REAL NOT NULL, total REAL NOT NULL,
      created_at TEXT NOT NULL, paid_at TEXT, payment_method TEXT, payment_ref TEXT);
    CREATE TABLE order_items(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
      part_id INTEGER NOT NULL REFERENCES parts(id), sku TEXT, name TEXT, qty INTEGER NOT NULL, unit_price REAL NOT NULL,
      cost REAL NOT NULL DEFAULT 0, gst_rate REAL NOT NULL);
    INSERT INTO users VALUES(1,'Old Admin','old@x.com','','h','admin','2025-01-01 00:00:00');
    INSERT INTO parts(id,sku,name,price,cost,gst_rate,stock,reserved) VALUES(1,'OLD-1','Old part',1450.5,1000.25,28,10,2);
    INSERT INTO orders VALUES(1,1,'pending',2901.0,812.28,3713.28,'2025-01-02 10:00:00',NULL,NULL,NULL);
    INSERT INTO order_items VALUES(1,1,1,'OLD-1','Old part',2,1450.5,1000.25,28);
    PRAGMA user_version=0;""")
    conn.commit()
    conn.close()
    r = run_py("import app; app.init_db()", {"SECRET_KEY": ENV["SECRET_KEY"], "SHOP_GSTIN": ENV["SHOP_GSTIN"],
                                              "SHOP_DB": path, "ADMIN_PASSWORD": "irrelevant-existing-admin"})
    assert r.returncode == 0, r.stderr
    c = sqlite3.connect(path)
    assert c.execute("PRAGMA user_version").fetchone()[0] == shop.SCHEMA_VERSION
    assert c.execute("SELECT price_paise, cost_paise FROM parts").fetchone() == (145050, 100025)
    assert c.execute("SELECT total_paise, expires_at IS NOT NULL FROM orders").fetchone() == (371328, 1)
    assert c.execute("SELECT unit_price_paise, qty FROM order_items").fetchone() == (145050, 2)
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()


def test_main_flow():
    cust, admin, cust2 = client(), client(), client()
    assert cust.post("/api/login", json={}).status_code == 403, "CSRF must be enforced"
    bad = cust.post("/api/login", json={}, headers={"X-CSRF-Token": "tökén-ü"})
    assert bad.status_code == 403, "non-ASCII CSRF header must give 403, not 500"
    call(admin, "post", "/api/login", {"email": "admin@shop.local", "password": ENV["ADMIN_PASSWORD"]})
    call(cust, "post", "/api/register", {"name": "Asha", "email": "a@x.com", "password": "secret12"})
    call(cust2, "post", "/api/register", {"name": "Bala", "email": "b@x.com", "password": "secret34",
                                           "gstin": "33ABCDE1234F1Z5"})
    call(client(), "post", "/api/register", {"name": "Dup", "email": "a@x.com", "password": "secret12"}, code=409)

    parts = cust.get("/api/parts?make=Maruti&model=Swift&year=2020").get_json()
    skus = {p["sku"] for p in parts}
    assert "BRK-001" in skus and "CLU-001" not in skus and "SPK-001" not in skus, skus
    assert all(not ({"cost", "stock", "reserved", "supplier_id", "min_stock"} & set(p)) for p in parts), \
        "customers must not see internal fields"
    assert cust.get("/api/parts?q=%25").get_json() == [], "LIKE wildcards must be escaped"
    spark = cust.get("/api/parts?q=Spark").get_json()[0]

    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 99}, ok=False)
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": True}, code=400)
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 3})
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 2})
    cart = cust.get("/api/cart").get_json()
    assert cart["items"][0]["qty"] == 2 and cart["total"] == round(780 * 2 * 1.18, 2), cart
    oid = call(cust, "post", "/api/orders").get_json()["id"]
    call(cust2, "post", "/api/cart", {"part_id": spark["id"], "qty": 2}, ok=False)   # 3 in stock, 2 reserved
    call(cust, "post", f"/api/orders/{oid}/cancel")
    call(cust, "post", f"/api/orders/{oid}/cancel", ok=False)

    call(cust2, "post", "/api/cart", {"part_id": spark["id"], "qty": 3})
    o2 = call(cust2, "post", "/api/orders").get_json()["id"]
    call(cust, "post", f"/api/orders/{o2}/pay", {"method": "upi"}, code=404)          # not their order
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "cash"}, code=403)
    call(cust2, "get", f"/api/orders/{o2}/bill", code=409)
    shop.PAYMENT_MODE = "disabled"
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "upi"}, code=503)
    shop.PAYMENT_MODE = "simulated"
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "upi"})
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "upi"}, code=409)

    # Inter-state customer (GSTIN state 33 vs shop 29): IGST, HSN and GSTIN on the invoice
    bill = cust2.get(f"/api/orders/{o2}/bill").get_json()
    tax = round(780 * 3 * 0.18, 2)
    assert bill["total"] == round(780 * 3 + tax, 2) and bill["igst"] == tax and bill["cgst"] == 0
    assert bill["customer_gstin"] == "33ABCDE1234F1Z5" and bill["items"][0]["hsn"] == "85111000"
    assert "cost" not in bill["items"][0]
    p = admin.get("/api/parts?q=Spark").get_json()[0]
    assert p["stock"] == 0 and p["reserved"] == 0, p

    # Intra-state customer: tax split evenly into CGST + SGST
    call(cust, "post", "/api/cart", {"part_id": admin.get("/api/parts?q=Wiper").get_json()[0]["id"], "qty": 1})
    o3 = call(cust, "post", "/api/orders").get_json()["id"]
    call(admin, "post", f"/api/orders/{o3}/pay", {"method": "cash"})                  # admin records cash
    b3 = admin.get(f"/api/orders/{o3}/bill").get_json()
    assert b3["cgst"] == b3["sgst"] == 34.2 and b3["igst"] == 0, b3

    # reports, money in paise
    assert cust.get("/api/admin/reports").status_code == 403
    rep = admin.get("/api/admin/reports").get_json()
    assert rep["orders"] == 2 and rep["profit"] == round((780 - 520) * 3 + (380 - 240), 2), rep
    assert any(i["sku"] == "SPK-001" for i in rep["low_stock"])
    assert "SPK-001" in str(admin.get("/api/admin/reorder").get_json())
    assert admin.get("/api/admin/reports?from=2999-01-01").get_json()["orders"] == 0
    assert admin.get("/api/admin/reports?from=nope").status_code == 400
    assert admin.get("/api/admin/reports?from=2026-02-01&to=2026-01-01").status_code == 400
    assert admin.get("/api/admin/reports.csv").data.startswith(b"order_id")
    assert shop.csv_safe("=1+1") == "'=1+1" and shop.csv_safe("\t=x") == "'\t=x" and shop.csv_safe("") == ""
    assert sql("SELECT typeof(price_paise), typeof(total_paise) FROM parts, orders LIMIT 1") == [("integer", "integer")]


def test_expiry_and_pending_limit():
    cust, admin = client(), client()
    call(admin, "post", "/api/login", {"email": "admin@shop.local", "password": ENV["ADMIN_PASSWORD"]})
    call(cust, "post", "/api/register", {"name": "Chitra", "email": "c@x.com", "password": "secret56"})
    air = admin.get("/api/parts?q=Air Filter").get_json()[0]
    before = air["reserved"]
    ids = []
    for _ in range(3):
        call(cust, "post", "/api/cart", {"part_id": air["id"], "qty": 1})
        ids.append(call(cust, "post", "/api/orders").get_json()["id"])
    assert admin.get("/api/parts?q=Air Filter").get_json()[0]["reserved"] == before + 3
    call(cust, "post", "/api/cart", {"part_id": air["id"], "qty": 1})
    call(cust, "post", "/api/orders", code=409)                                        # pending-order limit

    sql("UPDATE orders SET expires_at='2000-01-01 00:00:00' WHERE id=?", (ids[0],))
    orders = {o["id"]: o for o in cust.get("/api/orders").get_json()}                   # any request sweeps
    assert orders[ids[0]]["status"] == "expired"
    assert admin.get("/api/parts?q=Air Filter").get_json()[0]["reserved"] == before + 2, "stock must be released"
    call(cust, "post", f"/api/orders/{ids[0]}/pay", {"method": "upi"}, code=409)
    call(cust, "post", "/api/orders")                                                  # room again


def test_input_validation():
    admin = client()
    call(admin, "post", "/api/login", {"email": "admin@shop.local", "password": ENV["ADMIN_PASSWORD"]})
    for payload in ({"name": 123}, {"name": ["x"]}, {"name": "S", "phone": {"a": 1}}, {"name": "S", "email": "bad"}):
        call(admin, "post", "/api/admin/suppliers", payload, code=400)
    call(admin, "post", "/api/admin/suppliers", [1, 2], code=400)                      # body is not an object
    call(admin, "put", "/api/admin/suppliers/9999", {"name": "Ghost"}, code=404)
    call(admin, "delete", "/api/admin/suppliers/9999", code=404)
    sid = call(admin, "post", "/api/admin/suppliers", {"name": "New Sup"}).get_json()["id"]

    good = {"sku": "T-1", "name": "Test", "price": 100, "stock": 4, "supplier_id": sid, "hsn": "8708",
            "compat": [{"make": "Tata", "model": "Nexon", "year_from": 2018}]}
    pid = call(admin, "post", "/api/admin/parts", good).get_json()["id"]
    call(admin, "post", "/api/admin/parts", {**good, "name": "Dup"}, code=409)
    for patch in ({"sku": "T-2", "price": -5}, {"sku": "T-3", "price": float("nan")}, {"sku": "T-4", "price": "1e999"},
                  {"sku": "T-5", "price": True}, {"sku": "T-6", "stock": 1.5}, {"sku": "T-7", "gst_rate": 150},
                  {"sku": "T-8", "hsn": "abc"}, {"sku": "T-9", "supplier_id": 424242}, {"sku": "T-10", "name": 5},
                  {"sku": "T-11", "compat": "x"}, {"sku": "T-12", "compat": [{"make": "A", "model": "B", "year_from": 2030, "year_to": 2000}]}):
        r = admin.post("/api/admin/parts", json={**good, **patch}, headers={"X-CSRF-Token": admin.csrf})
        assert r.status_code in (400, 409), (patch, r.status_code, r.get_json())
    call(admin, "put", "/api/admin/parts/424242", good, code=404)
    call(admin, "post", f"/api/admin/parts/{pid}/restock", {"qty": 6})
    call(admin, "post", f"/api/admin/parts/{pid}/restock", {"qty": "many"}, code=400)
    call(admin, "post", f"/api/admin/parts/{pid}/restock", {"qty": 0}, code=400)
    call(admin, "delete", f"/api/admin/parts/{pid}")
    call(admin, "delete", f"/api/admin/parts/{pid}", code=404)
    assert not any(x["sku"] == "T-1" for x in admin.get("/api/parts").get_json())
    assert admin.get("/api/parts?limit=abc&offset=-5").status_code == 200
    assert client().get("/api/nope").status_code == 404


def test_rate_limits_and_sessions():
    bad = client()
    for _ in range(5):
        call(bad, "post", "/api/login", {"email": "a@x.com", "password": "nope"}, code=401)
    call(bad, "post", "/api/login", {"email": "a@x.com", "password": "secret12"}, code=429)
    call(bad, "post", "/api/login", {"email": "a@x.com", "password": 123}, code=429)
    ok = client()                                                                        # success clears the counter
    for _ in range(3):
        call(ok, "post", "/api/login", {"email": "b@x.com", "password": "wrong"}, code=401)
    call(ok, "post", "/api/login", {"email": "b@x.com", "password": "secret34"})
    for _ in range(3):
        call(ok, "post", "/api/login", {"email": "b@x.com", "password": "wrong"}, code=401)
    call(client(), "post", "/api/login", {"email": ["x"], "password": "x"}, code=400)
    shop._attempts.clear()
    for i in range(10):
        call(client(), "post", "/api/register", {"name": "N", "email": f"u{i}@x.com", "password": "secret78"})
    call(client(), "post", "/api/register", {"name": "N", "email": "u99@x.com", "password": "secret78"}, code=429)
    shop._attempts.clear()
    call(client(), "post", "/api/register", {"name": "N", "email": "short@x.com", "password": "short"}, code=400)
    for i in range(shop.MAX_KEYS + 5):                                                   # bounded growth
        shop.note_attempt(("fill", i))
    shop.throttled(("x",), 1)
    assert len(shop._attempts) <= shop.MAX_KEYS + 1
    shop._attempts.clear()
    assert shop.app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() > 0
    assert shop.app.config["SESSION_COOKIE_HTTPONLY"] and shop.app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    secure = run_py("import app; print(app.app.config['SESSION_COOKIE_SECURE'])",
                    {k: ENV[k] for k in ("SECRET_KEY", "SHOP_GSTIN", "SHOP_DB")})
    assert secure.stdout.strip() == "True", "cookie must be Secure by default"


def main():
    shop.init_db(seed_demo=True)
    for t in (test_config_fails_fast, test_uninitialised_db_is_refused, test_migration_from_prototype_db,
              test_main_flow, test_expiry_and_pending_limit, test_input_validation, test_rate_limits_and_sessions):
        t()
        print("ok  ", t.__name__)
    print("All tests passed.")


if __name__ == "__main__":
    main()
