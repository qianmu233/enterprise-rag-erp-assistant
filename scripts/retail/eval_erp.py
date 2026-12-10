"""Check ERP and mixed evidence questions against raw SQL and authored source documents."""
import argparse
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from time import perf_counter

from benchmark_sql import summary
from check_api import Api, settings
from import_retail import connection


def evaluate(api, env_file):
    dataset = api.get("dataset", "finance")
    ident = dataset["id"]
    cases, durations = [], []

    def query(label, role, question, expected, call, scorer):
        began = perf_counter()
        response = call()
        elapsed = (perf_counter() - began) * 1000
        durations.append(elapsed)
        success = scorer(expected, response)
        cases.append({"id": label, "role": role, "question": question, "correct": success,
                      "elapsed_ms": elapsed, "expected": expected})

    with connection(env_file) as db, db.cursor() as cursor:
        for month in range(1, 13):
            start = date(2010, month, 1)
            stop = start + timedelta(days=monthrange(2010, month)[1])
            cursor.execute("""
                SELECT COALESCE(SUM(l.quantity*l.unit_price),0), COALESCE(SUM(l.quantity),0), COUNT(DISTINCT o.id)
                FROM retail_order o JOIN retail_line l ON o.dataset_id=l.dataset_id AND o.id=l.order_id
                WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
                """, (ident, start, stop))
            gbp, units, invoices = cursor.fetchone()
            query(f"sales-{month:02}", "finance", f"{start} 至 {stop}（不含）净销售额、净销量和发票数各是多少？",
                  [str(gbp), int(units), invoices],
                  lambda: api.get("sales", "finance", **{"from": start, "until": stop}),
                  lambda ref, ans: (Decimal(ref[0]), ref[1], ref[2]) ==
                  (Decimal(str(ans["netSales"])), ans["netUnits"], ans["invoices"]))

        cursor.execute("""
            SELECT sku, on_hand, reorder_point FROM retail_inventory
            WHERE dataset_id=%s AND warehouse_id=1
            ORDER BY on_hand, sku LIMIT 6
            """, (ident,))
        alerts = cursor.fetchall()
        cursor.execute("""
            SELECT sku, on_hand, reorder_point FROM retail_inventory
            WHERE dataset_id=%s AND warehouse_id=1 AND on_hand>=reorder_point
            ORDER BY on_hand, sku LIMIT 6
            """, (ident,))
        for num, (sku, on_hand, level) in enumerate((*alerts, *cursor.fetchall()), 1):
            query(f"inventory-{num:02}", "warehouse", f"一号仓库商品 {sku} 是否触发补货预警？",
                  on_hand < level,
                  lambda: api.get("inventory", "warehouse", warehouse=1, sku=sku, low="true"),
                  lambda ref, ans: ref == bool(ans))

        for month in (1, 3, 6, 9, 12):
            start = date(2010, month, 1)
            stop = start + timedelta(days=monthrange(2010, month)[1])
            cursor.execute("""
                SELECT invoice FROM retail_order WHERE dataset_id=%s AND order_date >= %s AND order_date < %s
                AND country='United Kingdom' ORDER BY order_date DESC,id DESC LIMIT 4
                """, (ident, start, stop))
            invoices = [invoice for invoice, in cursor]
            query(f"orders-{month:02}", "finance", f"{start} 至 {stop} 英国最近四张发票号是什么？",
                  invoices, lambda: api.get("orders", "finance",
                                            **{"from": start, "until": stop, "country": "United Kingdom", "limit": 4}),
                  lambda ref, ans: ref == [row["invoice"] for row in ans["orders"]])

    for customer, (label, question) in enumerate((
        ("amount", "净销售额按什么币种和公式统计？"),
        ("interval", "起始日和结束日是否计入销售区间？"),
        ("cancelled", "取消发票怎样识别？"),
    ), 1):
        start, stop = date(2011, 10, customer), date(2011, 10, customer + 1)
        with connection(env_file) as db, db.cursor() as cursor:
            cursor.execute("""
                SELECT SUM(l.quantity*l.unit_price) FROM retail_order o JOIN retail_line l
                ON l.dataset_id=o.dataset_id AND l.order_id=o.id
                WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
                """, (ident, start, stop))
            amount = cursor.fetchone()[0] or Decimal(0)
        query(f"mixed-{label}", "finance", f"{start} 的销售额是多少？{question}",
              [str(amount), "retail-sales-policy.txt"],
              lambda: api.get("evidence/sales", "finance", **{"from": start, "until": stop, "question": question}),
              lambda ref, ans: Decimal(ref[0]) == Decimal(str(ans["facts"]["netSales"]))
              and ref[1] in {doc["source"] for doc in ans["knowledge"]["documents"]})

    return {"dataset": ident, "total": len(cases), "correct": sum(r["correct"] for r in cases),
            "metrics": summary(durations, sum(durations) / 1000), "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--port", type=int, default=28080)
    parser.add_argument("--output", type=Path, default=Path(".local/erp-evaluation.json"))
    args = parser.parse_args()
    result = evaluate(Api(args.port, settings(args.env_file)), args.env_file)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("cases", "metrics")}))
    if result["total"] != result["correct"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
