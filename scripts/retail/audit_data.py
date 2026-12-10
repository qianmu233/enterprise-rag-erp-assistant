"""Read actual MySQL table counts and reconcile them to the import manifests."""
import argparse
import json
from pathlib import Path

from import_retail import connection

TABLES = {
    "raw": "raw_rows", "line": "line_rows", "order": "order_rows", "product": "product_rows",
    "customer": "customer_rows", "inventory": None, "warehouse": None, "supplier": None, "purchase": None,
    "sales_daily": None,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/dataset-audit.json"))
    args = parser.parse_args()
    rows = []
    with connection(args.env_file) as db, db.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        version = cursor.fetchone()[0]
        cursor.execute("SELECT * FROM retail_dataset ORDER BY profile")
        names = [column[0] for column in cursor.description]
        manifests = [dict(zip(names, row)) for row in cursor.fetchall()]
        for record in manifests:
            ident = record["id"]
            counts = {}
            for table, field in TABLES.items():
                cursor.execute(f"SELECT COUNT(*) FROM retail_{table} WHERE dataset_id=%s", (ident,))
                counts[table] = cursor.fetchone()[0]
                if field and counts[table] != record[field]:
                    raise ValueError(f"{ident}: {table} does not match import manifest")
            cursor.execute("""
                SELECT disposition, COUNT(*) FROM retail_raw WHERE dataset_id=%s GROUP BY disposition
                """, (ident,))
            counts["dispositions"] = dict(cursor.fetchall())
            if counts["dispositions"].get("duplicate", 0) != record["duplicate_rows"]:
                raise ValueError(f"{ident}: duplicate counts differ")
            rows.append({"manifest": record, "actual": counts})
    report = {"mysql": version, "datasets": rows}
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"mysql": version, "manifests": len(rows), "verified": True}))


if __name__ == "__main__":
    main()
