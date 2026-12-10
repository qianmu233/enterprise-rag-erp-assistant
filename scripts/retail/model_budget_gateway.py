"""Loopback evaluation proxy restricted to DeepSeek chat completions and a fixed test model."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from check_api import settings

UPSTREAM = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
PEAK_INPUT = Decimal("0.30") / 1_000_000
PEAK_CACHED_INPUT = Decimal("0.006") / 1_000_000
PEAK_OUTPUT = Decimal("1.20") / 1_000_000
RETRYABLE = {429, 502, 503, 504}


class Ledger:
    def __init__(self, args):
        self.lock = Lock()
        self.calls = 0
        self.spent = Decimal(0)
        self.reserved = Decimal(0)
        self.args = args
        if args.output.exists() and args.output.stat().st_size:
            raise ValueError("Choose a fresh ledger path for each budget")

    def reserve(self, upper):
        with self.lock:
            if self.calls >= self.args.max_calls or self.spent + self.reserved + upper > self.args.max_usd:
                return None
            self.calls += 1
            self.reserved += upper
            return self.calls

    def complete(self, number, upper, status, elapsed, ttft, returned_model, usage, retry):
        usage = usage or {}
        incoming = int(usage.get("prompt_tokens", 0))
        output = int(usage.get("completion_tokens", 0))
        hit = min(incoming, int(usage.get("prompt_cache_hit_tokens", 0)))
        known = bool(usage)
        amount = (incoming - hit) * PEAK_INPUT + hit * PEAK_CACHED_INPUT + output * PEAK_OUTPUT
        with self.lock:
            self.reserved -= upper
            self.spent += amount if known else upper
            entry = {"at": datetime.now(timezone.utc).isoformat(), "attempt": number, "status": status,
                     "model": returned_model, "retry": retry, "input_tokens": incoming if known else None,
                     "output_tokens": output if known else None, "cached_input_tokens": hit if known else None,
                     "elapsed_ms": elapsed, "provider_first_content_ms": ttft,
                     "peak_price_estimate_usd": str(amount) if known else None,
                     "budget_charge_usd": str(amount if known else upper)}
            with self.args.output.open("a", encoding="utf-8") as output_file:
                output_file.write(json.dumps(entry) + "\n")


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def error(self, status, message):
        raw = json.dumps({"error": {"message": message, "type": "evaluation_gateway"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def read_payload(self):
        maximum = 196_608
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            if "Content-Length" in self.headers:
                raise ValueError("Ambiguous request length")
            body = bytearray()
            while True:
                count = int(self.rfile.readline(96).split(b";", 1)[0].strip(), 16)
                if count == 0:
                    if self.rfile.readline(4) != b"\r\n":
                        raise ValueError("Unexpected chunk trailer")
                    return bytes(body)
                if count < 0 or count + len(body) > maximum:
                    raise OverflowError()
                body.extend(self.rfile.read(count))
                if self.rfile.read(2) != b"\r\n":
                    raise ValueError("Invalid chunk delimiter")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= maximum:
            raise OverflowError()
        return self.rfile.read(length)

    def do_POST(self):
        if self.path not in {"/chat/completions", "/v1/chat/completions"}:
            return self.error(404, "Unknown evaluation route")
        try:
            payload = json.loads(self.read_payload())
            if not isinstance(payload.get("messages"), list):
                return self.error(400, "Invalid messages")
        except OverflowError:
            return self.error(413, "Evaluation request exceeds size bound")
        except (ValueError, TypeError, AttributeError):
            return self.error(400, "Invalid evaluation request")

        payload["model"] = MODEL
        payload["thinking"] = {"type": "disabled"}
        payload.pop("reasoning_effort", None)
        payload["max_tokens"] = min(payload.get("max_tokens") or self.server.ledger.args.max_output,
                                    self.server.ledger.args.max_output)
        payload["temperature"] = 0
        stream = payload.get("stream") is True
        if stream:
            payload["stream_options"] = {"include_usage": True}
        else:
            payload.pop("stream_options", None)
        body = json.dumps(payload, ensure_ascii=False).encode()
        upper = (len(body) + 512) * PEAK_INPUT + payload["max_tokens"] * PEAK_OUTPUT
        for retry in range(3):
            number = self.server.ledger.reserve(upper)
            if number is None:
                return self.error(429, "Configured evaluation budget or call limit reached")
            started = perf_counter()
            status, usage, first, model, transmitted = None, None, None, None, False
            try:
                request = Request(UPSTREAM, body, {"Authorization": "Bearer " + self.server.api_key,
                                                   "Content-Type": "application/json"})
                with urlopen(request, timeout=42) as response:
                    status = response.status
                    if not stream:
                        raw = response.read(1_500_000)
                        parsed = json.loads(raw)
                        usage, model = parsed.get("usage"), parsed.get("model")
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        transmitted = True
                        self.wfile.write(raw)
                    else:
                        self.send_response(status)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        transmitted = True
                        for line in response:
                            if line.startswith(b"data:") and line.strip() != b"data: [DONE]":
                                chunk = json.loads(line[5:])
                                usage = chunk.get("usage") or usage
                                model = chunk.get("model") or model
                                if first is None and any(choice.get("delta", {}).get("content")
                                                         for choice in chunk.get("choices", [])):
                                    first = (perf_counter() - started) * 1000
                            self.wfile.write(line)
                            self.wfile.flush()
                return
            except HTTPError as exc:
                status = exc.code
                if status not in RETRYABLE or retry == 2:
                    return self.error(status, "Provider request failed")
            except (OSError, URLError, ValueError):
                if transmitted:
                    return
                status = 502
                if retry == 2:
                    return self.error(status, "Provider connection failed")
            finally:
                self.server.ledger.complete(number, upper, status, (perf_counter() - started) * 1000,
                                            first, model, usage, retry)
            sleep(.6 * (2 ** retry))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/provider.jsonl"))
    parser.add_argument("--port", type=int, default=28087)
    parser.add_argument("--max-output", type=int, default=1_536)
    parser.add_argument("--max-calls", type=int, default=800)
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("2.00"))
    args = parser.parse_args()
    if not (256 <= args.max_output <= 8_192 and args.max_calls > 0 and args.max_usd > 0):
        parser.error("Invalid output, call or cost bound")
    key = settings(args.env_file).get("DEEPSEEK_API_KEY")
    if not key:
        parser.error("Set the authorized DeepSeek key in the project-local configuration")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Proxy) as server:
        server.api_key = key
        server.ledger = Ledger(args)
        print(f"Local evaluator running on port {args.port} with model {MODEL}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
