"""Import the project-authored retail policies through the managed knowledge API."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

from check_api import Api, settings

POLICY = Path(__file__).resolve().parents[2] / "docs/retail-policy"
FINANCE_NAME = "零售财务复核演示库"


def upload(api, base, filename, root=POLICY):
    boundary = uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n").encode() + (root / filename).read_bytes() + (
                f"\r\n--{boundary}--\r\n".encode())
    result = api.call(f"/api/knowledge-bases/{base}/documents", "admin", method="POST", raw=body,
                      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert result.get("success"), (filename, result)
    return result["data"]


def seed(api):
    libraries = api.call("/api/knowledge-bases", "admin")["data"]["data"]
    public = next(item["knowledgeBaseId"] for item in libraries if item["isDefault"])
    private = next((item["knowledgeBaseId"] for item in libraries if item["name"] == FINANCE_NAME), None)
    if private is None:
        result = api.call("/api/knowledge-bases", "admin",
                          data={"name": FINANCE_NAME, "description": "仿真财务制度，仅供权限演示"}, method="POST")
        assert result.get("success"), result
        private = result["data"]["knowledgeBaseId"]
    api.call(f"/api/retail/admin/knowledge/{private}/roles", "admin",
             data={"roles": ["FINANCE"]}, method="PUT", expect=204)
    uploaded = []
    for base, filename in [(public, "retail-sales-policy.txt"), (public, "retail-inventory-policy.txt"),
                           (private, "retail-finance-close.txt")]:
        result = upload(api, base, filename)
        repeated = upload(api, base, filename)
        assert (result["documentId"], result["version"]) == (repeated["documentId"], repeated["version"])
        uploaded.append(result)

    employee = api.call("/api/knowledge-bases", "employee")["data"]["data"]
    assert private not in {entry["knowledgeBaseId"] for entry in employee}
    api.call(f"/api/knowledge-bases/{private}/documents", "employee", expect=403)
    search = "/api/search?" + urlencode({"query": "月末复核标记是什么", "knowledgeBaseId": private, "topK": 5})
    api.call(search, "warehouse", expect=403)
    api.call(search, "employee", expect=403)
    allow = api.call(search, "finance")
    assert "FNCLOSE-DEMO-73" in json.dumps(allow, ensure_ascii=False)
    answer = "/api/ask?" + urlencode({"question": "月末复核标记是什么", "knowledgeBaseId": private, "mode": "knowledge"})
    api.call(answer, "employee", expect=403)
    mixed = api.get("evidence/sales", "finance", **{"from": "2011-10-01", "until": "2011-10-04",
                    "question": "净销售额统计口径是什么", "knowledgeBaseId": public})
    assert mixed["facts"]["currency"] == "GBP" and mixed["facts"]["invoices"] > 0
    assert mixed["knowledge"]["documents"], mixed
    return {"source": "authored simulation", "public": public, "private": private,
            "uploaded": uploaded, "verified": ["identical upload preserves the active version", "filter library list", "403 for unauthorized document list",
                "403 for unauthorized vector search", "403 for unauthorized question before model",
                "authorized search returns reference marker", "mixed evidence combines SQL facts and permitted sources"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=28080, type=int)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--output", type=Path, default=Path(".local/knowledge-acceptance.json"))
    args = parser.parse_args()
    result = seed(Api(args.port, settings(args.env_file)))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"source": result["source"], "documents": len(result["uploaded"]),
                      "verified": result["verified"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
