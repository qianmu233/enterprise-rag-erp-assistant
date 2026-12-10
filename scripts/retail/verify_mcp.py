"""Verify the deployed retail MCP contract against authenticated REST and independent MySQL queries."""
import argparse
import asyncio
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess

import httpx
from mcp import McpError

from check_api import Api, FROM, UNTIL
from import_retail import connection
from mcp_client import ENDPOINT, TOOLS, connect, invoke
from retail_settings import settings


DATES = {"from": FROM, "until": UNTIL}
RANK_DATES = {"from": "2011-10-01", "until": "2011-10-09"}
SKU = "85123A"
ACCEPT = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "retail-acceptance", "version": "1"}}}


def money(value):
    return Decimal(str(value))


class Acceptance:
    def __init__(self, args):
        self.args = args
        self.config = settings(args.env_file)
        self.api = Api(args.port, self.config)
        self.url = self.api.base + ENDPOINT
        self.report = {"checks": [], "failure": None}
        self.audit = []
        self.dataset = self.api.get("dataset", "finance")

    def check(self, label, ok):
        if not ok:
            raise AssertionError(label)
        self.report["checks"].append(label)

    def auth(self, role):
        return role, self.config[f"RETAIL_{role.upper()}_PASSWORD"]

    async def transport(self):
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            for label, auth in (("missing credentials rejected", None),
                                ("incorrect credentials rejected", ("finance", "invalid-demo-value"))):
                response = await client.post(self.url, headers=ACCEPT, json=INITIALIZE, auth=auth)
                self.check(label, response.status_code == 401)
            for label, headers, status in (
                ("browser Origin rejected", {"Origin": "https://invalid.example"}, 403),
                ("unexpected Host rejected", {"Host": "invalid.example"}, 403),
            ):
                response = await client.post(self.url, headers=ACCEPT | headers, json=INITIALIZE,
                                             auth=self.auth("finance"))
                self.check(label, response.status_code == status)
            response = await client.post(self.url, headers=ACCEPT | {"Content-Type": "application/json"},
                                         content=b" " * 8193, auth=self.auth("finance"))
            self.check("oversized JSON rejected", response.status_code == 413)
            response = await client.post(self.api.base + "/mcp", headers=ACCEPT, json=INITIALIZE,
                                         auth=self.auth("finance"))
            self.check("starter default endpoint denied", response.status_code == 403)
            response = await client.get(self.url, headers=ACCEPT, auth=self.auth("finance"))
            self.check("optional GET stream receives method-not-allowed", response.status_code == 405)
            if self.args.disabled_port:
                endpoint = f"http://127.0.0.1:{self.args.disabled_port}{ENDPOINT}"
                response = await client.post(endpoint, headers=ACCEPT, json=INITIALIZE, auth=self.auth("finance"))
                self.check("ordinary BAT has MCP disabled", response.status_code == 404)
            response = await client.post(self.url, headers=ACCEPT | {"MCP-Protocol-Version": "2025-11-25",
                                         "X-Request-ID": "external-value"}, auth=self.auth("finance"), json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "query_sales", "arguments": DATES}})
            trace = response.json()["result"]["structuredContent"]["requestId"]
            self.check("server request ID correlates HTTP and tool output",
                       trace == response.headers.get("X-Request-ID") and trace != "external-value")
            for tool, parameters, reason in (("query_sales", {}, "SDK_REJECTED"),
                    ("unregistered_read", {}, "UNKNOWN_TOOL")):
                response = await client.post(self.url, headers=ACCEPT | {"MCP-Protocol-Version": "2025-11-25"},
                    auth=self.auth("finance"), json={"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": tool, "arguments": parameters}})
                decoded = response.json()
                self.check(f"official dispatcher rejected {reason}",
                           decoded.get("result", {}).get("isError") or "error" in decoded)
                self.audit.append((response.headers["X-Request-ID"],
                                   tool if reason == "SDK_REJECTED" else "unregistered", reason))

    async def tool(self, session, name, arguments, outcome="OK"):
        result = await invoke(session, name, arguments)
        body = result.structuredContent
        if outcome == "OK":
            self.check(name + " returned structured business data", not result.isError and "data" in body)
        else:
            self.check(f"{name} rejected {outcome} without business data",
                       result.isError and body.get("error", {}).get("code") == outcome and "data" not in body)
        if "requestId" in body:
            self.audit.append((body["requestId"], name, outcome))
        return body.get("data")

    async def finance(self, db):
        async with connect(self.url, self.auth("finance")) as (hello, session):
            self.report["protocol"] = hello.protocolVersion
            self.check("official SDK initialized and negotiated protocol", hello.protocolVersion == "2025-11-25")
            discovery = (await session.list_tools()).tools
            self.check("discovery exposes exactly four read-only tools",
                       {tool.name for tool in discovery} == TOOLS
                       and not hello.capabilities.resources and not hello.capabilities.prompts
                       and all(tool.annotations.readOnlyHint and tool.inputSchema["additionalProperties"] is False
                               for tool in discovery))
            sales = await self.tool(session, "query_sales", DATES)
            rest = self.api.get("sales", "finance", **DATES)
            db.execute("""
                SELECT SUM(l.quantity*l.unit_price), SUM(l.quantity), COUNT(DISTINCT o.id)
                FROM retail_order o JOIN retail_line l ON o.dataset_id=l.dataset_id AND o.id=l.order_id
                WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
                """, (self.dataset["id"], FROM, UNTIL))
            reference = db.fetchone()
            self.check("sales matches REST and independent transaction-line SQL",
                       (money(sales["netSales"]), sales["netUnits"], sales["invoices"]) == reference
                       and all(sales[key] == rest[key] for key in ("netSales", "netUnits", "invoices", "currency")))
            self.report["sales"] = sales
            zero = await self.tool(session, "query_sales", {"from": "2012-01-01", "until": "2012-01-02"})
            self.check("valid date range without transactions returns numeric zero",
                       all(zero[key] == 0 for key in ("netSales", "netUnits", "invoices")))
            before = self.api.get("cache", "admin")
            rank = await self.tool(session, "query_sales_rank", RANK_DATES)
            short_rank = await self.tool(session, "query_sales_rank", RANK_DATES | {"limit": 3})
            after = self.api.get("cache", "admin")
            rest = self.api.get("sales/products", "finance", **RANK_DATES)
            db.execute("""
                SELECT l.sku, SUM(l.quantity), SUM(l.quantity*l.unit_price), COUNT(DISTINCT o.id)
                FROM retail_line l JOIN retail_order o ON o.id=l.order_id AND o.dataset_id=l.dataset_id
                WHERE l.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
                GROUP BY l.sku ORDER BY SUM(l.quantity*l.unit_price) DESC,l.sku LIMIT 10
                """, (self.dataset["id"], RANK_DATES["from"], RANK_DATES["until"]))
            expected = db.fetchall()
            tuples = [(row["sku"], row["units"], money(row["netGbp"]), row["invoices"]) for row in rank["rows"]]
            self.check("rank, Top-N order and precise amounts match REST and MySQL",
                       len(tuples) == 10 and tuple(tuples) == expected and rank["rows"] == rest["rows"]
                       and short_rank["rows"] == rank["rows"][:3])
            self.check("Top-N shares the authorized Redis rank cache", after["hits"] > before["hits"])
            self.report["cache_hot"] = {"before": before, "after": after}
            self.report["ranking_first"] = rank["rows"][0]
            await self.orders(session, db)
            for name, invalid, outcome in (
                ("query_sales", {}, "SDK_REJECTED"),
                ("query_sales", DATES | {"role": "ADMIN"}, "SDK_REJECTED"),
                ("query_sales", DATES | {"from": None}, "SDK_REJECTED"),
                ("query_sales", DATES | {"from": "2011-02-30"}, "INVALID_ARGUMENT"),
                ("query_sales", DATES | {"from": UNTIL}, "INVALID_ARGUMENT"),
                ("query_sales", {"from": "2000-01-01", "until": "2020-01-01"}, "INVALID_ARGUMENT"),
                ("query_sales_rank", RANK_DATES | {"limit": 11}, "SDK_REJECTED"),
                ("query_sales_rank", RANK_DATES | {"until": "2011-11-02"}, "INVALID_ARGUMENT"),
                ("query_orders", DATES | {"cursorId": 1}, "INVALID_ARGUMENT"),
                ("query_orders", DATES | {"limit": 26}, "SDK_REJECTED"),
                ("query_orders", DATES | {"cursorId": 1, "cursorDate": "2009-03-04T09:10"}, "INVALID_ARGUMENT"),
                ("query_inventory", {"warehouse": "1", "sku": SKU}, "SDK_REJECTED"),
                ("query_inventory", {"warehouse": 1, "sku": "X" * 33}, "SDK_REJECTED"),
            ):
                await self.tool(session, name, invalid, outcome)
            try:
                unsupported = await session.call_tool("unregistered_read", {})
                denied = unsupported.isError is True
            except McpError:
                denied = True
            self.check("unregistered tool is rejected by the official dispatcher", denied)
            if self.args.redis_outage:
                await self.outage(session, rank)

    async def orders(self, session, db):
        args = DATES | {"limit": 3}
        first = await self.tool(session, "query_orders", args)
        cursor = first["next"]
        second_args = args | {"cursorId": cursor["id"], "cursorDate": cursor["date"]}
        second = await self.tool(session, "query_orders", second_args)
        db.execute("""
            SELECT id, invoice, order_date, country, cancelled FROM retail_order
            WHERE dataset_id=%s AND order_date>=%s AND order_date<%s
            ORDER BY order_date DESC,id DESC LIMIT 6
            """, (self.dataset["id"], FROM, UNTIL))
        observed = tuple((row["id"], row["invoice"], datetime.fromisoformat(row["date"]), row["country"],
                          row["cancelled"]) for row in first["orders"] + second["orders"])
        self.check("order cursor pages match existing REST and independently sorted SQL",
                   first == self.api.get("orders", "finance", **args)
                   and second == self.api.get("orders", "finance", **second_args)
                   and len(observed) == 6 and observed == db.fetchall())

    async def authorization(self, db):
        stock = {"warehouse": 1, "sku": SKU}
        async with connect(self.url, self.auth("warehouse")) as (_, session):
            inventory = await self.tool(session, "query_inventory", stock)
            db.execute("""
                SELECT on_hand,reorder_point,version FROM retail_inventory
                WHERE dataset_id=%s AND warehouse_id=1 AND sku=%s
                """, (self.dataset["id"], SKU))
            self.check("simulated inventory matches REST and MySQL", inventory["source"] == "simulation"
                       and inventory["rows"] == self.api.get("inventory", "warehouse", **stock)
                       and tuple(inventory["rows"][0][key] for key in ("on_hand", "reorder_point", "version"))
                       == db.fetchone())
            self.report["inventory"] = inventory
            await self.tool(session, "query_inventory", stock | {"warehouse": 2}, "WAREHOUSE_OUT_OF_SCOPE")
            await self.tool(session, "query_sales", DATES, "FORBIDDEN")
        async with connect(self.url, self.auth("employee")) as (_, session):
            before = self.api.get("cache", "admin")
            await self.tool(session, "query_sales", DATES, "FORBIDDEN")
            await self.tool(session, "query_sales_rank", RANK_DATES, "FORBIDDEN")
            await self.tool(session, "query_orders", DATES, "FORBIDDEN")
            await self.tool(session, "query_inventory", stock, "FORBIDDEN")
            self.check("denied employee cannot read a warmed ranking", before == self.api.get("cache", "admin"))
        async with connect(self.url, self.auth("admin")) as (_, session):
            admin = await self.tool(session, "query_inventory", stock | {"warehouse": 2})
            self.check("admin can query warehouse two", admin["rows"][0]["warehouse_id"] == 2)
        async with httpx.AsyncClient(auth=self.auth("employee"), trust_env=False, timeout=10) as client:
            response = await client.post(self.url, headers=ACCEPT | {
                "MCP-Protocol-Version": "2025-11-25", "X-User-Id": "retail-finance", "X-Ent-Code": "ENT001",
                "X-Role": "FINANCE"}, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                            "params": {"name": "query_sales", "arguments": DATES}})
            result = response.json()["result"]
            self.check("caller-supplied identity headers cannot grant finance permissions",
                       result["isError"] and result["structuredContent"]["error"]["code"] == "FORBIDDEN")

    async def outage(self, session, expected):
        docker = ["docker", "compose", "--project-name", "enterprise-retail-upgrade",
                  "--env-file", str(self.args.env_file), "-f", "deploy/retail-compose.yml"]
        before = self.api.get("cache", "admin")
        subprocess.run(docker + ["stop", "redis"], check=True)
        try:
            fallback = await self.tool(session, "query_sales_rank", RANK_DATES)
            during = self.api.get("cache", "admin")
            self.check("real Redis outage falls back to the same MySQL-ranked output",
                       fallback == expected and during["failures"] > before["failures"])
        finally:
            subprocess.run(docker + ["up", "-d", "--wait", "redis"], check=True)
        restored = await self.tool(session, "query_sales_rank", RANK_DATES)
        self.check("dedicated Redis restored with matching ranked output", restored == expected)
        self.report["cache_outage"] = {"before": before, "during": during, "restored": True}

    async def run(self):
        self.report["dataset"] = {key: self.dataset[key] for key in ("id", "profile", "raw_rows", "line_rows")}
        self.check("full dataset is available", self.dataset["raw_rows"] == 1067371)
        await self.transport()
        with connection(self.args.env_file) as sql, sql.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            self.report["mysql"] = cursor.fetchone()[0]
            sql.autocommit(True)
            await self.finance(cursor)
            await self.authorization(cursor)
            for request, tool, reason in self.audit:
                cursor.execute("SELECT action,outcome,resource FROM retail_audit WHERE resource LIKE %s",
                               (f"requestId={request},%",))
                rows = cursor.fetchall()
                expected = {"OK": "success", "INVALID_ARGUMENT": "invalid", "SDK_REJECTED": "rejected",
                            "UNKNOWN_TOOL": "rejected"}.get(reason, "denied")
                if (len(rows) != 1 or rows[0][:2] != ("mcp." + tool, expected)
                        or not re.fullmatch(rf"requestId={request},durationMs=[0-9]+,reason={reason}", rows[0][2])):
                    raise AssertionError(f"{tool} {reason} audit row")
            self.check("audit rows match request IDs, tools, statuses, duration and reason for all sampled calls", True)
            self.report["audit_rows_checked"] = len(self.audit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=28088)
    parser.add_argument("--disabled-port", type=int)
    parser.add_argument("--redis-outage", action="store_true")
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/mcp/acceptance.json"))
    args = parser.parse_args()
    test = Acceptance(args)
    try:
        asyncio.run(test.run())
    except AssertionError as error:
        test.report["failure"] = str(error)
    except Exception:
        test.report["failure"] = "Unexpected integration failure. See test traceback."
        raise
    finally:
        test.report["passed"] = len(test.report["checks"])
        test.report["failed"] = int(test.report["failure"] is not None)
        args.output.write_text(json.dumps(test.report, indent=2) + "\n", encoding="utf-8")
        print(f"{test.report['passed']} passed, {test.report['failed']} failed: {test.report['failure'] or 'OK'}")
    return test.report["failed"]


if __name__ == "__main__":
    raise SystemExit(main())
