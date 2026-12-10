"""Verify deployed API permissions, SQL results, cache behavior and concurrent inventory updates."""
import argparse
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from secrets import token_urlsafe
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from import_retail import connection
from retail_settings import settings

FROM, UNTIL = "2011-10-01", "2011-10-04"


class Api:
    def __init__(self, port, config):
        self.base = f"http://127.0.0.1:{port}"
        self.config = config

    def call(self, path, role=None, data=None, method="GET", headers=None, expect=200, raw=None):
        request_headers = {"X-ERP-Request": "1", **(headers or {})}
        if role:
            password = self.config[f"RETAIL_{role.upper()}_PASSWORD"]
            request_headers["Authorization"] = "Basic " + b64encode(f"{role}:{password}".encode()).decode()
        if data is not None or raw is not None:
            request_headers.setdefault("Content-Type", "application/json")
        payload = raw if raw is not None else json.dumps(data).encode() if data is not None else None
        request = Request(self.base + path, data=payload, headers=request_headers, method=method)
        try:
            with urlopen(request, timeout=55) as response:
                body, status = response.read(300_000), response.status
        except HTTPError as error:
            body, status = error.read(1000), error.code
        assert status == expect, (path, role, status, body.decode(errors="replace")[:250])
        return json.loads(body) if body and status == 200 and path.startswith("/api/") else None

    def get(self, endpoint, role, **params):
        return self.call("/api/retail/" + endpoint + ("?" + urlencode(params) if params else ""), role)


def run(api, env_file, expect_product_cache=False):
    tests = []

    def check(label, call):
        result = call()
        tests.append(label)
        return result

    check("frontend served", lambda: api.call("/retail.html"))
    check("retail API requires credentials", lambda: api.call("/api/retail/me", expect=401))
    check("browser request header required", lambda: api.call("/api/retail/me", "admin",
                                                            headers={"X-ERP-Request": "0"}, expect=403))
    identity = api.call("/api/retail/me", "employee", headers={"X-Ent-Code": "INVALID", "X-User-Id": "retail-admin"})
    assert identity["role"] == "EMPLOYEE" and identity["userId"] == "retail-employee"
    tests.append("authenticated identity overrides supplied tenant and actor headers")
    for role, path in (("employee", "sales"), ("employee", "orders"), ("finance", "inventory?warehouse=1"),
                       ("warehouse", "inventory?warehouse=2"), ("employee", "cache")):
        suffix = f"?from={FROM}&until={UNTIL}" if path in ("sales", "orders") else ""
        check(f"{role} denied for {path}", lambda: api.call("/api/retail/" + path + suffix, role, expect=403))
    check("legacy dynamic tools closed in retail", lambda: api.call("/api/admin/tools", "admin", expect=403))
    check("unknown date rejected", lambda: api.call("/api/retail/sales?from=abc&until=2011-10-11", "finance", expect=400))
    check("null edit fields rejected", lambda: api.call("/api/retail/inventory/1/85123A", "warehouse",
                                                      data={}, method="PUT", expect=400))
    check("JSON parse errors rejected", lambda: api.call("/api/retail/inventory/1/85123A", "warehouse",
                                                       raw=b"{", method="PUT", expect=400))

    report = api.get("sales", "finance", **{"from": FROM, "until": UNTIL})
    dataset = api.get("dataset", "admin")
    ident = dataset["id"]
    with connection(env_file) as db, db.cursor() as cursor:
        cursor.execute("""
            SELECT COUNT(DISTINCT o.id), SUM(l.quantity), SUM(l.quantity*l.unit_price)
            FROM retail_order o JOIN retail_line l ON l.dataset_id=o.dataset_id AND l.order_id=o.id
            WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
            """, (ident, FROM, UNTIL))
        count, units, total = cursor.fetchone()
        assert count == report["invoices"] and units == report["netUnits"]
        assert abs(float(total) - report["netSales"]) < .000001
    tests.append("sales response reconciles to independent MySQL query")

    params = {"from": "2009-12-01", "until": "2011-12-11", "limit": 5}
    first = api.get("orders", "finance", **params)
    second = api.get("orders", "finance", **params, cursorDate=first["next"]["date"], cursorId=first["next"]["id"])
    assert {row["id"] for row in first["orders"]}.isdisjoint(row["id"] for row in second["orders"])
    assert api.get(f"orders/{first['orders'][0]['id']}/lines", "finance")
    tests.append("order cursor and paged lines work")

    sku = "85123A"
    stock = api.get("inventory", "warehouse", warehouse=1, sku=sku)[0]
    path = f"/api/retail/inventory/1/{sku}"

    def update(on_hand):
        return api.call(path, "warehouse", data={"onHand": on_hand, "version": stock["version"]},
                        method="PUT", expect=204)

    def attempt(value):
        try:
            update(value)
            return 204
        except AssertionError as error:
            if error.args[0][2] != 409:
                raise
            return 409

    with ThreadPoolExecutor(max_workers=2) as executor:
        result = sorted(executor.map(attempt, [stock["on_hand"] + 1, stock["on_hand"] + 2]))
    assert result == [204, 409]
    new_stock = api.get("inventory", "warehouse", warehouse=1, sku=sku)[0]
    api.call(path, "warehouse", data={"onHand": stock["on_hand"], "version": new_stock["version"]},
             method="PUT", expect=204)
    tests.append("optimistic writes: one success, one conflict; stock restored")

    product = api.get(f"products/{sku}", "admin")
    cache_before = api.get("cache", "admin")["hits"]
    api.get(f"products/{sku}", "employee")
    product_cache_was_hot = api.get("cache", "admin")["hits"] > cache_before
    if expect_product_cache:
        assert product_cache_was_hot
    edit_path = f"/api/retail/products/{sku}"
    name = "Integration verification " + uuid4().hex[:8]
    api.call(edit_path, "admin", data={"name": name, "version": product["version"]}, method="PUT", expect=204)
    updated = api.get(f"products/{sku}", "employee")
    assert updated["name"] == name
    api.call(edit_path, "admin", data={"name": product["name"], "version": updated["version"]},
             method="PUT", expect=204)
    assert api.get(f"products/{sku}", "employee")["name"] == product["name"]
    tests.append("Redis hot item invalidated after committed product edit" if product_cache_was_hot
                 else "committed product edit is immediately visible through direct reads")

    assert api.get("suppliers", "warehouse") and api.get("purchases", "warehouse", warehouse=1)
    tests.append("simulation supplier and procurement lookups")
    products = api.get("products", "employee", limit=5)
    next_products = api.get("products", "employee", limit=5, after=products[-1]["sku"])
    assert len(products) == 5 and next_products[0]["sku"] > products[-1]["sku"]
    tests.append("product cursor page")

    with connection(env_file) as db, db.cursor() as cursor:
        cursor.execute("SELECT COALESCE(MAX(id),0) FROM retail_audit")
        audit_after = cursor.fetchone()[0]
    api.call("/api/retail/inventory/2/85123A", "warehouse", data={"onHand": 1, "version": 0},
             method="PUT", expect=403)
    api.call("/api/retail/admin/accounts", "employee", expect=403)
    api.call("/api/retail/admin/departments/DATA_OPS", "admin", data={"name": "Data Operations"},
             method="PUT", expect=204)
    new_user = "verify-" + uuid4().hex[:8]
    password = token_urlsafe(18)
    api.config[f"RETAIL_{new_user.upper()}_PASSWORD"] = password
    account = {"department": "DATA_OPS", "role": "EMPLOYEE", "active": True}
    account_path = "/api/retail/admin/accounts/" + new_user
    api.call(account_path, "admin", data={**account, "password": password}, method="PUT", expect=204)
    try:
        assert api.get("me", new_user)["department"] == "DATA_OPS"
    finally:
        api.call(account_path, "admin", data={**account, "active": False}, method="PUT", expect=204)
    api.call("/api/retail/me", new_user, expect=401)
    audit = api.get("admin/audit", "admin", after=audit_after)
    assert any(row["outcome"] == "denied" and row["action"] == "warehouse_scope" for row in audit)
    assert any(row["resource"] == new_user and row["outcome"] == "committed" for row in audit)
    tests.append("department and account management plus inactive login rejection")
    tests.append("denied stock write and account administration recorded in audit")
    return {"dataset": dataset, "checks": tests, "sales_reference": {"net_gbp": str(total), "net_units": units,
                                                                     "invoice_count": count}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=28080)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/api-acceptance.json"))
    parser.add_argument("--expect-product-cache", action="store_true")
    args = parser.parse_args()
    report = run(Api(args.port, settings(args.env_file)), args.env_file, args.expect_product_cache)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
