"""Measure real SKU statistics and illustrate cursor semantics in a temporary data copy."""
import argparse
import json
from pathlib import Path

from benchmark_sql import measure
from import_retail import connection

SKU = """
    SELECT l.sku, SUM(l.quantity), SUM(l.quantity*l.unit_price), COUNT(DISTINCT l.order_id)
    FROM retail_order o JOIN retail_line l {} ON l.dataset_id=o.dataset_id AND l.order_id=o.id
    WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
    {} GROUP BY l.sku ORDER BY 3 DESC,l.sku LIMIT 10
    """


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/sql.json"))
    args = parser.parse_args()
    with connection(args.env_file) as db, db.cursor() as cursor:
        cursor.execute("SELECT @@transaction_isolation, @@version, @@performance_schema")
        isolation, version, instrumented = cursor.fetchone()
        cursor.execute("SELECT id FROM retail_dataset WHERE profile='full' ORDER BY loaded_at DESC LIMIT 1")
        dataset = cursor.fetchone()[0]
        common = (dataset, "2011-10-01", "2011-10-09")
        sku = common + ("85123A",)
        attempts = [
            ("sku_without_sku_index", SKU.format("IGNORE INDEX (retail_line_sku)", "AND l.sku=%s"), sku),
            ("sku_optimizer", SKU.format("", "AND l.sku=%s"), sku),
            ("complex_ranking", SKU.format("", ""), common),
        ]
        res = {}
        for label, sql, values in attempts:
            measurement, rows = measure(db, sql, values, 12)
            res[label] = {**measurement, "result": rows}
        assert res["sku_without_sku_index"]["result"] == res["sku_optimizer"]["result"]
        cursor.execute("""
            CREATE TEMPORARY TABLE page_probe (
                id BIGINT PRIMARY KEY,
                order_date DATETIME NOT NULL,
                KEY chronological(order_date,id)
            )
            """)
        cursor.execute("""
            INSERT INTO page_probe (id,order_date) SELECT id,order_date FROM retail_order
            WHERE dataset_id=%s ORDER BY order_date DESC,id DESC LIMIT 30
            """, (dataset,))
        ordering = " ORDER BY order_date DESC,id DESC LIMIT 5"
        cursor.execute("SELECT id,order_date FROM page_probe" + ordering)
        page_one = cursor.fetchall()
        last_id, last_date = page_one[-1]

        def following():
            cursor.execute("SELECT id FROM page_probe" + ordering + " OFFSET 5")
            offset = [r[0] for r in cursor.fetchall()]
            cursor.execute("SELECT id FROM page_probe WHERE order_date<%s OR (order_date=%s AND id<%s)" + ordering,
                           (last_date, last_date, last_id))
            seek = [r[0] for r in cursor.fetchall()]
            return {"offset": offset, "seek": seek}

        before = following()
        cursor.execute("INSERT INTO page_probe VALUES (%s,%s)", (2000000000, "2011-12-31 00:00:00"))
        after = following()
        assert before["offset"] == before["seek"]
        assert after["seek"] == before["seek"] and after["offset"][0] == last_id
        report = {"mysql": version, "transaction_isolation": isolation, "performance_schema": instrumented,
                  "dataset": dataset, "comparisons": res, "pagination": {"before_insert": before, "after_insert": after,
                   "last_from_first_page": last_id, "data_is_temporary_copy": True}}
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print({name: round(value["p95_ms"], 3) for name, value in res.items()}, flush=True)


if __name__ == "__main__":
    main()
