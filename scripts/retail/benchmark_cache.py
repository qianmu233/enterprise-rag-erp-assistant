"""Compare direct, cold, and hot product endpoints against the same MySQL data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from time import perf_counter
from urllib.parse import quote

from benchmark_sql import summary
from check_api import Api, settings
from import_retail import connection


def sample(api, skus, workers):
    def call(sku):
        start = perf_counter()
        detail = api.get("products/" + quote(sku, safe=""), "employee")
        assert detail["sku"] == sku
        return (perf_counter() - start) * 1000

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        samples = list(executor.map(call, skus))
    return summary(samples, perf_counter() - start)


def counts(api):
    return api.get("cache", "admin")


def delta(before, after):
    return {key: after[key] - before[key] for key in before}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cached-port", type=int, default=28080)
    parser.add_argument("--direct-port", type=int, default=28082)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/cache-comparison.json"))
    parser.add_argument("--offset", type=int, default=230)
    args = parser.parse_args()
    config = settings(args.env_file)
    direct, cached = Api(args.direct_port, config), Api(args.cached_port, config)
    d = cached.get("dataset", "employee")
    assert direct.get("dataset", "employee")["id"] == d["id"]
    with connection(args.env_file) as db, db.cursor() as cursor:
        cursor.execute("""
            SELECT sku FROM retail_product WHERE dataset_id=%s AND sku REGEXP '^[A-Za-z0-9][A-Za-z0-9._-]*$'
            ORDER BY sku LIMIT 80 OFFSET %s
            """, (d["id"], args.offset))
        products = [sku for sku, in cursor]
    assert len(products) == 80
    results = {}
    for workers, skus in [(1, products[:40]), (4, products[40:])]:
        direct.get("products/" + quote(skus[0], safe=""), "employee")
        before = counts(cached)
        results[str(workers)] = {
            "direct": sample(direct, skus, workers),
            "cold": sample(cached, skus, workers),
            "hot": sample(cached, skus, workers),
        }
        after = counts(cached)
        observed = delta(before, after)
        assert observed["misses"] == len(skus) and observed["hits"] == len(skus), observed
        results[str(workers)]["observed_cache"] = observed
    args.output.write_text(json.dumps({"dataset": d["id"], "results": results}, indent=2), encoding="utf-8")
    print(json.dumps({w: {stage: {k: v for k, v in values.items() if k != "raw_ms"}
                          for stage, values in window.items()} for w, window in results.items()}, indent=2))


if __name__ == "__main__":
    main()
