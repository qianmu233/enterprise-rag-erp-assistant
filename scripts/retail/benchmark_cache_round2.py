"""Measure backend and client timings under the same authorized HTTP request populations."""
import argparse
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from hashlib import sha256
import http.client
import json
from pathlib import Path
import os
import subprocess
from threading import local
from time import monotonic, perf_counter, sleep
from urllib.parse import urlencode
from uuid import uuid4

import psutil
import redis

from benchmark_sql import summary
from check_api import Api, settings
from import_retail import connection

ROLES = ("employee", "finance", "warehouse", "admin")
FILTERS = ("2011-10-01", "2011-10-09")


def samples(env_file, dataset):
    with connection(env_file) as db, db.cursor() as cur:
        cur.execute("""
            SELECT sku FROM retail_product WHERE dataset_id=%s AND sku REGEXP '^[0-9][A-Za-z0-9]{4,12}$'
            ORDER BY sku LIMIT 18 OFFSET 120
            """, (dataset,))
        skus = [row[0] for row in cur.fetchall()]
    def url(index, sku=None):
        start = date(2011, 10, 1) + timedelta(days=index)
        query = {"from": start.isoformat(), "until": (start + timedelta(days=8)).isoformat()}
        if sku:
            query["sku"] = sku
        return "/api/retail/sales/products?" + urlencode(query)
    return {
        "product_spread": [("/api/retail/products/" + sku, ROLES[ix % 4], 200) for ix, sku in enumerate(skus)],
        "product_hot": [("/api/retail/products/" + skus[0], role, 200) for role in ROLES],
        "sku_repeated": [(url(ix, sku), "finance" if ix % 2 else "admin", 200) for ix, sku in enumerate(skus[:4])],
        "ranking": [(url(ix), ("finance", "admin")[ix % 2], 200) for ix in range(2)],
    }


def mysql_snapshot(env_file):
    with connection(env_file) as db, db.cursor() as cur:
        cur.execute("""
            SELECT DIGEST, LEFT(DIGEST_TEXT, 1000), COUNT_STAR, SUM_TIMER_WAIT, SUM_ROWS_EXAMINED
            FROM performance_schema.events_statements_summary_by_digest
            WHERE SCHEMA_NAME='erp' AND (DIGEST_TEXT LIKE '%retail_product%'
              OR DIGEST_TEXT LIKE '%retail_line%' OR DIGEST_TEXT LIKE '%retail_account%'
              OR DIGEST_TEXT LIKE '%retail_dataset%')
            """)
        return {digest: {"sql": sql, "count": count, "ms": total / 1e9, "rows": rows}
                for digest, sql, count, total, rows in cur.fetchall() if digest}


def mysql_diff(before, after):
    result = []
    for key, data in after.items():
        previous = before.get(key, {"count": 0, "ms": 0, "rows": 0})
        if (count := data["count"] - previous["count"]) > 0:
            result.append({"sql": data["sql"], "count": count, "mean_ms": (data["ms"] - previous["ms"]) / count,
                           "rows": data["rows"] - previous["rows"]})
    return result


def redis_diff(before, after):
    report = {}
    for name in ("cmdstat_get", "cmdstat_mget", "cmdstat_set", "cmdstat_eval"):
        sample, previous = after.get(name, {}), before.get(name, {})
        count = sample.get("calls", 0) - previous.get("calls", 0)
        if count:
            report[name] = {"calls": count,
                            "mean_engine_ms": (sample["usec"] - previous.get("usec", 0)) / count / 1000}
    return report


def timer_diff(before, after):
    report = {}
    for key, stage in after["timers"].items():
        previous = before["timers"].get(key, {"count": 0, "totalMs": 0})
        if (count := stage["count"] - previous["count"]) > 0:
            report[key] = {"count": count, "mean_ms": (stage["totalMs"] - previous["totalMs"]) / count}
    return report


@contextmanager
def app(jar, config, port, mode, namespace, log_file, enabled=True, profile="full"):
    env = dict(os.environ)
    env.update({key: val for key, val in config.items()
                if key.startswith(("ERP_", "POSTGRES_", "RETAIL_")) and "API_KEY" not in key})
    env.pop("DEEPSEEK_API_KEY", None)
    env.update({"RETAIL_HTTP_PORT": str(port), "RETAIL_CACHE_MODE": mode, "RETAIL_CACHE_NAMESPACE": namespace,
                "RETAIL_CACHE_ENABLED": "true", "RETAIL_CACHE_PRODUCT": str(enabled).lower(),
                "RETAIL_CACHE_SKU_SALES": str(enabled).lower(),
                "RETAIL_DATASET_PROFILE": profile, "RETAIL_HYBRID_SEARCH": "false",
                "JAVA_TOOL_OPTIONS": "-XX:ActiveProcessorCount=4"})
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    api = Api(port, config)
    with log_file.open("wb") as out:
        task = subprocess.Popen(["java", "-jar", str(jar), "--spring.profiles.active=retail"], env=env,
                                stdout=out, stderr=subprocess.STDOUT, creationflags=flags)
        try:
            deadline = monotonic() + 80
            while monotonic() < deadline and task.poll() is None:
                try:
                    if api.get("me", "admin")["role"] == "ADMIN":
                        break
                except (OSError, AssertionError, ValueError):
                    sleep(.4)
            else:
                raise RuntimeError(f"Experiment service not available; check {log_file}")
            yield api
        finally:
            if task.poll() is None:
                task.terminate()
                try:
                    task.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    task.kill()
                    task.wait(timeout=10)


class Requests:
    def __init__(self, port, config):
        self.port, self.config = port, config
        self.clients = local()

    def send(self, sample):
        path, role, expected_status = sample
        connection = getattr(self.clients, "connection", None)
        if connection is None:
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=50)
            self.clients.connection = connection
        auth = b64encode((role + ":" + self.config["RETAIL_" + role.upper() + "_PASSWORD"]).encode()).decode()
        start = perf_counter()
        connection.request("GET", path, headers={"Authorization": "Basic " + auth, "X-ERP-Request": "1"})
        response = connection.getresponse()
        first_bytes = (perf_counter() - start) * 1000
        raw = response.read()
        done = perf_counter()
        assert response.status == expected_status, (path, role, response.status)
        structure = json.loads(raw)
        parsed = perf_counter()
        return {"path": path, "role": role, "http": response.status, "bytes": len(raw),
                "hash": sha256(json.dumps(structure, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                "first_bytes_ms": first_bytes, "transfer_ms": (done - start) * 1000,
                "client_decode_ms": (parsed - done) * 1000, "ms": (parsed - start) * 1000}


def clear_keys(client, namespace):
    if not namespace.startswith("r2-") or len(namespace) != 15 or not namespace[3:].isalnum():
        raise ValueError("Expected an isolated random benchmarking namespace")
    keys = list(client.scan_iter(f"erp:retail:{namespace}:*"))
    if keys:
        client.unlink(*keys)


def stage(args, api, client, namespace, mode, name, requests, workers, refs):
    eligible = list(dict.fromkeys(requests))
    proxy = Requests(int(api.base.rsplit(":", 1)[1]), api.config)
    # Auth and JDBC have an identical warm-up. Cold cache state is reset only in the owned namespace.
    with ThreadPoolExecutor(max_workers=workers) as threads:
        list(threads.map(proxy.send, eligible))
        if mode == "B":
            clear_keys(client, namespace)
        before_stats = api.get("cache", "admin")
        before = api.get("admin/performance", "admin")
        process = psutil.Process(before["pid"])
        rss_before = process.memory_info().rss
        redis_before = client.info("commandstats")
        db_before = mysql_snapshot(args.env_file)
        started = perf_counter()
        details = list(threads.map(proxy.send, requests))
        elapsed = perf_counter() - started
        db_after = mysql_snapshot(args.env_file)
        redis_after = client.info("commandstats")
        after = api.get("admin/performance", "admin")
        after_stats = api.get("cache", "admin")
    for row in details:
        identity = (row["path"], row["role"])
        previous = refs.setdefault(identity, row["hash"])
        if row["hash"] != previous:
            raise RuntimeError(f"Response mismatch across variants for {identity}")
    route = "product" if name.startswith("product") else "sales"
    timers = timer_diff(before, after)
    server = timers["retail.http." + route]["mean_ms"]
    return {"http": summary([row["ms"] for row in details], elapsed),
            "cpu_seconds": (after["cpuNanos"] - before["cpuNanos"]) / 1e9,
            "cpu_core_equivalent_pct": (after["cpuNanos"] - before["cpuNanos"]) / 1e7 / elapsed,
            "rss_bytes_before": rss_before, "rss_bytes_after": process.memory_info().rss,
            "heap_bytes": after["heapBytes"], "pool": after["pool"],
            "network_and_http_client_residual_mean_ms":
                sum(row["transfer_ms"] for row in details) / len(details) - server,
            "timers": timers, "server_timer_snapshot": after["timers"], "mysql": mysql_diff(db_before, db_after),
            "redis_server": redis_diff(redis_before, redis_after),
            "cache": {k: after_stats[k] - before_stats[k] for k in before_stats},
            "cache_payload": {k: after["payload"][k] - before["payload"][k] for k in ("count", "bytes")},
            "raw": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/cache.jsonl"))
    parser.add_argument("--jar", type=Path, default=Path(".local/round2/experiment.jar"))
    parser.add_argument("--port", type=int, default=28083)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--workers", type=int, nargs="+", default=(1, 4, 10, 50))
    parser.add_argument("--min-samples", type=int, default=14)
    parser.add_argument("--dataset", default="uci-v1-full-572e36277c2390fb")
    args = parser.parse_args()
    config = settings(args.env_file)
    client = redis.Redis(host="127.0.0.1", port=int(config.get("RETAIL_REDIS_PORT", 26379)), socket_timeout=5)
    workloads = samples(args.env_file, args.dataset)
    refs = {}
    with args.output.open("x", encoding="utf-8") as result:
        for rep in range(args.rounds):
            variants = [("off", ("A",)), ("original", ("B", "C")), ("optimized", ("D",))]
            variants = variants[rep % len(variants):] + variants[:rep % len(variants)]
            for mode, stages in variants:
                namespace = "r2-" + uuid4().hex[:12]
                log = args.output.parent / f"cache-{rep + 1}-{mode}.log"
                try:
                    with app(args.jar, config, args.port, mode, namespace, log) as api:
                        assert api.get("dataset", "admin")["id"] == args.dataset
                        proxy = Requests(args.port, config)
                        with ThreadPoolExecutor(max_workers=4) as workers:
                            list(workers.map(proxy.send, [workloads["ranking"][0]] * 4))
                        proxy.send((workloads["ranking"][0][0], "employee", 403))
                        for concurrency in args.workers:
                            for name, population in workloads.items():
                                requests = [population[i % len(population)]
                                            for i in range(max(args.min_samples, concurrency))]
                                for variant in stages:
                                    report = stage(args, api, client, namespace,
                                                   variant, name, requests, concurrency, refs)
                                    result.write(json.dumps({"r": rep + 1, "mode": variant,
                                        "workers": concurrency, "workload": name, **report}) + "\n")
                                    result.flush()
                            print(f"round={rep + 1} modes={stages} concurrency={concurrency}", flush=True)
                finally:
                    clear_keys(client, namespace)


if __name__ == "__main__":
    main()
