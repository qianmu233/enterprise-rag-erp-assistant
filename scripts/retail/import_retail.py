"""Convert the official workbook and publish a versioned Online Retail II dataset in MySQL."""
import argparse
from contextlib import ExitStack
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import file_digest
import json
import os
from pathlib import Path
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

from openpyxl import load_workbook

SOURCE = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
HEADERS = ("Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country")
SIZES = {"demo": 2_000, "test": 100_000, "full": None}
SCHEMA = Path(__file__).resolve().parents[2] / "src/main/resources/db/retail/schema.sql"
TABLES = {
    "raw": ("source_row,invoice,stock_code,description,quantity,invoice_date,unit_price,customer_code,country,"
            "disposition,original", "raw_rows"),
    "customer": ("code", "customer_rows"),
    "product": ("sku,name", "product_rows"),
    "order": ("id,invoice,order_date,country,customer_code,cancelled", "order_rows"),
    "line": ("source_row,order_id,sku,quantity,unit_price", "line_rows"),
}


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def download(path):
    if path.is_file():
        if digest(path) != SHA256:
            raise ValueError(f"Unexpected SHA-256 for {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        temporary = Path(target.name)
        try:
            with urlopen(SOURCE, timeout=90) as source:
                while block := source.read(1024 * 1024):
                    target.write(block)
            target.close()
            if digest(temporary) != SHA256:
                raise ValueError("Unexpected SHA-256 for downloaded archive")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def text(value, limit):
    value = str(value if value is not None else "").strip()
    if len(value) > limit:
        raise ValueError("field exceeds schema limit")
    return value or None


def clean(row):
    invoice, sku, description, quantity, date, price, customer, country = row
    invoice, sku = text(invoice, 32), text(sku, 32)
    description = text(description, 512)
    country = text(country, 80)
    if not invoice or not sku or not country or not isinstance(date, datetime):
        raise ValueError("missing required invoice, sku, date or country")
    quantity_int = int(quantity)
    price = Decimal(str(price)).normalize()
    if (quantity_int != quantity or not -(2**31) <= quantity_int < 2**31
            or not price.is_finite() or abs(price) >= 10**12 or price.as_tuple().exponent < -6):
        raise ValueError("invalid quantity or price precision")
    customer = text(int(customer) if isinstance(customer, float) and customer.is_integer() else customer, 32)
    return invoice, sku, description, quantity_int, date, price, customer, country


def tsv(target, row):
    def field(value):
        if value is None:
            return r"\N"
        return (str(value).replace("\\", "\\\\").replace("\t", "\\t")
                .replace("\r", "\\r").replace("\n", "\\n").replace("\0", "\\0"))

    target.write("\t".join(map(field, row)) + "\n")


def stage(archive, root, profile, sha):
    source_rows = raw_rows = valid_rows = duplicate_rows = 0
    products, orders, customers, keys, selected = {}, {}, set(), set(), set()
    limit = SIZES[profile]
    with ZipFile(archive) as zipped, ExitStack() as stack:
        workbook_path = root / "source.xlsx"
        with zipped.open("online_retail_II.xlsx") as source, workbook_path.open("wb") as target:
            while block := source.read(1024 * 1024):
                target.write(block)
        workbook = load_workbook(workbook_path, read_only=True, data_only=True)
        stack.callback(workbook.close)
        files = {table: stack.enter_context((root / f"{table}.tsv").open("w", encoding="utf-8", newline="\n"))
                 for table in TABLES}
        for sheet in workbook:
            rows = sheet.values
            if tuple(next(rows)) != HEADERS:
                raise ValueError(f"Unexpected schema in {sheet.title}")
            for row in rows:
                source_rows += 1
                invoice = str(row[0] if row[0] is not None else "").strip()
                if limit is not None:
                    if source_rows <= limit and invoice:
                        selected.add(invoice)
                    elif source_rows > limit and invoice not in selected:
                        continue
                raw_rows += 1
                try:
                    entry = clean(row)
                except (ValueError, TypeError, InvalidOperation, OverflowError):
                    entry = (None,) * len(HEADERS)
                    disposition = "invalid"
                else:
                    valid_rows += 1
                    if entry in keys:
                        duplicate_rows += 1
                        disposition = "duplicate"
                    else:
                        keys.add(entry)
                        disposition = "valid"
                        invoice, sku, description, quantity, date, price, customer, country = entry
                        if customer:
                            customers.add(customer)
                        if description or sku not in products:
                            products[sku] = description or sku
                        order = orders.setdefault(invoice, (source_rows, invoice, date, country,
                                                           customer, invoice.upper().startswith("C")))
                        tsv(files["line"], (source_rows, order[0], sku, quantity, price))
                original = json.dumps(row, ensure_ascii=False, default=str, allow_nan=False)
                tsv(files["raw"], (source_rows, *entry, disposition, original))
        for sku, name in sorted(products.items()):
            tsv(files["product"], (sku, name))
        for code in sorted(customers):
            tsv(files["customer"], (code,))
        for order in orders.values():
            tsv(files["order"], (*order[:-1], int(order[-1])))
    workbook_path.unlink()
    return {"id": f"uci-v1-{profile}-{sha[:16]}", "profile": profile, "source_sha256": sha,
            "source_rows": source_rows, "raw_rows": raw_rows, "valid_rows": valid_rows,
            "duplicate_rows": duplicate_rows, "line_rows": valid_rows - duplicate_rows,
            "product_rows": len(products), "order_rows": len(orders), "customer_rows": len(customers)}


def connection(env_file, local_infile=False):
    import pymysql

    settings = dict(os.environ)
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            if line and not line.startswith("#"):
                key, value = line.split("=", 1)
                settings.setdefault(key, value)
    return pymysql.connect(host="127.0.0.1", port=int(settings.get("RETAIL_MYSQL_PORT", 23306)),
                           user=settings.get("ERP_DB_USER", "root"), password=settings["ERP_DB_PASSWORD"],
                           database="erp", charset="utf8mb4", local_infile=local_infile, read_timeout=300)


def ensure_schema(cursor):
    for statement in SCHEMA.read_text(encoding="utf-8").split(";"):
        if statement.strip():
            cursor.execute(statement)


def ensure_daily(cursor, dataset):
    cursor.execute("SELECT EXISTS(SELECT 1 FROM retail_sales_daily WHERE dataset_id=%s)", (dataset,))
    if cursor.fetchone()[0]:
        return
    cursor.execute("""
        INSERT INTO retail_sales_daily (dataset_id, sale_date, net_units, net_gbp, invoice_count)
        SELECT o.dataset_id, DATE(o.order_date), SUM(l.quantity), SUM(l.quantity*l.unit_price), COUNT(DISTINCT o.id)
        FROM retail_order o JOIN retail_line l ON l.dataset_id=o.dataset_id AND l.order_id=o.id
        WHERE o.dataset_id=%s GROUP BY o.dataset_id, DATE(o.order_date)
        """, (dataset,))


def backfill(db, dataset):
    with db.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 20)", (dataset,))
        if cursor.fetchone()[0] != 1:
            raise TimeoutError("Another import is holding the lock")
        try:
            ensure_daily(cursor, dataset)
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            cursor.execute("DO RELEASE_LOCK(%s)", (dataset,))


def publish(db, directory, data):
    dataset = data["id"]
    with db.cursor() as cursor:
        ensure_schema(cursor)
        cursor.execute("SELECT GET_LOCK(%s, 20)", (dataset,))
        if cursor.fetchone()[0] != 1:
            raise TimeoutError("Another import is holding the lock")
        try:
            cursor.execute("SELECT line_rows FROM retail_dataset WHERE id=%s", (dataset,))
            if cursor.fetchone():
                ensure_daily(cursor, dataset)
                db.commit()
                return "already imported"
            columns = ", ".join(data)
            markers = ", ".join(["%s"] * len(data))
            cursor.execute(f"INSERT INTO retail_dataset ({columns}) VALUES ({markers})", tuple(data.values()))
            for table, (fields, expected) in TABLES.items():
                file = (directory / f"{table}.tsv").resolve().as_posix()
                count = cursor.execute(
                    f"LOAD DATA LOCAL INFILE %s INTO TABLE retail_{table} CHARACTER SET utf8mb4 "
                    f"({fields}) SET dataset_id=%s", (file, dataset))
                cursor.execute("SHOW WARNINGS LIMIT 5")
                warnings = cursor.fetchall()
                if warnings or count != data[expected]:
                    raise RuntimeError(f"{table}: {count} rows, expected {data[expected]}, warnings {warnings}")
            cursor.executemany("INSERT INTO retail_warehouse VALUES (%s,%s,%s)",
                               [(dataset, ix, f"SIM Warehouse {ix:02}") for ix in range(1, 4)])
            cursor.executemany("INSERT INTO retail_supplier VALUES (%s,%s,%s)",
                               [(dataset, ix, f"SIM Supplier {ix:02}") for ix in range(1, 13)])
            cursor.execute("""
                INSERT INTO retail_inventory (dataset_id, warehouse_id, sku, on_hand, reorder_point)
                SELECT p.dataset_id, w.id, p.sku, MOD(CRC32(CONCAT(p.sku, ':', w.id)), 161), 20
                FROM retail_product p JOIN retail_warehouse w ON p.dataset_id=w.dataset_id
                WHERE p.dataset_id=%s
                """, (dataset,))
            cursor.execute("""
                INSERT INTO retail_purchase
                SELECT dataset_id, ROW_NUMBER() OVER (ORDER BY warehouse_id, sku), warehouse_id,
                       1+MOD(CRC32(sku),12), sku, '2011-12-10', 40+reorder_point-on_hand
                FROM retail_inventory WHERE dataset_id=%s AND on_hand<reorder_point
                """, (dataset,))
            ensure_daily(cursor, dataset)
            db.commit()
            return "imported"
        except BaseException:
            db.rollback()
            raise
        finally:
            cursor.execute("DO RELEASE_LOCK(%s)", (dataset,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=SIZES, default="full")
    parser.add_argument("--archive", type=Path, default=Path(".local/datasets/online-retail-ii.zip"))
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    args = parser.parse_args()
    download(args.archive)
    dataset = f"uci-v1-{args.profile}-{SHA256[:16]}"
    with connection(args.env_file, local_infile=True) as db, db.cursor() as cursor:
        ensure_schema(cursor)
        cursor.execute("SELECT id FROM retail_dataset WHERE id=%s", (dataset,))
        if cursor.fetchone():
            backfill(db, dataset)
            print(json.dumps({"id": dataset, "status": "already imported"}))
            return
        with tempfile.TemporaryDirectory(prefix=f"{args.profile}-", dir=args.archive.parent) as staging:
            root = Path(staging)
            data = stage(args.archive, root, args.profile, SHA256)
            data["status"] = publish(db, root, data)
            print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
