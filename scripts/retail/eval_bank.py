"""Offline Bank RAG Benchmark. Corpus and questions never enter the retail application."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256, file_digest
from io import BytesIO
import json
from math import log
from pathlib import Path
import re
from statistics import fmean
from time import perf_counter
from urllib.request import urlopen
from zipfile import ZipFile

import jieba
import numpy as np
import onnxruntime as ort
from openpyxl import load_workbook
from pypdf import PdfReader
from tokenizers import Tokenizer

BANK_COMMIT = "228f44edf12daf51b84015fa30210fd842fa167c"
ARCHIVE = f"https://codeload.github.com/sjtu-suzhou-ai-zhiwei-tech/bank-rag-benchmark/zip/{BANK_COMMIT}"
MODEL = Path("src/main/resources/models/embedding")
IDS = re.compile(r"A\d{2,3}\b")
STAGE = {"tune": 100, "test": 350}


def corpus(archive):
    chunks, cases = [], []
    with ZipFile(archive) as zipped:
        if zipped.comment.decode("ascii") != BANK_COMMIT:
            raise ValueError("Archive revision does not match the fixed benchmark")
        files = sorted(n for n in zipped.namelist() if n.endswith(".pdf"))
        pages = 0
        document_ids = set()
        for name in files:
            doc = IDS.match(Path(name).name.replace("_", " ")).group()
            document_ids.add(doc)
            pdf = PdfReader(BytesIO(zipped.read(name)))
            for number, page in enumerate(pdf.pages, 1):
                pages += 1
                text = re.sub(r"\s+", " ", page.extract_text()).strip()
                for start in range(0, len(text), 100):
                    piece = text[start:start + 128]
                    if piece:
                        chunks.append((doc, number, piece))
        xlsx = next(n for n in zipped.namelist() if n.endswith(".xlsx"))
        workbook = load_workbook(BytesIO(zipped.read(xlsx)), read_only=True, data_only=True)
        try:
            for ident, category, question, difficulty, answer, target in workbook.active.iter_rows(min_row=2, values_only=True):
                expected = sorted(set(IDS.findall(str(target).replace("_", " "))))
                if not expected or not set(expected) <= document_ids or not question or not answer:
                    raise ValueError(f"Invalid case {ident}")
                cases.append({"id": str(ident), "category": category, "question": question,
                              "answer": answer, "expected": expected})
        finally:
            workbook.close()
    if len(cases) != 450 or len({c["id"] for c in cases}) != 450 or len(document_ids) != 100:
        raise ValueError("Unexpected benchmark size or IDs")
    return chunks, cases, pages


def split(cases):
    groups = defaultdict(list)
    for case in cases:
        groups[case["category"]].append(case)
    stratified = []
    for rows in groups.values():
        rows.sort(key=lambda row: sha256(row["id"].encode("utf-8")).hexdigest())
        stratified.extend(((rank + .5) / len(rows), row["id"]) for rank, row in enumerate(rows))
    tune = {ident for _, ident in sorted(stratified)[:STAGE["tune"]]}
    return {case["id"]: ("tune" if case["id"] in tune else "test") for case in cases}


def tokens(text):
    return [word.lower() for word in jieba.lcut(text) if re.search(r"[\w]", word)]


def bm25(chunks):
    counts = [Counter(tokens(row[2])) for row in chunks]
    lengths = np.array([sum(count.values()) for count in counts])
    normal = 1.2 * (.25 + .75 * lengths / lengths.mean())
    posting = defaultdict(list)
    for ix, count in enumerate(counts):
        for word, times in count.items():
            posting[word].append((ix, times))

    def search(query):
        score = np.zeros(len(chunks))
        for word in set(tokens(query)):
            matches = posting.get(word, ())
            idf = log(1 + (len(chunks) - len(matches) + .5) / (len(matches) + .5))
            for ix, times in matches:
                score[ix] += idf * times * 2.2 / (times + normal[ix])
        return score

    return search


def embed(texts):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(MODEL / "model.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding()
    vectors = []
    for start in range(0, len(texts), 24):
        batch = tokenizer.encode_batch(texts[start:start + 24])
        mask = np.array([item.attention_mask for item in batch], dtype=np.int64)
        hidden = session.run(["last_hidden_state"], {
            "input_ids": np.array([item.ids for item in batch], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.array([item.type_ids for item in batch], dtype=np.int64),
        })[0]
        pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        vectors.extend(pooled / np.linalg.norm(pooled, axis=1, keepdims=True))
    return np.asarray(vectors, dtype=np.float32)


def order(scores, maximum, positive=False):
    ranks = np.argsort(-scores, kind="stable")[:maximum]
    return [int(ix) for ix in ranks if not positive or scores[ix] > 0]


def rrf(*rankings):
    totals = defaultdict(float)
    for ranks in rankings:
        for rank, ix in enumerate(ranks, 1):
            totals[ix] += 1 / (60 + rank)
    return sorted(totals, key=lambda ix: (-totals[ix], ix))


def rerank(query, ranks, chunks):
    query_tokens = set(tokens(query))
    bonus = {}
    for i, ix in enumerate(ranks):
        overlap = len(query_tokens.intersection(tokens(chunks[ix][2]))) / max(1, len(query_tokens))
        bonus[ix] = 1 / (6 + i) + .12 * overlap
    return sorted(bonus, key=lambda ix: (-bonus[ix], ix))


def doc_ranks(indices, chunks):
    return list(dict.fromkeys(chunks[ix][0] for ix in indices))


def metrics(rows, modes, ks=(3, 5, 10)):
    report = {}
    for mode in modes:
        report[mode] = {}
        for k in ks:
            pairs = [(set(row["expected"]), row["ranks"][mode][:k]) for row in rows]
            report[mode][str(k)] = {
                "recall": fmean(len(expected.intersection(ranked)) / len(expected) for expected, ranked in pairs),
                "mrr": fmean(next((1 / rank for rank, doc in enumerate(ranked, 1) if doc in expected), 0)
                             for expected, ranked in pairs),
            }
    return report


def pg_experiment(chunks, docs, queries, env_file):
    import os
    import psycopg
    settings = {k: v for term in env_file.read_text(encoding="utf-8-sig").splitlines()
                if term and not term.startswith("#") for k, v in [term.split("=", 1)]}
    settings.update(os.environ)

    def vector(row):
        return "[" + ",".join(map(str, row)) + "]"

    with psycopg.connect(host="127.0.0.1", port=int(settings.get("RETAIL_PG_PORT", 25432)),
                         dbname="rag_demo", user="postgres", password=settings["POSTGRES_PASSWORD"]) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(f"CREATE TEMP TABLE bank_eval (id int primary key, embedding vector({docs.shape[1]}) not null)")
        with conn.cursor() as cursor, cursor.copy("COPY bank_eval (id, embedding) FROM STDIN") as copy:
            for ix, embedding in enumerate(docs):
                copy.write_row((ix, vector(embedding)))
        conn.execute("CREATE INDEX ON bank_eval USING hnsw (embedding vector_cosine_ops)")
        conn.execute("ANALYZE bank_eval")
        conn.execute("SET LOCAL hnsw.ef_search = 60")
        rankings, timing, plans = {}, {}, {}
        sql = "SELECT id FROM bank_eval ORDER BY embedding <=> %s::vector LIMIT 30"
        parameters = [(vector(row),) for row in queries]
        for mode in ("exact", "hnsw"):
            conn.execute("SET LOCAL enable_indexscan = " + ("off" if mode == "exact" else "on"))
            conn.execute("SET LOCAL enable_seqscan = " + ("on" if mode == "exact" else "off"))
            plans[mode] = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, parameters[0]).fetchone()[0]
            conn.execute(sql, parameters[0]).fetchall()
            timings = []
            ranks = []
            for parameter in parameters:
                started = perf_counter()
                ranks.append([ix for ix, in conn.execute(sql, parameter)])
                timings.append((perf_counter() - started) * 1000)
            rankings[mode] = ranks
            timing[mode] = {"p95_ms": float(np.percentile(timings, 95)),
                            "p99_ms": float(np.percentile(timings, 99)),
                            "qps": len(timings) * 1000 / sum(timings), "raw_ms": timings}
    overlap = fmean(len(set(a).intersection(b)) / len(a)
                    for a, b in zip(rankings["exact"], rankings["hnsw"]))
    return {"plans": plans, "timing": timing, "neighbor_recall_at_30": overlap,
            "rankings": {mode: [doc_ranks(ids, chunks) for ids in ranks] for mode, ranks in rankings.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path(".local/datasets/bank-rag.zip"))
    parser.add_argument("--output", type=Path, default=Path(".local/bank-evaluation.json"))
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--stage", choices=("tune", "test", "all"), default="all")
    parser.add_argument("--pg", action="store_true")
    args = parser.parse_args()
    if not args.archive.exists():
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.archive.with_suffix(".part")
        with urlopen(ARCHIVE, timeout=90) as response, temporary.open("wb") as target:
            import shutil
            shutil.copyfileobj(response, target)
        temporary.replace(args.archive)
    chunks, cases, pages = corpus(args.archive)
    assignment = split(cases)
    cases = [case for case in cases if args.stage == "all" or assignment[case["id"]] == args.stage]
    archive_hash = file_digest(args.archive.open("rb"), "sha256").hexdigest()
    embedding_identity = "".join(file_digest((MODEL / name).open("rb"), "sha256").hexdigest()
                                 for name in ("model.onnx", "tokenizer.json"))
    embedding_key = sha256((archive_hash + embedding_identity + Path(__file__).read_text(encoding="utf-8")
                           + args.stage).encode("utf-8")).hexdigest()[:16]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    vector_file = args.output.parent / f"bank-embeddings-{embedding_key}.npy"
    if vector_file.is_file():
        matrix = np.load(vector_file)
    else:
        matrix = embed([row[2] for row in chunks] + [row["question"] for row in cases])
        np.save(vector_file, matrix)
    vectors, queries = matrix[:len(chunks)], matrix[len(chunks):]
    lexical = bm25(chunks)
    modes = ["keyword", "vector", "rrf", "rrf_lexical_rerank"]
    rows = []
    for case, query_vector in zip(cases, queries):
        query = case["question"]
        keywords = order(lexical(query), 60, positive=True)
        vector = order(vectors @ query_vector, 60)
        mixed = rrf(keywords, vector)
        reranked = rerank(query, mixed[:30], chunks) + mixed[30:]
        rows.append({"id": case["id"], "split": assignment[case["id"]], "expected": case["expected"],
                     "ranks": {mode: doc_ranks(rank, chunks)
                               for mode, rank in zip(modes, (keywords, vector, mixed, reranked))}})
    pg = None
    if args.pg:
        pg = pg_experiment(chunks, vectors, queries, args.env_file)
        for mode, values in pg.pop("rankings").items():
            modes.append(mode)
            for row, ranking in zip(rows, values):
                row["ranks"][mode] = ranking
    report = {"source": ARCHIVE, "archive_sha256": archive_hash, "documents": 100, "pages": pages,
              "chunks": len(chunks), "model": "paraphrase-multilingual-MiniLM-L12-v2", "pg": pg,
              "splits": {stage: {"cases": len(items), "results": metrics(items, modes)}
                         for stage in STAGE if (items := [r for r in rows if r["split"] == stage])},
              "raw": rows}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in ("pg", "raw")}, indent=2))


if __name__ == "__main__":
    main()
