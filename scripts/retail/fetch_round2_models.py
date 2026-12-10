"""Download the two pinned, quantized public ONNX exports into the project-local cache."""
import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

MODELS = {
    "bge-small-zh": {
        "repo": "Xenova/bge-small-zh-v1.5", "commit": "75c43b069aac4d136ba6bc1122f995fedcfd2781",
        "hashes": {"onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
                   "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"},
    },
    "bge-reranker": {
        "repo": "onnx-community/bge-reranker-base-ONNX", "commit": "f131ae72114cb18333648a2ee6b0942849e8ab95",
        "hashes": {"onnx/model_quantized.onnx": "46a1bb4cf46ff1e300d27589d620141fbf04fc0eaf8e7bb6dea5e044475ff387",
                   "tokenizer.json": "14917dd757b81bc44d4af6b028367351702656670c1954e055dabdfcf21593cf"},
    },
}


def digest(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".local/round2/models"))
    args = parser.parse_args()
    for name, model in MODELS.items():
        directory = args.output / name
        directory.mkdir(parents=True, exist_ok=True)
        for source, expected in model["hashes"].items():
            target = directory / Path(source).name
            if not target.exists():
                url = f"https://huggingface.co/{model['repo']}/resolve/{model['commit']}/{source}?download=true"
                temporary = target.with_suffix(".part")
                with urlopen(url, timeout=90) as response, temporary.open("wb") as file:
                    copyfileobj(response, file, 1024 * 1024)
                if digest(temporary) != expected:
                    raise ValueError(f"Downloaded hash mismatch for {temporary}")
                temporary.replace(target)
            elif digest(target) != expected:
                raise ValueError(f"Existing model hash mismatch for {target}")
        (directory / "revision.txt").write_text(model["commit"], encoding="ascii")
        print(f"Verified {name} {model['commit']}")


if __name__ == "__main__":
    main()
