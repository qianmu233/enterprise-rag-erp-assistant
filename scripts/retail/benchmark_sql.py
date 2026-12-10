"""Compare equivalent MySQL queries on the imported workbook, preserving each plan and timing."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter

from import_retail import connection


def summary(samples, seconds):
    ordered = sorted(samples)
    return {
        "requests": len(samples), "p50_ms": median(samples),
        "p95_ms": ordered[ceil(.95 * len(ordered)) - 1],
        "p99_ms": ordered[ceil(.99 * len(ordered)) - 1],
        "qps": len(samples) / seconds, "raw_ms": samples,
    }


def measure(db, query, args, repeats):
    with db.cursor() as cursor:
        cursor.execute("EXPLAIN FORMAT=JSON " + query, args)
        plan = json.loads(cursor.fetchone()[0])
        cursor.execute("EXPLAIN ANALYZE " + query, args)
        actual = cursor.fetchone()[0]
        cursor.execute(query, args)
        cursor.fetchall()
        samples = []
        wall = perf_counter()
        for _ in range(repeats):
            start = perf_counter()
            cursor.execute(query, args)
            result = cursor.fetchall()
            samples.append((perf_counter() - start) * 1000)
        return {**summary(samples, perf_counter() - wall), "plan": plan, "analyze": actual}, result


def concurrent(env_file, query, args, workers=4, requests=20):
    from threading import Barrier
    barrier = Barrier(workers, timeout=15)

    def loop():
        with connection(env_file) as db, db.cursor() as cursor:
            cursor.execute(query, args)
            cursor.fetchall()
            barrier.wait()
            started = perf_counter()
            for _ in range(requests):
                cursor.execute(query, args)
                cursor.fetchall()
            return started, perf_counter()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        boundaries = list(executor.map(lambda _: loop(), range(workers)))
    return workers * requests / (max(finish for _, finish in boundaries) - min(start for start, _ in boundaries))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/sql-comparison.json"))
    parser.add_argument("--repeats", type=int, default=40)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 300:
        parser.error("--repeats must be 1 through 300")
    with connection(args.env_file) as db, db.cursor() as cursor:
        cursor.execute("SELECT id, raw_rows, line_rows, order_rows FROM retail_dataset WHERE profile='full'")
        dataset, raw, lines, orders = cursor.fetchone()
        cursor.execute("""
            SELECT id, order_date FROM retail_order WHERE dataset_id=%s
            ORDER BY order_date DESC,id DESC LIMIT 1 OFFSET 19999
            """, (dataset,))
        pivot_id, pivot_date = cursor.fetchone()
        country = """SELECT id,invoice,order_date,country,cancelled FROM retail_order {}
                    WHERE dataset_id=%s AND country=%s AND order_date >= %s AND order_date < %s
                    ORDER BY order_date DESC,id DESC LIMIT 50"""
        date_args = (dataset, "United Kingdom", "2010-04-01", "2011-07-01")
        prefix = "SELECT id,invoice,order_date,country,cancelled FROM retail_order WHERE dataset_id=%s"
        order = " ORDER BY order_date DESC,id DESC LIMIT 25"
        aggregate = """
            SELECT DATE(o.order_date), SUM(l.quantity), SUM(l.quantity*l.unit_price), COUNT(DISTINCT o.id)
            FROM retail_order o JOIN retail_line l ON l.dataset_id=o.dataset_id AND l.order_id=o.id
            WHERE o.dataset_id=%s AND o.order_date>=%s AND o.order_date<%s
            GROUP BY DATE(o.order_date) ORDER BY DATE(o.order_date)
            """
        rollup = """
            SELECT sale_date, net_units, net_gbp, invoice_count FROM retail_sales_daily
            WHERE dataset_id=%s AND sale_date>=%s AND sale_date<%s ORDER BY sale_date
            """
        france_args = (dataset, "France", "2010-04-01", "2011-07-01")
        variants = {
            "rare_country_using_date_index": (country.format("IGNORE INDEX (retail_order_country_date)"), france_args),
            "rare_country_using_eligible_indexes": (country.format(""), france_args),
            "country_using_date_index": (country.format("IGNORE INDEX (retail_order_country_date)"), date_args),
            "country_using_eligible_indexes": (country.format(""), date_args),
            "deep_offset": (prefix + order + " OFFSET 20000", (dataset,)),
            "keyset": (prefix + " AND (order_date<%s OR (order_date=%s AND id<%s))" + order,
                       (dataset, pivot_date, pivot_date, pivot_id)),
            "date_without_country": (prefix + " AND order_date>=%s AND order_date<%s" + order,
                                     (dataset, "2011-10-01", "2011-11-01")),
            "country_without_dataset": ("SELECT COUNT(*) FROM retail_order WHERE country=%s", ("France",)),
            "month_aggregate": (aggregate, (dataset, "2011-10-01", "2011-11-01")),
            "full_period_aggregate": (aggregate, (dataset, "2009-12-01", "2011-12-11")),
            "month_rollup": (rollup, (dataset, "2011-10-01", "2011-11-01")),
            "full_period_rollup": (rollup, (dataset, "2009-12-01", "2011-12-11")),
        }
        results, rows = {}, {}
        for mode, (query, bindings) in variants.items():
            repeats = min(args.repeats, 8) if mode.endswith("aggregate") else args.repeats
            results[mode], rows[mode] = measure(db, query, bindings, repeats)
            if mode in list(variants)[:6]:
                results[mode]["qps_at_4_workers"] = concurrent(args.env_file, query, bindings)
        assert rows["country_using_date_index"] == rows["country_using_eligible_indexes"]
        assert rows["deep_offset"] == rows["keyset"]
        assert rows["rare_country_using_date_index"] == rows["rare_country_using_eligible_indexes"]
        assert rows["month_aggregate"] == rows["month_rollup"]
        assert rows["full_period_aggregate"] == rows["full_period_rollup"]
        cursor.execute("SELECT VERSION()")
        report = {"mysql": cursor.fetchone()[0], "dataset": dataset, "scale": [raw, lines, orders],
                  "results": results, "matched_results": True}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({mode: {k: v for k, v in item.items() if k.endswith("ms") and k != "raw_ms"}
                      for mode, item in results.items()}, indent=2))


if __name__ == "__main__":
    main()
