"""Start transient instances for the three data presets, then verify the enabled product cache."""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from benchmark_cache_round2 import app
from check_api import run, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--jar", type=Path, default=Path("target/spring-ai-rag-demo-0.0.1-SNAPSHOT.jar"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/profiles.json"))
    parser.add_argument("--port", type=int, default=28085)
    args = parser.parse_args()
    config = settings(args.env_file)
    outcomes = []
    for preset, expected in [("demo", 2380), ("test", 100018), ("full", 1067371)]:
        with app(args.jar, config, args.port, "optimized", "accept-" + uuid4().hex[:12],
                 args.output.parent / f"start-{preset}.log", enabled=(preset == "full"), profile=preset) as api:
            dataset = api.get("dataset", "admin")
            assert dataset["profile"] == preset and dataset["raw_rows"] == expected
            data = {"profile": preset, "raw": dataset["raw_rows"], "lines": dataset["line_rows"], "started": True}
            if preset == "full":
                data["alternate_product_cache_regression"] = run(api, args.env_file, expect_product_cache=True)
            outcomes.append(data)
    args.output.write_text(json.dumps(outcomes, indent=2, default=str), encoding="utf-8")
    print([(row["profile"], row["raw"]) for row in outcomes], flush=True)


if __name__ == "__main__":
    main()
