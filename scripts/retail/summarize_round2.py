"""Summarize raw experiment records and recover citation evidence from stored conversations."""
import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
from statistics import fmean, median

from import_retail import connection


def lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def pct(samples, percentile):
    if not samples:
        return None
    samples = sorted(samples)
    position = (len(samples) - 1) * percentile
    index = int(position)
    return samples[index] + (samples[min(index + 1, len(samples) - 1)] - samples[index]) * (position - index)


def recover_citations(rows, env_file):
    updated = 0
    with connection(env_file) as db, db.cursor() as cursor:
        for row in rows:
            case = row["case"]
            expected = set(case["expected_sources"])
            if not expected or all("citations" in run for run in row["runs"].values()):
                continue
            cursor.execute("""
                SELECT a.conversation_id, a.content, a.rag_citations FROM a_chat_message u
                JOIN a_chat_message a ON u.conversation_id=a.conversation_id AND a.role='assistant'
                WHERE u.ent_code='ENT001' AND u.role='user' AND u.user_id=%s
                  AND u.content=%s AND u.mode=%s AND a.knowledge_base_id=%s ORDER BY a.id
                """, ("retail-" + case["role"], case["question"], case["mode"], case["knowledgeBaseId"]))
            records = list(cursor.fetchall())
            # The two runs for each case were executed sequentially in the recorded alternating order.
            if len(records) != 2:
                raise ValueError(f"{case['id']} cannot be matched unambiguously ({len(records)} records)")
            for run, (conversation, answer, payload) in zip(row["runs"].values(), records):
                if run["answer"] != answer:
                    raise ValueError(f"{case['id']} answer does not match the stored turn")
                items = json.loads(payload) if payload else []
                sources = sorted({item["source"] for item in items})
                run.update({"citations": items, "conversationId": conversation, "citation_sources": sources,
                            "citation_recall": len(expected.intersection(sources)) / len(expected),
                            "citation_precision": len(expected.intersection(sources)) / len(sources)
                            if sources else None})
                updated += 1
    return updated


def summaries(rows):
    result = {}
    for mode in ("vector", "hybrid"):
        groups = {}
        for kind, count in Counter(row["case"]["kind"] for row in rows).items():
            matches = [row for row in rows if row["case"]["kind"] == kind]
            group = [row["runs"][mode] for row in matches]
            nums = [run["numeric_correct"] for run in group if run.get("numeric_correct") is not None]
            cites = [run["citation_recall"] for run in group if run.get("citation_recall") is not None]
            precision = [run["citation_precision"] for run in group if run.get("citation_precision") is not None]
            tools = Counter((item[0], item[1]) for run in group for item in run.get("tools", ()))
            groups[kind] = {"cases": count, "successful": sum(r["success"] for r in group),
                            "deterministic_correct": sum(r.get("answer_correct") is True for r in group),
                            "semantic_pending": sum(r.get("semantic_review") == "pending" for r in group),
                            "numeric_correct": sum(nums), "numeric_eligible": len(nums),
                            "citation_recall": fmean(cites) if cites else None,
                            "citation_complete": sum(value == 1 for value in cites),
                            "citation_precision_among_replies_with_citations": fmean(precision) if precision else None,
                            "cue_complete": sum(bool(q["case"]["fact_cues"]) and
                                set(r["cues_matched"]) == set(q["case"]["fact_cues"]) for q, r in zip(matches, group)),
                            "p50_ms": pct([r["latency_ms"] for r in group], .5),
                            "p95_ms": pct([r["latency_ms"] for r in group], .95),
                            "tools": {"/".join(key): value for key, value in tools.items()}}
        all_runs = [row["runs"][mode] for row in rows]
        stream = [r for r in all_runs if r["first_sse_delta_ms"] is not None]
        groups["all"] = {"case_count": len(all_runs), "http_success": sum(r["success"] for r in all_runs),
                         "p95_ms": pct([r["latency_ms"] for r in all_runs], .95),
                         "sse_attempts_with_answer": len(stream),
                         "sse_complete": sum(r["sse_events"].count("done") == 1 for r in stream),
                         "first_sse_delta_p95_ms": pct([r["first_sse_delta_ms"] for r in stream], .95)}
        result[mode] = groups
    return result


def retrieval_summary(rows):
    result = {}
    for mode in ("vector", "hybrid"):
        retrieval = [row["runs"][mode] for row in rows if row["runs"][mode] is not None]
        recall = [run["recall5"] for run in retrieval if run["recall5"] is not None]
        negatives = [row["runs"][mode] for row in rows if row["case"]["kind"] == "no_answer"]
        result[mode] = {"recall5": fmean(recall), "relevant_cases": len(recall),
                        "negative_nonempty": sum(row["contexts"] > 0 for row in negatives),
                        "negative_cases": len(negatives), "p95_ms": pct([r["latency_ms"] for r in retrieval], .95)}
    return result


def provider_summary(rows):
    active = [row for row in rows if row["input_tokens"] is not None]
    return {"attempts": len(rows), "statuses": dict(Counter(row["status"] for row in rows)),
            "model_ids": sorted({row["model"] for row in active if row["model"]}),
            "input_tokens": sum(row["input_tokens"] for row in active),
            "cached_input_tokens": sum(row["cached_input_tokens"] for row in active),
            "output_tokens": sum(row["output_tokens"] for row in active),
            "billing_estimate_peak_usd": str(sum(Decimal(row["peak_price_estimate_usd"]) for row in active)),
            "input_output_without_cache_peak_usd": str(sum(
                (Decimal(row["input_tokens"]) * Decimal("0.30") +
                 Decimal(row["output_tokens"]) * Decimal("1.20")) / 1_000_000 for row in active)),
            "retries": sum(row["retry"] > 0 for row in rows),
            "provider_p95_ms": pct([row["elapsed_ms"] for row in active], .95),
            "provider_first_content_p95_ms": pct([row["provider_first_content_ms"] for row in active
                                                  if row["provider_first_content_ms"] is not None], .95)}


def cache_summary(rows):
    result = {}
    for key in sorted({(r["workload"], r["workers"], r["mode"]) for r in rows}):
        windows = [r for r in rows if (r["workload"], r["workers"], r["mode"]) == key]
        result["/".join(map(str, key))] = {
            "rounds": len(windows),
            "http_p95_median_ms": median(r["http"]["p95_ms"] for r in windows),
            "http_p99_median_ms": median(r["http"]["p99_ms"] for r in windows),
            "qps_median": median(r["http"]["qps"] for r in windows),
            "cache_hits": sum(r["cache"]["hits"] for r in windows),
            "cache_misses": sum(r["cache"]["misses"] for r in windows),
            "cache_failures": sum(r["cache"]["failures"] for r in windows),
            "mean_payload_bytes": total / number if (number := sum(r["cache_payload"]["count"] for r in windows))
            and (total := sum(r["cache_payload"]["bytes"] for r in windows)) else 0,
            "median_stage_means": {tag: median(r["timers"][tag]["mean_ms"] for r in windows if tag in r["timers"])
                                  for tag in sorted({name for r in windows for name in r["timers"]})},
            "median_cpu_core_equivalent_pct": median(r["cpu_core_equivalent_pct"] for r in windows),
            "median_rss_mib": median(r["rss_bytes_after"] / 2**20 for r in windows),
            "median_client_network_residual_ms": median(r["network_and_http_client_residual_mean_ms"] for r in windows),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path(".local/round2"))
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--recover-citations", action="store_true")
    args = parser.parse_args()
    report = {}
    for stage in ("smoke", "test"):
        rows = lines(args.dir / f"live-{stage}.jsonl")
        if args.recover_citations:
            recovered = recover_citations(rows, args.env_file)
            print(stage, "matched citation snapshots", recovered)
        with (args.dir / f"live-{stage}-verified.jsonl").open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        report[stage] = summaries(rows)
    report["provider"] = provider_summary(lines(args.dir / "provider.jsonl"))
    report["retail_retrieval"] = retrieval_summary(lines(args.dir / "retail-retrieval.jsonl"))
    if (args.dir / "cache.jsonl").exists():
        report["cache"] = cache_summary(lines(args.dir / "cache.jsonl"))
    (args.dir / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
