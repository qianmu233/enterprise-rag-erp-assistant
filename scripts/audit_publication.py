"""Check the proposed release tree and objects newly reachable since the existing remote main."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryFile


ROOT = Path(__file__).resolve().parents[1]
MAX_BLOB = 2 * 1024 * 1024
BLOCKED = re.compile(
    r"(^|/)(\.local|target|node_modules|__pycache__|test-data)(/|$)|"
    r"(^|/)\.env(?!\.example$)(\.|$)|"
    r"\.(onnx|safetensors|gguf|tflite|npy|npz|zip|xlsx?|jar|log|pkl|pem|key|p12|pfx|db|sqlite3?|dump)$|"
    r"(^|/)src/main/resources/models/embedding/tokenizer\.json$",
    re.IGNORECASE,
)
SIGNATURES = {
    "private key": re.compile(rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "provider key": re.compile(rb"\b(?:sk-[a-fA-F0-9]{32}|sk-(?:proj-|live-)[A-Za-z0-9_-]{20,}|"
                               rb"github_pat_[A-Za-z0-9_]{25,}|gh[pousr]_[A-Za-z0-9]{30,}|"
                               rb"AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35})\b"),
}


def git(*args):
    return subprocess.check_output(("git", *args), cwd=ROOT)


def objects(ref, base):
    tree = defaultdict(set)
    for line in git("ls-tree", "-rz", ref).split(b"\x00"):
        if line:
            meta, path = line.split(b"\t", 1)
            _, kind, oid = meta.decode().split()
            if kind == "blob":
                tree[oid].add(path.decode("utf-8"))
    introduced = defaultdict(set)
    for line in git("-c", "core.quotepath=false", "rev-list", "--objects", ref, "^" + base).decode("utf-8").splitlines():
        oid, _, path = line.partition(" ")
        if path:
            introduced[oid].add(path)
    return tree, introduced


def local_secrets():
    local = ROOT / ".local/retail.env"
    if not local.is_file():
        return []
    pairs = (line.partition("=") for line in local.read_text(encoding="utf-8-sig").splitlines())
    return [value.strip().encode() for key, _, value in pairs
            if len(value.strip()) >= 12 and key.endswith(("_KEY", "_PASSWORD", "_TOKEN", "_SECRET"))]


def audit(ref, base):
    tree, introduced = objects(ref, base)
    credentials = local_secrets()
    paths = {oid: tree.get(oid, set()) | introduced.get(oid, set()) for oid in tree.keys() | introduced.keys()}
    flags, sizes = set(), []
    scanned, compressed = 0, 0
    with TemporaryFile() as requests:
        requests.write("".join(oid + "\n" for oid in paths).encode())
        requests.seek(0)
        with subprocess.Popen(("git", "cat-file", "--batch"), cwd=ROOT, stdin=requests,
                              stdout=subprocess.PIPE) as process:
            for oid, names in paths.items():
                returned_oid, kind, raw_size = process.stdout.readline().decode().split()
                if oid != returned_oid:
                    raise ValueError("Git object read out of sequence")
                size = int(raw_size)
                content = process.stdout.read(size)
                process.stdout.read(1)
                if kind != "blob":
                    continue
                scanned += 1
                sizes.extend((size, name) for name in tree.get(oid, ()))
                flags.update((name, "blocked publish path") for name in names if BLOCKED.search(name))
                if size > MAX_BLOB:
                    flags.update((name, "Git blob exceeds 2 MiB") for name in names)
                if content.startswith(b"version https://git-lfs.github.com/spec/v1\n"):
                    flags.update((name, "LFS pointer") for name in names)
                if any(name.endswith(".gz") for name in names):
                    content = gzip.decompress(content)
                    compressed += 1
                for label, signature in SIGNATURES.items():
                    if signature.search(content):
                        flags.update((name, label) for name in names)
                if any(secret in content for secret in credentials):
                    flags.update((name, "matches an actual local credential") for name in names)
            if process.wait():
                raise RuntimeError("git cat-file failed")
    return {"head": git("rev-parse", ref).decode().strip(),
            "base": git("rev-parse", base).decode().strip(),
            "current_unique_blobs": len(tree), "scanned_blobs": scanned, "scanned_gzip_payloads": compressed,
            "local_credential_match_check": bool(credentials),
            "largest_current_blobs": sorted(sizes, reverse=True)[:8],
            "flags": [{"path": path, "check": reason} for path, reason in sorted(flags)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    result = audit(args.ref, args.base)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(bool(result["flags"]))


if __name__ == "__main__":
    main()
