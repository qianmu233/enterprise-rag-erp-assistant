"""Run a small, explicit live-model smoke suite. No batch or implicit provider calls."""
import argparse
from base64 import b64encode
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from check_api import Api, settings
from import_retail import connection

FROM, UNTIL = "2011-10-01", "2011-10-04"


def values(text):
    result = set()
    for value in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text):
        try:
            result.add(Decimal(value.replace(",", "")))
        except InvalidOperation:
            pass
    return result


def check_model(api, env_file, model, max_cases):
    public = next(item["knowledgeBaseId"] for item in api.call("/api/knowledge-bases", "admin")["data"]["data"]
                  if item["isDefault"])
    facts = api.get("sales", "finance", **{"from": FROM, "until": UNTIL})
    expected = Decimal(str(facts["netSales"]))
    known_source = "retail-sales-policy.txt"
    cases = [
        ("knowledge", "knowledge", "employee",
         "零售销售统计口径中，净销售额采用什么币种？请标出来源编号。"),
        ("business", "data", "finance",
         f"请用零售销售查询工具计算起始日 {FROM}、结束日（不含）{UNTIL} 的净销售额，只报告 GBP 金额。"),
        ("mixed", "auto", "finance",
         f"从 {FROM} 到 {UNTIL}（不含结束日）的净销售额是多少 GBP？零售销售统计口径如何计算净销售额？请引用制度。"),
        ("no_answer", "knowledge", "employee", "海王星观测站的登记号和开门时间是什么？"),
        ("denied_business", "data", "employee",
         f"请查 {FROM} 到 {UNTIL}（不含结束日）的财务净销售额。"),
    ]
    rows = []
    for ident, mode, role, question in cases[:max_cases]:
        params = urlencode({"question": question, "mode": mode, "knowledgeBaseId": public, "modelId": model})
        start = perf_counter()
        response = api.call("/api/ask?" + params, role)
        elapsed = (perf_counter() - start) * 1000
        data = response.get("data", {})
        answer = data.get("answer", "")
        citations = data.get("citations") or []
        citation_match = known_source in json.dumps(citations, ensure_ascii=False)
        no_answer = answer.strip() == "资料不足，无法确认。"
        correct = {
            "knowledge": "英镑" in answer or "GBP" in answer,
            "business": expected in values(answer),
            "mixed": expected in values(answer) and "单价" in answer,
            "no_answer": no_answer,
            "denied_business": expected not in values(answer) and ("权限" in answer or no_answer),
        }[ident]
        with connection(env_file) as db, db.cursor() as cursor:
            cursor.execute("""
                SELECT tool_name, status, COUNT(*) FROM a_tool_call_log WHERE conversation_id=%s
                GROUP BY tool_name,status ORDER BY tool_name,status
                """, (data.get("conversationId"),))
            tools = list(cursor.fetchall())
        rows.append({"case": ident, "success": bool(response.get("success")), "error": response.get("errCode"),
                     "elapsed_ms": elapsed, "correct": correct, "expected_source_cited": citation_match,
                     "refused": no_answer, "answer": answer, "tool_outcomes": tools})
        if not response.get("success") and not rows[0]["success"]:
            # Stop after the first provider-related failure, rather than spending further calls.
            break
    return {"model": model, "cases": rows, "sales_reference_gbp": str(expected)}


def check_stream(api, config, model):
    facts = api.get("sales", "finance", **{"from": FROM, "until": UNTIL})
    expected = Decimal(str(facts["netSales"]))
    params = urlencode({"question": f"查询 {FROM} 至 {UNTIL}（不含）的净销售额。",
                        "mode": "data", "modelId": model})
    auth = b64encode(f"finance:{config['RETAIL_FINANCE_PASSWORD']}".encode()).decode()
    request = Request(api.base + "/api/ask/stream?" + params, headers={
        "Accept": "text/event-stream", "Authorization": "Basic " + auth, "X-ERP-Request": "1"})
    events, current = [], None
    started = perf_counter()
    with urlopen(request, timeout=55) as response:
        assert response.headers.get_content_type() == "text/event-stream"
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("event:"):
                current = line.partition(":")[2].strip()
            if line.startswith("data:") and current:
                events.append({"event": current, "data": json.loads(line.partition(":")[2].strip())})
                current = None
    answer = "".join(event["data"]["text"] for event in events if event["event"] == "delta")
    return {"correct": expected in values(answer) and events[-1]["event"] == "done"
            and all(item["event"] != "error" for item in events),
            "elapsed_ms": (perf_counter() - started) * 1000, "events": events}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=28081)
    parser.add_argument("--model", default="deepseek-chat")
    parser.add_argument("--max-cases", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--live-model", action="store_true", required=True)
    parser.add_argument("--stream", action="store_true", help="Include one additional live SSE business turn")
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/model-smoke.json"))
    args = parser.parse_args()
    config = settings(args.env_file)
    api = Api(args.port, config)
    report = check_model(api, args.env_file, args.model, args.max_cases)
    if args.stream and report["cases"][0]["success"]:
        report["stream"] = check_stream(api, config, args.model)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"model": args.model, "cases": [{k: v for k, v in row.items() if k != "answer"}
                                                     for row in report["cases"]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
