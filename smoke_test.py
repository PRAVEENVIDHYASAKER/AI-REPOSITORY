"""End-to-end smoke test against a temporary database."""
import os
import tempfile

os.environ["SHOP_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["ADMIN_PASSWORD"] = "test-admin-pw"
import app as shop  # noqa: E402


def client():
    c = shop.app.test_client()
    c.csrf = c.get("/api/me").get_json()["csrf"]
    return c


def call(c, method, url, data=None, ok=True):
    r = getattr(c, method)(url, json=data, headers={"X-CSRF-Token": c.csrf})
    assert (r.status_code < 400) == ok, (url, r.status_code, r.get_json())
    return r


def main():
    cust, admin, cust2 = client(), client(), client()
    assert cust.post("/api/login", json={}).status_code == 403, "CSRF must be enforced"
    call(admin, "post", "/api/login", {"email": "admin@shop.local", "password": "test-admin-pw"})
    call(cust, "post", "/api/register", {"name": "Asha", "email": "a@x.com", "password": "secret1"})
    call(cust2, "post", "/api/register", {"name": "Bala", "email": "b@x.com", "password": "secret2"})
    call(cust, "post", "/api/register", {"name": "Dup", "email": "a@x.com", "password": "secret1"}, ok=False)

    # search + vehicle compatibility
    parts = cust.get("/api/parts?make=Maruti&model=Swift&year=2020").get_json()
    skus = {p["sku"] for p in parts}
    assert "BRK-001" in skus and "CLU-001" not in skus and "SPK-001" not in skus, skus
    assert all("cost" not in p for p in parts), "cost must be hidden from customers"
    spark = next(p for p in cust.get("/api/parts?q=Spark").get_json())

    # cart limits, then reservation
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 99}, ok=False)
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 3})
    call(cust, "post", "/api/cart", {"part_id": spark["id"], "qty": 2})  # edit quantity
    cart = cust.get("/api/cart").get_json()
    assert cart["items"][0]["qty"] == 2 and cart["total"] == round(780 * 2 * 1.18, 2), cart
    oid = call(cust, "post", "/api/orders").get_json()["id"]
    # 3 in stock, 2 reserved -> second customer can only get 1
    call(cust2, "post", "/api/cart", {"part_id": spark["id"], "qty": 2}, ok=False)
    call(cust2, "post", "/api/cart", {"part_id": spark["id"], "qty": 1})

    # cancel releases the reservation
    call(cust, "post", f"/api/orders/{oid}/cancel")
    call(cust2, "post", "/api/cart", {"part_id": spark["id"], "qty": 3})
    call(cust, "post", f"/api/orders/{oid}/cancel", ok=False)

    # other customers cannot touch someone else's order; payment + bill
    o2 = call(cust2, "post", "/api/orders").get_json()["id"]
    call(cust, "post", f"/api/orders/{o2}/pay", {"method": "upi"}, ok=False)
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "cash"}, ok=False)
    call(cust2, "get", f"/api/orders/{o2}/bill", ok=False)
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "upi"})
    call(cust2, "post", f"/api/orders/{o2}/pay", {"method": "upi"}, ok=False)
    bill = cust2.get(f"/api/orders/{o2}/bill").get_json()
    assert bill["total"] == round(780 * 3 * 1.18, 2) and "cost" not in bill["items"][0]
    p = next(p for p in admin.get("/api/parts?q=Spark").get_json())
    assert p["stock"] == 0 and p["reserved"] == 0, p

    # admin only areas
    assert cust.get("/api/admin/reports").status_code == 403
    rep = admin.get("/api/admin/reports").get_json()
    assert rep["orders"] == 1 and rep["profit"] == round((780 - 520) * 3, 2), rep
    assert any(i["sku"] == "SPK-001" for i in rep["low_stock"])
    assert "SPK-001" in str(admin.get("/api/admin/reorder").get_json())
    assert admin.get("/api/admin/reports.csv").data.startswith(b"order_id")

    # inventory + supplier CRUD
    sid = call(admin, "post", "/api/admin/suppliers", {"name": "New Sup"}).get_json()["id"]
    pid = call(admin, "post", "/api/admin/parts", {
        "sku": "T-1", "name": "Test", "price": 100, "stock": 4, "supplier_id": sid,
        "compat": [{"make": "Tata", "model": "Nexon", "year_from": 2018}]}).get_json()["id"]
    call(admin, "post", "/api/admin/parts", {"sku": "T-1", "name": "Dup", "price": 1}, ok=False)
    call(admin, "post", f"/api/admin/parts/{pid}/restock", {"qty": 6})
    call(admin, "post", "/api/admin/parts", {"sku": "T-2", "name": "Bad", "price": -5}, ok=False)
    call(admin, "delete", f"/api/admin/parts/{pid}")
    assert not any(x["sku"] == "T-1" for x in cust.get("/api/parts").get_json())

    # login rate limit
    bad = client()
    for _ in range(5):
        call(bad, "post", "/api/login", {"email": "a@x.com", "password": "nope"}, ok=False)
    assert bad.post("/api/login", json={"email": "a@x.com", "password": "secret1"},
                    headers={"X-CSRF-Token": bad.csrf}).status_code == 429
    print("All smoke tests passed.")


if __name__ == "__main__":
    main()
