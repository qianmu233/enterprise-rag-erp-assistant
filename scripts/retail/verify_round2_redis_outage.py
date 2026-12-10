"""Stop and restore only the dedicated retail Redis container around a cache fallback read."""
import argparse
import json
from pathlib import Path
import subprocess
from time import monotonic, sleep

import redis

from check_api import Api, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/redis-outage.json"))
    parser.add_argument("--port", type=int, default=28080)
    args = parser.parse_args()
    config = settings(args.env_file)
    api = Api(args.port, config)
    redis_client = redis.Redis(host="127.0.0.1", port=int(config.get("RETAIL_REDIS_PORT", 26379)), socket_timeout=1)
    docker = ["docker", "compose", "--project-name", "enterprise-retail-upgrade", "--env-file", str(args.env_file),
              "-f", "deploy/retail-compose.yml"]
    params = {"from": "2011-10-01", "until": "2011-10-09"}
    expected = api.get("sales/products", "finance", **params)
    warmed = api.get("sales/products", "finance", **params)
    assert warmed == expected and len(expected["rows"]) == 10
    before = api.get("cache", "admin")
    assert redis_client.ping()
    subprocess.run([*docker, "stop", "redis"], check=True)
    try:
        try:
            redis_client.ping()
        except redis.RedisError:
            pass
        else:
            raise RuntimeError("Redis still reachable")
        fallback = api.get("sales/products", "finance", **params)
        after = api.get("cache", "admin")
        assert fallback == expected and after["failures"] > before["failures"]
    finally:
        subprocess.run([*docker, "start", "redis"], check=True)
    deadline = monotonic() + 30
    while True:
        try:
            assert redis_client.ping()
            break
        except redis.RedisError:
            if monotonic() >= deadline:
                raise
            sleep(.25)
    assert api.get("sales/products", "finance", **params) == expected
    report = {"project": "enterprise-retail-upgrade", "workload": "ranked SKU sale aggregates",
              "response_rows": len(expected["rows"]), "fallback_equals_healthy": True,
              "before": before, "during": after, "redis_restored": True}
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
