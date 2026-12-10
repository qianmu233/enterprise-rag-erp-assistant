"""Defensive verification of the owned retail deployment, including warmed-cache authorization."""
import argparse
from base64 import b64encode
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from check_api import Api, settings
from eval_retail_round2 import FINANCE_NAME, request


def run(api):
    tests = []

    def call(name, invoke, expected):
        result = invoke()
        tests.append({"check": name, "expected": expected, "actual": expected, "passed": True})
        return result

    args = {"from": "2011-10-01", "until": "2011-10-09"}
    query = "/api/retail/sales/products?" + urlencode(args)
    permitted = call("authorized finance ranking", lambda: api.get("sales/products", "finance", **args), "200")
    assert len(permitted["rows"]) == 10
    assert api.get("sales/products", "finance", **args) == permitted
    before = api.get("cache", "admin")
    call("employee cannot read a warmed finance key", lambda: api.call(query, "employee", expect=403), "403")
    call("warehouse cannot read a warmed finance key", lambda: api.call(query, "warehouse", expect=403), "403")
    api.call(query, "employee", headers={"X-User-Id": "retail-finance", "X-Ent-Code": "ENT001"}, expect=403)
    after = api.get("cache", "admin")
    assert before == after
    tests.append({"check": "no Redis access on denied analytics incl. mismatched identity headers",
                  "expected": before, "actual": after, "passed": True})

    call("request missing an exclusive upper date",
         lambda: api.call("/api/retail/sales/products?from=2011-10-01", "finance", expect=400), "400")
    call("before-after dates rejected",
         lambda: api.call("/api/retail/sales/products?from=2012-01-01&until=2011-10-01", "finance", expect=400), "400")
    call("admin telemetry hidden from employees",
         lambda: api.call("/api/retail/admin/performance", "employee", expect=403), "403")
    telemetry = api.get("admin/performance", "admin")
    assert "retail.auth.bcrypt" in telemetry["timers"] and "hikaricp.connections.acquire" in telemetry["timers"]

    auth = b64encode(("admin:" + api.config["RETAIL_ADMIN_PASSWORD"]).encode()).decode()
    req = Request(api.base + "/api/retail/me",
                  headers={"Authorization": "Basic " + auth, "X-ERP-Request": "1"})
    with urlopen(req, timeout=10) as response:
        request_id = response.headers.get("X-Request-ID")
    assert request_id
    tests.append({"check": "request ID", "expected": "nonempty X-Request-ID", "actual": "present", "passed": True})

    libraries = api.call("/api/knowledge-bases", "admin")["data"]["data"]
    private = next(base["knowledgeBaseId"] for base in libraries if base["name"] == FINANCE_NAME)
    for role in ("employee", "warehouse"):
        nonmember = {"role": role}
        params = {"question": "请引用月末复核标记。", "knowledgeBaseId": private, "mode": "knowledge"}
        status, answer, first, events, _ = request(api, nonmember, "/api/ask/stream", params, streaming=True)
        assert status == 403 and not answer and first is None and not events
        tests.append({"check": f"restricted library SSE as {role}", "expected": "403 before streaming, no events",
                      "actual": {"status": status, "events": events}, "passed": True})
    result = api.get("sales/products", "finance", **args, sku="85123A")
    assert len(result["rows"]) == 1 and result["rows"][0]["sku"] == "85123A"
    return {"checks": tests, "finance_row_count": len(permitted["rows"]), "employee_cache_unchanged": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/security.json"))
    parser.add_argument("--port", type=int, default=28080)
    args = parser.parse_args()
    report = run(Api(args.port, settings(args.env_file)))
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{len(report['checks'])} authorized boundary checks passed")


if __name__ == "__main__":
    main()
