"""Verify or fetch the fixed MiniLM assets used by the existing embedding classpath."""
import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen


REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
BASE = f"https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/{REVISION}"
ASSETS = {
    "model.onnx": ("onnx/model_quint8_avx2.onnx", 118453870,
                   "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f"),
    "tokenizer.json": ("tokenizer.json", 9081518,
                       "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"),
}


def valid(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest() == digest


def provision(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (remote, size, digest) in ASSETS.items():
        target = directory / name
        if valid(target, size, digest):
            print(f"Verified cached {name}")
            continue
        # A temporary sibling keeps the existing file intact until validation succeeds.
        with TemporaryDirectory(prefix=".embedding-", dir=directory) as tempdir:
            incoming = Path(tempdir) / name
            with urlopen(f"{BASE}/{remote}?download=true", timeout=90) as response, incoming.open("wb") as output:
                copyfileobj(response, output, length=1024 * 1024)
            if not valid(incoming, size, digest):
                raise ValueError(f"Unexpected size or SHA-256 for {name} at revision {REVISION}")
            incoming.replace(target)
        print(f"Downloaded and verified {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path,
                        default=Path(__file__).resolve().parents[1] / "src/main/resources/models/embedding")
    args = parser.parse_args()
    try:
        provision(args.directory)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Could not prepare MiniLM assets: {error}\n")


if __name__ == "__main__":
    main()
